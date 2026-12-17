"""Battle Optimizer tools on the existing MCP server: read-only views over poe2c.battlefield and poe2c.army.

The player enters troops and battle conditions in the desktop app; these tools never save, link or
change anything. recommend_army_changes computes with the same service as the desktop and does not
keep the result.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any, Callable

from mcp_types import ToolAnnotations

from . import army, battlefield, db, formation

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
MCP_MAX_SECONDS = 10.0


def _guard(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        with closing(db.connect()) as conn:
            return fn(conn, *args, **kwargs)
    except (LookupError, ValueError, TypeError, sqlite3.Error) as e:
        return {"error": str(e)}


def _who(character: str | None, league: str | None) -> dict[str, Any]:
    return {"character_name": (character or "").strip() or None, "league": (league or "").strip() or None}


def get_army(character: str | None = None, league: str | None = None, roster_id: int | None = None,
             revision: int | None = None) -> dict[str, Any]:
    """The player's troops entered in the app: Your Army and Reserve Troops cards (stack_id, troop type,
    variant, quantity, unit Power, card Power, power_source, locked), totals per compartment, warnings
    (e.g. quantity x unit Power differs from the tooltip) and what is still missing. Entered by hand:
    PoB and the game API have no troop data. A troop being unlocked does not mean the player has it.

    Args:
        character: character name (default: the followed character).
        league: league name (default: the current league).
        roster_id: a specific army record instead of the latest of the character.
        revision: an older revision of that record.
    """
    return _guard(lambda conn: army.get_army(conn, None, roster_id, revision, **_who(character, league)))


def get_battlefield(character: str | None = None, league: str | None = None, objective_id: str | None = None,
                    prep_id: int | None = None, act: int | None = None) -> dict[str, Any]:
    """Army battles (Conquerors of Wraeclast) for a character. Without objective_id or prep_id: the
    battle list by act with campaign progress. With one: catalog reference values (catalog_supply,
    catalog_power, enemy lineup from PoE2DB; references only, not the Attack threshold or enemy
    Power), the saved preparations (conditions the player read on the battle screen; null = not
    known), the army summary and the latest saved recommendation with `stale`.

    Args:
        character / league: as in get_army.
        objective_id: battle id, e.g. a1.conquerors.forest_outpost.
        prep_id: a saved preparation id.
        act: with no battle chosen, only this act.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        if objective_id or prep_id is not None:
            return battlefield.get_battlefield(conn, None, objective_id, prep_id, **_who(character, league))
        out = battlefield.battle_list(conn, None, **_who(character, league))
        if act is not None:
            out["acts"] = [a for a in out["acts"] if a["act"] == int(act)]
        return out
    return _guard(run)


def recommend_army_changes(character: str | None = None, league: str | None = None, prep_id: int | None = None,
                           objective_id: str | None = None, max_states: int = 200_000) -> dict[str, Any]:
    """Which whole troop cards to keep, bring in from Reserve and send back so the known Power of Your
    Army reaches the battle's required Power with the fewest moves; computed like the desktop app and
    not saved. status: ready (eligible under confirmed conditions), draft (`needs` lists what to
    confirm), blocked (`blockers`: e.g. not enough Supplies, Siege Weapon missing, no plan in a
    complete inventory). `search.complete: false` means the search stopped early: claim nothing beyond
    it. Eligible to Attack is not a prediction of victory; enemy Power is only compared.

    Args:
        character / league: as in get_army.
        prep_id: the preparation to use (else the latest one of objective_id).
        objective_id: battle id, when prep_id is not given.
        max_states: search budget, 1000-2000000.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        pid = prep_id
        if pid is None:
            if not objective_id:
                raise ValueError("give prep_id or objective_id")
            view = battlefield.get_battlefield(conn, None, objective_id, **_who(character, league))
            if view["preparation"] is None:
                return {"error": f"no preparation saved for {objective_id}: the player enters the battle "
                                 "conditions in the app first"}
            pid = view["preparation"]["id"]
        limits = formation.Limits(max_states=max(1000, min(int(max_states), battlefield.MAX_STATES)),
                                  seconds=MCP_MAX_SECONDS)
        return battlefield.recommend(conn, int(pid), None, limits, save=False)
    return _guard(run)


TOOLS = (get_army, get_battlefield, recommend_army_changes)


def register(server: Any) -> None:
    """Add the battlefield tools to `server`; called once by mcp_server."""
    for fn in TOOLS:
        server.tool(annotations=READ_ONLY)(fn)
