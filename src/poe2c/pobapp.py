"""Find and open the Path of Building (PoE2) program, so updating the character takes fewer steps.

The app never logs in to the game itself or uses PoB's login: the player still presses Import and
Save in PoB, and the window picks the new save up when it gets focus again. PoB reopens the build it
had open last, so usually it starts on the right character.
"""

from __future__ import annotations

import ctypes
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import character, db

INSTALL_DIR_NAME = "Path of Building Community (PoE2)"
WINDOW_TITLE = "Path of Building"


def _candidates(conn: sqlite3.Connection) -> list[Path]:
    out = []
    saved = db.get_meta(conn, "pob_exe")
    if saved:
        out.append(Path(saved))
    out.append(character.pob_builds_dir(conn).parent)  # portable install: Builds\ sits next to the exe
    for env, sub in (("APPDATA", ""), ("LOCALAPPDATA", "Programs"), ("ProgramFiles", ""), ("ProgramFiles(x86)", "")):
        base = os.environ.get(env)
        if base:
            out.append(Path(base, sub, INSTALL_DIR_NAME))
    return out


def find_exe(conn: sqlite3.Connection) -> Path | None:
    for c in _candidates(conn):
        if c.is_file() and c.suffix.lower() == ".exe":
            return c
        if c.is_dir():
            found = sorted(p for p in c.glob("Path of Building*.exe") if p.is_file())
            if found:
                return found[0]
    return None


def set_exe(conn: sqlite3.Connection, exe: Path) -> dict[str, Any]:
    if not (exe.is_file() and exe.suffix.lower() == ".exe"):
        raise ValueError(f"not a program: {exe}")
    with conn:
        db.set_meta(conn, "pob_exe", str(exe))
    return {"pob_exe": str(exe)}


def _find_window() -> int | None:
    """The handle of an open PoB window. Windows only; None when none is open."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith(WINDOW_TITLE):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(visit, None)
    return found[0] if found else None


def is_running() -> bool:
    return _find_window() is not None


def _focus_running() -> bool:
    """Bring an open PoB window to the front. False when none is open."""
    hwnd = _find_window()
    if hwnd is None:
        return False
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def open_pob(conn: sqlite3.Connection) -> dict[str, Any]:
    if _focus_running():
        return {"status": "focused"}
    exe = find_exe(conn)
    if exe is None:
        raise LookupError("Path of Building (PoE2) not found: choose its program in Settings")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    # Detached: PoB keeps running after this app closes, and this app keeps no handle on it.
    subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"status": "started", "exe": str(exe)}
