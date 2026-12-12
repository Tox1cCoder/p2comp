"""MCP server over stdio. Claude Code starts it on demand; it exits with the session."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from . import builds, db, gamedata, passivemap, pobfile
from . import character as character_mod

INSTRUCTIONS = """\
Tools for a Path of Exile 2 player's own data: imported build guides (leveling stages from
Mobalytics `.build` downloads) and character snapshots saved by Path of Building (PoE2).
- Character data is a snapshot from the player's last PoB save, not live game state: mention
  `saved_at` when it matters, and suggest re-importing in PoB if it looks stale.
- Everything comes from local files the player imported; each result says where it came from and when.
- Names of gems and passives come from Path of Building game data. Ids listed in `unresolved_ids`
  could not be named: report them as unknown, never guess what they are.
- Gear entries are the guide author's free-text suggestions, not real items.
"""

server = MCPServer("poe2-companion", instructions=INSTRUCTIONS)
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
# Reads, but first imports new PoB saves from disk into the local database.
SYNCING = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _conn() -> sqlite3.Connection:
    return db.connect()


def _guard(fn, *args, **kwargs) -> Any:
    try:
        with closing(_conn()) as conn:
            return fn(conn, *args, **kwargs)
    except (LookupError, pobfile.PobError) as e:
        return {"error": str(e)}


@server.tool(annotations=READ_ONLY)
def list_builds() -> list[dict[str, Any]] | dict[str, Any]:
    """List imported build guides with their leveling stages and level ranges."""
    return _guard(builds.list_builds)


@server.tool(annotations=READ_ONLY)
def get_build_stage(level: int, build: str | None = None) -> dict[str, Any]:
    """What the build guide recommends at a character level: skills with supports, passive
    points (notables, keystones, ascendancy), gear suggestions, and the next stage.

    Args:
        level: character level (1-100).
        build: build id or part of its title; optional when only one build is imported.
    """
    return _guard(builds.stage_view, level, build)


@server.tool(annotations=READ_ONLY)
def compare_build_stages(from_level: int, to_level: int, build: str | None = None) -> dict[str, Any]:
    """What changes in the guide between the stage at `from_level` and the stage at `to_level`:
    skills and supports added or removed, passives gained or dropped, gear suggestions changed."""
    return _guard(builds.stage_changes, from_level, to_level, build)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False))
def import_build(path: str) -> dict[str, Any]:
    """Import or refresh a build guide from a Mobalytics `.build` zip, a single `.build` file,
    or a folder of them. Re-importing the same guide reports what changed."""
    p = Path(path).expanduser()
    if not p.exists():
        return {"error": f"file not found: {p}"}
    try:
        return _guard(builds.import_path, p)
    except (ValueError, OSError) as e:
        return {"error": str(e)}


@server.tool(annotations=SYNCING)
def get_character(character: str | None = None) -> dict[str, Any]:
    """The player's character from their latest Path of Building save: level, class, skills with
    gems and supports, passives, equipped items and key stats (calculated by PoB). New PoB saves
    are picked up automatically; `saved_at` tells how fresh the data is.

    Args:
        character: character name; defaults to the configured one.
    """
    return _guard(character_mod.character_view, character)


@server.tool(annotations=SYNCING)
def compare_to_build(build: str | None = None, level: int | None = None) -> dict[str, Any]:
    """Compare the character with the guide stage for its level: missing or extra skills,
    support differences (including lower/higher tiers), passives not yet taken or not in the
    guide, and equipped items next to the guide's gear suggestions.

    Args:
        build: build id or part of its title; optional when only one build is imported.
        level: level to compare at; defaults to the character's level.
    """
    return _guard(character_mod.compare, build, level)


@server.tool(annotations=SYNCING)
def get_passive_path(stage: int | None = None, build: str | None = None) -> dict[str, Any]:
    """The order to allocate the guide's passives from what the character already has: steps of
    small nodes leading to each notable / keystone, nearest branch first. Every step is reachable
    from already allocated nodes.

    Args:
        stage: guide stage index (0 = first, see list_builds); defaults to the stage for the character's level.
        build: build id or part of its title; optional when only one build is imported.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        plan = passivemap.plan(conn, stage, build, sync=True)
        keep = ("build", "stage", "character", "steps", "unresolved_ids")
        return {**{k: plan[k] for k in keep}, "points_allocated": len(plan["allocated"]),
                "points_to_take": len(plan["order"]), "allocated_not_in_guide": len(plan["extra"])}
    return _guard(run)


@server.tool(annotations=READ_ONLY)
def get_character_history(limit: int = 30) -> list[dict[str, Any]] | dict[str, Any]:
    """Saved snapshots of the character (time and level), newest first."""
    return _guard(character_mod.history, None, limit)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True))
def import_character(source: str, character: str | None = None) -> dict[str, Any]:
    """Import a character snapshot from a Path of Building `.xml` file, a PoB export code, or a
    pobb.in / poe.ninja PoB link."""
    try:
        return _guard(character_mod.import_source, source, character)
    except (ValueError, OSError) as e:
        return {"error": str(e)}


@server.tool(annotations=READ_ONLY)
def get_status() -> dict[str, Any]:
    """Where data is stored, which game data version is loaded, the followed character and PoB
    folder, and how many builds and snapshots exist."""
    with closing(_conn()) as conn:
        return {
            "database": str(db.db_path()),
            "game_data": gamedata.status(conn),
            "character": character_mod.settings(conn),
            "builds": conn.execute("SELECT count(*) FROM builds").fetchone()[0],
            "snapshots": conn.execute("SELECT count(*) FROM character_snapshots").fetchone()[0],
        }


def run() -> None:
    server.run("stdio")
