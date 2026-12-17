"""Shared types and vocabularies of the Campaign Progress Tracker (Tiến độ).

Every campaign module codes against these names. Values are English machine codes; the desktop
page translates them, MCP returns them as they are. See docs/campaign-progress.md.

Evidence rules (docs/campaign-battlefield-design.md):
- An area generation event only proves an area loaded. It never completes a boss, quest, waypoint,
  troop unlock, victory, reward or character level.
- Attempts, objective completion and reward collection are tracked separately. A later defeat never
  erases an earlier victory. Contradicting observations go to review instead of picking one.
- Absence of a log entry never establishes that content is missing.
"""

from __future__ import annotations

from typing import Literal, TypedDict

# ---------------------------------------------------------------- catalog vocabularies

CATEGORIES = (
    "story_quest",          # mandatory campaign quests
    "side_quest",           # optional quests (often the permanent rewards)
    "boss",                 # act and quest bosses
    "optional_encounter",   # optional bosses / events without a quest
    "ascendancy_trial",     # Trial of the Sekhemas, Trial of Chaos and later trials
    "waypoint",
    "conquerors_mission",   # Conquerors of Wraeclast battles (area ids Conquerors_*)
    "troop_unlock",         # an objective whose purpose is unlocking troops
)
REWARD_TYPES = (
    "passive_points", "weapon_set_points", "ascendancy_points", "spirit", "attribute", "resistance",
    "life", "mana", "charm_slot", "flask", "troop_unlock", "other",
)
CONFIDENCE = ("high", "medium", "low")

# ---------------------------------------------------------------- evidence vocabularies

EVIDENCE_KINDS = (
    "area_seen",            # log: the game generated / entered the area (only "detected")
    "attempt",              # a boss or battle was started, outcome unknown
    "victory",              # boss killed / battle won
    "defeat",               # battle lost / died to the boss (never erases a victory)
    "completed",            # quest or objective done (journal, manual)
    "not_completed",        # the player or a screenshot says it is NOT done
    "in_progress",          # quest started, not finished
    "reward_claimed",       # reward taken (reward_id names which one when known)
    "reward_not_claimed",   # reward visibly still available / not taken
    "waypoint_unlocked",
    "troop_unlocked",       # reward_id = the troop unlock reward
    "choice_made",          # value = chosen reward_id or objective_id of a choice group
    "character_level",      # value = level (log level-up line, PoB snapshot)
)
EVIDENCE_SOURCES = ("log", "screenshot", "manual", "pob")

# Objective states, best known first in the UI legend.
STATES = (
    "unknown",              # no usable evidence, or catalog incomplete
    "locked",               # a known prerequisite is not met
    "available",            # prerequisites met, nothing observed yet
    "detected",             # its area was seen in the log, nothing more
    "attempted",            # tried (attempt/defeat) but not won
    "in_progress",          # quest started
    "completed",            # done; no reward or reward state not applicable
    "reward_pending",       # done, the reward has no claim evidence yet (check it)
    "reward_claimed",       # done and the reward was taken
    "confirmed_missing",    # evidence says not done, the player is past it and it is available
    "needs_verification",   # contradicting evidence; the player must decide
    "excluded",             # the other branch of a mutually exclusive choice was taken
)
REWARD_STATES = ("none", "unknown", "pending", "claimed", "missing", "not_applicable")

# Confirmed gaps come first, then checks; "check_reward" is NOT a confirmed gap (no evidence it is missing).
RECOMMENDATION_KINDS = (
    "missing_reward",   # confirmed_missing objective with a permanent reward
    "claim_reward",     # completed, the permanent reward has no claim evidence (reward_pending)
    "verify",           # needs_verification: contradicting evidence
    "blocker",          # mandatory objective of the current act not done yet
    "troop_unlock",     # troop unlock not obtained yet
    "check_reward",     # status unknown, permanent reward, act already passed: worth checking
    "optional",         # optional content not done
)

Category = Literal["story_quest", "side_quest", "boss", "optional_encounter", "ascendancy_trial", "waypoint",
                   "conquerors_mission", "troop_unlock"]
State = Literal["unknown", "locked", "available", "detected", "attempted", "in_progress", "completed",
                "reward_pending", "reward_claimed", "confirmed_missing", "needs_verification", "excluded"]


# ---------------------------------------------------------------- catalog (poe2c/campaign_data)


class Source(TypedDict, total=False):
    id: str                 # e.g. "ggg-patch-0.4.0"
    title: str
    url: str
    kind: str               # official | game_ui | poe2db | wiki | community
    verified: str           # YYYY-MM-DD the claim was checked against it


class Reward(TypedDict, total=False):
    id: str                 # unique across the catalog, e.g. "a1.reward.book_of_specialisation"
    type: str               # one of REWARD_TYPES
    amount: int | float | None
    detail: str | None      # original wording, e.g. "+10% to Fire Resistance"
    permanent: bool
    choice_group: str | None  # rewards sharing a group: the player gets one of them


class Objective(TypedDict, total=False):
    id: str                 # stable across patches, e.g. "a1.boss.count_geonor"
    name: str               # English game name
    category: str           # one of CATEGORIES
    act: int | None         # 1..; None for content outside the act structure (e.g. trials)
    mandatory: bool | None  # None = unknown
    patch_min: str | None   # first patch it exists in ("0.1")
    patch_max: str | None   # last patch it exists in; None = still current
    area_ids: list[str]     # internal area ids from Client.txt (e.g. "G1_15")
    aliases: list[str]
    location: str | None    # where to go, in game words
    prerequisites: list[str]  # objective ids that must be done first
    choice_group: str | None  # mutually exclusive objectives share a group
    rewards: list[Reward]
    troop_unlocks: list[str]  # troop names this objective unlocks (Conquerors)
    evidence: list[str]     # evidence kinds that can complete it (e.g. ["victory", "manual"])
    sources: list[str]      # Source ids
    verified: str | None    # YYYY-MM-DD
    confidence: str         # high | medium | low
    notes: str | None


class Area(TypedDict, total=False):
    id: str                 # internal id, e.g. "G1_1"
    name: str               # "The Riverbank"
    act: int | None
    town: bool
    aliases: list[str]


class Catalog(TypedDict, total=False):
    catalog_version: str    # e.g. "2026.12.16-1"
    patch: str              # game version this catalog describes, e.g. "0.4"
    patch_label: str
    sources: list[Source]
    acts: list[dict]        # {act, name, towns: [area ids]}
    areas: list[Area]
    objectives: list[Objective]
    choice_groups: list[dict]   # {id, members: [objective or reward ids], pick: 1, note}
    id_map: dict[str, str]      # old objective/reward id -> current id (cross-patch)
    pob_rewards: dict[str, list[str] | dict[str, list[str]]]  # PoB input -> rewards enabled by its value
    coverage: dict          # {"<act>": {"<category>": "complete" | "partial" | "unknown"}}


# ---------------------------------------------------------------- evidence and results


class Evidence(TypedDict, total=False):
    id: str                 # "e:<campaign_evidence.id>" stored, "log:<campaign_log_events.id>" derived
    objective_id: str | None
    reward_id: str | None
    area_id: str | None
    kind: str               # one of EVIDENCE_KINDS
    value: str | None       # choice_made / character_level payload
    source: str             # one of EVIDENCE_SOURCES
    confidence: str         # high | medium | low
    observed_at: str | None  # when it happened (log local time, screenshot time if known)
    tz_certain: bool        # False: local clock time with an assumed offset
    recorded_at: str        # when it was stored (UTC ISO)
    is_correction: bool     # a player's explicit correction of the state
    action_id: int | None   # the action that created it (undo unit)
    note: str | None


class Attempts(TypedDict):
    attempts: int
    victories: int
    defeats: int


class ObjectiveProgress(TypedDict, total=False):
    objective_id: str
    state: str              # one of STATES
    reward_state: str       # one of REWARD_STATES
    attempts: Attempts
    first_seen: str | None
    last_seen: str | None
    evidence_ids: list[str]
    conflicts: list[str]    # machine codes, e.g. "victory_vs_not_completed"
    reasons: list[str]      # machine codes explaining the state, e.g. "area_seen_only"
    needs_review: bool


class Recommendation(TypedDict, total=False):
    objective_id: str
    priority: int           # 1 = most important
    kind: str               # one of RECOMMENDATION_KINDS
    act: int | None
    destination: dict       # {area_id, area_name, location}
    prerequisites_open: list[str]
    rewards: list[Reward]
    reason_code: str
    reason: str             # English sentence for MCP; the page translates reason_code


class Context(TypedDict, total=False):
    current_act: int | None     # from the latest area evidence (or the player)
    current_area: str | None
    character_level: int | None  # level-up log lines or PoB, never area level
    now: str


class ProgressResult(TypedDict, total=False):
    objectives: dict[str, ObjectiveProgress]
    acts: list[dict]        # {act, name, counts: {state: n}, mandatory: {known, done}, coverage, denominator}
    rewards: dict           # {totals: {type: {claimed, pending, missing, unknown}}, items: [...]}
    recommendations: list[Recommendation]
    review: list[str]       # objective ids that need the player's decision
    coverage: dict          # catalog coverage, with gaps listed
    unknown_ids: list[str]  # objective/reward ids in evidence that the catalog does not know (kept, not counted)
    current: dict           # {act, area_id, area_name, at, source}: last detected position
