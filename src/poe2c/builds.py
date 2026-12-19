"""Imported build guides: storage, lookup by level, and stage-to-stage changes."""

from __future__ import annotations

import sqlite3
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import buildfile, db
from .buildfile import clean_text

SLOT_LABELS = {
    "Weapon1": "Main hand (set I)",
    "Offhand1": "Off hand (set I)",
    "Weapon2": "Main hand (set II)",
    "Offhand2": "Off hand (set II)",
    "Helm1": "Helmet",
    "BodyArmour1": "Body armour",
    "Gloves1": "Gloves",
    "Boots1": "Boots",
    "Amulet1": "Amulet",
    "Belt1": "Belt",
    "Ring1": "Ring (left)",
    "Ring2": "Ring (right)",
}


# Guide slot codes (game inventory ids) -> PoB slot names, which the UI and comparisons key on.
GUIDE_TO_POB_SLOT = {
    "Weapon1": "Weapon 1", "Offhand1": "Weapon 2", "Weapon2": "Weapon 1 Swap", "Offhand2": "Weapon 2 Swap",
    "Helm1": "Helmet", "BodyArmour1": "Body Armour", "Gloves1": "Gloves", "Boots1": "Boots",
    "Amulet1": "Amulet", "Belt1": "Belt", "Ring1": "Ring 1", "Ring2": "Ring 2",
}


def pob_slot(slot: str | None, x: int = 0) -> str:
    """The PoB slot name for a guide slot; flasks and charms are numbered by their x position."""
    if slot in GUIDE_TO_POB_SLOT:
        return GUIDE_TO_POB_SLOT[slot]
    if slot in ("Flask1", "Charm1"):
        return f"{slot[:-1]} {x + 1}"
    return slot or "?"


def slot_label(slot: str | None, x: int = 0) -> str:
    if slot in SLOT_LABELS:
        return SLOT_LABELS[slot]
    if slot in ("Flask1", "Charm1"):
        return f"{slot[:-1]} {x + 1}"
    return slot or "?"


# Game data tables as read by Resolver, kept per process: loading ~7,400 rows took 6 ms, and one window
# focus needed them three times. Game data changes only with `gamedata update`, which sets
# gamedata_updated_at; the row counts also catch rows written without it (tests).
_GAME_TABLES: dict[tuple[Any, ...], tuple[dict, dict, dict, dict]] = {}
_game_tables_lock = threading.Lock()


def _game_tables(conn: sqlite3.Connection) -> tuple[dict, dict, dict, dict]:
    key = (conn.execute("PRAGMA database_list").fetchone()["file"], db.get_meta(conn, "gamedata_updated_at"),
           *conn.execute("SELECT (SELECT count(*) FROM gems), (SELECT count(*) FROM passives), "
                         "(SELECT count(*) FROM ascendancies)").fetchone())
    with _game_tables_lock:
        tables = _GAME_TABLES.get(key)
    if tables is None:
        gems = {r["gem_key"]: r for r in conn.execute("SELECT * FROM gems")}
        passives = {r["string_id"]: r for r in conn.execute("SELECT * FROM passives")}
        by_skill = {r["skill"]: r["string_id"] for r in passives.values()}
        ascendancies = {r["code"]: r for r in conn.execute("SELECT * FROM ascendancies")}
        tables = (gems, passives, by_skill, ascendancies)
        with _game_tables_lock:
            _GAME_TABLES.clear()  # one database at a time in practice
            _GAME_TABLES[key] = tables
    return tables


class Resolver:
    """Turns game ids into names using the game data table. Unknown ids stay as ids.
    The tables are shared between instances: read them, never change them."""

    def __init__(self, conn: sqlite3.Connection):
        self.gems, self.passives, self.by_skill, self.ascendancies = _game_tables(conn)
        self.unresolved: set[str] = set()

    @property
    def has_data(self) -> bool:
        return bool(self.gems and self.passives)

    def gem(self, key: str) -> str:
        row = self.gems.get(key)
        if row is None:
            self.unresolved.add(key)
            return key
        return row["name"]

    def gem_type(self, key: str) -> str | None:
        row = self.gems.get(key)
        return row["gem_type"] if row else None

    def gem_family(self, key: str) -> str | None:
        row = self.gems.get(key)
        return row["family"] if row else None

    def string_id(self, skill: int) -> str:
        """Numeric passive node id (PoB, GGG API) -> internal id used by build files."""
        return self.by_skill.get(skill) or f"#{skill}"

    def passive(self, string_id: str) -> sqlite3.Row | None:
        row = self.passives.get(string_id)
        if row is None:
            self.unresolved.add(string_id)
        return row

    def ascendancy(self, code: str | None) -> str | None:
        if not code:
            return None
        row = self.ascendancies.get(code)
        return f"{row['name']} ({row['class_name']})" if row else code


# ---------------------------------------------------------------- import


def _stage_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    changes = []
    for key in ("skills", "passives", "gear"):
        if old.get(key) != new.get(key):
            changes.append(key)
    return changes


def import_path(conn: sqlite3.Connection, path: Path) -> dict[str, Any]:
    return _store_guide(conn, buildfile.read(path))


def import_paths(conn: sqlite3.Connection, paths: list[Path]) -> list[dict[str, Any]]:
    """Import zips and folders one by one; loose `.build` files picked together are one guide's stages.

    A path that cannot be read gives `{"path", "error"}` in its place; the others are still imported.
    """
    paths = [Path(p) for p in paths]
    loose = [p for p in paths if p.is_file() and p.suffix.lower() == ".build"]
    jobs: list[tuple[str, Any]] = [(p.name, lambda p=p: buildfile.read(p)) for p in paths if p not in loose]
    if loose:
        jobs.append((", ".join(p.name for p in loose), lambda: buildfile.read_files(loose)))
    results = []
    for name, read in jobs:
        try:
            results.append(_store_guide(conn, read()))
        except (LookupError, ValueError, OSError) as e:
            results.append({"path": name, "error": f"{name}: {e}"})
    return results


def _same_guide(conn: sqlite3.Connection, guide: buildfile.Guide) -> sqlite3.Row | None:
    """The stored build this guide updates, if any.

    The same guide imported from its zip has the whole title, and from its extracted `.build` files a
    title cut short. Matched on the guide link plus one title starting with the other. Mobalytics also
    moves guides to new links: then the same author, one title starting with the other and a stage
    name in common (stage names carry the title) make it the same guide.
    """
    row = conn.execute("SELECT * FROM builds WHERE title=?", (guide.title,)).fetchone()
    if row:
        return row

    def titles_match(r: sqlite3.Row) -> bool:
        return guide.title.startswith(r["title"]) or (guide.title_cut and r["title"].startswith(guide.title))

    if guide.link:
        for r in conn.execute("SELECT * FROM builds WHERE link=? ORDER BY length(title) DESC", (guide.link,)):
            if titles_match(r):
                return r
    if guide.author:
        stage_names = {s.name for s in guide.stages}
        for r in conn.execute("SELECT * FROM builds WHERE author=? ORDER BY length(title) DESC", (guide.author,)):
            if titles_match(r) and any(n["name"] in stage_names for n in conn.execute(
                    "SELECT name FROM build_stages WHERE build_id=?", (r["id"],))):
                return r
    return None


def _store_guide(conn: sqlite3.Connection, guide: buildfile.Guide) -> dict[str, Any]:
    existing = _same_guide(conn, guide)
    if existing and guide.title_cut and len(existing["title"]) > len(guide.title):
        guide.title = existing["title"]  # keep the longer title already stored
    if existing and existing["content_hash"] == guide.content_hash:
        if existing["title"] != guide.title:
            with conn:
                conn.execute("UPDATE builds SET title=? WHERE id=?", (guide.title, existing["id"]))
        return {"status": "unchanged", "build_id": existing["id"], "title": guide.title}

    changes: list[str] = []
    if existing:
        old = {(r["name"]): db.unpack(r["data"]) for r in conn.execute(
            "SELECT name, data FROM build_stages WHERE build_id=?", (existing["id"],))}
        new_names = {s.name for s in guide.stages}
        for s in guide.stages:
            if s.name not in old:
                changes.append(f"new stage: {s.name}")
            else:
                diff = _stage_changes(old[s.name], s.to_json())
                if diff:
                    changes.append(f"changed {', '.join(diff)} in: {s.name}")
        changes += [f"removed stage: {n}" for n in old if n not in new_names]

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        if existing:
            build_id = existing["id"]
            conn.execute(
                "UPDATE builds SET title=?, author=?, link=?, ascendancy=?, source_name=?, content_hash=?, imported_at=? "
                "WHERE id=?",
                (guide.title, guide.author, guide.link, guide.ascendancy, guide.source_name, guide.content_hash, now,
                 build_id))
            conn.execute("DELETE FROM build_stages WHERE build_id=?", (build_id,))
        else:
            build_id = conn.execute(
                "INSERT INTO builds(title, author, link, ascendancy, source_name, content_hash, imported_at) VALUES(?,?,?,?,?,?,?)",
                (guide.title, guide.author, guide.link, guide.ascendancy, guide.source_name, guide.content_hash, now)).lastrowid
        conn.executemany(
            "INSERT INTO build_stages(build_id, idx, name, level_min, level_max, data) VALUES(?,?,?,?,?,?)",
            [(build_id, i, s.name, s.level_min, s.level_max, db.pack(s.to_json())) for i, s in enumerate(guide.stages)])

    warnings = [f"{s.name}: {w}" for s in guide.stages for w in s.warnings]
    return {"status": "updated" if existing else "imported", "build_id": build_id, "title": guide.title,
            "stages": len(guide.stages), "changes": changes, "warnings": warnings}


# ---------------------------------------------------------------- queries


def list_builds(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    res = Resolver(conn)
    out = []
    for b in conn.execute("SELECT * FROM builds ORDER BY imported_at DESC"):
        stages = conn.execute(
            "SELECT idx, name, level_min, level_max FROM build_stages WHERE build_id=? ORDER BY idx", (b["id"],)).fetchall()
        out.append({
            "id": b["id"], "title": b["title"], "author": b["author"], "link": b["link"],
            "ascendancy": res.ascendancy(b["ascendancy"]), "imported_at": b["imported_at"],
            "stages": [{"name": s["name"], "levels": f"{s['level_min']}-{s['level_max']}"} for s in stages],
        })
    return out


def find_build(conn: sqlite3.Connection, build: str | int | None) -> sqlite3.Row:
    rows = conn.execute("SELECT * FROM builds ORDER BY imported_at DESC").fetchall()
    if not rows:
        raise LookupError("no build imported yet; import a Mobalytics .build zip first")
    if build is None or build == "":
        if len(rows) == 1:
            return rows[0]
        raise LookupError("several builds imported; pass build= one of: " + "; ".join(f"{r['id']}: {r['title']}" for r in rows))
    if isinstance(build, int) or str(build).isdigit():
        for r in rows:
            if r["id"] == int(build):
                return r
    matches = [r for r in rows if str(build).lower() in r["title"].lower()]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise LookupError(f"no build matches {build!r}")
    raise LookupError(f"{build!r} matches several builds: " + "; ".join(r["title"] for r in matches))


def _stage_for_level(conn: sqlite3.Connection, build_id: int, level: int) -> tuple[sqlite3.Row, list[sqlite3.Row]]:
    stages = conn.execute("SELECT * FROM build_stages WHERE build_id=? ORDER BY idx", (build_id,)).fetchall()
    chosen = stages[0]
    for s in stages:
        if s["level_min"] <= level:
            chosen = s
    return chosen, stages


def _active(item: dict[str, Any], level: int) -> bool:
    lo, hi = item.get("from"), item.get("to")
    return (lo is None or lo <= level) and (hi is None or level <= hi)


START_KINDS = ("class_start", "ascendancy_start")


def _passive_summary(res: Resolver, passives: list[dict[str, Any]]) -> dict[str, Any]:
    # Class and ascendancy start nodes are free: they are not points the player spends.
    passives = [p for p in passives if (row := res.passives.get(p["id"])) is None or row["kind"] not in START_KINDS]
    by_set = Counter("shared" if not p.get("weapon_set") else f"weapon_set_{p['weapon_set']}" for p in passives)
    notable, keystone, ascendancy, other = [], [], [], Counter()
    for p in passives:
        row = res.passive(p["id"])
        if row is None:
            other[p["id"]] += 1  # unknown to the game data: keep the raw id visible
            continue
        entry = {"name": row["name"], "stats": row["stats"].split("\n") if row["stats"] else []}
        if p.get("weapon_set"):
            entry["weapon_set"] = p["weapon_set"]
        if row["ascendancy"]:
            ascendancy.append(entry)
        elif row["kind"] == "keystone":
            keystone.append(entry)
        elif row["kind"] == "notable":
            notable.append(entry)
        else:
            other[row["name"] or p["id"]] += 1
    return {
        "total_points": len(passives),
        "by_weapon_set": dict(by_set),
        "keystones": keystone,
        "notables": notable,
        "ascendancy": ascendancy,
        "small_nodes": dict(other.most_common()),
    }


def guide_notes(conn: sqlite3.Connection, build_id: int, stage: sqlite3.Row) -> dict[str, str]:
    levels = f"{stage['level_min']}-{stage['level_max']}"
    rows = dict(conn.execute("SELECT levels, body FROM guide_notes WHERE build_id=? AND levels IN ('', ?)",
                             (build_id, levels)))
    return {"common": rows.get("", ""), "stage": rows.get(levels, "")}


def save_guide_note(conn: sqlite3.Connection, build_id: int, levels: str, text: str) -> dict[str, str]:
    if not isinstance(text, str) or len(text) > 100_000:
        raise ValueError("Ghi chú tối đa 100.000 ký tự.")
    ranges = {f"{a}-{b}" for a, b in conn.execute(
        "SELECT level_min, level_max FROM build_stages WHERE build_id=?", (build_id,))}
    if not ranges or (levels != "" and levels not in ranges):
        raise ValueError("Giai đoạn này không còn tồn tại. Hãy mở lại guide.")
    body = text.strip()
    with conn:
        if body:
            conn.execute("INSERT INTO guide_notes(build_id, levels, body) VALUES(?,?,?) "
                         "ON CONFLICT(build_id, levels) DO UPDATE SET body=excluded.body", (build_id, levels, body))
        else:
            conn.execute("DELETE FROM guide_notes WHERE build_id=? AND levels=?", (build_id, levels))
    return {"body": body}


def stage_view(conn: sqlite3.Connection, level: int, build: str | int | None = None) -> dict[str, Any]:
    b = find_build(conn, build)
    stage, stages = _stage_for_level(conn, b["id"], level)
    data = db.unpack(stage["data"])
    res = Resolver(conn)

    skills = [{
        "name": res.gem(s["id"]),
        "type": res.gem_type(s["id"]),
        "from_level": s["from"],
        "active_at_level": _active(s, level),
        "supports": [res.gem(x) for x in s["supports"]],
    } for s in data["skills"]]
    gear = [{
        "slot": slot_label(g["slot"], g["x"]),
        "slot_key": pob_slot(g["slot"], g["x"]),
        "from_level": g["from"],
        "active_at_level": _active(g, level),
        "suggestion": clean_text(g["text"]),
    } for g in data["gear"]]
    later = [s for s in stages if s["idx"] > stage["idx"]]

    return {
        "build": {"id": b["id"], "title": b["title"], "author": b["author"], "link": b["link"],
                  "ascendancy": res.ascendancy(b["ascendancy"])},
        "level": level,
        "stage": {"name": stage["name"], "levels": f"{stage['level_min']}-{stage['level_max']}",
                  "number": stage["idx"] + 1, "of": len(stages)},
        "next_stage": {"name": later[0]["name"], "from_level": later[0]["level_min"]} if later else None,
        "skills": skills,
        "passives": _passive_summary(res, data["passives"]),
        "gear": gear,
        "notes": data.get("warnings") or [],
        "guide_notes": guide_notes(conn, b["id"], stage),
        "unresolved_ids": sorted(res.unresolved),
        "source": {"file": b["source_name"], "imported_at": b["imported_at"],
                   "names_from_game_data": res.has_data},
    }


def stage_changes(conn: sqlite3.Connection, from_level: int, to_level: int, build: str | int | None = None) -> dict[str, Any]:
    b = find_build(conn, build)
    s_from, _ = _stage_for_level(conn, b["id"], from_level)
    s_to, _ = _stage_for_level(conn, b["id"], to_level)
    a, z = db.unpack(s_from["data"]), db.unpack(s_to["data"])
    res = Resolver(conn)

    a_sk = {s["id"]: s for s in a["skills"]}
    z_sk = {s["id"]: s for s in z["skills"]}
    supports_changed = []
    for sid in a_sk.keys() & z_sk.keys():
        old, new = a_sk[sid]["supports"], z_sk[sid]["supports"]
        added = [res.gem(x) for x in new if x not in old]
        removed = [res.gem(x) for x in old if x not in new]
        if added or removed:
            supports_changed.append({"skill": res.gem(sid), "add": added, "remove": removed})

    a_p = {p["id"]: p for p in a["passives"]}
    z_p = {p["id"]: p for p in z["passives"]}
    added_p = [z_p[k] for k in z_p if k not in a_p]
    removed_p = [a_p[k] for k in a_p if k not in z_p]

    def gear_key(g: dict[str, Any]) -> str:
        return f"{g['slot']}:{g['x']},{g['y']}"

    a_g = {gear_key(g): g for g in a["gear"]}
    z_g = {gear_key(g): g for g in z["gear"]}
    gear = [{"slot": slot_label(g["slot"], g["x"]), "from": clean_text(a_g[k]["text"]) if k in a_g else None, "to": clean_text(g["text"])}
            for k, g in z_g.items() if k not in a_g or a_g[k]["text"] != g["text"]]
    gear += [{"slot": slot_label(g["slot"], g["x"]), "from": clean_text(g["text"]), "to": None} for k, g in a_g.items() if k not in z_g]

    return {
        "build": b["title"],
        "from_stage": {"name": s_from["name"], "levels": f"{s_from['level_min']}-{s_from['level_max']}"},
        "to_stage": {"name": s_to["name"], "levels": f"{s_to['level_min']}-{s_to['level_max']}"},
        "skills_added": [{"name": res.gem(s["id"]), "from_level": s["from"], "supports": [res.gem(x) for x in s["supports"]]}
                         for k, s in z_sk.items() if k not in a_sk],
        "skills_removed": [res.gem(k) for k in a_sk if k not in z_sk],
        "supports_changed": supports_changed,
        "passives_added": _passive_summary(res, added_p),
        "passives_removed": _passive_summary(res, removed_p),
        "gear_changed": gear,
        "unresolved_ids": sorted(res.unresolved),
    }
