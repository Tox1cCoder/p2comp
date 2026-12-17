"""Campaign Progress Tracker tools on the existing MCP server.

Every tool is a read-only view over poe2c.campaign: none imports Client.txt, assigns play sessions
or records evidence (the player does that in the desktop app). Results keep `freshness` (where the
evidence comes from and how current it is), evidence ids and catalog coverage; never raw log lines.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any, Callable, Iterable

from mcp_types import ToolAnnotations

from . import campaign, db
from .campaign_contracts import CATEGORIES, EVIDENCE_KINDS, EVIDENCE_SOURCES, REWARD_TYPES, STATES

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
MAX_LIMIT = 100
MAX_RECOMMENDATIONS = 50
# What get_campaign_progress keeps of each objective waiting for the player's review.
REVIEW_FIELDS = ("id", "name", "category", "act", "mandatory", "location", "state", "reward_state", "conflicts",
                 "reasons", "needs_review", "evidence_count", "first_seen", "last_seen")


def _guard(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    """Run `fn(conn, ...)` on a fresh connection; bad input and unknown scopes become {"error": ...}.

    campaign.CampaignError and campaign_data.CatalogError are ValueErrors.
    """
    try:
        with closing(db.connect()) as conn:
            return fn(conn, *args, **kwargs)
    except (LookupError, ValueError, TypeError, sqlite3.Error) as e:
        return {"error": str(e)}


def _who(character: str | None, league: str | None, patch: str | None) -> dict[str, Any]:
    return {"character_name": (character or "").strip() or None, "league": (league or "").strip() or None,
            "patch": (patch or "").strip() or None}


def _choices(name: str, values: Iterable[str] | None, allowed: Iterable[str]) -> list[str] | None:
    """The values when every one is allowed; None when nothing was given."""
    picked = [v for v in values or [] if v not in (None, "")]
    if not picked:
        return None
    allowed = tuple(allowed)
    bad = [v for v in picked if v not in allowed]
    if bad:
        raise ValueError(f"unknown {name}: {', '.join(map(str, bad))}; use one of: {', '.join(allowed)}")
    return picked


def _cursor(cursor: str | int | None) -> str | None:
    if cursor in (None, ""):
        return None
    text = str(cursor).strip()
    if not text.isdigit():
        raise ValueError(f"invalid cursor {cursor!r}: pass the next_cursor of the previous page")
    return text


def _limit(limit: int | None, top: int = MAX_LIMIT) -> int:
    return max(1, min(int(limit or 25), top))


def _slim_overview(ov: dict[str, Any]) -> dict[str, Any]:
    review = ov.get("review") or []
    return {**ov, "review": [{k: o.get(k) for k in REVIEW_FIELDS} for o in review],
            "review_note": "objectives with contradicting evidence; get_act_progress shows their sources"}


# ---------------------------------------------------------------- tools


def get_campaign_progress(character: str | None = None, league: str | None = None,
                          patch: str | None = None) -> dict[str, Any]:
    """Campaign progress dashboard of one character in one league: current act and area, catalog
    coverage, per-act state counts (`denominator.mode` is "percent" only when the act's catalog is
    complete, otherwise give counts, not percentages), permanent reward totals (claimed / pending /
    missing / unknown by type), the most important missing rewards, next actions, objectives with
    contradicting evidence (`review`), evidence ids the catalog does not know (`unknown_ids`), the
    character level from level-up lines, a PoB corroboration hint, and `freshness`.

    Args:
        character: character name; default: the followed character (or the latest tracked one).
        league: league name; default: the current league.
        patch: read the same evidence against another catalog patch (e.g. "0.4"); nothing is changed.
    """
    return _guard(lambda conn: _slim_overview(campaign.overview(conn, None, **_who(character, league, patch))))


def get_act_progress(act: int, character: str | None = None, league: str | None = None, patch: str | None = None,
                     categories: list[str] | None = None, states: list[str] | None = None,
                     mandatory: bool | None = None, cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """One act: its counts, coverage and denominator, and its objectives (quests, bosses, waypoints,
    Conquerors missions...) with state, reward state, rewards, prerequisites, location, sources and
    evidence count. One page at a time; `next_cursor` continues.

    Args:
        act: act number (see get_campaign_progress `acts`).
        character / league / patch: as in get_campaign_progress.
        categories: only these, e.g. ["side_quest"]: story_quest, side_quest, boss, optional_encounter,
            ascendancy_trial, waypoint, conquerors_mission, troop_unlock.
        states: only objectives in these states, e.g. ["confirmed_missing", "reward_pending"].
        mandatory: True for required content only, False for optional only.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        filters = {"categories": _choices("category", categories, CATEGORIES),
                   "states": _choices("state", states, STATES), "mandatory": mandatory}
        page_at = _cursor(cursor)
        out = campaign.act_view(conn, None, int(act), filters, **_who(character, league, patch))
        return {"act": out["act"], **campaign.page(out["objectives"], page_at, _limit(limit)),
                "freshness": out["freshness"]}
    return _guard(run)


def find_missed_content(character: str | None = None, league: str | None = None, patch: str | None = None,
                        act: int | None = None, categories: list[str] | None = None, include_checks: bool = True,
                        cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Content the player may have skipped, most important first. `confirmed_gap: true` means
    evidence says it is not done or its reward was not taken; other items are checks (status
    unknown: worth looking, not proven missing). Each item: objective, kind (missing_reward,
    claim_reward, verify, blocker, troop_unlock, check_reward, optional), reason_code and reason,
    destination, open prerequisites and rewards.

    Args:
        character / league / patch: as in get_campaign_progress.
        act: only this act.
        categories: only these objective categories (see get_act_progress).
        include_checks: False leaves out unknown-status reward checks.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        return campaign.missed_content(conn, None, act=act, categories=_choices("category", categories, CATEGORIES),
                                       include_checks=bool(include_checks), cursor=_cursor(cursor),
                                       limit=_limit(limit), **_who(character, league, patch))
    return _guard(run)


def get_missing_rewards(character: str | None = None, league: str | None = None, patch: str | None = None,
                        reward_type: str | None = None, act: int | None = None, cursor: str | None = None,
                        limit: int = 25) -> dict[str, Any]:
    """Permanent campaign rewards (passive points, Spirit, resistances, attributes...) that are
    missing (`confirmed_gap: true`), done but not yet claimed (pending) or unknown, with totals by
    type and the enabled bonuses in the latest matching PoB save. PoB bonuses enter campaign
    progress when the player records them in Tiến độ.

    Args:
        character / league / patch: as in get_campaign_progress.
        reward_type: passive_points, weapon_set_points, ascendancy_points, spirit, attribute,
            resistance, life, mana, charm_slot, flask, troop_unlock or other.
        act: only this act.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        rtype = _choices("reward_type", [reward_type] if reward_type else None, REWARD_TYPES)
        return campaign.missing_rewards(conn, None, reward_type=rtype[0] if rtype else None, act=act,
                                        cursor=_cursor(cursor), limit=_limit(limit),
                                        **_who(character, league, patch))
    return _guard(run)


def _by_category(base: tuple[str, ...], categories: list[str] | None, act: int | None, states: list[str] | None,
                 mandatory: bool | None, cursor: str | None, limit: int, who: dict[str, Any]) -> dict[str, Any]:
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        cats = _choices("category", categories, base) or list(base)
        return campaign.objectives_by_category(conn, None, cats, act=act, states=_choices("state", states, STATES),
                                               mandatory=mandatory, cursor=_cursor(cursor), limit=_limit(limit),
                                               **who)
    return _guard(run)


def get_boss_progress(character: str | None = None, league: str | None = None, patch: str | None = None,
                      act: int | None = None, categories: list[str] | None = None, states: list[str] | None = None,
                      mandatory: bool | None = None, cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Act bosses and optional encounters with state (a Client.txt area load alone is only
    "detected", never a kill), attempts (attempts / victories / defeats), reward state and location.

    Args:
        character / league / patch: as in get_campaign_progress.
        act: only this act.
        categories: "boss" and/or "optional_encounter" (default both).
        states: only these states, e.g. ["detected", "attempted"].
        mandatory: True for required bosses only, False for optional only.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    return _by_category(campaign.BOSS_CATEGORIES, categories, act, states, mandatory, cursor, limit,
                        _who(character, league, patch))


def get_quest_progress(character: str | None = None, league: str | None = None, patch: str | None = None,
                       act: int | None = None, categories: list[str] | None = None, states: list[str] | None = None,
                       mandatory: bool | None = None, cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Story and side quests with state, reward state, rewards, prerequisites and location.

    Args:
        character / league / patch: as in get_campaign_progress.
        act: only this act.
        categories: "story_quest" and/or "side_quest" (default both).
        states: only these states, e.g. ["reward_pending", "confirmed_missing"].
        mandatory: True for story quests that must be done, False for optional ones.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    return _by_category(campaign.QUEST_CATEGORIES, categories, act, states, mandatory, cursor, limit,
                        _who(character, league, patch))


def get_battle_history(character: str | None = None, league: str | None = None, patch: str | None = None,
                       cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Conquerors of Wraeclast campaign missions the character played, newest first: time, mission,
    area, outcome (victory, defeat, attempt, or area_loaded_outcome_unknown for a bare area load),
    source and evidence id; `missions` has attempt / victory / defeat counts per mission. A later
    defeat never erases an earlier victory. Army formations are not part of this history.

    Args:
        character / league / patch: as in get_campaign_progress.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    return _guard(lambda conn: campaign.battle_history(conn, None, cursor=_cursor(cursor), limit=_limit(limit),
                                                       **_who(character, league, patch)))


def get_missing_troop_unlocks(character: str | None = None, league: str | None = None, patch: str | None = None,
                              cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Objectives that unlock Conquerors troops and are not claimed yet, with state, troop names,
    location and `confirmed_gap` (evidence says not done) versus unknown.

    Args:
        character / league / patch: as in get_campaign_progress.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    return _guard(lambda conn: campaign.missing_troop_unlocks(conn, None, cursor=_cursor(cursor),
                                                              limit=_limit(limit), **_who(character, league, patch)))


def get_progress_timeline(character: str | None = None, league: str | None = None, patch: str | None = None,
                          kinds: list[str] | None = None, sources: list[str] | None = None, act: int | None = None,
                          cursor: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Evidence behind the progress, newest first: area loads and level-ups from the play sessions
    the player assigned to this character, and observations (manual entries, corrections,
    screenshots). Undone entries carry `revoked_at`. Log times are the PC's local clock
    (`tz_certain: false` when the offset was assumed).

    Args:
        character / league / patch: as in get_campaign_progress.
        kinds: only these evidence kinds: area_seen, attempt, victory, defeat, completed,
            not_completed, in_progress, reward_claimed, reward_not_claimed, waypoint_unlocked,
            troop_unlocked, choice_made, character_level.
        sources: only these sources: log, screenshot, manual, pob.
        act: only evidence of this act.
        cursor: next_cursor of the previous page.
        limit: 1-100.
    """
    def run(conn: sqlite3.Connection) -> dict[str, Any]:
        return campaign.timeline(conn, None, kinds=_choices("kind", kinds, EVIDENCE_KINDS),
                                 sources=_choices("source", sources, EVIDENCE_SOURCES), act=act,
                                 cursor=_cursor(cursor), limit=_limit(limit), **_who(character, league, patch))
    return _guard(run)


def recommend_next_actions(character: str | None = None, league: str | None = None, patch: str | None = None,
                           limit: int = 10) -> dict[str, Any]:
    """What to do next, most important first: missing and unclaimed permanent rewards, contradictions
    to verify, blockers of the current act, troop unlocks, reward checks and optional content. Each
    item: objective, kind, reason_code, reason (quote it), destination, open prerequisites, rewards.

    Args:
        character / league / patch: as in get_campaign_progress.
        limit: 1-50.
    """
    return _guard(lambda conn: campaign.recommend(conn, None, limit=_limit(limit, MAX_RECOMMENDATIONS),
                                                  **_who(character, league, patch)))


TOOLS = (get_campaign_progress, get_act_progress, find_missed_content, get_missing_rewards, get_boss_progress,
         get_quest_progress, get_battle_history, get_missing_troop_unlocks, get_progress_timeline,
         recommend_next_actions)


def register(server: Any) -> None:
    """Add the campaign tools to `server`; called once by mcp_server."""
    for fn in TOOLS:
        server.tool(annotations=READ_ONLY)(fn)
