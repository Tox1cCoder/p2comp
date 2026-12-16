"""Campaign progress engine: evidence rules, rewards, coverage, recommendations, record/undo."""

import copy
import itertools
import random

import pytest

from poe2c import campaign_db, campaign_progress as cp
from poe2c.campaign_contracts import RECOMMENDATION_KINDS, STATES


def _reward(rid, rtype="passive_points", amount=1, permanent=True, **extra):
    return {"id": rid, "type": rtype, "amount": amount, "detail": f"{rid} detail",
            "permanent": permanent, **extra}


def _objective(oid, act, category="side_quest", mandatory=False, area=None, prereqs=(),
               rewards=(), **extra):
    return {"id": oid, "name": oid.split(".")[-1].title(), "category": category, "act": act,
            "mandatory": mandatory, "area_ids": [area] if area else [], "location": f"near {oid}",
            "prerequisites": list(prereqs), "rewards": list(rewards), **extra}


def make_catalog():
    return {
        "catalog_version": "test-1",
        "patch": "0.4",
        "acts": [{"act": 1, "name": "Act 1"}, {"act": 2, "name": "Act 2"}],
        "areas": [
            {"id": "G1_1", "name": "The Riverbank", "act": 1},
            {"id": "G1_5", "name": "Grelwood", "act": 1},
            {"id": "G1_15", "name": "Ogham Manor", "act": 1},
            {"id": "G1_town", "name": "Clearfell Encampment", "act": 1, "town": True},
            {"id": "G2_1", "name": "Vastiri Outskirts", "act": 2},
            {"id": "G2_5", "name": "Mastodon Badlands", "act": 2},
            {"id": "Conquerors_Fort", "name": "Fort", "act": 2},
        ],
        "objectives": [
            _objective("a1.q.story", 1, "story_quest", True, "G1_1"),
            _objective("a1.boss.geonor", 1, "boss", True, "G1_15", ["a1.q.story"],
                       [_reward("a1.r.geonor", amount=2)]),
            _objective("a1.side.lost", 1, area="G1_5", prereqs=["a1.q.story"],
                       rewards=[_reward("a1.r.lost")]),
            _objective("a1.side.ring", 1, area="G1_5", prereqs=["a1.q.story"],
                       rewards=[_reward("a1.r.fire", "resistance", 10, choice_group="ring"),
                                _reward("a1.r.cold", "resistance", 10, choice_group="ring")]),
            _objective("a1.side.help_a", 1, rewards=[_reward("a1.r.help_a", "spirit", 30)]),
            _objective("a1.side.help_b", 1, rewards=[_reward("a1.r.help_b", "spirit", 30)]),
            _objective("a1.side.after_b", 1, prereqs=["a1.side.help_b"]),
            _objective("a1.side.plain", 1),
            _objective("a2.q.story", 2, "story_quest", True, "G2_1", ["a1.boss.geonor"]),
            _objective("a2.conq.fort", 2, "conquerors_mission", area="Conquerors_Fort",
                       rewards=[_reward("a2.r.troops", "troop_unlock", None)],
                       troop_unlocks=["Azak Shaman"]),
            _objective("a2.side.spirit", 2, area="G2_5",
                       rewards=[_reward("a2.r.spirit", "spirit", 30)]),
        ],
        "choice_groups": [{"id": "help", "members": ["a1.side.help_a", "a1.side.help_b"],
                           "pick": 1}],
        "id_map": {"a1.side.lost_v0": "a1.side.lost_v1", "a1.side.lost_v1": "a1.side.lost"},
        "coverage": {"1": {"story_quest": "complete", "boss": "complete", "side_quest": "partial"},
                     "2": {"story_quest": "partial"}},
    }


_ids = itertools.count(1)


def ev(kind, objective_id=None, *, at=None, source="screenshot", **extra):
    n = next(_ids)
    return {"id": f"e:{n}", "kind": kind, "objective_id": objective_id, "source": source,
            "confidence": "high", "observed_at": at or f"2026-12-01T10:{n % 60:02d}:00",
            "recorded_at": "2026-12-01T12:00:00+00:00", "is_correction": False, **extra}


def correction(kind, objective_id=None, *, at, **extra):
    return ev(kind, objective_id, at=at, source="manual", is_correction=True, **extra)


def state(result, oid):
    return result["objectives"][oid]["state"]


def reward_item(result, rid):
    return next(it for it in result["rewards"]["items"] if it["reward_id"] == rid)


# ---------------------------------------------------------------- objective states


def test_no_evidence_is_never_confirmed_missing():
    result = cp.compute(make_catalog(), [], {"current_act": 2})
    states = {p["state"] for p in result["objectives"].values()}
    assert "confirmed_missing" not in states
    assert state(result, "a1.q.story") == "available"          # no prerequisites, act reached
    assert state(result, "a1.side.lost") == "unknown"          # prerequisite not known done
    assert result["objectives"]["a1.side.lost"]["reasons"] == ["no_evidence"]
    assert state(cp.compute(make_catalog(), [], {}), "a1.q.story") == "unknown"  # act unknown


def test_area_evidence_only_detects_and_never_completes_or_claims():
    evidence = [ev("area_seen", area_id="G1_15", source="log", id="log:1"),
                ev("victory", area_id="G1_15"),                  # no objective id: a sighting
                ev("reward_claimed", area_id="G1_15")]
    result = cp.compute(make_catalog(), evidence, {})
    boss = result["objectives"]["a1.boss.geonor"]
    assert boss["state"] == "detected"
    assert boss["reasons"] == ["area_seen_only"]
    assert boss["attempts"] == {"attempts": 0, "victories": 0, "defeats": 0}
    assert boss["reward_state"] == "unknown"
    assert reward_item(result, "a1.r.geonor")["state"] == "unknown"
    assert result["rewards"]["totals"]["passive_points"]["claimed"] == 0
    assert len(boss["evidence_ids"]) == 3
    claimed = [p for p in result["objectives"].values()
               if p["state"] in ("completed", "reward_claimed", "reward_pending")]
    assert claimed == []


def test_repeat_defeats_after_victory_keep_it_completed():
    boss = "a1.boss.geonor"
    evidence = [ev("attempt", boss, at="2026-12-01T10:00:00"),
                ev("victory", boss, at="2026-12-01T10:05:00"),
                ev("defeat", boss, at="2026-12-02T10:00:00"),
                ev("defeat", boss, at="2026-12-03T10:00:00")]
    result = cp.compute(make_catalog(), evidence, {})
    prog = result["objectives"][boss]
    assert prog["state"] == "reward_pending"
    assert prog["reward_state"] == "pending"
    assert prog["attempts"] == {"attempts": 1, "victories": 1, "defeats": 2}
    assert prog["first_seen"] == "2026-12-01T10:00:00"
    assert prog["last_seen"] == "2026-12-03T10:00:00"


def test_defeat_only_is_attempted_and_in_progress_is_in_progress():
    evidence = [ev("defeat", "a1.boss.geonor"), ev("in_progress", "a1.side.lost")]
    result = cp.compute(make_catalog(), evidence, {})
    assert state(result, "a1.boss.geonor") == "attempted"
    assert state(result, "a1.side.lost") == "in_progress"


def test_delayed_reward_claim():
    boss = "a1.boss.geonor"
    won = [ev("victory", boss, at="2026-12-01T10:00:00")]
    assert state(cp.compute(make_catalog(), won, {}), boss) == "reward_pending"
    later = won + [ev("reward_claimed", boss, reward_id="a1.r.geonor", at="2026-12-05T09:00:00")]
    result = cp.compute(make_catalog(), later, {})
    assert state(result, boss) == "reward_claimed"
    assert result["objectives"][boss]["reward_state"] == "claimed"
    totals = result["rewards"]["totals"]["passive_points"]
    assert totals["claimed"] == 1 and totals["amount_claimed"] == 2


def test_objective_level_claim_covers_single_reward():
    evidence = [ev("victory", "a1.boss.geonor"), ev("reward_claimed", "a1.boss.geonor")]
    assert state(cp.compute(make_catalog(), evidence, {}), "a1.boss.geonor") == "reward_claimed"


def test_claim_without_completion_infers_completion():
    result = cp.compute(make_catalog(), [ev("reward_claimed", reward_id="a1.r.lost")], {})
    prog = result["objectives"]["a1.side.lost"]
    assert prog["state"] == "reward_claimed"
    assert "completion_inferred_from_reward" in prog["reasons"]


def test_done_without_rewards_is_completed():
    result = cp.compute(make_catalog(), [ev("completed", "a1.q.story")], {})
    assert state(result, "a1.q.story") == "completed"
    assert result["objectives"]["a1.q.story"]["reward_state"] == "none"


def test_waypoint_unlocked_and_troop_unlocked_count_as_done_and_claimed():
    evidence = [ev("troop_unlocked", "a2.conq.fort", reward_id="a2.r.troops")]
    result = cp.compute(make_catalog(), evidence, {})
    assert state(result, "a2.conq.fort") == "reward_claimed"


# ---------------------------------------------------------------- choices


def test_objective_choice_excludes_the_other_branch_and_counts_once():
    result = cp.compute(make_catalog(), [ev("completed", "a1.side.help_a")], {"current_act": 1})
    assert state(result, "a1.side.help_a") == "reward_pending"
    assert state(result, "a1.side.help_b") == "excluded"
    assert result["objectives"]["a1.side.help_b"]["reward_state"] == "not_applicable"
    assert reward_item(result, "a1.r.help_b")["state"] == "not_applicable"
    assert state(result, "a1.side.after_b") == "locked"
    assert "locked_by_choice" in result["objectives"]["a1.side.after_b"]["reasons"]
    assert result["rewards"]["totals"]["spirit"]["pending"] == 1   # a2.r.spirit is unknown
    assert result["rewards"]["totals"]["spirit"]["unknown"] == 1


def test_unchosen_objective_group_counts_its_rewards_once():
    result = cp.compute(make_catalog(), [], {"current_act": 1})
    counted = [it["reward_id"] for it in result["rewards"]["items"] if it["counted"]]
    assert "a1.r.help_a" in counted and "a1.r.help_b" not in counted


def test_reward_choice_made_marks_other_rewards_not_applicable():
    evidence = [ev("completed", "a1.side.ring"),
                ev("choice_made", "a1.side.ring", value="a1.r.fire")]
    result = cp.compute(make_catalog(), evidence, {})
    assert state(result, "a1.side.ring") == "reward_claimed"
    assert reward_item(result, "a1.r.fire")["state"] == "claimed"
    assert reward_item(result, "a1.r.cold")["state"] == "not_applicable"
    resist = result["rewards"]["totals"]["resistance"]
    assert resist["claimed"] == 1 and resist["amount_claimed"] == 10
    assert resist["pending"] + resist["unknown"] + resist["missing"] == 0


def test_reward_choice_unknown_stays_pending_and_counts_once():
    result = cp.compute(make_catalog(), [ev("completed", "a1.side.ring"),
                                         ev("reward_claimed", "a1.side.ring")], {})
    prog = result["objectives"]["a1.side.ring"]
    assert prog["state"] == "reward_pending"
    assert "reward_choice_unknown" in prog["reasons"]
    assert result["rewards"]["totals"]["resistance"]["pending"] == 1


def test_choice_made_alone_names_a_reward_and_implies_completion():
    result = cp.compute(make_catalog(), [ev("choice_made", value="a1.r.cold")], {})
    assert state(result, "a1.side.ring") == "reward_claimed"
    assert reward_item(result, "a1.r.fire")["state"] == "not_applicable"


def test_both_branches_done_needs_verification():
    evidence = [ev("completed", "a1.side.help_a"), ev("completed", "a1.side.help_b")]
    result = cp.compute(make_catalog(), evidence, {})
    for oid in ("a1.side.help_a", "a1.side.help_b"):
        assert state(result, oid) == "needs_verification"
        assert "choice_group_conflict" in result["objectives"][oid]["conflicts"]


def test_choice_correction_overrides_older_choice():
    evidence = [ev("choice_made", value="a1.r.fire", at="2026-12-01T10:00:00"),
                correction("choice_made", value="a1.r.cold", at="2026-12-02T10:00:00")]
    result = cp.compute(make_catalog(), evidence, {})
    assert reward_item(result, "a1.r.cold")["state"] == "claimed"
    assert reward_item(result, "a1.r.fire")["state"] == "not_applicable"


# ---------------------------------------------------------------- conflicts and corrections


def test_conflicting_evidence_needs_verification():
    boss = "a1.boss.geonor"
    result = cp.compute(make_catalog(), [ev("victory", boss), ev("not_completed", boss)], {})
    prog = result["objectives"][boss]
    assert prog["state"] == "needs_verification"
    assert prog["needs_review"] is True
    assert prog["conflicts"] == ["victory_vs_not_completed"]
    assert result["review"] == [boss]


def test_conflicting_reward_evidence_needs_verification():
    evidence = [ev("victory", "a1.boss.geonor"),
                ev("reward_claimed", reward_id="a1.r.geonor"),
                ev("reward_not_claimed", reward_id="a1.r.geonor")]
    prog = cp.compute(make_catalog(), evidence, {})["objectives"]["a1.boss.geonor"]
    assert prog["state"] == "needs_verification"
    assert "reward_claimed_vs_reward_not_claimed" in prog["conflicts"]


def test_correction_resolves_and_newer_contradiction_reopens():
    boss = "a1.boss.geonor"
    base = [ev("victory", boss, at="2026-12-01T10:00:00"),
            ev("not_completed", boss, at="2026-12-01T11:00:00"),
            correction("completed", boss, at="2026-12-02T10:00:00")]
    resolved = cp.compute(make_catalog(), base, {})["objectives"][boss]
    assert resolved["state"] == "reward_pending"
    assert resolved["conflicts"] == []
    assert "correction_applied" in resolved["reasons"]
    reopened = base + [ev("not_completed", boss, at="2026-12-03T10:00:00")]
    prog = cp.compute(make_catalog(), reopened, {})["objectives"][boss]
    assert prog["state"] == "needs_verification"
    assert prog["conflicts"] == ["not_completed_after_correction"]


def test_correction_from_non_manual_source_is_an_ordinary_observation():
    boss = "a1.boss.geonor"
    evidence = [ev("victory", boss), ev("not_completed", boss, is_correction=True)]  # screenshot
    assert state(cp.compute(make_catalog(), evidence, {}), boss) == "needs_verification"


# ---------------------------------------------------------------- missing, locked, prerequisites


def test_confirmed_missing_needs_evidence_past_act_and_prerequisites():
    story_done = ev("completed", "a1.q.story")
    not_done = ev("not_completed", "a1.side.lost")
    past = cp.compute(make_catalog(), [story_done, not_done], {"current_act": 2})
    prog = past["objectives"]["a1.side.lost"]
    assert prog["state"] == "confirmed_missing"
    assert prog["reward_state"] == "missing"
    assert reward_item(past, "a1.r.lost")["state"] == "missing"
    assert past["rewards"]["totals"]["passive_points"]["missing"] == 1

    same_act = cp.compute(make_catalog(), [story_done, not_done], {"current_act": 1})
    assert state(same_act, "a1.side.lost") == "available"
    assert "not_completed" in same_act["objectives"]["a1.side.lost"]["reasons"]

    prereq_unknown = cp.compute(make_catalog(), [not_done], {"current_act": 2})
    assert state(prereq_unknown, "a1.side.lost") == "unknown"

    absence = cp.compute(make_catalog(), [story_done], {"current_act": 2})
    assert state(absence, "a1.side.lost") == "available"


def test_done_objective_with_reward_not_claimed_past_act_is_missing():
    evidence = [ev("victory", "a1.boss.geonor"),
                ev("reward_not_claimed", reward_id="a1.r.geonor")]
    past = cp.compute(make_catalog(), evidence, {"current_act": 2})
    prog = past["objectives"]["a1.boss.geonor"]
    assert prog["state"] == "confirmed_missing"
    assert "objective_done" in prog["reasons"]
    assert state(past, "a2.q.story") == "available"   # the boss itself is done
    assert state(cp.compute(make_catalog(), evidence, {"current_act": 1}),
                 "a1.boss.geonor") == "reward_pending"


def test_known_unmet_prerequisite_locks():
    result = cp.compute(make_catalog(), [ev("not_completed", "a1.q.story")], {"current_act": 1})
    assert state(result, "a1.boss.geonor") == "locked"
    assert result["objectives"]["a1.boss.geonor"]["reasons"] == ["prerequisite_not_done"]


def test_prerequisites_done_make_available():
    result = cp.compute(make_catalog(), [ev("completed", "a1.q.story")], {"current_act": 1})
    assert state(result, "a1.boss.geonor") == "available"


def test_prerequisite_cycle_does_not_crash():
    catalog = make_catalog()
    catalog["objectives"].append(_objective("x.a", 1, prereqs=["x.b"]))
    catalog["objectives"].append(_objective("x.b", 1, prereqs=["x.a"]))
    result = cp.compute(catalog, [], {"current_act": 1})
    assert {state(result, "x.a"), state(result, "x.b")} <= {"unknown"}


# ---------------------------------------------------------------- ids, catalog versions


def test_unknown_ids_are_reported_and_not_counted():
    evidence = [ev("victory", "a9.boss.nobody"), ev("reward_claimed", reward_id="a9.r.ghost"),
                ev("choice_made", value="a9.r.ghost2")]
    result = cp.compute(make_catalog(), evidence, {})
    assert result["unknown_ids"] == ["a9.boss.nobody", "a9.r.ghost", "a9.r.ghost2"]
    assert all(not p["evidence_ids"] for p in result["objectives"].values())


def test_id_map_chain_maps_old_evidence_ids():
    evidence = [ev("completed", "a1.side.lost_v0")]
    result = cp.compute(make_catalog(), evidence, {})
    assert result["unknown_ids"] == []
    assert state(result, "a1.side.lost") == "reward_pending"


# ---------------------------------------------------------------- position, acts, coverage


def test_current_position_from_newest_area_and_player_override():
    evidence = [ev("area_seen", area_id="G2_1", at="2026-12-01T10:00:00", source="log"),
                ev("area_seen", area_id="G1_town", at="2026-12-02T10:00:00", source="log")]
    current = cp.compute(make_catalog(), evidence, {})["current"]
    assert current["area_id"] == "G1_town" and current["act"] == 1
    assert current["area_name"] == "Clearfell Encampment"
    assert current["furthest_act"] == 2 and current["progress_act"] == 2
    player = cp.compute(make_catalog(), evidence, {"current_act": 1})["current"]
    assert player["act"] == 1 and player["progress_act"] == 1 and player["source"] == "player"


def test_percent_only_when_mandatory_coverage_complete():
    evidence = [ev("completed", "a1.q.story")]
    result = cp.compute(make_catalog(), evidence, {"current_act": 1})
    act1, act2 = result["acts"]
    assert act1["denominator"] == {"mode": "percent", "done": 1, "total": 2, "percent": 50.0}
    assert act1["mandatory"] == {"known": 2, "done": 1}
    assert act1["counts"]["completed"] == 1 and set(act1["counts"]) == set(STATES)
    assert act2["denominator"]["mode"] == "counts"
    assert act2["denominator"]["note"] == "catalog incomplete"
    overall = result["coverage"]
    assert overall["complete"] is False and overall["denominator"]["mode"] == "counts"
    assert {"act": 2, "category": "story_quest", "status": "partial"} in overall["gaps"]

    catalog = make_catalog()
    catalog["coverage"]["2"] = {"story_quest": "complete"}
    full = cp.compute(catalog, evidence, {"current_act": 1})["coverage"]
    assert full["denominator"] == {"mode": "percent", "done": 1, "total": 3, "percent": 33.3}


# ---------------------------------------------------------------- recommendations


def _scenario():
    return [ev("completed", "a1.q.story"),
            ev("not_completed", "a1.side.lost"),                 # confirmed missing in act 2
            ev("victory", "a1.boss.geonor"),                     # reward pending
            ev("completed", "a1.side.help_a"), ev("reward_claimed", "a1.side.help_a"),
            ev("victory", "a2.side.spirit"), ev("not_completed", "a2.side.spirit")]  # verify


def test_recommendation_order_and_check_reward_is_separate_from_missing():
    result = cp.compute(make_catalog(), _scenario(), {"current_act": 2})
    recs = result["recommendations"]
    kinds = [r["kind"] for r in recs]
    assert kinds == sorted(kinds, key=RECOMMENDATION_KINDS.index)
    by_id = {r["objective_id"]: r for r in recs}
    assert by_id["a1.side.lost"]["kind"] == "missing_reward"
    assert by_id["a1.boss.geonor"]["kind"] == "claim_reward"
    assert by_id["a2.side.spirit"]["kind"] == "verify"
    assert by_id["a2.q.story"]["kind"] == "blocker"
    assert by_id["a2.conq.fort"]["kind"] == "troop_unlock"
    ring = by_id["a1.side.ring"]
    assert ring["kind"] == "check_reward"
    assert ring["reason_code"] == "unknown_permanent_reward_past_act"
    assert "not a confirmed gap" in ring["reason"]
    assert result["objectives"]["a1.side.ring"]["state"] != "confirmed_missing"
    assert "a1.side.help_b" not in by_id and "a1.side.after_b" not in by_id   # excluded / by choice
    assert "a1.side.help_a" not in by_id                                       # done
    assert [r["priority"] for r in recs] == list(range(1, len(recs) + 1))
    lost = by_id["a1.side.lost"]
    assert lost["destination"] == {"area_id": "G1_5", "area_name": "Grelwood",
                                   "location": "near a1.side.lost"}
    assert lost["rewards"][0]["id"] == "a1.r.lost" and lost["act"] == 1


def test_recommendations_within_kind_earlier_act_then_larger_reward():
    catalog = make_catalog()
    catalog["objectives"] += [
        _objective("a1.side.small", 1, rewards=[_reward("a1.r.small", amount=1)]),
        _objective("a1.side.big", 1, rewards=[_reward("a1.r.big", amount=5)]),
        _objective("a2.side.huge", 2, rewards=[_reward("a2.r.huge", amount=50)]),
    ]
    evidence = [ev("completed", oid) for oid in ("a1.side.small", "a1.side.big", "a2.side.huge")]
    recs = cp.recommend(cp.compute(catalog, evidence, {"current_act": 2}), catalog, limit=50)
    claims = [r["objective_id"] for r in recs if r["kind"] == "claim_reward"]
    assert claims == ["a1.side.big", "a1.side.small", "a2.side.huge"]


def test_blocker_includes_earlier_mandatory_that_blocks_later_content():
    result = cp.compute(make_catalog(), [ev("completed", "a1.q.story")], {"current_act": 2})
    by_id = {r["objective_id"]: r for r in cp.recommend(result, make_catalog(), limit=50)}
    assert by_id["a1.boss.geonor"]["kind"] == "blocker"
    assert by_id["a1.boss.geonor"]["reason_code"] == "mandatory_blocks_later"
    assert by_id["a2.q.story"]["prerequisites_open"] == ["a1.boss.geonor"]


def test_recommend_limit():
    result = cp.compute(make_catalog(), _scenario(), {"current_act": 2})
    assert len(cp.recommend(result, make_catalog(), limit=2)) == 2
    assert cp.recommend(result, make_catalog(), limit=0) == []
    assert len(result["recommendations"]) <= cp.DEFAULT_LIMIT


def test_compute_is_pure_and_deterministic():
    catalog, evidence = make_catalog(), _scenario()
    snapshot = copy.deepcopy((catalog, evidence))
    first = cp.compute(catalog, evidence, {"current_act": 2})
    shuffled = evidence[:]
    random.Random(4).shuffle(shuffled)
    assert cp.compute(catalog, shuffled, {"current_act": 2}) == first
    assert (catalog, evidence) == snapshot


def test_revoked_evidence_is_ignored():
    evidence = [ev("victory", "a1.boss.geonor", revoked_at="2026-12-02T00:00:00+00:00")]
    assert state(cp.compute(make_catalog(), evidence, {}), "a1.boss.geonor") == "unknown"


# ---------------------------------------------------------------- storage


@pytest.fixture
def scope(conn):
    campaign_db.ensure(conn)
    with conn:
        cur = conn.execute("INSERT INTO campaign_scopes(character, league, created_at, updated_at)"
                           " VALUES('xarc', 'Standard', 'now', 'now')")
    return cur.lastrowid


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_record_stores_action_and_evidence(conn, scope):
    out = cp.record(conn, scope, [
        {"objective_id": "a1.boss.geonor", "kind": "victory", "observed_at": "2026-12-01T10:00:00",
         "detail": {"hash": "abc"}, "tz_certain": True},
        {"reward_id": "a1.r.geonor", "kind": "reward_claimed", "confidence": "medium"},
    ], source="screenshot", summary="boss screenshot")
    assert len(out["evidence_ids"]) == 2 and out["evidence_ids"][0].startswith("e:")
    stored = cp.stored_evidence(conn, scope)
    assert [e["id"] for e in stored] == out["evidence_ids"]
    assert stored[0]["detail"] == {"hash": "abc"} and stored[0]["tz_certain"] is True
    assert stored[0]["is_correction"] is False and stored[0]["action_id"] == out["action_id"]
    assert stored[1]["confidence"] == "medium" and stored[1]["detail"] is None
    assert state(cp.compute(make_catalog(), stored, {}), "a1.boss.geonor") == "reward_claimed"
    actions = cp.list_actions(conn, scope)
    assert actions == [{"id": out["action_id"], "kind": "record", "summary": "boss screenshot",
                        "created_at": actions[0]["created_at"], "undone_at": None, "evidence": 2}]


@pytest.mark.parametrize("bad, message", [
    ({"objective_id": "x", "kind": "won"}, "kind"),
    ({"objective_id": "x", "kind": "victory", "confidence": "sure"}, "confidence"),
    ({"objective_id": "x", "kind": "victory", "colour": "red"}, "unknown fields"),
    ({"kind": "victory"}, "objective_id, reward_id or area_id"),
    ({"objective_id": "x", "kind": "victory", "detail": "text"}, "detail"),
    ({"objective_id": 5, "kind": "victory"}, "objective_id must be a string"),
    ("victory", "expected a dict"),
])
def test_record_is_atomic_on_invalid_observation(conn, scope, bad, message):
    good = {"objective_id": "a1.q.story", "kind": "completed"}
    with pytest.raises(ValueError, match=message):
        cp.record(conn, scope, [good, bad], source="manual")
    assert _count(conn, "campaign_actions") == 0
    assert _count(conn, "campaign_evidence") == 0


def test_record_rejects_bad_arguments(conn, scope):
    obs = [{"objective_id": "a1.q.story", "kind": "completed"}]
    with pytest.raises(ValueError, match="source"):
        cp.record(conn, scope, obs, source="log")
    with pytest.raises(ValueError, match="correction"):
        cp.record(conn, scope, [dict(obs[0], is_correction=True)], source="screenshot")
    with pytest.raises(ValueError, match="does not exist"):
        cp.record(conn, scope + 99, obs, source="manual")
    with pytest.raises(ValueError, match="nothing to record"):
        cp.record(conn, scope, [], source="manual")
    assert _count(conn, "campaign_actions") == 0


def test_record_empty_observations_with_payload(conn, scope):
    out = cp.record(conn, scope, [], source="manual", kind="assign_session",
                    summary="assign 2 sessions", payload={"previous": {"7": None}})
    assert out["evidence_ids"] == []
    row = conn.execute("SELECT kind, payload FROM campaign_actions WHERE id=?",
                       (out["action_id"],)).fetchone()
    assert row["kind"] == "assign_session"
    assert cp.db.unpack(row["payload"]) == {"previous": {"7": None}}
    assert cp.list_actions(conn, scope)[0]["evidence"] == 0


def test_undo_revokes_and_calls_handler_in_same_transaction(conn, scope):
    first = cp.record(conn, scope, [{"objective_id": "a1.q.story", "kind": "completed"}],
                      source="manual")
    second = cp.record(conn, scope, [], source="manual", kind="assign_session",
                       payload={"previous": {"3": None}})
    calls = []

    def handler(c, payload):
        calls.append((c.in_transaction, payload))

    out = cp.undo(conn, scope, handlers={"assign_session": handler})
    assert out == {"action_id": second["action_id"], "kind": "assign_session", "revoked": 0,
                   "summary": None}
    assert calls == [(True, {"previous": {"3": None}})]
    out = cp.undo(conn, scope)
    assert out["action_id"] == first["action_id"] and out["revoked"] == 1
    assert cp.stored_evidence(conn, scope) == []
    revoked = cp.stored_evidence(conn, scope, include_revoked=True)
    assert len(revoked) == 1 and revoked[0]["revoked_at"]
    assert state(cp.compute(make_catalog(), revoked, {}), "a1.q.story") == "unknown"
    with pytest.raises(ValueError, match="already undone"):
        cp.undo(conn, scope, first["action_id"])
    with pytest.raises(ValueError, match="nothing to undo"):
        cp.undo(conn, scope)
    with pytest.raises(ValueError, match="does not exist"):
        cp.undo(conn, scope, 999)


def test_undo_rolls_back_when_handler_fails(conn, scope):
    out = cp.record(conn, scope, [{"objective_id": "a1.q.story", "kind": "completed"}],
                    source="manual", kind="assign_session", payload={"x": 1})

    def broken(c, payload):
        raise RuntimeError("handler failed")

    with pytest.raises(RuntimeError):
        cp.undo(conn, scope, handlers={"assign_session": broken})
    row = conn.execute("SELECT undone_at FROM campaign_actions WHERE id=?",
                       (out["action_id"],)).fetchone()
    assert row["undone_at"] is None
    assert len(cp.stored_evidence(conn, scope)) == 1


def test_list_actions_newest_first_with_limit(conn, scope):
    for n in range(3):
        cp.record(conn, scope, [{"area_id": f"G1_{n}", "kind": "area_seen"}], source="manual",
                  summary=f"s{n}")
    cp.undo(conn, scope)
    actions = cp.list_actions(conn, scope, limit=2)
    assert [a["summary"] for a in actions] == ["s2", "s1"]
    assert actions[0]["undone_at"] and actions[1]["undone_at"] is None


# ---------------------------------------------------------------- review fixes


def _troop_catalog():
    catalog = make_catalog()
    catalog["objectives"] += [
        _objective("a2.side.vows", 2, rewards=[_reward("a2.r.charm", "charm_slot", 1),
                                               _reward("a2.r.vows_troops", "troop_unlock", None)]),
        _objective("a2.side.charm_only", 2, rewards=[_reward("a2.r.charm2", "charm_slot", 1)]),
        _objective("a2.conq.plain", 2, "conquerors_mission"),
    ]
    return catalog


def test_troop_unlocked_claims_only_troop_rewards():
    result = cp.compute(_troop_catalog(), [ev("troop_unlocked", "a2.side.vows")], {})
    assert reward_item(result, "a2.r.vows_troops")["state"] == "claimed"
    assert reward_item(result, "a2.r.charm")["state"] == "pending"
    assert state(result, "a2.side.vows") == "reward_pending"


def test_troop_unlocked_without_troop_reward_does_not_complete():
    result = cp.compute(_troop_catalog(), [ev("troop_unlocked", "a2.side.charm_only")], {})
    prog = result["objectives"]["a2.side.charm_only"]
    assert prog["state"] == "unknown"
    assert "troop_unlocked_not_troop_objective" in prog["reasons"]
    assert reward_item(result, "a2.r.charm2")["state"] == "unknown"
    mission = cp.compute(_troop_catalog(), [ev("troop_unlocked", "a2.conq.plain")], {})
    assert state(mission, "a2.conq.plain") == "completed"


def test_troop_unlocked_naming_a_non_troop_reward_is_ignored():
    evidence = [ev("victory", "a2.side.vows"),
                ev("troop_unlocked", "a2.side.vows", reward_id="a2.r.charm")]
    result = cp.compute(_troop_catalog(), evidence, {})
    prog = result["objectives"]["a2.side.vows"]
    assert reward_item(result, "a2.r.charm")["state"] == "pending"
    assert reward_item(result, "a2.r.vows_troops")["state"] == "pending"
    assert "troop_unlocked_non_troop_reward" in prog["reasons"]
    assert prog["state"] == "reward_pending"


def test_unchosen_reward_group_reports_one_member_and_alternatives():
    result = cp.compute(make_catalog(), [ev("completed", "a1.side.ring")], {})
    fire, cold = reward_item(result, "a1.r.fire"), reward_item(result, "a1.r.cold")
    assert fire["state"] == "pending" and fire["alternative_of"] == "ring"
    assert cold["state"] == cp.ALTERNATIVE and cold["alternative_of"] == "ring"
    assert cold["member_state"] == "pending"
    assert result["rewards"]["totals"]["resistance"]["pending"] == 1


def test_unchosen_objective_group_missing_once():
    evidence = [ev("not_completed", "a1.side.help_a"), ev("not_completed", "a1.side.help_b")]
    result = cp.compute(make_catalog(), evidence, {"current_act": 2})
    assert state(result, "a1.side.help_a") == "confirmed_missing"
    assert state(result, "a1.side.help_b") == "confirmed_missing"
    missing = [it["reward_id"] for it in result["rewards"]["items"] if it["state"] == "missing"]
    assert "a1.r.help_a" in missing and "a1.r.help_b" not in missing
    assert reward_item(result, "a1.r.help_b")["state"] == cp.ALTERNATIVE
    assert result["rewards"]["totals"]["spirit"]["missing"] == 1


def test_chosen_group_has_no_alternatives():
    evidence = [ev("completed", "a1.side.ring"), ev("choice_made", value="a1.r.cold")]
    result = cp.compute(make_catalog(), evidence, {})
    for rid in ("a1.r.fire", "a1.r.cold"):
        assert "alternative_of" not in reward_item(result, rid)
    assert reward_item(result, "a1.r.fire")["state"] == "not_applicable"


def test_current_position_compares_aware_times_in_utc():
    log = ev("area_seen", area_id="G2_1", source="log", id="log:9",
             at="2026-12-01T15:00:00+07:00", tz_certain=False)       # 08:00 UTC
    manual = ev("area_seen", area_id="G1_town", source="manual",
                at="2026-12-01T09:00:00+00:00")                       # 09:00 UTC, newer
    current = cp.compute(make_catalog(), [manual, log], {})["current"]
    assert current["area_id"] == "G1_town"
    earlier = dict(manual, observed_at="2026-12-01T07:30:00+00:00")
    assert cp.compute(make_catalog(), [earlier, log], {})["current"]["area_id"] == "G2_1"
    naive = ev("area_seen", area_id="G1_5", at="2026-12-01T23:00:00")
    assert cp.compute(make_catalog(), [naive], {})["current"]["area_id"] == "G1_5"
