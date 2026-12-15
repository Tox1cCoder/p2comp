"""Game data (gem names, passive nodes, ascendancies) taken from Path of Building (PoE2).

Sources, in order of preference:
- a local PoB2 install or checkout (`--from <dir>`), no network;
- the PathOfBuilding-PoE2 GitHub repository at its latest release tag.

Only a compact lookup is stored in SQLite; the raw Lua files are not kept.
"""

from __future__ import annotations

import json
import re
import sqlite3
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import db, luadata, passivemap

REPO = "PathOfBuildingCommunity/PathOfBuilding-PoE2"
USER_AGENT = "poe2c-personal-companion"
_TREE_VERSION = re.compile(r"^(\d+)_(\d+)$")


@dataclass
class Sources:
    gems_lua: str
    tree_lua: str
    origin: str          # human readable: where the data came from
    tree_version: str    # e.g. 1_0
    bases: dict[str, str] = field(default_factory=dict)  # Data/Bases/<name>.lua -> text


def _get(url: str, accept: str | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **({"Accept": accept} if accept else {})})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def _latest_tree_version(names: list[str]) -> str:
    versions = [(tuple(map(int, m.groups())), n) for n in names if (m := _TREE_VERSION.match(n))]
    if not versions:
        raise RuntimeError("no passive tree versions found")
    return max(versions)[1]


def fetch_github(ref: str | None = None) -> Sources:
    api = f"https://api.github.com/repos/{REPO}"
    if ref is None:
        ref = json.loads(_get(f"{api}/releases/latest", "application/vnd.github+json"))["tag_name"]
    listing = json.loads(_get(f"{api}/contents/src/TreeData?ref={ref}", "application/vnd.github+json"))
    tree_version = _latest_tree_version([e["name"] for e in listing if e.get("type") == "dir"])
    raw = f"https://raw.githubusercontent.com/{REPO}/{ref}/src"
    bases_listing = json.loads(_get(f"{api}/contents/src/Data/Bases?ref={ref}", "application/vnd.github+json"))
    bases = {e["name"]: _get(f"{raw}/Data/Bases/{e['name']}").decode("utf-8")
             for e in bases_listing if e.get("type") == "file" and e["name"].endswith(".lua")}
    return Sources(
        gems_lua=_get(f"{raw}/Data/Gems.lua").decode("utf-8"),
        tree_lua=_get(f"{raw}/TreeData/{tree_version}/tree.lua").decode("utf-8"),
        origin=f"github:{REPO}@{ref}",
        tree_version=tree_version,
        bases=bases,
    )


def read_local(root: Path) -> Sources:
    """Read from a PoB2 install folder or repository checkout."""
    for base in (root, root / "src"):
        gems = base / "Data" / "Gems.lua"
        tree_dir = base / "TreeData"
        if gems.is_file() and tree_dir.is_dir():
            version = _latest_tree_version([p.name for p in tree_dir.iterdir() if (p / "tree.lua").is_file()])
            return Sources(
                gems_lua=gems.read_text(encoding="utf-8"),
                tree_lua=(tree_dir / version / "tree.lua").read_text(encoding="utf-8"),
                origin=f"local:{base}",
                tree_version=version,
                bases={p.name: p.read_text(encoding="utf-8") for p in sorted((base / "Data" / "Bases").glob("*.lua"))},
            )
    raise FileNotFoundError(f"Data/Gems.lua and TreeData/ not found under {root}")


def gem_key(game_id: str) -> str:
    """`Metadata/Items/Gem/SkillGemIceShot` and `.../Gems/SkillGemIceShot` both map to `SkillGemIceShot`."""
    return game_id.rstrip("/").rsplit("/", 1)[-1]


def _passive_kind(node: dict[str, Any]) -> str:
    if node.get("isKeystone"):
        return "keystone"
    if node.get("isNotable"):
        return "notable"
    if node.get("isJewelSocket"):
        return "jewel"
    if node.get("isAscendancyStart"):
        return "ascendancy_start"
    if node.get("classesStart"):
        return "class_start"
    if node.get("isAttribute"):
        return "attribute"
    return "small"


_BASE_ENTRY = re.compile(r'^itemBases\[("(?:[^"\\]|\\.)*")\]\s*=\s*', re.M)


def parse_item_bases(text: str) -> dict[str, Any]:
    """`Data/Bases/*.lua` holds `itemBases["<id>"] = { ... }` assignments inside a function."""
    starts = list(_BASE_ENTRY.finditer(text))
    if not starts:
        return {}
    tail = text.rfind("end")
    parts = []
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else tail
        parts.append(f"[{m.group(1)}] = {text[m.end():end].strip()}")
    return luadata.loads("return {" + ",\n".join(parts) + "}")


def item_base_rows(files: dict[str, str]) -> list[tuple]:
    rows = []
    for _, text in sorted(files.items()):
        for entry in parse_item_bases(text).values():
            if not isinstance(entry, dict) or not entry.get("name") or not entry.get("type"):
                continue
            req = entry.get("req") if isinstance(entry.get("req"), dict) else {}
            rows.append((entry["name"], entry["type"], entry.get("subType"), req.get("level"), req.get("str"),
                         req.get("dex"), req.get("int")))
    return rows


class DataQualityError(ValueError):
    pass


def _check_tree(tree: dict[str, Any], origin: str) -> None:
    """Build files reference passives by internal ids such as `cold48`. Some PoB releases export
    the display name in `stringId` instead, which makes them useless for that lookup."""
    nodes = [n for n in tree["nodes"].values() if isinstance(n, dict) and n.get("stringId") and n.get("name")]
    same = sum(1 for n in nodes if n["stringId"] == n["name"])
    if not nodes or same > len(nodes) // 2:
        raise DataQualityError(f"{origin}: passive tree has display names instead of internal ids ({same}/{len(nodes)} nodes)")


def load(conn: sqlite3.Connection, src: Sources) -> dict[str, Any]:
    gems = luadata.loads(src.gems_lua)
    tree = luadata.loads(src.tree_lua)
    _check_tree(tree, src.origin)

    gem_rows: dict[str, tuple] = {}
    for key, e in gems.items():
        row = (e.get("name") or key, e.get("gemType"), e.get("tagString"), int(e.get("gemType") == "Support"),
               e.get("gemFamily"))
        # The id the game (and build files) use wins over PoB's table key when both exist.
        gem_rows[gem_key(e.get("gameId") or key)] = row
        gem_rows.setdefault(gem_key(key), row)

    passive_rows = []
    for node in tree["nodes"].values():
        if not isinstance(node, dict) or "stringId" not in node:
            continue
        stats = node.get("stats") or []
        passive_rows.append((
            node["stringId"], node["skill"], node.get("name"), _passive_kind(node),
            node.get("ascendancyName"), "\n".join(stats) if isinstance(stats, list) else None,
        ))

    layout = passivemap.build_layout(tree, _passive_kind)
    base_rows = item_base_rows(src.bases)

    asc_rows = []
    for cls in tree["classes"]:
        for i, asc in enumerate(cls.get("ascendancies") or [], start=1):
            asc_rows.append((f"{cls['name']}{i}", cls["name"], asc["name"]))

    with conn:
        conn.execute("DELETE FROM gems")
        conn.execute("DELETE FROM passives")
        conn.execute("DELETE FROM ascendancies")
        conn.executemany("INSERT INTO gems(gem_key, name, gem_type, tags, is_support, family) VALUES(?,?,?,?,?,?)",
                         [(k, *v) for k, v in gem_rows.items()])
        conn.executemany("INSERT OR REPLACE INTO passives VALUES(?,?,?,?,?,?)", passive_rows)
        conn.executemany("INSERT INTO ascendancies VALUES(?,?,?)", asc_rows)
        if base_rows:  # kept from the previous update when this source has none (old test sources)
            conn.execute("DELETE FROM item_bases")
            conn.executemany("INSERT OR IGNORE INTO item_bases VALUES(?,?,?,?,?,?,?)", base_rows)
        passivemap.save_layout(conn, layout)
        db.set_meta(conn, "gamedata_origin", src.origin)
        db.set_meta(conn, "gamedata_tree_version", src.tree_version)
        db.set_meta(conn, "gamedata_updated_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return {"origin": src.origin, "tree_version": src.tree_version, "gems": len(gem_rows),
            "passives": len(passive_rows), "ascendancies": len(asc_rows), "item_bases": len(base_rows),
            "map_nodes": len(layout["nodes"]) if layout else 0}


def update(conn: sqlite3.Connection, local: Path | None = None, ref: str | None = None) -> dict[str, Any]:
    """Load game data. Without an explicit source: latest PoB2 release, falling back to the
    `dev` branch when the release data fails the quality check."""
    if local is not None:
        return load(conn, read_local(local))
    if ref is not None:
        return load(conn, fetch_github(ref))
    try:
        return load(conn, fetch_github(None))
    except DataQualityError as e:
        result = load(conn, fetch_github("dev"))
        result["note"] = f"latest release rejected ({e}); used dev branch"
        return result


def ensure_item_bases(conn: sqlite3.Connection) -> int:
    """Fill the base type table from the local PoB install when it is empty (no network)."""
    if conn.execute("SELECT count(*) FROM item_bases").fetchone()[0]:
        return 0
    from . import evaluator
    pob = evaluator.find_pob_dir(conn)
    folder = pob / "Data" / "Bases" if pob else None
    if folder is None or not folder.is_dir():
        return 0
    rows = item_base_rows({p.name: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.lua"))})
    with conn:
        conn.executemany("INSERT OR IGNORE INTO item_bases VALUES(?,?,?,?,?,?,?)", rows)
    return len(rows)


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        "origin": db.get_meta(conn, "gamedata_origin"),
        "tree_version": db.get_meta(conn, "gamedata_tree_version"),
        "updated_at": db.get_meta(conn, "gamedata_updated_at"),
        "gems": conn.execute("SELECT count(*) FROM gems").fetchone()[0],
        "passives": conn.execute("SELECT count(*) FROM passives").fetchone()[0],
        "item_bases": conn.execute("SELECT count(*) FROM item_bases").fetchone()[0],
        "has_tree_map": conn.execute("SELECT count(*) FROM tree_layout").fetchone()[0] > 0,
    }
