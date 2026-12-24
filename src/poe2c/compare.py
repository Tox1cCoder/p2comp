"""Compare a stash item (or pasted text) with what the character wears.

Two kinds of answers, always labelled:
- `raw`: modifier lines side by side (gained, lost, changed values). Text only: it says nothing
  about DPS or EHP and is available without Path of Building.
- `simulation`: Path of Building's own calculation of the build before and after the swap
  (evaluator.py), with the main skill and configuration it used. Only present when the engine ran;
  otherwise `status` says why, and no number is invented.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from typing import Any, Callable, Iterable

from . import character, db, evaluator, itemtext, pobfile, stash

NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")
FLAT_ATTR = [
    (re.compile(r"^\+(\d+) to all Attributes$", re.I), ("str", "dex", "int")),
    (re.compile(r"^\+(\d+) to Strength and Dexterity$", re.I), ("str", "dex")),
    (re.compile(r"^\+(\d+) to Strength and Intelligence$", re.I), ("str", "int")),
    (re.compile(r"^\+(\d+) to Dexterity and Intelligence$", re.I), ("dex", "int")),
    (re.compile(r"^\+(\d+) to Strength$", re.I), ("str",)),
    (re.compile(r"^\+(\d+) to Dexterity$", re.I), ("dex",)),
    (re.compile(r"^\+(\d+) to Intelligence$", re.I), ("int",)),
]
# Slots the optimiser and upgrade search look at; flasks, charms and jewels keep what is worn.
GEAR_SLOTS = ("Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt")
SWAP_SLOTS = {"Weapon 1": "Weapon 1 Swap", "Weapon 2": "Weapon 2 Swap"}
MIN_GAIN = 0.001  # an upgrade must raise the objective by at least 0.1% (smaller changes are noise)

LIMITATIONS = [
    "Numbers come from Path of Building's calculation with the main skill and configuration shown; "
    "the game can differ where PoB does not support a modifier (listed per item).",
    "Equipped items are those of the PoB save (saved_at); re-import in PoB if the character changed.",
    "Raw modifier comparison is text only and does not account for how stats combine.",
]


UNIDENTIFIED = "unidentified: its modifiers are hidden, so it is not calculated; identify it in game and copy it again"


# ---------------------------------------------------------------- raw modifier comparison


def mod_template(line: str) -> tuple[str, list[float]]:
    nums = [float(n) for n in NUMBER.findall(line)]
    return NUMBER.sub("#", line).strip().lower(), nums


def _mod_lines(item: dict[str, Any] | None) -> list[str]:
    if not item:
        return []
    return [m["text"] for m in item.get("mods") or [] if m["kind"] in ("implicit", "explicit", "rune", "enchant")]


def _totals(lines: list[str]) -> dict[str, tuple[str, list[float]]]:
    out: dict[str, tuple[str, list[float]]] = {}
    for ln in lines:
        tpl, nums = mod_template(ln)
        if tpl in out:
            prev = out[tpl][1]
            nums = [a + b for a, b in zip(prev, nums)] if len(prev) == len(nums) else prev
        out[tpl] = (ln, nums)
    return out


def _fill(tpl: str, nums: list[float]) -> str:
    it = iter(nums)
    def num(_: re.Match) -> str:
        v = next(it, 0.0)
        return (f"{v:+g}" if v < 0 else f"{v:g}")
    return re.sub("#", num, tpl)


def raw_diff(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """Modifier lines of the new item against the worn one, grouped by wording."""
    a, b = _totals(_mod_lines(old)), _totals(_mod_lines(new))
    gained, lost, changed, same = [], [], [], []
    for tpl, (line, nums) in b.items():
        if tpl not in a:
            gained.append(line)
        elif a[tpl][1] != nums:
            delta = [x - y for x, y in zip(nums, a[tpl][1])]
            changed.append({"old": a[tpl][0], "new": line, "delta": delta, "better": all(d >= 0 for d in delta)})
        else:
            same.append(line)
    for tpl, (line, _) in a.items():
        if tpl not in b:
            lost.append(line)
    return {"kind": "raw_modifiers", "gained": gained, "lost": lost, "changed": changed, "same": same,
            "note": "text comparison of modifier lines, not a calculation"}


def flat_attributes(item: dict[str, Any] | None) -> dict[str, int]:
    out = {"str": 0, "dex": 0, "int": 0}
    for ln in _mod_lines(item):
        for rx, attrs in FLAT_ATTR:
            m = rx.match(ln.strip())
            if m:
                for a in attrs:
                    out[a] += int(m.group(1))
                break
    return out


def raw_requirements(item: dict[str, Any], char_level: int | None, stats: dict[str, Any],
                     old: dict[str, Any] | None) -> dict[str, Any]:
    """Requirement check from the item text and the snapshot's attributes (approximate: see `note`)."""
    req = item.get("requirements") or {}
    out: dict[str, Any] = {"level": req.get("level"), "character_level": char_level, "checks": []}
    if req.get("level") and char_level:
        out["checks"].append({"what": "level", "need": req["level"], "have": char_level, "ok": char_level >= req["level"]})
    lost = flat_attributes(old)
    for key, stat in (("str", "Str"), ("dex", "Dex"), ("int", "Int")):
        if req.get(key) and isinstance(stats.get(stat), (int, float)):
            have = stats[stat] - lost[key]  # what is left after taking the worn item off
            out["checks"].append({"what": key, "need": req[key], "have": have, "ok": have >= req[key]})
    out["note"] = ("attributes: the PoB save's totals minus flat attribute lines of the item taken off; "
                   "percentage bonuses are not counted. The PoB calculation is the verified check.")
    return out


# ---------------------------------------------------------------- shared context


class Context:
    """Snapshot, equipped items and (when available) a PoB session for one calculation setup."""

    def __init__(self, conn: sqlite3.Connection, snapshot_id: int | None = None, calc: dict[str, Any] | None = None):
        self.conn = conn
        self.row = character.get_snapshot_row(conn, snapshot_id)
        self.snap, self.xml, sharing = character.effective_snapshot(conn, self.row)
        self.shared = {s: SWAP_SLOTS[s] for s in sharing["applied"]}
        self.cfg = evaluator.CalcConfig.from_dict(calc)
        self.equipped, _ = stash.equipped_items(conn, self.row["id"])
        self.by_slot = {e["slot"]: e for e in self.equipped}
        for src, dst in self.shared.items():
            self.by_slot[dst] = self.by_slot[src]
        self.bases = itemtext.BaseTypes.load(conn)
        # Jewels are compared in the sockets allocated on the tree, apart from the gear list.
        self.jewel_slots = jewel_sockets(conn, self.snap, self.xml, self.bases)
        self.by_slot.update({s: e for s, e in self.jewel_slots.items() if e})
        self.engine = evaluator.engine_status(conn)
        if self.xml is None:
            self.engine = {**self.engine, "available": False,
                           "reason": "this snapshot has no PoB XML (imported by an old version): save in PoB again"}

    def snapshot_info(self) -> dict[str, Any]:
        return {"snapshot_id": self.row["id"], "shared_slots": list(self.shared),
                "character": self.row["character"], "level": self.snap.get("level"),
                "saved_at": self.row["saved_at"], "source": self.row["source"]}

    def session(self, worker):
        session = evaluator.Session(worker, self.xml, self.cfg, self.conn)
        session.shared = self.shared
        return session

    def worn_for(self, slots):
        """Represent a shared item once, under the slot being compared."""
        return [{**e, "slot": self.shared[e["slot"]]} if self.shared.get(e["slot"]) in slots else e
                for e in self.equipped]

    def pob_dir(self):
        return evaluator.find_pob_dir(self.conn)


def _item_input(conn: sqlite3.Connection, ctx: Context, item_id: int | None, text: str | None) -> tuple[dict[str, Any], str, dict[str, Any]]:
    if item_id is not None:
        row = stash.get_row(conn, item_id)
        parsed = itemtext.parse(row["raw"], ctx.bases)
        meta = {"item_id": row["id"], "status": row["status"], "tab": row["tab"]}
        return parsed, row["raw"], meta
    if not text or not text.strip():
        raise ValueError("give a stash item id or the item text")
    parsed = itemtext.parse(text, ctx.bases)
    return parsed, parsed["raw"], {"item_id": None}


def jewel_sockets(conn: sqlite3.Connection, snap: dict[str, Any], xml: str | None,
                  bases: itemtext.BaseTypes) -> dict[str, dict[str, Any] | None]:
    """PoB slot ("Jewel <node id>") of every jewel socket allocated in the save, with the jewel in it
    (an equipped-item entry) or None when it is empty."""
    tree = snap.get("tree") or {}
    allocated = set(tree.get("nodes") or [])
    for nodes in (tree.get("weapon_sets") or {}).values():
        allocated.update(nodes)
    sockets = sorted(r["skill"] for r in conn.execute("SELECT skill FROM passives WHERE kind='jewel'")
                     if r["skill"] in allocated)
    worn: dict[int, dict[str, Any]] = {}
    for it in pobfile.list_items(xml) if xml else []:
        for node in it["socket_nodes"]:
            worn[node] = {"slot": f"Jewel {node}", "xml_id": it["xml_id"], "text": it["text"],
                          "item": itemtext.parse_pob(it["text"], bases)}
    return {f"Jewel {n}": worn.get(n) for n in sockets}


def _slots_to_try(parsed: dict[str, Any], slot: str | None, weapon_set: int = 1,
                  jewel_slots: Iterable[str] = ()) -> list[str]:
    if slot:
        return [slot]
    if parsed.get("category") == "jewel":
        return list(jewel_slots)
    slots = [s for s in parsed.get("slots") or [] if not s.endswith("Swap")]
    if weapon_set == 2:
        slots = [SWAP_SLOTS.get(s, s) for s in slots]
    return slots


def _equipped_view(e: dict[str, Any] | None) -> dict[str, Any] | None:
    if not e:
        return None
    it = e["item"]
    return {"name": it.get("name"), "base": it.get("base"), "rarity": it.get("rarity"), "mods": _mod_lines(it)}


def _unsupported(parse_info: dict[str, Any] | None) -> list[str]:
    if not parse_info:
        return []
    return [m["line"] for m in parse_info.get("mods") or [] if not m.get("supported") and m.get("line")]


# ---------------------------------------------------------------- requirements of worn items

ATTRS = ("str", "dex", "int")


def requirements_of(info: dict[str, Any] | None) -> dict[str, int]:
    """Level and attribute requirements as Path of Building reads them (parse_items result)."""
    info = info or {}
    return {"level": int(info.get("level_req") or 0), "str": int(info.get("str_req") or 0),
            "dex": int(info.get("dex_req") or 0), "int": int(info.get("int_req") or 0)}


class Wearing:
    """Requirements of every item worn, to check a calculation item by item.

    PoB's own ReqStr/ReqDex/ReqInt are the highest requirement of the whole build, gems included, so
    a character whose gems need more Intelligence would make every item look unwearable. Here each
    item is checked against the attributes the character has with the new gear on, and only what
    the swap breaks is reported (requirements the current gear already misses are not blamed on it).
    """

    def __init__(self, session: evaluator.Session, equipped: list[dict[str, Any]]):
        self.names = {e["slot"]: e["item"].get("name") or e["item"].get("base") for e in equipped}
        infos = session.parse_items([e["text"] for e in equipped]) if equipped else []
        self.reqs = {e["slot"]: requirements_of(i) for e, i in zip(equipped, infos)}
        self.base_failures: set[tuple[str, str]] = set()

    def set_baseline(self, m: dict[str, Any]) -> None:
        self.base_failures = {(f["slot"], f["attribute"]) for f in self.failures(m, {})}

    def failures(self, m: dict[str, Any], new: dict[str, tuple[str, dict[str, int]]]) -> list[dict[str, Any]]:
        """`new`: slot -> (name, requirements) of the items put on; empty slots are given as (None, {})."""
        reqs = {**self.reqs, **{s: r for s, (_, r) in new.items()}}
        names = {**self.names, **{s: n for s, (n, _) in new.items()}}
        out = []
        for slot, req in sorted(reqs.items()):
            for a in ATTRS:
                need, have = req.get(a) or 0, m.get(a)
                if need and isinstance(have, (int, float)) and have < need:
                    if slot not in new and (slot, a) in self.base_failures:
                        continue  # already the case before the swap
                    out.append({"slot": slot, "name": names.get(slot), "attribute": a, "need": need, "have": have,
                                "new_item": slot in new})
        return out


def build_requirement_note(base: dict[str, Any], res: dict[str, Any]) -> list[dict[str, Any]]:
    """Build-wide unmet requirements (gems included) that the swap makes worse."""
    before = {u["attribute"]: u["need"] - u["have"] for u in base.get("unmet") or []}
    return [u for u in res.get("unmet") or [] if u["need"] - u["have"] > before.get(u["attribute"], 0) + 1e-9]


# ---------------------------------------------------------------- single item


def compare_item(conn: sqlite3.Connection, item_id: int | None = None, text: str | None = None, slot: str | None = None,
                 snapshot_id: int | None = None, calc: dict[str, Any] | None = None, weapon_set: int = 1,
                 simulate: bool = True) -> dict[str, Any]:
    ctx = Context(conn, snapshot_id, calc)
    parsed, raw, meta = _item_input(conn, ctx, item_id, text)
    slots = _slots_to_try(parsed, slot, weapon_set, ctx.jewel_slots)
    if not slots:
        if parsed.get("category") == "jewel":
            raise LookupError("a jewel goes in a jewel socket on the passive tree, and the PoB save has none "
                              "allocated: allocate one in PoB and save")
        raise LookupError("this item does not go in an equipment slot the character can compare")
    stats = ctx.snap.get("stats") or {}
    out: dict[str, Any] = {
        "item": {**itemtext.summary(parsed), **meta}, "snapshot": ctx.snapshot_info(),
        "engine": {k: ctx.engine.get(k) for k in ("available", "reason", "engine_version")},
        "slots": [], "limitations": LIMITATIONS,
    }
    for s in slots:
        worn = ctx.by_slot.get(s)
        out["slots"].append({"slot": s, "equipped": _equipped_view(worn), "raw": raw_diff(worn["item"] if worn else None, parsed),
                             "requirements": raw_requirements(parsed, ctx.snap.get("level"), stats, worn["item"] if worn else None),
                             "simulation": {"status": "not_run"}})
    if not simulate:
        return out
    if parsed.get("unidentified"):
        for entry in out["slots"]:
            entry["simulation"] = {"status": "not_run", "reason": UNIDENTIFIED}
        return out
    if not ctx.engine.get("available"):
        for entry in out["slots"]:
            entry["simulation"] = {"status": "unavailable", "reason": ctx.engine.get("reason")}
        return out
    try:
        with evaluator.acquire(ctx.pob_dir()) as worker:
            session = ctx.session(worker)
            sets = [[]] + [[{"slot": s, "text": raw}] for s in slots]
            results = session.evaluate(sets)
            parse_info = session.parse_items([raw])[0]
            wearing = Wearing(session, ctx.worn_for(slots))
            setup = evaluator.describe_setup(session.info, ctx.cfg)
    except evaluator.EngineError as e:
        for entry in out["slots"]:
            entry["simulation"] = {"status": "failed" if not isinstance(e, evaluator.EngineUnavailable) else "unavailable",
                                   "reason": str(e)}
        return out
    out["setup"] = setup
    base = results[0]
    if base.get("ok"):
        wearing.set_baseline(base["metrics"])
    unsupported = _unsupported(parse_info)
    req = requirements_of(parse_info)
    name = parsed.get("name") or parsed.get("base")
    for entry, res in zip(out["slots"], results[1:]):
        fails = wearing.failures(res["metrics"], {entry["slot"]: (name, req)}) if res.get("ok") else []
        entry["simulation"] = simulation_view(base, res, unsupported, fails)
    return out


def simulation_view(base: dict[str, Any], res: dict[str, Any], unsupported: list[str] | None = None,
                    attribute_failures: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if not base.get("ok"):
        return {"status": "failed", "reason": base.get("error")}
    if not res.get("ok"):
        return {"status": "invalid", "reason": res.get("error"), "problems": res.get("problems")}
    problems = res.get("problems") or []
    fails = attribute_failures or []
    view = {
        "status": "verified", "source": "Path of Building calculation", "skill": res.get("skill"),
        "metrics": evaluator.diff(base["metrics"], res["metrics"]),
        "attribute_failures": fails, "problems": problems,
        "wearable": not problems and not fails,
    }
    worse = build_requirement_note(base, res)
    if worse:
        view["build_requirements_worse"] = worse  # gems included: a warning, not a reason to refuse the item
    if unsupported:
        view["unsupported_mods"] = unsupported
    return view


# ---------------------------------------------------------------- objective and constraints


def score(objective: str, base: dict[str, Any], m: dict[str, Any]) -> float | None:
    """Higher is better. None when the objective cannot be computed (missing or zero baseline)."""
    def ratio(key: str) -> float | None:
        b, a = base.get(key), m.get(key)
        if not isinstance(b, (int, float)) or not isinstance(a, (int, float)) or b <= 0:
            return None
        return a / b
    if objective == "dps":
        return ratio("dps")
    if objective == "survival":
        return ratio("ehp")
    if objective == "balanced":
        d, e = ratio("dps"), ratio("ehp")
        if d is None or e is None or d < 0 or e < 0:
            return None
        return (d * e) ** 0.5
    raise ValueError(f"unknown objective {objective}: use dps, balanced or survival")


def check_constraints(m: dict[str, Any], c: dict[str, Any]) -> list[dict[str, Any]]:
    """Shortfalls against the player's thresholds (an empty list means all met)."""
    out = []
    if c.get("min_life") not in (None, ""):
        need = float(c["min_life"])
        if (m.get("life") or 0) < need:
            out.append({"what": "life", "need": need, "have": m.get("life")})
    for elem, key in (("fire", "fire_res"), ("cold", "cold_res"), ("lightning", "lightning_res"), ("chaos", "chaos_res")):
        v = (c.get("min_resists") or {}).get(elem)
        if v not in (None, ""):
            if (m.get(key) if m.get(key) is not None else -999) < float(v):
                out.append({"what": f"{elem}_res", "need": float(v), "have": m.get(key)})
    if c.get("min_ehp") not in (None, ""):
        if (m.get("ehp") or 0) < float(c["min_ehp"]):
            out.append({"what": "ehp", "need": float(c["min_ehp"]), "have": m.get("ehp")})
    return out


# ---------------------------------------------------------------- upgrades (one item at a time)


def candidates(conn: sqlite3.Connection, ctx: Context, scope_id: int, slots: list[str], excluded: set[int],
               weapon_set: int = 1, worn: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Stash items that can be tried, and the ones left out with the reason. `worn`: the items the
    character wears (default: those of the snapshot), so a stash copy of one is not used twice."""
    level = ctx.snap.get("level")
    usable, left_out = [], []
    rows = conn.execute("SELECT * FROM stash_items WHERE scope_id=? AND status!='archived' ORDER BY id", (scope_id,)).fetchall()
    for row in rows:
        if row["item_type"] in itemtext.NOT_WORN:
            continue
        name = row["name"] or row["base"]
        if row["status"] == "pending":
            left_out.append({"item_id": row["id"], "name": name, "reason": f"waiting for review ({row['review_reason']})"})
            continue
        if row["id"] in excluded:
            left_out.append({"item_id": row["id"], "name": name, "reason": "excluded"})
            continue
        parsed = itemtext.parse(row["raw"], ctx.bases)
        fits = [s for s in _slots_to_try(parsed, None, weapon_set) if s in slots]
        if not fits:
            continue
        if parsed.get("unidentified"):
            left_out.append({"item_id": row["id"], "name": name, "reason": UNIDENTIFIED})
            continue
        req = (parsed.get("requirements") or {}).get("level")
        if req and level and req > level:
            left_out.append({"item_id": row["id"], "name": name, "reason": f"requires level {req}", "later": True})
            continue
        same = stash.matches_equipped(parsed, ctx.equipped if worn is None else worn)
        if same:
            left_out.append({"item_id": row["id"], "name": name, "reason": f"looks like the item worn in {same}"})
            continue
        usable.append({"item_id": row["id"], "name": name, "rarity": row["rarity"], "tab": row["tab"],
                       "raw": row["raw"], "parsed": parsed, "slots": fits})
    return usable, left_out


def find_upgrades(conn: sqlite3.Connection, request: dict[str, Any], progress: Callable[[dict[str, Any]], None] | None = None,
                  cancel: threading.Event | None = None) -> dict[str, Any]:
    """Try every usable stash item alone in every slot it fits; rank by the objective."""
    ctx = Context(conn, request.get("snapshot_id"), request.get("calc"))
    scope = stash.resolve_scope(conn, request.get("scope_id"), request.get("league"))
    objective = request.get("objective") or "balanced"
    constraints = request.get("constraints") or {}
    weapon_set = int(request.get("weapon_set") or 1)
    gear = [SWAP_SLOTS.get(s, s) if weapon_set == 2 else s for s in GEAR_SLOTS]
    slots = [s for s in (request.get("slots") or gear) if s not in set(request.get("locked_slots") or [])]
    usable, left_out = candidates(conn, ctx, scope["id"], slots, set(request.get("excluded_items") or []), weapon_set)
    out: dict[str, Any] = {"objective": objective, "snapshot": ctx.snapshot_info(),
                           "stash": {"scope_id": scope["id"], "league": scope["league"], "revision": scope["revision"],
                                     "confirmed_at": scope["confirmed_at"]},
                           "engine": {k: ctx.engine.get(k) for k in ("available", "reason", "engine_version")},
                           "left_out": left_out, "limitations": LIMITATIONS}
    trials = [(c, s) for c in usable for s in c["slots"]]
    out["tried"] = len(trials)
    if not ctx.engine.get("available"):
        out["status"] = "engine_unavailable"
        out["raw_only"] = [{"item_id": c["item_id"], "name": c["name"], "slot": s,
                            "raw": raw_diff(ctx.by_slot.get(s, {}).get("item") if ctx.by_slot.get(s) else None, c["parsed"])}
                           for c, s in trials[:50]]
        return out
    with evaluator.acquire(ctx.pob_dir()) as worker:
        session = ctx.session(worker)
        out["setup"] = evaluator.describe_setup(session.info, ctx.cfg)
        base = session.evaluate([[]])[0]
        if not base.get("ok"):
            raise evaluator.EngineError(base.get("error") or "baseline calculation failed")
        wearing = Wearing(session, ctx.worn_for(slots))
        wearing.set_baseline(base["metrics"])
        reqs = {c["item_id"]: requirements_of(i) for c, i in zip(usable, session.parse_items([c["raw"] for c in usable]))} if usable else {}
        results = []
        chunk = 20
        if progress:
            progress({"phase": "singles", "done": 0, "total": len(trials)})
        for i in range(0, len(trials), chunk):
            part = trials[i:i + chunk]
            results += session.evaluate([[{"slot": s, "text": c["raw"]}] for c, s in part], cancel=cancel)
            if progress:
                progress({"phase": "singles", "done": min(i + chunk, len(trials)), "total": len(trials)})
    out["baseline"] = {"metrics": base["metrics"], "skill": base.get("skill"),
                       "shortfalls": check_constraints(base["metrics"], constraints)}
    ranked, invalid = [], []
    for (c, s), r in zip(trials, results):
        fails = wearing.failures(r["metrics"], {s: (c["name"], reqs.get(c["item_id"], {}))}) if r.get("ok") else []
        view = simulation_view(base, r, None, fails)
        entry = {"item_id": c["item_id"], "name": c["name"], "rarity": c["rarity"], "tab": c["tab"], "slot": s,
                 "replaces": _equipped_view(ctx.by_slot.get(s))}
        if view["status"] != "verified" or not view["wearable"]:
            invalid.append({**entry, "status": view["status"], "problems": view.get("problems") or view.get("reason"),
                            "attribute_failures": view.get("attribute_failures")})
            continue
        m = r["metrics"]
        entry["score"] = score(objective, base["metrics"], m)
        entry["shortfalls"] = check_constraints(m, constraints)
        entry["metrics"] = {k: v for k, v in view["metrics"].items() if v["change"]}
        ranked.append(entry)
    ok = [e for e in ranked if not e["shortfalls"] and e["score"] is not None]
    ok.sort(key=lambda e: (-e["score"], e["item_id"], e["slot"]))
    min_gain = float(request.get("min_gain") if request.get("min_gain") is not None else MIN_GAIN)
    # When the current gear misses the thresholds, an item that meets them is an upgrade even with a
    # lower objective (marked, so it is never read as a gain).
    fixes = bool(out["baseline"]["shortfalls"])
    for e in ok:
        if fixes:
            e["meets_thresholds_current_misses"] = True
            if e["score"] < 1.0 + min_gain:
                e["note"] = "lower objective than the current gear, which misses the thresholds"
    out["upgrades"] = [e for e in ok if fixes or e["score"] >= 1.0 + min_gain][: int(request.get("top") or 15)]
    out["not_better"] = 0 if fixes else len([e for e in ok if e["score"] < 1.0 + min_gain])
    out["min_gain"] = min_gain
    out["below_thresholds"] = [e for e in ranked if e["shortfalls"]][:10]
    out["invalid"] = invalid[:20]
    out["status"] = "done"
    if objective == "balanced" and any(e["score"] is None for e in ranked):
        out["note"] = "balanced score needs DPS and EHP above 0 in the baseline: choose another objective or main skill"
    return out
