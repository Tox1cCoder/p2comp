"""Battle Optimizer service: tables, army records, preparations and recommendations on a temporary DB."""

import json
from pathlib import Path

import pytest

from poe2c import army, battlefield, battlefield_db, campaign, campaign_db, db, formation

OBS = json.loads((Path(__file__).resolve().parent.parent / "docs" / "battlefield-observations.json")
                 .read_text(encoding="utf-8"))
FOREST = "a1.conquerors.forest_outpost"


def scope(conn, name="Hero", league="Test League"):
    return campaign.set_scope(conn, name, league)["id"]


def card(sid, compartment, power, locked=False, **kw):
    return {"stack_id": sid, "compartment": compartment, "custom_name": f"Card {sid}", "stack_power": power,
            "power_source": "tooltip", "locked": locked, **kw}


def required_case(conn, lock=("A",), keep_c=False, reserve_complete=True, sid=None):
    """2 slots, A=50 and B=40 in Your Army, C=70 and D=65 in Reserve; everything confirmed."""
    sid = sid or scope(conn)
    stacks = [card("A", "army", 50, "A" in lock), card("B", "army", 40, "B" in lock),
              card("C", "reserve", 70, keep_c), card("D", "reserve", 65)]
    a = army.save_army(conn, sid, {"stacks": stacks, "reserve_complete": reserve_complete, "capacity": 2})
    return sid, a


def conditions(roster, **kw):
    base = {"objective_id": FOREST, "required_power": 120, "enemy_power": 150, "supplies_required": 10,
            "supplies_available": 20, "requires_siege": False, "field_empty": True, "roster_id": roster}
    return {**base, **kw}


def plan_ids(res, key):
    return [c["stack_id"] for c in res["plan"][key]]


def codes(items):
    return [n["code"] for n in items]


# ---------------------------------------------------------------- tables


def test_ensure_is_idempotent_and_keeps_other_data(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    campaign_db.ensure(conn)  # a database from before the Battle Optimizer
    with conn:
        db.set_meta(conn, "character_name", "Hero")
        conn.execute("INSERT INTO campaign_scopes(profile, character, league, patch, created_at, updated_at) "
                     "VALUES('default','Hero','L','1.0','t','t')")
    user_version = conn.execute("PRAGMA user_version").fetchone()[0]
    before = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    battlefield_db.ensure(conn)
    battlefield_db.ensure(conn)
    conn.close()
    conn = db.connect(path)
    battlefield_db.ensure(conn)
    after = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert after - before == {"army_rosters", "army_revisions", "army_stacks", "battle_preps", "battle_recommendations"}
    assert db.get_meta(conn, "battlefield_schema_version") == str(battlefield_db.VERSION)
    assert db.get_meta(conn, campaign_db.META_KEY) == str(campaign_db.VERSION)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == user_version
    assert db.get_meta(conn, "character_name") == "Hero"
    assert conn.execute("SELECT count(*) FROM campaign_scopes").fetchone()[0] == 1
    conn.close()


def test_newer_schema_is_never_downgraded(conn):
    with conn:
        db.set_meta(conn, battlefield_db.META_KEY, "99")
    battlefield_db.ensure(conn)
    assert db.get_meta(conn, battlefield_db.META_KEY) == "99"


# ---------------------------------------------------------------- army records


def test_army_is_kept_per_character_and_league(conn):
    s1, s2, s3 = scope(conn, "Hero", "L1"), scope(conn, "Hero", "L2"), scope(conn, "Other", "L1")
    army.save_army(conn, s1, {"stacks": [card("x", "army", 10)]})
    army.save_army(conn, s2, {"stacks": [card("y", "reserve", 20), card("z", "reserve", 5)]})
    assert [s["stack_id"] for s in army.get_army(conn, s1)["stacks"]] == ["x"]
    assert [s["stack_id"] for s in army.get_army(conn, s2)["stacks"]] == ["y", "z"]
    assert army.get_army(conn, s3)["roster"] is None
    by_name = army.get_army(conn, None, character_name="Hero", league="L2")
    assert by_name["scope"]["league"] == "L2" and by_name["totals"]["reserve"]["power_known"] == 25


def test_revisions_keep_card_ids_and_detect_conflicts(conn):
    sid = scope(conn)
    first = army.save_army(conn, sid, {"stacks": [
        {"compartment": "army", "troop_key": "azak_shaman", "quantity": 19, "unit_power": 7, "power_source": "catalog"},
        {"compartment": "army", "troop_key": "azak_shaman", "quantity": 4, "unit_power": 7, "power_source": "catalog"},
    ]})
    ids = [s["stack_id"] for s in first["stacks"]]
    assert len(set(ids)) == 2  # two cards of the same type stay apart
    assert [s["power"] for s in first["stacks"]] == [133, 28] and not any(s["verified"] for s in first["stacks"])
    roster = first["roster"]
    edited = [{**s, "quantity": s["quantity"] - 3} for s in first["stacks"]]
    second = army.save_army(conn, sid, {"roster_id": roster["id"], "base_revision": 1, "stacks": edited})
    assert second["revision"]["revision"] == 2 and [s["stack_id"] for s in second["stacks"]] == ids
    assert [s["power"] for s in second["stacks"]] == [112, 7]
    with pytest.raises(army.RevisionConflict):
        army.save_army(conn, sid, {"roster_id": roster["id"], "base_revision": 1, "stacks": edited})
    old = army.get_army(conn, None, roster["id"], 1)
    assert [s["quantity"] for s in old["stacks"]] == [19, 4]


def test_changed_quantity_drops_an_old_tooltip_total(conn):
    sid = scope(conn)
    a = army.save_army(conn, sid, {"stacks": [
        {"stack_id": "t", "compartment": "army", "custom_name": "Unknown", "quantity": 10, "stack_power": 80,
         "power_source": "tooltip"},
        {"stack_id": "u", "compartment": "army", "troop_key": "hedge_knight", "quantity": 5, "unit_power": 8,
         "stack_power": 40, "power_source": "tooltip"}]})
    rows = [{**s, "quantity": 6} for s in a["stacks"]]
    b = army.save_army(conn, sid, {"roster_id": a["roster"]["id"], "base_revision": 1, "stacks": rows})
    by_id = {s["stack_id"]: s for s in b["stacks"]}
    assert by_id["t"]["power"] is None  # no unit Power to recompute from: unknown, not 80
    assert by_id["u"]["power"] == 48 and by_id["u"]["computed"]
    assert {n["stack_id"] for n in b["notices"]} == {"t", "u"}


@pytest.mark.parametrize("bad, message", [
    ({"compartment": "army", "troop_key": "no_such_troop", "quantity": 1}, "unknown troop type"),
    ({"compartment": "army", "quantity": 1}, "choose a troop type"),
    ({"compartment": "field", "custom_name": "x"}, "army or reserve"),
    ({"compartment": "army", "custom_name": "x", "quantity": 0}, "at least 1"),
    ({"compartment": "army", "custom_name": "x", "quantity": 2.5}, "whole number"),
    ({"compartment": "army", "custom_name": "x", "unit_power": -1}, "at least 0"),
])
def test_bad_cards_are_rejected(conn, bad, message):
    with pytest.raises(army.ArmyError, match=message):
        army.save_army(conn, scope(conn), {"stacks": [bad]})


def test_tooltip_d_checks_quantity_times_unit_power(conn):
    tip = OBS["tooltip"]
    assert tip["quantity"] * tip["unit_power"] == tip["stack_power"] == 133
    sid = scope(conn)
    ok = army.save_army(conn, sid, {"stacks": [{"compartment": "army", "troop_key": "azak_shaman", "quantity": 19,
                                                "unit_power": 7, "stack_power": 133, "power_source": "tooltip"}]})
    assert ok["warnings"] == [] and ok["stacks"][0]["verified"]
    bad = army.save_army(conn, sid, {"roster_id": ok["roster"]["id"], "base_revision": 1, "stacks": [
        {**ok["stacks"][0], "stack_power": 138}]})
    assert [w["code"] for w in bad["warnings"]] == ["power_mismatch"]
    assert bad["warnings"][0]["expected"] == 133 and bad["warnings"][0]["entered"] == 138
    assert not bad["stacks"][0]["verified"]


def _roster_c(conn, sid):
    c = OBS["roster"]
    stacks = []
    for compartment, rows, prefix in (("army", c["army"], "I"), ("reserve", c["reserve"], "R")):
        for r, row in enumerate(rows, 1):
            for k, qty in enumerate(row, 1):
                if qty is not None:  # null = no visible card
                    stacks.append({"compartment": compartment, "custom_name": f"C {prefix}{r}-{k}", "quantity": qty})
    return army.save_army(conn, sid, {"stacks": stacks, "army_power_shown": c["army_power"],
                                      "reserve_complete": c["reserve_complete"], "label": "C"})


def test_observation_c_is_one_record_with_separate_compartments(conn):
    sid = scope(conn)
    c = _roster_c(conn, sid)
    t = c["totals"]
    assert (t["army"]["cards"], t["army"]["quantity"]) == (8, 145)
    assert (t["reserve"]["cards"], t["reserve"]["quantity"]) == (15, 235)
    assert t["army"]["quantity"] + t["reserve"]["quantity"] == 380
    assert c["revision"]["army_power_shown"] == 1262  # the Your Army Power, not Reserve
    assert c["revision"]["reserve_complete"] is None and "reserve_complete" in c["missing"]
    assert t["army"]["power_unknown_cards"] == 8


def test_tooltip_d_is_only_suggested_for_c(conn):
    sid = scope(conn)
    c = _roster_c(conn, sid)
    tip = OBS["tooltip"]
    res = army.match_tooltip(c, {"name": tip["name"], "quantity": tip["quantity"], "unit_power": tip["unit_power"],
                                 "stack_power": tip["stack_power"]}, battlefield.troop_index("1.0"))
    assert res["troop_key"] == "azak_shaman" and res["check"] == {"expected": 133, "entered": 133, "ok": True}
    assert [(m["compartment"], m["position"]) for m in res["matches"]] == [("army", 1)]  # C.army[0][0]
    bad = army.match_tooltip(c, {"name": tip["name"], "quantity": 19, "unit_power": 7, "stack_power": 138},
                             battlefield.troop_index("1.0"))
    assert bad["check"]["ok"] is False
    assert army.get_army(conn, sid)["revision"]["revision"] == 1  # nothing linked or saved


def test_observations_a_and_b_are_independent_preparations(conn):
    sid = scope(conn)
    preps = {}
    for obs in OBS["battlefields"]:
        tray = [q for row in obs["tray"] for q in row]
        preps[obs["id"]] = battlefield.save_prep(conn, sid, {
            "objective_id": FOREST, "tray": tray, "tray_power": obs["tray_power"],
            "deployed_power": obs["deployed_power"], "enemy_power": obs["enemy_power"], "field_empty": True})
    a, b = preps["A"], preps["B"]
    assert a["id"] != b["id"] and a["revision"] == b["revision"] == 1
    assert (sum(a["tray"]), a["tray_power"], a["deployed_power"], a["enemy_power"]) == (91, 578, 0, 719)
    assert (sum(b["tray"]), b["tray_power"], b["deployed_power"], b["enemy_power"]) == (125, 789, 0, 532)
    assert a["tray"][3] == 2  # the label kept although its portrait is covered
    assert a["required_power"] is None  # enemy Power is never copied into the threshold


def test_c_is_not_matched_to_a_or_b(conn):
    sid = scope(conn)
    c = _roster_c(conn, sid)
    for obs in OBS["battlefields"]:
        prep = battlefield.save_prep(conn, sid, {
            "objective_id": FOREST, "tray": [q for row in obs["tray"] for q in row], "tray_power": obs["tray_power"],
            "field_empty": True, "required_power": 100, "roster_id": c["roster"]["id"]})
        res = battlefield.recommend(conn, prep["id"])
        assert res["status"] != "ready"
        mismatch = next(n for n in res["needs"] if n["code"] == "tray_mismatch")
        assert mismatch["army_quantity"] == 145 and mismatch["tray_quantity"] == sum(sum(r) for r in obs["tray"])


# ---------------------------------------------------------------- recommendations


def test_required_case_is_ready_with_one_swap(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "ready" and res["needs"] == [] and res["blockers"] == []
    assert plan_ids(res, "bring_in") == ["C"] and plan_ids(res, "send_back") == ["B"] and plan_ids(res, "keep") == ["A"]
    assert (res["power_before"], res["plan"]["power_after"], res["plan"]["shortfall"]) == (90, 120, 0)
    assert res["plan"]["reserve_after"]["stacks"] == ["B", "D"]
    assert res["plan"]["vs_enemy"] == -30  # eligible although below the enemy Power
    assert res["required_power"] == 120 and res["enemy_power"] == 150
    assert res["plan"]["keep"][0]["reason"] == "locked"
    assert res["basis"] == {"prep_id": prep["id"], "prep_revision": 1, "roster_id": a["roster"]["id"],
                            "roster_revision": 1, "catalog": battlefield.load_catalog("1.0")["battlefield_version"]}


def test_lower_threshold_keeps_the_army(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"], required_power=90))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "ready" and res["plan"]["changes"] == 0 and plan_ids(res, "bring_in") == []


@pytest.mark.parametrize("lock, keep_c", [(("A", "B"), False), (("A",), True)])
def test_no_plan_in_a_complete_inventory_is_blocked(conn, lock, keep_c):
    sid, a = required_case(conn, lock, keep_c)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "blocked" and codes(res["blockers"]) == ["no_plan"] and res["plan"] is None
    assert res["search"]["complete"]


def test_unknown_other_cards_prevent_ruling_out(conn):
    sid, a = required_case(conn, keep_c=True, reserve_complete=None)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "draft" and res["blockers"] == [] and "reserve_incomplete" in codes(res["needs"])
    locked_full, b = required_case(conn, lock=("A", "B"), reserve_complete=None,
                                   sid=scope(conn, "Other", "Test League"))
    prep2 = battlefield.save_prep(conn, locked_full, conditions(b["roster"]["id"]))
    res2 = battlefield.recommend(conn, prep2["id"])
    assert res2["status"] == "blocked"  # both slots locked: no other Reserve card could be fielded


@pytest.mark.parametrize("change, need", [
    ({"required_power": None}, "required_power"),
    ({"requires_siege": None}, "requires_siege"),
    ({"requires_siege": True}, "siege_ready"),
    ({"supplies_available": None}, "supplies"),
    ({"field_empty": None}, "field_empty"),
    ({"field_empty": False, "deployed_power": 30}, "field_not_empty"),
    ({"deployed_power": 30}, "field_conflict"),
    ({"roster_id": None}, "roster_link"),
    ({"tray_power": 95}, "tray_power_mismatch"),
    ({"tray": [3, 4, 5]}, "tray_mismatch"),
])
def test_missing_or_conflicting_evidence_gives_a_draft(conn, change, need):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"], **change))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "draft" and need in codes(res["needs"])
    if need == "required_power":
        assert res["plan"] is None and res["search"] is None


@pytest.mark.parametrize("change, blocker", [
    ({"supplies_available": 5}, "supplies_short"),
    ({"requires_siege": True, "siege_ready": False}, "siege_missing"),
])
def test_proven_obstacles_block(conn, change, blocker):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"], **change))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "blocked" and blocker in codes(res["blockers"])
    assert res["plan"] is not None  # the swap is still shown, the battle is blocked for another reason


def test_catalog_power_is_not_verified(conn):
    sid = scope(conn)
    a = army.save_army(conn, sid, {"capacity": 1, "reserve_complete": True, "stacks": [
        {"stack_id": "k", "compartment": "army", "troop_key": "hedge_knight", "quantity": 20, "unit_power": 8,
         "power_source": "catalog"}]})
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"], required_power=150))
    res = battlefield.recommend(conn, prep["id"])
    assert res["status"] == "draft" and res["plan"]["power_after"] == 160
    assert next(n for n in res["needs"] if n["code"] == "confirm_power")["stack_ids"] == ["k"]


def test_unknown_capacity_is_assumed_and_reported(conn):
    sid = scope(conn)
    a = army.save_army(conn, sid, {"reserve_complete": True, "stacks": [card("A", "army", 50), card("C", "reserve", 70)]})
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"], required_power=60))
    res = battlefield.recommend(conn, prep["id"])
    assert res["capacity"] == 1 and {"code": "capacity", "assumed": 1} in res["needs"]
    assert plan_ids(res, "bring_in") == ["C"]


def test_army_of_another_scope_is_refused(conn):
    sid, a = required_case(conn)
    other = scope(conn, "Other", "Elsewhere")
    b = army.save_army(conn, other, {"stacks": [card("Z", "army", 500)]})
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    res = battlefield.recommend(conn, prep["id"], b["roster"]["id"])
    assert res["status"] == "draft" and codes(res["needs"]) == ["roster_scope"] and res["plan"] is None
    with pytest.raises(battlefield.BattlefieldError):
        battlefield.save_prep(conn, sid, conditions(b["roster"]["id"]))


def test_search_stopped_before_a_candidate_claims_nothing(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    res = battlefield.recommend(conn, prep["id"], limits=formation.Limits(max_states=1))
    assert res["status"] == "draft" and res["blockers"] == []
    assert "search_incomplete" in codes(res["needs"]) and res["search"]["complete"] is False


def test_recommend_never_changes_the_army_and_old_results_go_stale(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    before = conn.execute("SELECT * FROM army_stacks ORDER BY id").fetchall()
    saved = battlefield.recommend(conn, prep["id"], save=True)
    assert [tuple(r) for r in conn.execute("SELECT * FROM army_stacks ORDER BY id")] == [tuple(r) for r in before]
    assert battlefield.last_recommendation(conn, prep["id"])["stale"] is False
    army.save_army(conn, sid, {"roster_id": a["roster"]["id"], "base_revision": 1, "stacks": a["stacks"],
                               "reserve_complete": True, "capacity": 2})
    stale = battlefield.last_recommendation(conn, prep["id"])
    assert stale["stale"] and stale["stale_reasons"] == ["army_changed"] and stale["id"] == saved["id"]
    p2 = battlefield.save_prep(conn, sid, {**conditions(a["roster"]["id"]), "prep_id": prep["id"], "base_revision": 1})
    assert p2["revision"] == 2
    assert battlefield.last_recommendation(conn, prep["id"])["stale_reasons"] == ["conditions_changed", "army_changed"]
    with pytest.raises(army.RevisionConflict):
        battlefield.save_prep(conn, sid, {**conditions(a["roster"]["id"]), "prep_id": prep["id"], "base_revision": 1})


def test_custom_battle_and_blood_basin(conn):
    sid, a = required_case(conn)
    evidence = conn.execute("SELECT count(*) FROM campaign_evidence").fetchone()[0]
    custom = battlefield.save_prep(conn, sid, {"custom_name": "Act 6 skirmish", "act": 6, "required_power": 80,
                                               "roster_id": a["roster"]["id"]})
    assert custom["objective_id"] is None and custom["act"] == 6
    res = battlefield.recommend(conn, custom["id"], save=True)
    assert res["plan"]["changes"] == 0
    view = battlefield.get_battlefield(conn, sid, custom_name="Act 6 skirmish")
    assert view["battle"] is None and view["preparation"]["id"] == custom["id"]
    assert conn.execute("SELECT count(*) FROM campaign_evidence").fetchone()[0] == evidence  # not in progress
    with pytest.raises(battlefield.BattlefieldError, match="without an army battle"):
        battlefield.save_prep(conn, sid, {"objective_id": "a1.conquerors.forged_in_blood"})
    with pytest.raises(battlefield.BattlefieldError, match="choose a battle"):
        battlefield.save_prep(conn, sid, {})


def test_get_battlefield_separates_reference_values(conn):
    sid, a = required_case(conn)
    view = battlefield.get_battlefield(conn, sid, FOREST)
    b = view["battle"]
    assert (b["name"], b["act"], b["catalog_supply"], b["catalog_power"]) == ("Forest Outpost", 1, 10, 42)
    assert b["enemies"][0] == {"troop_key": "ezomyte_soldier", "name": "Ezomyte Soldier", "count": 16, "unit_power": 4}
    assert view["preparation"] is None and view["recommendation"] is None
    prep = battlefield.save_prep(conn, sid, {"objective_id": FOREST})
    assert prep["required_power"] is None and prep["enemy_power"] is None  # DB values are never copied in
    with pytest.raises(LookupError):
        battlefield.get_battlefield(conn, sid, "a1.conquerors.forged_in_blood")


def test_recommendation_reopens_after_a_quick_quantity_edit(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    battlefield.recommend(conn, prep["id"], save=True)
    rows = [{**s, "stack_power": s["stack_power"] - 10} if s["stack_id"] == "C" else s for s in a["stacks"]]
    army.save_army(conn, sid, {"roster_id": a["roster"]["id"], "base_revision": 1, "stacks": rows,
                               "reserve_complete": True, "capacity": 2})
    res = battlefield.recommend(conn, prep["id"])
    # C fell to 60: A (locked) + D = 115 and A + C = 110, both below 120 in a complete inventory.
    assert res["status"] == "blocked" and codes(res["blockers"]) == ["no_plan"]
    assert res["blockers"][0]["best_power"] == 115 and res["basis"]["roster_revision"] == 2
