from pathlib import Path

import pytest

from poe2c import character, itemtext, pobfile

from test_character import pob_xml

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"

BASE_ROWS = [
    {"name": n, "type": t, "sub_type": st, "req_level": None, "req_str": None, "req_dex": None, "req_int": None}
    for n, t, st in [
        ("Broadhead Quiver", "Quiver", None), ("Sacral Quiver", "Quiver", None), ("Recurve Bow", "Bow", None),
        ("Shortbow", "Bow", None), ("Ruby Ring", "Ring", None), ("Ringmail Gauntlets", "Gloves", "Armour/Evasion"),
        ("Vagabond Armour", "Body Armour", "Armour/Evasion"), ("Studded Boots", "Boots", "Armour/Evasion"),
        ("Colossal Life Flask", "Flask", "Life"), ("Life Flask", "Flask", "Life"), ("Cowled Helm", "Helmet", "Evasion"),
        ("Sapphire Jewel", "Jewel", None),
    ]
]


@pytest.fixture
def bases():
    return itemtext.BaseTypes(BASE_ROWS)


def text(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_rare_bow_with_runes_sockets_and_requirements(bases):
    it = itemtext.parse(text("bow_rare.txt"), bases)
    assert it["source"] == "game" and it["parser_version"] == itemtext.PARSER_VERSION
    assert (it["rarity"], it["name"], it["base"], it["type"]) == ("RARE", "Blood Song", "Recurve Bow", "Bow")
    assert it["item_class"] == "Bows"
    assert it["slots"] == ["Weapon 1", "Weapon 1 Swap"] and it["category"] == "weapon"
    # item level and the level needed to wear it are different numbers
    assert it["item_level"] == 18
    assert it["requirements"] == {"level": 16, "dex": 31}  # "(unmet)" depends on the character, not the item
    assert it["quality"] == 11
    assert it["properties"]["Physical Damage"] == "22-41"
    assert it["properties"]["Elemental Damage"] == "3-5 (cold)"
    assert it["sockets"] == ["S"]
    assert it["runes"] == ["Adds 3 to 5 Cold Damage", "Bonded: 30% increased Freeze Buildup"]
    assert it["implicits"] == []
    assert it["explicits"][0] == "58% increased Physical Damage" and len(it["explicits"]) == 5
    assert it["corrupted"] and it["flags"] == ["Corrupted"]
    assert it["unknown_lines"] == [] and it["is_equipment"]
    assert it["raw"] == itemtext.normalize_text(text("bow_rare.txt"))


def test_quivers_normal_magic_rare(bases):
    rare = itemtext.parse(text("quiver_rare.txt"), bases)
    assert rare["implicits"] == ["Adds 1 to 3 Physical Damage to Attacks"]
    assert rare["explicits"][-1] == "6% increased Attack Speed"
    assert rare["slots"] == ["Weapon 2", "Weapon 2 Swap"] and rare["requirements"] == {}

    magic = itemtext.parse(text("quiver_magic.txt"), bases)
    assert magic["name"] == "Glinting Broadhead Quiver of the Mongoose"
    assert magic["base"] == "Broadhead Quiver" and magic["base_known"]  # found in the base type list
    assert magic["explicits"] == ["Adds 2 to 3 Physical Damage to Attacks", "+8 to Dexterity"]

    normal = itemtext.parse(text("quiver_normal.txt"), bases)
    assert (normal["rarity"], normal["name"], normal["base"]) == ("NORMAL", "Sacral Quiver", "Sacral Quiver")
    assert normal["requirements"] == {"level": 16} and normal["item_level"] == 22


def test_magic_base_is_not_guessed_without_game_data():
    magic = itemtext.parse(text("quiver_magic.txt"))  # no base list: type still known from Item Class
    assert magic["base"] is None and magic["type"] == "Quiver"
    no_class = itemtext.parse(text("quiver_magic.txt").split("\n", 1)[1])  # no Item Class line either
    assert no_class["base"] is None and no_class["type"] is None and no_class["slots"] == []
    assert "base_unknown" in no_class["warnings"] and not no_class["is_equipment"]


def test_unique_keeps_flavour_out_of_mods(bases):
    it = itemtext.parse(text("gloves_unique.txt"), bases)
    assert (it["rarity"], it["name"], it["base"]) == ("UNIQUE", "Jarngreipr", "Ringmail Gauntlets")
    assert it["properties"] == {"Armour": "32", "Evasion Rating": "26"}
    assert it["requirements"] == {"level": 6, "str": 6, "dex": 6}
    assert len(it["explicits"]) == 5 and it["explicits"][-1].startswith("Strength can satisfy")
    assert it["flavour"] == ["A grip forged in battle", "holds fast to what it claims."]
    assert it["slots"] == ["Gloves"]


def test_advanced_copy_matches_normal_copy(bases):
    adv = itemtext.parse(text("ring_advanced.txt"), bases)
    plain = itemtext.parse(text("ring_normal_copy.txt"), bases)
    assert adv["explicits"] == plain["explicits"] == ["+22 to maximum Life", "+9 to Dexterity", "+12% to Cold Resistance"]
    assert adv["implicits"] == plain["implicits"] == ["+24% to Fire Resistance"]
    life = adv["mods"][1]
    assert life["affix"] == "prefix" and life["affix_name"] == "Hale" and life["tier"] == 6
    assert life["ranges"] == [(20.0, 29.0)]
    assert adv["fingerprint"] == plain["fingerprint"]
    assert adv["slots"] == ["Ring 1", "Ring 2"]


def test_unidentified_and_body_armour(bases):
    unid = itemtext.parse(text("rare_unidentified.txt"), bases)
    assert unid["unidentified"] and unid["name"] is None and unid["base"] == "Studded Boots"
    assert unid["mods"] == [] and "unidentified" in unid["warnings"]
    body = itemtext.parse(text("body_rare.txt"), bases)
    assert body["runes"] == ["+12 to maximum Life"] and body["sockets"] == ["S"]
    assert body["requirements"] == {"level": 22, "str": 20, "dex": 20}


def test_flask_properties_and_usage_hint(bases):
    it = itemtext.parse(text("flask_magic.txt"), bases)
    assert it["base"] == "Colossal Life Flask" and it["type"] == "Flask"
    assert it["slots"] == ["Flask 1"]
    assert it["properties"]["Flask"][0] == "Recovers 554 Life over 3.00 Seconds"
    assert it["explicits"] == ["25% increased Charge Recovery"] and it["unknown_lines"] == []


def test_crlf_and_note_line(bases):
    # read_text normalizes line endings even on Windows.
    crlf = itemtext.parse(text("quiver_rare_crlf.txt").replace("\n", "\r\n"), bases)
    lf = itemtext.parse(text("quiver_rare.txt"), bases)
    assert crlf["explicits"] == lf["explicits"] and crlf["fingerprint"] == lf["fingerprint"]
    assert crlf["notes"] == ["Note: ~price 1 exalted"]
    assert "\r" not in crlf["raw"]


def test_not_items_and_other_languages(bases):
    assert not itemtext.looks_like_item(text("chat_message.txt"))
    with pytest.raises(itemtext.ItemTextError):
        itemtext.parse(text("chat_message.txt"), bases)
    cur = itemtext.parse(text("currency.txt"), bases)
    assert cur["rarity"] == "CURRENCY" and not cur["is_equipment"]
    with pytest.raises(itemtext.ItemTextError, match="English"):
        itemtext.parse(text("french.txt"), bases)
    assert not itemtext.looks_like_item("x" * (itemtext.MAX_TEXT + 1))
    with pytest.raises(itemtext.ItemTextError):
        itemtext.parse("Rarity: Rare\n" + "a" * itemtext.MAX_TEXT)


def test_unknown_lines_are_kept(bases):
    weird = text("quiver_rare.txt") + "\n--------\nSome new league mechanic line\n--------\nAnother one"
    it = itemtext.parse(weird, bases)
    assert it["unknown_lines"] == ["Some new league mechanic line", "Another one"]
    assert it["explicits"] == itemtext.parse(text("quiver_rare.txt"), bases)["explicits"]


def test_fingerprint_changes_with_rolls_and_quality(bases):
    a = itemtext.parse(text("quiver_rare.txt"), bases)
    b = itemtext.parse(text("quiver_rare.txt").replace("6% increased Attack Speed", "7% increased Attack Speed"), bases)
    assert a["fingerprint"] != b["fingerprint"]
    bow = text("bow_rare.txt")
    assert itemtext.parse(bow, bases)["fingerprint"] != itemtext.parse(bow.replace("+11%", "+12%"), bases)["fingerprint"]
    # "(unmet)" depends on the character, not the item
    assert itemtext.parse(bow, bases)["fingerprint"] == itemtext.parse(bow.replace(" (unmet)", ""), bases)["fingerprint"]


def test_pob_item_text(bases):
    items = pobfile.list_items(text("minimal_pob.xml"))
    bow = itemtext.parse(items[0]["text"], bases)
    assert bow["source"] == "pob" and bow["external_id"].endswith("0001")
    assert (bow["name"], bow["base"], bow["type"], bow["item_level"]) == ("Test Arc", "Recurve Bow", "Bow", 18)
    assert bow["requirements"] == {"level": 16} and bow["quality"] == 11
    assert bow["runes"] == ["Adds 3 to 5 Cold Damage"] and bow["implicits"] == []
    assert bow["explicits"] == ["58% increased Physical Damage", "Adds 6 to 13 Physical Damage"]
    magic = itemtext.parse(items[2]["text"], bases)
    assert magic["base"] == "Broadhead Quiver" and magic["implicits"] == ["Adds 1 to 3 Physical Damage to Attacks"]
    helm = itemtext.parse(items[5]["text"], bases)
    assert helm["corrupted"] and helm["explicits"] == ["+20 to maximum Life"]


def test_pob_list_items_roles():
    items = {i["xml_id"]: i for i in pobfile.list_items(text("minimal_pob.xml"))}
    assert items["1"]["role"] == "equipped" and items["2"]["role"] == "equipped"
    assert items["3"]["role"] == "unused"
    assert items["4"]["role"] == "weapon_swap"
    assert items["5"]["role"] == "socketed" and items["5"]["socket_nodes"] == [26725]
    assert items["6"]["role"] == "other_set" and items["6"]["references"][0]["item_set_title"] == "Spare"
    assert items["7"]["role"] == "equipped"
    # the bow is used by both sets
    assert {r["item_set"] for r in items["1"]["references"]} == {"1", "2"}


def test_get_character_items_unchanged_by_new_readers():
    # parse_xml()["items"] keeps meaning "equipped in the active set", with the old field shapes.
    snap = pobfile.parse(pob_xml())
    assert [i["slot"] for i in snap["items"]] == ["Weapon 1", "Gloves"]
    assert set(snap["items"][0]) == {"slot", "label", "rarity", "name", "base", "properties", "implicits", "explicits", "flags"}
    assert character.snapshot_xml is not None
