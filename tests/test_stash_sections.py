"""Relics and map items in the stash."""

import re

import pytest

from poe2c import appraise, compare, desktop, itemtext, stash

from test_itemtext import text
from test_stash import scoped  # noqa: F401 (fixture)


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
