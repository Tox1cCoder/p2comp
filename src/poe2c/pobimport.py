"""Update the character's PoB save from the game, by letting Path of Building do the import itself.

The Làm mới button runs PoB's own program with `lua/pob_import.lua` in place of its window: PoB opens
the save, downloads the character with its own login, imports "Passive Tree and Jewels" and "Items and
Skills", saves and closes. This app never reads the login; it gets back a small result file and then
reads the save as usual.

PoB must be closed: two copies would overwrite each other's save, and renewing the login in one makes
the other's invalid.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import character, cleanup, db, pobapp

SCRIPT = Path(__file__).with_name("lua") / "pob_import.lua"
TIMEOUT = 120.0  # the script gives up on its own after 90 s
_lock = threading.Lock()


class ImportFailed(RuntimeError):
    """`code` says what went wrong (see pob_import.lua); the page shows its own text for each."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def find_save(conn: sqlite3.Connection, name: str) -> Path | None:
    """The save the shown character came from: the latest snapshot's file that still holds this character."""
    folder = character.pob_builds_dir(conn).resolve()
    wanted = character.name_hash(name)
    rows = conn.execute("SELECT source FROM character_snapshots WHERE character=? GROUP BY source "
                        "ORDER BY max(saved_at) DESC, max(id) DESC", (name,))
    for row in rows:
        path = Path(row["source"])
        try:
            if path.suffix.lower() != ".xml" or not path.resolve().is_relative_to(folder) or not path.is_file():
                continue
            m = character._HASH_ATTR.search(path.read_bytes())
        except (OSError, ValueError):
            continue
        if m and m.group(1).decode().lower() == wanted:
            return path.resolve()
    return None


def _run_pob(exe: Path, save: Path, name: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix=cleanup.temp_prefix("import"), ignore_cleanup_errors=True) as tmp:
        result = Path(tmp) / "result.json"
        hidden = None
        if sys.platform == "win32":  # else PoB's runtime shows its console while starting
            hidden = subprocess.STARTUPINFO()
            hidden.dwFlags, hidden.wShowWindow = subprocess.STARTF_USESHOWWINDOW, subprocess.SW_HIDE
        proc = subprocess.Popen([str(exe), str(SCRIPT), str(save), name, str(result)], cwd=str(exe.parent),
                                startupinfo=hidden, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        end = time.monotonic() + TIMEOUT
        try:
            while proc.poll() is None:
                if time.monotonic() > end:
                    raise ImportFailed("timeout", "PoB did not finish")
                if pobapp.has_visible_window(proc.pid):  # only PoB's error console ever shows
                    raise ImportFailed("pob_error", "PoB stopped with an error")
                time.sleep(0.1)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        try:
            out = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ImportFailed("pob_error", f"PoB closed without a result (exit code {proc.returncode})") from None
    if not out.get("ok"):
        raise ImportFailed(str(out.get("code") or "pob_error"), str(out.get("error") or "import failed"))
    return out


def update_save(conn: sqlite3.Connection) -> dict[str, Any]:
    """Import the followed character from the game into its PoB save. Raises ImportFailed."""
    name = db.get_meta(conn, "character_name")
    if not name:
        raise ImportFailed("no_character", "no character chosen in Settings")
    if not _lock.acquire(blocking=False):
        raise ImportFailed("busy", "an import is already running")
    try:
        exe = pobapp.find_exe(conn)
        if exe is None or not (exe.parent / "Launch.lua").is_file():
            raise ImportFailed("no_pob", "Path of Building (PoE2) not found: choose its program in Settings")
        if pobapp.is_running():
            raise ImportFailed("pob_open", "Path of Building is open: close it first")
        # Keeps the save as it is now in the snapshot history before PoB replaces it.
        character.refresh(conn)
        save = find_save(conn, name)
        if save is None:
            raise ImportFailed("no_save", f"no PoB save of {name}: import and save the character once in PoB")
        out = _run_pob(exe, save, name)
        return {"status": "ok", "save": str(save), "level": out.get("level")}
    finally:
        _lock.release()
