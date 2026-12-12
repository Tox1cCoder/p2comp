import shutil
import zipfile

import pytest

from poe2c import buildfile, builds, gamedata

from conftest import SAMPLE_ZIP, needs_sample, TREE_LUA


@needs_sample
def test_read_sample_zip():
    guide = buildfile.read(SAMPLE_ZIP)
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
def test_import_is_idempotent_and_reports_changes(conn, tmp_path):
    first = builds.import_path(conn, SAMPLE_ZIP)
    assert first["status"] == "imported" and first["stages"] == 6
    assert builds.import_path(conn, SAMPLE_ZIP)["status"] == "unchanged"

    # Same guide, one stage file edited: re-import updates in place and names the stage.
    edited = tmp_path / SAMPLE_ZIP.name
    with zipfile.ZipFile(SAMPLE_ZIP) as src, zipfile.ZipFile(edited, "w") as dst:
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
def test_stage_view_resolves_names(conn):
    builds.import_path(conn, SAMPLE_ZIP)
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
def test_stage_selection_bounds(conn):
    builds.import_path(conn, SAMPLE_ZIP)
    assert builds.stage_view(conn, 1)["stage"]["levels"] == "1-14"
    assert builds.stage_view(conn, 14)["stage"]["levels"] == "1-14"
    assert builds.stage_view(conn, 15)["stage"]["levels"] == "15-21"
    assert builds.stage_view(conn, 95)["stage"]["levels"] == "60-100"


@needs_sample
def test_stage_changes(conn):
    builds.import_path(conn, SAMPLE_ZIP)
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
