"""Làm mới: PoB imports the character into its own save. PoB itself is replaced by a stand-in here."""

import json
import os
import re
import sys
from pathlib import Path

import pytest

from poe2c import character, desktop, pobapp, pobimport

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"
UI = Path(pobimport.__file__).parent / "ui" / "app.js"
NAME = "Tester"


def save_text(level: int = 30, name: str = NAME) -> str:
    xml = (FIX / "minimal_pob.xml").read_text(encoding="utf-8")
    xml = re.sub(r'lastCharacterHash="[^"]*"', f'lastCharacterHash="{character.name_hash(name)}"', xml)
    assert character.name_hash(name) in xml
    return xml.replace('level="30"', f'level="{level}"', 1)


@pytest.fixture
def pob(conn, tmp_path, monkeypatch):
    """A PoB folder with one save of the followed character, already read by the app."""
    folder = tmp_path / "PoB"
    (folder / "Builds").mkdir(parents=True)
    (folder / "Launch.lua").write_text("", encoding="utf-8")
    exe = folder / "Path of Building-PoE2.exe"
    exe.write_bytes(b"")
    save = folder / "Builds" / "Nhân vật.xml"
    save.write_text(save_text(), encoding="utf-8")
    os.utime(save, (1_700_000_000, 1_700_000_000))
    character.configure(conn, NAME, folder / "Builds")
    pobapp.set_exe(conn, exe)
    monkeypatch.setattr(pobapp, "is_running", lambda: False)
    return save


def code_of(conn) -> str:
    with pytest.raises(pobimport.ImportFailed) as e:
        pobimport.update_save(conn)
    return e.value.code


def test_import_updates_the_save_and_keeps_the_version_before(conn, pob, monkeypatch):
    def run(exe, save, name):
        assert (save, name) == (pob.resolve(), NAME)
        save.write_text(save_text(31), encoding="utf-8")
        return {"ok": True, "level": 31}
    monkeypatch.setattr(pobimport, "_run_pob", run)
    assert pobimport.update_save(conn) == {"status": "ok", "save": str(pob.resolve()), "level": 31}
    character.refresh(conn)
    levels = [r["level"] for r in conn.execute("SELECT level FROM character_snapshots ORDER BY id")]
    assert levels == [30, 31]


def test_refused_before_pob_is_started(conn, pob, monkeypatch):
    monkeypatch.setattr(pobimport, "_run_pob", lambda *a: pytest.fail("PoB must not start"))
    with monkeypatch.context() as m:
        m.setattr(pobapp, "is_running", lambda: True)
        assert code_of(conn) == "pob_open"
    with pobimport._lock:
        assert code_of(conn) == "busy"
    pob.write_text(save_text(name="Someone else"), encoding="utf-8")
    assert code_of(conn) == "no_save"  # never written over another character's save
    (pob.parent.parent / "Launch.lua").unlink()
    assert code_of(conn) == "no_pob"
    character.configure(conn, "", None)
    assert code_of(conn) == "no_character"


def test_only_a_save_in_the_builds_folder_is_updated(conn, pob, tmp_path):
    character.refresh(conn)
    outside = tmp_path / "shared.xml"
    outside.write_text(save_text(40), encoding="utf-8")
    character.import_source(conn, str(outside))  # newer than the save, but not PoB's own
    assert pobimport.find_save(conn, NAME) == pob.resolve()


@pytest.mark.skipif(sys.platform != "win32", reason="PoB runs on Windows")
def test_result_of_the_pob_process(tmp_path, monkeypatch):
    """`_run_pob` with Python in PoB's place: the "script" gets the save, the name and the result path."""
    script = tmp_path / "script.py"
    monkeypatch.setattr(pobimport, "SCRIPT", script)

    def run(body: str):
        script.write_text(f"import json, sys, time\nsave, name, result = sys.argv[1:]\n{body}\n", encoding="utf-8")
        return pobimport._run_pob(Path(sys.executable), tmp_path / "Thử.xml", "Tên")

    out = run("json.dump({'ok': True, 'name': name, 'save': save}, open(result, 'w'))")
    assert out["name"] == "Tên" and out["save"].endswith("Thử.xml")
    with pytest.raises(pobimport.ImportFailed) as e:
        run("json.dump({'ok': False, 'code': 'not_logged_in', 'error': 'x'}, open(result, 'w'))")
    assert e.value.code == "not_logged_in"
    with pytest.raises(pobimport.ImportFailed) as e:
        run("sys.exit(3)")
    assert e.value.code == "pob_error" and "3" in str(e.value)
    monkeypatch.setattr(pobimport, "TIMEOUT", 0.5)
    with pytest.raises(pobimport.ImportFailed) as e:
        run("time.sleep(30)")
    assert e.value.code == "timeout"


def test_the_page_gets_the_code_and_has_a_text_for_it(conn, pob, monkeypatch):
    monkeypatch.setattr(pobapp, "is_running", lambda: True)
    out = desktop.Api().update_from_game()
    assert out["code"] == "pob_open" and out["error"]
    json.dumps(out)
    texts = UI.read_text(encoding="utf-8").split("const IMPORT_ERRORS = {")[1].split("};")[0]
    for code in ("pob_open", "not_logged_in", "rate_limited", "network", "character_not_found", "no_save",
                 "no_character", "no_pob", "needs_player", "timeout"):
        assert f"{code}:" in texts


def test_script_is_run_by_pob_and_never_touches_the_login():
    text = pobimport.SCRIPT.read_text(encoding="utf-8")
    assert text.startswith("#@ SimpleGraphic")  # PoB's program only runs scripts that start with this
    assert not re.search(r"lastToken|authToken|refreshToken|Authorization", text)
