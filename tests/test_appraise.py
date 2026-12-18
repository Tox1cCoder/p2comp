"""Modifier tiers, the sell verdict and craft ideas, on a small made-up PoB data folder (and on the
local PoB install when there is one)."""

import json
from pathlib import Path

import pytest

from poe2c import appraise, crafting, desktop, evaluator, itemtext, mcp_server, modtiers

REPO = Path(__file__).resolve().parent.parent
LOCAL_POB = REPO / "POB"

MODS_LUA = """return {
	["Life1"] = { type = "Prefix", affix = "Hale", "+(10-19) to maximum Life", statOrder = { 1 }, level = 1, group = "IncreasedLife", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Life2"] = { type = "Prefix", affix = "Healthy", "+(20-29) to maximum Life", statOrder = { 1 }, level = 6, group = "IncreasedLife", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Life3"] = { type = "Prefix", affix = "Sanguine", "+(30-39) to maximum Life", statOrder = { 1 }, level = 16, group = "IncreasedLife", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Life4"] = { type = "Prefix", affix = "Stalwart", "+(40-59) to maximum Life", statOrder = { 1 }, level = 24, group = "IncreasedLife", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Life5"] = { type = "Prefix", affix = "Prime", "+(60-79) to maximum Life", statOrder = { 1 }, level = 80, group = "IncreasedLife", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Move1"] = { type = "Prefix", affix = "Runner's", "10% increased Movement Speed", statOrder = { 2 }, level = 1, group = "MovementVelocity", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Move2"] = { type = "Prefix", affix = "Sprinter's", "15% increased Movement Speed", statOrder = { 2 }, level = 16, group = "MovementVelocity", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Move3"] = { type = "Prefix", affix = "Stallion's", "20% increased Movement Speed", statOrder = { 2 }, level = 33, group = "MovementVelocity", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Move4"] = { type = "Prefix", affix = "Gazelle's", "25% increased Movement Speed", statOrder = { 2 }, level = 55, group = "MovementVelocity", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Move5"] = { type = "Prefix", affix = "Cheetah's", "30% increased Movement Speed", statOrder = { 2 }, level = 82, group = "MovementVelocity", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Cold1"] = { type = "Suffix", affix = "of the Seal", "+(6-10)% to Cold Resistance", statOrder = { 3 }, level = 1, group = "ColdResistance", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Cold2"] = { type = "Suffix", affix = "of the Squall", "+(11-15)% to Cold Resistance", statOrder = { 3 }, level = 14, group = "ColdResistance", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Cold3"] = { type = "Suffix", affix = "of the Storm", "+(16-20)% to Cold Resistance", statOrder = { 3 }, level = 26, group = "ColdResistance", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Cold4"] = { type = "Suffix", affix = "of the Ice", "+(21-25)% to Cold Resistance", statOrder = { 3 }, level = 60, group = "ColdResistance", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Dex1"] = { type = "Suffix", affix = "of the Mongoose", "+(5-8) to Dexterity", statOrder = { 4 }, level = 1, group = "Dexterity", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Dex2"] = { type = "Suffix", affix = "of the Wind", "+(9-12) to Dexterity", statOrder = { 4 }, level = 11, group = "Dexterity", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Dex3"] = { type = "Suffix", affix = "of the Phantom", "+(13-16) to Dexterity", statOrder = { 4 }, level = 22, group = "Dexterity", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["Dex4"] = { type = "Suffix", affix = "of the Jaguar", "+(17-20) to Dexterity", statOrder = { 4 }, level = 33, group = "Dexterity", weightKey = { "boots", "ring", "default", }, weightVal = { 1, 1, 0 }, },
	["EvaLife1"] = { type = "Prefix", affix = "Fawn's", "(6-13)% increased Evasion Rating", "+(7-10) to maximum Life", statOrder = { 5, 1 }, level = 8, group = "LocalIncreasedEvasionAndLife", weightKey = { "dex_armour", "default", }, weightVal = { 1, 0 }, },
	["EvaLife2"] = { type = "Prefix", affix = "Mouflon's", "(14-20)% increased Evasion Rating", "+(11-19) to maximum Life", statOrder = { 5, 1 }, level = 16, group = "LocalIncreasedEvasionAndLife", weightKey = { "dex_armour", "default", }, weightVal = { 1, 0 }, },
	["Stun1"] = { type = "Suffix", affix = "of Stability", "+(6-11) to Stun Threshold", statOrder = { 6 }, level = 1, group = "StunThreshold", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Stun2"] = { type = "Suffix", affix = "of Steadiness", "+(12-20) to Stun Threshold", statOrder = { 6 }, level = 20, group = "StunThreshold", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Stun3"] = { type = "Suffix", affix = "of Rest", "+(21-40) to Stun Threshold", statOrder = { 6 }, level = 50, group = "StunThreshold", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
	["Stun4"] = { type = "Suffix", affix = "of Rock", "+(41-60) to Stun Threshold", statOrder = { 6 }, level = 70, group = "StunThreshold", weightKey = { "boots", "default", }, weightVal = { 1, 0 }, },
}"""
BASES_LUA = """return function(itemBases)
itemBases["Boots"] = { name = "Studded Boots", type = "Boots", tags = { armour = true, boots = true, default = true, dex_armour = true, }, req = { level = 11, }, }
itemBases["Ring"] = { name = "Ruby Ring", type = "Ring", tags = { default = true, ring = true, }, req = { level = 8, }, }
			end"""


@pytest.fixture
def pob(tmp_path, monkeypatch):
    root = tmp_path / "pob"
    (root / "Data" / "Bases").mkdir(parents=True)
    (root / "Data" / "ModItem.lua").write_text(MODS_LUA, encoding="utf-8")
    (root / "Data" / "Bases" / "misc.lua").write_text(BASES_LUA, encoding="utf-8")
    monkeypatch.setattr(evaluator, "find_pob_dir", lambda conn: root)
    return root


def item(lines: list[str], base: str = "Studded Boots", cls: str = "Boots", rarity: str = "Rare", ilvl: int = 82,
         extra: str = "") -> str:
    return (f"Item Class: {cls}\nRarity: {rarity}\nGale Stride\n{base}\n--------\nItem Level: {ilvl}\n--------\n"
            + "\n".join(lines) + ("\n--------\n" + extra if extra else ""))


GOOD_BOOTS = item(["30% increased Movement Speed", "+70 to maximum Life", "+24% to Cold Resistance", "+10 to Dexterity"])


def test_template_takes_out_numbers_and_keeps_signs():
    assert modtiers.template("+(10-19) to maximum Life") == ("+# to maximum life", [(10.0, 19.0)])
    assert modtiers.template("+152 to maximum Life") == ("+# to maximum life", [(152.0, 152.0)])
    assert modtiers.template("Adds (2-3) to (5-6) Fire Damage") == ("adds # to # fire damage", [(2, 3), (5, 6)])
    assert modtiers.template("12.5% increased Attack Speed")[0] == "#% increased attack speed"


def test_tiers_count_from_the_best_the_base_can_roll(conn, pob):
    app = appraise.appraise(conn, GOOD_BOOTS)
    by_group = {ln["group"]: ln for ln in app["lines"]}
    assert by_group["MovementVelocity"]["tier"] == 1 and by_group["MovementVelocity"]["tiers"] == 5
    assert by_group["IncreasedLife"]["tier"] == 1 and by_group["IncreasedLife"]["roll"] == 0.53
    assert by_group["ColdResistance"]["tier"] == 1 and by_group["Dexterity"]["tier"] == 3
    assert app["open"] == {"prefix": 1, "suffix": 1}
    assert app["verdict"]["level"] == "sell"


def test_rings_rank_only_what_rings_roll(conn, pob):
    app = appraise.appraise(conn, item(["+35 to maximum Life"], base="Ruby Ring", cls="Rings"))
    life = app["lines"][0]
    assert (life["tier"], life["tiers"]) == (1, 3)  # Stalwart and Prime are boots-only here


def test_best_tier_at_item_level(conn, pob):
    app = appraise.appraise(conn, item(["25% increased Movement Speed"], ilvl=60))
    move = app["lines"][0]
    assert move["tier"] == 2 and move["best_tier_at_ilvl"] == 2


def test_low_value_groups_do_not_sell_an_item(conn, pob):
    app = appraise.appraise(conn, item(["+55 to Stun Threshold", "+12 to Dexterity"]))
    assert app["lines"][0]["grade"] == "top" and app["lines"][0]["value"] == "low"
    assert app["verdict"]["level"] == "low"


def test_one_premium_top_line_is_worth_a_price_check(conn, pob):
    assert appraise.appraise(conn, item(["30% increased Movement Speed", "+7 to Dexterity"]))["verdict"]["level"] == "check_price"


def test_unknown_lines_are_left_unrated_and_open_affixes_unknown(conn, pob):
    app = appraise.appraise(conn, item(["30% increased Movement Speed", "Something nobody rolls"]))
    assert [u["text"] for u in app["unrated"]] == ["Something nobody rolls"]
    assert app["open"] is None


def test_a_value_outside_every_tier_is_approximate(conn, pob):
    ln = appraise.appraise(conn, item(["+95 to maximum Life"]))["lines"][0]
    assert ln["approximate"] is True and ln["tier"] == 1 and ln["roll"] == 1.0


def test_a_line_that_fits_no_single_modifier_makes_a_hybrid(conn, pob):
    # "15% increased Evasion Rating" exists only in the hybrid here, so the pair is one prefix.
    app = appraise.appraise(conn, item(["15% increased Evasion Rating", "+15 to maximum Life"]))
    assert len(app["lines"]) == 1 and app["lines"][0]["hybrid"] and app["open"] == {"prefix": 2, "suffix": 3}
    assert app["lines"][0]["index"] == [0, 1] and app["lines"][0]["affix_name"] == "Mouflon's"


def test_life_alone_is_not_taken_for_a_hybrid(conn, pob):
    app = appraise.appraise(conn, item(["+15 to maximum Life", "+12% to Cold Resistance"]))
    assert not any(ln.get("hybrid") for ln in app["lines"]) and app["open"] == {"prefix": 2, "suffix": 2}


def test_advanced_text_names_the_affix(conn, pob):
    text = item(['{ Prefix Modifier "Mouflon\'s" (Tier: 1) — Defences, Life }', "15% increased Evasion Rating",
                 "+15 to maximum Life", '{ Suffix Modifier "of the Wind" (Tier: 3) — Attribute }', "+10(9-12) to Dexterity"])
    app = appraise.appraise(conn, text)
    assert app["lines"][0]["hybrid"] and app["lines"][0]["affix_name"] == "Mouflon's"
    assert app["lines"][1]["affix_name"] == "of the Wind" and app["open"] == {"prefix": 2, "suffix": 2}


def test_unknown_base_is_unknown_not_low(conn, pob):
    app = appraise.appraise(conn, item(["30% increased Movement Speed"], base="Made-up Boots"))
    assert app["verdict"]["level"] == "unknown" and "Made-up Boots" in app["verdict"]["why"]


def test_unique_and_unidentified(conn, pob):
    unique = appraise.appraise(conn, item(["+70 to maximum Life"], rarity="Unique"))
    assert unique["verdict"]["level"] == "check_price"
    unid = appraise.appraise(conn, item([], extra="Unidentified"))
    assert unid["verdict"]["level"] == "unknown"


# ---------------------------------------------------------------- craft ideas


def test_craft_ideas_for_open_slots_and_weak_lines(conn, pob):
    app = appraise.appraise(conn, GOOD_BOOTS)
    craft = " | ".join(app["craft"])
    assert "Exalted Orb on the free prefix and suffix" in craft
    assert "Preserved / Ancient Rib" in craft
    assert "Incurable Hide / Undying Hide on +10 to Dexterity" in craft and "Scarlet Hide" not in craft
    assert "Bloodvial of Eldra" in craft


def test_low_item_level_uses_the_basic_and_upgrading_materials(conn, pob):
    app = appraise.appraise(conn, item(["+35 to maximum Life", "+7 to Dexterity", "+24 to Stun Threshold"], ilvl=30))
    craft = " | ".join(app["craft"])
    assert "Scarlet Hide" in craft and "Undying Hide" not in craft and "Bloodvial" not in craft
    assert "Sanguar Thread on +35 to maximum Life" in craft


def test_fractured_or_corrupted_items(conn, pob):
    fractured = appraise.appraise(conn, item(["30% increased Movement Speed", "+70 to maximum Life",
                                              "+24% to Cold Resistance (fractured)", "+7 to Dexterity"]))
    assert not any("Reforge" in c for c in fractured["craft"])
    corrupted = appraise.appraise(conn, item(["30% increased Movement Speed"], extra="Corrupted"))
    assert corrupted["craft"] == ["corrupted: no more crafting"]


def test_reference_by_item_type():
    ref = crafting.reference("Boots")
    names = {m["name"] for m in ref["league_reforging"]["materials"]}
    assert {"Scarlet Hide", "Incurable Hide", "Undying Hide", "Sanguar Thread", "Bloodvial of Eldra"} <= names
    assert "Crimson Iron" not in names and [b["bone"] for b in ref["desecration"]["bones"]] == ["Rib"]
    full = crafting.reference()
    assert len(full["league_reforging"]["materials"]) == len(crafting.MATERIALS)
    assert all(m["confidence"] in ("confirmed", "reported", "unverified") for m in crafting.MATERIALS)
    assert crafting.reference("Flask")["league_reforging"]["materials"] == []
    assert next(m for m in crafting.MATERIALS if m["name"] == "Sanguar Thread")["aka"].startswith("Crimson Leather")


@pytest.mark.parametrize("item_type,fam", [("Quiver", "weapon"), ("Bow", "weapon"), ("Belt", "armour"),
                                           ("Amulet", "jewellery"), ("Jewel", "jewel"), ("Charm", None)])
def test_families(item_type, fam):
    assert crafting.family(item_type) == fam


# ---------------------------------------------------------------- what the chat and the window get


def test_compact_view_is_short(conn, pob):
    out = appraise.compact(appraise.appraise(conn, GOOD_BOOTS))
    assert out["lines"][0] == "★ T1/5 P 30% increased Movement Speed"
    assert out["verdict"]["level"] == "sell" and out["open"] == {"prefix": 1, "suffix": 1}
    assert len(json.dumps(out, ensure_ascii=False)) < 1200


def test_mcp_tools(conn, pob):
    out = mcp_server.appraise_item(GOOD_BOOTS)
    assert out["verdict"]["level"] == "sell" and out["lines"][0].startswith("★")
    assert mcp_server.crafting_reference("Ring")["family"] == "jewellery"


def test_without_pob_the_appraisal_says_why(conn, monkeypatch):
    monkeypatch.setattr(evaluator, "find_pob_dir", lambda conn: None)
    assert "error" in mcp_server.appraise_item(GOOD_BOOTS)
    assert "Path of Building" in appraise.safe(lambda: appraise.appraise(conn, GOOD_BOOTS))["error"]


def test_window_marks_lines_by_text(conn, pob):
    preview = desktop.Api().stash_preview(GOOD_BOOTS)
    marks = preview["value"]["marks"]
    assert marks["30% increased Movement Speed"]["grade"] == "top"
    assert marks["+10 to Dexterity"]["grade"] is None
    assert preview["value"]["verdict"]["level"] == "sell"


def test_window_page_has_the_market_box():
    html = desktop.page_html()
    assert "function marketBox" in html and ".tt-mod.hi-top" in html and "stashTooltip(d, " in html


def test_table_is_cached_until_the_files_change(pob):
    first = modtiers.table_for(pob)
    assert modtiers.table_for(pob) is first
    path = pob / "Data" / "ModItem.lua"
    path.write_text(MODS_LUA.replace('"Hale"', '"Hearty"'), encoding="utf-8")
    import os
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10**9))
    assert modtiers.table_for(pob) is not first


@pytest.mark.skipif(not (LOCAL_POB / "Data" / "ModItem.lua").is_file(), reason="no local PoB in POB\\")
def test_local_pob_rates_the_fixture_items():
    tbl = modtiers.table_for(LOCAL_POB)
    ring = itemtext.parse((REPO / "tests" / "fixtures" / "stash" / "body_rare.txt").read_text(encoding="utf-8"))
    rated = modtiers.rate(tbl, ring)
    assert not rated["unrated"] and rated["open"] == {"prefix": 1, "suffix": 1}
    assert {ln["group"] for ln in rated["lines"]} == {"IncreasedLife", "LightningResistance", "FireResistance",
                                                       "LocalArmourAndEvasion"}


def test_a_line_marked_to_go_is_not_also_upgraded(conn, pob):
    # +12 Life is the ring's lowest tier: marked for the reforge, so not upgraded as well.
    craft = " | ".join(appraise.appraise(conn, item(["+12 to maximum Life", "+19 to Dexterity"], base="Ruby Ring",
                                                     cls="Rings", ilvl=33))["craft"])
    assert "Vermilion Gold on +12 to maximum Life" in craft and "Sanguar Oil on +12" not in craft
    # +22 Life is good for item level 33: upgraded, while the weak Dexterity is the one marked.
    craft = " | ".join(appraise.appraise(conn, item(["+22 to maximum Life", "+7 to Dexterity"], base="Ruby Ring",
                                                     cls="Rings", ilvl=33))["craft"])
    assert "Vermilion Gold on +7 to Dexterity" in craft and "Sanguar Oil on +22 to maximum Life" in craft
