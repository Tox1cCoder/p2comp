"""Opt-in clipboard scanning while the player copies items in Path of Exile 2 (Ctrl+C).

What it does, and nothing more:
- Runs only between "Bắt đầu quét" and "Dừng" (or the idle timeout, or closing the app).
- Watches the clipboard sequence number (GetClipboardSequenceNumber): a counter, no content.
- When it changes, looks at the foreground window first. Only when that window belongs to Path of
  Exile (process PathOfExile*.exe or the game's window class) is the clipboard text read. Copies
  made in any other program are never read.
- Text that does not look like an item, or is longer than 64 KiB, is dropped without being stored
  or logged. Items go through stash.add_text (which stores equipment only).
- Never sends input to the game, never reads the game's memory: the process name comes from
  QueryFullProcessImageNameW, as Task Manager shows it.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from . import db, itemtext, stash

POLL_SECONDS = 0.15
IDLE_TIMEOUT = 300.0        # stop after 5 minutes without a copied item
HEARTBEAT_SECONDS = 20.0
LOCK_RETRIES = 6
GAME_PROCESSES = ("pathofexile",)        # PathOfExile.exe, PathOfExile_x64.exe, PathOfExileSteam.exe, ...
GAME_WINDOW_CLASSES = ("POEWindowClass",)
MAX_EVENTS = 40


class ClipboardLocked(Exception):
    """Another program has the clipboard open."""


@dataclass
class Foreground:
    process: str | None   # executable file name, lower case
    window_class: str | None

    @property
    def is_game(self) -> bool:
        proc = (self.process or "").lower()
        return proc.startswith(GAME_PROCESSES) or (self.window_class or "") in GAME_WINDOW_CLASSES


class Source(Protocol):
    def sequence(self) -> int: ...
    def foreground(self) -> Foreground: ...
    def read_text(self) -> str | None: ...


def platform_problem() -> str | None:
    return None if sys.platform == "win32" else "clipboard scanning works only on Windows"


class WinClipboard:
    """The Windows clipboard and foreground window, through user32/kernel32."""

    CF_UNICODETEXT = 13

    def __init__(self) -> None:
        from ctypes import wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.user32, self.kernel32
        u.GetClipboardSequenceNumber.restype = wintypes.DWORD
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = wintypes.HANDLE
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalSize.argtypes = [wintypes.HGLOBAL]
        k.GlobalSize.restype = ctypes.c_size_t
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        self._wt = wintypes

    def sequence(self) -> int:
        return int(self.user32.GetClipboardSequenceNumber())

    def foreground(self) -> Foreground:
        wt = self._wt
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return Foreground(None, None)
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buf, 256)
        cls = buf.value or None
        pid = wt.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = None
        h = self.kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                size = wt.DWORD(1024)
                path = ctypes.create_unicode_buffer(1024)
                if self.kernel32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
                    name = os.path.basename(path.value).lower()
            finally:
                self.kernel32.CloseHandle(h)
        return Foreground(name, cls)

    def read_text(self) -> str | None:
        if not self.user32.OpenClipboard(None):
            raise ClipboardLocked()
        try:
            if not self.user32.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
                return None
            handle = self.user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return None
            size = self.kernel32.GlobalSize(handle)
            if size > (itemtext.MAX_TEXT + 1) * 2:
                return ""  # too long to be an item: not even copied out
            ptr = self.kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self.kernel32.GlobalUnlock(handle)
        finally:
            self.user32.CloseClipboard()


def _beep(kind: str) -> None:
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK if kind == "added" else winsound.MB_ICONASTERISK)
    except Exception:  # sound is optional
        pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Scanner:
    """One scanning session in a background thread with its own database connection."""

    def __init__(self, scope_id: int, tab: str | None = None, sound: bool = True, source: Source | None = None,
                 idle_timeout: float = IDLE_TIMEOUT, poll: float = POLL_SECONDS,
                 beep: Callable[[str], None] = _beep, clock: Callable[[], float] = time.monotonic):
        self.scope_id, self.tab, self.sound = scope_id, (tab or "").strip() or None, sound
        self.source = source
        self.idle_timeout, self.poll, self.beep, self.clock = idle_timeout, poll, beep, clock
        self.session_id: int | None = None
        self.events: list[dict[str, Any]] = []
        self.counters = {"other_app": 0, "not_item": 0, "locked": 0, "repeated": 0, "errors": 0}
        self.end_reason: str | None = None
        self.started_at: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_activity = 0.0
        self._last_digest: tuple[str, float] | None = None

    # ------------------------------------------------------------ control

    def start(self) -> dict[str, Any]:
        if self.source is None:
            problem = platform_problem()
            if problem:
                raise RuntimeError(problem)
            self.source = WinClipboard()
        start_seq = self.source.sequence()  # what is on the clipboard now is never read
        conn = db.connect()
        try:
            self.session_id = stash.start_session(conn, self.scope_id, "clipboard", self.tab)
        finally:
            conn.close()
        self.started_at = _now()
        self._last_activity = self.clock()
        self._thread = threading.Thread(target=self._run, args=(start_seq,), daemon=True, name="poe2c-clipboard")
        self._thread.start()
        return self.status()

    def stop(self, reason: str = "stopped", wait: float = 5.0) -> dict[str, Any]:
        with self._lock:
            if self.end_reason is None:
                self.end_reason = reason
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=wait)
        return self.status()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict[str, Any]:
        session = None
        if self.session_id is not None:
            conn = db.connect()
            try:
                row = stash.session_view(conn, self.session_id)
                session = {k: row[k] for k in ("id", "tab", "started_at", "ended_at", "end_reason", "added", "review",
                                                 "duplicates", "ignored")}
            except LookupError:  # the session row is gone (data folder cleaned): counters are unknown
                session = None
            finally:
                conn.close()
        left = max(0.0, self.idle_timeout - (self.clock() - self._last_activity)) if self.running else 0.0
        return {"running": self.running, "scope_id": self.scope_id, "tab": self.tab, "sound": self.sound,
                "session": session, "events": list(self.events), "skipped": dict(self.counters),
                "stops_in_seconds": round(left), "end_reason": self.end_reason}

    # ------------------------------------------------------------ loop

    def _run(self, start_seq: int) -> None:
        conn = db.connect()
        last_seq = start_seq
        last_beat = self.clock()
        try:
            while not self._stop.is_set():
                now = self.clock()
                if now - self._last_activity > self.idle_timeout:
                    with self._lock:
                        self.end_reason = self.end_reason or "timeout"
                    break
                if now - last_beat > HEARTBEAT_SECONDS:
                    stash.heartbeat(conn, self.session_id)
                    last_beat = now
                try:
                    seq = self.source.sequence()
                    if seq != last_seq:
                        last_seq = seq
                        self._handle(conn)
                except Exception:  # keep scanning; the details may contain clipboard text, so none are kept
                    self.counters["errors"] += 1
                self._stop.wait(self.poll)
        finally:
            try:
                stash.end_session(conn, self.session_id, self.end_reason or "stopped")
            finally:
                conn.close()

    def _read(self) -> str | None:
        for i in range(LOCK_RETRIES):
            try:
                return self.source.read_text()
            except ClipboardLocked:
                time.sleep(0.03 * (i + 1))
        raise ClipboardLocked()

    def _handle(self, conn: sqlite3.Connection) -> None:
        if not self.source.foreground().is_game:
            self.counters["other_app"] += 1  # copied elsewhere: not read at all
            return
        try:
            text = self._read()
        except ClipboardLocked:
            self.counters["locked"] += 1
            return
        if not text or not itemtext.looks_like_item(text):
            self.counters["not_item"] += 1
            return
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        now = self.clock()
        if self._last_digest and self._last_digest[0] == digest and now - self._last_digest[1] < 1.5:
            self.counters["repeated"] += 1  # the game set the same text twice
            return
        self._last_digest = (digest, now)
        try:
            r = stash.add_text(conn, text, scope_id=self.scope_id, source="clipboard", tab=self.tab,
                               session_id=self.session_id)
        except itemtext.ItemTextError:
            self.counters["not_item"] += 1
            return
        self._last_activity = self.clock()
        item = r.get("item") or {}
        event = {"at": _now(), "status": r["status"], "name": item.get("name") or item.get("base"),
                 "rarity": item.get("rarity"), "item_id": r.get("item_id") or r.get("existing_item_id"),
                 "reason": r.get("reason")}
        self.events.insert(0, event)
        del self.events[MAX_EVENTS:]
        if self.sound and r["status"] in ("added", "review"):
            self.beep(r["status"])


# ---------------------------------------------------------------- one scanner per process

_current: Scanner | None = None
_current_lock = threading.Lock()


def start(scope_id: int, tab: str | None = None, sound: bool = True, **kwargs: Any) -> dict[str, Any]:
    global _current
    with _current_lock:
        if _current is not None and _current.running:
            return {**_current.status(), "note": "already scanning"}
        _current = Scanner(scope_id, tab, sound, **kwargs)
        return _current.start()


def stop(reason: str = "stopped") -> dict[str, Any]:
    with _current_lock:
        if _current is None:
            return {"running": False}
        return _current.stop(reason)


def status() -> dict[str, Any]:
    with _current_lock:
        return _current.status() if _current is not None else {"running": False}
