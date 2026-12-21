import json
import sqlite3

from poe2c import builds, character, db, desktop
from test_character import pob_xml, to_code


def test_guide_notes_follow_level_range_after_reimport(conn, tmp_path):
    api = desktop.Api()
    folder = tmp_path / "Guide"
    folder.mkdir()

    def add(levels):
        (folder / f"{levels}.build").write_text(json.dumps({"name": f"lvl {levels} - My guide"}))

    add("15-21")
    add("22-30")
    bid = builds.import_path(conn, folder)["build_id"]
    assert api.save_guide_note(bid, "", "Shared") == {"body": "Shared"}
    assert api.save_guide_note(bid, "15-21", "  Ghi chú <b>tự nhập</b>  ")["body"].startswith("Ghi")
    add("1-14")
    assert builds.import_path(conn, folder)["status"] == "updated"
    expected = {"common": "Shared", "stage": "Ghi chú <b>tự nhập</b>"}
    assert api.stage(18, bid)["guide_notes"] == expected
    assert api.stage(8, bid)["guide_notes"] == {"common": "Shared", "stage": ""}
    character.import_source(conn, to_code(pob_xml(level=20)), "Hero")
    assert character.compare(conn, bid, character="Hero", sync=False)["guide_notes"] == expected
    other = tmp_path / "Other"
    other.mkdir()
    (other / "stage.build").write_text(json.dumps({"name": "lvl 15-21 - another"}))
    other_id = builds.import_path(conn, other)["build_id"]
    assert api.stage(20, other_id)["guide_notes"] == {"common": "", "stage": ""}
    assert "error" in api.save_guide_note(bid, "11-21", "bad range")
    assert "error" in api.save_guide_note(bid, "", "x" * 100001)
    api.save_guide_note(bid, "15-21", " ")
    assert api.stage(20, bid)["guide_notes"] == {"common": "Shared", "stage": ""}


def test_html_preview_extracts_visible_text_only():
    api = desktop.Api()
    html = """<html><head><title>Title</title></head><nav>Menu</nav><main>
      <h2>Build Overview</h2><script>not a note</script><style>.none {}</style>
      <p>Use <img src="https://example.com/x" alt="Ice Shot"> &amp; <strong>support</strong>.</p>
      <p>Level 14<br>Ghi chú</p><footer>Other</footer></main></html>"""
    result = api.guide_html_preview(html)
    assert result == {"text": "■ Tổng quan\nUse Ice Shot & support.\nLevel 14\nGhi chú", "variant": None}
    assert api.guide_html_preview("<p>Menu</p><p>My own notes</p>") == {"text": "Menu\nMy own notes", "variant": None}
    assert "error" in api.guide_html_preview("<script>hidden()</script>")
    assert "error" in api.guide_html_preview("x" * 8_000_001)


def test_mobalytics_page_keeps_guide_text_and_selected_stage():
    def tabs(selected):
        return "".join(f'<div role="tab" aria-selected="{str(t == selected).lower()}"><span>{t}</span></div>'
                       for t in ("1-14/act 1", "lvl 22-30"))
    html = f"""<nav>Builds Tier list</nav><main><h2>Build Overview</h2><p>Vendor regex: "movem"</p>
      <h2>Build Variants</h2>{tabs("lvl 22-30")}<h2>Equipment</h2>{tabs("lvl 22-30")}<p>Set 1</p><p>1</p><p>5</p>
      <h2>Equipment Priority</h2><p>Bow: make a Recurve Bow.</p><p>Equipment</p>
      <h2>Skill Gems</h2>{tabs("lvl 22-30")}<p>1</p><p>Ice Shot</p><p>ice-bite-i</p><p>Ice Bite I</p>
      <p>To pick up a draggable item, press the space bar.</p>
      <h2>Gem Priority</h2><p>Snipe first.</p>
      <h2>Passive Tree</h2>{tabs("lvl 22-30")}<p>main:</p><p>45</p><p>123</p><p>set 1:</p><p>10</p>
      <p>Ascendancy order:</p><p>Point blank -> Endless Munitions</p>
      <h2>Quest Rewards</h2><p>Check which quests you’ve completed on your character</p><p>Choices</p><p>All</p>
      <p>Valley of the Titans — Medallion</p><p>30% increased Charm Charges gained</p><p>+1 Charm Slot</p>
      <p>Halls of the Dead — Tawhoa's Test</p><p>+5 to Dexterity</p>
      <h2>How it Plays</h2><p>Freeze, then Snipe.</p>
      <h2>Comments</h2><p>nice build</p><p>Featured Builds</p><p>Advertisement</p></main>"""
    result = desktop.Api().guide_html_preview(html)
    assert result["variant"] == "lvl 22-30"
    assert result["text"] == "\n\n".join([
        '■ Tổng quan\nVendor regex: "movem"',
        "■ Trang bị\nBow: make a Recurve Bow.\nEquipment",
        "■ Gem\nSnipe first.",
        "■ Cây passive\nAscendancy order:\nPoint blank -> Endless Munitions",
        "■ Phần thưởng quest guide chọn\n- Valley of the Titans — Medallion: 30% increased Charm Charges gained;"
        " +1 Charm Slot\n- Halls of the Dead — Tawhoa's Test: +5 to Dexterity",
        "■ Cách chơi\nFreeze, then Snipe.",
    ])


def test_mobalytics_stage_intro_under_variant_tabs_is_kept():
    tabs = "".join(f'<div role="tab" aria-selected="{str(t == "lvl 31-41").lower()}">'
                   f'<div><span>{t}</span></div><div></div></div>' for t in ("lvl 22-30", "lvl 31-41"))
    html = f"""<main><h2>Build Overview</h2><p>Leveling guide.</p>
      <h2>Build Variants</h2><div role="tablist">{tabs}</div>
      <p><span>Level 31 is when you swap to </span><a href="x"><img alt=""><span>Ice Shot</span></a><span>.</span></p>
      <h2>Equipment Priority</h2><p>Bow first.</p></main>"""
    result = desktop.Api().guide_html_preview(html)
    assert result["variant"] == "lvl 31-41"
    assert result["text"] == ("■ Tổng quan\nLeveling guide.\n\n■ Giới thiệu giai đoạn\n"
                              "Level 31 is when you swap to Ice Shot.\n\n■ Trang bị\nBow first.")


def test_migration_keeps_v1_data_and_makes_backup(tmp_path):
    path = tmp_path / "user.db"
    with sqlite3.connect(path) as old:
        old.executescript("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);"
                          "CREATE TABLE builds(id INTEGER PRIMARY KEY);"
                          "INSERT INTO meta VALUES('test', 'kept'); PRAGMA user_version=1;")
    old.close()
    conn = db.connect(path)
    assert db.get_meta(conn, "test") == "kept"
    assert conn.execute("SELECT COUNT(*) FROM guide_notes").fetchone()[0] == 0
    assert (tmp_path / "backups" / "user-schema1.db").exists()
    conn.close()


def test_current_database_skips_schema_initialization(tmp_path, monkeypatch):
    path = tmp_path / "user.db"
    conn = db.connect(path)
    with conn:
        db.set_meta(conn, "test", "kept")
    conn.close()

    def unexpected_migration(conn):
        raise AssertionError("Migration ran again on a current database")

    monkeypatch.setattr(db, "_migrate", unexpected_migration)
    conn = db.connect(path)
    try:
        assert db.get_meta(conn, "test") == "kept"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()
