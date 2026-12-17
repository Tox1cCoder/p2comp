"""The player's troops (Your Army and Reserve Troops), entered by hand and kept per character and league.

Path of Building 0.26.0 and the GGG character API have no owned-troop data, so the player enters each
card once and edits quantities after battles. Every save adds a revision of the army record; the
latest is the current army. Each card keeps its own `stack_id` across revisions (two cards of the
same type stay apart). A troop being in the catalog, unlocked or seen on the enemy side never puts
it in the army: only what the player enters is there.

Power of a card: the tooltip total (`stack_power`) when entered, else quantity x unit Power. Unit
Power from the catalog is a reference (`power_source: catalog`, not verified). A tooltip that does
not equal quantity x unit Power is kept but flagged and treated as unverified.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any

from . import battlefield_db, campaign

COMPARTMENTS = ("army", "reserve")
POWER_SOURCES = ("tooltip", "manual", "catalog")
VERIFIED_SOURCES = ("tooltip", "manual")
CONFIRMATIONS = ("draft", "confirmed")
MAX_STACKS = 200
MAX_TEXT = 80
_STACK_ID = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")


class ArmyError(ValueError):
    pass


class RevisionConflict(ArmyError):
    """The army changed since the page read it (another window or the MCP side)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ready(conn: sqlite3.Connection) -> None:
    battlefield_db.ensure(conn)


def kind_key(troop_key: str | None, custom_name: str | None, variant: str | None) -> str:
    """Troop type + variant, the unit of minimum Reserve counts."""
    base = troop_key or f"custom:{(custom_name or '').strip().casefold()}"
    return f"{base}|{(variant or '').strip()}"


# ---------------------------------------------------------------- power of one card


def card_power(st: dict[str, Any]) -> dict[str, Any]:
    """Known Power of a card, whether the player confirmed it, and warnings (pure)."""
    q, u, sp = st.get("quantity"), st.get("unit_power"), st.get("stack_power")
    source = st.get("power_source")
    warnings: list[dict[str, Any]] = []
    if sp is not None:
        verified = source in VERIFIED_SOURCES
        if q is not None and u is not None and q * u != sp:
            warnings.append({"code": "power_mismatch", "expected": q * u, "entered": sp,
                             "message": f"{q} x {u} = {q * u}, tooltip says {sp}"})
            verified = False
        return {"power": sp, "verified": verified, "computed": False, "warnings": warnings}
    if q is not None and u is not None:
        return {"power": q * u, "verified": source in VERIFIED_SOURCES, "computed": True, "warnings": warnings}
    return {"power": None, "verified": False, "computed": False, "warnings": warnings}


def _totals(stacks: list[dict[str, Any]], compartment: str) -> dict[str, Any]:
    rows = [s for s in stacks if s["compartment"] == compartment]
    return {
        "cards": len(rows),
        "quantity": sum(s["quantity"] or 0 for s in rows),
        "quantity_unknown_cards": sum(1 for s in rows if s["quantity"] is None),
        "power_known": sum(s["power"] or 0 for s in rows),
        "power_verified": sum(s["power"] or 0 for s in rows if s["verified"]),
        "power_unknown_cards": sum(1 for s in rows if s["power"] is None),
        "catalog_power_cards": sum(1 for s in rows if s["power"] is not None and not s["verified"]),
    }


# ---------------------------------------------------------------- reading


def _scope(conn: sqlite3.Connection, scope_id: int | None, who: dict[str, Any]) -> sqlite3.Row:
    _ready(conn)
    return campaign.get_scope(conn, scope_id, who.get("character_name"), who.get("league"))


def list_rosters(conn: sqlite3.Connection, scope_id: int) -> list[dict[str, Any]]:
    _ready(conn)
    rows = conn.execute("SELECT * FROM army_rosters WHERE scope_id=? ORDER BY updated_at DESC, id DESC",
                        (int(scope_id),)).fetchall()
    return [dict(r) for r in rows]


def roster_row(conn: sqlite3.Connection, roster_id: int) -> sqlite3.Row:
    _ready(conn)
    row = conn.execute("SELECT * FROM army_rosters WHERE id=?", (int(roster_id),)).fetchone()
    if row is None:
        raise LookupError(f"no army record with id {roster_id}")
    return row


def latest_roster(conn: sqlite3.Connection, scope_id: int) -> sqlite3.Row | None:
    _ready(conn)
    return conn.execute("SELECT * FROM army_rosters WHERE scope_id=? ORDER BY updated_at DESC, id DESC LIMIT 1",
                        (int(scope_id),)).fetchone()


def _revision_row(conn: sqlite3.Connection, roster_id: int, revision: int | None) -> sqlite3.Row | None:
    if revision is None:
        return conn.execute("SELECT * FROM army_revisions WHERE roster_id=? ORDER BY revision DESC LIMIT 1",
                            (roster_id,)).fetchone()
    return conn.execute("SELECT * FROM army_revisions WHERE roster_id=? AND revision=?",
                        (roster_id, int(revision))).fetchone()


def _stacks(conn: sqlite3.Connection, revision_id: int, troops: dict[str, dict]) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute("SELECT * FROM army_stacks WHERE revision_id=? ORDER BY compartment, position, id",
                          (revision_id,)):
        st = {k: r[k] for k in ("stack_id", "position", "compartment", "troop_key", "variant", "custom_name",
                                "quantity", "unit_power", "stack_power", "power_source", "note")}
        st["locked"] = bool(r["locked"])
        t = troops.get(r["troop_key"] or "")
        st["name"] = t["name"] if t else (r["custom_name"] or r["troop_key"] or "?")
        st["catalog_unit_power"] = t.get("unit_power") if t else None
        st["kind"] = kind_key(r["troop_key"], r["custom_name"], r["variant"])
        st.update(card_power(st))
        out.append(st)
    return out


def _revision_view(rev: sqlite3.Row) -> dict[str, Any]:
    out = {k: rev[k] for k in ("revision", "patch", "source", "confirmation", "capacity", "army_power_shown",
                               "observed_at", "entered_at", "note")}
    out["reserve_complete"] = None if rev["reserve_complete"] is None else bool(rev["reserve_complete"])
    return out


def view(conn: sqlite3.Connection, roster: sqlite3.Row, revision: int | None = None) -> dict[str, Any]:
    """One army record at a revision (the latest by default) with per-compartment totals."""
    from . import battlefield  # the catalog lives there; imported late to keep the modules independent

    rev = _revision_row(conn, roster["id"], revision)
    scope = campaign.get_scope(conn, roster["scope_id"])
    out: dict[str, Any] = {"roster": {k: roster[k] for k in ("id", "scope_id", "label", "current_revision",
                                                             "created_at", "updated_at")},
                           "scope": {"id": scope["id"], "character": scope["character"], "league": scope["league"],
                                     "patch": scope["patch"]}}
    if rev is None:
        return {**out, "revision": None, "stacks": [], "totals": {c: _totals([], c) for c in COMPARTMENTS},
                "warnings": []}
    troops = battlefield.troop_index(rev["patch"] or scope["patch"])
    stacks = _stacks(conn, rev["id"], troops)
    warnings = [{**w, "stack_id": s["stack_id"]} for s in stacks for w in s["warnings"]]
    totals = {c: _totals(stacks, c) for c in COMPARTMENTS}
    shown, army = rev["army_power_shown"], totals["army"]
    if shown is not None and army["power_unknown_cards"] == 0 and army["power_known"] != shown:
        warnings.append({"code": "army_power_mismatch", "expected": shown, "entered": army["power_known"],
                         "message": f"cards add up to {army['power_known']}, the game shows {shown}"})
    missing = []
    if rev["reserve_complete"] is None:
        missing.append("reserve_complete")
    if rev["capacity"] is None:
        missing.append("capacity")
    if army["power_unknown_cards"] or totals["reserve"]["power_unknown_cards"]:
        missing.append("card_power")
    return {**out, "revision": _revision_view(rev), "stacks": stacks, "totals": totals, "warnings": warnings,
            "missing": missing, "source": "manual entry by the player (no game or PoB source has owned troops)"}


def get_army(conn: sqlite3.Connection, scope_id: int | None = None, roster_id: int | None = None,
             revision: int | None = None, **who: Any) -> dict[str, Any]:
    """The army of a character in a league (its latest record), or a given record and revision."""
    if roster_id is not None:
        _ready(conn)
        return view(conn, roster_row(conn, roster_id), revision)
    scope = _scope(conn, scope_id, who)
    roster = latest_roster(conn, scope["id"])
    if roster is None:
        return {"roster": None, "revision": None, "stacks": [], "warnings": [], "missing": ["army"],
                "totals": {c: _totals([], c) for c in COMPARTMENTS},
                "scope": {"id": scope["id"], "character": scope["character"], "league": scope["league"],
                          "patch": scope["patch"]},
                "rosters": []}
    out = view(conn, roster, revision)
    out["rosters"] = [{"id": r["id"], "label": r["label"], "current_revision": r["current_revision"],
                       "updated_at": r["updated_at"]} for r in list_rosters(conn, scope["id"])]
    return out


# ---------------------------------------------------------------- saving


def _int_or_none(value: Any, what: str, minimum: int = 0) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ArmyError(f"{what} must be a whole number")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ArmyError(f"{what} must be a whole number, got {value!r}") from None
    if number != value and not (isinstance(value, str) and value.strip().lstrip("-").isdigit()):
        raise ArmyError(f"{what} must be a whole number, got {value!r}")
    if number < minimum:
        raise ArmyError(f"{what} must be at least {minimum}, got {number}")
    return number


def _text(value: Any, what: str, limit: int = MAX_TEXT) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if len(text) > limit:
        raise ArmyError(f"{what} is longer than {limit} characters")
    return text or None


def _tri(value: Any) -> int | None:
    return None if value is None or value == "" else int(bool(value))


def _clean_stack(raw: dict[str, Any], i: int, troops: dict[str, dict], used: set[str]) -> dict[str, Any]:
    where = f"card {i + 1}"
    compartment = raw.get("compartment")
    if compartment not in COMPARTMENTS:
        raise ArmyError(f"{where}: compartment must be army or reserve")
    key = _text(raw.get("troop_key"), f"{where} troop type") or None
    custom = _text(raw.get("custom_name"), f"{where} name")
    if key is not None and key not in troops:
        raise ArmyError(f"{where}: unknown troop type {key!r}; pick one from the list or type a custom name")
    if key is None and not custom:
        raise ArmyError(f"{where}: choose a troop type or type a name")
    sid = raw.get("stack_id") or None
    if sid is not None and not _STACK_ID.match(str(sid)):
        raise ArmyError(f"{where}: invalid card id {sid!r}")
    if sid in used:
        raise ArmyError(f"{where}: card id {sid} is used twice")
    while sid is None or sid in used:
        sid = "s" + secrets.token_hex(4)
    used.add(sid)
    unit = _int_or_none(raw.get("unit_power"), f"{where} unit Power")
    stack = _int_or_none(raw.get("stack_power"), f"{where} card Power")
    source = raw.get("power_source") or None
    if source is not None and source not in POWER_SOURCES:
        raise ArmyError(f"{where}: power source must be one of {', '.join(POWER_SOURCES)}")
    if unit is None and stack is None:
        source = None
    elif source is None:
        source = "manual"
    if source == "catalog" and (stack is not None or unit != (troops.get(key or "") or {}).get("unit_power")):
        source = "manual"  # changed by the player: no longer the catalog value
    return {"stack_id": str(sid), "compartment": compartment, "troop_key": key,
            "variant": _text(raw.get("variant"), f"{where} variant", 40) or "",
            "custom_name": None if key else custom,
            "quantity": _int_or_none(raw.get("quantity"), f"{where} quantity", minimum=1),
            "unit_power": unit, "stack_power": stack, "power_source": source,
            "locked": bool(raw.get("locked")), "note": _text(raw.get("note"), f"{where} note", 200)}


def _carry_checks(stacks: list[dict[str, Any]], previous: dict[str, sqlite3.Row]) -> list[dict[str, Any]]:
    """A changed quantity invalidates a tooltip total that was not changed with it."""
    notes = []
    for st in stacks:
        old = previous.get(st["stack_id"])
        if old is None or st["stack_power"] is None or old["quantity"] == st["quantity"]:
            continue
        if st["stack_power"] != old["stack_power"]:
            continue  # the player typed a new total with the new quantity
        st["stack_power"] = None
        if st["unit_power"] is None:
            st["power_source"] = None
        notes.append({"code": "power_cleared_after_quantity_change", "stack_id": st["stack_id"],
                      "message": f"quantity {old['quantity']} -> {st['quantity']}: the old card Power was dropped"
                                 + ("; it is recalculated from the unit Power" if st["unit_power"] is not None else
                                    "; enter the new tooltip Power")})
    return notes


def save_army(conn: sqlite3.Connection, scope_id: int, data: dict[str, Any]) -> dict[str, Any]:
    """Save the army as a new revision. data: roster_id (None = new record), base_revision (the
    revision the page edited; a newer one is a conflict), label, confirmation, reserve_complete,
    capacity, army_power_shown, observed_at, note and stacks (see _clean_stack)."""
    from . import battlefield

    _ready(conn)
    scope = campaign.get_scope(conn, int(scope_id))
    raw_stacks = data.get("stacks") or []
    if not isinstance(raw_stacks, list) or len(raw_stacks) > MAX_STACKS:
        raise ArmyError(f"stacks must be a list of at most {MAX_STACKS} cards")
    troops = battlefield.troop_index(scope["patch"])
    used: set[str] = set()
    stacks = [_clean_stack(s, i, troops, used) for i, s in enumerate(raw_stacks)]
    confirmation = data.get("confirmation") or "confirmed"
    if confirmation not in CONFIRMATIONS:
        raise ArmyError("confirmation must be draft or confirmed")
    meta = {"capacity": _int_or_none(data.get("capacity"), "capacity"),
            "army_power_shown": _int_or_none(data.get("army_power_shown"), "Your Army Power"),
            "reserve_complete": _tri(data.get("reserve_complete")),
            "observed_at": _text(data.get("observed_at"), "observed time", 40),
            "note": _text(data.get("note"), "note", 500), "confirmation": confirmation}
    roster_id = data.get("roster_id")
    now = _now()
    notes: list[dict[str, Any]] = []
    with conn:
        if roster_id is None:
            cur = conn.execute("INSERT INTO army_rosters(scope_id, label, current_revision, created_at, updated_at) "
                               "VALUES(?,?,0,?,?)", (scope["id"], _text(data.get("label"), "label"), now, now))
            roster_id, current = cur.lastrowid, 0
        else:
            row = roster_row(conn, int(roster_id))
            if row["scope_id"] != scope["id"]:
                raise ArmyError("this army record belongs to another character or league")
            current = row["current_revision"]
            base = data.get("base_revision")
            if base is None or int(base) != current:
                raise RevisionConflict(f"the army changed since it was opened (revision {current} now, "
                                       f"{base} edited): open it again before saving")
            prev = _revision_row(conn, row["id"], current)
            previous = {r["stack_id"]: r for r in conn.execute(
                "SELECT * FROM army_stacks WHERE revision_id=?", (prev["id"],))} if prev else {}
            notes = _carry_checks(stacks, previous)
        revision = current + 1
        cur = conn.execute(
            "INSERT INTO army_revisions(roster_id, revision, patch, source, confirmation, reserve_complete, capacity, "
            "army_power_shown, observed_at, entered_at, note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (roster_id, revision, scope["patch"], "manual", meta["confirmation"], meta["reserve_complete"],
             meta["capacity"], meta["army_power_shown"], meta["observed_at"], now, meta["note"]))
        rev_id = cur.lastrowid
        positions = {c: 0 for c in COMPARTMENTS}
        for st in stacks:
            positions[st["compartment"]] += 1
            conn.execute(
                "INSERT INTO army_stacks(revision_id, stack_id, position, compartment, troop_key, variant, "
                "custom_name, "
                "quantity, unit_power, stack_power, power_source, locked, note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rev_id, st["stack_id"], positions[st["compartment"]], st["compartment"], st["troop_key"],
                 st["variant"], st["custom_name"], st["quantity"], st["unit_power"], st["stack_power"],
                 st["power_source"], int(st["locked"]), st["note"]))
        label = _text(data.get("label"), "label")
        conn.execute("UPDATE army_rosters SET current_revision=?, updated_at=?, label=COALESCE(?, label) WHERE id=?",
                     (revision, now, label, roster_id))
    out = view(conn, roster_row(conn, roster_id))
    out["notices"] = notes
    return out


# ---------------------------------------------------------------- tooltip check


def match_tooltip(army: dict[str, Any], tooltip: dict[str, Any], troops: dict[str, dict]) -> dict[str, Any]:
    """Check a tooltip (name, quantity, unit Power, card Power) and suggest which card it shows.
    Only a suggestion: nothing is linked until the player applies it."""
    q = _int_or_none(tooltip.get("quantity"), "quantity", 1)
    u = _int_or_none(tooltip.get("unit_power"), "unit Power")
    sp = _int_or_none(tooltip.get("stack_power"), "card Power")
    name = (tooltip.get("name") or "").strip()
    key = tooltip.get("troop_key") or next((k for k, t in troops.items() if t["name"].casefold() == name.casefold()),
                                           None)
    check = None
    if q is not None and u is not None:
        check = {"expected": q * u, "entered": sp, "ok": sp is None or sp == q * u}
    matches = []
    for st in army.get("stacks") or []:
        evidence = []
        if key and st.get("troop_key") == key:
            evidence.append("troop_type")
        elif key and st.get("troop_key") and st.get("troop_key") != key:
            continue  # a different known type is never the same card
        if q is not None and st.get("quantity") == q:
            evidence.append("quantity")
        if evidence:
            matches.append({"stack_id": st["stack_id"], "compartment": st["compartment"], "position": st["position"],
                            "name": st["name"], "quantity": st["quantity"], "evidence": evidence})
    matches.sort(key=lambda m: (-len(m["evidence"]), m["compartment"] != "army", m["position"]))
    catalog_power = (troops.get(key or "") or {}).get("unit_power")
    return {"troop_key": key, "check": check, "matches": matches,
            "catalog_unit_power": catalog_power,
            "catalog_differs": catalog_power is not None and u is not None and catalog_power != u,
            "note": "suggestion only: apply it to a card to use these numbers"}
