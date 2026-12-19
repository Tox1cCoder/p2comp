import json
import shutil
import zipfile

import pytest

from poe2c import buildfile, builds, gamedata

from conftest import needs_sample, TREE_LUA


@needs_sample
def test_read_sample_zip(sample_zip):
    guide = buildfile.read(sample_zip)
    assert guide.title == "[1.0] Ice Shot Deadeye Leveling Guide by Fubgun"
    assert guide.author == "Fubgun"
    assert guide.ascendancy == "Ranger1"
    assert [(s.level_min, s.level_max) for s in guide.stages] == [(1, 14), (15, 21), (22, 30), (31, 41), (42, 59), (60, 100)]
    last = guide.stages[-1]
    ids = [p["id"] for p in last.passives]
    assert len(ids) == len(set(ids)), "duplicate passives must be dropped"
    assert any("duplicate passive" in w for w in last.warnings)
    ice_shot = next(s for s in last.skills if s["id"] == "SkillGemIceShot")
    assert ice_shot["from"] == 14
    assert "SupportGemMartialTempoTwo" in ice_shot["supports"]


def test_level_range_parsing():
    assert buildfile._level_range("1-14/act 1 - x") == (1, 14)
    assert buildfile._level_range("lvl 22-30 - x") == (22, 30)
    assert buildfile._level_range("lvl 60+ - x") == (60, 100)
    assert buildfile._level_range("Endgame") is None


@needs_sample
def test_import_is_idempotent_and_reports_changes(conn, tmp_path, sample_zip):
    first = builds.import_path(conn, sample_zip)
    assert first["status"] == "imported" and first["stages"] == 6
    assert builds.import_path(conn, sample_zip)["status"] == "unchanged"

    # Same guide, one stage file edited: re-import updates in place and names the stage.
    edited = tmp_path / sample_zip.name
    with zipfile.ZipFile(sample_zip) as src, zipfile.ZipFile(edited, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.startswith("lvl 60+"):
                data = data.replace(b'"Thawing Charm"', b'"Golden Charm"')
            dst.writestr(name, data)
    second = builds.import_path(conn, edited)
    assert second["status"] == "updated" and second["build_id"] == first["build_id"]
    assert second["changes"] == ["changed gear in: lvl 60+ - [1.0] Ice Shot Deadeye Levelin"]
    assert conn.execute("SELECT count(*) FROM builds").fetchone()[0] == 1


@needs_sample
def test_stage_view_resolves_names(conn, sample_zip):
    builds.import_path(conn, sample_zip)
    view = builds.stage_view(conn, 35)
    assert view["stage"]["levels"] == "31-41"
    assert view["next_stage"]["from_level"] == 42
    assert view["build"]["ascendancy"] == "Deadeye (Ranger)"
    ice = next(s for s in view["skills"] if s["name"] == "Ice Shot")
    assert "Rapid Attacks II" in ice["supports"]
    assert [n["name"] for n in view["passives"]["notables"]] == ["Deep Freeze"]
    # Ids missing from the (tiny) test game data stay visible as ids.
    assert "cold45" in view["unresolved_ids"]


@needs_sample
def test_stage_selection_bounds(conn, sample_zip):
    builds.import_path(conn, sample_zip)
    assert builds.stage_view(conn, 1)["stage"]["levels"] == "1-14"
    assert builds.stage_view(conn, 14)["stage"]["levels"] == "1-14"
    assert builds.stage_view(conn, 15)["stage"]["levels"] == "15-21"
    assert builds.stage_view(conn, 95)["stage"]["levels"] == "60-100"


@needs_sample
def test_stage_changes(conn, sample_zip):
    builds.import_path(conn, sample_zip)
    d = builds.stage_changes(conn, 41, 42)
    assert d["from_stage"]["levels"] == "31-41" and d["to_stage"]["levels"] == "42-59"
    assert d["skills_added"] or d["skills_removed"] or d["supports_changed"]


def test_no_build_imported(conn):
    with pytest.raises(LookupError):
        builds.stage_view(conn, 10)


def test_rejects_tree_with_display_names(conn):
    broken = TREE_LUA.replace('stringId = "cold48"', 'stringId = "Deep Freeze"').replace(
        'stringId = "attributes29"', 'stringId = "Attribute"')
    with pytest.raises(gamedata.DataQualityError):
        gamedata.load(conn, gamedata.Sources(gems_lua="return {}", tree_lua=broken, origin="t", tree_version="1_0"))
    # The previous data is untouched.
    assert conn.execute("SELECT name FROM passives WHERE string_id='cold48'").fetchone()[0] == "Deep Freeze"


def test_clean_text():
    assert buildfile.clean_text("use <rgb(242, 191, 67)>{Pounce} for movement") == "use Pounce for movement"
    assert buildfile.clean_text("plain") == "plain"


def _write_stage(folder, file_name, stage_name):
    path = folder / file_name
    path.write_text(json.dumps({
        "author": "Fubgun", "link": "https://mobalytics.gg/poe-2/builds/x", "name": stage_name,
        "ascendancy": "Ranger1", "skills": [], "passives": [], "inventory_slots": [],
    }), encoding="utf-8")
    return path


def test_build_files_picked_together_make_one_guide(conn, tmp_path):
    # Mobalytics cuts each stage name at a different length, so each file alone has its own title.
    files = [
        _write_stage(tmp_path, "a.build", "1-14act 1 - [1.0] Ice Shot Deadeye Leve"),
        _write_stage(tmp_path, "b.build", "lvl 22-30 - [1.0] Ice Shot Deadeye Level"),
        _write_stage(tmp_path, "c.build", "lvl 42-59 - [1.0] Ice Shot Deadeye Level"),
        _write_stage(tmp_path, "d.build", "lvl 60+ - [1.0] Ice Shot Deadeye Levelin"),
    ]
    results = builds.import_paths(conn, files)
    assert [r["status"] for r in results] == ["imported"]
    assert results[0]["stages"] == 4
    assert results[0]["title"] == "[1.0] Ice Shot Deadeye Levelin"
    assert conn.execute("SELECT count(*) FROM builds").fetchone()[0] == 1
    assert builds.import_paths(conn, list(reversed(files)))[0]["status"] == "unchanged"


def test_import_paths_keeps_zips_separate(conn, tmp_path):
    stage = _write_stage(tmp_path, "a.build", "lvl 1-10 - Guide A")
    archive = tmp_path / "Guide B.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(_write_stage(tmp_path, "b.build", "lvl 1-10 - Guide B"), "b.build")
    results = builds.import_paths(conn, [archive, stage])
    assert sorted(r["title"] for r in results) == ["Guide A", "Guide B"]


def test_zip_and_extracted_files_are_one_guide(conn, tmp_path):
    # From the zip the title is whole; from its extracted files it is cut short. Either order, one build.
    extracted = tmp_path / "out"
    extracted.mkdir()
    files = [
        _write_stage(extracted, "a.build", "lvl 1-14 - Ice Shot Deadeye Leve"),
        _write_stage(extracted, "b.build", "lvl 15-30 - Ice Shot Deadeye Levelin"),
    ]
    archive = tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for f in files:
            zf.write(f, f.name)

    assert builds.import_paths(conn, files)[0]["title"] == "Ice Shot Deadeye Levelin"
    renamed = builds.import_paths(conn, [archive])[0]
    assert renamed["status"] == "unchanged" and renamed["title"] == archive.stem
    again = builds.import_paths(conn, files)[0]
    assert again["status"] == "unchanged" and again["title"] == archive.stem
    assert [r["title"] for r in conn.execute("SELECT title FROM builds")] == [archive.stem]


def test_extracted_folder_name_is_the_title(conn, tmp_path):
    folder = tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun"
    folder.mkdir()
    files = [_write_stage(folder, "a.build", "lvl 1-14 - Ice Shot Deadeye Lev")]
    assert builds.import_paths(conn, files)[0]["title"] == folder.name


def _write_guide(folder, link="https://mobalytics.gg/poe-2/builds/x", gear="Thawing Charm"):
    folder.mkdir(parents=True, exist_ok=True)
    for file_name, stage_name in (("a.build", "lvl 1-14 - Ice Shot Deadeye Leve"),
                                  ("b.build", "lvl 15-30 - Ice Shot Deadeye Levelin")):
        (folder / file_name).write_text(json.dumps({
            "author": "Fubgun", "link": link, "name": stage_name, "ascendancy": "Ranger1",
            "skills": [], "passives": [],
            "inventory_slots": [{"inventory_id": "Belt", "additional_text": gear, "slot_x": 0, "slot_y": 0}],
        }), encoding="utf-8")
    return folder


def _zip_folder(folder, archive):
    with zipfile.ZipFile(archive, "w") as zf:
        for f in sorted(folder.glob("*.build")):
            zf.write(f, f.name)
    return archive


def test_folder_named_otherwise_updates_the_guide(conn, tmp_path):
    # Stage files extracted into Downloads (or any folder): the folder name is not the title.
    archive = _zip_folder(_write_guide(tmp_path / "src"), tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun.zip")
    first = builds.import_path(conn, archive)
    downloads = _write_guide(tmp_path / "Downloads", gear="Golden Charm")
    second = builds.import_path(conn, downloads)
    assert second["status"] == "updated" and second["build_id"] == first["build_id"]
    assert second["title"] == archive.stem
    assert [r["title"] for r in conn.execute("SELECT title FROM builds")] == [archive.stem]


def test_folder_named_after_the_guide_is_the_title(conn, tmp_path):
    folder = _write_guide(tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun")
    assert buildfile.read(folder).title == folder.name
    assert buildfile.read(_write_guide(tmp_path / "Downloads")).title == "Ice Shot Deadeye Levelin"


def test_browser_copy_suffix_is_not_part_of_the_title(tmp_path):
    archive = _zip_folder(_write_guide(tmp_path / "src"), tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun (1).zip")
    assert buildfile.read(archive).title == "Ice Shot Deadeye Leveling Guide by Fubgun"


def test_guide_moved_to_a_new_link_updates_the_guide(conn, tmp_path):
    old = _zip_folder(_write_guide(tmp_path / "old", link="https://mobalytics.gg/poe-2/profile/fubgun/builds/0-5-x"),
                      tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun.zip")
    first = builds.import_path(conn, old)
    moved = _write_guide(tmp_path / "Downloads", link="https://mobalytics.gg/poe-2/builds/x", gear="Golden Charm")
    second = builds.import_path(conn, moved)
    assert second["status"] == "updated" and second["build_id"] == first["build_id"]
    assert second["changes"] == ["changed gear in: lvl 1-14 - Ice Shot Deadeye Leve",
                                 "changed gear in: lvl 15-30 - Ice Shot Deadeye Levelin"]
    row = conn.execute("SELECT count(*), max(link) FROM builds").fetchone()
    assert tuple(row) == (1, "https://mobalytics.gg/poe-2/builds/x")


def test_other_guide_by_the_same_author_stays_separate(conn, tmp_path):
    builds.import_path(conn, _write_guide(tmp_path / "Ice Shot Deadeye Leveling Guide by Fubgun"))
    other = tmp_path / "Downloads"
    other.mkdir()
    _write_stage(other, "a.build", "lvl 1-14 - Lightning Arrow Deadeye")
    assert builds.import_path(conn, other)["status"] == "imported"
    assert conn.execute("SELECT count(*) FROM builds").fetchone()[0] == 2


def test_import_paths_reports_a_bad_file_and_imports_the_rest(conn, tmp_path):
    bad = tmp_path / "broken.zip"
    bad.write_bytes(b"not a zip")
    stage = _write_stage(tmp_path, "a.build", "lvl 1-10 - Guide A")
    results = builds.import_paths(conn, [bad, stage])
    assert results[0]["path"] == "broken.zip" and results[0]["error"]
    assert results[1]["status"] == "imported" and results[1]["title"] == "Guide A"
