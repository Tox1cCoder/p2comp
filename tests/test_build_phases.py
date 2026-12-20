"""Guides whose stages are phases (Early / Midgame / Uber Endgame) rather than level ranges."""

import json
import sqlite3

import pytest

from poe2c import builds, character, db, desktop
from test_character import pob_xml, to_code

TITLE = "[1.0] Fubgun Ice Shot Deadeye"
PHASES = ["Uber Endgame", "Hybrid swap", "Early", "Midgame"]  # file order differs from the guide's


def _write(folder, stage_name, skills=()):
    folder.mkdir(exist_ok=True)
    (folder / f"{stage_name.partition(' - ')[0]}.build").write_text(json.dumps({
        "author": "Fubgun", "link": "https://mobalytics.gg/poe-2/builds/ice-shot-deadeye", "name": stage_name,
        "ascendancy": "Ranger1", "passives": [], "inventory_slots": [],
        "skills": [{"id": f"Metadata/Items/Gem/{s}", "support_skills": []} for s in skills],
    }), encoding="utf-8")


@pytest.fixture
def phase_guide(conn, tmp_path):
    folder = tmp_path / "endgame"
    for phase in PHASES:
        _write(folder, f"{phase} - {TITLE}", skills=["SkillGemIceShot"] + (["SkillGemSnipe"] if phase == "Midgame" else []))
    result = builds.import_path(conn, folder)
    return folder, result


def test_phases_are_ordered_early_to_late_without_level_warnings(conn, phase_guide):
    _, result = phase_guide
    assert not any("level range" in w for w in result["warnings"])
    b = builds.list_builds(conn)[0]
    assert [s["label"] for s in b["stages"]] == ["Early", "Midgame", "Hybrid swap", "Uber Endgame"]
    assert all(s["levels"] is None and s["phase"] == s["key"] for s in b["stages"])
    assert b["chosen_stage"] is None
    assert b["current"]["label"] == "Early" and b["current"]["selected_by"] == "first"


def test_unchosen_phase_guide_shows_the_first_phase_with_a_hint(conn, phase_guide):
    view = builds.stage_view(conn)
    assert view["stage"]["label"] == "Early" and view["stage"]["selected_by"] == "first"
    assert "set_build_stage" in view["stage_hint"]
    assert view["next_stage"] == {"name": f"Midgame - {TITLE}", "label": "Midgame", "phase": "Midgame", "from_level": None}
    # A level cannot choose a phase.
    assert builds.stage_view(conn, 90)["stage"]["label"] == "Early"


def test_chosen_phase_is_used_everywhere_and_survives_a_reimport(conn, phase_guide):
    folder, _ = phase_guide
    chosen = builds.set_current_stage(conn, "mid")
    assert chosen["current_stage"]["label"] == "Midgame"

    view = builds.stage_view(conn)
    assert view["stage"]["label"] == "Midgame" and view["stage"]["selected_by"] == "chosen"
    assert "stage_hint" not in view
    assert builds.stage_view(conn, stage="uber")["stage"]["label"] == "Uber Endgame"
    assert builds.stage_view(conn, stage=3)["stage"]["label"] == "Hybrid swap"

    character.import_source(conn, to_code(pob_xml(level=66)), "Hero")
    cmp = character.compare(conn, character="Hero", sync=False)
    assert cmp["stage"]["label"] == "Midgame" and cmp["stage"]["selected_by"] == "chosen"
    assert cmp["stages"] == ["Early", "Midgame", "Hybrid swap", "Uber Endgame"]
    assert character.compare(conn, character="Hero", sync=False, stage="Early")["stage"]["label"] == "Early"

    _write(folder, f"Midgame - {TITLE}", skills=["SkillGemIceShot"])  # the guide is updated
    assert builds.import_path(conn, folder)["status"] == "updated"
    assert builds.list_builds(conn)[0]["chosen_stage"] == "Midgame"
    assert builds.stage_view(conn)["stage"]["label"] == "Midgame"

    assert builds.set_current_stage(conn, "auto")["current_stage"] is None
    assert builds.stage_view(conn)["stage"]["selected_by"] == "first"


def test_stage_names_that_do_not_match_say_what_exists(conn, phase_guide):
    with pytest.raises(LookupError, match="no stage matches 'Act 3'.*1: Early; 2: Midgame"):
        builds.set_current_stage(conn, "Act 3")
    with pytest.raises(LookupError, match="stage 9 does not exist"):
        builds.stage_view(conn, stage=9)
    with pytest.raises(LookupError, match="'a' matches several stages"):
        builds.stage_view(conn, stage="a")  # part of every stage name (the title)


def test_changes_between_phases_need_stage_names(conn, phase_guide):
    diff = builds.stage_changes(conn, build=None, from_stage="Early", to_stage="Midgame")
    assert diff["from_stage"]["label"] == "Early" and diff["to_stage"]["label"] == "Midgame"
    assert [s["name"] for s in diff["skills_added"]] == ["SkillGemSnipe"]  # not in the test game data
    with pytest.raises(LookupError, match="phases without level ranges: give from_stage"):
        builds.stage_changes(conn, 60, 70)
    with pytest.raises(LookupError, match="give to_stage"):
        builds.stage_changes(conn, from_stage="Early")


def test_each_phase_has_its_own_note(conn, phase_guide):
    api = desktop.Api()
    bid = phase_guide[1]["build_id"]
    assert api.save_guide_note(bid, "Early", "early text") == {"body": "early text"}
    assert api.save_guide_note(bid, "Midgame", "mid text") == {"body": "mid text"}
    assert "error" in api.save_guide_note(bid, "1-100", "no such range")
    assert builds.stage_view(conn, stage="Early")["guide_notes"]["stage"] == "early text"
    assert builds.stage_view(conn, stage="Midgame")["guide_notes"]["stage"] == "mid text"
    assert builds.stage_view(conn, stage="Uber")["guide_notes"]["stage"] == ""


def test_leveled_guide_with_a_phase_follows_the_level_until_one_is_chosen(conn, tmp_path):
    folder = tmp_path / "mixed"
    for name in ("lvl 1-30 - Guide", "lvl 31-60 - Guide", "Endgame - Guide"):
        _write(folder, name)
    builds.import_path(conn, folder)
    assert [s["label"] for s in builds.list_builds(conn)[0]["stages"]] == ["lv 1-30", "lv 31-60", "Endgame"]
    assert builds.list_builds(conn)[0]["current"] is None  # no level, nothing chosen
    assert builds.list_builds(conn, level=40)[0]["current"]["label"] == "lv 31-60"
    assert builds.list_builds(conn, level=75)[0]["current"]["label"] == "Endgame"  # past the leveled stages
    assert builds.stage_view(conn, 12)["stage"]["label"] == "lv 1-30"

    builds.set_current_stage(conn, "lv 1-30")
    assert builds.list_builds(conn, level=75)[0]["current"]["selected_by"] == "chosen"
    assert builds.stage_view(conn)["stage"]["label"] == "lv 1-30"
    assert builds.stage_view(conn, 45)["stage"]["label"] == "lv 31-60"  # a level asked for wins
    assert builds.stage_changes(conn, 10, 45)["to_stage"]["label"] == "lv 31-60"


def test_migration_orders_phases_and_moves_their_shared_note(tmp_path):
    path = tmp_path / "user.db"
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO builds(id, title, content_hash, imported_at) VALUES(1, 'G', 'h', 't')")
        for idx, name in enumerate(["Early - G", "Hybrid swap - G", "Midgame - G", "Uber Endgame - G"]):  # name order
            conn.execute("INSERT INTO build_stages VALUES(1, ?, ?, 1, 100, ?)", (idx, name, db.pack({})))
        conn.execute("INSERT INTO guide_notes VALUES(1, '1-100', 'old note')")
        conn.execute("INSERT INTO guide_notes VALUES(1, '', 'common')")
    conn.close()
    with sqlite3.connect(path) as old:  # back to a version 2 database
        old.execute("ALTER TABLE builds DROP COLUMN current_stage")
        old.execute("PRAGMA user_version=2")
    old.close()

    conn = db.connect(path)
    names = [r[0] for r in conn.execute("SELECT name FROM build_stages WHERE build_id=1 ORDER BY idx")]
    assert names == ["Early - G", "Midgame - G", "Hybrid swap - G", "Uber Endgame - G"]
    assert dict(conn.execute("SELECT levels, body FROM guide_notes")) == {"Early": "old note", "": "common"}
    assert conn.execute("SELECT current_stage FROM builds").fetchone()[0] is None
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert (tmp_path / "backups" / "user-schema2.db").exists()
    conn.close()


def test_mcp_tools_choose_and_use_a_phase(conn, phase_guide):
    from poe2c import gamedata, passivemap
    from test_passivemap import tree_with_geometry
    from test_stash_mcp import call

    passivemap.save_layout(conn, passivemap.build_layout(tree_with_geometry(), gamedata._passive_kind))
    conn.commit()
    character.import_source(conn, to_code(pob_xml(level=66)), "Hero")
    assert call("compare_to_build")["stage_hint"].startswith("This guide's stages are phases")
    chosen = call("set_build_stage", stage="Midgame")
    assert chosen["current_stage"]["label"] == "Midgame"
    listed = call("list_builds")[0]
    assert listed["chosen_stage"] == "Midgame" and listed["current"]["selected_by"] == "chosen"
    assert call("compare_to_build")["stage"]["label"] == "Midgame"
    assert call("compare_to_build", stage="2")["stage"]["label"] == "Midgame"
    assert call("get_build_stage")["stage"]["label"] == "Midgame"
    assert call("get_build_stage", stage="Uber")["stage"]["label"] == "Uber Endgame"
    diff = call("compare_build_stages", from_stage="Early", to_stage="Midgame")
    assert diff["to_stage"]["label"] == "Midgame"
    early = call("get_passive_path", stage="Early")
    assert early["stage"]["label"] == "Early", early
    assert call("get_passive_path")["stage"]["label"] == "Midgame"
    assert call("set_build_stage", stage="auto")["current_stage"] is None


def test_cli_chooses_a_stage(conn, phase_guide, capsys):
    from poe2c import cli

    assert cli.main(["use-stage", "Hybrid"]) == 0
    assert '"label": "Hybrid swap"' in capsys.readouterr().out
    assert cli.main(["stage"]) == 0
    assert '"selected_by": "chosen"' in capsys.readouterr().out
    assert cli.main(["diff", "--from-stage", "Early", "--to-stage", "Uber"]) == 0
    assert '"label": "Uber Endgame"' in capsys.readouterr().out


def test_app_chooses_a_stage_and_marks_it(conn, phase_guide):
    api = desktop.Api()
    bid = phase_guide[1]["build_id"]
    character.import_source(conn, to_code(pob_xml(level=66)), "Hero")
    assert api.set_stage(bid, "3")["current_stage"]["label"] == "Hybrid swap"
    ov = api.overview(sync=False)
    assert ov["builds"][0]["current"]["label"] == "Hybrid swap"
    assert ov["compare"]["stage"]["label"] == "Hybrid swap"
    assert api.stage(None, bid, 2)["stage"]["label"] == "Midgame"
    assert api.stage_changes(None, None, bid, 1, 2)["to_stage"]["label"] == "Midgame"
    assert "error" in api.set_stage(bid, "Act 3")
    assert api.set_stage(bid, "auto")["current_stage"] is None


def test_app_compares_with_the_latest_guide_when_none_is_picked(conn, phase_guide, tmp_path):
    _write(tmp_path / "leveling", "lvl 1-30 - Leveling guide")
    leveling = builds.import_path(conn, tmp_path / "leveling")["build_id"]
    character.import_source(conn, to_code(pob_xml(level=20)), "Hero")
    ov = desktop.Api().overview(sync=False)
    assert ov["compare"]["build"] == "Leveling guide"  # newest first, not "several builds imported"
    assert ov["builds"][0]["id"] == leveling
    assert desktop.Api().overview(build=phase_guide[1]["build_id"], sync=False)["compare"]["build"] == TITLE
