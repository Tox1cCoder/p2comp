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
    assert result["text"] == "Build Overview\nUse Ice Shot & support.\nLevel 14\nGhi chú"
    assert "error" in api.guide_html_preview("<script>hidden()</script>")
    assert "error" in api.guide_html_preview("x" * 8_000_001)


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
