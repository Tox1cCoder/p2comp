"""The shipped battlefield catalog against the campaign catalog of the same patch."""

from collections import Counter

from poe2c import battlefield, campaign, campaign_data

BLOOD_BASIN = {"a1.conquerors.forged_in_blood", "a2.conquerors.what_lies_sealed", "a3.conquerors.blood_among_the_filth",
               "a4.conquerors.blood_behind_bars", "a5.conquerors.blood_beneath_the_tombs"}
# The table of docs/campaign-battlefield-plan.md (17/12/2026): id -> (catalog_supply, catalog_power).
PLAN = {
    "a1.conquerors.corrupted_hamlet": (35, 80), "a1.conquerors.crimson_cemetery": (40, 81),
    "a1.conquerors.forest_outpost": (10, 42), "a1.conquerors.ogham_prison": (75, 220),
    "a1.conquerors.threatened_village": (55, 114), "a2.conquerors.arid_reservoir": (200, 395),
    "a2.conquerors.bandit_caravan": (100, 157), "a2.conquerors.fortified_gate": (125, 261),
    "a2.conquerors.sacred_temple": (150, 306), "a2.conquerors.serpent_clan_stronghold": (125, 288),
    "a3.conquerors.azak_village": (275, 402), "a3.conquerors.foreboding_village": (375, 549),
    "a3.conquerors.imperilled_encampment": (225, 340), "a3.conquerors.menacing_ritual_site": (325, 412),
    "a4.conquerors.embattled_tribe": (375, 761), "a4.conquerors.kinfolk_bestiary": (375, 769),
    "a4.conquerors.lost_men_ritual_site": (375, 725), "a4.conquerors.raider_village": (475, 801),
    "a5.conquerors.enslavement_quarry": (500, 789), "a5.conquerors.garrisoned_estate": (600, 873),
    "a5.conquerors.heretical_temple": (650, 1231), "a5.conquerors.twilight_watchtower": (550, 932),
}


def test_catalog_loads_offline_and_validates():
    cat = battlefield.load_catalog("1.0")
    assert cat is not None and battlefield.validate_catalog(cat) == []
    assert cat["patch"] == "1.0" and cat["checked"] == "2026-12-17" and cat["battlefield_version"]
    poe2db = next(s for s in cat["sources"] if s["id"] == "poe2db-conquerors")
    assert poe2db["url"].startswith("https://poe2db.tw/") and poe2db["verified"] == "2026-12-17"
    assert battlefield.load_catalog("9.9") is None  # no catalog for an unknown patch: only "other battle"


def test_22_unique_battles_split_5_5_4_4_4_with_plan_values():
    cat = battlefield.load_catalog("1.0")
    ids = [b["objective_id"] for b in cat["battles"]]
    assert len(ids) == len(set(ids)) == 22
    assert Counter(b["act"] for b in cat["battles"]) == {1: 5, 2: 5, 3: 4, 4: 4, 5: 4}
    assert {b["objective_id"]: (b["catalog_supply"], b["catalog_power"]) for b in cat["battles"]} == PLAN


def test_battles_match_the_campaign_catalog():
    camp = {o["id"]: o for o in campaign_data.load("1.0")["objectives"]}
    for b in battlefield.load_catalog("1.0")["battles"]:
        o = camp[b["objective_id"]]
        assert o["category"] == "conquerors_mission" and o["act"] == b["act"]
        assert any(a.startswith("Conquerors_") for a in o["area_ids"])


def test_blood_basin_quests_are_excluded_but_stay_in_progress():
    cat = battlefield.load_catalog("1.0")
    assert set(cat["excluded_objectives"]) == BLOOD_BASIN
    assert not BLOOD_BASIN & {b["objective_id"] for b in cat["battles"]}
    camp = {o["id"]: o for o in campaign_data.load("1.0")["objectives"]}
    assert BLOOD_BASIN <= set(camp)  # still tracked by Tiến độ
    missions = {i for i, o in camp.items() if o["category"] == "conquerors_mission"}
    assert missions == BLOOD_BASIN | set(PLAN)


def test_troop_catalog_is_searchable_with_unit_power():
    troops = battlefield.troops("1.0")
    keys = [t["key"] for t in troops]
    assert len(keys) == len(set(keys)) == 77
    shaman = battlefield.troop_index("1.0")["azak_shaman"]
    assert shaman["name"] == "Azak Shaman" and shaman["unit_power"] == 7 and "Ranged" in shaman["roles"]
    assert all(t["variants"] == [{"key": "", "label": "Standard"}] for t in troops)
    merged = {t["key"]: t["poe2db_rows"] for t in troops if t["poe2db_rows"] > 1}
    assert merged == {"spined_necromancer": 2, "cultist_archer": 2, "seraph_of_blind_devotion": 2,
                      "chained_chimera": 2, "ancestral_hornbearer": 2}


def test_enemy_lineup_references_known_troops():
    cat = battlefield.load_catalog("1.0")
    keys = {t["key"] for t in cat["troops"]}
    forest = next(b for b in cat["battles"] if b["objective_id"] == "a1.conquerors.forest_outpost")
    assert forest["enemies"] == [{"troop_key": "ezomyte_soldier", "count": 16},
                                 {"troop_key": "ezomyte_sharpshooter", "count": 8}]
    assert all(e["troop_key"] in keys for b in cat["battles"] for e in b["enemies"])


def test_picker_lists_acts_with_empty_act_and_custom(conn):
    scope = campaign.set_scope(conn, "Hero", "Test League")
    bl = battlefield.battle_list(conn, scope["id"])
    counts = {a["act"]: len(a["battles"]) for a in bl["acts"]}
    assert counts[1] == 5 and counts[2] == 5 and counts[3] == counts[4] == counts[5] == 4
    assert counts.get(6) == 0  # Act 6 exists in the campaign but has no verified battle
    assert bl["custom_allowed"] is True
    names = [b["name"] for b in bl["acts"][0]["battles"]]
    assert names == sorted(names) and "Forest Outpost" in names
    first = bl["acts"][0]["battles"][0]
    assert first["state"] is not None and first["in_campaign_catalog"]
    assert not BLOOD_BASIN & {b["objective_id"] for a in bl["acts"] for b in a["battles"]}
