import os
import time
from pathlib import Path

import pytest

from poe2c import character, cleanup

from test_character import pob_xml, to_code


def test_project_leftovers_skip_venv_pob_and_dist(tmp_path):
    for p in ("src/pkg/__pycache__/m.pyc", ".pytest_cache/x", "dist/a.whl", "pkg.egg-info/PKG-INFO",
              ".venv/lib/__pycache__/keep.pyc", "POB/Data/__pycache__/keep.pyc",
              "dist/_internal/__pycache__/keep.pyc", "build/x", "src/pkg/stray.pyc", "src/pkg/keep.py"):
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    found = {str(p.relative_to(tmp_path)).replace("\\", "/") for p in cleanup._project_leftovers(tmp_path)}
    assert found == {"src/pkg/__pycache__", ".pytest_cache", "build", "pkg.egg-info", "src/pkg/stray.pyc"}


def test_prune_snapshots_keeps_newest(conn, tmp_path):
    character.configure(conn, "xarcstark", tmp_path / "missing")
    for level in (10, 11, 12):
        character.import_source(conn, to_code(pob_xml(level=level)))
    assert cleanup._prune_snapshots(conn, 2, dry_run=True) == 1
    assert conn.execute("SELECT count(*) FROM character_snapshots").fetchone()[0] == 3
    assert cleanup._prune_snapshots(conn, 2, dry_run=False) == 1
    assert [h["level"] for h in character.history(conn)] == [12, 11]


def test_clean_dry_run_changes_nothing(conn):
    result = cleanup.clean(dry_run=True)
    assert result["dry_run"] is True
    assert all(Path(p).exists() for p in result["would_remove"])


def make_temp(base, names, age=0.0):
    for name in names:
        path = base / name
        if "." in name:
            path.write_text("x")
        else:
            path.mkdir()
        if age:
            os.utime(path, (time.time() - age, time.time() - age))


def dead_pid():
    pid = 4_000_000
    while cleanup.pid_alive(pid):
        pid += 4
    return pid


def test_temp_prefix_names_the_owner_process():
    assert cleanup.temp_prefix("pob") == f"poe2c-pob-{os.getpid()}-"
    with pytest.raises(ValueError):
        cleanup.temp_prefix("other")


def test_stale_temp_only_items_whose_owner_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup.tempfile, "gettempdir", lambda: str(tmp_path))
    gone, me = dead_pid(), os.getpid()
    make_temp(tmp_path, [f"poe2c-webview-{gone}-a1", f"poe2c-pob-{gone}-b2", f"poe2c-screen-{gone}-c3.png",
                         f"poe2c-webview-{me}-d4", f"poe2c-pob-{me}-e5"], age=2 * 3600)
    assert sorted(p.name for p in cleanup.stale_temp()) == sorted(
        [f"poe2c-webview-{gone}-a1", f"poe2c-pob-{gone}-b2", f"poe2c-screen-{gone}-c3.png"])


def test_stale_temp_without_owner_waits_an_hour(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup.tempfile, "gettempdir", lambda: str(tmp_path))
    make_temp(tmp_path, ["poe2c-pob-old", "poe2c-probe-old", "poe2c-screen-old.png", "someone-elses-old",
                         "poe2c-BuildCache", "poe2c-notes-old"], age=2 * 3600)
    make_temp(tmp_path, ["poe2c-pob-running"])
    assert sorted(p.name for p in cleanup.stale_temp()) == ["poe2c-pob-old", "poe2c-probe-old", "poe2c-screen-old.png"]


def test_remove_stale_temp_deletes_folders_and_files(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup.tempfile, "gettempdir", lambda: str(tmp_path))
    gone = dead_pid()
    make_temp(tmp_path, [f"poe2c-webview-{gone}-a1", f"poe2c-screen-{gone}-c3.png", f"poe2c-pob-{os.getpid()}-e5"])
    (tmp_path / f"poe2c-webview-{gone}-a1" / "EBWebView").mkdir()
    assert cleanup.remove_stale_temp() == 2
    assert [p.name for p in tmp_path.iterdir()] == [f"poe2c-pob-{os.getpid()}-e5"]


def test_clean_reports_a_locked_database_and_still_removes_files(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(cleanup, "project_root", lambda: None)
    monkeypatch.setattr(cleanup, "build_cache", lambda: tmp_path / "no-cache")
    make_temp(tmp_path, [f"poe2c-pob-{dead_pid()}-a1"])
    real_connect = cleanup.db.connect

    def impatient():
        c = real_connect()
        c.execute("PRAGMA busy_timeout=0")
        return c

    monkeypatch.setattr(cleanup.db, "connect", impatient)
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = cleanup.clean()
    finally:
        conn.rollback()
    assert len(result["removed"]) == 1 and not result["errors"]
    assert "locked" in result["database"]["error"]
    assert result["database"]["bytes_after"] > 0
