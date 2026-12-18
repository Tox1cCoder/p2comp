"""Campaign Progress Tracker (Tiến độ): the service the desktop window and the MCP server share.

Progress is kept per profile, character and league (a scope) and compared with the catalog of the
scope's game patch (poe2c/campaign_data). Evidence comes from three places:
- Client.txt events of the play sessions the player assigned to the scope (campaign_log). They only
  prove that an area loaded, plus level-up lines for the character level.
- Observations the player confirmed: manual entries and corrections (and screenshot results kept from
  versions that read screenshots).
- The PoB quest configuration, when the player selects which enabled bonuses to record.
campaign_progress turns the evidence into states, rewards and next actions; this module selects,
filters and pages them. No result ever carries raw log lines, seeds or chat.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from . import campaign_data, campaign_db, campaign_log, campaign_progress, character, db, stash
from .campaign_contracts import CATEGORIES, EVIDENCE_KINDS, EVIDENCE_SOURCES, REWARD_TYPES, STATES

PROFILE = "default"
DEFAULT_LIMIT = 25
MAX_LIMIT = 200
DONE_STATES = {"completed", "reward_pending", "reward_claimed"}
GAP_STATES = {"confirmed_missing", "reward_pending", "needs_verification"}
BOSS_CATEGORIES = ("boss", "optional_encounter")
QUEST_CATEGORIES = ("story_quest", "side_quest")
CORRECTIONS: dict[str, list[str]] = {
    # what the player says -> the evidence kinds it records (is_correction = 1)
    "completed": ["completed"],
    "not_completed": ["not_completed"],
    "in_progress": ["in_progress"],
    "victory": ["victory"],
    "defeat": ["defeat"],
    "reward_claimed": ["completed", "reward_claimed"],
    "reward_not_claimed": ["reward_not_claimed"],
}


class CampaignError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ready(conn: sqlite3.Connection) -> None:
    campaign_db.ensure(conn)


# ---------------------------------------------------------------- scopes


def _scope_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in ("id", "profile", "character", "league", "patch", "catalog_version", "current_act",
                                 "created_at", "updated_at")}


def list_scopes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    _ready(conn)
    rows = conn.execute("SELECT * FROM campaign_scopes ORDER BY updated_at DESC, id DESC").fetchall()
    return [_scope_dict(r) for r in rows]


def _default_character(conn: sqlite3.Connection) -> str | None:
    return db.get_meta(conn, "character_name")


def _default_league(conn: sqlite3.Connection) -> str | None:
    try:
        return stash.current_league(conn)
    except LookupError:
        return None


def get_scope(conn: sqlite3.Connection, scope_id: int | None = None, character_name: str | None = None,
              league: str | None = None, create: bool = False) -> sqlite3.Row:
    """A scope by id, or by character and league (defaults: the followed character, the current league)."""
    _ready(conn)
    if scope_id is not None:
        row = conn.execute("SELECT * FROM campaign_scopes WHERE id=?", (int(scope_id),)).fetchone()
        if row is None:
            raise LookupError(f"no campaign progress with id {scope_id}")
        return row
    name = (character_name or _default_character(conn) or "").strip()
    lg = (league or _default_league(conn) or "").strip()
    if not name or not lg:
        latest = conn.execute("SELECT * FROM campaign_scopes ORDER BY updated_at DESC, id DESC LIMIT 1").fetchone()
        if latest is not None and not character_name and not league:
            return latest
        missing = "character" if not name else "league"
        raise LookupError(f"no {missing} chosen for campaign progress: pick the character and league first")
    row = conn.execute("SELECT * FROM campaign_scopes WHERE profile=? AND character=? AND league=?",
                       (PROFILE, name, lg)).fetchone()
    if row is not None:
        return row
    if not create:
        raise LookupError(f"no campaign progress for {name} in {lg} yet")
    return _create_scope(conn, name, lg, None)


def _create_scope(conn: sqlite3.Connection, name: str, league: str, patch: str | None) -> sqlite3.Row:
    cat = _load_catalog(patch)
    now = _now()
    with conn:
        conn.execute("INSERT OR IGNORE INTO campaign_scopes(profile, character, league, patch, catalog_version, "
                     "created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                     (PROFILE, name, league, patch or cat.get("patch"), cat.get("catalog_version"), now, now))
    return conn.execute("SELECT * FROM campaign_scopes WHERE profile=? AND character=? AND league=?",
                        (PROFILE, name, league)).fetchone()


def set_scope(conn: sqlite3.Connection, character_name: str, league: str, patch: str | None = None) -> dict[str, Any]:
    """Create (or select) the progress of a character in a league, optionally for a patch."""
    _ready(conn)
    name, lg = (character_name or "").strip(), (league or "").strip()
    if not name or not lg:
        raise CampaignError("character and league are both required")
    if patch:
        _load_catalog(patch)  # unknown patch -> error before anything is written
    row = get_scope(conn, None, name, lg, create=True)
    if patch and patch != row["patch"]:
        return set_patch(conn, row["id"], patch)
    return _scope_dict(row)


def set_patch(conn: sqlite3.Connection, scope_id: int, patch: str) -> dict[str, Any]:
    """Follow another game patch. Evidence stays; old objective ids are mapped by the catalog's id_map."""
    row = get_scope(conn, scope_id)
    cat = _load_catalog(patch)
    with conn:
        conn.execute("UPDATE campaign_scopes SET patch=?, catalog_version=?, updated_at=? WHERE id=?",
                     (cat.get("patch"), cat.get("catalog_version"), _now(), row["id"]))
    return _scope_dict(get_scope(conn, row["id"]))


def set_current_act(conn: sqlite3.Connection, scope_id: int, act: int | None) -> dict[str, Any]:
    """The act the player says they are in; None goes back to the act of the latest evidence."""
    row = get_scope(conn, scope_id)
    if act is not None and not 1 <= int(act) <= 20:
        raise CampaignError(f"act {act} is out of range")
    with conn:
        conn.execute("UPDATE campaign_scopes SET current_act=?, updated_at=? WHERE id=?",
                     (None if act is None else int(act), _now(), row["id"]))
    return _scope_dict(get_scope(conn, row["id"]))


# ---------------------------------------------------------------- catalog


def _load_catalog(patch: str | None) -> dict[str, Any]:
    try:
        return campaign_data.load(patch or None)
    except campaign_data.CatalogError as e:
        raise CampaignError(str(e)) from e


def catalog_info(patch: str | None = None) -> dict[str, Any]:
    cat = _load_catalog(patch)
    acts = [{"act": a.get("act"), "name": a.get("name")} for a in cat.get("acts", [])]
    return {"patch": cat.get("patch"), "patch_label": cat.get("patch_label"),
            "catalog_version": cat.get("catalog_version"), "acts": acts, "categories": list(CATEGORIES),
            "objectives": len(cat.get("objectives", [])), "coverage": campaign_data.coverage(cat),
            "patches": campaign_data.patches()}


def _catalog_for(scope: sqlite3.Row) -> dict[str, Any]:
    return _load_catalog(scope["patch"])


def _index(cat: dict[str, Any]) -> dict[str, Any]:
    objectives = {o["id"]: o for o in cat.get("objectives", [])}
    areas = {a["id"]: a for a in cat.get("areas", [])}
    by_name: dict[str, list[str]] = {}
    for a in cat.get("areas", []):
        for n in [a.get("name"), *(a.get("aliases") or [])]:
            if n:
                by_name.setdefault(n.casefold(), []).append(a["id"])
    sources = {s["id"]: s for s in cat.get("sources", [])}
    rewards = {r["id"]: (o["id"], r) for o in cat.get("objectives", []) for r in (o.get("rewards") or []) if r.get("id")}
    return {"objectives": objectives, "areas": areas, "area_by_name": by_name, "sources": sources, "rewards": rewards}


# ---------------------------------------------------------------- evidence


def _log_time(local_time: str, offset_min: int | None) -> str:
    """The PC clock time with the offset assumed at import, so it orders against UTC observations.
    The offset is a guess (no zone in Client.txt, DST may differ): tz_certain stays False."""
    if offset_min is None:
        return local_time
    sign = "+" if offset_min >= 0 else "-"
    h, m = divmod(abs(int(offset_min)), 60)
    return f"{local_time}{sign}{h:02d}:{m:02d}"


def _log_evidence(conn: sqlite3.Connection, scope: sqlite3.Row, idx: dict[str, Any]) -> tuple[list[dict], dict]:
    """Evidence from the log events of the sessions assigned to the scope, and log facts for the context.
    Once another character levels up or dies in a session, its later area events are not used: the
    player assigned the session to this character, not what someone else did in it."""
    out: list[dict[str, Any]] = []
    facts: dict[str, Any] = {"character_level": None, "other_characters": set(), "skipped_foreign_events": 0}
    foreign_sessions: set[int] = set()
    for ev in campaign_log.events_for_scope(conn, scope["id"]):
        base = {"id": f"log:{ev['id']}", "source": "log", "confidence": "high",
                "observed_at": _log_time(ev["local_time"], ev["utc_offset_min"]),
                "tz_certain": bool(ev["tz_certain"]), "recorded_at": ev["imported_at"], "is_correction": False,
                "action_id": None, "objective_id": None, "reward_id": None, "note": None, "value": None}
        if ev["character"] and ev["character"] != scope["character"]:
            foreign_sessions.add(ev["session_id"])
        if ev["session_id"] in foreign_sessions and ev["kind"] in ("area_generated", "area_entered"):
            facts["skipped_foreign_events"] += 1
            continue
        if ev["kind"] == "area_generated" and ev["area_id"]:
            out.append({**base, "kind": "area_seen", "area_id": ev["area_id"]})
        elif ev["kind"] == "area_entered" and ev["area_name"]:
            ids = idx["area_by_name"].get(ev["area_name"].casefold(), [])
            if len(ids) == 1:  # a display name shared by several areas proves nothing about which one
                out.append({**base, "kind": "area_seen", "area_id": ids[0], "confidence": "medium"})
        elif ev["kind"] in ("level_up", "death") and ev["character"] != scope["character"]:
            facts["other_characters"].add(ev["character"])
        elif ev["kind"] == "level_up" and ev["level"]:
            facts["character_level"] = max(facts["character_level"] or 0, ev["level"])
            out.append({**base, "kind": "character_level", "value": str(ev["level"]), "area_id": None})
    facts["other_characters"] = sorted(facts["other_characters"])
    return out, facts


def _all_evidence(conn: sqlite3.Connection, scope: sqlite3.Row, idx: dict[str, Any],
                  include_revoked: bool = False) -> tuple[list[dict], dict]:
    stored = campaign_progress.stored_evidence(conn, scope["id"], include_revoked=include_revoked)
    logged, facts = _log_evidence(conn, scope, idx)
    return stored + logged, facts


def _campaign_snapshot(conn: sqlite3.Connection, scope: sqlite3.Row) -> tuple[sqlite3.Row, dict] | None:
    wanted = character.name_hash(scope["character"])
    rows = conn.execute("SELECT * FROM character_snapshots WHERE character=? ORDER BY saved_at DESC, id DESC",
                        (scope["character"],))
    for row in rows:
        snap = character.load_snapshot(row)
        data = snap.get("import") or {}
        if data.get("lastLeague") == scope["league"] and (data.get("lastCharacterHash") or "").lower() == wanted:
            return row, snap
    return None


def _pob_reward_rows(ev: Evaluation, inputs: dict) -> list[dict[str, Any]]:
    states = {r["reward_id"]: r.get("member_state", r["state"]) for r in ev.result["rewards"]["items"]}
    rows = []
    for key, binding in ev.catalog.get("pob_rewards", {}).items():
        explicit = key in inputs
        if isinstance(binding, list):
            value = inputs.get(key, True)  # PoB leaves its default checkbox value out of the XML.
            ids = binding
            enabled = set(ids if value is True else ()) if isinstance(value, bool) else None
        else:
            value = inputs.get(key, "None")
            name = " ".join(value.lower().split()) if isinstance(value, str) else ""
            options = {" ".join(option.lower().split()): rewards for option, rewards in binding.items()}
            ids = list(dict.fromkeys(rid for option in options.values() for rid in option))
            enabled = set(options.get(name, ())) if name == "none" or name in options else None
        for rid in ids:
            oid, reward = ev.idx["rewards"][rid]
            objective = ev.idx["objectives"][oid]
            rows.append({"reward_id": rid, "objective_id": oid, "objective_name": objective["name"],
                         "act": objective.get("act"), "type": reward["type"], "detail": reward.get("detail"),
                         "enabled": None if enabled is None else rid in enabled, "explicit": explicit,
                         "tracker_state": states.get(rid, "unknown")})
    return rows


def _pob_corroboration(conn: sqlite3.Connection, ev: Evaluation) -> dict[str, Any] | None:
    """Quest bonuses and passive counts in the latest save of this character and league."""
    match = _campaign_snapshot(conn, ev.scope)
    if match is None:
        return None
    row, snap = match
    nodes = (snap.get("tree") or {}).get("nodes") or []
    asc = None
    if nodes:
        marks = ",".join("?" * len(nodes))
        asc = conn.execute(f"SELECT count(*) FROM passives WHERE ascendancy IS NOT NULL AND skill IN ({marks})",
                           [int(n) for n in nodes if str(n).isdigit()]).fetchone()[0]
    level = snap.get("level")
    out = {"snapshot_id": row["id"], "saved_at": row["saved_at"], "level": level, "passives_allocated": len(nodes),
           "ascendancy_allocated": asc, "quest_rewards": _pob_reward_rows(ev, snap["quest_inputs"])
           if "quest_inputs" in snap else []}
    if level and asc is not None:
        out["points_beyond_levels"] = len(nodes) - asc - (int(level) - 1)
    return out


# ---------------------------------------------------------------- evaluation


class Evaluation:
    """One computation of a scope's progress; views read from it instead of recomputing."""

    def __init__(self, conn: sqlite3.Connection, scope: sqlite3.Row, patch: str | None = None) -> None:
        self.scope = scope
        # `patch` reads the same evidence against another catalog without changing the scope
        self.catalog = _load_catalog(patch) if patch else _catalog_for(scope)
        self.idx = _index(self.catalog)
        self.evidence, self.facts = _all_evidence(conn, scope, self.idx)
        context = {"current_act": scope["current_act"], "character_level": self.facts["character_level"],
                   "now": _now()}
        self.result = campaign_progress.compute(self.catalog, self.evidence, context)

    def objective(self, oid: str) -> dict[str, Any]:
        o = self.idx["objectives"][oid]
        p = self.result["objectives"].get(oid) or {"state": "unknown", "reward_state": "unknown"}
        return {
            "id": oid, "name": o.get("name"), "category": o.get("category"), "act": o.get("act"),
            "mandatory": o.get("mandatory"), "location": o.get("location"), "area_ids": o.get("area_ids") or [],
            "areas": [self.area_name(a) for a in o.get("area_ids") or []],
            "prerequisites": o.get("prerequisites") or [], "choice_group": o.get("choice_group"),
            "rewards": o.get("rewards") or [], "troop_unlocks": o.get("troop_unlocks") or [],
            "confidence": o.get("confidence"), "notes": o.get("notes"),
            "sources": [self.source(s) for s in o.get("sources") or []],
            "state": p.get("state"), "reward_state": p.get("reward_state"), "attempts": p.get("attempts"),
            "first_seen": p.get("first_seen"), "last_seen": p.get("last_seen"), "conflicts": p.get("conflicts") or [],
            "reasons": p.get("reasons") or [], "needs_review": bool(p.get("needs_review")),
            "evidence_count": len(p.get("evidence_ids") or []),
        }

    def area_name(self, area_id: str | None) -> str | None:
        a = self.idx["areas"].get(area_id or "")
        return a.get("name") if a else None

    def source(self, sid: str) -> dict[str, Any]:
        s = self.idx["sources"].get(sid) or {"id": sid}
        return {k: s.get(k) for k in ("id", "title", "url", "kind", "verified")}

    def objectives(self, *, act: int | None = None, categories: Iterable[str] | None = None,
                   states: Iterable[str] | None = None, mandatory: bool | None = None,
                   query: str | None = None) -> list[dict[str, Any]]:
        cats, sts = set(categories or ()), set(states or ())
        q = (query or "").casefold().strip()
        out = []
        for o in self.catalog.get("objectives", []):
            if act is not None and o.get("act") != act:
                continue
            if cats and o.get("category") not in cats:
                continue
            if mandatory is not None and bool(o.get("mandatory")) != mandatory:
                continue
            view = self.objective(o["id"])
            if sts and view["state"] not in sts:
                continue
            if q and q not in (view["name"] or "").casefold() and q not in (view["location"] or "").casefold():
                continue
            out.append(view)
        return out

    def freshness(self) -> dict[str, Any]:
        """Where the data comes from and how current it is (on every MCP answer)."""
        stored = [e for e in self.evidence if e["source"] != "log"]
        logged = [e for e in self.evidence if e["source"] == "log"]
        return {
            "scope": _scope_dict(self.scope),
            "catalog": {"patch": self.catalog.get("patch"), "catalog_version": self.catalog.get("catalog_version")},
            "evidence": {"log_events": len(logged), "observations": len(stored),
                         "latest_log_event": max((e["observed_at"] or "" for e in logged), default=None) or None,
                         "latest_observation": max((e["recorded_at"] or "" for e in stored), default=None) or None,
                         "log_times_are_local_clock": True},
            "coverage_complete": bool((self.result.get("coverage") or {}).get("complete")),
        }


def evaluate(conn: sqlite3.Connection, scope_id: int | None = None, character_name: str | None = None,
             league: str | None = None, patch: str | None = None) -> Evaluation:
    return Evaluation(conn, get_scope(conn, scope_id, character_name, league), patch or None)


# ---------------------------------------------------------------- paging


def _limit(limit: int | None) -> int:
    return max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))


def _checked(name: str, values: Iterable[str] | None, allowed: Iterable[str]) -> list[str] | None:
    """Filter values when every one is known; a typo is an error, not an empty list."""
    picked = [v for v in values or [] if v not in (None, "")]
    allowed = tuple(allowed)
    bad = [v for v in picked if v not in allowed]
    if bad:
        raise CampaignError(f"unknown {name}: {', '.join(map(str, bad))}; use one of: {', '.join(allowed)}")
    return picked or None


def page(items: list[Any], cursor: str | int | None, limit: int | None) -> dict[str, Any]:
    text = str(cursor if cursor not in (None, "") else 0).strip()
    if not text.isdigit():
        raise CampaignError(f"invalid cursor {cursor!r}: pass the next_cursor of the previous page")
    start = int(text)
    n = _limit(limit)
    chunk = items[start:start + n]
    nxt = start + n if start + n < len(items) else None
    return {"items": chunk, "total": len(items), "next_cursor": None if nxt is None else str(nxt)}


# ---------------------------------------------------------------- views


def overview(conn: sqlite3.Connection, scope_id: int | None = None, character_name: str | None = None,
             league: str | None = None, patch: str | None = None) -> dict[str, Any]:
    """Dashboard: who and where, how much is known, important missing rewards and the next actions."""
    ev = evaluate(conn, scope_id, character_name, league, patch)
    res = ev.result
    recs = recommend_items(ev, 10_000)
    gaps = [r for r in recs if r.get("kind") == "missing_reward"]  # evidence says the reward was not taken
    checks = [r for r in recs if r.get("kind") in ("claim_reward", "check_reward")]  # no claim evidence yet
    return {
        "scope": _scope_dict(ev.scope),
        "catalog": {"patch": ev.catalog.get("patch"), "patch_label": ev.catalog.get("patch_label"),
                    "catalog_version": ev.catalog.get("catalog_version")},
        "current": res.get("current"),
        "coverage": res.get("coverage"),
        "acts": res.get("acts"),
        "rewards": (res.get("rewards") or {}).get("totals"),
        "missing_rewards": [_with_names(ev, r) for r in gaps[:8]],
        "reward_checks": [_with_names(ev, r) for r in checks[:8]],
        "counts": {"confirmed_gaps": len(gaps), "reward_checks": len(checks)},
        "next_actions": [_with_names(ev, r) for r in recommend_items(ev, 8)],
        "review": [ev.objective(oid) for oid in res.get("review", [])][:20],
        "unknown_ids": res.get("unknown_ids") or [],
        "character_level": ev.facts["character_level"],
        "other_characters_in_sessions": ev.facts["other_characters"],
        "pob": _pob_corroboration(conn, ev),
        "freshness": ev.freshness(),
    }


def _with_names(ev: Evaluation, rec: dict[str, Any]) -> dict[str, Any]:
    o = ev.idx["objectives"].get(rec.get("objective_id") or "", {})
    return {**rec, "name": o.get("name"), "category": o.get("category"),
            "prerequisites_open_names": [ev.idx["objectives"].get(p, {}).get("name", p)
                                         for p in rec.get("prerequisites_open") or []]}


def recommend_items(ev: Evaluation, limit: int = 10) -> list[dict[str, Any]]:
    return campaign_progress.recommend(ev.result, ev.catalog, limit=int(limit))


def act_view(conn: sqlite3.Connection, scope_id: int | None, act: int, filters: dict[str, Any] | None = None,
             **who: Any) -> dict[str, Any]:
    ev = evaluate(conn, scope_id, **who)
    f = filters or {}
    acts = {a.get("act"): a for a in ev.result.get("acts", [])}
    if int(act) not in acts:
        raise LookupError(f"act {act} is not in the catalog for patch {ev.catalog.get('patch')}")
    items = ev.objectives(act=int(act), categories=_checked("category", f.get("categories"), CATEGORIES),
                          states=_checked("state", f.get("states"), STATES),
                          mandatory=f.get("mandatory"), query=f.get("query"))
    return {"act": acts[int(act)], "objectives": items, "freshness": ev.freshness()}


def objective_detail(conn: sqlite3.Connection, scope_id: int | None, objective_id: str, **who: Any) -> dict[str, Any]:
    """One objective with every piece of evidence behind its state (revoked entries flagged)."""
    ev = evaluate(conn, scope_id, **who)
    oid = campaign_data.map_id(ev.catalog, objective_id)
    if not oid or oid not in ev.idx["objectives"]:
        raise LookupError(f"unknown objective id: {objective_id}")
    view = ev.objective(oid)
    ids = set((ev.result["objectives"].get(oid) or {}).get("evidence_ids") or [])
    every, _ = _all_evidence(conn, ev.scope, ev.idx, include_revoked=True)
    rows = [e for e in every if e["id"] in ids or (e.get("objective_id") == oid and e.get("revoked_at"))]
    view["evidence"] = [_evidence_view(ev, e) for e in sorted(rows, key=_evidence_order, reverse=True)]
    return view


def _utc_text(value: str | None) -> str:
    """Comparable UTC text of an ISO time; a time without offset is compared as written."""
    if not value:
        return ""
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return value
    if t.tzinfo is not None:
        t = t.astimezone(timezone.utc).replace(tzinfo=None)
    return t.isoformat(timespec="seconds")


def _evidence_order(e: dict[str, Any]) -> tuple:
    return (_utc_text(e.get("observed_at") or e.get("recorded_at")), _utc_text(e.get("recorded_at")), e["id"])


def _evidence_view(ev: Evaluation, e: dict[str, Any]) -> dict[str, Any]:
    keep = ("id", "kind", "source", "confidence", "objective_id", "reward_id", "area_id", "value", "observed_at",
            "tz_certain", "recorded_at", "is_correction", "action_id", "note", "revoked_at")
    out = {k: e.get(k) for k in keep}
    out["area_name"] = ev.area_name(e.get("area_id"))
    o = ev.idx["objectives"].get(e.get("objective_id") or "")
    out["objective_name"] = o.get("name") if o else None
    return out


def _list(ev: Evaluation, items: list[dict[str, Any]], cursor: Any, limit: Any) -> dict[str, Any]:
    return {**page(items, cursor, limit), "freshness": ev.freshness()}


def missed_content(conn: sqlite3.Connection, scope_id: int | None = None, *, act: int | None = None,
                   categories: list[str] | None = None, include_checks: bool = True,
                   cursor: str | None = None, limit: int | None = None, **who: Any) -> dict[str, Any]:
    """Confirmed gaps (evidence says not done or reward not taken) apart from checks (status unknown)."""
    categories = _checked("category", categories, CATEGORIES)
    ev = evaluate(conn, scope_id, **who)
    kinds = {"missing_reward", "claim_reward", "verify", "blocker", "troop_unlock", "optional"}
    if include_checks:
        kinds.add("check_reward")
    recs = [r for r in recommend_items(ev, 10_000) if r.get("kind") in kinds]
    if act is not None:
        recs = [r for r in recs if r.get("act") == int(act)]
    if categories:
        recs = [r for r in recs if ev.idx["objectives"].get(r["objective_id"], {}).get("category") in set(categories)]
    items = [{**_with_names(ev, r), "confirmed_gap": r.get("kind") == "missing_reward",
              "state": (ev.result["objectives"].get(r["objective_id"]) or {}).get("state")} for r in recs]
    return _list(ev, items, cursor, limit)


def missing_rewards(conn: sqlite3.Connection, scope_id: int | None = None, *, reward_type: str | None = None,
                    act: int | None = None, cursor: str | None = None, limit: int | None = None,
                    **who: Any) -> dict[str, Any]:
    """Permanent rewards that are missing, pending a claim, or unknown, with their totals by type."""
    _checked("reward type", [reward_type] if reward_type else None, REWARD_TYPES)
    ev = evaluate(conn, scope_id, **who)
    rewards = ev.result.get("rewards") or {}
    items = []
    for r in rewards.get("items", []):
        if r.get("state") not in ("missing", "pending", "unknown"):
            continue
        o = ev.idx["objectives"].get(r.get("objective_id") or "", {})
        if reward_type and r.get("type") != reward_type:
            continue
        if act is not None and o.get("act") != int(act):
            continue
        items.append({**r, "objective_name": o.get("name"), "act": o.get("act"), "location": o.get("location"),
                      "confirmed_gap": r.get("state") == "missing"})
    order = {"missing": 0, "pending": 1, "unknown": 2}
    items.sort(key=lambda r: (order[r["state"]], r.get("act") or 99))
    return {**_list(ev, items, cursor, limit), "totals": rewards.get("totals"), "pob": _pob_corroboration(conn, ev)}


def objectives_by_category(conn: sqlite3.Connection, scope_id: int | None, categories: Iterable[str], *,
                           act: int | None = None, states: list[str] | None = None, mandatory: bool | None = None,
                           cursor: str | None = None, limit: int | None = None, **who: Any) -> dict[str, Any]:
    states = _checked("state", states, STATES)
    ev = evaluate(conn, scope_id, **who)
    items = ev.objectives(act=act, categories=categories, states=states, mandatory=mandatory)
    return _list(ev, items, cursor, limit)


def missing_troop_unlocks(conn: sqlite3.Connection, scope_id: int | None = None, *, cursor: str | None = None,
                          limit: int | None = None, **who: Any) -> dict[str, Any]:
    ev = evaluate(conn, scope_id, **who)
    items = []
    for o in ev.catalog.get("objectives", []):
        troop = [r for r in o.get("rewards") or [] if r.get("type") == "troop_unlock"]
        if not troop and not o.get("troop_unlocks") and o.get("category") != "troop_unlock":
            continue
        view = ev.objective(o["id"])
        if view["state"] in ("reward_claimed", "excluded") or view["reward_state"] == "claimed":
            continue
        items.append({**view, "confirmed_gap": view["state"] == "confirmed_missing"})
    return _list(ev, items, cursor, limit)


def battle_history(conn: sqlite3.Connection, scope_id: int | None = None, *, cursor: str | None = None,
                   limit: int | None = None, **who: Any) -> dict[str, Any]:
    """Conquerors missions: every area load and every recorded outcome, newest first. A load alone is
    'outcome unknown'. Army composition and formations belong to the Battlefield feature."""
    ev = evaluate(conn, scope_id, **who)
    missions = {o["id"]: o for o in ev.catalog.get("objectives", []) if o.get("category") == "conquerors_mission"}
    area_to_mission = {a: oid for oid, o in missions.items() for a in o.get("area_ids") or []}
    items = []
    for e in ev.evidence:
        oid = e.get("objective_id") if e.get("objective_id") in missions else None
        area = e.get("area_id") or ""
        if oid is None and (area in area_to_mission or area.startswith("Conquerors_")):
            oid = area_to_mission.get(area)
        elif oid is None:
            continue
        outcome = e["kind"] if e["kind"] in ("victory", "defeat", "attempt") else (
            "area_loaded_outcome_unknown" if e["kind"] == "area_seen" else e["kind"])
        items.append({"time": e.get("observed_at") or e.get("recorded_at"), "tz_certain": e.get("tz_certain"),
                      "objective_id": oid, "mission": missions.get(oid, {}).get("name") if oid else None,
                      "area_id": e.get("area_id"), "area_name": ev.area_name(e.get("area_id")) or e.get("area_id"),
                      "outcome": outcome, "source": e["source"], "evidence_id": e["id"],
                      "in_catalog": oid is not None})
    items.sort(key=lambda i: (_utc_text(i["time"]), i["evidence_id"]), reverse=True)
    summary = {oid: (ev.result["objectives"].get(oid) or {}).get("attempts") for oid in missions}
    return {**_list(ev, items, cursor, limit), "missions": summary}


def timeline(conn: sqlite3.Connection, scope_id: int | None = None, *, kinds: list[str] | None = None,
             sources: list[str] | None = None, act: int | None = None, cursor: str | None = None,
             limit: int | None = None, **who: Any) -> dict[str, Any]:
    """Evidence newest first (log events of assigned sessions and recorded observations), undone ones flagged."""
    kinds = _checked("evidence kind", kinds, EVIDENCE_KINDS)
    sources = _checked("source", sources, EVIDENCE_SOURCES)
    ev = evaluate(conn, scope_id, **who)
    every, _ = _all_evidence(conn, ev.scope, ev.idx, include_revoked=True)
    rows = []
    for e in sorted(every, key=_evidence_order, reverse=True):
        if kinds and e["kind"] not in set(kinds):
            continue
        if sources and e["source"] not in set(sources):
            continue
        view = _evidence_view(ev, e)
        view["act"] = _evidence_act(ev, e)
        if act is not None and view["act"] != int(act):
            continue
        rows.append(view)
    return _list(ev, rows, cursor, limit)


def _evidence_act(ev: Evaluation, e: dict[str, Any]) -> int | None:
    o = ev.idx["objectives"].get(e.get("objective_id") or "")
    if o:
        return o.get("act")
    a = ev.idx["areas"].get(e.get("area_id") or "")
    return a.get("act") if a else None


def recommend(conn: sqlite3.Connection, scope_id: int | None = None, *, limit: int = 10, **who: Any) -> dict[str, Any]:
    ev = evaluate(conn, scope_id, **who)
    return {"items": [_with_names(ev, r) for r in recommend_items(ev, limit)], "current": ev.result.get("current"),
            "freshness": ev.freshness()}


# ---------------------------------------------------------------- changes (each one is an undoable action)


def import_pob_rewards(conn: sqlite3.Connection, scope_id: int, snapshot_id: int,
                       reward_ids: list[str]) -> dict[str, Any]:
    """Record the player's selection from one reviewed PoB save as an undoable action."""
    _ready(conn)
    if not isinstance(reward_ids, list) or not reward_ids or any(not isinstance(rid, str) for rid in reward_ids):
        raise CampaignError("Chọn phần thưởng từ bản Save PoB để ghi.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        ev = evaluate(conn, scope_id)
        match = _campaign_snapshot(conn, ev.scope)
        if match is None or match[0]["id"] != snapshot_id:
            raise CampaignError("Bản Save PoB đã thay đổi. Tải lại danh sách phần thưởng.")
        row, snap = match
        enabled = {r["reward_id"]: r for r in _pob_reward_rows(ev, snap["quest_inputs"])
                   if r["enabled"] is True} if "quest_inputs" in snap else {}
        if not enabled.keys() >= set(reward_ids):
            raise CampaignError("Một phần thưởng đã chọn chưa bật trong bản Save PoB.")
        recorded = {e["reward_id"] for e in ev.evidence if e["source"] == "pob" and e["kind"] == "reward_claimed"}
        observations = [{"kind": "reward_claimed", "objective_id": enabled[rid]["objective_id"], "reward_id": rid,
                         "observed_at": row["saved_at"], "tz_certain": True,
                         "detail": {"snapshot_id": snapshot_id}, "catalog_version": ev.catalog["catalog_version"]}
                        for rid in dict.fromkeys(reward_ids)
                        if rid not in recorded and enabled[rid]["tracker_state"] != "claimed"]
        if not observations:
            return {"added": 0}
        result = campaign_progress.record(conn, scope_id, observations, source="pob", kind="pob_rewards",
                                          summary=f"{len(observations)} phần thưởng", payload={"snapshot_id": snapshot_id})
    _touch(conn, scope_id)
    return {**result, "added": len(observations)}


def _check_ids(ev: Evaluation, obs: dict[str, Any]) -> dict[str, Any]:
    out = dict(obs)
    if out.get("kind") not in EVIDENCE_KINDS:
        raise CampaignError(f"unknown evidence kind: {out.get('kind')}")
    if out.get("objective_id"):
        oid = campaign_data.map_id(ev.catalog, out["objective_id"])
        if not oid or oid not in ev.idx["objectives"]:
            raise CampaignError(f"unknown objective id: {out['objective_id']}")
        out["objective_id"] = oid
    if out.get("reward_id"):
        rid = campaign_data.map_id(ev.catalog, out["reward_id"])
        if not rid or rid not in ev.idx["rewards"]:
            raise CampaignError(f"unknown reward id: {out['reward_id']}")
        owner = ev.idx["rewards"][rid][0]
        if out.get("objective_id") and out["objective_id"] != owner:
            raise CampaignError(f"reward {rid} belongs to {owner}, not {out['objective_id']}")
        out["reward_id"] = rid
    if out.get("area_id") and out["area_id"] not in ev.idx["areas"]:
        raise CampaignError(f"unknown area id: {out['area_id']}")
    out.setdefault("catalog_version", ev.catalog.get("catalog_version"))
    return out


def record(conn: sqlite3.Connection, scope_id: int, observations: list[dict[str, Any]], *, source: str = "manual",
           kind: str = "record", summary: str | None = None) -> dict[str, Any]:
    """Store observations the player confirmed (manual entry, a correction, PoB rewards) as one action."""
    if not observations:
        raise CampaignError("nothing to record")
    ev = evaluate(conn, scope_id)
    checked = [_check_ids(ev, o) for o in observations]
    out = campaign_progress.record(conn, ev.scope["id"], checked, source=source, kind=kind, summary=summary)
    _touch(conn, ev.scope["id"])
    return out


def correct(conn: sqlite3.Connection, scope_id: int, objective_id: str, status: str, *,
            reward_id: str | None = None, note: str | None = None) -> dict[str, Any]:
    """The player's own statement about an objective; it wins over older observations."""
    if status not in CORRECTIONS:
        raise CampaignError(f"status must be one of {', '.join(CORRECTIONS)}")
    obs = [{"objective_id": objective_id, "kind": k, "is_correction": True, "confidence": "high", "note": note,
            "reward_id": reward_id if k.startswith("reward") else None, "observed_at": _now(), "tz_certain": True}
           for k in CORRECTIONS[status]]
    return record(conn, scope_id, obs, source="manual", kind="correct",
                  summary=f"{objective_id}: {status}")


def _touch(conn: sqlite3.Connection, scope_id: int) -> None:
    with conn:
        conn.execute("UPDATE campaign_scopes SET updated_at=? WHERE id=?", (_now(), scope_id))


def _undo_assign(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """Put sessions back as they were, only if nothing changed them since this action (else refuse:
    undo the later change first). Runs inside campaign_progress.undo's transaction: never commits."""
    after = payload.get("after") or {}
    for sid, before in (payload.get("previous") or {}).items():
        row = conn.execute("SELECT scope_id, status FROM campaign_log_sessions WHERE id=?", (int(sid),)).fetchone()
        if row is None:
            continue
        expected = after.get(sid)
        if expected is not None and [row["scope_id"], row["status"]] != list(expected):
            raise CampaignError(f"log session {sid} was changed again after this action: undo that change first")
        scope_id, status, at, by = (list(before) + [None, None])[:4]
        conn.execute("UPDATE campaign_log_sessions SET scope_id=?, status=?, assigned_at=?, assigned_by=? WHERE id=?",
                     (scope_id, status, at, by, int(sid)))


UNDO_HANDLERS: dict[str, Callable[[sqlite3.Connection, dict[str, Any]], None]] = {
    "assign_session": _undo_assign,
    "unassign_session": _undo_assign,
}


def undo(conn: sqlite3.Connection, scope_id: int, action_id: int | None = None) -> dict[str, Any]:
    scope = get_scope(conn, scope_id)
    out = campaign_progress.undo(conn, scope["id"], action_id, handlers=UNDO_HANDLERS)
    _touch(conn, scope["id"])
    return out


def actions(conn: sqlite3.Connection, scope_id: int, limit: int = 20) -> list[dict[str, Any]]:
    scope = get_scope(conn, scope_id)
    return campaign_progress.list_actions(conn, scope["id"], int(limit))


# ---------------------------------------------------------------- log sessions


def _session_states(conn: sqlite3.Connection, ids: list[int]) -> dict[str, list]:
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT id, scope_id, status, assigned_at, assigned_by FROM campaign_log_sessions "
                        f"WHERE id IN ({marks})", ids).fetchall()
    found = {str(r["id"]): [r["scope_id"], r["status"], r["assigned_at"], r["assigned_by"]] for r in rows}
    missing = [i for i in ids if str(i) not in found]
    if missing:
        raise LookupError(f"unknown log session ids: {missing}")
    return found


def _session_ids(session_ids: list[int] | None) -> list[int]:
    ids = sorted({int(s) for s in session_ids or []})
    if not ids:
        raise CampaignError("choose at least one session")
    return ids


def assign_sessions(conn: sqlite3.Connection, scope_id: int, session_ids: list[int]) -> dict[str, Any]:
    """The player says these play sessions were this character's. Undoable."""
    scope = get_scope(conn, scope_id)
    ids = _session_ids(session_ids)
    before = _session_states(conn, ids)
    campaign_log.assign_sessions(conn, ids, scope["id"], by="user")
    after = {sid: [scope["id"], "assigned"] for sid in before}
    act = campaign_progress.record(conn, scope["id"], [], source="manual", kind="assign_session",
                                   summary=f"{len(ids)} session(s) -> {scope['character']}",
                                   payload={"previous": before, "after": after})
    _touch(conn, scope["id"])
    return {"assigned": ids, "action_id": act["action_id"]}


def unassign_sessions(conn: sqlite3.Connection, scope_id: int, session_ids: list[int]) -> dict[str, Any]:
    """Take sessions away from this character; sessions of another character are refused."""
    scope = get_scope(conn, scope_id)
    ids = _session_ids(session_ids)
    before = _session_states(conn, ids)
    foreign = [sid for sid, (owner, status, *_rest) in before.items() if owner != scope["id"] or status != "assigned"]
    if foreign:
        raise CampaignError(f"log sessions {', '.join(foreign)} are not assigned to {scope['character']}")
    campaign_log.unassign_sessions(conn, ids)
    after = {sid: [None, "unassigned"] for sid in before}
    act = campaign_progress.record(conn, scope["id"], [], source="manual", kind="unassign_session",
                                   summary=f"{len(ids)} session(s) removed", payload={"previous": before, "after": after})
    _touch(conn, scope["id"])
    return {"unassigned": ids, "action_id": act["action_id"]}


def log_overview(conn: sqlite3.Connection) -> dict[str, Any]:
    _ready(conn)
    return {"status": campaign_log.status(conn), "candidates": campaign_log.discover()}


# ---------------------------------------------------------------- status (MCP get_status.campaign)


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    _ready(conn)
    scopes = []
    for s in list_scopes(conn)[:10]:
        try:
            ev = Evaluation(conn, get_scope(conn, s["id"]))
        except (LookupError, CampaignError) as e:
            scopes.append({**s, "error": str(e)})
            continue
        res = ev.result
        scopes.append({**s, "current": res.get("current"), "review": len(res.get("review") or []),
                       "coverage_complete": bool((res.get("coverage") or {}).get("complete")),
                       "unknown_ids": len(res.get("unknown_ids") or [])})
    try:
        cat = catalog_info(None)
        catalog = {k: cat[k] for k in ("patch", "catalog_version", "objectives")}
        catalog["coverage_complete"] = bool(cat["coverage"].get("complete"))
    except CampaignError as e:
        catalog = {"error": str(e)}
    log = campaign_log.status(conn)
    return {"catalog": catalog, "scopes": scopes, "log": log,
            "note": "Client.txt is read only when the player imports it or turns on following in the desktop app."}
