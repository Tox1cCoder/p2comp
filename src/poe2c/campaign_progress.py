"""Campaign progress engine (Tiến độ): evidence -> objective states, rewards and recommendations.

`compute` and `recommend` are pure and deterministic: they read a catalog, a list of Evidence and a
Context and never touch the database or the clock. `record`, `undo`, `stored_evidence` and
`list_actions` store the player's observations; one campaign_actions row per change is the unit
of undo. Vocabularies and types: campaign_contracts. Rules: docs/campaign-progress.md.

Choices made where the contract leaves room:
- Evidence matched only through its area id (no objective or reward id) is a sighting, whatever its
  kind: it can make an objective "detected", never attempted, completed or claimed.
- "Past the objective" compares with the progress act: the player's current_act when set, else the
  furthest act seen in area evidence, so going back to an earlier act does not reopen later ones.
  result['current'] still reports the newest area (the position).
- An objective without listed prerequisites is "available" only once its act has been reached.
- An objective-level reward claim (no reward_id) covers the objective's rewards outside a choice
  group, or its only reward. A reward choice needs choice_made or a reward-specific claim; until
  then the objective stays reward_pending with reason "reward_choice_unknown".
- choice_made never completes an objective by itself, except when it names one of the objective's
  own rewards (taking a reward implies the objective was done).
- The latest manual correction about a choice decides that choice on its own.
- troop_unlocked without a reward_id claims only troop_unlock rewards, and completes the objective
  only when it has one or is a troop_unlock / conquerors_mission objective; naming a reward of
  another type is ignored (reason "troop_unlocked_non_troop_reward").
- In an unchosen choice group one reward item carries the group's state; the others are
  "alternative" (alternative_of = group id) so a choice is never listed as several gaps.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from . import campaign_db, db
from .campaign_contracts import (CONFIDENCE, EVIDENCE_KINDS, EVIDENCE_SOURCES, RECOMMENDATION_KINDS,
                                 STATES, Catalog, Context, Evidence, ObjectiveProgress,
                                 ProgressResult, Recommendation)

DEFAULT_LIMIT = 10
DONE_KINDS = frozenset({"victory", "completed", "waypoint_unlocked"})
CLAIM_KINDS = frozenset({"reward_claimed", "troop_unlocked"})
POSITIVE_KINDS = DONE_KINDS | CLAIM_KINDS
TROOP_CATEGORIES = frozenset({"troop_unlock", "conquerors_mission"})
# Reward item state for a member of a choice group nobody chose yet, other than the one member that
# carries the group's state: the player gets only one of them, so it is never a separate gap.
ALTERNATIVE = "alternative"
DONE_STATES = frozenset({"completed", "reward_pending", "reward_claimed"})
OPEN_STATES = frozenset({"unknown", "available", "detected", "attempted", "in_progress"})
RECORD_SOURCES = tuple(s for s in EVIDENCE_SOURCES if s != "log")
OBSERVATION_FIELDS = frozenset({
    "objective_id", "reward_id", "area_id", "kind", "value", "confidence", "observed_at",
    "tz_certain", "note", "detail", "is_correction", "catalog_version",
})
_TEXT_FIELDS = ("objective_id", "reward_id", "area_id", "observed_at", "note", "catalog_version")
_REWARD_PRIORITY = ("missing", "pending", "unknown", "claimed")
_COVERAGE_STATUSES = ("complete", "partial", "unknown")
_NO_ACT = 10**6


# ---------------------------------------------------------------- catalog index


class _Index:
    """Lookups over one catalog: objectives, rewards, areas, id_map chains and choice groups."""

    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.id_map: dict[str, str] = dict(catalog.get("id_map") or {})
        self.objectives = _by_id(catalog.get("objectives"))
        self.areas = _by_id(catalog.get("areas"))
        self.rewards: dict[str, dict] = {}
        self.reward_owner: dict[str, str] = {}
        self.rewards_of: dict[str, list[str]] = {}
        self.area_objectives: dict[str, list[str]] = {}
        self.required_by: dict[str, list[str]] = {}
        for oid, obj in self.objectives.items():
            self._add_rewards(oid, obj)
        for oid, obj in self.objectives.items():
            self._add_links(oid, obj)
        self.groups = self._choice_groups()
        self.member_group = {m: g for g, members in self.groups.items() for m in members}

    def _add_rewards(self, oid: str, obj: dict) -> None:
        own = []
        for n, reward in enumerate(obj.get("rewards") or []):
            rid = reward.get("id") or f"{oid}#reward{n}"
            if rid in self.rewards:
                continue  # the same reward listed twice is counted once
            self.rewards[rid] = reward
            self.reward_owner[rid] = oid
            own.append(rid)
        self.rewards_of[oid] = own

    def _add_links(self, oid: str, obj: dict) -> None:
        for area_id in obj.get("area_ids") or []:
            self.area_objectives.setdefault(area_id, []).append(oid)
        for pre in obj.get("prerequisites") or []:
            self.required_by.setdefault(self.resolve(pre), []).append(oid)

    def _choice_groups(self) -> dict[str, list[str]]:
        """Groups from catalog['choice_groups'] plus Objective/Reward.choice_group fields."""
        groups = self._declared_groups()
        for entries in (self.objectives, self.rewards):
            for member_id, entry in entries.items():
                if entry.get("choice_group"):
                    _extend_unique(groups.setdefault(entry["choice_group"], []), [member_id])
        known = {gid: [m for m in members if self.knows(m)] for gid, members in groups.items()}
        return {gid: members for gid, members in known.items() if len(members) > 1}

    def _declared_groups(self) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = {}
        for group in self.catalog.get("choice_groups") or []:
            members = groups.setdefault(str(group.get("id")), [])
            _extend_unique(members, (self.resolve(m) for m in group.get("members") or []))
        return groups

    def knows(self, any_id: str | None) -> bool:
        return any_id in self.objectives or any_id in self.rewards

    def resolve(self, raw: str) -> str:
        """Follow id_map (old id -> current id, possibly several steps) unless the id is current."""
        current, seen = raw, set()
        while not self.knows(current) and current in self.id_map and current not in seen:
            seen.add(current)
            current = self.id_map[current]
        return current

    def area_act(self, area_id: str | None) -> int | None:
        return (self.areas.get(area_id) or {}).get("act") if area_id else None


def _by_id(entries: Iterable[dict] | None) -> dict[str, dict]:
    return {e["id"]: e for e in entries or [] if e.get("id")}


def _extend_unique(target: list[str], values: Iterable[str]) -> None:
    for value in values:
        if value not in target:
            target.append(value)


# ---------------------------------------------------------------- evidence normalization


def _parse_time(text: Any) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    if when.tzinfo is not None:
        when = when.astimezone(timezone.utc).replace(tzinfo=None)
    return when


def _id_key(eid: Any) -> tuple:
    text = str(eid or "")
    prefix, _, number = text.rpartition(":")
    return prefix, int(number) if number.isdigit() else -1, text


def _time_key(ev: Mapping) -> tuple:
    """Order: observed_at (else recorded_at), then id. Aware times compare in UTC."""
    when = _parse_time(ev.get("observed_at")) or _parse_time(ev.get("recorded_at")) or datetime.min
    return when, _id_key(ev.get("id"))


def _is_correction(item: Mapping) -> bool:
    return bool(item.get("is_correction")) and item.get("source") == "manual"


def _choice_target(item: Mapping) -> str | None:
    if item.get("kind") == "choice_made" and item.get("value"):
        return item["value"]
    return item.get("reward_id") or item.get("objective_id")


def _normalize(evidence: Iterable[Evidence], index: _Index) -> tuple[list[dict], list[str]]:
    items, unknown = [], set()
    for ev in evidence:
        if ev.get("revoked_at") or ev.get("kind") not in EVIDENCE_KINDS:
            continue
        item, bad = _normalize_one(ev, index)
        unknown.update(bad)
        if item is not None:
            items.append(item)
    items.sort(key=lambda it: it["_key"])
    return items, sorted(unknown)


def _map_ids(item: dict, index: _Index) -> list[str]:
    """Map the item's ids through id_map in place; return the original ids the catalog lacks."""
    bad = []
    for field, known in (("objective_id", index.objectives), ("reward_id", index.rewards)):
        raw = item.get(field)
        if raw:
            item[field] = index.resolve(raw)
            if item[field] not in known:
                bad.append(raw)
    if item.get("kind") == "choice_made" and item.get("value"):
        raw = str(item["value"])
        item["value"] = index.resolve(raw)
        if not index.knows(item["value"]):
            bad.append(raw)
    return bad


def _normalize_one(ev: Evidence, index: _Index) -> tuple[dict | None, list[str]]:
    item: dict = dict(ev)
    bad = _map_ids(item, index)
    if bad:
        return None, bad
    if item.get("reward_id") and not item.get("objective_id"):
        item["objective_id"] = index.reward_owner[item["reward_id"]]
    item["_key"] = _time_key(ev)
    return item, []


def _owner_of(item: dict, index: _Index) -> str | None:
    if item.get("objective_id"):
        return item["objective_id"]
    if item["kind"] == "choice_made":
        target = _choice_target(item)
        return index.reward_owner.get(target) or (target if target in index.objectives else None)
    return None


def _bucket(items: list[dict], index: _Index) -> dict[str, dict[str, list[dict]]]:
    """Per objective: direct evidence (names it) and area sightings (matched by area id)."""
    buckets: dict[str, dict[str, list[dict]]] = {
        oid: {"direct": [], "area": []} for oid in index.objectives}
    for item in items:
        owner = _owner_of(item, index)
        if owner:
            buckets[owner]["direct"].append(item)
            continue
        for oid in index.area_objectives.get(item.get("area_id") or "", ()):
            buckets[oid]["area"].append(item)
    return buckets


# ---------------------------------------------------------------- facts per objective


def _resolve(observations: list[tuple[dict, bool]]) -> dict:
    """Combine yes/no observations (sorted oldest first) into one value, with conflict codes.

    The latest manual correction wins over older observations; a newer observation that contradicts
    it reopens the question. Without corrections, any yes/no disagreement is a conflict.
    """
    if not observations:
        return {"value": None, "conflicts": [], "corrected": False}
    corrections = [(it, v) for it, v in observations if _is_correction(it)]
    if corrections:
        return _resolve_corrected(observations, *corrections[-1])
    values = {v for _, v in observations}
    if len(values) == 1:
        return {"value": values.pop(), "conflicts": [], "corrected": False}
    return {"value": None, "conflicts": _disagreement(observations), "corrected": False}


def _disagreement(observations: list[tuple[dict, bool]]) -> list[str]:
    """Conflict codes such as "victory_vs_not_completed" for yes/no observations that disagree."""
    yes = sorted({it["kind"] for it, v in observations if v})
    no = sorted({it["kind"] for it, v in observations if not v})
    return [f"{y}_vs_{n}" for y in yes for n in no]


def _resolve_corrected(observations: list[tuple[dict, bool]], latest: dict, value: bool) -> dict:
    newer = set()
    for item, observed in observations:
        if not _is_correction(item) and item["_key"] > latest["_key"] and observed != value:
            newer.add(f"{item['kind']}_after_correction")
    return {"value": value, "conflicts": sorted(newer), "corrected": True}


def _completion_value(item: dict, own_rewards: set[str]) -> bool | None:
    kind = item["kind"]
    if kind in POSITIVE_KINDS:
        return True
    if kind == "not_completed":
        return False
    if kind == "choice_made" and _choice_target(item) in own_rewards:
        return True
    return None


def _is_troop_reward(index: _Index, rid: str) -> bool:
    return index.rewards[rid].get("type") == "troop_unlock"


def _troop_note(index: _Index, oid: str, item: dict) -> str | None:
    """Why a troop_unlocked observation cannot count for this objective; None when it can."""
    rid = item.get("reward_id")
    if rid:
        return None if _is_troop_reward(index, rid) else "troop_unlocked_non_troop_reward"
    has_troop_reward = any(_is_troop_reward(index, r) for r in index.rewards_of[oid])
    if has_troop_reward or index.objectives[oid].get("category") in TROOP_CATEGORIES:
        return None
    return "troop_unlocked_not_troop_objective"


def _usable_direct(index: _Index, oid: str, direct: list[dict]) -> tuple[list[dict], list[str]]:
    """Drop troop_unlocked observations that name no troop unlock; return them as reason codes."""
    usable, notes = [], []
    for item in direct:
        note = _troop_note(index, oid, item) if item["kind"] == "troop_unlocked" else None
        if note is None:
            usable.append(item)
        elif note not in notes:
            notes.append(note)
    return usable, notes


def _claims_reward(item: dict, rid: str, objective_level: bool, troop: bool) -> bool:
    """Does this claim / not-claimed observation speak about reward `rid`?"""
    target = item.get("reward_id")
    if target is not None:
        return target == rid
    if item["kind"] == "troop_unlocked":
        return troop  # an objective-level troop unlock claims only troop unlock rewards
    return objective_level


def _reward_observations(direct: list[dict], rid: str, objective_level: bool,
                         troop: bool) -> list:
    observations = []
    for item in direct:
        kind = item["kind"]
        if kind not in CLAIM_KINDS and kind != "reward_not_claimed":
            continue
        if _claims_reward(item, rid, objective_level, troop):
            observations.append((item, kind in CLAIM_KINDS))
    return observations


def _count_attempts(direct: list[dict]) -> dict[str, int]:
    kinds = [it["kind"] for it in direct]
    return {"attempts": kinds.count("attempt"), "victories": kinds.count("victory"),
            "defeats": kinds.count("defeat")}


def _facts(index: _Index, oid: str, bucket: dict[str, list[dict]]) -> dict:
    direct, notes = _usable_direct(index, oid, bucket["direct"])
    own = index.rewards_of[oid]
    completion_obs = [(it, v) for it in direct
                      if (v := _completion_value(it, set(own))) is not None]
    completion = _resolve(completion_obs)
    completion["inferred"] = (completion["value"] is True
                              and not any(it["kind"] in DONE_KINDS for it in direct))
    rewards = {}
    for rid in own:
        objective_level = len(own) == 1 or rid not in index.member_group
        observations = _reward_observations(direct, rid, objective_level,
                                            _is_troop_reward(index, rid))
        rewards[rid] = _resolve(observations)
    kinds = {it["kind"] for it in direct}
    return {
        "completion": completion,
        "rewards": rewards,
        "attempts": _count_attempts(direct),
        "tried": bool(kinds & {"attempt", "defeat"}),
        "in_progress": "in_progress" in kinds,
        "seen": bool(bucket["area"]) or "area_seen" in kinds,
        "items": sorted(bucket["direct"] + bucket["area"], key=lambda it: it["_key"]),
        "notes": notes,
    }


def _fact_conflicts(fact: dict) -> list[str]:
    codes = set(fact["completion"]["conflicts"])
    for reward in fact["rewards"].values():
        codes.update(reward["conflicts"])
    return sorted(codes)


# ---------------------------------------------------------------- choice groups


def _member_done(index: _Index, facts: dict, member: str) -> bool:
    if member in index.objectives:
        completion = facts[member]["completion"]
        return completion["value"] is True and not completion["conflicts"]
    owner = index.reward_owner.get(member)
    return owner is not None and facts[owner]["rewards"][member]["value"] is True


def _group_picks(index: _Index, facts: dict, made: list[dict], members: list[str]) -> set[str]:
    member_set = set(members)
    mine = [it for it in made if _choice_target(it) in member_set]
    corrections = [it for it in mine if _is_correction(it)]
    if corrections:
        return {_choice_target(corrections[-1])}  # the player's latest choice decides alone
    picks = {_choice_target(it) for it in mine}
    picks.update(m for m in members if _member_done(index, facts, m))
    return picks


def _resolve_choices(index: _Index, facts: dict, items: list[dict]) -> dict:
    made = [it for it in items if it["kind"] == "choice_made"]
    choice: dict = {"chosen": {}, "excluded": set(), "not_applicable": set(), "conflicts": {}}
    for gid, members in index.groups.items():
        picked = _group_picks(index, facts, made, members)
        if len(picked) > 1:
            for member in picked:
                owner = index.reward_owner.get(member, member)
                choice["conflicts"].setdefault(owner, set()).add("choice_group_conflict")
        elif picked:
            _exclude_others(index, choice, gid, picked.pop())
    for oid in choice["excluded"]:
        choice["not_applicable"].update(index.rewards_of.get(oid, ()))
    return choice


def _exclude_others(index: _Index, choice: dict, gid: str, winner: str) -> None:
    choice["chosen"][gid] = winner
    for member in index.groups[gid]:
        if member == winner:
            continue
        target = "excluded" if member in index.objectives else "not_applicable"
        choice[target].add(member)


# ---------------------------------------------------------------- states


def _is_done(prog: Mapping) -> bool:
    """Objective done: its own state, or confirmed_missing only because the reward is missing."""
    state = prog.get("state")
    return state in DONE_STATES or (state == "confirmed_missing"
                                    and "objective_done" in (prog.get("reasons") or []))


def _aggregate(states: list[str]) -> str:
    if not states:
        return "none"
    applicable = [s for s in states if s != "not_applicable"]
    if not applicable:
        return "not_applicable"
    return next((s for s in _REWARD_PRIORITY if s in applicable), "unknown")


def _explicit_not_done(index: _Index, fact: dict) -> str | None:
    if fact["completion"]["value"] is False:
        return "not_completed"
    for rid, reward in fact["rewards"].items():
        if reward["value"] is False and index.rewards[rid].get("permanent"):
            return "reward_not_claimed"
    return None


def _done_reasons(fact: dict) -> list[str]:
    reasons = []
    if fact["completion"]["corrected"]:
        reasons.append("correction_applied")
    if fact["completion"]["inferred"]:
        reasons.append("completion_inferred_from_reward")
    return reasons


def _progress(oid: str, fact: dict, *, state: str, reward_state: str, conflicts: list[str],
              reasons: list[str]) -> ObjectiveProgress:
    items = fact["items"]
    times = [t for it in items if (t := it.get("observed_at") or it.get("recorded_at"))]
    return {
        "objective_id": oid,
        "state": state,
        "reward_state": reward_state,
        "attempts": dict(fact["attempts"]),  # type: ignore[typeddict-item]
        "first_seen": times[0] if times else None,
        "last_seen": times[-1] if times else None,
        "evidence_ids": [str(it["id"]) for it in items if it.get("id") is not None],
        "conflicts": conflicts,
        "reasons": reasons,
        "needs_review": state == "needs_verification",
    }


class _Engine:
    """Evaluates objectives in prerequisite order (memoized, cycle-safe)."""

    def __init__(self, index: _Index, facts: dict, choice: dict, progress_act: int | None):
        self.index = index
        self.facts = facts
        self.choice = choice
        self.progress_act = progress_act
        self.chosen_rewards = set(choice["chosen"].values())
        self.results: dict[str, ObjectiveProgress] = {}
        self.reward_states: dict[str, str] = {}
        self._visiting: set[str] = set()

    def run(self) -> dict[str, ObjectiveProgress]:
        for oid in self.index.objectives:
            self.progress(oid)
        return {oid: self.results[oid] for oid in self.index.objectives}

    def progress(self, oid: str) -> ObjectiveProgress | None:
        if oid in self.results:
            return self.results[oid]
        if oid in self._visiting:
            return None  # prerequisite cycle: treated as an open prerequisite
        self._visiting.add(oid)
        self.results[oid] = self._evaluate(oid)
        self._visiting.discard(oid)
        return self.results[oid]

    def _evaluate(self, oid: str) -> ObjectiveProgress:
        obj, fact = self.index.objectives[oid], self.facts[oid]
        conflicts = sorted(set(_fact_conflicts(fact)) | self.choice["conflicts"].get(oid, set()))
        if oid in self.choice["excluded"]:
            state, reasons = "excluded", ["excluded_by_choice"]
            reward_state = self._rewards(oid, "open")
        elif conflicts:
            state, reasons = "needs_verification", ["contradicting_evidence"]
            reward_state = self._rewards(oid, "open")
        elif fact["completion"]["value"] is True:
            state, reasons, reward_state = self._done_state(oid, fact)
        else:
            state, reasons, reward_state = self._open_state(oid, obj, fact)
        return _progress(oid, fact, state=state, reward_state=reward_state, conflicts=conflicts,
                         reasons=reasons + fact["notes"])

    def _past(self, obj: dict) -> bool:
        act = obj.get("act")
        return act is not None and self.progress_act is not None and self.progress_act > act

    def _reached(self, obj: dict) -> bool:
        act = obj.get("act")
        return act is not None and self.progress_act is not None and act <= self.progress_act

    # -- rewards

    def _rewards(self, oid: str, mode: str) -> str:
        """Store each reward's state (mode: done | missing | open); return the objective's."""
        permanent = []
        for rid in self.index.rewards_of[oid]:
            state = self._reward_state(oid, rid, mode)
            self.reward_states[rid] = state
            if self.index.rewards[rid].get("permanent"):
                permanent.append(state)
        return _aggregate(permanent)

    def _reward_state(self, oid: str, rid: str, mode: str) -> str:
        if rid in self.choice["not_applicable"]:
            return "not_applicable"
        if mode != "done":
            return "missing" if mode == "missing" else "unknown"
        value = self.facts[oid]["rewards"][rid]["value"]
        if value is True or rid in self.chosen_rewards:
            return "claimed"
        if value is False and self._past(self.index.objectives[oid]):
            return "missing"
        return "pending"

    def _choice_open(self, oid: str) -> bool:
        return any(rid in self.index.member_group and self.reward_states.get(rid) == "pending"
                   for rid in self.index.rewards_of[oid])

    # -- objective states

    def _done_state(self, oid: str, fact: dict) -> tuple[str, list[str], str]:
        reward_state = self._rewards(oid, "done")
        reasons = _done_reasons(fact)
        if reward_state == "missing":
            return "confirmed_missing", reasons + ["objective_done", "reward_not_claimed",
                                                   "past_act"], "missing"
        if reward_state == "pending":
            if self._choice_open(oid):
                reasons.append("reward_choice_unknown")
            return "reward_pending", reasons, "pending"
        if reward_state == "claimed":
            return "reward_claimed", reasons, "claimed"
        return "completed", reasons, reward_state

    def _open_state(self, oid: str, obj: dict, fact: dict) -> tuple[str, list[str], str]:
        status = self._prereq_status(obj)
        negative = _explicit_not_done(self.index, fact)
        if negative and status == "met" and self._past(obj):
            return "confirmed_missing", [negative, "past_act"], self._rewards(oid, "missing")
        state, reasons = self._open_label(fact, status)
        if negative:
            reasons = [negative] + reasons
        return state, reasons, self._rewards(oid, "open")

    @staticmethod
    def _open_label(fact: dict, status: str) -> tuple[str, list[str]]:
        if status == "choice":
            return "locked", ["locked_by_choice"]
        if fact["in_progress"]:
            return "in_progress", ["in_progress_seen"]
        if fact["tried"]:
            return "attempted", ["attempted_not_won"]
        if status == "blocked":
            return "locked", ["prerequisite_not_done"]
        if fact["seen"]:
            return "detected", ["area_seen_only"]
        if status == "met":
            return "available", ["prerequisites_met"]
        return "unknown", ["prerequisites_unknown" if fact["items"] else "no_evidence"]

    def _prereq_status(self, obj: dict) -> str:
        """met | blocked (a prerequisite is known not done) | choice (excluded branch) | unknown."""
        prereqs = [self.index.resolve(p) for p in obj.get("prerequisites") or []]
        if not prereqs:
            return "met" if self._reached(obj) else "unknown"
        kinds = {self._prereq_kind(p) for p in prereqs}
        for kind, status in (("choice", "choice"), ("blocked", "blocked"), ("open", "unknown")):
            if kind in kinds:
                return status
        return "met"

    def _prereq_kind(self, pid: str) -> str:
        if pid not in self.index.objectives:
            return "open"
        prog = self.progress(pid)
        if prog is None:
            return "open"
        if _is_done(prog):
            return "done"
        if prog["state"] == "excluded" or "locked_by_choice" in prog["reasons"]:
            return "choice"
        if (prog["state"] in ("confirmed_missing", "locked")
                or self.facts[pid]["completion"]["value"] is False):
            return "blocked"
        return "open"


# ---------------------------------------------------------------- summaries


def _representative(index: _Index, choice: dict, gid: str) -> str | None:
    chosen = choice["chosen"].get(gid)
    if chosen in index.objectives:
        return chosen
    return next((m for m in index.groups[gid] if m in index.objectives), None)


def _group_role(index: _Index, choice: dict, rid: str, states: dict[str, str]
                ) -> tuple[str | None, bool]:
    """(choice group of the reward or of its objective, whether this reward stands for it)."""
    gid = index.member_group.get(rid)
    if gid is not None:
        members = [m for m in index.groups[gid] if m in index.rewards]
        rep = next((m for m in members if states.get(m) != "not_applicable"), None)
        return gid, rid == rep
    owner = index.reward_owner[rid]
    gid = index.member_group.get(owner)
    if gid is None:
        return None, True
    return gid, _representative(index, choice, gid) == owner


def _reward_item(index: _Index, choice: dict, rid: str, states: dict[str, str]) -> dict:
    """One rewards item; `counted` marks the rewards that enter the totals (once per choice)."""
    reward, state = index.rewards[rid], states.get(rid, "unknown")
    gid, stands_for_group = _group_role(index, choice, rid, states)
    item = {
        "reward_id": rid, "objective_id": index.reward_owner[rid], "type": reward.get("type"),
        "amount": reward.get("amount"), "detail": reward.get("detail"), "state": state,
        "permanent": bool(reward.get("permanent")), "choice_group": index.member_group.get(rid),
        "counted": bool(reward.get("permanent")) and state != "not_applicable" and stands_for_group,
    }
    if gid is not None and gid not in choice["chosen"] and state != "not_applicable":
        item["alternative_of"] = gid
        if not stands_for_group:
            item["state"], item["member_state"] = ALTERNATIVE, state
    return item


def _add_total(totals: dict, reward: dict, state: str) -> None:
    row = totals.setdefault(reward.get("type") or "other", {
        "claimed": 0, "pending": 0, "missing": 0, "unknown": 0,
        "amount_claimed": 0, "amount_missing": 0})
    if state in row:
        row[state] += 1
    amount = reward.get("amount") or 0
    if state == "claimed":
        row["amount_claimed"] += amount
    elif state == "missing":
        row["amount_missing"] += amount


def _reward_summary(index: _Index, choice: dict, reward_states: dict[str, str]) -> dict:
    totals: dict[str, dict] = {}
    items = [_reward_item(index, choice, rid, reward_states) for rid in index.rewards]
    for item in items:
        if item["counted"]:
            _add_total(totals, index.rewards[item["reward_id"]], item["state"])
    return {"totals": dict(sorted(totals.items())), "items": items}


def _current(evidence: list[Evidence], index: _Index, context: Context) -> dict:
    seen = [ev for ev in evidence if ev.get("area_id")]
    acts = [a for ev in seen if (a := index.area_act(ev["area_id"])) is not None]
    current: dict = {"act": None, "area_id": None, "area_name": None, "at": None, "source": None,
                     "furthest_act": max(acts, default=None)}
    if seen:
        newest = max(seen, key=_time_key)
        area_id = newest["area_id"]
        current.update(act=index.area_act(area_id), area_id=area_id,
                       area_name=(index.areas.get(area_id) or {}).get("name"),
                       at=newest.get("observed_at") or newest.get("recorded_at"),
                       source=newest.get("source"))
    _apply_player_position(current, index, context)
    return current


def _apply_player_position(current: dict, index: _Index, context: Context) -> None:
    area_id = context.get("current_area")
    if area_id:
        current.update(area_id=area_id, act=index.area_act(area_id),
                       area_name=(index.areas.get(area_id) or {}).get("name"), source="player")
    if context.get("current_act") is not None:
        current.update(act=context["current_act"], source="player")
        current["progress_act"] = context["current_act"]
        return
    known = [a for a in (current["act"], current["furthest_act"]) if a is not None]
    current["progress_act"] = max(known, default=None)


def _coverage_status(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("status")
    return value if value in _COVERAGE_STATUSES else "unknown"


def _act_entries(index: _Index, catalog: Catalog) -> list[dict]:
    entries = [dict(e) for e in catalog.get("acts") or [] if e.get("act") is not None]
    listed = {e["act"] for e in entries}
    extra = sorted({o["act"] for o in index.objectives.values()
                    if o.get("act") is not None and o["act"] not in listed})
    return entries + [{"act": act, "name": None} for act in extra]


def _denominator(complete: bool, mandatory: dict, objectives: dict) -> dict:
    if complete and mandatory["known"]:
        done, total = mandatory["done"], mandatory["known"]
        return {"mode": "percent", "done": done, "total": total,
                "percent": round(100 * done / total, 1)}
    return {"mode": "counts", "confirmed_done": objectives["done"],
            "unknown": objectives["unknown"], "note": "catalog incomplete"}


def _tally(progs: list[Mapping]) -> dict:
    live = [p for p in progs if p["state"] != "excluded"]
    return {"total": len(live), "done": sum(1 for p in live if _is_done(p)),
            "unknown": sum(1 for p in live if p["state"] == "unknown")}


def _act_coverage(catalog: Catalog, act: int, categories: set) -> tuple[dict, bool]:
    """Coverage of one act, and whether every category of its mandatory objectives is complete."""
    raw = (catalog.get("coverage") or {}).get(str(act)) or {}
    coverage = {str(cat): _coverage_status(v) for cat, v in raw.items()}
    complete = bool(categories) and all(coverage.get(c) == "complete" for c in categories)
    return coverage, complete


def _act_row(index: _Index, catalog: Catalog, entry: dict, results: dict) -> dict:
    act = entry["act"]
    pairs = [(obj, results[oid]) for oid, obj in index.objectives.items() if obj.get("act") == act]
    counts = {s: 0 for s in STATES}
    for _, prog in pairs:
        counts[prog["state"]] += 1
    mandatory_pairs = [(o, p) for o, p in pairs if o.get("mandatory") is True]
    tally = _tally([p for _, p in mandatory_pairs])
    mandatory = {"known": tally["total"], "done": tally["done"]}
    objectives = _tally([p for _, p in pairs])
    categories = {o.get("category") for o, p in mandatory_pairs if p["state"] != "excluded"}
    coverage, complete = _act_coverage(catalog, act, categories)
    return {"act": act, "name": entry.get("name"), "counts": counts, "mandatory": mandatory,
            "objectives": objectives, "coverage": coverage, "coverage_complete": complete,
            "denominator": _denominator(complete, mandatory, objectives)}


def _gaps(rows: list[dict]) -> list[dict]:
    gaps = []
    for row in rows:
        if not row["coverage"]:
            gaps.append({"act": row["act"], "category": None, "status": "unknown"})
        gaps += [{"act": row["act"], "category": cat, "status": status}
                 for cat, status in row["coverage"].items() if status != "complete"]
    return gaps


def _overall(catalog: Catalog, rows: list[dict]) -> dict:
    gaps = _gaps(rows)
    complete = bool(rows) and all(r["coverage_complete"] for r in rows)
    mandatory = {k: sum(r["mandatory"][k] for r in rows) for k in ("known", "done")}
    objectives = {k: sum(r["objectives"][k] for r in rows) for k in ("total", "done", "unknown")}
    return {"complete": complete, "status": "complete" if complete else "incomplete", "gaps": gaps,
            "catalog_version": catalog.get("catalog_version"), "patch": catalog.get("patch"),
            "mandatory": mandatory, "denominator": _denominator(complete, mandatory, objectives)}


def compute(catalog: Catalog, evidence: list[Evidence], context: Context | None = None
            ) -> ProgressResult:
    """Evidence -> per-objective states, act summaries, rewards and recommendations. Pure."""
    context = context or {}
    index = _Index(catalog)
    live = [ev for ev in evidence if not ev.get("revoked_at")]
    items, unknown_ids = _normalize(live, index)
    buckets = _bucket(items, index)
    facts = {oid: _facts(index, oid, buckets[oid]) for oid in index.objectives}
    choice = _resolve_choices(index, facts, items)
    current = _current(live, index, context)
    engine = _Engine(index, facts, choice, current["progress_act"])
    objectives = engine.run()
    acts = [_act_row(index, catalog, entry, objectives) for entry in _act_entries(index, catalog)]
    result: ProgressResult = {
        "objectives": objectives,
        "acts": acts,
        "rewards": _reward_summary(index, choice, engine.reward_states),
        "recommendations": [],
        "review": [oid for oid, prog in objectives.items() if prog["needs_review"]],
        "coverage": _overall(catalog, acts),
        "unknown_ids": unknown_ids,
        "current": current,
    }
    result["recommendations"] = recommend(result, catalog)
    return result


# ---------------------------------------------------------------- recommendations

_REASONS = {
    "missing_reward": ("confirmed_missing_permanent_reward",
                       "{name} ({where}) is confirmed not done or not claimed and you are past "
                       "it: its permanent reward is missing."),
    "claim_reward": ("reward_without_claim_evidence",
                     "{name} ({where}) is done but there is no evidence its permanent reward was "
                     "claimed: check and claim it."),
    "verify": ("contradicting_evidence",
               "{name} ({where}) has contradicting evidence: confirm its real state."),
    "blocker": ("mandatory_current_act",
                "{name} ({where}) is a mandatory objective of your current act that is not done."),
    "troop_unlock": ("troop_unlock_not_obtained",
                     "{name} ({where}) unlocks troops you have not obtained yet."),
    "check_reward": ("unknown_permanent_reward_past_act",
                     "{name} ({where}) gives a permanent reward and its state is unknown in an act "
                     "you have passed: worth checking, not a confirmed gap."),
    "optional": ("optional_not_done", "{name} ({where}) is optional content that is not done."),
}
_BLOCKS_LATER = ("mandatory_blocks_later",
                 "{name} ({where}) is mandatory, not done, and later content requires it.")


def _permanent_amount(rewards: list[dict]) -> float:
    return sum(float(r.get("amount") or 0) for r in rewards if r.get("permanent"))


def _recommendation_key(rec: Recommendation) -> tuple:
    act = rec.get("act")
    return (RECOMMENDATION_KINDS.index(rec["kind"]), _NO_ACT if act is None else act,
            -_permanent_amount(rec.get("rewards") or []), rec["objective_id"])


class _Recommender:
    def __init__(self, result: ProgressResult, index: _Index):
        self.index = index
        self.objectives = result.get("objectives") or {}
        current = result.get("current") or {}
        self.act = current.get("progress_act", current.get("act"))
        items = (result.get("rewards") or {}).get("items") or []
        # an alternative still has its own state: its objective may need a check of its own
        self.reward_states = {it["reward_id"]: it.get("member_state", it["state"]) for it in items}

    def build(self, oid: str) -> Recommendation | None:
        prog = self.objectives.get(oid)
        if prog is None or prog["state"] == "excluded" or "locked_by_choice" in prog["reasons"]:
            return None
        obj = self.index.objectives[oid]
        kind = self._kind(oid, obj, prog)
        return None if kind is None else self._make(oid, obj, kind)

    def _kind(self, oid: str, obj: dict, prog: Mapping) -> str | None:
        state = prog["state"]
        if state == "confirmed_missing" and self._has_permanent(oid, ("missing",)):
            return "missing_reward"
        if state == "reward_pending":
            return "claim_reward"
        if state == "needs_verification":
            return "verify"
        if _is_done(prog):
            return None
        return self._open_kind(oid, obj, prog)

    def _open_kind(self, oid: str, obj: dict, prog: Mapping) -> str | None:
        """Kind for an objective not done: blocker, troop_unlock, check_reward or optional."""
        mandatory = obj.get("mandatory") is True
        reachable = self._reachable(obj, prog)
        checks = (
            ("blocker", lambda: mandatory and self._blocking(oid, obj)),
            ("troop_unlock", lambda: reachable and self._troops_open(oid, obj)),
            ("check_reward", lambda: self._worth_checking(oid, obj, prog)),
            ("optional", lambda: not mandatory and reachable and prog["state"] != "locked"),
        )
        return next((kind for kind, check in checks if check()), None)

    def _worth_checking(self, oid: str, obj: dict, prog: Mapping) -> bool:
        return (prog["state"] in OPEN_STATES and self._passed(obj)
                and self._has_permanent(oid, ("unknown", "pending")))

    def _has_permanent(self, oid: str, states: tuple[str, ...]) -> bool:
        return any(self.index.rewards[rid].get("permanent")
                   and self.reward_states.get(rid) in states
                   for rid in self.index.rewards_of[oid])

    def _blocking(self, oid: str, obj: dict) -> bool:
        act = obj.get("act")
        if act is None or self.act is None:
            return False
        if act == self.act:
            return True
        later = (self.index.objectives[d].get("act") for d in self.index.required_by.get(oid, ()))
        return act < self.act and any(a is not None and a > act for a in later)

    def _troops_open(self, oid: str, obj: dict) -> bool:
        troops = [rid for rid in self.index.rewards_of[oid]
                  if self.index.rewards[rid].get("type") == "troop_unlock"]
        if troops:
            return any(self.reward_states.get(rid) not in ("claimed", "not_applicable")
                       for rid in troops)
        return bool(obj.get("troop_unlocks"))

    def _reachable(self, obj: dict, prog: Mapping) -> bool:
        act = obj.get("act")
        if act is None:
            return prog["state"] != "unknown"
        return self.act is not None and act <= self.act

    def _passed(self, obj: dict) -> bool:
        act = obj.get("act")
        return act is not None and self.act is not None and act < self.act

    def _destination(self, obj: dict) -> dict:
        area_id = next(iter(obj.get("area_ids") or []), None)
        area_name = (self.index.areas.get(area_id or "") or {}).get("name")
        return {"area_id": area_id, "area_name": area_name, "location": obj.get("location")}

    def _open_prerequisites(self, obj: dict) -> list[str]:
        prereqs = [self.index.resolve(p) for p in obj.get("prerequisites") or []]
        return [p for p in prereqs if not _is_done(self.objectives.get(p) or {})]

    def _reason(self, obj: dict, kind: str) -> tuple[str, str]:
        act = obj.get("act")
        code, template = _REASONS[kind]
        if kind == "blocker" and act != self.act:
            code, template = _BLOCKS_LATER
        where = f"Act {act}" if act is not None else "outside the acts"
        return code, template.format(name=obj.get("name") or obj["id"], where=where)

    def _make(self, oid: str, obj: dict, kind: str) -> Recommendation:
        rewards = [dict(self.index.rewards[rid], id=rid) for rid in self.index.rewards_of[oid]
                   if self.reward_states.get(rid) != "not_applicable"]
        code, reason = self._reason(obj, kind)
        return {
            "objective_id": oid, "priority": 0, "kind": kind, "act": obj.get("act"),
            "destination": self._destination(obj),
            "prerequisites_open": self._open_prerequisites(obj),
            "rewards": rewards,  # type: ignore[typeddict-item]
            "reason_code": code,
            "reason": reason,
        }


def recommend(result: ProgressResult, catalog: Catalog, limit: int = DEFAULT_LIMIT
              ) -> list[Recommendation]:
    """What to do next, most important first (RECOMMENDATION_KINDS order, then act, reward)."""
    if limit <= 0:
        return []
    index = _Index(catalog)
    recommender = _Recommender(result, index)
    recs = [rec for oid in index.objectives if (rec := recommender.build(oid)) is not None]
    recs.sort(key=_recommendation_key)
    chosen = recs[:limit]
    for priority, rec in enumerate(chosen, start=1):
        rec["priority"] = priority
    return chosen


# ---------------------------------------------------------------- storage


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_shape(obs: Any, where: str) -> None:
    if not isinstance(obs, dict):
        raise ValueError(f"{where}: expected a dict, got {type(obs).__name__}")
    extra = sorted(set(obs) - OBSERVATION_FIELDS)
    if extra:
        raise ValueError(f"{where}: unknown fields {extra}; allowed: {sorted(OBSERVATION_FIELDS)}")
    if obs.get("kind") not in EVIDENCE_KINDS:
        raise ValueError(f"{where}: kind {obs.get('kind')!r} is not one of {EVIDENCE_KINDS}")
    if (obs.get("confidence") or "high") not in CONFIDENCE:
        raise ValueError(f"{where}: confidence {obs.get('confidence')!r} not in {CONFIDENCE}")


def _check_types(obs: dict, where: str) -> None:
    for field in _TEXT_FIELDS:
        if obs.get(field) is not None and not isinstance(obs[field], str):
            raise ValueError(f"{where}: {field} must be a string")
    value = obs.get("value")
    if value is not None and not _is_scalar(value):
        raise ValueError(f"{where}: value must be a string or a number")
    if obs.get("detail") is not None and not isinstance(obs["detail"], dict):
        raise ValueError(f"{where}: detail must be a dict")


def _is_scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def _check_meaning(obs: dict, source: str, where: str) -> None:
    if obs.get("is_correction") and source != "manual":
        raise ValueError(f"{where}: a correction must come from source 'manual', not {source!r}")
    has_target = any(obs.get(k) for k in ("objective_id", "reward_id", "area_id"))
    takes_value = obs["kind"] in ("choice_made", "character_level")
    if not has_target and not (takes_value and obs.get("value")):
        raise ValueError(f"{where}: give objective_id, reward_id or area_id "
                         "(or a value for choice_made / character_level)")


def _check_observation(obs: Any, source: str, where: str) -> None:
    _check_shape(obs, where)
    _check_types(obs, where)
    _check_meaning(obs, source, where)


def _check_record(conn: sqlite3.Connection, scope_id: int, observations: Any, source: str,
                  kind: str, payload: Any) -> None:
    if source not in RECORD_SOURCES:
        raise ValueError(f"source {source!r} is not one of {RECORD_SOURCES} "
                         "(log events are read from campaign_log_events, not recorded)")
    if not isinstance(kind, str) or not kind:
        raise ValueError("kind must be a non-empty string")
    if not isinstance(observations, list):
        raise ValueError("observations must be a list")
    if not observations and payload is None:
        raise ValueError("nothing to record: give observations or a payload")
    if conn.execute("SELECT 1 FROM campaign_scopes WHERE id=?", (scope_id,)).fetchone() is None:
        raise ValueError(f"campaign scope {scope_id} does not exist")


def _evidence_row(obs: dict, scope_id: int, action_id: int, source: str, now: str) -> tuple:
    value = obs.get("value")
    detail = obs.get("detail")
    return (scope_id, action_id, obs.get("objective_id"), obs.get("reward_id"), obs.get("area_id"),
            obs["kind"], None if value is None else str(value), source,
            obs.get("confidence") or "high", int(bool(obs.get("is_correction"))),
            obs.get("observed_at"), int(bool(obs.get("tz_certain"))), now, obs.get("note"),
            None if detail is None else db.pack(detail), obs.get("catalog_version"))


_INSERT_EVIDENCE = (
    "INSERT INTO campaign_evidence(scope_id, action_id, objective_id, reward_id, area_id, kind,"
    " value, source, confidence, is_correction, observed_at, tz_certain, recorded_at, note,"
    " detail, catalog_version) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")


def record(conn: sqlite3.Connection, scope_id: int, observations: list[dict], *, source: str,
           kind: str = "record", summary: str | None = None, payload: Any = None) -> dict:
    """Store one action and its evidence rows in one transaction; nothing is written on error.

    An empty observations list is allowed only with a payload (actions such as assign_session).
    Returns {action_id, evidence_ids} with evidence ids as "e:<id>", like stored_evidence.
    """
    campaign_db.ensure(conn)
    _check_record(conn, scope_id, observations, source, kind, payload)
    for n, obs in enumerate(observations):
        _check_observation(obs, source, f"observation {n}")
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO campaign_actions(scope_id, kind, summary, payload, created_at)"
            " VALUES(?, ?, ?, ?, ?)",
            (scope_id, kind, summary, None if payload is None else db.pack(payload), now))
        action_id = cur.lastrowid
        evidence_ids = [
            conn.execute(_INSERT_EVIDENCE, _evidence_row(obs, scope_id, action_id, source, now)
                         ).lastrowid
            for obs in observations]
    return {"action_id": action_id, "evidence_ids": [f"e:{i}" for i in evidence_ids]}


def _find_action(conn: sqlite3.Connection, scope_id: int, action_id: int | None) -> sqlite3.Row:
    if action_id is None:
        row = conn.execute("SELECT * FROM campaign_actions WHERE scope_id=? AND undone_at IS NULL"
                           " ORDER BY id DESC LIMIT 1", (scope_id,)).fetchone()
        if row is None:
            raise ValueError(f"nothing to undo in campaign scope {scope_id}")
        return row
    row = conn.execute("SELECT * FROM campaign_actions WHERE id=? AND scope_id=?",
                       (action_id, scope_id)).fetchone()
    if row is None:
        raise ValueError(f"action {action_id} does not exist in campaign scope {scope_id}")
    if row["undone_at"]:
        raise ValueError(f"action {action_id} was already undone at {row['undone_at']}")
    return row


def undo(conn: sqlite3.Connection, scope_id: int, action_id: int | None = None,
         handlers: Mapping[str, Callable[[sqlite3.Connection, Any], None]] | None = None) -> dict:
    """Undo one action (the latest not undone when action_id is None): revoke its evidence.

    handlers[kind](conn, payload) runs inside the same transaction; it must not commit (no
    `with conn:`), and an exception from it rolls the whole undo back.
    """
    campaign_db.ensure(conn)
    row = _find_action(conn, scope_id, action_id)
    handler = (handlers or {}).get(row["kind"])
    if handler is not None and not callable(handler):
        raise ValueError(f"handler for action kind {row['kind']!r} is not callable")
    payload = db.unpack(row["payload"]) if row["payload"] is not None else {}
    now = _now()
    with conn:
        conn.execute("UPDATE campaign_actions SET undone_at=? WHERE id=?", (now, row["id"]))
        revoked = conn.execute(
            "UPDATE campaign_evidence SET revoked_at=? WHERE action_id=? AND revoked_at IS NULL",
            (now, row["id"])).rowcount
        if handler is not None:
            handler(conn, payload)
    return {"action_id": row["id"], "kind": row["kind"], "revoked": revoked,
            "summary": row["summary"]}


def _evidence_from_row(row: sqlite3.Row) -> Evidence:
    return {  # type: ignore[typeddict-unknown-key]
        "id": f"e:{row['id']}", "objective_id": row["objective_id"], "reward_id": row["reward_id"],
        "area_id": row["area_id"], "kind": row["kind"], "value": row["value"],
        "source": row["source"], "confidence": row["confidence"],
        "observed_at": row["observed_at"], "tz_certain": bool(row["tz_certain"]),
        "recorded_at": row["recorded_at"], "is_correction": bool(row["is_correction"]),
        "action_id": row["action_id"], "note": row["note"],
        "detail": db.unpack(row["detail"]) if row["detail"] is not None else None,
        "catalog_version": row["catalog_version"], "revoked_at": row["revoked_at"],
    }


def stored_evidence(conn: sqlite3.Connection, scope_id: int, include_revoked: bool = False
                    ) -> list[Evidence]:
    campaign_db.ensure(conn)
    sql = "SELECT * FROM campaign_evidence WHERE scope_id=?"
    if not include_revoked:
        sql += " AND revoked_at IS NULL"
    rows = conn.execute(sql + " ORDER BY id", (scope_id,)).fetchall()
    return [_evidence_from_row(r) for r in rows]


def list_actions(conn: sqlite3.Connection, scope_id: int, limit: int = 20) -> list[dict]:
    """Newest first: {id, kind, summary, created_at, undone_at, evidence: n}."""
    campaign_db.ensure(conn)
    if limit <= 0:
        return []
    rows = conn.execute(
        "SELECT a.id, a.kind, a.summary, a.created_at, a.undone_at,"
        " (SELECT COUNT(*) FROM campaign_evidence e WHERE e.action_id = a.id) AS evidence"
        " FROM campaign_actions a WHERE a.scope_id=? ORDER BY a.id DESC LIMIT ?",
        (scope_id, limit)).fetchall()
    return [dict(r) for r in rows]
