import os
import time
from pathlib import Path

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


def test_engine_temp_folders_only_old_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup.tempfile, "gettempdir", lambda: str(tmp_path))
    old = time.time() - 2 * 3600
    for name in ("poe2c-pob-old", "poe2c-probe-old", "poe2c-pob-running", "someone-elses-old"):
        (tmp_path / name).mkdir()
    for name in ("poe2c-pob-old", "poe2c-probe-old", "someone-elses-old"):
        os.utime(tmp_path / name, (old, old))
    assert sorted(p.name for p in cleanup._engine_temp()) == ["poe2c-pob-old", "poe2c-probe-old"]
