"""Imported build guides: storage, stage lookup, and stage-to-stage changes.

A stage named with a level range is chosen by the character's level. A stage named without one is a
phase ("Early", "Midgame", "Uber Endgame"): the player moves between phases when their gear and
goals change, not at a level, so the player chooses it (builds.current_stage) and it stays chosen.
"""

from __future__ import annotations

import re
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

    def is_meta(self, key: str) -> bool:
        """A gem that other skill gems are socketed into, by PoB's "Meta" tag."""
        row = self.gems.get(key)
        return bool(row) and "Meta" in (row["tags"] or "").split(", ")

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


def stage_key(stage: sqlite3.Row) -> str:
    """Stable name of a stage across guide updates: its level range "22-30", or its phase "Midgame"."""
    phase = buildfile.stage_phase(stage["name"])
    return phase if phase is not None else f"{stage['level_min']}-{stage['level_max']}"


def stage_info(stage: sqlite3.Row) -> dict[str, Any]:
    """number counts from 1 in guide order; levels is None for a phase (a stage without a level range)."""
    phase = buildfile.stage_phase(stage["name"])
    levels = None if phase is not None else f"{stage['level_min']}-{stage['level_max']}"
    return {"number": stage["idx"] + 1, "idx": stage["idx"], "name": stage["name"], "phase": phase,
            "levels": levels, "key": phase if phase is not None else levels,
            "label": phase if phase is not None else f"lv {levels}"}


def _stages(conn: sqlite3.Connection, build_id: int) -> list[sqlite3.Row]:
    stages = conn.execute("SELECT * FROM build_stages WHERE build_id=? ORDER BY idx", (build_id,)).fetchall()
    if not stages:
        raise LookupError("the guide has no stages; import it again")
    return stages


def _match_stage(stages: list[sqlite3.Row], stage: str | int) -> sqlite3.Row:
    """A stage by its number (1 = first) or its name: key ("Midgame", "22-30"), or part of the stage name."""
    text = str(stage).strip()
    if text.isdigit():
        n = int(text)
        if 1 <= n <= len(stages):
            return stages[n - 1]
        raise LookupError(f"stage {n} does not exist; the guide has {len(stages)}: " + _stage_choices(stages))
    want = re.sub(r"^(lvl|lv|level)\s*", "", text, flags=re.I).lower()  # "lv 22-30" -> key "22-30"
    for test in (lambda s: stage_key(s).lower() == want,
                 lambda s: s["name"].lower() == text.lower(),
                 lambda s: stage_key(s).lower().startswith(want),
                 lambda s: want in s["name"].lower()):
        found = [s for s in stages if test(s)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise LookupError(f"{text!r} matches several stages: " + _stage_choices(found))
    raise LookupError(f"no stage matches {text!r}; the guide has: " + _stage_choices(stages))


def _stage_choices(stages: list[sqlite3.Row]) -> str:
    return "; ".join(f"{s['idx'] + 1}: {stage_info(s)['label']}" for s in stages)


def _by_level(stages: list[sqlite3.Row], level: int) -> sqlite3.Row:
    """The leveled stage for a level. Past the last leveled stage, the first phase if the guide has phases."""
    leveled = [s for s in stages if buildfile.stage_phase(s["name"]) is None]
    chosen = leveled[0]
    for s in leveled:
        if s["level_min"] <= level:
            chosen = s
    phases = [s for s in stages if buildfile.stage_phase(s["name"]) is not None]
    if phases and level > max(s["level_max"] for s in leveled):
        return phases[0]
    return chosen


def select_stage(conn: sqlite3.Connection, build: sqlite3.Row, *, stage: str | int | None = None,
                 level: int | None = None, char_level: int | None = None,
                 use_chosen: bool = True) -> tuple[sqlite3.Row, list[sqlite3.Row], str]:
    """The stage to show and why (`selected_by`), first match wins:

    - "stage": the `stage` asked for (number or name);
    - "level": the leveled stage for a `level` asked for (a guide of phases only has none);
    - "chosen": the stage the player chose (builds.current_stage), unless use_chosen is False;
    - "character_level": the leveled stage for the character's level;
    - "first": the first stage. For a guide of phases, the player has not said which one they are at.
    """
    stages = _stages(conn, build["id"])
    if stage is not None and str(stage).strip() != "":
        return _match_stage(stages, stage), stages, "stage"
    leveled = any(buildfile.stage_phase(s["name"]) is None for s in stages)
    if level is not None and leveled:
        return _by_level(stages, level), stages, "level"
    chosen = build["current_stage"] if use_chosen and "current_stage" in build.keys() else None
    if chosen:
        row = next((s for s in stages if stage_key(s) == chosen), None)
        if row is not None:  # gone after a guide update: fall back below
            return row, stages, "chosen"
    if char_level is not None and leveled:
        return _by_level(stages, char_level), stages, "character_level"
    return stages[0], stages, "first"


STAGE_HINT = ("This guide's stages are phases, not level ranges, and the player has not chosen one: the first "
              "is shown. Ask which phase the player is at, then set it with set_build_stage.")


def stage_summary(stage: sqlite3.Row, stages: list[sqlite3.Row], selected_by: str) -> dict[str, Any]:
    return {**stage_info(stage), "of": len(stages), "selected_by": selected_by}


def stage_hint(stages: list[sqlite3.Row], selected_by: str) -> str | None:
    if selected_by == "first" and any(buildfile.stage_phase(s["name"]) is not None for s in stages):
        return STAGE_HINT
    return None


def set_current_stage(conn: sqlite3.Connection, stage: str | int | None, build: str | int | None = None) -> dict[str, Any]:
    """Remember the stage the player is at, by number or name. None, "" or "auto": choose by level again."""
    b = find_build(conn, build)
    stages = _stages(conn, b["id"])
    auto = stage is None or str(stage).strip().lower() in ("", "auto")
    row = None if auto else _match_stage(stages, stage)
    with conn:
        conn.execute("UPDATE builds SET current_stage=? WHERE id=?", (None if row is None else stage_key(row), b["id"]))
    return {"build": {"id": b["id"], "title": b["title"]},
            "current_stage": None if row is None else stage_info(row),
            "stages": [stage_info(s)["label"] for s in stages],
            "note": "stages follow the character's level again" if row is None else
                    "other tools now use this stage unless asked for another one"}


def list_builds(conn: sqlite3.Connection, level: int | None = None) -> list[dict[str, Any]]:
    """Guides with their stages. `current` is the stage the other views use by default: the one the
    player chose, else the one for `level` (the character's level); None when that cannot be told."""
    res = Resolver(conn)
    out = []
    for b in conn.execute("SELECT * FROM builds ORDER BY imported_at DESC, id DESC"):
        stages = conn.execute("SELECT idx, name, level_min, level_max FROM build_stages WHERE build_id=? ORDER BY idx",
                              (b["id"],)).fetchall()
        current = None
        if stages:
            row, _, how = select_stage(conn, b, char_level=level)
            leveled = any(buildfile.stage_phase(s["name"]) is None for s in stages)
            if not (how == "first" and leveled):
                current = {**stage_info(row), "selected_by": how}
        out.append({
            "id": b["id"], "title": b["title"], "author": b["author"], "link": b["link"],
            "ascendancy": res.ascendancy(b["ascendancy"]), "imported_at": b["imported_at"],
            "stages": [stage_info(s) for s in stages],
            "chosen_stage": b["current_stage"],
            "current": current,
        })
    return out


def find_build(conn: sqlite3.Connection, build: str | int | None) -> sqlite3.Row:
    rows = conn.execute("SELECT * FROM builds ORDER BY imported_at DESC, id DESC").fetchall()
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


def _active(item: dict[str, Any], level: int | None) -> bool | None:
    """Whether a guide entry applies at `level` (None when no level is known)."""
    if level is None:
        return None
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
    key = stage_key(stage)
    rows = dict(conn.execute("SELECT levels, body FROM guide_notes WHERE build_id=? AND levels IN ('', ?)",
                             (build_id, key)))
    return {"common": rows.get("", ""), "stage": rows.get(key, "")}


def save_guide_note(conn: sqlite3.Connection, build_id: int, levels: str, text: str) -> dict[str, str]:
    """`levels` is the stage key (stage_key): a level range, a phase name, or "" for the whole guide."""
    if not isinstance(text, str) or len(text) > 100_000:
        raise ValueError("Ghi chú tối đa 100.000 ký tự.")
    keys = {stage_key(s) for s in conn.execute("SELECT name, level_min, level_max FROM build_stages WHERE build_id=?",
                                               (build_id,))}
    if not keys or (levels != "" and levels not in keys):
        raise ValueError("Giai đoạn này không còn tồn tại. Hãy mở lại guide.")
    body = text.strip()
    with conn:
        if body:
            conn.execute("INSERT INTO guide_notes(build_id, levels, body) VALUES(?,?,?) "
                         "ON CONFLICT(build_id, levels) DO UPDATE SET body=excluded.body", (build_id, levels, body))
        else:
            conn.execute("DELETE FROM guide_notes WHERE build_id=? AND levels=?", (build_id, levels))
    return {"body": body}


def stage_view(conn: sqlite3.Connection, level: int | None = None, build: str | int | None = None,
               stage: str | int | None = None) -> dict[str, Any]:
    """The guide's stage asked for by `stage`, else for `level`, else the one the player chose (select_stage).
    `level` also marks which skills and gear apply yet (active_at_level)."""
    b = find_build(conn, build)
    stage, stages, how = select_stage(conn, b, stage=stage, level=level)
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
    nxt = stage_info(later[0]) if later else None

    out = {
        "build": {"id": b["id"], "title": b["title"], "author": b["author"], "link": b["link"],
                  "ascendancy": res.ascendancy(b["ascendancy"]), "chosen_stage": b["current_stage"]},
        "level": level,
        "stage": stage_summary(stage, stages, how),
        "stages": [stage_info(s)["label"] for s in stages],
        "next_stage": None if nxt is None else {"name": nxt["name"], "label": nxt["label"], "phase": nxt["phase"],
                                                "from_level": None if nxt["phase"] else later[0]["level_min"]},
        "skills": skills,
        "passives": _passive_summary(res, data["passives"]),
        "gear": gear,
        "notes": data.get("warnings") or [],
        "guide_notes": guide_notes(conn, b["id"], stage),
        "unresolved_ids": sorted(res.unresolved),
        "source": {"file": b["source_name"], "imported_at": b["imported_at"],
                   "names_from_game_data": res.has_data},
    }
    if hint := stage_hint(stages, how):
        out["stage_hint"] = hint
    return out


def stage_changes(conn: sqlite3.Connection, from_level: int | None = None, to_level: int | None = None,
                  build: str | int | None = None, from_stage: str | int | None = None,
                  to_stage: str | int | None = None) -> dict[str, Any]:
    """Changes between two stages, each given by stage (number or name) or by level."""
    b = find_build(conn, build)

    def pick(stage: str | int | None, level: int | None, side: str) -> sqlite3.Row:
        if (stage is None or str(stage).strip() == "") and level is None:
            raise LookupError(f"give {side}_stage (number or name) or {side}_level")
        row, stages, how = select_stage(conn, b, stage=stage, level=level, use_chosen=False)
        if how not in ("stage", "level"):
            raise LookupError(f"this guide's stages are phases without level ranges: give {side}_stage, one of "
                              + _stage_choices(stages))
        return row

    s_from, s_to = pick(from_stage, from_level, "from"), pick(to_stage, to_level, "to")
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
        "from_stage": stage_info(s_from),
        "to_stage": stage_info(s_to),
        "skills_added": [{"name": res.gem(s["id"]), "from_level": s["from"], "supports": [res.gem(x) for x in s["supports"]]}
                         for k, s in z_sk.items() if k not in a_sk],
        "skills_removed": [res.gem(k) for k in a_sk if k not in z_sk],
        "supports_changed": supports_changed,
        "passives_added": _passive_summary(res, added_p),
        "passives_removed": _passive_summary(res, removed_p),
        "gear_changed": gear,
        "unresolved_ids": sorted(res.unresolved),
    }
