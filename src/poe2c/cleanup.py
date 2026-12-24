"""`poe2c clean`: remove temporary files and leftovers, and compact the database.

Only touches things this project creates:
- Python caches and build output inside the project folder (never `.venv/`, `POB/`, or `dist/`,
  which holds the built app);
- temporary files and folders the app made in the system temp directory (PoB worker folders,
  screenshots left by older versions, the window's browser profile) whose owner process has ended;
- the packaging cache that `build.ps1` keeps outside the project (rebuilt on the next build);
- the SQLite database: merges the write-ahead log and reclaims free space;
- optionally, old character snapshots beyond the newest N per character.

The window also removes stale temporary items when it starts (`remove_stale_temp`).
"""

from __future__ import annotations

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

# Temporary items are named poe2c-<kind>-<owner pid>-<random>, so a sweep can tell a forgotten one
# (its process has ended) from one in use. Names without a pid come from older versions or from
# pobworker.py run by hand; those are removed once they are an hour old.
TEMP_KINDS = ("import", "pob", "probe", "screen", "webview")
_OWNED_TEMP = re.compile(rf"^poe2c-(?:{'|'.join(TEMP_KINDS)})-(\d+)-")
_UNOWNED_TEMP = re.compile(r"^poe2c-(?:pob|probe|screen)-")
UNOWNED_TEMP_MIN_AGE = 3600.0


def temp_prefix(kind: str) -> str:
    """Prefix for a temporary file or folder this process creates (tempfile.mkdtemp / mkstemp)."""
    if kind not in TEMP_KINDS:
        raise ValueError(f"unknown temporary item kind: {kind}")
    return f"poe2c-{kind}-{os.getpid()}-"


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)  # signal 0 only checks on POSIX (on Windows it would terminate)
        return True
    except OSError:
        return False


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


def _is_stale(p: Path, now: float, alive: dict[int, bool]) -> bool:
    owned = _OWNED_TEMP.match(p.name)
    if owned:
        pid = int(owned[1])
        if pid not in alive:
            alive[pid] = pid == os.getpid() or pid_alive(pid)
        return not alive[pid]
    return bool(_UNOWNED_TEMP.match(p.name)) and now - p.stat().st_mtime > UNOWNED_TEMP_MIN_AGE


def stale_temp(now: float | None = None) -> list[Path]:
    """Temporary items this app left in the system temp folder whose owner process has ended."""
    now = time.time() if now is None else now
    base = Path(tempfile.gettempdir())
    alive: dict[int, bool] = {}
    found = []
    try:
        entries = [p for p in base.iterdir() if p.name.startswith("poe2c-")]
    except OSError:
        return []
    for p in entries:
        try:
            if _is_stale(p, now, alive):
                found.append(p)
        except OSError:  # removed meanwhile, or not readable
            pass
    return found


def remove_stale_temp() -> int:
    """Remove stale temporary items; best effort (a locked file stays for the next sweep)."""
    removed = 0
    for p in stale_temp():
        if _remove(p) is None:
            removed += 1
    return removed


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


def _db_bytes(path: Path) -> int:
    files = (Path(str(path) + s) for s in ("", "-wal", "-shm"))
    return sum(_size(f) for f in files if f.exists())


def _compact_database(keep_snapshots: int | None, dry_run: bool) -> dict[str, Any]:
    path = db.db_path()
    database: dict[str, Any] = {"path": str(path)}
    if not path.is_file():
        return database
    database["bytes_before"] = _db_bytes(path)
    conn = db.connect()
    try:
        if keep_snapshots is not None:
            database["snapshots_pruned"] = _prune_snapshots(conn, max(1, keep_snapshots), dry_run)
        if not dry_run:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error as e:  # e.g. another process holds a transaction; the files are still cleaned
        database["error"] = f"database not compacted: {e}"
    finally:
        conn.close()
    if not dry_run:  # opening the database checkpoints its log, which is not a result of the clean
        database["bytes_after"] = _db_bytes(path)
    return database


def clean(dry_run: bool = False, keep_snapshots: int | None = None) -> dict[str, Any]:
    targets: list[Path] = []
    root = project_root()
    if root:
        targets += _project_leftovers(root)
    targets += stale_temp()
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

    database = _compact_database(keep_snapshots, dry_run)

    return {
        "dry_run": dry_run,
        "project": str(root) if root else None,
        "removed" if not dry_run else "would_remove": removed,
        "bytes_freed" if not dry_run else "bytes_to_free": freed,
        "errors": errors,
        "database": database,
    }
