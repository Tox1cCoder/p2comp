import copy

import pytest

from poe2c import campaign_data
from poe2c.campaign_contracts import CATEGORIES
from poe2c.campaign_data import CatalogError, coverage, load, map_id, patches, validate

OBSERVED_CONQUERORS_AREAS = [
    "Conquerors_Caravan", "Conquerors_FaridunGates", "Conquerors_FaridunQimah", "Conquerors_ForestCamp",
    "Conquerors_NobleCemetery", "Conquerors_Prison", "Conquerors_Village_Defence", "Conquerors_Village_Offense",
]


def objective(oid, **extra):
    base = {"id": oid, "name": oid, "category": "boss", "act": 1, "mandatory": True, "patch_min": None,
            "patch_max": None, "area_ids": ["G1_1"], "prerequisites": [], "choice_group": None, "rewards": [],
            "evidence": ["victory"], "sources": ["src"], "verified": "2026-12-16", "confidence": "high"}
    base.update(extra)
    return base


def mini_catalog(**extra):
    cat = {
        "catalog_version": "test-1", "patch": "1.0",
        "sources": [{"id": "src", "title": "Test source", "url": "https://example.invalid"}],
        "acts": [{"act": 1, "name": "Act 1", "towns": ["G1_town"]}],
        "areas": [{"id": "G1_1", "name": "The Riverbank", "act": 1}],
        "objectives": [
            objective("a1.boss.one", rewards=[
                {"id": "a1.reward.left", "type": "resistance", "permanent": True, "choice_group": "a1.choice.x"},
                {"id": "a1.reward.right", "type": "life", "permanent": True, "choice_group": "a1.choice.x"}]),
            objective("a1.boss.two", prerequisites=["a1.boss.one"]),
        ],
        "choice_groups": [{"id": "a1.choice.x", "members": ["a1.reward.left", "a1.reward.right"], "pick": 1}],
        "id_map": {},
        "coverage": {"1": {"story_quest": "complete", "boss": "complete"}},
    }
    cat.update(extra)
    return cat


def has_error(cat, fragment):
    errors = validate(cat)
    return any(fragment in e for e in errors), errors


# ---------------------------------------------------------------- shipped catalog


def test_shipped_catalog_validates():
    cat = load()
    assert validate(cat) == []
    assert cat["objectives"] and cat["sources"] and cat["areas"]


def test_patches_lists_exactly_one_current():
    listed = patches()
    assert [p for p in listed if p["current"]] and sum(p["current"] for p in listed) == 1
    for p in listed:
        assert load(p["patch"])["catalog_version"] == p["catalog_version"]


def test_load_unknown_patch_raises():
    with pytest.raises(CatalogError):
        load("0.0.0-does-not-exist")


def test_load_returns_independent_copies():
    first = load()
    first["objectives"].clear()
    assert load()["objectives"]


def test_observed_conquerors_areas_present():
    cat = load()
    area_ids = {a["id"] for a in cat["areas"]}
    missions = {a for o in cat["objectives"] if o["category"] == "conquerors_mission" for a in o["area_ids"]}
    for area in OBSERVED_CONQUERORS_AREAS:
        assert area in area_ids
        assert area in missions


def test_every_objective_and_source_is_dated():
    cat = load()
    assert all(o["verified"] for o in cat["objectives"])
    assert all(s.get("verified") for s in cat["sources"])


def test_permanent_weapon_set_points_are_not_double_counted():
    cat = load()
    points = [r for o in cat["objectives"] for r in o["rewards"] if r["type"] == "weapon_set_points"]
    assert all(r["choice_group"] is None for r in points)
    assert sum(r["amount"] for r in points) == 24  # community 1.0 checklists: 2 sources x 2 points per act


def test_shipped_coverage_is_not_complete_while_partial():
    report = coverage(load())
    assert report["complete"] is False
    assert report["gaps"]
    assert "percent" not in str(report).lower()


# ---------------------------------------------------------------- validator error classes


def test_mini_catalog_is_valid():
    assert validate(mini_catalog()) == []


def test_duplicate_ids_detected():
    cat = mini_catalog()
    cat["objectives"].append(objective("a1.boss.one"))
    cat["areas"].append({"id": "G1_1", "name": "dup", "act": 1})
    errors = validate(cat)
    assert any("duplicate objective id 'a1.boss.one'" in e for e in errors)
    assert any("duplicate area id 'G1_1'" in e for e in errors)


def test_duplicate_reward_ids_detected():
    cat = mini_catalog()
    cat["objectives"][1]["rewards"] = [{"id": "a1.reward.left", "type": "life", "permanent": True}]
    assert has_error(cat, "duplicate reward id")[0]


def test_missing_prerequisite_detected():
    cat = mini_catalog()
    cat["objectives"][1]["prerequisites"] = ["a1.boss.nowhere"]
    assert has_error(cat, "unknown prerequisite 'a1.boss.nowhere'")[0]


def test_prerequisite_cycle_detected():
    cat = mini_catalog()
    cat["objectives"][0]["prerequisites"] = ["a1.boss.two"]
    assert has_error(cat, "prerequisite cycle")[0]


def test_self_prerequisite_is_a_cycle():
    cat = mini_catalog()
    cat["objectives"][0]["prerequisites"] = ["a1.boss.one"]
    assert has_error(cat, "prerequisite cycle")[0]


def test_bad_choice_groups_detected():
    cat = mini_catalog()
    cat["choice_groups"] = [{"id": "a1.choice.x", "members": ["a1.reward.left"]},
                            {"id": "a1.choice.y", "members": ["a1.reward.left", "a1.reward.ghost"]}]
    errors = validate(cat)
    assert any("needs at least 2 members" in e for e in errors)
    assert any("unknown member 'a1.reward.ghost'" in e for e in errors)


def test_undefined_choice_group_reference_detected():
    cat = mini_catalog()
    cat["objectives"][1]["choice_group"] = "a1.choice.missing"
    assert has_error(cat, "unknown choice group 'a1.choice.missing'")[0]


def test_unknown_source_detected():
    cat = mini_catalog()
    cat["objectives"][0]["sources"] = ["nobody"]
    assert has_error(cat, "unknown source 'nobody'")[0]


def test_bad_vocabularies_detected():
    cat = mini_catalog()
    cat["objectives"][0].update(category="side_boss", confidence="certain", evidence=["teleported"])
    cat["objectives"][0]["rewards"][0]["type"] = "gold"
    errors = validate(cat)
    for fragment in ("unknown category 'side_boss'", "unknown confidence 'certain'",
                     "unknown evidence kind 'teleported'", "unknown reward type 'gold'"):
        assert any(fragment in e for e in errors), (fragment, errors)


def test_unknown_area_detected_unless_listed_as_unmapped():
    cat = mini_catalog()
    cat["objectives"][0]["area_ids"] = ["G9_99"]
    assert has_error(cat, "unknown area 'G9_99'")[0]
    cat["unmapped_area_ids"] = ["G9_99"]
    assert validate(cat) == []


def test_id_map_problems_detected():
    cycle = mini_catalog(id_map={"old.a": "old.b", "old.b": "old.a"})
    assert has_error(cycle, "id_map cycle")[0]
    dangling = mini_catalog(id_map={"old.a": "a1.boss.gone"})
    assert has_error(dangling, "unknown id 'a1.boss.gone'")[0]
    shadowing = mini_catalog(id_map={"a1.boss.one": "a1.boss.two"})
    assert has_error(shadowing, "still a current id")[0]


def test_patch_range_and_required_fields_detected():
    cat = mini_catalog()
    cat["objectives"][0].update(patch_min="1.0", patch_max="0.4")
    del cat["objectives"][1]["confidence"]
    del cat["id_map"]
    errors = validate(cat)
    assert any("patch_min 1.0 is after patch_max 0.4" in e for e in errors)
    assert any("objective a1.boss.two: missing field 'confidence'" in e for e in errors)
    assert any("catalog: missing field 'id_map'" in e for e in errors)


def test_bad_coverage_detected():
    cat = mini_catalog(coverage={"1": {"boss": "mostly"}, "9": {"dungeon": "complete"}})
    errors = validate(cat)
    assert any("unknown status 'mostly'" in e for e in errors)
    assert any("unknown act '9'" in e for e in errors)
    assert any("unknown category 'dungeon'" in e for e in errors)


def test_patch_key_orders_versions():
    assert campaign_data.patch_key("0.4") < campaign_data.patch_key("1.0") < campaign_data.patch_key("1.0.0b")
    with pytest.raises(ValueError):
        campaign_data.patch_key("one")


# ---------------------------------------------------------------- map_id and coverage


def test_map_id_follows_chains():
    cat = mini_catalog(id_map={"v1.boss": "v2.boss", "v2.boss": "a1.boss.one", "v1.reward": "a1.reward.left"})
    assert validate(cat) == []
    assert map_id(cat, "v1.boss") == "a1.boss.one"
    assert map_id(cat, "v1.reward") == "a1.reward.left"
    assert map_id(cat, "a1.boss.two") == "a1.boss.two"
    assert map_id(cat, "never.existed") is None


def test_map_id_survives_cycles_and_dangling_targets():
    cat = mini_catalog(id_map={"x": "y", "y": "x", "z": "gone"})
    assert map_id(cat, "x") is None
    assert map_id(cat, "z") is None


def test_coverage_counts_and_complete_flag():
    report = coverage(mini_catalog())
    assert report["complete"] is True
    act = report["acts"][0]
    assert set(act["categories"]) == set(CATEGORIES)
    assert act["categories"]["boss"] == {"status": "complete", "objectives": 2,
                                        "mandatory": {"yes": 2, "no": 0, "unknown": 0}}
    assert act["categories"]["waypoint"]["status"] == "unknown"


@pytest.mark.parametrize("category", ["story_quest", "boss"])
@pytest.mark.parametrize("status", ["partial", "unknown"])
def test_coverage_never_complete_when_mandatory_category_incomplete(category, status):
    cat = mini_catalog()
    cat["coverage"]["1"][category] = status
    report = coverage(cat)
    assert report["complete"] is False
    assert report["acts"][0]["complete"] is False
    assert {"act": 1, "category": category, "status": status} in report["gaps"]


def test_coverage_missing_act_entry_is_unknown_not_complete():
    cat = mini_catalog(coverage={})
    report = coverage(cat)
    assert report["complete"] is False
    assert report["acts"][0]["categories"]["boss"]["status"] == "unknown"


def test_validate_rejects_non_dict():
    assert validate([]) == ["catalog must be a JSON object"]


def test_copy_of_shipped_catalog_breaks_validation_when_corrupted():
    cat = copy.deepcopy(load())
    cat["objectives"][1]["prerequisites"] = [cat["objectives"][1]["id"]]
    assert any("prerequisite cycle" in e for e in validate(cat))
