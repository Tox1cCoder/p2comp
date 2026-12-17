"""Battle Optimizer (Trận đánh): the service shared by the desktop window and the MCP server.

- Catalog: campaign_data/battlefield-<patch>.json, from PoE2DB with sources and check date, offline.
  Battle names, acts and progress come from the campaign catalog of the same patch; the file adds
  troop types and per-battle reference values (`catalog_supply`, `catalog_power`, enemy lineup).
  Those values are references: never the Attack threshold nor the enemy Power of a battle.
- Preparation: what the player reads on the battle screen before placing troops (required Power,
  enemy Power, tray and deployed Power, Supplies, Siege Weapon, empty field, slots). NULL = unknown.
- Recommendation: which whole cards to keep, bring in from Reserve and send back (formation.search),
  with a status: `ready` (eligible under confirmed conditions), `draft` (evidence missing: `needs`
  lists it) or `blocked` (a proven obstacle). Eligible to Attack does not mean the battle is won.

Nothing here writes campaign progress or the player's army: computing never changes saved troops.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from functools import lru_cache
from importlib import resources
from typing import Any

from . import army, battlefield_db, campaign, formation

STATUSES = ("ready", "draft", "blocked")
# What the player can be asked to confirm (status draft) or what blocks the battle (status blocked).
NEEDS = ("required_power", "supplies", "requires_siege", "siege_ready", "field_empty", "field_not_empty",
         "field_conflict", "capacity", "army", "roster_link", "roster_confirmation", "roster_scope",
         "tray_mismatch", "tray_power_mismatch", "confirm_power", "unknown_power", "reserve_incomplete",
         "search_incomplete", "min_reserve_unknown")
BLOCKERS = ("supplies_short", "siege_missing", "no_plan")
PREP_INTS = ("required_power", "enemy_power", "tray_power", "deployed_power", "supplies_required",
             "supplies_available", "capacity")
PREP_FLAGS = ("requires_siege", "siege_ready", "field_empty")
MAX_SECONDS = 20.0
MAX_STATES = 2_000_000


class BattlefieldError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ready(conn: sqlite3.Connection) -> None:
    battlefield_db.ensure(conn)


# ---------------------------------------------------------------- catalog


def validate_catalog(data: dict[str, Any]) -> list[str]:
    errors = []
    for key in ("battlefield_version", "patch", "checked", "sources", "battles", "troops"):
        if key not in data:
            errors.append(f"missing {key}")
    keys = [t.get("key") for t in data.get("troops", [])]
    if len(keys) != len(set(keys)):
        errors.append("duplicate troop keys")
    ids = [b.get("objective_id") for b in data.get("battles", [])]
    if len(ids) != len(set(ids)):
        errors.append("duplicate battle ids")
    for b in data.get("battles", []):
        for e in b.get("enemies", []):
            if e.get("troop_key") not in keys:
                errors.append(f"{b.get('objective_id')}: unknown enemy troop {e.get('troop_key')}")
    if set(ids) & set(data.get("excluded_objectives", [])):
        errors.append("a battle is also excluded")
    return errors


@lru_cache(maxsize=None)
def _load(patch: str) -> dict[str, Any] | None:
    try:
        text = resources.files("poe2c.campaign_data").joinpath(f"battlefield-{patch}.json").read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return None
    data = json.loads(text)
    errors = validate_catalog(data)
    if errors:
        raise BattlefieldError(f"battlefield catalog {patch} is invalid: {'; '.join(errors[:5])}")
    return data


def load_catalog(patch: str | None) -> dict[str, Any] | None:
    """The battlefield catalog of a patch, or None when the app has none for it."""
    return _load(patch) if patch else None


def troop_index(patch: str | None) -> dict[str, dict[str, Any]]:
    cat = load_catalog(patch)
    return {t["key"]: t for t in cat["troops"]} if cat else {}


def catalog_meta(cat: dict[str, Any] | None) -> dict[str, Any] | None:
    if cat is None:
        return None
    return {"battlefield_version": cat["battlefield_version"], "patch": cat["patch"], "checked": cat["checked"],
            "sources": cat["sources"], "notes": cat.get("notes", []), "troops": len(cat["troops"]),
            "battles": len(cat["battles"]), "excluded_objectives": cat.get("excluded_objectives", []),
            "excluded_reason": cat.get("excluded_reason")}


def troops(patch: str | None) -> list[dict[str, Any]]:
    cat = load_catalog(patch)
    return list(cat["troops"]) if cat else []


def _battle_view(b: dict[str, Any], ev: campaign.Evaluation | None, troops_by_key: dict[str, dict]) -> dict[str, Any]:
    o = ev.objective(b["objective_id"]) if ev and b["objective_id"] in ev.idx["objectives"] else None
    return {
        "objective_id": b["objective_id"], "name": o["name"] if o else b["objective_id"], "act": b["act"],
        "in_campaign_catalog": o is not None, "area_ids": o["area_ids"] if o else [],
        "areas": o["areas"] if o else [], "state": o["state"] if o else None,
        "attempts": o["attempts"] if o else None,
        "catalog_supply": b["catalog_supply"], "catalog_power": b["catalog_power"],
        "enemies": [{"troop_key": e["troop_key"], "name": troops_by_key[e["troop_key"]]["name"],
                     "count": e["count"], "unit_power": troops_by_key[e["troop_key"]]["unit_power"]}
                    for e in b["enemies"]],
    }


def battle_list(conn: sqlite3.Connection, scope_id: int | None = None, **who: Any) -> dict[str, Any]:
    """Acts and their army battles for the scope's patch, with campaign progress. Every act also
    offers an 'other battle' entry (custom name); Blood Basin quests without a battle are left out."""
    _ready(conn)
    ev = campaign.evaluate(conn, scope_id, who.get("character_name"), who.get("league"))
    cat = load_catalog(ev.scope["patch"])
    by_key = {t["key"]: t for t in cat["troops"]} if cat else {}
    battles = [_battle_view(b, ev, by_key) for b in (cat["battles"] if cat else [])]
    acts = []
    for a in ev.catalog.get("acts", []):
        mine = sorted((b for b in battles if b["act"] == a["act"]), key=lambda b: b["name"])
        acts.append({"act": a["act"], "name": a.get("name"), "battles": mine})
    return {"scope": _scope_view(ev.scope), "catalog": catalog_meta(cat), "acts": acts,
            "custom_allowed": True,
            "coverage_note": "22 named battles in Acts 1-5 in the 1.0 data; other battles (e.g. Act 6) are not "
                             "verified: use 'other battle'." if cat else "no battle catalog for this patch: "
                             "use 'other battle'."}


def _scope_view(scope: sqlite3.Row) -> dict[str, Any]:
    return {"id": scope["id"], "character": scope["character"], "league": scope["league"], "patch": scope["patch"]}


def battle_info(patch: str | None, objective_id: str) -> dict[str, Any] | None:
    cat = load_catalog(patch)
    if not cat:
        return None
    return next((b for b in cat["battles"] if b["objective_id"] == objective_id), None)


# ---------------------------------------------------------------- preparations


def _flag(v: Any) -> bool | None:
    return None if v is None else bool(v)


def prep_view(row: sqlite3.Row) -> dict[str, Any]:
    out = {k: row[k] for k in ("id", "scope_id", "objective_id", "custom_name", "act", "revision", "roster_id",
                               *PREP_INTS, "note", "created_at", "updated_at")}
    for k in PREP_FLAGS:
        out[k] = _flag(row[k])
    out["tray"] = json.loads(row["tray"]) if row["tray"] else None
    out["min_reserve"] = json.loads(row["min_reserve"]) if row["min_reserve"] else []
    return out


def prep_row(conn: sqlite3.Connection, prep_id: int) -> sqlite3.Row:
    _ready(conn)
    row = conn.execute("SELECT * FROM battle_preps WHERE id=?", (int(prep_id),)).fetchone()
    if row is None:
        raise LookupError(f"no battle preparation with id {prep_id}")
    return row


def _clean_min_reserve(items: Any, troops_by_key: dict[str, dict]) -> list[dict[str, Any]]:
    out = []
    for i, m in enumerate(items or []):
        key = (m.get("troop_key") or "").strip() or None
        custom = (m.get("custom_name") or "").strip() or None
        if key is not None and key not in troops_by_key:
            raise BattlefieldError(f"minimum Reserve {i + 1}: unknown troop type {key!r}")
        if key is None and custom is None:
            raise BattlefieldError(f"minimum Reserve {i + 1}: choose a troop type")
        qty = army._int_or_none(m.get("quantity"), f"minimum Reserve {i + 1} quantity", 1)
        if qty is None:
            continue
        out.append({"troop_key": key, "custom_name": None if key else custom,
                    "variant": (m.get("variant") or "").strip(), "quantity": qty})
    return out


def _clean_prep(conn: sqlite3.Connection, scope: sqlite3.Row, data: dict[str, Any]) -> dict[str, Any]:
    cat = load_catalog(scope["patch"])
    oid = (data.get("objective_id") or "").strip() or None
    custom = army._text(data.get("custom_name"), "battle name")
    act = army._int_or_none(data.get("act"), "act", 1)
    if oid is not None:
        if cat and oid in cat.get("excluded_objectives", []):
            raise BattlefieldError(f"{oid} is a quest without an army battle")
        b = battle_info(scope["patch"], oid)
        if b is None:
            raise BattlefieldError(f"{oid} is not an army battle of patch {scope['patch']}: use 'other battle'")
        act, custom = b["act"], None
    elif not custom:
        raise BattlefieldError("choose a battle or type the name of another battle")
    out: dict[str, Any] = {"objective_id": oid, "custom_name": custom, "act": act}
    for k in PREP_INTS:
        out[k] = army._int_or_none(data.get(k), k.replace("_", " "))
    for k in PREP_FLAGS:
        out[k] = army._tri(data.get(k))
    tray = data.get("tray")
    if tray in (None, "", []):
        out["tray"] = None
    else:
        if not isinstance(tray, list) or len(tray) > 40:
            raise BattlefieldError("tray must be a list of at most 40 card quantities")
        out["tray"] = json.dumps([army._int_or_none(q, "tray quantity", 1) for q in tray])
    out["min_reserve"] = json.dumps(_clean_min_reserve(data.get("min_reserve"), troop_index(scope["patch"])))
    out["note"] = army._text(data.get("note"), "note", 500)
    roster_id = data.get("roster_id")
    if roster_id is not None:
        roster = army.roster_row(conn, int(roster_id))
        if roster["scope_id"] != scope["id"]:
            raise BattlefieldError("this army belongs to another character or league")
        out["roster_id"] = roster["id"]
    else:
        out["roster_id"] = None
    return out


def save_prep(conn: sqlite3.Connection, scope_id: int, data: dict[str, Any]) -> dict[str, Any]:
    """Create a preparation (no prep_id) or save a new revision of one. data: prep_id, base_revision,
    objective_id or custom_name + act, the PREP_INTS and PREP_FLAGS fields, tray, min_reserve,
    roster_id (the army the player confirmed for this preparation), note."""
    _ready(conn)
    scope = campaign.get_scope(conn, int(scope_id))
    clean = _clean_prep(conn, scope, data)
    now = _now()
    cols = list(clean)
    with conn:
        if data.get("prep_id") is None:
            cur = conn.execute(
                f"INSERT INTO battle_preps(scope_id, {', '.join(cols)}, revision, created_at, updated_at) "
                f"VALUES(?, {', '.join('?' for _ in cols)}, 1, ?, ?)", (scope["id"], *clean.values(), now, now))
            prep_id = cur.lastrowid
        else:
            row = prep_row(conn, int(data["prep_id"]))
            if row["scope_id"] != scope["id"]:
                raise BattlefieldError("this preparation belongs to another character or league")
            base = data.get("base_revision")
            if base is None or int(base) != row["revision"]:
                raise army.RevisionConflict(f"the preparation changed since it was opened (revision "
                                            f"{row['revision']} now, {base} edited): open it again")
            conn.execute(f"UPDATE battle_preps SET {', '.join(f'{c}=?' for c in cols)}, revision=revision+1, "
                         f"updated_at=? WHERE id=?", (*clean.values(), now, row["id"]))
            prep_id = row["id"]
    return prep_view(prep_row(conn, prep_id))


def list_preps(conn: sqlite3.Connection, scope_id: int, objective_id: str | None = None,
               custom_name: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    _ready(conn)
    if objective_id:
        rows = conn.execute("SELECT * FROM battle_preps WHERE scope_id=? AND objective_id=? "
                            "ORDER BY updated_at DESC, id DESC LIMIT ?", (scope_id, objective_id, limit))
    elif custom_name:
        rows = conn.execute("SELECT * FROM battle_preps WHERE scope_id=? AND objective_id IS NULL AND custom_name=? "
                            "ORDER BY updated_at DESC, id DESC LIMIT ?", (scope_id, custom_name, limit))
    else:
        rows = conn.execute("SELECT * FROM battle_preps WHERE scope_id=? ORDER BY updated_at DESC, id DESC LIMIT ?",
                            (scope_id, limit))
    return [prep_view(r) for r in rows]


# ---------------------------------------------------------------- recommendation


def _cards(stacks: list[dict[str, Any]]) -> list[formation.Card]:
    return [formation.Card(id=s["stack_id"], compartment=s["compartment"], power=s["power"],
                           verified=bool(s["verified"]), locked=s["locked"], kind=s["kind"], quantity=s["quantity"])
            for s in stacks]


def _need(code: str, **detail: Any) -> dict[str, Any]:
    return {"code": code, **detail}


def _conditions(prep: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    """(needs, blockers) from the battle conditions alone."""
    needs, blockers = [], []
    req, avail = prep["supplies_required"], prep["supplies_available"]
    if req is None or avail is None:
        needs.append(_need("supplies", missing=[k for k in ("supplies_required", "supplies_available")
                                                if prep[k] is None]))
    elif avail < req:
        blockers.append(_need("supplies_short", required=req, available=avail, short=req - avail))
    if prep["requires_siege"] is None:
        needs.append(_need("requires_siege"))
    elif prep["requires_siege"]:
        if prep["siege_ready"] is None:
            needs.append(_need("siege_ready"))
        elif not prep["siege_ready"]:
            blockers.append(_need("siege_missing"))
    if prep["field_empty"] is None:
        needs.append(_need("field_empty"))
    elif not prep["field_empty"]:
        needs.append(_need("field_not_empty", deployed_power=prep["deployed_power"]))
    elif prep["deployed_power"]:
        needs.append(_need("field_conflict", deployed_power=prep["deployed_power"]))
    return needs, blockers


def _cross_checks(prep: dict[str, Any], army_view: dict[str, Any], active: list[dict]) -> list[dict]:
    """The tray of the battle screen against Your Army of the record (only on an empty field)."""
    needs = []
    if not prep["field_empty"]:
        return needs
    tray = prep["tray"]
    if tray:
        mine = sorted(s["quantity"] for s in active if s["quantity"] is not None)
        unknown = sum(1 for s in active if s["quantity"] is None)
        theirs = sorted(q for q in tray if q is not None)
        if len(tray) != len(active) or (not unknown and mine != theirs):
            needs.append(_need("tray_mismatch", tray_cards=len(tray), tray_quantity=sum(theirs),
                               army_cards=len(active), army_quantity=sum(mine)))
    power = army_view["totals"]["army"]
    if prep["tray_power"] is not None and power["power_unknown_cards"] == 0 \
            and power["power_known"] != prep["tray_power"]:
        needs.append(_need("tray_power_mismatch", tray_power=prep["tray_power"], army_power=power["power_known"]))
    return needs


def _card_line(s: dict[str, Any], reason: str) -> dict[str, Any]:
    return {"stack_id": s["stack_id"], "name": s["name"], "variant": s["variant"], "quantity": s["quantity"],
            "power": s["power"], "verified": s["verified"], "power_source": s["power_source"],
            "from": s["compartment"], "position": s["position"], "locked": s["locked"], "reason": reason}


def _reserve_left(stacks: list[dict], active: set[str]) -> dict[str, Any]:
    left = [s for s in stacks if s["stack_id"] not in active]
    kinds: dict[str, dict[str, Any]] = {}
    for s in left:
        k = kinds.setdefault(s["kind"], {"kind": s["kind"], "name": s["name"], "variant": s["variant"], "cards": 0,
                                         "quantity": 0, "quantity_unknown": False})
        k["cards"] += 1
        k["quantity"] += s["quantity"] or 0
        k["quantity_unknown"] |= s["quantity"] is None
    return {"cards": len(left), "quantity": sum(s["quantity"] or 0 for s in left),
            "stacks": [s["stack_id"] for s in left], "by_kind": sorted(kinds.values(), key=lambda k: k["name"])}


def _plan_view(plan: dict[str, Any], stacks: list[dict], required: int, enemy: int | None) -> dict[str, Any]:
    by_id = {s["stack_id"]: s for s in stacks}
    keep = [_card_line(by_id[i], "locked" if by_id[i]["locked"] else "kept") for i in plan["keep"]]
    bring = [_card_line(by_id[i], "adds_power") for i in plan["bring_in"]]
    back = [_card_line(by_id[i], "locked" if by_id[i]["locked"] else "returns_to_reserve")
            for i in plan["send_back"]]
    after = plan["power_known"]
    return {**plan, "keep": keep, "bring_in": bring, "send_back": back, "power_after": after,
            "shortfall": max(0, required - after), "enemy_power": enemy,
            "vs_enemy": None if enemy is None else after - enemy,
            "reserve_after": _reserve_left(stacks, set(plan["active"]))}


def _min_reserve_map(prep: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for m in prep["min_reserve"]:
        k = army.kind_key(m["troop_key"], m.get("custom_name"), m.get("variant"))
        out[k] = out.get(k, 0) + m["quantity"]
    return out


def _search_needs(res: dict[str, Any], reserve_complete: bool | None, capacity: int, locked_army: int) -> list[dict]:
    needs = []
    cov = res["coverage"]
    if not cov["complete"]:
        needs.append(_need("search_incomplete", stop_reason=cov["stop_reason"], examined=cov["examined"]))
    if res["best"] is None:
        if res["undetermined"]:
            needs.append(_need("unknown_power"))
        if reserve_complete is not True and capacity > locked_army:
            needs.append(_need("reserve_incomplete"))
        if res["min_reserve_unproven"]:
            needs.append(_need("min_reserve_unknown"))
    return needs


def _recommend_core(prep: dict[str, Any], army_view: dict[str, Any], linked: bool,
                    limits: formation.Limits) -> dict[str, Any]:
    stacks = army_view["stacks"]
    rev = army_view["revision"]
    active = [s for s in stacks if s["compartment"] == "army"]
    needs, blockers = _conditions(prep)
    if not linked:
        needs.append(_need("roster_link"))
    if rev["confirmation"] != "confirmed":
        needs.append(_need("roster_confirmation"))
    needs += _cross_checks(prep, army_view, active)
    capacity = prep["capacity"] if prep["capacity"] is not None else rev["capacity"]
    if capacity is None:
        capacity = len(active)
        needs.append(_need("capacity", assumed=capacity))
    required = prep["required_power"]
    out: dict[str, Any] = {"capacity": capacity, "required_power": required, "enemy_power": prep["enemy_power"],
                           "power_before": army_view["totals"]["army"]["power_known"], "plan": None, "search": None}
    if required is None:
        needs.insert(0, _need("required_power"))
        return {**out, "needs": needs, "blockers": blockers}
    res = formation.search(_cards(stacks), capacity, required, _min_reserve_map(prep), limits)
    out["search"] = {**res["coverage"], "undetermined": res["undetermined"]}
    out["current_eligible"] = res["current"]["eligible"]
    locked_army = sum(1 for s in active if s["locked"])
    needs += _search_needs(res, rev["reserve_complete"], capacity, locked_army)
    if res["best"] is not None:
        plan = _plan_view(res["best"], stacks, required, prep["enemy_power"])
        unverified = [s["stack_id"] for s in stacks if s["stack_id"] in plan["active"] and not s["verified"]
                      and s["power"] is not None]
        if unverified:
            needs.append(_need("confirm_power", stack_ids=unverified))
        out["plan"] = plan
    elif not [n for n in needs if n["code"] in ("search_incomplete", "unknown_power", "reserve_incomplete",
                                                "min_reserve_unknown")]:
        blockers.append(_need("no_plan", best_power=_best_possible(stacks, capacity)))
    return {**out, "needs": needs, "blockers": blockers}


def _best_possible(stacks: list[dict], capacity: int) -> int:
    """Known Power of the strongest cards that may be in Your Army (ignores min Reserve): a hint."""
    locked_in = [s["power"] or 0 for s in stacks if s["locked"] and s["compartment"] == "army"]
    free = sorted((s["power"] or 0 for s in stacks if not s["locked"]), reverse=True)
    return sum(locked_in) + sum(free[:max(0, capacity - len(locked_in))])


def _status(core: dict[str, Any]) -> str:
    if core["blockers"]:
        return "blocked"
    return "ready" if core["plan"] is not None and not core["needs"] else "draft"


def recommend(conn: sqlite3.Connection, prep_id: int, roster_id: int | None = None,
              limits: formation.Limits | None = None, save: bool = False) -> dict[str, Any]:
    """Recommend card moves for a preparation. roster_id: the army to use (default: the one linked to
    the preparation, else the character's latest army, which then needs the player's confirmation).
    save=True keeps the result for the desktop (MCP calls never save)."""
    _ready(conn)
    prep_r = prep_row(conn, prep_id)
    prep = prep_view(prep_r)
    scope = campaign.get_scope(conn, prep["scope_id"])
    base = {"prep": prep, "scope": _scope_view(scope), "computed_at": _now(),
            "basis": {"prep_id": prep["id"], "prep_revision": prep["revision"]},
            "note": "Eligible to Attack is not a prediction of victory. Enemy Power is only compared."}
    chosen = roster_id if roster_id is not None else prep["roster_id"]
    roster = army.roster_row(conn, chosen) if chosen is not None else army.latest_roster(conn, scope["id"])
    if roster is None:
        return {**base, "status": "draft", "needs": [_need("army")], "blockers": [], "plan": None}
    if roster["scope_id"] != scope["id"]:
        return {**base, "status": "draft", "needs": [_need("roster_scope", roster_id=roster["id"])],
                "blockers": [], "plan": None}
    army_view = army.view(conn, roster)
    if army_view["revision"] is None:
        return {**base, "status": "draft", "needs": [_need("army")], "blockers": [], "plan": None}
    core = _recommend_core(prep, army_view, prep["roster_id"] == roster["id"], limits or formation.Limits(
        max_states=MAX_STATES, seconds=MAX_SECONDS))
    result = {**base, **core, "status": _status(core),
              "basis": {**base["basis"], "roster_id": roster["id"],
                        "roster_revision": army_view["revision"]["revision"],
                        "catalog": (load_catalog(scope["patch"]) or {}).get("battlefield_version")},
              "army_warnings": army_view["warnings"]}
    if save:
        with conn:
            cur = conn.execute("INSERT INTO battle_recommendations(prep_id, prep_revision, roster_id, roster_revision, "
                               "created_at, result) VALUES(?,?,?,?,?,?)",
                               (prep["id"], prep["revision"], roster["id"], army_view["revision"]["revision"],
                                result["computed_at"], json.dumps(result, ensure_ascii=False)))
        result["id"] = cur.lastrowid
    return result


def last_recommendation(conn: sqlite3.Connection, prep_id: int) -> dict[str, Any] | None:
    """The latest saved result of a preparation, with `stale` when the army or the conditions changed."""
    _ready(conn)
    row = conn.execute("SELECT * FROM battle_recommendations WHERE prep_id=? ORDER BY id DESC LIMIT 1",
                       (int(prep_id),)).fetchone()
    if row is None:
        return None
    result = json.loads(row["result"])
    prep = prep_row(conn, prep_id)
    why = []
    if prep["revision"] != row["prep_revision"]:
        why.append("conditions_changed")
    roster = conn.execute("SELECT * FROM army_rosters WHERE id=?", (row["roster_id"],)).fetchone() \
        if row["roster_id"] is not None else None
    if roster is None or roster["current_revision"] != row["roster_revision"]:
        why.append("army_changed")
    if prep["roster_id"] is not None and prep["roster_id"] != row["roster_id"]:
        why.append("other_army_linked")
    return {**result, "id": row["id"], "stale": bool(why), "stale_reasons": why}


def get_battlefield(conn: sqlite3.Connection, scope_id: int | None = None, objective_id: str | None = None,
                    prep_id: int | None = None, custom_name: str | None = None, **who: Any) -> dict[str, Any]:
    """One battle for a character: catalog values, progress, saved preparations (latest first), the
    army summary and the latest saved recommendation (stale when anything changed since)."""
    _ready(conn)
    if prep_id is not None:
        prep = prep_view(prep_row(conn, prep_id))
        scope_id, objective_id, custom_name = prep["scope_id"], prep["objective_id"], prep["custom_name"]
    ev = campaign.evaluate(conn, scope_id, who.get("character_name"), who.get("league"))
    scope = ev.scope
    cat = load_catalog(scope["patch"])
    battle = None
    if objective_id:
        b = battle_info(scope["patch"], objective_id)
        if b is None:
            raise LookupError(f"{objective_id} is not an army battle of patch {scope['patch']}")
        battle = _battle_view(b, ev, {t["key"]: t for t in cat["troops"]})
    elif not custom_name:
        raise BattlefieldError("choose a battle (objective_id) or a preparation, or name another battle")
    preps = list_preps(conn, scope["id"], objective_id, custom_name)
    current = next((p for p in preps if p["id"] == prep_id), None) if prep_id is not None else (
        preps[0] if preps else None)
    army_now = army.get_army(conn, scope["id"])
    return {"scope": _scope_view(scope), "catalog": catalog_meta(cat), "battle": battle,
            "custom_name": None if battle else custom_name, "preparations": preps, "preparation": current,
            "army": {"roster": army_now["roster"], "revision": army_now["revision"], "totals": army_now["totals"],
                     "warnings": army_now["warnings"]},
            "recommendation": last_recommendation(conn, current["id"]) if current else None,
            "reference_note": "catalog_supply and catalog_power are PoE2DB references, not the Attack threshold "
                              "or the enemy Power: confirm each value on the battle screen."}


# ---------------------------------------------------------------- cancellable runs (desktop)

_JOBS: dict[str, threading.Event] = {}
_JOBS_LOCK = threading.Lock()


def start_job(token: str) -> threading.Event:
    with _JOBS_LOCK:
        event = _JOBS[token] = threading.Event()
    return event


def cancel_job(token: str) -> bool:
    with _JOBS_LOCK:
        event = _JOBS.get(token)
    if event is None:
        return False
    event.set()
    return True


def end_job(token: str) -> None:
    with _JOBS_LOCK:
        _JOBS.pop(token, None)
