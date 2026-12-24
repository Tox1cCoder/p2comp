"""Stash: equipment, jewels, relics, Waystones and tablets the player owns, for the window and the MCP server.

Items come from three places: in-game copies (Ctrl+C) during a scan, text pasted by hand, and items
in a Path of Building save that the player confirms they still own. Rules (docs/stash-design.md):
- One scope per profile and league. Every change bumps the scope's `revision` in the same
  transaction, so results calculated on an older revision can be marked stale.
- Equal fingerprints only mean "possibly the same item": nothing is merged or counted twice on its
  own; the item waits for the player (`pending`, `review_reason = duplicate`). An item that matches
  something the character wears is held the same way, so one ring is never used twice.
- Only `available` equipment takes part in comparisons and optimisation. Equipped items come from the
  character snapshot, never from the stash.
- Every change records an event with the row as it was; undo restores it only while the item has
  not been changed again since (its `version` still matches). A deleted item's event keeps the whole
  row, so undo can put it back.
"""

from __future__ import annotations

import base64
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from . import character, db, gamedata, itemtext, pobfile

PROFILE = "default"
STATUSES = ("pending", "available", "archived")
ARCHIVE_REASONS = ("sold", "discarded", "replaced", "merged", "not_owned")
STALE_SESSION = timedelta(minutes=2)
SCAN_IDLE_LIMIT = timedelta(minutes=5)

# Sections of the stash screen, in display order. Categories in none of them are in "other".
SECTIONS = {
    "gear": ("weapon", "offhand", "armour", "jewellery", "flask"),
    "jewel": ("jewel",),
    "relic": ("relic",),
    "map": ("waystone", "tablet"),
}
OTHER_SECTION = "other"


class StashError(ValueError):
    pass


class Conflict(StashError):
    """The item changed since the caller read it (or since the event being undone)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- scope


def current_league(conn: sqlite3.Connection) -> str | None:
    """League chosen by the player, else the one of the latest character snapshot."""
    chosen = db.get_meta(conn, "stash_league")
    if chosen:
        return chosen
    try:
        row = character.get_snapshot_row(conn)
    except LookupError:
        return None
    snap = character.load_snapshot(row)
    return (snap.get("import") or {}).get("lastLeague") or None


def get_scope(conn: sqlite3.Connection, league: str | None = None, profile: str = PROFILE,
              create: bool = True) -> sqlite3.Row:
    league = (league or current_league(conn) or "").strip()
    if not league:
        raise LookupError("no league known yet: choose the league for the stash (or import the character in PoB first)")
    row = conn.execute("SELECT * FROM stash_scopes WHERE profile=? AND league=?", (profile, league)).fetchone()
    if row is None:
        if not create:
            raise LookupError(f"no stash for league {league}")
        with conn:
            conn.execute("INSERT OR IGNORE INTO stash_scopes(profile, league, created_at) VALUES(?,?,?)",
                         (profile, league, _now()))
        row = conn.execute("SELECT * FROM stash_scopes WHERE profile=? AND league=?", (profile, league)).fetchone()
    return row


def scope_by_id(conn: sqlite3.Connection, scope_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM stash_scopes WHERE id=?", (int(scope_id),)).fetchone()
    if row is None:
        raise LookupError(f"no stash with id {scope_id}")
    return row


def resolve_scope(conn: sqlite3.Connection, scope_id: int | None = None, league: str | None = None) -> sqlite3.Row:
    return scope_by_id(conn, scope_id) if scope_id else get_scope(conn, league)


def set_league(conn: sqlite3.Connection, league: str) -> dict[str, Any]:
    league = (league or "").strip()
    if not league:
        raise StashError("league is empty")
    with conn:
        db.set_meta(conn, "stash_league", league)
    return scope_view(conn, get_scope(conn, league))


def list_scopes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM stash_scopes ORDER BY league").fetchall()
    return [scope_view(conn, r) for r in rows]


def section_of(category: str | None) -> str:
    return next((s for s, categories in SECTIONS.items() if category in categories), OTHER_SECTION)


def group_of(category: str | None, item_type: str | None) -> str:
    """The list group of an item: the same rule as _GROUP in SQL."""
    return item_type if item_type and category in _SPLIT_CATEGORIES else category or OTHER_SECTION


def scope_view(conn: sqlite3.Connection, scope: sqlite3.Row) -> dict[str, Any]:
    counts = {s: 0 for s in STATUSES}
    for r in conn.execute("SELECT status, count(*) n FROM stash_items WHERE scope_id=? GROUP BY status", (scope["id"],)):
        counts[r["status"]] = r["n"]
    sections = {s: dict.fromkeys((*SECTIONS, OTHER_SECTION), 0) for s in STATUSES}
    for r in conn.execute("SELECT status, category, count(*) n FROM stash_items WHERE scope_id=? "
                          "GROUP BY status, category", (scope["id"],)):
        sections[r["status"]][section_of(r["category"])] += r["n"]
    tabs = [r["tab"] for r in conn.execute(
        "SELECT DISTINCT tab FROM stash_items WHERE scope_id=? AND tab IS NOT NULL AND status!='archived' ORDER BY tab",
        (scope["id"],))]
    return {"scope_id": scope["id"], "profile": scope["profile"], "league": scope["league"],
            "revision": scope["revision"], "confirmed_at": scope["confirmed_at"], "counts": counts,
            "section_counts": sections, "tabs": tabs}


def _bump(conn: sqlite3.Connection, scope_id: int) -> None:
    conn.execute("UPDATE stash_scopes SET revision=revision+1 WHERE id=?", (scope_id,))


def confirm_scope(conn: sqlite3.Connection, scope_id: int) -> dict[str, Any]:
    """The player says the stash list is up to date (shown next to every optimisation result)."""
    with conn:
        conn.execute("UPDATE stash_scopes SET confirmed_at=? WHERE id=?", (_now(), scope_id))
    return scope_view(conn, scope_by_id(conn, scope_id))


# ---------------------------------------------------------------- equipped items (from the snapshot)


def equipped_items(conn: sqlite3.Connection, snapshot_id: int | None = None, *,
                   socketed: bool = False) -> tuple[list[dict[str, Any]], sqlite3.Row | None]:
    """Items the character wears (active item set, both weapon sets), parsed like stash items.
    With `socketed`, also the jewels in the passive tree, as slot "Jewel <node id>"."""
    try:
        row = character.get_snapshot_row(conn, snapshot_id)
    except LookupError:
        return [], None
    xml = character.snapshot_xml(row)
    if xml is None:
        return [], row
    bases = itemtext.BaseTypes.load(conn)
    out = []
    for it in pobfile.list_items(xml):
        if socketed and it["role"] == "socketed":
            parsed = itemtext.parse_pob(it["text"], bases)
            out.extend({"slot": f"Jewel {node}", "xml_id": it["xml_id"], "text": it["text"], "item": parsed}
                       for node in it["socket_nodes"])
            continue
        if it["role"] not in ("equipped", "weapon_swap"):
            continue
        parsed = itemtext.parse_pob(it["text"], bases)
        for ref in it["references"]:
            if ref["active_set"]:
                out.append({"slot": ref["slot"], "xml_id": it["xml_id"], "text": it["text"], "item": parsed})
    return out, row


def fits_slot(item: dict[str, Any], slot: str) -> bool:
    """Whether a worn item's slot is one this item goes in (a jewel: any tree socket, "Jewel <node id>")."""
    if item.get("category") == "jewel":
        return slot.startswith("Jewel ")
    return slot in (item.get("slots") or [])


def _identity(item: dict[str, Any]) -> tuple:
    return (item.get("rarity"), (item.get("name") or "").lower(), (item.get("base") or "").lower(),
            tuple(sorted(m.lower() for m in item.get("explicits") or [])))


def matches_equipped(item: dict[str, Any], equipped: list[dict[str, Any]]) -> str | None:
    """Slot of an equipped item that looks like the same physical item, if any."""
    if item.get("rarity") == "NORMAL" or not item.get("explicits"):
        return None  # plain bases are common: not evidence of the same item
    ident = _identity(item)
    for e in equipped:
        if item.get("external_id") and item["external_id"] == e["item"].get("external_id"):
            return e["slot"]
        if _identity(e["item"]) == ident:
            return e["slot"]
    return None


# ---------------------------------------------------------------- adding


def _bases(conn: sqlite3.Connection) -> itemtext.BaseTypes:
    bases = itemtext.BaseTypes.load(conn)
    if not bases:
        gamedata.ensure_item_bases(conn)
        bases = itemtext.BaseTypes.load(conn)
    return bases


def _row_values(parsed: dict[str, Any]) -> dict[str, Any]:
    slots = parsed.get("slots") or []
    return {
        "external_id": parsed.get("external_id"), "fingerprint": parsed["fingerprint"],
        "name": parsed.get("name"), "base": parsed.get("base"), "item_type": parsed.get("type"),
        "slot": slots[0] if slots else None, "category": parsed.get("category"), "rarity": parsed.get("rarity"),
        "required_level": (parsed.get("requirements") or {}).get("level"),
        "raw": parsed["raw"], "parsed": db.pack({k: v for k, v in parsed.items() if k != "raw"}),
        "parser_version": parsed["parser_version"],
    }


def _insert(conn: sqlite3.Connection, scope_id: int, parsed: dict[str, Any], *, status: str, source: str,
            tab: str | None, session_id: int | None, review_reason: str | None = None,
            duplicate_of: int | None = None) -> int:
    v = _row_values(parsed)
    now = _now()
    item_id = conn.execute(
        "INSERT INTO stash_items(scope_id, tab, external_id, fingerprint, name, base, item_type, slot, category, rarity, "
        "required_level, status, review_reason, duplicate_of, source, session_id, raw, parsed, parser_version, "
        "created_at, last_seen, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (scope_id, tab, v["external_id"], v["fingerprint"], v["name"], v["base"], v["item_type"], v["slot"],
         v["category"], v["rarity"], v["required_level"], status, review_reason, duplicate_of, source, session_id,
         v["raw"], v["parsed"], v["parser_version"], now, now, now)).lastrowid
    conn.execute("INSERT INTO stash_events(scope_id, session_id, item_id, kind, before_data, after_version, created_at) "
                 "VALUES(?,?,?,?,?,?,?)", (scope_id, session_id, item_id, "add", None, 1, now))
    _bump(conn, scope_id)
    return item_id


def _can_store(parsed: dict[str, Any]) -> bool:
    # Jewels fit no gear slot (they go in passive tree sockets), so they are not is_equipment.
    is_jewel = parsed["type"] == "Jewel" and parsed.get("rarity") in itemtext.EQUIPMENT_RARITIES
    return parsed["is_equipment"] or is_jewel or parsed["type"] in itemtext.NOT_WORN


def classify(conn: sqlite3.Connection, scope_id: int, parsed: dict[str, Any], session_id: int | None,
             equipped: list[dict[str, Any]]) -> dict[str, Any]:
    """What adding this parsed item would do, without writing anything."""
    if not _can_store(parsed):
        reason = "not_equipment" if parsed.get("rarity") not in itemtext.EQUIPMENT_RARITIES else "unknown_type"
        return {"action": "ignore", "reason": reason}
    if parsed.get("external_id"):
        same = conn.execute("SELECT id FROM stash_items WHERE scope_id=? AND external_id=? AND status!='archived'",
                            (scope_id, parsed["external_id"])).fetchone()
        if same:
            return {"action": "already", "item_id": same["id"], "reason": "same_unique_id"}
    dup = conn.execute("SELECT id, session_id FROM stash_items WHERE scope_id=? AND fingerprint=? AND status!='archived' "
                       "ORDER BY id LIMIT 1", (scope_id, parsed["fingerprint"])).fetchone()
    if dup and session_id is not None and dup["session_id"] == session_id:
        return {"action": "already", "item_id": dup["id"], "reason": "copied_again"}
    worn = matches_equipped(parsed, equipped)
    if worn:
        return {"action": "review", "reason": "equipped", "equipped_slot": worn}
    if dup:
        if parsed["type"] == "Tablet" and _uses(parsed) != _uses(_parsed(get_row(conn, dup["id"]))):
            return {"action": "review", "reason": "changed", "duplicate_of": dup["id"]}
        return {"action": "review", "reason": "duplicate", "duplicate_of": dup["id"]}
    if parsed.get("rarity") in ("RARE", "UNIQUE") and parsed.get("name") and parsed.get("base"):
        # Same rare name and base with other mods: most likely the same item after crafting.
        older = conn.execute("SELECT id FROM stash_items WHERE scope_id=? AND rarity=? AND name=? AND base=? "
                             "AND status!='archived' ORDER BY id DESC LIMIT 1",
                             (scope_id, parsed["rarity"], parsed["name"], parsed["base"])).fetchone()
        if older and parsed.get("rarity") == "RARE":
            return {"action": "review", "reason": "changed", "duplicate_of": older["id"]}
    if parsed.get("unidentified"):
        return {"action": "review", "reason": "unidentified"}
    if parsed["type"] not in itemtext.NOT_WORN and "base_unknown" in parsed.get("warnings", []):
        return {"action": "review", "reason": "unknown_base"}
    return {"action": "add"}


def add_text(conn: sqlite3.Connection, text: str, *, scope_id: int, source: str = "paste", tab: str | None = None,
             session_id: int | None = None, force_distinct: bool = False) -> dict[str, Any]:
    """Parse and store one item. Returns {status: added | review | already | ignored, ...}."""
    if source not in ("clipboard", "paste", "pob"):
        raise StashError(f"unknown source {source}")
    parsed = itemtext.parse(text, _bases(conn))
    equipped, _ = equipped_items(conn, socketed=True)
    verdict = classify(conn, scope_id, parsed, session_id, equipped)
    if force_distinct and verdict["action"] == "already" and verdict["reason"] == "copied_again":
        verdict = {"action": "add"}
    result: dict[str, Any] = {"item": itemtext.summary(parsed), "section": section_of(parsed["category"]),
                              "group": group_of(parsed["category"], parsed["type"]), **{k: v for k, v in verdict.items() if k != "action"}}
    if verdict["action"] == "ignore":
        result["status"] = "ignored"
    elif verdict["action"] == "already":
        with conn:
            conn.execute("UPDATE stash_items SET last_seen=? WHERE id=?", (_now(), verdict["item_id"]))
            if session_id:
                conn.execute("UPDATE stash_sessions SET duplicates=duplicates+1, heartbeat_at=? WHERE id=?", (_now(), session_id))
        result["status"] = "already"
    else:
        review = verdict["action"] == "review"
        with conn:
            item_id = _insert(conn, scope_id, parsed, status="pending" if review else "available", source=source,
                              tab=tab, session_id=session_id, review_reason=verdict.get("reason") if review else None,
                              duplicate_of=verdict.get("duplicate_of"))
            if session_id:
                col = "review" if review else "added"
                conn.execute(f"UPDATE stash_sessions SET {col}={col}+1, heartbeat_at=? WHERE id=?", (_now(), session_id))
        result.update(status="review" if review else "added", item_id=item_id)
    if result["status"] == "ignored" and session_id:
        with conn:
            conn.execute("UPDATE stash_sessions SET ignored=ignored+1, heartbeat_at=? WHERE id=?", (_now(), session_id))
    return result


def preview_text(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    """Parse without saving: what the item is, which slots it fits, and what adding it would do."""
    parsed = itemtext.parse(text, _bases(conn))
    equipped, row = equipped_items(conn, socketed=True)
    out: dict[str, Any] = {"item": itemtext.summary(parsed), "fingerprint": parsed["fingerprint"],
                           "parser_version": parsed["parser_version"]}
    try:
        scope = get_scope(conn, create=False)
        out["would"] = classify(conn, scope["id"], parsed, None, equipped)
        out["scope_id"] = scope["id"]
    except LookupError:
        out["would"] = {"action": "add" if _can_store(parsed) else "ignore"}
    out["equipped_in_slots"] = [{"slot": e["slot"], "name": e["item"].get("name"), "base": e["item"].get("base")}
                                for e in equipped if fits_slot(parsed, e["slot"])]
    if row is not None:
        out["snapshot_id"] = row["id"]
    return out


# ---------------------------------------------------------------- PoB import (preview, then confirm)


def import_preview(conn: sqlite3.Connection, snapshot_id: int | None = None, scope_id: int | None = None) -> dict[str, Any]:
    """Items in a PoB save, grouped by how the save uses them. Nothing is stored yet."""
    row = character.get_snapshot_row(conn, snapshot_id)
    xml = character.snapshot_xml(row)
    if xml is None:
        raise LookupError("this snapshot was stored before the original XML was kept: save the build in PoB again")
    scope = resolve_scope(conn, scope_id)
    bases = _bases(conn)
    equipped, _ = equipped_items(conn, row["id"])
    entries = []
    for it in pobfile.list_items(xml):
        parsed = itemtext.parse_pob(it["text"], bases)
        e: dict[str, Any] = {"xml_id": it["xml_id"], "role": it["role"], "references": it["references"],
                             "item": itemtext.summary(parsed)}
        if it["role"] in ("equipped", "weapon_swap", "socketed"):
            e["importable"] = False
            e["why"] = ("socketed in the passive tree" if it["role"] == "socketed" else "worn by the character") + \
                ": read from the snapshot, not stored in the stash"
        else:
            verdict = classify(conn, scope["id"], parsed, None, equipped)
            e["importable"] = verdict["action"] in ("add", "review")
            e["would"] = verdict
        entries.append(e)
    counts: dict[str, int] = {}
    for e in entries:
        counts[e["role"]] = counts.get(e["role"], 0) + 1
    return {"snapshot_id": row["id"], "saved_at": row["saved_at"], "scope_id": scope["id"], "league": scope["league"],
            "counts": counts, "items": entries,
            "note": "items not worn may be experiments in PoB: import only those you still own"}


def confirm_import(conn: sqlite3.Connection, snapshot_id: int, xml_ids: Iterable[str], tab: str | None = None,
                   scope_id: int | None = None) -> dict[str, Any]:
    """Store the chosen items of a PoB save, all in one transaction (nothing is stored if one fails)."""
    row = character.get_snapshot_row(conn, snapshot_id)
    xml = character.snapshot_xml(row)
    if xml is None:
        raise LookupError("this snapshot has no XML")
    wanted = {str(x) for x in xml_ids}
    if not wanted:
        raise StashError("no items chosen")
    scope = resolve_scope(conn, scope_id)
    bases = _bases(conn)
    equipped, _ = equipped_items(conn, row["id"])
    items = {it["xml_id"]: it for it in pobfile.list_items(xml)}
    missing = wanted - set(items)
    if missing:
        raise StashError(f"not in this save: {', '.join(sorted(missing))}")
    results = []
    now = _now()
    with conn:  # one transaction: rolled back as a whole on any error
        session_id = conn.execute("INSERT INTO stash_sessions(scope_id, source, tab, started_at, heartbeat_at, ended_at, end_reason) "
                                  "VALUES(?,?,?,?,?,?,?)", (scope["id"], "pob", tab, now, now, now, "stopped")).lastrowid
        for xml_id in sorted(wanted, key=lambda x: int(x) if x.isdigit() else 0):
            it = items[xml_id]
            if it["role"] in ("equipped", "weapon_swap", "socketed"):
                raise StashError(f"item {xml_id} is worn by the character")
            parsed = itemtext.parse_pob(it["text"], bases)
            verdict = classify(conn, scope["id"], parsed, session_id, equipped)
            if verdict["action"] in ("ignore", "already"):
                results.append({"xml_id": xml_id, "status": verdict["action"], "reason": verdict.get("reason")})
                continue
            review = verdict["action"] == "review"
            item_id = _insert(conn, scope["id"], parsed, status="pending" if review else "available", source="pob",
                              tab=tab, session_id=session_id, review_reason=verdict.get("reason") if review else None,
                              duplicate_of=verdict.get("duplicate_of"))
            results.append({"xml_id": xml_id, "status": "review" if review else "added", "item_id": item_id,
                            "reason": verdict.get("reason")})
        added = sum(r["status"] == "added" for r in results)
        review_n = sum(r["status"] == "review" for r in results)
        conn.execute("UPDATE stash_sessions SET added=?, review=? WHERE id=?", (added, review_n, session_id))
    return {"session_id": session_id, "results": results, "added": added, "review": review_n}


# ---------------------------------------------------------------- reading


def _parsed(row: sqlite3.Row) -> dict[str, Any]:
    return db.unpack(row["parsed"])


def _uses(parsed: dict[str, Any]) -> int | None:
    uses = (parsed.get("properties") or {}).get("Uses Remaining")
    return int(uses) if uses else None


def _map_facts(row: sqlite3.Row, parsed: dict[str, Any]) -> dict[str, int]:
    """What tells one map item from another in a list: a Waystone's tier, a tablet's uses left."""
    if row["item_type"] == "Waystone":
        m = re.search(r"\(Tier (\d+)\)", row["base"] or row["name"] or "")
        return {"tier": int(m.group(1))} if m else {}
    uses = _uses(parsed) if row["item_type"] == "Tablet" else None
    return {} if uses is None else {"uses_remaining": uses}


def item_view(row: sqlite3.Row, include_raw: bool = False, compact: bool = False) -> dict[str, Any]:
    p = _parsed(row)
    out: dict[str, Any] = {
        "id": row["id"], "name": row["name"], "base": row["base"], "rarity": row["rarity"], "type": row["item_type"],
        "slots": p.get("slots") or [], "category": row["category"], "required_level": row["required_level"],
        "item_level": p.get("item_level"), "tab": row["tab"], "status": row["status"],
        "review_reason": row["review_reason"], "duplicate_of": row["duplicate_of"], "source": row["source"],
        "version": row["version"], "last_seen": row["last_seen"],
        "group": group_of(row["category"], row["item_type"]),
        **_map_facts(row, p),
    }
    if row["archived_reason"]:
        out["archived_reason"] = row["archived_reason"]
    if compact:
        out["mods"] = [m["text"] for m in p.get("mods") or [] if m["kind"] in ("implicit", "explicit", "rune")]
        if p.get("corrupted"):
            out["corrupted"] = True
        return {k: v for k, v in out.items() if v not in (None, [], "")}
    out.update({k: p.get(k) for k in ("requirements", "quality", "properties", "sockets", "implicits", "explicits",
                                      "runes", "enchants", "granted_skills", "flags", "unknown_lines", "warnings",
                                      "flavour")})
    out["mods"] = p.get("mods") or []
    out["created_at"] = row["created_at"]
    out["updated_at"] = row["updated_at"]
    out["parser_version"] = row["parser_version"]
    if include_raw:
        out["raw"] = row["raw"]
    return out


_CATEGORY = "coalesce(nullif(category, ''), 'other')"
# List groups: these categories hold several kinds of item, so they are split by item type.
_SPLIT_CATEGORIES = ("armour", "jewellery", "flask")
_GROUP = (f"CASE WHEN category IN ({', '.join(repr(c) for c in _SPLIT_CATEGORIES)}) THEN item_type "
          f"ELSE {_CATEGORY} END")


def _item_filter(scope_id: int, filters: dict[str, Any] | None) -> tuple[str, list[Any]]:
    f = filters or {}
    where, args = ["scope_id=?"], [scope_id]
    statuses = f.get("status") or ["available", "pending"]
    if isinstance(statuses, str):
        statuses = [statuses]
    bad = [s for s in statuses if s not in STATUSES]
    if bad:
        raise StashError(f"unknown status {bad[0]}")
    where.append(f"status IN ({','.join('?' * len(statuses))})")
    args += statuses
    if f.get("slot"):
        slots = [f["slot"]] if isinstance(f["slot"], str) else list(f["slot"])
        # an item fits a slot when its first slot is that one or its slot family (Ring 1/2, set I/II)
        family = set()
        for s in slots:
            family.add(s)
            family.update({"Ring 1": ["Ring 2"], "Ring 2": ["Ring 1"], "Weapon 1 Swap": ["Weapon 1"],
                           "Weapon 2 Swap": ["Weapon 2"]}.get(s, []))
        where.append(f"slot IN ({','.join('?' * len(family))})")
        args += sorted(family)
    if f.get("category"):
        where.append(f"{_CATEGORY}=?")
        args.append(f["category"])
    if f.get("group"):
        where.append(f"{_GROUP}=?")
        args.append(f["group"])
    if f.get("section"):
        if f["section"] == OTHER_SECTION:
            known = [c for categories in SECTIONS.values() for c in categories]
            where.append(f"{_CATEGORY} NOT IN ({','.join('?' * len(known))})")
        elif f["section"] in SECTIONS:
            known = SECTIONS[f["section"]]
            where.append(f"{_CATEGORY} IN ({','.join('?' * len(known))})")
        else:
            raise StashError(f"unknown section {f['section']}")
        args += known
    if f.get("tab"):
        where.append("tab=?")
        args.append(f["tab"])
    if f.get("rarity"):
        where.append("rarity=?")
        args.append(str(f["rarity"]).upper())
    if f.get("source"):
        where.append("source=?")
        args.append(f["source"])
    if f.get("max_level") not in (None, ""):
        where.append("(required_level IS NULL OR required_level<=?)")
        args.append(int(f["max_level"]))
    if f.get("min_level") not in (None, ""):
        where.append("required_level>=?")
        args.append(int(f["min_level"]))
    if f.get("q"):
        like = "%" + str(f["q"]).replace("%", r"\%").replace("_", r"\_") + "%"
        # raw text covers mods; the parsed blob is compressed and cannot be searched
        where.append(r"(name LIKE ? ESCAPE '\' OR base LIKE ? ESCAPE '\' OR raw LIKE ? ESCAPE '\')")
        args += [like, like, like]
    return " AND ".join(where), args


def _item_page(conn: sqlite3.Connection, where: str, args: list[Any], cursor: int | None, limit: int,
               include_raw: bool, compact: bool) -> dict[str, Any]:
    if cursor:
        where += " AND id<?"
        args = [*args, int(cursor)]
    sql = f"SELECT * FROM stash_items WHERE {where} ORDER BY id DESC LIMIT ?"
    rows = conn.execute(sql, (*args, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [item_view(r, include_raw, compact) for r in rows],
            "next_cursor": rows[-1]["id"] if more else None}


def list_items(conn: sqlite3.Connection, scope_id: int, filters: dict[str, Any] | None = None, cursor: int | None = None,
               limit: int = 50, include_raw: bool = False, compact: bool = False) -> dict[str, Any]:
    """A page of items, newest first. `next_cursor` continues the list (None at the end)."""
    where, args = _item_filter(scope_id, filters)
    limit = max(1, min(int(limit or 50), 200))
    scope = scope_by_id(conn, scope_id)
    total = conn.execute(f"SELECT count(*) FROM stash_items WHERE {where}", args).fetchone()[0]
    return {"scope_id": scope_id, "league": scope["league"], "revision": scope["revision"],
            "confirmed_at": scope["confirmed_at"], "total": total,
            **_item_page(conn, where, args, cursor, limit, include_raw, compact),
            "source": "local stash (items copied in game, pasted, or confirmed from PoB saves)"}


def list_groups(conn: sqlite3.Connection, scope_id: int, filters: dict[str, Any] | None = None,
                limit: int = 12) -> dict[str, Any]:
    """Return the count and first page of every matching group (see _GROUP)."""
    where, args = _item_filter(scope_id, filters)
    limit = max(1, min(int(limit or 12), 200))
    with conn:
        conn.execute("BEGIN")  # read counts and pages from the same snapshot during a clipboard scan
        scope_by_id(conn, scope_id)
        counts = conn.execute(f"SELECT {_GROUP} AS kind, count(*) AS total FROM stash_items "
                              f"WHERE {where} GROUP BY kind", args).fetchall()
        groups = [{"group": row["kind"], "total": row["total"],
                   **_item_page(conn, f"{where} AND {_GROUP}=?", [*args, row["kind"]], None, limit, False, True)}
                  for row in counts]
    return {"total": sum(group["total"] for group in groups), "groups": groups}


def matching_item_ids(conn: sqlite3.Connection, scope_id: int, filters: dict[str, Any]) -> list[int]:
    """Select matching items for the same filters used by the desktop list."""
    where, args = _item_filter(scope_id, filters)
    scope_by_id(conn, scope_id)
    return [row["id"] for row in conn.execute(f"SELECT id FROM stash_items WHERE {where}", args)]


def get_item(conn: sqlite3.Connection, item_id: int, include_raw: bool = False) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM stash_items WHERE id=?", (int(item_id),)).fetchone()
    if row is None:
        raise LookupError(f"no stash item {item_id}")
    return item_view(row, include_raw)


def get_row(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM stash_items WHERE id=?", (int(item_id),)).fetchone()
    if row is None:
        raise LookupError(f"no stash item {item_id}")
    return row


def available_items(conn: sqlite3.Connection, scope_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM stash_items WHERE scope_id=? AND status='available' ORDER BY id",
                        (scope_id,)).fetchall()


# ---------------------------------------------------------------- changing


_ROW_FIELDS = ("tab", "status", "review_reason", "archived_reason", "duplicate_of", "last_seen")


def _change(conn: sqlite3.Connection, row: sqlite3.Row, kind: str, expected_version: int | None,
            **fields: Any) -> sqlite3.Row:
    """Apply a change to one item with an event and a revision bump (caller holds the transaction)."""
    if expected_version is not None and row["version"] != int(expected_version):
        raise Conflict(f"item {row['id']} changed since it was read (version {row['version']}, expected {expected_version})")
    before = {k: row[k] for k in (*_ROW_FIELDS, "version")}
    sets = ", ".join(f"{k}=?" for k in fields)
    now = _now()
    # The row was read before this transaction took the write lock: apply only if nobody (the other
    # process, another bridge thread) changed it since, or the event would hold a stale `before`.
    if conn.execute(f"UPDATE stash_items SET {sets}, updated_at=?, version=version+1 WHERE id=? AND version=?",
                    (*fields.values(), now, row["id"], row["version"])).rowcount != 1:
        raise Conflict(f"item {row['id']} changed since it was read; reload and try again")
    conn.execute("INSERT INTO stash_events(scope_id, session_id, item_id, kind, before_data, after_version, created_at) "
                 "VALUES(?,?,?,?,?,?,?)", (row["scope_id"], None, row["id"], kind, db.pack(before), row["version"] + 1, now))
    _bump(conn, row["scope_id"])
    return conn.execute("SELECT * FROM stash_items WHERE id=?", (row["id"],)).fetchone()


def set_tab(conn: sqlite3.Connection, item_id: int, tab: str | None, expected_version: int | None = None) -> dict[str, Any]:
    tab = (tab or "").strip() or None
    with conn:
        row = _change(conn, get_row(conn, item_id), "update", expected_version, tab=tab)
    return item_view(row)


def _check_status(status: str, reason: str | None) -> None:
    if status not in STATUSES:
        raise StashError(f"unknown status {status}")
    if status == "archived" and reason not in ARCHIVE_REASONS:
        raise StashError(f"archive reason must be one of {', '.join(ARCHIVE_REASONS)}")


def _set_status(conn: sqlite3.Connection, row: sqlite3.Row, status: str, reason: str | None,
                expected_version: int | None) -> sqlite3.Row:
    """set_status inside the caller's transaction."""
    kind = "archive" if status == "archived" else "restore" if row["status"] == "archived" else "update"
    fields: dict[str, Any] = {"status": status, "archived_reason": reason if status == "archived" else None}
    if status == "available":
        fields["review_reason"] = None
    if status != "archived" and row["external_id"]:
        other = conn.execute("SELECT id FROM stash_items WHERE scope_id=? AND external_id=? AND status!='archived' AND id!=?",
                             (row["scope_id"], row["external_id"], row["id"])).fetchone()
        if other:
            raise Conflict(f"item {other['id']} is the same game item and is already in the stash")
    return _change(conn, row, kind, expected_version, **fields)


def set_status(conn: sqlite3.Connection, item_id: int, status: str, reason: str | None = None,
               expected_version: int | None = None) -> dict[str, Any]:
    """Confirm (pending -> available), archive (sold, discarded...) or restore an item."""
    _check_status(status, reason)
    row = get_row(conn, item_id)
    with conn:
        row = _set_status(conn, row, status, reason, expected_version)
    return item_view(row)


def _scope_rows(conn: sqlite3.Connection, scope_id: int, item_ids: Iterable[int]) -> list[sqlite3.Row]:
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        raise StashError("no items given")
    rows = conn.execute(f"SELECT * FROM stash_items WHERE scope_id=? AND id IN ({','.join('?' * len(ids))}) ORDER BY id",
                        (scope_id, *ids)).fetchall()
    if len(rows) != len(ids):
        missing = sorted(set(ids) - {r["id"] for r in rows})
        raise LookupError(f"no stash item {missing[0]} in this league")
    return rows


def _row_copy(row: sqlite3.Row) -> dict[str, Any]:
    """The whole row as JSON (the parsed blob as base64), kept in a delete event so undo can put it back."""
    return {k: {"b64": base64.b64encode(row[k]).decode("ascii")} if isinstance(row[k], bytes) else row[k]
            for k in row.keys()}


def _row_restore(copy: dict[str, Any]) -> dict[str, Any]:
    return {k: base64.b64decode(v["b64"]) if isinstance(v, dict) and "b64" in v else v for k, v in copy.items()}


def _delete(conn: sqlite3.Connection, row: sqlite3.Row, expected_version: int | None = None) -> int:
    """Delete one item inside the caller's transaction; returns the event id that can undo it."""
    if expected_version is not None and row["version"] != int(expected_version):
        raise Conflict(f"item {row['id']} changed since it was read (version {row['version']}, expected {expected_version})")
    # Same guard as _change: only the version that was read is deleted.
    if conn.execute("DELETE FROM stash_items WHERE id=? AND version=?", (row["id"], row["version"])).rowcount != 1:
        raise Conflict(f"item {row['id']} changed since it was read; reload and try again")
    event_id = conn.execute(
        "INSERT INTO stash_events(scope_id, session_id, item_id, kind, before_data, after_version, created_at) "
        "VALUES(?,?,?,?,?,?,?)", (row["scope_id"], None, row["id"], "delete", db.pack(_row_copy(row)), None, _now())).lastrowid
    _bump(conn, row["scope_id"])
    return event_id


def delete_items(conn: sqlite3.Connection, scope_id: int, item_ids: Iterable[int]) -> dict[str, Any]:
    """Delete items from the stash, in one transaction: all or none.

    Each deletion keeps a copy of the row in its event, so `undo_many(event_ids)` (or undo of one
    event) puts the items back as they were.
    """
    rows = _scope_rows(conn, scope_id, item_ids)
    with conn:
        event_ids = [_delete(conn, row) for row in rows]
    return {"deleted": len(event_ids), "event_ids": event_ids}


def archived_ids(conn: sqlite3.Connection, scope_id: int) -> list[int]:
    """Items archived by older versions of the app (before deleting replaced archiving)."""
    return [r["id"] for r in conn.execute("SELECT id FROM stash_items WHERE scope_id=? AND status='archived'", (scope_id,))]


def resolve_review(conn: sqlite3.Connection, item_id: int, action: str, expected_version: int | None = None) -> dict[str, Any]:
    """Answer a pending item's question.

    distinct: a different physical item (keep both); same: the same item copied again (delete this copy);
    replace: this is the newer version of `duplicate_of` after crafting (delete the old one);
    not_owned: not the player's item (delete it). Deleted items can be put back with undo.
    """
    row = get_row(conn, item_id)
    if row["status"] != "pending":
        raise StashError("only items waiting for review can be resolved")
    orig = None
    if row["duplicate_of"]:  # may have been deleted since
        orig = conn.execute("SELECT * FROM stash_items WHERE id=?", (row["duplicate_of"],)).fetchone()
    with conn:
        if action == "distinct":
            row = _change(conn, row, "resolve", expected_version, status="available", review_reason=None, duplicate_of=None)
        elif action == "same":
            if orig is not None:
                _change(conn, orig, "update", None, last_seen=_now())
            return {"id": item_id, "deleted": True, "event_id": _delete(conn, row, expected_version)}
        elif action == "replace":
            if not row["duplicate_of"]:
                raise StashError("this item does not replace another one")
            if orig is not None:
                _delete(conn, orig)
            row = _change(conn, row, "resolve", expected_version, status="available", review_reason=None, duplicate_of=None)
        elif action == "not_owned":
            return {"id": item_id, "deleted": True, "event_id": _delete(conn, row, expected_version)}
        else:
            raise StashError(f"unknown action {action}")
    return item_view(row)


def undo(conn: sqlite3.Connection, scope_id: int, event_id: int | None = None) -> dict[str, Any]:
    """Undo the latest change (or a given one). Refused when the item was changed again since."""
    if event_id is None:
        ev = conn.execute("SELECT * FROM stash_events WHERE scope_id=? AND undone_at IS NULL ORDER BY id DESC LIMIT 1",
                          (scope_id,)).fetchone()
    else:
        ev = conn.execute("SELECT * FROM stash_events WHERE id=? AND scope_id=?", (int(event_id), scope_id)).fetchone()
    if ev is None:
        raise LookupError("nothing to undo")
    with conn:
        return _undo_event(conn, scope_id, ev)


def undo_many(conn: sqlite3.Connection, scope_id: int, event_ids: Iterable[int]) -> dict[str, Any]:
    """Undo a batch (delete_items' event_ids), newest first, in one transaction: all or none."""
    ids = sorted({int(i) for i in event_ids}, reverse=True)
    if not ids:
        raise LookupError("nothing to undo")
    evs = conn.execute(f"SELECT * FROM stash_events WHERE scope_id=? AND id IN ({','.join('?' * len(ids))}) ORDER BY id DESC",
                       (scope_id, *ids)).fetchall()
    if len(evs) != len(ids):
        raise LookupError("some of these changes no longer exist")
    with conn:
        done = [_undo_event(conn, scope_id, ev) for ev in evs]
    return {"undone": len(done), "item_ids": [d["item_id"] for d in done]}


def _undo_event(conn: sqlite3.Connection, scope_id: int, ev: sqlite3.Row) -> dict[str, Any]:
    """Undo one event inside the caller's transaction."""
    if ev["undone_at"]:
        raise Conflict("this change was already undone")
    if ev["kind"] == "delete":
        return _undo_delete(conn, scope_id, ev)
    row = conn.execute("SELECT * FROM stash_items WHERE id=?", (ev["item_id"],)).fetchone()
    if row is None:
        raise Conflict("the item no longer exists")
    if row["version"] != ev["after_version"]:
        raise Conflict(f"{row['name'] or row['base'] or 'the item'} was changed again after this; undo that first")
    now = _now()
    # Checked again under the write lock: another undo or change may have come in since the read.
    if conn.execute("UPDATE stash_events SET undone_at=? WHERE id=? AND undone_at IS NULL",
                    (now, ev["id"])).rowcount != 1:
        raise Conflict("this change was already undone")
    if ev["kind"] == "add":
        changed = conn.execute("DELETE FROM stash_items WHERE id=? AND version=?", (row["id"], ev["after_version"]))
    else:
        before = db.unpack(ev["before_data"])
        fields = {k: before.get(k) for k in _ROW_FIELDS}
        # Back to the version it had before the change: the row is exactly as it was then, so the
        # previous event can be undone next, and anyone holding the newer version gets a conflict.
        changed = conn.execute(
            f"UPDATE stash_items SET {', '.join(f'{k}=?' for k in fields)}, updated_at=?, version=? "
            "WHERE id=? AND version=?", (*fields.values(), now, before["version"], row["id"], ev["after_version"]))
    if changed.rowcount != 1:
        raise Conflict(f"{row['name'] or row['base'] or 'the item'} was changed again after this; undo that first")
    _bump(conn, scope_id)
    return {"undone": ev["kind"], "event_id": ev["id"], "item_id": ev["item_id"],
            "name": row["name"] or row["base"]}


def _undo_delete(conn: sqlite3.Connection, scope_id: int, ev: sqlite3.Row) -> dict[str, Any]:
    """Put a deleted item back as it was (a new id if its old one was taken since)."""
    if conn.execute("UPDATE stash_events SET undone_at=? WHERE id=? AND undone_at IS NULL",
                    (_now(), ev["id"])).rowcount != 1:
        raise Conflict("this change was already undone")
    item = _row_restore(db.unpack(ev["before_data"]))
    if conn.execute("SELECT 1 FROM stash_items WHERE id=?", (item["id"],)).fetchone():
        del item["id"]
    try:
        new_id = conn.execute(f"INSERT INTO stash_items({', '.join(item)}) VALUES({', '.join('?' * len(item))})",
                              tuple(item.values())).lastrowid
    except sqlite3.IntegrityError:  # the unique game id: the same item was added again since
        raise Conflict(f"{item.get('name') or item.get('base') or 'the item'} is already in the stash again") from None
    _bump(conn, scope_id)
    return {"undone": "delete", "event_id": ev["id"], "item_id": new_id, "name": item.get("name") or item.get("base")}


def recent_events(conn: sqlite3.Connection, scope_id: int, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.id, e.kind, e.item_id, e.created_at, e.undone_at, i.name, i.base, e.before_data FROM stash_events e "
        "LEFT JOIN stash_items i ON i.id=e.item_id WHERE e.scope_id=? ORDER BY e.id DESC LIMIT ?",
        (scope_id, limit)).fetchall()
    out = []
    for r in rows:
        e = dict(r)
        blob = e.pop("before_data")
        if e["name"] is None and e["base"] is None and e["kind"] == "delete" and blob:
            gone = db.unpack(blob)  # the item no longer exists: its name comes from the deleted copy
            e["name"], e["base"] = gone.get("name"), gone.get("base")
        out.append(e)
    return out


# ---------------------------------------------------------------- scan sessions


def start_session(conn: sqlite3.Connection, scope_id: int, source: str, tab: str | None = None) -> int:
    now = _now()
    with conn:
        return conn.execute("INSERT INTO stash_sessions(scope_id, source, tab, started_at, heartbeat_at) VALUES(?,?,?,?,?)",
                            (scope_id, source, tab, now, now)).lastrowid


def heartbeat(conn: sqlite3.Connection, session_id: int) -> None:
    with conn:
        conn.execute("UPDATE stash_sessions SET heartbeat_at=? WHERE id=? AND ended_at IS NULL", (_now(), session_id))


def end_session(conn: sqlite3.Connection, session_id: int, reason: str = "stopped") -> dict[str, Any]:
    with conn:
        conn.execute("UPDATE stash_sessions SET ended_at=?, end_reason=? WHERE id=? AND ended_at IS NULL",
                     (_now(), reason, session_id))
    return session_view(conn, session_id)


def session_view(conn: sqlite3.Connection, session_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM stash_sessions WHERE id=?", (session_id,)).fetchone()
    if row is None:
        raise LookupError(f"no scan session {session_id}")
    return dict(row)


def close_stale_sessions(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Sessions left open by an app that was closed abruptly are ended as interrupted."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - STALE_SESSION).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute("UPDATE stash_sessions SET ended_at=?, end_reason='interrupted' "
                           "WHERE ended_at IS NULL AND coalesce(heartbeat_at, started_at) < ?",
                           (now.isoformat(timespec="seconds"), cutoff))
    return cur.rowcount
