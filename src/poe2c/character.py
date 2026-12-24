"""Character snapshots from Path of Building (PoE2), and comparison with an imported guide.

Sync is lazy: there is no watcher. Each query first checks the PoB builds folder for files
saved since the last check (a directory listing plus mtimes) and imports new saves of the
configured character, identified by the character-name hash PoB stores on import.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import urllib.request
import zlib
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import builds, db, pobfile
from .buildfile import clean_text
from .builds import Resolver, _active, _passive_summary, pob_slot, slot_label

_HASH_ATTR = re.compile(rb'lastCharacterHash="([0-9a-fA-F]+)"')
KEY_STATS = (
    "Life", "EnergyShield", "Mana", "Spirit", "SpiritUnreserved", "Evasion", "Armour",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
    "MovementSpeedMod", "TotalDPS", "CombinedDPS", "FullDPS", "TotalEHP",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def name_hash(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- configuration


def _documents_dir() -> Path:
    if os.name == "nt":
        try:  # FOLDERID_Documents, follows OneDrive / redirected folders
            from ctypes import wintypes
            guid = (ctypes.c_byte * 16).from_buffer_copy(
                bytes.fromhex("D0 9A D3 FD 8F 23 AF 46 AD B4 6C 85 48 03 69 C7".replace(" ", "")))
            path = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path)) == 0:
                result = Path(path.value)
                ctypes.windll.ole32.CoTaskMemFree(path)
                return result
        except (AttributeError, OSError):
            pass
    return Path.home() / "Documents"


def pob_builds_dir(conn: sqlite3.Connection) -> Path:
    configured = db.get_meta(conn, "pob_builds_dir")
    return Path(configured) if configured else _documents_dir() / "Path of Building (PoE2)" / "Builds"


def configure(conn: sqlite3.Connection, character: str | None = None, builds_dir: Path | None = None) -> dict[str, Any]:
    with conn:
        if character is not None:
            db.set_meta(conn, "character_name", character)
        if builds_dir is not None:
            db.set_meta(conn, "pob_builds_dir", str(builds_dir))
        db.set_meta(conn, "pob_scan_mtime", "0")  # rescan everything with the new settings
    return settings(conn)


def settings(conn: sqlite3.Connection) -> dict[str, Any]:
    folder = pob_builds_dir(conn)
    return {"character": db.get_meta(conn, "character_name"), "pob_builds_dir": str(folder),
            "pob_builds_dir_exists": folder.is_dir()}


# ---------------------------------------------------------------- import


def _store(conn: sqlite3.Connection, snap: dict[str, Any], xml: str, character: str | None,
           source: str, saved_at: str) -> dict[str, Any]:
    """The original XML is kept (compressed) so parser improvements apply to old snapshots too."""
    raw = xml.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    existing = conn.execute("SELECT id FROM character_snapshots WHERE content_hash=?", (digest,)).fetchone()
    if existing:
        return {"status": "unchanged", "snapshot_id": existing["id"]}
    with conn:  # the window's focus sync and an MCP tool can import the same new save at once
        cur = conn.execute(
            "INSERT INTO character_snapshots(character, level, saved_at, imported_at, source, content_hash, data) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(content_hash) DO NOTHING",
            (character, snap.get("level"), saved_at, _now(), source, digest, zlib.compress(raw, 9)))
    if cur.rowcount == 0:
        existing = conn.execute("SELECT id FROM character_snapshots WHERE content_hash=?", (digest,)).fetchone()
        return {"status": "unchanged", "snapshot_id": existing["id"]}
    return {"status": "imported", "snapshot_id": cur.lastrowid, "character": character, "level": snap.get("level")}


def snapshot_text(row: sqlite3.Row) -> str:
    return zlib.decompress(row["data"]).decode("utf-8")


def snapshot_xml(row: sqlite3.Row) -> str | None:
    """The PoB XML a snapshot was imported from; None for early snapshots that kept only parsed JSON."""
    text = snapshot_text(row)
    return None if text.startswith("{") else text


def load_snapshot(row: sqlite3.Row) -> dict[str, Any]:
    text = snapshot_text(row)
    if text.startswith("{"):  # early snapshots stored the parsed JSON
        return json.loads(text)
    return pobfile.parse_xml(text)


def _sharing_key(row: sqlite3.Row, snap: dict) -> str:
    imp = snap.get("import") or {}
    who = imp.get("lastCharacterHash") or (name_hash(row["character"]) if row["character"] else None)
    league = imp.get("lastLeague")
    if not who or not league:
        return f"shared_slots:snapshot:{row['id']}"
    return "shared_slots:" + json.dumps([who.lower(), league])


def set_sharing(conn: sqlite3.Connection, snapshot_id: int, slots: list[str], skills: list[str]) -> dict:
    row = get_snapshot_row(conn, snapshot_id)
    snap = load_snapshot(row)
    key = _sharing_key(row, snap)
    # An imported character can temporarily be missing a previously selected gem.
    allowed = set(json.loads(db.get_meta(conn, key) or "{}").get("skills", []))
    allowed.update(g["gems"][0].get("id") for g in snap.get("skills", []) if not g.get("source") and g.get("gems"))
    if not isinstance(slots, list) or any(s not in ("Weapon 1", "Weapon 2") for s in slots):
        raise ValueError("Ô dùng chung không hợp lệ.")
    if not isinstance(skills, list) or any(not isinstance(k, str) or k not in allowed for k in skills):
        raise ValueError("Skill không có trong bản lưu này.")
    if snapshot_xml(row) is None:
        raise ValueError("Cần nhập lại bản lưu XML từ PoB.")
    value = {"slots": sorted(set(slots)), "skills": sorted(set(skills)) if slots else []}
    with conn:
        db.set_meta(conn, key, json.dumps(value))
    return value


def effective_snapshot(conn: sqlite3.Connection, row: sqlite3.Row) -> tuple[dict, str | None, dict]:
    """Project the player's choices on a private XML copy. The stored snapshot stays verbatim."""
    snap, xml = load_snapshot(row), snapshot_xml(row)
    key = _sharing_key(row, snap)
    prefs = json.loads(db.get_meta(conn, key) or '{"slots":[],"skills":[]}')
    choices = {}
    for g in snap.get("skills", []):
        if g.get("source") or not g.get("gems"):
            continue
        gem = g["gems"][0]
        if gem.get("id") and 1 in g.get("weapon_sets", []) and 2 not in g["weapon_sets"]:
            choices[gem["id"]] = gem.get("name") or gem["id"]
    applied = []
    if xml and prefs["slots"]:
        xml, applied = pobfile.share_slots(xml, prefs["slots"], prefs["skills"])
        if applied:
            saved_set = snap.get("stats_weapon_set")
            snap = pobfile.parse_xml(xml)
            snap["stats_weapon_set"] = saved_set
            for item in snap["items"]:
                if item["slot"].removesuffix(" Swap") in applied and item["slot"].endswith(" Swap"):
                    item["shared_from"] = item["slot"].removesuffix(" Swap")
    return snap, xml, {**prefs, "applied": applied, "choices": choices, "available": xml is not None,
                       "snapshot_only": key.startswith("shared_slots:snapshot:")}


def get_snapshot_row(conn: sqlite3.Connection, snapshot_id: int | None = None,
                     character: str | None = None) -> sqlite3.Row:
    """A snapshot by id, or the latest one of the character (configured one by default)."""
    if snapshot_id is not None:
        row = conn.execute("SELECT * FROM character_snapshots WHERE id=?", (int(snapshot_id),)).fetchone()
        if row is None:
            raise LookupError(f"no snapshot with id {snapshot_id}")
        return row
    return _latest(conn, character)


def _character_for(conn: sqlite3.Connection, snap: dict[str, Any], explicit: str | None) -> str | None:
    if explicit:
        return explicit
    configured = db.get_meta(conn, "character_name")
    stored_hash = (snap.get("import") or {}).get("lastCharacterHash")
    if configured and (not stored_hash or stored_hash.lower() == name_hash(configured)):
        return configured
    return None


def _fetch_link(url: str) -> str:
    m = re.match(r"https?://pobb\.in/(?:u/[^/]+/)?([\w-]+)", url)
    if m:
        url = f"https://pobb.in/{m.group(1)}/raw"
    m = re.match(r"https?://poe\.ninja/poe2/pob/([\w-]+)$", url)
    if m:
        url = f"https://poe.ninja/poe2/pob/raw/{m.group(1)}"
    req = urllib.request.Request(url, headers={"User-Agent": "poe2c-personal-companion"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def import_source(conn: sqlite3.Connection, source: str, character: str | None = None) -> dict[str, Any]:
    """Import a PoB `.xml` file, a PoB export code, or a pobb.in / poe.ninja PoB link."""
    path = Path(source).expanduser()
    if len(source) < 1000 and path.is_file():
        xml = path.read_bytes().decode("utf-8-sig")
        snap = pobfile.parse(xml)
        saved = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
        return _store(conn, snap, xml, _character_for(conn, snap, character), str(path), saved)
    text = _fetch_link(source) if source.startswith(("http://", "https://")) else source
    text = text.lstrip("﻿ \t\r\n")
    xml = text if text.startswith("<") else pobfile.decode_code(text)
    snap = pobfile.parse_xml(xml)
    return _store(conn, snap, xml, _character_for(conn, snap, character),
                  source if source.startswith("http") else "pob-code", _now())


def refresh(conn: sqlite3.Connection) -> dict[str, Any]:
    """Import PoB saves of the configured character written since the last check."""
    character = db.get_meta(conn, "character_name")
    folder = pob_builds_dir(conn)
    if not character:
        return {"status": "not_configured", "hint": "run: poe2c character use <name>"}
    if not folder.is_dir():
        return {"status": "no_pob_folder", "folder": str(folder)}

    since = float(db.get_meta(conn, "pob_scan_mtime") or 0)
    wanted = name_hash(character)
    newest = since
    candidates = []
    for p in folder.rglob("*.xml"):
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        newest = max(newest, mtime)
        if mtime <= since:
            continue
        head = p.read_bytes()[:4096]  # Import comes early in the file; avoid parsing unrelated builds
        m = _HASH_ATTR.search(head) or _HASH_ATTR.search(p.read_bytes())
        if m and m.group(1).decode().lower() == wanted:
            candidates.append((mtime, p))

    results = []
    for _, p in sorted(candidates):
        try:
            results.append(import_source(conn, str(p), character))
        except (pobfile.PobError, OSError, UnicodeDecodeError) as e:
            results.append({"status": "error", "file": str(p), "error": str(e)})
    with conn:
        db.set_meta(conn, "pob_scan_mtime", repr(newest))
    return {"status": "ok", "character": character, "folder": str(folder),
            "new_snapshots": sum(r["status"] == "imported" for r in results),
            "errors": [r for r in results if r["status"] == "error"]}


# ---------------------------------------------------------------- views


def _latest(conn: sqlite3.Connection, character: str | None) -> sqlite3.Row:
    character = character or db.get_meta(conn, "character_name")
    if character:
        row = conn.execute("SELECT * FROM character_snapshots WHERE character=? ORDER BY saved_at DESC, id DESC LIMIT 1",
                           (character,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM character_snapshots ORDER BY saved_at DESC, id DESC LIMIT 1").fetchone()
    if row is None:
        raise LookupError(
            f"no snapshot for {character or 'any character'}: import the character in Path of Building (PoE2) "
            "and save it, or import a PoB code")
    return row


def _gem_view(res: Resolver, gem: dict[str, Any]) -> dict[str, Any]:
    key = gem.get("id")
    name = res.gem(key) if key else gem.get("name")
    out = {"name": name or gem.get("name"), "level": gem.get("level"), "quality": gem.get("quality"),
           "support": (res.gem_type(key) == "Support") if key else None}
    if not gem.get("enabled", True):
        out["enabled"] = False
    return out


def _node_sets(tree: dict[str, Any]) -> dict[int, int]:
    """PoB's nodes list includes set-specific nodes. Zero denotes a shared node."""
    owners = dict.fromkeys(tree.get("nodes") or [], 0)
    for ws, nodes in (tree.get("weapon_sets") or {}).items():
        owners.update(dict.fromkeys(nodes, int(ws)))
    return owners


def _snapshot_passives(res: Resolver, tree: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for n, owner in _node_sets(tree).items():
        entry: dict[str, Any] = {"id": res.string_id(n)}
        if owner:
            entry["weapon_set"] = owner
        out.append(entry)
    return out


def _weapon_set_count(snap: dict[str, Any]) -> int:
    """ItemsTab:GetWeaponSetCount: a third set exists only when the build uses it."""
    tree_sets = (snap.get("tree") or {}).get("weapon_sets") or {}
    return 3 if snap.get("active_weapon_set") == 3 or tree_sets.get("3") else 2


def _restricted_sets(group: dict[str, Any], set_count: int) -> dict[str, Any]:
    """{"weapon_sets": [...]} when the group cannot be used in every weapon set, else {}."""
    sets = [n for n in group.get("weapon_sets") or range(1, 4) if n <= set_count]
    return {"weapon_sets": sets} if len(sets) < set_count else {}


def key_stats(snap: dict[str, Any]) -> dict[str, Any]:
    stats = snap.get("stats") or {}
    out: dict[str, Any] = {k: stats[k] for k in KEY_STATS if k in stats}
    if "Spirit" in stats and "SpiritUnreserved" in stats:
        out["SpiritReserved"] = stats["Spirit"] - stats["SpiritUnreserved"]
    cfg = snap.get("config") or {}
    penalty = cfg.get("resistance_penalty")
    if penalty is not None and any(f"{e}Resist" in stats for e in ("Fire", "Cold", "Lightning")):
        out["resistance_penalty"] = {
            "applied": penalty,
            "source": "PoB default (endgame)" if cfg.get("resistance_penalty_is_default") else "PoB configuration",
            "note": "Fire/Cold/Lightning resistances above include this penalty. In game the penalty grows by act "
                    "(Act 1: 0%, Act 2: -10% ... endgame: -60%); `before_penalty` removes it "
                    "(values capped at 75% may be higher in reality).",
            "before_penalty": {e: stats[f"{e}Resist"] - penalty for e in ("Fire", "Cold", "Lightning")
                               if f"{e}Resist" in stats},
        }
    return out


def _source(row: sqlite3.Row, refresh_info: dict[str, Any] | None) -> dict[str, Any]:
    out = {"source": row["source"], "saved_at": row["saved_at"], "imported_at": row["imported_at"],
           "snapshot_id": row["id"]}
    if refresh_info:
        out["sync"] = refresh_info
    return out


def character_view(conn: sqlite3.Connection, character: str | None = None, sync: bool = True) -> dict[str, Any]:
    refresh_info = refresh(conn) if sync else None
    row = _latest(conn, character)
    snap, _, sharing = effective_snapshot(conn, row)
    res = Resolver(conn)
    set_count = _weapon_set_count(snap)
    return {
        "character": row["character"],
        "level": snap.get("level"),
        "class": snap.get("class"),
        "ascendancy": snap.get("ascendancy"),
        "league": (snap.get("import") or {}).get("lastLeague"),
        "active_weapon_set": snap.get("active_weapon_set", 1),
        "sharing": sharing,
        "skills": [{"label": g.get("label") or g.get("slot"), "enabled": g["enabled"],
                    **({"granted_by": g["source"]} if g.get("source") else {}),
                    **_restricted_sets(g, set_count),
                    "gems": [_gem_view(res, x) for x in g["gems"]]} for g in snap.get("skills", [])],
        "passives": _passive_summary(res, _snapshot_passives(res, snap.get("tree") or {})),
        "items": snap.get("items", []),
        "key_stats": key_stats(snap),
        "stats_weapon_set": snap.get("stats_weapon_set"),
        "stats_note": "calculated by Path of Building when the file was saved; depends on its configuration",
        "unresolved_ids": sorted(res.unresolved),
        **_source(row, refresh_info),
    }


def history(conn: sqlite3.Connection, character: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    character = character or db.get_meta(conn, "character_name")
    rows = conn.execute(
        "SELECT id, character, level, saved_at, source FROM character_snapshots "
        "WHERE (? IS NULL OR character=?) ORDER BY saved_at DESC, id DESC LIMIT ?",
        (character, character, limit)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- comparison


def _granted_by(source: str | None) -> str | None:
    """What grants a skill the player has no gem for: PoB's "Item:4:The Flame of Hope, Tribal Bow" or "Tree:5817"."""
    kind, _, rest = (source or "").partition(":")
    if kind == "Item":
        return rest.partition(":")[2].split(",")[0].strip() or "item"
    return "passive tree" if kind == "Tree" else source or None


def _compare_skills(res: Resolver, guide_skills: list[dict[str, Any]], snap_groups: list[dict[str, Any]],
                    level: int, set_count: int = 2) -> dict[str, Any]:
    def is_support(key: str | None) -> bool:
        return res.gem_type(key) == "Support" if key else False

    groups = []
    for g in snap_groups:
        if g.get("source") == "Default Attack":
            continue
        actives = [x["id"] for x in g["gems"] if x.get("id") and not is_support(x["id"])]
        supports = [x["id"] for x in g["gems"] if x.get("id") and is_support(x["id"])]
        # A meta gem (Projected Mirage, Cast on Critical) holds other skill gems: those are its links,
        # not the player's own copy of that skill, wherever the group stands in the list.
        holders = [a for a in actives if res.is_meta(a)]
        groups.append({"group": g, "actives": actives, "supports": supports, "skills": holders or actives})
    # A skill granted by an item or the tree counts too, after the player's own gem of the same skill.
    groups.sort(key=lambda x: bool(x["group"].get("source")))

    results, used = [], set()
    for s in guide_skills:
        if not _active(s, level):
            continue
        match = next((i for i, g in enumerate(groups) if s["id"] in g["skills"]), None)
        entry: dict[str, Any] = {"skill": res.gem(s["id"])}
        if match is None:
            entry["status"] = "missing"
            entry["guide_supports"] = [res.gem(x) for x in s["supports"]]
            results.append(entry)
            continue
        used.add(match)
        g = groups[match]
        gem = next(x for x in g["group"]["gems"] if x.get("id") == s["id"])
        entry["status"] = "disabled" if not (g["group"]["enabled"] and gem.get("enabled", True)) else "ok"
        entry["gem_level"] = gem.get("level")
        entry.update(_restricted_sets(g["group"], set_count))
        if g["group"].get("source"):
            entry["granted_by"] = _granted_by(g["group"]["source"])
        # Guides also link skill gems into a skill (Ice Shot in Projected Mirage).
        have = set(g["supports"]) | (set(g["actives"]) - {s["id"]})
        missing, tier = [], []
        for sup in s["supports"]:
            if sup in have:
                continue
            fam = res.gem_family(sup)
            same_family = [h for h in have if fam and res.gem_family(h) == fam]
            if same_family:
                tier.append({"guide": res.gem(sup), "have": res.gem(same_family[0])})
            else:
                missing.append(res.gem(sup))
        tier_have = {t["have"] for t in tier}
        extra = [res.gem(x) for x in g["supports"] if x not in s["supports"] and res.gem(x) not in tier_have]
        if missing:
            entry["supports_missing"] = missing
        if tier:
            entry["supports_other_tier"] = tier
        if extra:
            entry["supports_not_in_guide"] = extra
        if entry["status"] == "ok" and (missing or tier):
            entry["status"] = "supports_differ"
        results.append(entry)

    # Skills that only come with an item are not something the player chose to add.
    not_in_guide = [res.gem(a) for i, g in enumerate(groups) if i not in used and not g["group"].get("source")
                    for a in g["skills"]]
    upcoming = [{"skill": res.gem(s["id"]), "from_level": s["from"]} for s in guide_skills if not _active(s, level)]
    return {"guide_skills": results, "your_skills_not_in_guide": not_in_guide, "guide_skills_later": upcoming}


def _passive_name(res: Resolver, string_id: str) -> str:
    row = res.passive(string_id)
    return (row["name"] if row else None) or string_id


def _point_totals(owners: Iterable[int]) -> dict[str, Any]:
    """Points spent, counted as Path of Building shows them (Build.lua EstimatePlayerProgress).

    Each weapon set has its own counter. PoB treats one point as paying for a node in every set, so
    only the most used set adds to the normal passive points.
    """
    counts = Counter(owners)
    shared = counts.pop(0, 0)
    return {"normal": shared + max(counts.values(), default=0), "shared": shared,
            "weapon_sets": {str(k): v for k, v in counts.items()}}


def _points(res: Resolver, passives: list[dict[str, Any]]) -> dict[str, Any]:
    return _point_totals(int(p.get("weapon_set") or 0) for p in passives
                         if (row := res.passives.get(p["id"])) is None or row["kind"] not in builds.START_KINDS)


def _compare_passives(res: Resolver, guide: list[dict[str, Any]], snap_tree: dict[str, Any],
                      has_ascendancy: bool) -> dict[str, Any]:
    have = _snapshot_passives(res, snap_tree)
    have_ids = {p["id"] for p in have}
    guide_ids = {p["id"] for p in guide}
    missing = [p for p in guide if p["id"] not in have_ids]
    extra = [p for p in have if p["id"] not in guide_ids]

    def is_asc(p: dict[str, Any]) -> bool:
        row = res.passives.get(p["id"])
        return bool(row and row["ascendancy"])

    yours = _points(res, [p for p in have if not is_asc(p)])
    planned = _points(res, [p for p in guide if not is_asc(p)])
    guide_set = {p["id"]: p.get("weapon_set") for p in guide}
    out = {
        "your_points": yours["normal"],
        "guide_stage_points": planned["normal"],
        "shared_points": {"yours": yours["shared"], "guide": planned["shared"]},
        "weapon_set_points": {s: {"yours": yours["weapon_sets"].get(s, 0), "guide": planned["weapon_sets"].get(s, 0)}
                              for s in sorted(yours["weapon_sets"].keys() | planned["weapon_sets"].keys())},
        "weapon_set_mismatch": [{"name": _passive_name(res, p["id"]), "yours": p.get("weapon_set"),
                                 "guide": guide_set[p["id"]]}
                                for p in have if p["id"] in guide_set and p.get("weapon_set") != guide_set[p["id"]]],
        "missing_from_guide": _passive_summary(res, missing if has_ascendancy else [p for p in missing if not is_asc(p)]),
        "allocated_not_in_guide": _passive_summary(res, extra),
    }
    locked = [p for p in missing if is_asc(p)]
    if locked and not has_ascendancy:
        out["ascendancy_not_unlocked"] = {
            "note": "the character has no ascendancy yet (first Trial of Ascendancy not done); "
                    "these are the guide's first ascendancy picks",
            "guide_picks": _passive_summary(res, locked)["ascendancy"],
        }
    return out


def _compare_gear(guide_gear: list[dict[str, Any]], items: list[dict[str, Any]], level: int) -> list[dict[str, Any]]:
    by_slot = {it["slot"]: it for it in items}
    out = []
    for g in guide_gear:
        if not _active(g, level):
            continue
        slot = pob_slot(g["slot"], g["x"])
        it = by_slot.get(slot)
        out.append({
            "slot": slot_label(g["slot"], g["x"]),
            "slot_key": slot,
            "guide_suggestion": clean_text(g["text"]),
            "equipped": None if it is None else {
                "name": it.get("name"), "base": it.get("base"), "rarity": it.get("rarity"),
                "implicits": it.get("implicits"), "explicits": it.get("explicits")},
        })
    return out


def compare(conn: sqlite3.Connection, build: str | int | None = None, level: int | None = None,
            character: str | None = None, sync: bool = True, stage: str | int | None = None) -> dict[str, Any]:
    """The character against a guide stage: `stage` if given (number or name), else the stage for `level`,
    else the stage the player chose, else the one for the character's level (builds.select_stage)."""
    refresh_info = refresh(conn) if sync else None
    row = _latest(conn, character)
    snap, _, sharing = effective_snapshot(conn, row)
    lvl = level or snap.get("level") or 1
    b = builds.find_build(conn, build)
    stage, stages, how = builds.select_stage(conn, b, stage=stage, level=level, char_level=lvl)
    guide = db.unpack(stage["data"])
    res = Resolver(conn)

    out = {
        "character": row["character"], "character_level": snap.get("level"), "compared_at_level": lvl,
        "build": b["title"],
        "shared_slots": sharing["applied"],
        "guide_notes": builds.guide_notes(conn, b["id"], stage),
        "stage": builds.stage_summary(stage, stages, how),
        "stages": [builds.stage_info(s)["label"] for s in stages],
        "note": "the guide stage lists everything planned up to its last level, so some passives and "
                "gear may be missing simply because the character is early in the stage",
        "active_weapon_set": snap.get("active_weapon_set", 1),
        "skills": _compare_skills(res, guide["skills"], snap.get("skills", []), lvl, _weapon_set_count(snap)),
        "passives": _compare_passives(res, guide["passives"], snap.get("tree") or {}, bool(snap.get("ascendancy"))),
        "gear": _compare_gear(guide["gear"], snap.get("items", []), lvl),
        "key_stats": key_stats(snap),
        "unresolved_ids": sorted(res.unresolved),
        **_source(row, refresh_info),
    }
    if hint := builds.stage_hint(stages, how):
        out["stage_hint"] = hint
    if snap.get("ascendancy") and b["ascendancy"]:
        guide_asc = res.ascendancies.get(b["ascendancy"])
        if guide_asc and guide_asc["name"] != snap["ascendancy"]:
            out["warning"] = f"character is {snap['ascendancy']}, guide is {guide_asc['name']}"
    return out
