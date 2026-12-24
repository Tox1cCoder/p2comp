"""Relics and map items in the stash, and the sections and groups the window shows them in."""

import re
from importlib import resources

import pytest

from poe2c import appraise, compare, desktop, itemtext, stash

from test_itemtext import text
from test_stash import JEWEL, scoped  # noqa: F401 (fixture)

UI = resources.files("poe2c") / "ui"
JS = (UI / "app.js").read_text(encoding="utf-8")


def add(conn, scope, raw):
    return stash.add_text(conn, raw, scope_id=scope["id"])


@pytest.mark.parametrize("name, kind, base, implicits, explicits", [
    ("relic_magic.txt", "Relic", "Tapestry Relic", [],
     ["27% increased maximum Honour", "+26% to Honour Resistance"]),
    ("relic_prefix_only.txt", "Relic", "Vase Relic", [], ["When you gain a Key 12% chance to gain another"]),
    ("waystone_normal.txt", "Waystone", "Waystone (Tier 3)", [], []),
    ("tablet_magic.txt", "Tablet", "Overseer Tablet", ["Empowers the Map Boss of a Map"],
     ["11% increased Rarity of Items found in Map"]),
    ("tablet_normal.txt", "Tablet", "Abyss Tablet", ["Adds Abysses to a Map"], []),
])
def test_relics_and_map_items_are_read_and_stored(scoped, name, kind, base, implicits, explicits):  # noqa: F811
    conn, scope = scoped
    item = itemtext.parse(text(name))
    assert (item["type"], item["base"], item["slots"]) == (kind, base, [])
    assert (item["implicits"], item["explicits"]) == (implicits, explicits)
    assert not item["unknown_lines"] and not item["warnings"]
    r = add(conn, scope, text(name))
    assert r["status"] == "added" and stash.get_item(conn, r["item_id"])["category"] == kind.lower()
    detail = desktop.Api().stash_item(r["item_id"])
    assert detail["value"] is None and detail["equipped"] == []


def test_plain_copy_of_a_tablet_reads_the_same_uses():
    plain = re.sub(r"^\{.*\}\n", "", text("tablet_normal.txt"), flags=re.M)
    plain = plain.replace("to a Map\n10 uses remaining", "to a Map (implicit)\n1 use remaining (implicit)")
    item = itemtext.parse(plain)
    assert item["implicits"] == ["Adds Abysses to a Map"] and item["properties"] == {"Uses Remaining": "1"}


def test_a_tablet_used_since_can_replace_the_stored_copy(scoped):  # noqa: F811
    conn, scope = scoped
    old = add(conn, scope, text("tablet_magic.txt"))
    same = add(conn, scope, text("tablet_magic.txt"))
    assert (same["status"], same["reason"]) == ("review", "duplicate")
    used = add(conn, scope, text("tablet_magic.txt").replace("10 uses", "7 uses"))
    assert (used["reason"], used["duplicate_of"]) == ("changed", old["item_id"])
    stash.resolve_review(conn, used["item_id"], "replace")
    assert stash.get_item(conn, used["item_id"])["uses_remaining"] == 7
    with pytest.raises(LookupError):
        stash.get_item(conn, old["item_id"])


def test_sections_and_groups(scoped):  # noqa: F811
    conn, scope = scoped
    sid = scope["id"]
    names = ["relic_magic.txt", "waystone_normal.txt", "waystone_magic.txt", "tablet_magic.txt", "quiver_rare.txt",
             "gloves_unique.txt", "flask_magic.txt"]
    ids = {n: add(conn, scope, text(n))["item_id"] for n in names}
    ids["jewel"] = add(conn, scope, JEWEL)["item_id"]
    counts = stash.scope_view(conn, stash.scope_by_id(conn, sid))["section_counts"]
    total = {s: counts["available"][s] + counts["pending"][s] for s in counts["available"]}
    assert total == {"gear": 3, "jewel": 1, "relic": 1, "map": 3, "other": 0}

    def groups(**filters):
        return {g["group"]: [i["id"] for i in g["items"]] for g in stash.list_groups(conn, sid, filters)["groups"]}

    assert set(groups()) == {"offhand", "Gloves", "Flask", "jewel", "relic", "waystone", "tablet"}
    assert groups(section="map") == {"waystone": [ids["waystone_magic.txt"], ids["waystone_normal.txt"]],
                                     "tablet": [ids["tablet_magic.txt"]]}
    assert groups(section="gear", group="Gloves") == {"Gloves": [ids["gloves_unique.txt"]]}
    assert groups(section="other") == {}
    assert stash.matching_item_ids(conn, sid, {"group": "relic"}) == [ids["relic_magic.txt"]]
    with pytest.raises(stash.StashError, match="unknown section"):
        stash.list_items(conn, sid, {"section": "gems"})
    # The group on an item is the one SQL lists it under.
    for g in stash.list_groups(conn, sid)["groups"]:
        assert {i["group"] for i in g["items"]} == {g["group"]}
    tiers = [i["tier"] for i in stash.list_items(conn, sid, {"category": "waystone"})["items"]]
    assert tiers == [1, 3]


def test_relics_and_map_items_stay_out_of_gear_comparisons(scoped):  # noqa: F811
    conn, scope = scoped
    for name in ("relic_magic.txt", "tablet_normal.txt", "tablet_normal.txt"):  # the last one waits for review
        r = add(conn, scope, text(name))
    assert r["status"] == "review"
    usable, left_out = compare.candidates(conn, compare.Context(conn), scope["id"], ["Ring 1", "Helmet"], set())
    assert usable == [] and left_out == []
    with pytest.raises(LookupError, match="does not go in an equipment slot"):
        compare.compare_item(conn, r["item_id"])


def test_appraisal_says_there_are_no_tiers_for_relics():
    out = appraise.appraise_parsed(None, itemtext.parse(text("relic_magic.txt")))
    assert out["verdict"]["level"] == "unknown" and "Relic" in out["reason"] and out["lines"] == []


def test_window_knows_every_section_and_group():
    block = re.search(r"const STASH_GROUPS = \{(.*?)\n\};", JS, re.DOTALL).group(1)
    shown = {k.strip('"'): s for k, s in re.findall(r'^\s*("[^"]+"|\w+): \{ section: "(\w+)"', block, re.M)}
    split = {"armour": ["Helmet", "Body Armour", "Gloves", "Boots"], "jewellery": ["Amulet", "Ring", "Belt"],
             "flask": ["Flask", "Charm"]}
    expected = {g: section for section, categories in stash.SECTIONS.items()
                for c in categories for g in split.get(c, [c])}
    assert shown == {**expected, "other": "other"}
    tabs = re.search(r"const STASH_SECTIONS = (\[.*?\]);", JS).group(1)
    assert re.findall(r'\["(\w*)"', tabs) == ["", *stash.SECTIONS, stash.OTHER_SECTION]
