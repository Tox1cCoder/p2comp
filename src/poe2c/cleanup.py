"""`poe2c clean`: remove temporary files and leftovers, and compact the database.

Only touches things this project creates:
- Python caches and build output inside the project folder (never `.venv/`, `POB/`, or `dist/`,
  which holds the built app);
- pytest's temporary folders under the system temp directory, and Path of Building worker / probe
  folders left there by a process that was killed (only those older than an hour: a running
  calculation may be using a newer one);
- the packaging cache that `build.ps1` keeps outside the project (rebuilt on the next build);
- the SQLite database: merges the write-ahead log and reclaims free space;
- optionally, old character snapshots beyond the newest N per character.
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

from . import db

SKIP_DIRS = {".venv", "POB", ".git", "node_modules", "dist"}
CACHE_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "build"}
BUILD_CACHE_NAME = "poe2c-BuildCache"  # see build.ps1


def project_root() -> Path | None:
    """The source checkout this package runs from, if any (not an installed copy)."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() and (root / "src" / "poe2c").is_dir() else None


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def _project_leftovers(root: Path) -> list[Path]:
    found: list[Path] = []

    def walk(d: Path) -> None:
        try:
            entries = list(d.iterdir())
        except OSError:
            return
        for p in entries:
            if p.is_dir():
                if p.name in SKIP_DIRS and d == root or p.name == ".venv":
                    continue
                if p.name in CACHE_DIRS or p.name.endswith(".egg-info"):
                    found.append(p)
                else:
                    walk(p)
            elif p.suffix in (".pyc", ".pyo"):
                found.append(p)

    walk(root)
    return found


def _pytest_temp() -> list[Path]:
    user = re.sub(r"[\\/:*?\"<>|]", "_", getpass.getuser())
    base = Path(tempfile.gettempdir()) / f"pytest-of-{user}"
    return [base] if base.is_dir() else []


ENGINE_TEMP_PREFIXES = ("poe2c-pob-", "poe2c-probe-")  # evaluator.TEMP_PREFIX, tools/pob_probe.py
ENGINE_TEMP_MIN_AGE = 3600.0


def _engine_temp(now: float | None = None) -> list[Path]:
    now = time.time() if now is None else now
    found = []
    for p in Path(tempfile.gettempdir()).iterdir() if Path(tempfile.gettempdir()).is_dir() else []:
        try:
            if p.is_dir() and p.name.startswith(ENGINE_TEMP_PREFIXES) and now - p.stat().st_mtime > ENGINE_TEMP_MIN_AGE:
                found.append(p)
        except OSError:
            pass
    return found


def build_cache() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / BUILD_CACHE_NAME


def _remove(path: Path) -> str | None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return None
    except OSError as e:
        return str(e)


def _prune_snapshots(conn: sqlite3.Connection, keep: int, dry_run: bool) -> int:
    rows = conn.execute(
        "SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY coalesce(character, '') "
        "ORDER BY saved_at DESC, id DESC) AS n FROM character_snapshots) WHERE n > ?", (keep,)).fetchall()
    if rows and not dry_run:
        with conn:
            conn.executemany("DELETE FROM character_snapshots WHERE id=?", [(r["id"],) for r in rows])
    return len(rows)


def clean(dry_run: bool = False, keep_snapshots: int | None = None) -> dict[str, Any]:
    targets: list[Path] = []
    root = project_root()
    if root:
        targets += _project_leftovers(root)
    targets += _pytest_temp()
    targets += _engine_temp()
    if build_cache().is_dir():
        targets.append(build_cache())

    removed, errors, freed = [], [], 0
    for t in targets:
        size = _size(t)
        err = None if dry_run else _remove(t)
        if err:
            errors.append({"path": str(t), "error": err})
        else:
            removed.append(str(t))
            freed += size

    database: dict[str, Any] = {"path": str(db.db_path())}
    if db.db_path().is_file():
        path = db.db_path()
        before = sum(_size(Path(str(path) + s)) for s in ("", "-wal", "-shm") if Path(str(path) + s).exists())
        conn = db.connect()
        try:
            if keep_snapshots is not None:
                database["snapshots_pruned"] = _prune_snapshots(conn, max(1, keep_snapshots), dry_run)
            if not dry_run:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("VACUUM")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        after = sum(_size(Path(str(path) + s)) for s in ("", "-wal", "-shm") if Path(str(path) + s).exists())
        database.update({"bytes_before": before, "bytes_after": after})

    return {
        "dry_run": dry_run,
        "project": str(root) if root else None,
        "removed" if not dry_run else "would_remove": removed,
        "bytes_freed" if not dry_run else "bytes_to_free": freed,
        "errors": errors,
        "database": database,
    }
