import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from poe2c import character, cleanup, db, desktop, stash

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"


def text(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


# The quiver the fixture character wears (item 2 of minimal_pob.xml), as the game would copy it.
WORN_QUIVER = """Item Class: Quivers
Rarity: Rare
Test Flight
Broadhead Quiver
--------
Item Level: 12
--------
Adds 1 to 3 Physical Damage to Attacks (implicit)
--------
Adds 1 to 3 Cold damage to Attacks
6% increased Attack Speed"""


@pytest.fixture
def scoped(conn):
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    return conn, stash.get_scope(conn)


def test_scope_from_snapshot_league_and_revision(scoped):
    conn, scope = scoped
    assert scope["league"] == "Standard" and scope["revision"] == 0
    r = stash.add_text(conn, text("quiver_rare.txt"), scope_id=scope["id"])
    assert r["status"] == "added"
    assert stash.scope_by_id(conn, scope["id"])["revision"] == 1
    view = stash.scope_view(conn, stash.scope_by_id(conn, scope["id"]))
    assert view["counts"] == {"pending": 0, "available": 1, "archived": 0}


def test_add_list_filter_and_page(scoped):
    conn, scope = scoped
    sid = scope["id"]
    for name in ("quiver_rare.txt", "quiver_magic.txt", "bow_rare.txt", "ring_normal_copy.txt", "body_rare.txt"):
        assert stash.add_text(conn, text(name), scope_id=sid, tab="Đồ cung")["status"] == "added", name
    page = stash.list_items(conn, sid, limit=2)
    assert page["total"] == 5 and len(page["items"]) == 2 and page["next_cursor"]
    rest = stash.list_items(conn, sid, cursor=page["next_cursor"], limit=10)
    assert len(rest["items"]) == 3 and rest["next_cursor"] is None
    ids = [i["id"] for i in page["items"] + rest["items"]]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 5
    quivers = stash.list_items(conn, sid, {"slot": "Weapon 2"})["items"]
    assert {i["name"] for i in quivers} == {"Glyph Flight", "Glinting Broadhead Quiver of the Mongoose"}
    assert [i["name"] for i in stash.list_items(conn, sid, {"slot": "Ring 2"})["items"]] == ["Gloom Knuckle"]
    assert [i["name"] for i in stash.list_items(conn, sid, {"q": "Accuracy"})["items"]] == ["Blood Song", "Glyph Flight"]
    assert {i["name"] for i in stash.list_items(conn, sid, {"max_level": 10})["items"]} == {
        "Glyph Flight", "Glinting Broadhead Quiver of the Mongoose", "Gloom Knuckle"}
    assert stash.list_items(conn, sid, {"tab": "Đồ cung"})["total"] == 5
    item = stash.list_items(conn, sid, {"q": "Blood"})["items"][0]
    assert "raw" not in item and item["requirements"] == {"level": 16, "dex": 31}
    assert "raw" in stash.get_item(conn, item["id"], include_raw=True)
    compact = stash.list_items(conn, sid, {"q": "Blood"}, compact=True)["items"][0]
    assert compact["mods"][0] == "Adds 3 to 5 Cold Damage" and "explicits" not in compact


def test_two_identical_real_items_wait_for_the_player(scoped):
    conn, scope = scoped
    first = stash.add_text(conn, text("quiver_normal.txt"), scope_id=scope["id"])
    second = stash.add_text(conn, text("quiver_normal.txt"), scope_id=scope["id"])
    assert first["status"] == "added"
    assert second["status"] == "review" and second["reason"] == "duplicate" and second["duplicate_of"] == first["item_id"]
    # nothing merged or counted on its own: the second row exists, pending
    assert stash.get_item(conn, second["item_id"])["status"] == "pending"
    stash.resolve_review(conn, second["item_id"], "distinct")
    assert stash.list_items(conn, scope["id"], {"status": "available"})["total"] == 2


def test_same_item_copied_again_in_a_scan(scoped):
    conn, scope = scoped
    session = stash.start_session(conn, scope["id"], "clipboard")
    a = stash.add_text(conn, text("quiver_rare.txt"), scope_id=scope["id"], source="clipboard", session_id=session)
    b = stash.add_text(conn, text("quiver_rare_crlf.txt"), scope_id=scope["id"], source="clipboard", session_id=session)
    assert a["status"] == "added" and b["status"] == "already" and b["reason"] == "copied_again"
    assert stash.list_items(conn, scope["id"])["total"] == 1
    forced = stash.add_text(conn, text("quiver_rare.txt"), scope_id=scope["id"], source="clipboard", session_id=session,
                            force_distinct=True)
    assert forced["status"] == "added"  # the player said it is a second, separate item
    s = stash.end_session(conn, session)
    assert (s["added"], s["duplicates"], s["review"], s["end_reason"]) == (2, 1, 0, "stopped")


def test_crafted_again_replaces_the_old_version(scoped):
    conn, scope = scoped
    old = stash.add_text(conn, text("quiver_rare.txt"), scope_id=scope["id"])
    crafted = text("quiver_rare.txt") + "\n+15 to Dexterity"
    new = stash.add_text(conn, crafted, scope_id=scope["id"])
    assert new["status"] == "review" and new["reason"] == "changed" and new["duplicate_of"] == old["item_id"]
    stash.resolve_review(conn, new["item_id"], "replace")
    with pytest.raises(LookupError):  # the old version is deleted
        stash.get_item(conn, old["item_id"])
    assert stash.get_item(conn, new["item_id"])["status"] == "available"


def test_item_worn_by_the_character_is_held(scoped):
    conn, scope = scoped
    r = stash.add_text(conn, WORN_QUIVER, scope_id=scope["id"])
    assert r["status"] == "review" and r["reason"] == "equipped" and r["equipped_slot"] == "Weapon 2"
    preview = stash.preview_text(conn, WORN_QUIVER)
    assert preview["would"]["reason"] in ("equipped", "duplicate")
    assert [e["slot"] for e in preview["equipped_in_slots"]] == ["Weapon 2"]


JEWEL = """Item Class: Jewels
Rarity: Rare
Empyrean Joy
Emerald
--------
Item Level: 69
--------
{ Prefix Modifier "Rancorous" (Tier: 1) — Damage, Critical, Ailment }
14(12-18)% increased Magnitude of Damaging Ailments you inflict with Critical Hits
{ Prefix Modifier "Bolting" (Tier: 1) — Damage, Attack }
10(9-12)% increased Damage with Crossbows
{ Suffix Modifier "of the Leviathan" (Tier: 1) — Elemental, Lightning, Resistance }
+1% to Maximum Lightning Resistance
--------
Place into an allocated Jewel Socket on the Passive Skill Tree. Right click to remove from the Socket."""

# The jewel socketed in the fixture's tree (item 5 of minimal_pob.xml, node 26725), as the game would copy it.
SOCKETED_JEWEL = """Item Class: Jewels
Rarity: Magic
Sapphire Jewel of the Test
--------
Item Level: 40
--------
+10% to Cold Resistance"""


def test_jewel_is_stored(scoped):
    conn, scope = scoped
    assert stash.preview_text(conn, JEWEL)["would"] == {"action": "add"}
    r = stash.add_text(conn, JEWEL, scope_id=scope["id"], source="clipboard")
    assert r["status"] == "added"
    item = stash.get_item(conn, r["item_id"])
    assert (item["type"], item["category"], item["slots"]) == ("Jewel", "jewel", [])
    assert stash.list_items(conn, scope["id"], {"category": "jewel"})["total"] == 1


def test_jewel_socketed_in_the_tree_is_held(scoped):
    conn, scope = scoped
    r = stash.add_text(conn, SOCKETED_JEWEL, scope_id=scope["id"])
    assert r["status"] == "review" and r["reason"] == "equipped" and r["equipped_slot"] == "Jewel 26725"
    preview = stash.preview_text(conn, JEWEL)
    assert [e["slot"] for e in preview["equipped_in_slots"]] == ["Jewel 26725"]
    side = desktop.Api().stash_item(r["item_id"])
    assert [e["slot"] for e in side["equipped"]] == ["Jewel 26725"]
    # Gear comparisons are unchanged: socketed jewels are only added on request.
    worn, _ = stash.equipped_items(conn)
    assert not any(e["slot"].startswith("Jewel ") for e in worn)


def test_not_equipment_and_unknown_base(scoped):
    conn, scope = scoped
    assert stash.add_text(conn, text("currency.txt"), scope_id=scope["id"])["status"] == "ignored"
    unid = stash.add_text(conn, text("rare_unidentified.txt"), scope_id=scope["id"])
    assert unid["status"] == "review" and unid["reason"] == "unidentified"
    with pytest.raises(Exception):
        stash.add_text(conn, text("chat_message.txt"), scope_id=scope["id"])
    assert stash.list_items(conn, scope["id"])["total"] == 1


def test_paste_waystone(scoped):
    _, scope = scoped
    raw = text("waystone_magic.txt").rstrip("\n")
    api = desktop.Api()
    preview = api.stash_preview(raw)
    assert preview["would"]["action"] == "add"
    assert preview["item"]["properties"] == {
        "Monster Level": "65", "Revives Available": "5", "Item Rarity": "+14%", "Waystone Drop Chance": "+10%",
    }
    result = api.stash_add(raw, scope["id"], "Maps")
    assert result["status"] == "added"
    item = api.stash_item(result["item_id"], include_raw=True)
    assert item["name"] == "Waystone (Tier 1) of the Prism"
    assert item["type"] == "Waystone" and item["slots"] == []
    assert item["status"] == "available" and item["tab"] == "Maps"
    assert item["raw"] == raw and item["item_level"] == 64
    assert item["explicits"] == ["+22% Monster Elemental Resistances"]
    assert not item["unknown_lines"]
    assert api.stash_list(scope["id"], {"category": "waystone"})["total"] == 1


def test_tab_archive_restore_and_undo(scoped):
    conn, scope = scoped
    item = stash.add_text(conn, text("ring_normal_copy.txt"), scope_id=scope["id"])["item_id"]
    moved = stash.set_tab(conn, item, "Nhẫn")
    assert moved["tab"] == "Nhẫn" and moved["version"] == 2
    with pytest.raises(stash.Conflict):
        stash.set_tab(conn, item, "Khác", expected_version=1)
    sold = stash.set_status(conn, item, "archived", "sold")
    assert sold["status"] == "archived" and sold["archived_reason"] == "sold"
    assert stash.list_items(conn, scope["id"])["total"] == 0
    assert stash.list_items(conn, scope["id"], {"status": "archived"})["total"] == 1
    stash.undo(conn, scope["id"])  # undo the archive
    assert stash.get_item(conn, item)["status"] == "available"
    stash.undo(conn, scope["id"])  # undo the tab move
    assert stash.get_item(conn, item)["tab"] is None
    stash.undo(conn, scope["id"])  # undo the add
    with pytest.raises(LookupError):
        stash.get_item(conn, item)
    with pytest.raises(LookupError):
        stash.undo(conn, scope["id"])


def test_delete_items_and_undo_the_batch(scoped):
    conn, scope = scoped
    sid = scope["id"]
    ids = [stash.add_text(conn, text(n), scope_id=sid, tab="T")["item_id"] for n in ("quiver_rare.txt", "bow_rare.txt", "body_rare.txt")]
    before = stash.get_item(conn, ids[1], include_raw=True)
    revision = stash.scope_by_id(conn, sid)["revision"]
    out = stash.delete_items(conn, sid, ids[:2])
    assert out["deleted"] == 2 and len(out["event_ids"]) == 2
    assert stash.list_items(conn, sid)["total"] == 1
    for i in ids[:2]:
        with pytest.raises(LookupError):
            stash.get_item(conn, i)
    assert stash.scope_by_id(conn, sid)["revision"] > revision
    latest = stash.recent_events(conn, sid)[0]
    assert latest["kind"] == "delete" and latest["name"]  # named from the deleted copy
    assert stash.undo_many(conn, sid, out["event_ids"])["undone"] == 2
    back = stash.get_item(conn, ids[1], include_raw=True)
    keys = ("name", "raw", "tab", "mods", "version", "status")
    assert {k: back[k] for k in keys} == {k: before[k] for k in keys}
    assert stash.list_items(conn, sid)["total"] == 3
    with pytest.raises(stash.Conflict):  # each event is undone once
        stash.undo_many(conn, sid, out["event_ids"])
    with pytest.raises(LookupError):  # all or none
        stash.delete_items(conn, sid, [ids[0], 999999])
    assert stash.list_items(conn, sid)["total"] == 3


def test_undo_delete_when_the_id_was_taken_meanwhile(scoped):
    conn, scope = scoped
    sid = scope["id"]
    last = stash.add_text(conn, text("bow_rare.txt"), scope_id=sid)["item_id"]
    ev = stash.delete_items(conn, sid, [last])["event_ids"][0]
    newer = stash.add_text(conn, text("quiver_rare.txt"), scope_id=sid)["item_id"]
    assert newer == last  # SQLite hands the highest id out again
    back = stash.undo(conn, sid, ev)
    assert back["undone"] == "delete" and back["item_id"] not in (last, None)
    assert stash.get_item(conn, back["item_id"])["name"] == "Blood Song"
    assert stash.list_items(conn, sid)["total"] == 2


def test_resolving_a_review_deletes_the_copy_that_is_not_kept(scoped):
    conn, scope = scoped
    sid = scope["id"]
    first = stash.add_text(conn, text("quiver_normal.txt"), scope_id=sid)["item_id"]
    second = stash.add_text(conn, text("quiver_normal.txt"), scope_id=sid)["item_id"]
    resolved = stash.resolve_review(conn, second, "same")
    assert resolved["deleted"] is True and resolved["event_id"]
    assert stash.scope_view(conn, stash.scope_by_id(conn, sid))["counts"] == {"pending": 0, "available": 1, "archived": 0}
    stash.undo(conn, sid)  # the deleted copy comes back, still waiting for review
    assert stash.get_item(conn, second)["status"] == "pending"
    assert stash.resolve_review(conn, second, "not_owned")["deleted"] is True
    with pytest.raises(LookupError):
        stash.get_item(conn, second)
    assert stash.get_item(conn, first)["status"] == "available"


def test_undo_does_not_overwrite_a_newer_change(scoped):
    conn, scope = scoped
    item = stash.add_text(conn, text("ring_normal_copy.txt"), scope_id=scope["id"])["item_id"]
    stash.set_tab(conn, item, "A")
    first_move = stash.recent_events(conn, scope["id"])[0]["id"]
    stash.set_tab(conn, item, "B")
    with pytest.raises(stash.Conflict):
        stash.undo(conn, scope["id"], first_move)
    assert stash.get_item(conn, item)["tab"] == "B"


def test_change_based_on_a_stale_read_is_refused(scoped):
    # Two bridge threads (or the window and the MCP server) read the item, then both write.
    conn, scope = scoped
    item = stash.add_text(conn, text("ring_normal_copy.txt"), scope_id=scope["id"])["item_id"]
    stale = stash.get_row(conn, item)
    stash.set_tab(conn, item, "A", expected_version=stale["version"])
    events = len(stash.recent_events(conn, scope["id"]))
    with pytest.raises(stash.Conflict), conn:
        stash._change(conn, stale, "update", stale["version"], tab="B")
    assert stash.get_item(conn, item)["tab"] == "A"
    assert len(stash.recent_events(conn, scope["id"])) == events
    stash.undo(conn, scope["id"])  # the accepted change can still be undone
    assert stash.get_item(conn, item)["tab"] is None


def test_leagues_are_separate(scoped):
    conn, scope = scoped
    stash.add_text(conn, text("quiver_rare.txt"), scope_id=scope["id"])
    other = stash.get_scope(conn, "Hardcore")
    assert other["id"] != scope["id"]
    assert stash.list_items(conn, other["id"])["total"] == 0
    stash.add_text(conn, text("quiver_rare.txt"), scope_id=other["id"])  # no duplicate across leagues
    assert stash.list_items(conn, other["id"])["items"][0]["status"] == "available"
    stash.set_league(conn, "Hardcore")
    assert stash.get_scope(conn)["id"] == other["id"]


def test_import_preview_and_confirm(scoped):
    conn, scope = scoped
    prev = stash.import_preview(conn)
    roles = {e["xml_id"]: e for e in prev["items"]}
    assert prev["counts"] == {"equipped": 3, "unused": 1, "weapon_swap": 1, "socketed": 1, "other_set": 1}
    assert roles["1"]["importable"] is False and roles["4"]["importable"] is False
    assert roles["5"]["importable"] is False and "passive tree" in roles["5"]["why"]  # the socketed jewel
    assert roles["3"]["importable"] and roles["6"]["importable"]
    with pytest.raises(stash.StashError):
        stash.confirm_import(conn, prev["snapshot_id"], ["5"])
    with pytest.raises(stash.StashError):
        stash.confirm_import(conn, prev["snapshot_id"], ["3", "1"])  # a worn item: nothing stored
    assert stash.list_items(conn, scope["id"])["total"] == 0
    done = stash.confirm_import(conn, prev["snapshot_id"], ["3", "6"], tab="Từ PoB")
    assert done["added"] == 2
    items = stash.list_items(conn, scope["id"])["items"]
    assert {i["name"] for i in items} == {"Glinting Broadhead Quiver of the Mongoose", "Spare Dome"}
    assert all(i["source"] == "pob" and i["tab"] == "Từ PoB" for i in items)
    again = stash.confirm_import(conn, prev["snapshot_id"], ["3"])
    assert again["results"][0]["status"] == "already" and again["results"][0]["reason"] == "same_unique_id"


def test_import_rolls_back_when_one_item_fails(scoped, monkeypatch):
    conn, scope = scoped
    prev = stash.import_preview(conn)
    real = stash._insert
    calls = []

    def failing(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk full")
        return real(*a, **k)

    monkeypatch.setattr(stash, "_insert", failing)
    with pytest.raises(sqlite3.OperationalError):
        stash.confirm_import(conn, prev["snapshot_id"], ["3", "6"])
    assert stash.list_items(conn, scope["id"])["total"] == 0
    assert stash.scope_by_id(conn, scope["id"])["revision"] == 0
    assert conn.execute("SELECT count(*) FROM stash_sessions").fetchone()[0] == 0


def test_cleaning_snapshots_keeps_the_stash(scoped):
    conn, scope = scoped
    stash.add_text(conn, text("quiver_rare.txt"), scope_id=scope["id"])
    character.import_source(conn, str(FIX / "minimal_pob.xml").replace("minimal", "minimal"))  # same file: unchanged
    conn.execute("DELETE FROM character_snapshots")
    conn.commit()
    assert stash.list_items(conn, scope["id"])["total"] == 1
    assert cleanup._prune_snapshots(conn, 1, dry_run=False) == 0
    assert stash.list_items(conn, scope["id"])["total"] == 1


def test_stale_scan_sessions_are_closed(scoped):
    conn, scope = scoped
    s = stash.start_session(conn, scope["id"], "clipboard")
    assert stash.close_stale_sessions(conn) == 0
    later = datetime.now(timezone.utc) + timedelta(minutes=10)
    assert stash.close_stale_sessions(conn, later) == 1
    assert stash.session_view(conn, s)["end_reason"] == "interrupted"


def test_old_database_migrates_twice_without_losing_data(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2C_HOME", str(tmp_path))
    path = db.db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE gems(gem_key TEXT PRIMARY KEY, name TEXT NOT NULL, gem_type TEXT, tags TEXT,
                          is_support INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
        CREATE TABLE builds(id INTEGER PRIMARY KEY, title TEXT NOT NULL UNIQUE, author TEXT, link TEXT, ascendancy TEXT,
                            source_name TEXT, content_hash TEXT NOT NULL, imported_at TEXT NOT NULL);
        CREATE TABLE character_snapshots(id INTEGER PRIMARY KEY, character TEXT, level INTEGER, saved_at TEXT NOT NULL,
                            imported_at TEXT NOT NULL, source TEXT NOT NULL, content_hash TEXT NOT NULL UNIQUE, data BLOB NOT NULL);
        INSERT INTO builds VALUES(1, 'Old guide', NULL, NULL, NULL, NULL, 'h', '2026-12-01');
        INSERT INTO character_snapshots VALUES(1, 'me', 10, '2026-12-01', '2026-12-01', 'x', 'h', x'00');
        INSERT INTO meta VALUES('character_name', 'me');
    """)
    old.commit()
    old.close()
    for _ in range(2):
        c = db.connect()
        assert c.execute("SELECT title FROM builds").fetchone()[0] == "Old guide"
        assert c.execute("SELECT count(*) FROM character_snapshots").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM stash_items").fetchone()[0] == 0
        assert "family" in {r["name"] for r in c.execute("PRAGMA table_info(gems)")}
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        c.close()
    backups = list((tmp_path / "backups").glob("*.db"))
    assert len(backups) == 1
    b = sqlite3.connect(backups[0])
    assert b.execute("SELECT title FROM builds").fetchone()[0] == "Old guide"
    b.close()
