"""Gear optimisation and build comparison with Path of Building's engine, as background runs.

Search (one build):
1. Every usable stash item alone in every slot it fits (always all of them).
2. If every combination of the remaining options fits in the budget, all of them are calculated:
   the best valid one is then the best possible with these items (`claim: optimal_in_space`).
3. Otherwise a bounded search: per slot a few candidates chosen for damage, defence, life,
   resistances and attributes; pairs where one item makes the other wearable (attributes, weapon
   rules) or both help; then a beam that adds one change at a time. The result says "best among the
   combinations tried", how many were tried and why the search stopped.
Every combination is checked on the complete gear: slot rules and level (PoB), attribute
requirements of every worn item against the attributes the character would have, one physical item
used once, "Limited to" uniques, Spirit, and the thresholds chosen by the player. A combination
whose items can only be worn thanks to their own attribute bonuses is flagged, never presented as
certainly wearable.

Runs: the process that starts a run owns it (a thread with its own worker and database connection)
and writes progress to `optimization_runs`; any process can ask to cancel it there. A run left
`running` by a process that died is shown as interrupted.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from . import builds, character, compare, db, evaluator, itemtext, pobfile, stash
from .compare import GEAR_SLOTS, SWAP_SLOTS, check_constraints, score

DEFAULT_BUDGET = 1500
MAX_BUDGET = 20000
ENUMERATE_LIMIT = 200000   # largest space listed before deciding whether it fits the budget
BEAM_WIDTH = 8
PER_CRITERION = 2
MAX_PER_SLOT = 8
BATCH = 20
HEARTBEAT = timedelta(seconds=30)
SEARCH_VERSION = 3  # bump when the search changes, so stored results are not reused
OBJECTIVES = ("dps", "balanced", "survival")
SECONDARY = {"dps": "survival", "balanced": "dps", "survival": "dps"}
SIDE_RING = re.compile(r"\b(left|right) ring\b", re.I)

LIMITATIONS = compare.LIMITATIONS + [
    "Rings: Ring 1 and Ring 2 are treated as interchangeable unless an item mentions the left or right ring.",
    "Attribute requirements are checked against PoB's totals; whether the new items can be put on one "
    "by one is estimated from flat attribute lines only (equip_order).",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- combinations


def limit_of(parsed: dict[str, Any]) -> int | None:
    m = re.match(r"\d+", str((parsed.get("properties") or {}).get("Limited to") or ""))
    return int(m.group()) if m else None


class Option:
    """One stash item for one slot, with what its single trial showed."""

    def __init__(self, cand: dict[str, Any], slot: str, info: dict[str, Any] | None):
        self.item_id: int = cand["item_id"]
        self.name: str = cand["name"]
        self.tab = cand.get("tab")
        self.rarity = cand.get("rarity")
        self.raw: str = cand["raw"]
        self.parsed = cand["parsed"]
        self.slot = slot
        self.req = compare.requirements_of(info)
        self.unsupported = compare._unsupported(info)
        self.flat = compare.flat_attributes(cand["parsed"])
        self.limit = limit_of(cand["parsed"])
        self.sided = bool(SIDE_RING.search(cand["raw"]))
        self.entry: dict[str, Any] | None = None   # the single trial


def combo_key(combo: dict[str, Option]) -> tuple:
    return tuple(sorted((s, o.item_id) for s, o in combo.items()))


def mirrored(combo: dict[str, Option]) -> bool:
    """Ring 1 = B, Ring 2 = A is the same gear as Ring 1 = A, Ring 2 = B: keep one order."""
    a, b = combo.get("Ring 1"), combo.get("Ring 2")
    return bool(a and b and not a.sided and not b.sided and a.item_id > b.item_id)


def deficit(shortfalls: list[dict[str, Any]]) -> float:
    total = 0.0
    for s in shortfalls:
        need, have = float(s["need"]), float(s["have"] if s["have"] is not None else 0)
        total += max(0.0, need - have) / max(abs(need), 1.0)
    return total


class Search:
    """Evaluates combinations once each, in batches, within the budget, and keeps what each showed."""

    def __init__(self, session: evaluator.Session, wearing: compare.Wearing, worn_by_slot: dict[str, dict[str, Any]],
                 base_overrides: list[dict[str, Any]], objective: str, constraints: dict[str, Any], budget: int,
                 progress: Callable[[dict[str, Any]], None], cancel: threading.Event):
        self.session, self.wearing, self.worn_by_slot = session, wearing, worn_by_slot
        self.base_overrides = base_overrides
        self.objective, self.constraints, self.budget = objective, constraints, budget
        self.progress, self.cancel = progress, cancel
        self.seen: dict[tuple, dict[str, Any]] = {}
        self.evaluated = self.invalid = self.errors = 0
        self.phase = "baseline"
        self.mode: str | None = None
        self.space: int | None = None
        self.baseline: dict[str, Any] = {}
        self._last_report = 0.0

    def sets_for(self, combo: dict[str, Option]) -> list[dict[str, Any]]:
        by_slot = {r["slot"]: r for r in self.base_overrides}
        for s, o in combo.items():
            by_slot[s] = {"slot": s, "text": o.raw}
        return list(by_slot.values())

    @property
    def left(self) -> int:
        return self.budget - self.evaluated

    def run(self, combos: list[dict[str, Option]]) -> None:
        todo, keys = [], set()
        for c in combos:
            k = combo_key(c)
            if k in self.seen or k in keys:
                continue
            if len(todo) >= self.left:
                break
            todo.append(c)
            keys.add(k)
        for i in range(0, len(todo), BATCH):
            if self.cancel.is_set():
                raise Cancelled()
            part = todo[i:i + BATCH]
            results = self.session.evaluate([self.sets_for(c) for c in part], cancel=self.cancel)
            for c, r in zip(part, results):
                self.record(c, r)
            self.report()

    def limit_problems(self, combo: dict[str, Option]) -> list[str]:
        count: dict[str, int] = {}
        limits: dict[str, int] = {}
        for s, e in self.worn_by_slot.items():
            it = e["item"]
            if s in combo or it.get("rarity") != "UNIQUE":
                continue
            name = it.get("name") or ""
            count[name] = count.get(name, 0) + 1
            if limit_of(it):
                limits[name] = limit_of(it) or 0
        for o in combo.values():
            if o.rarity == "UNIQUE":
                count[o.name] = count.get(o.name, 0) + 1
                if o.limit:
                    limits[o.name] = o.limit
        return [f"{n} is limited to {lim}" for n, lim in sorted(limits.items()) if count.get(n, 0) > lim]

    def record(self, combo: dict[str, Option], r: dict[str, Any]) -> None:
        self.evaluated += 1
        entry: dict[str, Any] = {"combo": combo, "result": r, "valid": False}
        self.seen[combo_key(combo)] = entry
        if not r.get("ok"):
            self.invalid += 1
            if not r.get("problems"):
                self.errors += 1
            return
        m = r["metrics"]
        entry["fails"] = self.wearing.failures(m, {s: (o.name, o.req) for s, o in combo.items()})
        entry["limits"] = self.limit_problems(combo)
        spirit = m.get("spirit_unreserved")
        entry["spirit"] = (isinstance(spirit, (int, float)) and spirit < 0
                           and not (self.baseline.get("spirit_unreserved") or 0) < 0)
        entry["valid"] = not r.get("problems") and not entry["fails"] and not entry["limits"] and not entry["spirit"]
        entry["score"] = score(self.objective, self.baseline, m) if self.baseline else None
        entry["secondary"] = (score(SECONDARY[self.objective], self.baseline, m) if self.baseline else None) or 0.0
        entry["shortfalls"] = check_constraints(m, self.constraints)
        entry["deficit"] = deficit(entry["shortfalls"])
        if not entry["valid"]:
            self.invalid += 1

    def best_key(self) -> tuple:
        keys = [(e["deficit"], -(e.get("score") or 0.0)) for e in self.seen.values() if e["valid"]]
        return min(keys) if keys else (math.inf, 0.0)

    def best_score(self) -> float | None:
        s = [e["score"] for e in self.seen.values()
             if e["valid"] and e["combo"] and not e["shortfalls"] and e.get("score") is not None]
        return max(s) if s else None

    def report(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_report > 0.4:
            self._last_report = now
            self.progress({"phase": self.phase, "mode": self.mode, "evaluated": self.evaluated, "budget": self.budget,
                           "space_size": self.space, "invalid": self.invalid, "errors": self.errors,
                           "best_score": self.best_score()})


def rank_key(e: dict[str, Any]) -> tuple:
    """Best objective first; on a tie (same value to 9 digits) the better other side (EHP for DPS,
    DPS otherwise), then fewer changes."""
    return (-round(e.get("score") or 0.0, 9), -round(e.get("secondary") or 0.0, 9), len(e["combo"]), combo_key(e["combo"]))


def diverse(options: list[Option], baseline: dict[str, Any], objective: str) -> list[Option]:
    """A few options for one slot: the best for each of several reasons, not only the objective."""
    def m(o: Option, k: str) -> float:
        r = (o.entry or {}).get("result") or {}
        if not r.get("ok"):
            return -1e18
        return float((r["metrics"].get(k) or 0.0) - (baseline.get(k) or 0.0))

    criteria: list[Callable[[Option], float]] = [
        lambda o: (o.entry or {}).get("score") or 0.0,
        lambda o: m(o, "dps"), lambda o: m(o, "ehp"), lambda o: m(o, "life"),
        lambda o: m(o, "fire_res") + m(o, "cold_res") + m(o, "lightning_res") + m(o, "chaos_res"),
        lambda o: float(sum(o.flat.values())),
    ]
    picked: list[Option] = []
    for crit in criteria:
        for o in sorted(options, key=lambda o: (-crit(o), o.item_id))[:PER_CRITERION]:
            if o not in picked:
                picked.append(o)
    return picked[:MAX_PER_SLOT]


def equip_order(combo: dict[str, Option], totals: dict[str, Any]) -> dict[str, Any]:
    """Can the new items be put on one at a time? Each requirement is checked without the item's own
    flat attribute bonus (the game counts it only once the item is worn)."""
    if not combo:
        return {"status": "ok", "order": []}
    current = {a: float(totals.get(a) or 0) for a in compare.ATTRS}
    for o in combo.values():
        for a in current:
            current[a] -= o.flat.get(a, 0)
    remaining = dict(combo)
    order = []
    while remaining:
        ready = [s for s, o in remaining.items() if all(current[a] >= o.req.get(a, 0) for a in current)]
        if not ready:
            return {"status": "needs_check", "order": order, "stuck": sorted(remaining[s].name for s in remaining),
                    "note": "these items meet their attribute requirements only with their own bonuses or each "
                            "other's: they may not be wearable (counted from flat attribute lines only)"}
        s = sorted(ready)[0]
        o = remaining.pop(s)
        order.append({"slot": s, "name": o.name})
        for a in current:
            current[a] += o.flat.get(a, 0)
    return {"status": "ok", "order": order}


def _usable_option(o: Option) -> bool:
    """Worth combining: calculated, not blocked by level, and either valid alone or blocked only by
    something another item can fix (attributes, weapon slot rules)."""
    e = o.entry or {}
    r = e.get("result") or {}
    reasons = {p.get("reason") for p in r.get("problems") or []}
    if not r.get("ok"):
        return reasons == {"not_valid_for_slot"}  # e.g. a quiver while a crossbow is worn: needs a bow too
    if "level_too_low" in reasons or e.get("limits"):
        return False
    return bool(e["valid"] or reasons <= {"not_valid_for_slot"})


def optimise_build(conn: sqlite3.Connection, request: dict[str, Any], progress: Callable[[dict[str, Any]], None],
                   cancel: threading.Event, owned: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Search one build. `owned` (equipped entries of another snapshot) replaces the build's own
    gear first, so another build is calculated with the gear the character really has."""
    ctx = compare.Context(conn, request.get("snapshot_id"), request.get("calc"))
    scope = stash.resolve_scope(conn, request.get("scope_id"), request.get("league"))
    objective = request.get("objective") or "balanced"
    if objective not in OBJECTIVES:
        raise ValueError(f"unknown objective {objective}: use dps, balanced or survival")
    constraints = request.get("constraints") or {}
    budget = max(10, min(int(request.get("budget") or DEFAULT_BUDGET), MAX_BUDGET))
    weapon_set = 1 if owned is not None else int(request.get("weapon_set") or 1)
    gear = [SWAP_SLOTS.get(s, s) if weapon_set == 2 else s for s in GEAR_SLOTS]
    locked = set(request.get("locked_slots") or [])
    slots = [s for s in (request.get("slots") or gear) if s in gear and s not in locked]
    max_changes = int(request["max_changes"]) if request.get("max_changes") else None
    if max_changes is not None and max_changes < 1:
        raise ValueError("max_changes must be positive")

    worn = ctx.worn_for(slots)
    base_overrides: list[dict[str, Any]] = []
    if owned is not None:
        mine = {e["slot"]: e for e in owned if e["slot"] in GEAR_SLOTS}
        worn = [e for e in ctx.equipped if e["slot"] not in GEAR_SLOTS] + list(mine.values())
        base_overrides = [{"slot": s, "text": mine[s]["text"]} if s in mine else {"slot": s, "empty": True}
                          for s in GEAR_SLOTS]
    worn_by_slot = {e["slot"]: e for e in worn}
    usable, left_out = compare.candidates(conn, ctx, scope["id"], slots, set(request.get("excluded_items") or []),
                                          weapon_set, worn)
    info: dict[str, Any] = {
        "snapshot": ctx.snapshot_info(), "objective": objective, "constraints": constraints,
        "stash": {"scope_id": scope["id"], "league": scope["league"], "revision": scope["revision"],
                  "confirmed_at": scope["confirmed_at"]},
        "slots": slots, "locked_slots": sorted(locked), "left_out": left_out,
        "engine": {k: ctx.engine.get(k) for k in ("available", "reason", "engine_version")},
        "limitations": LIMITATIONS,
    }
    if not ctx.engine.get("available"):
        return {**info, "status": "engine_unavailable", "reason": ctx.engine.get("reason")}

    with evaluator.acquire(ctx.pob_dir()) as worker:
        session = ctx.session(worker)
        info["setup"] = evaluator.describe_setup(session.info, ctx.cfg)
        wearing = compare.Wearing(session, worn)
        search = Search(session, wearing, worn_by_slot, base_overrides, objective, constraints, budget, progress, cancel)
        search.report(force=True)
        search.run([{}])
        base = search.seen[()]
        if not base["result"].get("ok"):
            raise evaluator.EngineError(base["result"].get("error") or "baseline calculation failed")
        search.baseline = base["result"]["metrics"]
        wearing.set_baseline(search.baseline)
        base.update(score=score(objective, search.baseline, search.baseline),
                    shortfalls=check_constraints(search.baseline, constraints), valid=True)
        base["deficit"] = deficit(base["shortfalls"])
        if base["score"] is None:
            return {**info, "status": "objective_unavailable",
                    "baseline": {"metrics": search.baseline, "skill": base["result"].get("skill")},
                    "reason": f"the main skill shows no {'EHP' if objective == 'survival' else 'DPS'} in Path of "
                              "Building: choose another main skill (socket group) or objective"}

        # 1. every candidate alone
        search.phase = "singles"
        item_info = session.parse_items([c["raw"] for c in usable]) if usable else []
        singles = [Option(c, s, i) for c, i in zip(usable, item_info) for s in c["slots"] if s in slots]
        search.run([{o.slot: o} for o in singles])
        options: dict[str, list[Option]] = {s: [] for s in slots}
        not_combined = []
        for o in singles:
            o.entry = search.seen.get(combo_key({o.slot: o}))
            if o.entry is None:
                not_combined.append({"item_id": o.item_id, "name": o.name, "slot": o.slot, "reason": "budget"})
            elif _usable_option(o):
                options[o.slot].append(o)
            else:
                r = o.entry["result"]
                why = r.get("error") or [p.get("reason") for p in r.get("problems") or []] or o.entry.get("limits")
                not_combined.append({"item_id": o.item_id, "name": o.name, "slot": o.slot, "reason": why})

        # 2. every combination, when they fit in the budget
        search.space = math.prod(len(options[s]) + 1 for s in slots)
        combos: list[dict[str, Option]] | None = None
        if any(o.entry is None for o in singles):
            # Untested items were left out of options, so even the space size is unknown.
            search.space = None
        elif max_changes == 1:
            # The singles phase already covered the entire allowed search.
            search.space = search.evaluated
            combos = []
        elif search.space <= ENUMERATE_LIMIT:
            combos = []
            for pick in itertools.product(*[[None] + options[s] for s in slots]):
                combo = {s: o for s, o in zip(slots, pick) if o is not None}
                ids = [o.item_id for o in combo.values()]
                if len(ids) != len(set(ids)) or mirrored(combo) or (max_changes and len(combo) > max_changes):
                    continue
                combos.append(combo)
            search.space = len(combos)  # distinct sets: one item used once, ring order counted once
            if sum(1 for c in combos if combo_key(c) not in search.seen) > search.left:
                combos = None
        complete = False
        if search.space is None:
            search.mode = "bounded"
            stop_reason = "budget"
        elif combos is not None:
            search.phase = search.mode = "exhaustive"
            search.run(combos)
            complete = all(combo_key(c) in search.seen for c in combos)
            stop_reason = "every combination calculated" if complete else "budget"
        else:
            search.mode = "bounded"
            reduced = {s: diverse(options[s], search.baseline, objective) for s in slots}
            # 3a. pairs: one item may make the other wearable, or both help
            search.phase = "pairs"
            pairs = []
            for i, a in enumerate(slots):
                for b in slots[i + 1:]:
                    for oa in reduced[a]:
                        for ob in reduced[b]:
                            combo = {a: oa, b: ob}
                            if oa.item_id == ob.item_id or mirrored(combo):
                                continue
                            blocked = not oa.entry["valid"] or not ob.entry["valid"]
                            gain = (oa.entry.get("score") or 0.0) + (ob.entry.get("score") or 0.0)
                            if blocked or gain > 2.0:
                                pairs.append((0 if blocked else 1, -gain, combo_key(combo), combo))
            pairs.sort(key=lambda p: p[:3])
            search.run([p[3] for p in pairs[: int(search.left * 0.4)]])
            # 3b. beam: add one change at a time to the best combinations found so far
            search.phase = "beam"
            while search.left > 0:
                before = search.best_key()
                states = sorted((e for e in search.seen.values() if e["result"].get("ok") and e.get("score") is not None),
                                key=lambda e: (0 if e["valid"] else 1, e["deficit"], rank_key(e)))[:BEAM_WIDTH]
                nxt = []
                for st in states:
                    used = {o.item_id for o in st["combo"].values()}
                    for s in slots:
                        if s in st["combo"]:
                            continue
                        for o in reduced[s]:
                            combo = {**st["combo"], s: o}
                            if o.item_id in used or mirrored(combo) or (max_changes and len(combo) > max_changes):
                                continue
                            if combo_key(combo) not in search.seen:
                                nxt.append(combo)
                if not nxt:
                    break
                search.run(nxt)
                if not search.best_key() < before:
                    break
            stop_reason = "budget" if search.left <= 0 else "no further improvement"
        search.phase = "done"
        search.report(force=True)

    entries = [e for e in search.seen.values() if e["combo"]]
    good = sorted((e for e in entries if e["valid"] and not e["shortfalls"] and e.get("score") is not None), key=rank_key)
    top_n = max(1, min(int(request.get("top") or 5), 20))
    proposals = []
    min_gain = float(request.get("min_gain") if request.get("min_gain") is not None else compare.MIN_GAIN)
    # When the current gear misses the thresholds, meeting them is the improvement: such sets are
    # proposed even when the objective is lower than now (marked, so it is never read as a gain).
    fixes_thresholds = bool(base["shortfalls"])
    for e in good:
        below = e["score"] < base["score"] * (1 + min_gain)
        if len(proposals) >= top_n or (below and not fixes_thresholds):
            break
        prop = _proposal(e, base, worn_by_slot)
        if fixes_thresholds:
            prop["meets_thresholds_current_misses"] = True
            if below:
                prop["note"] = "lower objective than the current gear, which misses the thresholds"
        proposals.append(prop)
    proposals.sort(key=lambda p: p["equip_order"]["status"] != "ok")  # certainly wearable first, order kept
    for i, p in enumerate(proposals, 1):
        p["rank"] = i
    complete_ok = complete and search.errors == 0
    out = {
        **info, "status": "done",
        "baseline": {"metrics": search.baseline, "skill": base["result"].get("skill"), "shortfalls": base["shortfalls"]},
        "proposals": proposals,
        "searched": {"candidates": len(usable), "options_per_slot": {s: len(options[s]) for s in slots},
                     "mode": search.mode, "space_size": search.space, "evaluated": search.evaluated,
                     "invalid": search.invalid, "errors": search.errors, "complete": complete, "stop_reason": stop_reason,
                     "not_combined": not_combined[:30]},
        "min_gain": min_gain,
        "claim": "optimal_in_space" if complete_ok else "best_tried",
        "claim_text": ("best possible with the usable stash items in these slots (every combination was calculated)"
                       if complete_ok else "best among the combinations tried, not proven best"),
    }
    if not proposals:
        near = sorted((e for e in entries if e["valid"] and e["shortfalls"] and e.get("score") is not None),
                      key=lambda e: (e["deficit"], rank_key(e)))[:3]
        out["closest_below_thresholds"] = [{**_proposal(e, base, worn_by_slot), "shortfalls": e["shortfalls"]} for e in near]
        out["message"] = ("nothing tried beats the current gear while meeting the thresholds" if not base["shortfalls"]
                          else "the current gear misses the thresholds, and nothing tried meets them")
    return out


def _proposal(e: dict[str, Any], base: dict[str, Any], worn_by_slot: dict[str, dict[str, Any]]) -> dict[str, Any]:
    r = e["result"]
    changes = []
    for s, o in sorted(e["combo"].items()):
        w = worn_by_slot.get(s)
        ch: dict[str, Any] = {"slot": s, "item_id": o.item_id, "name": o.name, "rarity": o.rarity, "tab": o.tab,
                              "replaces": (w["item"].get("name") or w["item"].get("base")) if w else None}
        if o.unsupported:
            ch["unsupported_mods"] = o.unsupported
        changes.append(ch)
    m = r["metrics"]
    out = {"score": e.get("score"), "changes": changes, "metrics": m,
           "diff": {k: v for k, v in evaluator.diff(base["result"]["metrics"], m).items() if v["change"]},
           "skill": r.get("skill"), "equip_order": equip_order(e["combo"], m)}
    worse = compare.build_requirement_note(base["result"], r)
    if worse:
        out["build_requirements_worse"] = worse
    return out


# ---------------------------------------------------------------- build comparison


def _gems(res: builds.Resolver, snap: dict[str, Any]) -> dict[str, str]:
    out = {}
    for g in snap.get("skills") or []:
        if not g.get("enabled", True) or g.get("source"):
            continue  # disabled groups and skills granted by items
        for gem in g["gems"]:
            if gem.get("id") and gem.get("enabled", True):
                out[gem["id"]] = res.gem(gem["id"]) or gem.get("name") or gem["id"]
    return out


def compare_builds(conn: sqlite3.Connection, request: dict[str, Any], progress: Callable[[dict[str, Any]], None],
                   cancel: threading.Event) -> dict[str, Any]:
    """Each PoB build (snapshot) optimised with the same owned gear, stash, objective, thresholds,
    configuration overrides and budget. Guides without a PoB save are described, never ranked."""
    ids = [int(x) for x in request.get("snapshot_ids") or []]
    guide_builds = request.get("guide_builds") or []
    if not ids or (len(ids) < 2 and not guide_builds):
        raise ValueError("give at least two snapshot ids (character history or imported PoB codes), "
                         "or one snapshot id and guide builds")
    owner = character.get_snapshot_row(conn, request.get("character_snapshot_id"))
    owner_snap = character.load_snapshot(owner)
    owned, _ = stash.equipped_items(conn, owner["id"])
    scope = stash.resolve_scope(conn, request.get("scope_id"), request.get("league"))
    bases = itemtext.BaseTypes.load(conn)
    owned_idents = {stash._identity(e["item"]) for e in owned if e["item"].get("rarity") != "NORMAL"}
    for row in conn.execute("SELECT raw FROM stash_items WHERE scope_id=? AND status='available'", (scope["id"],)):
        p = itemtext.parse(row["raw"], bases)
        if p.get("rarity") != "NORMAL":
            owned_idents.add(stash._identity(p))
    calcs = request.get("calcs") or {}
    shared_cfg = (request.get("calc") or {}).get("config") or {}
    res = builds.Resolver(conn)
    char_gems = _gems(res, owner_snap)
    char_nodes = set((owner_snap.get("tree") or {}).get("nodes") or [])

    def notables(node_ids: set[int]) -> list[str]:
        names = []
        for nid in sorted(node_ids):
            prow = res.passive(res.string_id(nid))
            if prow is not None and prow["kind"] in ("notable", "keystone"):
                names.append(prow["name"])
        return names

    results = []
    for n, sid in enumerate(ids):
        if cancel.is_set():
            raise Cancelled()

        def prog(p: dict[str, Any], n: int = n) -> None:
            progress({**p, "build": n + 1, "builds": len(ids)})

        row = character.get_snapshot_row(conn, sid)
        snap = character.load_snapshot(row)
        calc = dict(calcs.get(str(sid)) or {})
        calc["config"] = {**shared_cfg, **(calc.get("config") or {})}
        is_owner = sid == owner["id"]
        out = optimise_build(conn, {**request, "snapshot_id": sid, "calc": calc}, prog, cancel, None if is_owner else owned)
        nodes = set((snap.get("tree") or {}).get("nodes") or [])
        gems = _gems(res, snap)
        build_items = []
        xml = character.snapshot_xml(row)
        if not is_owner and xml:
            for it in pobfile.list_items(xml):
                slot = next((r["slot"] for r in it["references"] if r["active_set"]), None)
                if it["role"] != "equipped" or slot not in GEAR_SLOTS:
                    continue
                p = itemtext.parse_pob(it["text"], bases)
                have = p.get("rarity") != "NORMAL" and stash._identity(p) in owned_idents
                build_items.append({"slot": slot, "name": p.get("name") or p.get("base"), "rarity": p.get("rarity"),
                                    "owned": have})
        best = (out.get("proposals") or [None])[0]
        results.append({
            "snapshot_id": sid, "character": row["character"], "level": snap.get("level"), "class": snap.get("class"),
            "ascendancy": snap.get("ascendancy"), "saved_at": row["saved_at"],
            "gear_used": "its own PoB save" if is_owner else "the gear the character wears, then the stash",
            "optimisation": out,
            "missing_gems": sorted(name for gid, name in gems.items() if gid not in char_gems),
            "passives": {"to_allocate": len(nodes - char_nodes), "to_refund": len(char_nodes - nodes),
                         "notables_to_allocate": notables(nodes - char_nodes)[:25]},
            "build_items_not_owned": [b for b in build_items if not b["owned"]],
            "best_metrics": best["metrics"] if best else (out.get("baseline") or {}).get("metrics"),
        })

    problems = []
    levels = {r["level"] for r in results}
    if len(levels) > 1:
        problems.append(f"different character levels: {sorted(lv for lv in levels if lv is not None)}")
    confs = set()
    for r in results:
        o = r["optimisation"]
        if o.get("status") != "done" or not o.get("setup"):
            problems.append(f"snapshot {r['snapshot_id']}: not calculated ({o.get('status')}: {o.get('reason')})")
            continue
        if not o["proposals"] and o["baseline"]["shortfalls"]:
            problems.append(f"snapshot {r['snapshot_id']}: no tested set meets the requested thresholds")
        confs.add((str(o["setup"].get("resistance_penalty")), str(o["setup"].get("enemy_is_boss"))))
    if len(confs) > 1:
        problems.append("different resistance penalty or enemy settings: give them in the shared configuration (calc.config)")
    objective = request.get("objective") or "balanced"
    side = []
    for r in results:
        m = r["best_metrics"] or {}
        side.append({"snapshot_id": r["snapshot_id"], "skill": (r["optimisation"].get("setup") or {}).get("skill"),
                     "dps": m.get("dps"), "ehp": m.get("ehp"), "life": m.get("life"),
                     "energy_shield": m.get("energy_shield")})

    def value(x: dict[str, Any]) -> float:
        d, e = float(x["dps"] or 0.0), float(x["ehp"] or 0.0)
        return d if objective == "dps" else e if objective == "survival" else math.sqrt(max(d, 0.0) * max(e, 0.0))

    guides = []
    for g in guide_builds:
        try:
            c = character.compare(conn, g, owner_snap.get("level"), owner["character"], sync=False)
            guides.append({"build": c["build"], "stage": c["stage"], "skills": c["skills"],
                           "passives_missing": c["passives"]["missing_from_guide"],
                           "note": "guide without a PoB save: not calculated. Its gear lines are the author's "
                                   "suggestions, not items you own."})
        except LookupError as e:
            guides.append({"build": g, "error": str(e)})
    return {"status": "done", "objective": objective, "builds": results, "comparable": not problems,
            "not_comparable_because": problems, "side_by_side": side,
            "ranking": sorted(side, key=lambda x: -value(x)) if not problems else None,
            "guides": guides, "owned_gear_from": {"snapshot_id": owner["id"], "saved_at": owner["saved_at"]},
            "notes": ["each build uses its own main skill: DPS figures are for those skills",
                      "flasks, charms and jewels stay as saved in each build",
                      "items of another build that you do not own are listed, never treated as owned"]}


# ---------------------------------------------------------------- runs


KINDS = ("upgrades", "optimize", "compare_builds")
_active: dict[int, threading.Thread] = {}
_active_lock = threading.Lock()


TOP_DEFAULT = {"upgrades": 15, "optimize": 5, "compare_builds": 5}


def _prune(value: Any) -> Any:
    """Drop empty values and write whole floats as ints, so equal requests look equal."""
    if isinstance(value, dict):
        out = {str(k): _prune(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != [] and v != {} and v != ""}
    if isinstance(value, list):
        return [_prune(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def normalise_request(kind: str, request: dict[str, Any] | None) -> dict[str, Any]:
    """One spelling for one request, whichever interface sent it (desktop or MCP): defaults
    filled in, empty values dropped, sets sorted. The run cache matches on this."""
    req = _prune(json.loads(json.dumps(request or {})))
    req["objective"] = req.get("objective") or "balanced"
    req["top"] = max(1, min(int(req.get("top") or TOP_DEFAULT[kind]), 20))
    if kind != "upgrades":
        req["budget"] = max(10, min(int(req.get("budget") or DEFAULT_BUDGET), MAX_BUDGET))
    if not req.get("max_changes"):
        req.pop("max_changes", None)
    if "locked_slots" in req:
        req["locked_slots"] = sorted({str(s) for s in req["locked_slots"]})
    if "excluded_items" in req:
        req["excluded_items"] = sorted({int(i) for i in req["excluded_items"]})
    return req


def _request_hash(kind: str, request: dict[str, Any], fp: dict[str, Any]) -> str:
    blob = json.dumps({"k": kind, "r": request, "f": fp, "v": SEARCH_VERSION}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def _fingerprint(conn: sqlite3.Connection, request: dict[str, Any]) -> dict[str, Any]:
    """What a result depends on besides the request: stash revision, snapshots, engine."""
    try:
        scope = stash.resolve_scope(conn, request.get("scope_id"), request.get("league"))
        revision, scope_id = scope["revision"], scope["id"]
    except (LookupError, stash.StashError):
        revision = scope_id = None
    ids = list(request.get("snapshot_ids") or []) or [request.get("snapshot_id")]
    if request.get("snapshot_ids"):
        ids.append(request.get("character_snapshot_id"))
    snaps = []
    for sid in ids:
        try:
            row = character.get_snapshot_row(conn, sid)
            _, xml, sharing = character.effective_snapshot(conn, row)
            digest = evaluator.xml_hash(xml) if sharing["applied"] else row["content_hash"]
            snaps.append([row["id"], digest])
        except LookupError:
            snaps.append([sid, None])
    eng = evaluator.engine_status(conn)
    return {"scope_id": scope_id, "revision": revision, "snapshots": snaps, "engine": eng.get("engine_version")}


def start_run(kind: str, request: dict[str, Any], reuse: bool = True) -> dict[str, Any]:
    """Start a run in a thread of this process and return its row; a finished run with the same
    request, stash revision, snapshot and engine is returned instead when `reuse`."""
    if kind not in KINDS:
        raise ValueError(f"unknown run kind {kind}")
    request = normalise_request(kind, request)  # plain JSON, as stored
    conn = db.connect()
    try:
        mark_interrupted(conn)
        fp = _fingerprint(conn, request)
        config_hash = _request_hash(kind, request, fp)
        if reuse:
            done = conn.execute("SELECT id FROM optimization_runs WHERE kind=? AND config_hash=? AND state='done' "
                                "ORDER BY id DESC LIMIT 1", (kind, config_hash)).fetchone()
            if done:
                return {**get_run(conn, done["id"]), "reused": True}
        first = fp["snapshots"][0] if fp["snapshots"] else [None, None]
        with _active_lock:  # registered before anyone can see the row as orphaned
            with conn:
                run_id = conn.execute(
                    "INSERT INTO optimization_runs(kind, scope_id, revision, snapshot_id, snapshot_hash, config_hash, "
                    "engine_version, state, progress, request, owner_pid, heartbeat_at, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (kind, fp["scope_id"], fp["revision"], first[0], first[1], config_hash, fp["engine"], "running",
                     db.pack({"phase": "starting"}), db.pack(request), os.getpid(), _now(), _now())).lastrowid
            t = threading.Thread(target=_execute, args=(run_id, kind, request), daemon=True, name=f"poe2c-run-{run_id}")
            _active[run_id] = t
        t.start()
        return get_run(conn, run_id)
    finally:
        conn.close()


def _execute(run_id: int, kind: str, request: dict[str, Any]) -> None:
    cancel = threading.Event()
    last = [0.0]
    conn = db.connect()

    def progress(p: dict[str, Any]) -> None:
        now = time.monotonic()
        if now - last[0] < 0.4 and p.get("phase") != "done":
            return
        last[0] = now
        with conn:
            conn.execute("UPDATE optimization_runs SET progress=?, heartbeat_at=? WHERE id=?", (db.pack(p), _now(), run_id))
        flag = conn.execute("SELECT cancel_requested FROM optimization_runs WHERE id=?", (run_id,)).fetchone()
        if flag and flag[0]:
            cancel.set()

    state, result, error = "done", None, None
    try:
        if kind == "optimize":
            result = optimise_build(conn, request, progress, cancel)
        elif kind == "upgrades":
            result = compare.find_upgrades(conn, request, progress, cancel)
        else:
            result = compare_builds(conn, request, progress, cancel)
    except (Cancelled, evaluator.EngineCancelled):
        state, error = "cancelled", "cancelled"
    except (evaluator.EngineError, LookupError, ValueError, stash.StashError) as e:
        state, error = "failed", str(e)
    except Exception as e:  # keep the run row truthful even on unexpected errors
        state, error = "failed", f"{type(e).__name__}: {e}"
    try:
        with conn:
            conn.execute("UPDATE optimization_runs SET state=?, result=?, finished_at=?, heartbeat_at=?, progress=? WHERE id=?",
                         (state, db.pack(result) if result is not None else None, _now(), _now(),
                          db.pack({"phase": state, **({"error": error} if error else {})}), run_id))
    finally:
        conn.close()
        with _active_lock:
            _active.pop(run_id, None)


def wait(run_id: int, seconds: float) -> None:
    """Wait for a run of this process to finish, at most `seconds`."""
    with _active_lock:
        t = _active.get(int(run_id))
    if t is not None and seconds > 0:
        t.join(timeout=seconds)


def mark_interrupted(conn: sqlite3.Connection) -> int:
    """Runs whose owner stopped (process gone, or silent for too long) are marked interrupted."""
    rows = conn.execute("SELECT id, owner_pid, heartbeat_at FROM optimization_runs WHERE state='running'").fetchall()
    cutoff = (datetime.now(timezone.utc) - HEARTBEAT * 4).isoformat(timespec="seconds")
    n = 0
    for r in rows:
        if r["owner_pid"] == os.getpid():
            with _active_lock:
                alive = r["id"] in _active
        else:
            alive = (r["heartbeat_at"] or "") >= cutoff and _pid_alive(r["owner_pid"])
        if not alive:
            with conn:
                n += conn.execute("UPDATE optimization_runs SET state='interrupted', finished_at=? WHERE id=? AND state='running'",
                                  (_now(), r["id"])).rowcount
    return n


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def get_run(conn: sqlite3.Connection, run_id: int, include_result: bool = True) -> dict[str, Any]:
    mark_interrupted(conn)
    row = conn.execute("SELECT * FROM optimization_runs WHERE id=?", (int(run_id),)).fetchone()
    if row is None:
        raise LookupError(f"no run {run_id}")
    progress = db.unpack(row["progress"]) if row["progress"] else None
    view: dict[str, Any] = {"run_id": row["id"], "kind": row["kind"], "state": row["state"],
                            "created_at": row["created_at"], "finished_at": row["finished_at"],
                            "progress": progress, "cancel_requested": bool(row["cancel_requested"])}
    if row["state"] == "failed" and progress:
        view["error"] = progress.get("error")
    if row["state"] == "interrupted":
        view["error"] = "the program that ran this search stopped before it finished"
    if include_result and row["result"] is not None:
        view["result"] = db.unpack(row["result"])
    request = db.unpack(row["request"]) if row["request"] else {}
    view["request"] = request
    now_fp = _fingerprint(conn, request)
    reasons = []
    if row["revision"] is not None and now_fp["revision"] is not None and now_fp["revision"] != row["revision"]:
        reasons.append("the stash changed since this run")
    if row["snapshot_hash"] and now_fp["snapshots"] and now_fp["snapshots"][0][1] != row["snapshot_hash"]:
        reasons.append("the PoB save or shared slot settings changed")
    if row["engine_version"] and now_fp["engine"] and now_fp["engine"] != row["engine_version"]:
        reasons.append("Path of Building or the calculation adapter changed")
    if reasons:
        view["stale"] = reasons
    return view


def cancel_run(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    with conn:
        n = conn.execute("UPDATE optimization_runs SET cancel_requested=1 WHERE id=? AND state='running'", (int(run_id),)).rowcount
    view = get_run(conn, run_id, include_result=False)
    view["cancel_sent"] = bool(n)
    return view


def list_runs(conn: sqlite3.Connection, kind: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    mark_interrupted(conn)
    rows = conn.execute("SELECT id, kind, state, created_at, finished_at FROM optimization_runs "
                        "WHERE (? IS NULL OR kind=?) ORDER BY id DESC LIMIT ?", (kind, kind, int(limit))).fetchall()
    return [{"run_id": r["id"], "kind": r["kind"], "state": r["state"], "created_at": r["created_at"],
             "finished_at": r["finished_at"]} for r in rows]


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    mark_interrupted(conn)
    counts = {r["state"]: r["n"] for r in conn.execute("SELECT state, count(*) n FROM optimization_runs GROUP BY state")}
    return {"runs": counts, "cached_calculations": conn.execute("SELECT count(*) FROM calc_cache").fetchone()[0],
            "recent": list_runs(conn, limit=3)}
