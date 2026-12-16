"""Campaign log: find the game's Client.txt, parse the few lines we trust, import them incrementally.

Rules (docs/campaign-progress.md, docs/campaign-battlefield-design.md):
- Only five kinds of line are read: "LOG FILE OPENING", area generation, "You have entered",
  level-up and death. System messages carry the exact `] : ` prefix; chat lines never do, so chat
  that imitates an event is rejected. Raw lines, chat text and generation seeds are never stored.
- Area level on a generation line is the monster level of the area, never the character level.
- A file is read from the byte offset stored for it, complete lines only, and every batch of events
  is written in the same transaction as the new offset: a crash neither loses nor repeats events.
  Events are deduplicated by a key built from their parsed fields, so re-imports, copies and rotated
  files never add an event twice.
- Sessions split at "LOG FILE OPENING", at gaps over 30 minutes and at a level-up or death line
  naming a character the session has not seen yet (start_reason 'character_change'; a party member
  levelling up splits too, which only costs the player one more session to assign). A session
  belongs to a character only after the player assigns it; names in the log are only hints.
- Client.txt has no time zone: times are the PC clock, the offset stored is an assumption.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from . import campaign_db, db

log = logging.getLogger(__name__)

META_PATH = "campaign_log_path"
GAP = timedelta(minutes=30)
HEAD_BYTES = 4096
CHECKPOINT_BYTES = 256
CHUNK_BYTES = 4 << 20
BATCH_EVENTS = 2000
FOLLOW_MAX_BYTES = 16 << 20
SESSION_STATUSES = ("unassigned", "assigned", "ignored")
ASSIGNED_BY = ("user", "rule")
EVENT_KINDS = ("log_opened", "area_generated", "area_entered", "level_up", "death")
AREA_KINDS = ("area_generated", "area_entered")
GAME_DIR = "Path of Exile 2"
ORIGINS = ("configured", "process", "steam", "standalone", "common")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def local_utc_offset_min() -> int:
    """The machine's current UTC offset in minutes (DST at import time, not at play time)."""
    offset = datetime.now().astimezone().utcoffset() or timedelta(0)
    return int(offset.total_seconds() // 60)


# ---------------------------------------------------------------- parsing

_STAMP = r"(\d{4})/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)"
_OPENING = re.compile(rf"(?:{_STAMP}(?: (\d+))?(?: [0-9A-Fa-f]+)? )?\*{{5}} LOG FILE OPENING \*{{5}}")
_PREFIX = re.compile(rf"{_STAMP} (\d+) (?:[0-9A-Fa-f]+ )?\[[A-Z]+ Client \d+\] ")
_GENERATING = re.compile(r'Generating level (\d{1,3}) area "([^"\s]{1,64})"(?: with seed \d+)?')
_ENTERED = re.compile(r": You have entered (.{1,100})\.")
_LEVEL_UP = re.compile(r": (\S{1,40}) \(([^()]{1,40})\) is now level (\d{1,3})")
_SLAIN = re.compile(r": (\S{1,40}) has been slain\.")
_MARKERS = re.compile(rb"Generating level |\] : |LOG FILE OPENING")


def _event(kind: str, local_time: str | None, tick: int | None, **fields: Any) -> dict[str, Any]:
    ev = {"kind": kind, "local_time": local_time, "tick": tick, "area_id": None, "area_level": None,
          "area_name": None, "character": None, "class_name": None, "level": None}
    ev.update(fields)
    return ev


def _local_time(groups: tuple) -> str:
    y, mo, d, h, mi, s = groups
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}"


def parse_line(line: str) -> dict[str, Any] | None:
    """One trusted event from a Client.txt line, or None. Pure; the seed and the text are dropped."""
    line = line.rstrip("\r\n")
    m = _OPENING.fullmatch(line)
    if m:
        stamp = m.groups()[:6]
        local_time = _local_time(stamp) if stamp[0] else None
        tick = int(m.group(7)) if m.group(7) else None
        return _event("log_opened", local_time, tick)
    m = _PREFIX.match(line)
    if not m:
        return None
    local_time, tick = _local_time(m.groups()[:6]), int(m.group(7))
    body = line[m.end():]
    if body.startswith("Generating level "):
        g = _GENERATING.fullmatch(body)
        return _event("area_generated", local_time, tick, area_id=g.group(2), area_level=int(g.group(1))) if g else None
    if not body.startswith(": "):
        return None  # chat (#, $, %, &, @From, @To, local "Name: text") and every other message
    if g := _ENTERED.fullmatch(body):
        return _event("area_entered", local_time, tick, area_name=g.group(1))
    if g := _LEVEL_UP.fullmatch(body):
        return _event("level_up", local_time, tick, character=g.group(1), class_name=g.group(2), level=int(g.group(3)))
    if g := _SLAIN.fullmatch(body):
        return _event("death", local_time, tick, character=g.group(1))
    return None


def event_key(ev: dict[str, Any]) -> str:
    fields = (ev["local_time"], ev["tick"], ev["kind"], ev["area_id"], ev["area_level"], ev["area_name"],
              ev["character"], ev["class_name"], ev["level"])
    return _sha("|".join("" if v is None else str(v) for v in fields))


# ---------------------------------------------------------------- configured path and discovery


def configured_path(conn: sqlite3.Connection) -> str | None:
    campaign_db.ensure(conn)
    return db.get_meta(conn, META_PATH) or None


def set_path(conn: sqlite3.Connection, path: str | os.PathLike | None) -> dict[str, Any] | None:
    """Remember the Client.txt the player chose; None or '' clears it. Returns the candidate."""
    campaign_db.ensure(conn)
    text = os.fspath(path).strip() if path else ""
    with conn:
        if not text:
            conn.execute("DELETE FROM meta WHERE key=?", (META_PATH,))
            return None
        text = os.path.abspath(text)
        db.set_meta(conn, META_PATH, text)
    return _candidate(text, "configured")


def _candidate(path: str, origin: str) -> dict[str, Any]:
    try:
        st = os.stat(path)
        exists = os.path.isfile(path)
    except OSError:
        return {"path": path, "origin": origin, "exists": False, "size": None, "mtime": None}
    return {"path": path, "origin": origin, "exists": exists, "size": st.st_size if exists else None,
            "mtime": st.st_mtime if exists else None}


def _looks_like_game_dir(name: str) -> bool:
    flat = re.sub(r"[\s_\-.]", "", name.lower())
    return "pathofexile2" in flat or flat.startswith("poe2")


def _client_txt(game_dir: str | os.PathLike) -> str:
    return os.path.join(os.fspath(game_dir), "logs", "Client.txt")


def _best_effort(source: Callable[[], Iterable[str]]) -> list[str]:
    # Discovery must never fail: a missing registry key or API only means fewer candidates.
    try:
        return [os.fspath(p) for p in source() if p]
    except Exception as exc:  # noqa: BLE001 - logged, discovery continues with the other sources
        log.debug("log discovery source %s failed: %s", getattr(source, "__name__", source), exc)
        return []


def discover(conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    """Candidate Client.txt files: [{path, origin, exists, size, mtime}], existing files first.

    Origins: configured (meta), process (image path of a running game, never its memory), steam
    (every library in libraryfolders.vdf), standalone (registry, Program Files), common (usual
    folders on fixed drives, listed only when the file exists).
    """
    seen: set[str] = set()
    out: list[dict[str, Any]] = []

    def add(path: str, origin: str, only_existing: bool = False) -> None:
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            return
        cand = _candidate(os.path.abspath(path), origin)
        if only_existing and not cand["exists"]:
            return
        seen.add(key)
        out.append(cand)

    configured = _configured(conn)
    if configured:
        add(configured, "configured")
    for d in _best_effort(_process_game_dirs):
        add(_client_txt(d), "process")
    for lib in _best_effort(_steam_libraries):
        add(_client_txt(os.path.join(lib, "steamapps", "common", GAME_DIR)), "steam")
    for d in _best_effort(_standalone_game_dirs):
        add(_client_txt(d), "standalone")
    for d in _best_effort(_common_game_dirs):
        add(_client_txt(d), "common", only_existing=True)
    out.sort(key=lambda c: not c["exists"])
    return out


def _configured(conn: sqlite3.Connection | None) -> str | None:
    if conn is not None:
        return configured_path(conn)
    if not db.db_path().exists():
        return None
    own = db.connect()
    try:
        return configured_path(own)
    finally:
        own.close()


def _process_game_dirs() -> list[str]:
    """Folders of running game executables named like Path of Exile 2 (image path only)."""
    dirs = []
    for exe in _process_image_paths():
        name = os.path.basename(exe).lower()
        folder = os.path.dirname(exe)
        if name.startswith("pathofexile") and name.endswith(".exe") and _looks_like_game_dir(os.path.basename(folder)):
            dirs.append(folder)
    return dirs


def _process_image_paths() -> list[str]:
    """Image paths of processes whose executable name starts with PathOfExile (Windows only)."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot_process, query_limited = 0x2, 0x1000

    snap = k32.CreateToolhelp32Snapshot(snapshot_process, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    pids = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower().startswith("pathofexile"):
                pids.append(entry.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    paths = []
    for pid in pids:
        handle = k32.OpenProcess(query_limited, False, pid)
        if not handle:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                paths.append(buf.value)
        finally:
            k32.CloseHandle(handle)
    return paths


def _reg_value(hive: Any, key: str, name: str) -> str | None:
    import winreg
    try:
        with winreg.OpenKey(hive, key) as k:
            value, _ = winreg.QueryValueEx(k, name)
    except OSError:
        return None
    return value if isinstance(value, str) and value.strip() else None


def _reg_subkeys(hive: Any, key: str) -> Iterator[str]:
    import winreg
    try:
        with winreg.OpenKey(hive, key) as k:
            i = 0
            while True:
                try:
                    yield winreg.EnumKey(k, i)
                except OSError:
                    return
                i += 1
    except OSError:
        return


def _steam_roots() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg
    found = [_reg_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
             _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
             _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")]
    return [os.path.normpath(p) for p in found if p]


def parse_libraryfolders(text: str) -> list[str]:
    """Library folders listed in Steam's steamapps/libraryfolders.vdf."""
    raw = re.findall(r'"path"\s+"((?:[^"\\]|\\.)*)"', text, flags=re.IGNORECASE)
    return [re.sub(r"\\(.)", r"\1", p) for p in raw]


def _steam_libraries() -> list[str]:
    libs = []
    for root in _steam_roots():
        libs.append(root)
        vdf = Path(root) / "steamapps" / "libraryfolders.vdf"
        try:
            libs.extend(parse_libraryfolders(vdf.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return libs


def _standalone_game_dirs() -> list[str]:
    dirs: list[str] = []
    if sys.platform == "win32":
        dirs.extend(_registry_game_dirs())
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env)
        if base:
            dirs.append(os.path.join(base, "Grinding Gear Games", GAME_DIR))
    return dirs


def _registry_game_dirs() -> list[str]:
    import winreg
    dirs = []
    hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    for hive in hives:
        for base in (r"Software\GrindingGearGames", r"SOFTWARE\WOW6432Node\GrindingGearGames"):
            for sub in _reg_subkeys(hive, base):
                if _looks_like_game_dir(sub):
                    dirs.append(_reg_value(hive, rf"{base}\{sub}", "InstallLocation"))
        for base in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                     r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            for sub in _reg_subkeys(hive, base):
                name = _reg_value(hive, rf"{base}\{sub}", "DisplayName")
                if name and _looks_like_game_dir(name):
                    dirs.append(_reg_value(hive, rf"{base}\{sub}", "InstallLocation"))
    return [d for d in dirs if d]


_COMMON_DIRS = (
    (GAME_DIR,),
    ("Games", GAME_DIR),
    ("Program Files (x86)", "Grinding Gear Games", GAME_DIR),
    ("Program Files", "Grinding Gear Games", GAME_DIR),
    ("Grinding Gear Games", GAME_DIR),
    ("SteamLibrary", "steamapps", "common", GAME_DIR),
    ("Steam", "steamapps", "common", GAME_DIR),
    ("Program Files (x86)", "Steam", "steamapps", "common", GAME_DIR),
    ("Games", "SteamLibrary", "steamapps", "common", GAME_DIR),
)


def _fixed_drives() -> list[str]:
    if sys.platform != "win32":
        return []
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    mask = k32.GetLogicalDrives()
    drives = []
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(65 + i)}:\\"
            if k32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 3:  # DRIVE_FIXED
                drives.append(root)
    return drives


def _common_game_dirs() -> list[str]:
    return [os.path.join(drive, *parts) for drive in _fixed_drives() for parts in _COMMON_DIRS]


# ---------------------------------------------------------------- import


@contextmanager
def _write(conn: sqlite3.Connection) -> Iterator[None]:
    """One short write transaction; IMMEDIATE so two importers never interleave a batch."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _read_at(f: Any, start: int, length: int) -> bytes:
    if length <= 0:
        return b""
    f.seek(start)
    return f.read(length)


def import_file(conn: sqlite3.Connection, path: str | os.PathLike, *, utc_offset_min: int | None = None,
                max_bytes: int | None = None) -> dict[str, Any]:
    """Read new complete lines of a Client.txt from the stored offset and store their events.

    Returns {file_id, path, new_events, duplicates, bytes_read, offset, size,
    restarted: None|'replaced'|'truncated', partial_line, sessions} or {error, path}.
    `max_bytes` bounds how much is read in this call (at least one line is always completed).
    """
    campaign_db.ensure(conn)
    path = os.path.abspath(os.fspath(path))
    offset_min = local_utc_offset_min() if utc_offset_min is None else int(utc_offset_min)
    if os.path.isdir(path):
        return {"error": f"not a file: {path} (choose the Client.txt inside the game's logs folder)", "path": path}
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        _mark_missing(conn, path)
        return {"error": f"log file not found: {path}", "path": path}
    except PermissionError:
        return {"error": f"log file is locked or not readable, try again shortly: {path}", "path": path}
    except OSError as exc:
        return {"error": f"cannot open log file {path}: {exc}", "path": path}
    with f:
        try:
            return _Importer(conn, f, path, offset_min).run(max_bytes)
        except PermissionError:
            return {"error": f"log file became locked while reading, try again shortly: {path}", "path": path}
        except OSError as exc:
            return {"error": f"cannot read log file {path}: {exc}", "path": path}


def _mark_missing(conn: sqlite3.Connection, path: str) -> None:
    if conn.execute("SELECT 1 FROM campaign_log_files WHERE path=? AND state='active'", (path,)).fetchone():
        with _write(conn):
            conn.execute("UPDATE campaign_log_files SET state='missing' WHERE path=? AND state='active'", (path,))


class _Importer:
    """State of one import_file call: file row, cursor, current session and per-batch counters."""

    def __init__(self, conn: sqlite3.Connection, f: Any, path: str, utc_offset_min: int):
        self.conn, self.f, self.path, self.utc_offset_min = conn, f, path, utc_offset_min
        st = os.fstat(f.fileno())
        self.size, self.mtime = st.st_size, st.st_mtime
        self.file_key = f"{st.st_dev}:{st.st_ino}"
        self.head = _read_at(f, 0, min(HEAD_BYTES, self.size))[:HEAD_BYTES]
        self.new_events = self.duplicates = 0
        self.touched: set[int] = set()
        self.session_id: int | None = None
        self.last_time: datetime | None = None
        self.context_loaded = False
        self.pending_open = False
        self.stats: dict[int, dict[str, Any]] = {}
        self.names: dict[int, set[str]] = {}
        self.imported_at = _now()

    # -- file identity

    def _resolve_file(self) -> tuple[sqlite3.Row, str | None]:
        conn = self.conn
        rows = conn.execute("SELECT * FROM campaign_log_files WHERE path=? ORDER BY id DESC", (self.path,)).fetchall()
        same = next((r for r in rows if r["file_key"] == self.file_key), None)
        others = [r["id"] for r in rows if r["file_key"] != self.file_key and r["state"] == "active"]
        reason = None if same is None else self._restart_reason(same)
        if same is None and any(r["file_key"] != self.file_key for r in rows):
            reason = "replaced"
        if same is not None and not others and reason is None and same["state"] == "active":
            return same, None
        with _write(conn):
            for oid in others:
                conn.execute("UPDATE campaign_log_files SET state='replaced' WHERE id=?", (oid,))
            if same is None:
                cur = conn.execute(
                    "INSERT INTO campaign_log_files(path, file_key, head_hash, offset, size_seen, mtime_seen, state,"
                    " first_import_at) VALUES(?,?,?,0,?,?,'active',?)",
                    (self.path, self.file_key, _sha(self.head), self.size, self.mtime, self.imported_at))
                file_id = cur.lastrowid
            else:
                file_id = same["id"]
                if reason:
                    conn.execute("UPDATE campaign_log_files SET offset=0, checkpoint_hash=NULL, head_hash=?,"
                                 " size_seen=?, mtime_seen=? WHERE id=?",
                                 (_sha(self.head), self.size, self.mtime, file_id))
                conn.execute("UPDATE campaign_log_files SET state='active' WHERE id=?", (file_id,))
        return conn.execute("SELECT * FROM campaign_log_files WHERE id=?", (file_id,)).fetchone(), reason

    def _restart_reason(self, row: sqlite3.Row) -> str | None:
        offset = row["offset"]
        if self.size < offset:
            return "truncated"
        covered = min(HEAD_BYTES, row["size_seen"] or 0)
        if row["head_hash"] and covered and (len(self.head) < covered or _sha(self.head[:covered]) != row["head_hash"]):
            return "replaced"
        if offset:
            start = max(0, offset - CHECKPOINT_BYTES)
            if _sha(_read_at(self.f, start, offset - start)) != row["checkpoint_hash"]:
                return "truncated"
        return None

    # -- reading

    def run(self, max_bytes: int | None) -> dict[str, Any]:
        row, restarted = self._resolve_file()
        self.file_id, start = row["id"], row["offset"]
        self.context_loaded = start == 0  # from the start (or a restart) nothing earlier continues
        tail =_read_at(self.f, max(0, start - CHECKPOINT_BYTES), min(start, CHECKPOINT_BYTES))
        self.f.seek(start)
        pos, bytes_read, leftover = start, 0, b""
        while True:
            want = CHUNK_BYTES
            if max_bytes is not None:
                remaining = max_bytes - bytes_read
                if remaining <= 0 and pos > start:
                    break
                want = min(CHUNK_BYTES, remaining) if remaining > 0 else CHUNK_BYTES
            chunk = self.f.read(want)
            if not chunk:
                break
            bytes_read += len(chunk)
            buf = leftover + chunk
            cut = buf.rfind(b"\n") + 1
            if cut == 0:
                leftover = buf
                continue
            tail = self._consume(buf[:cut], pos, tail)
            pos += cut
            leftover = buf[cut:]
        return {"file_id": self.file_id, "path": self.path, "new_events": self.new_events,
                "duplicates": self.duplicates, "bytes_read": bytes_read, "offset": pos, "size": self.size,
                "restarted": restarted, "partial_line": bool(leftover), "sessions": sorted(self.touched)}

    def _consume(self, block: bytes, base: int, tail: bytes) -> bytes:
        """Parse the complete lines of `block` (starting at file offset `base`) and commit them."""
        pending: list[tuple[int, dict[str, Any]]] = []
        last_line_start = -1
        for m in _MARKERS.finditer(block):
            line_start = block.rfind(b"\n", 0, m.start()) + 1
            if line_start == last_line_start:
                continue
            last_line_start = line_start
            line_end = block.index(b"\n", m.end())
            ev = parse_line(block[line_start:line_end].decode("utf-8", errors="replace"))
            if ev is None:
                continue
            pending.append((base + line_start, ev))
            if len(pending) >= BATCH_EVENTS:
                self._commit(pending, base + line_end + 1, self._tail(block, line_end + 1, tail))
                pending = []
        new_tail = self._tail(block, len(block), tail)
        self._commit(pending, base + len(block), new_tail)
        return new_tail

    @staticmethod
    def _tail(block: bytes, end: int, tail: bytes) -> bytes:
        if end >= CHECKPOINT_BYTES:
            return block[end - CHECKPOINT_BYTES:end]
        return (tail + block[:end])[-CHECKPOINT_BYTES:]

    def _commit(self, pending: list[tuple[int, dict[str, Any]]], cursor: int, tail: bytes) -> None:
        if not self.context_loaded:
            self._load_context()
        with _write(self.conn):
            for byte_offset, ev in pending:
                self._store(byte_offset, ev)
            self._flush_stats()
            self.conn.execute(
                "UPDATE campaign_log_files SET offset=?, checkpoint_hash=?, head_hash=?, size_seen=?, mtime_seen=?,"
                " state='active', last_import_at=? WHERE id=?",
                (cursor, _sha(tail), _sha(self.head), self.size, self.mtime, self.imported_at, self.file_id))

    # -- sessions and events

    def _load_context(self) -> None:
        """Continue the session of the last event this file stored (only when resuming mid-file)."""
        self.context_loaded = True
        row = self.conn.execute(
            "SELECT session_id, local_time FROM campaign_log_events WHERE file_id=? ORDER BY id DESC LIMIT 1",
            (self.file_id,)).fetchone()
        if row is not None:
            self.session_id = row["session_id"]
            self.last_time = datetime.fromisoformat(row["local_time"])

    def _store(self, byte_offset: int, ev: dict[str, Any]) -> None:
        if ev["local_time"] is None:  # an opening line without a time: the next event opens the session
            self.pending_open = True
            return
        key = event_key(ev)
        when = datetime.fromisoformat(ev["local_time"])
        found = self.conn.execute("SELECT session_id FROM campaign_log_events WHERE event_key=?", (key,)).fetchone()
        if found is not None:
            self.duplicates += 1
            self.session_id, self.last_time, self.pending_open = found["session_id"], when, False
            return
        reason = self._start_reason(ev, when)
        if reason:
            self.session_id = self._open_session(key, reason, ev["local_time"])
            self.pending_open = False
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO campaign_log_events(event_key, file_id, byte_offset, session_id, kind, local_time,"
            " utc_offset_min, tz_certain, tick, area_id, area_level, area_name, character, class_name, level,"
            " imported_at) VALUES(?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?)",
            (key, self.file_id, byte_offset, self.session_id, ev["kind"], ev["local_time"], self.utc_offset_min,
             ev["tick"], ev["area_id"], ev["area_level"], ev["area_name"], ev["character"], ev["class_name"],
             ev["level"], self.imported_at))
        self.last_time = when
        if cur.rowcount == 0:
            self.duplicates += 1
            return
        self.new_events += 1
        self._count(ev)

    def _start_reason(self, ev: dict[str, Any], when: datetime) -> str | None:
        """Why this new event opens a session, or None when it continues the current one."""
        if ev["kind"] == "log_opened" or self.pending_open:
            return "log_opened"
        if self.session_id is None:
            return "file_start"
        if self.last_time is not None and abs(when - self.last_time) > GAP:
            return "gap"
        if ev["character"]:
            # A name the session has not seen means another character may be playing (lines appended
            # after the session was assigned must never land in that character's progress).
            names = self._names(self.session_id)
            if names and ev["character"] not in names:
                return "character_change"
        return None

    def _names(self, sid: int) -> set[str]:
        """Character names in the hints of a session: stored ones plus those counted in this import."""
        if sid not in self.names:
            row = self.conn.execute("SELECT character_hints FROM campaign_log_sessions WHERE id=?", (sid,)).fetchone()
            stored = db.unpack(row["character_hints"]) if row is not None and row["character_hints"] else []
            self.names[sid] = {h["name"] for h in stored}
        return self.names[sid]

    def _open_session(self, first_key: str, reason: str, local_time: str) -> int:
        session_key = _sha("session|" + first_key)
        self.conn.execute(
            "INSERT OR IGNORE INTO campaign_log_sessions(session_key, file_id, started_local, ended_local,"
            " start_reason) VALUES(?,?,?,?,?)", (session_key, self.file_id, local_time, local_time, reason))
        return self.conn.execute("SELECT id FROM campaign_log_sessions WHERE session_key=?",
                                 (session_key,)).fetchone()["id"]

    def _count(self, ev: dict[str, Any]) -> None:
        sid = self.session_id
        s = self.stats.setdefault(sid, {"n": 0, "first": ev["local_time"], "last": ev["local_time"], "hints": {}})
        s["n"] += 1
        s["first"] = min(s["first"], ev["local_time"])
        s["last"] = max(s["last"], ev["local_time"])
        if ev["kind"] in ("level_up", "death"):
            self._names(sid).add(ev["character"])
            hint = s["hints"].setdefault((ev["character"], ev["class_name"], ev["kind"]), {"count": 0, "level": None})
            hint["count"] += 1
            if ev["level"] is not None:
                hint["level"] = max(hint["level"] or 0, ev["level"])

    def _flush_stats(self) -> None:
        for sid, s in self.stats.items():
            row = self.conn.execute("SELECT events, started_local, ended_local, character_hints"
                                    " FROM campaign_log_sessions WHERE id=?", (sid,)).fetchone()
            if row is None:
                continue
            hints = _merge_hints(db.unpack(row["character_hints"]) if row["character_hints"] else [], s["hints"])
            started = min(x for x in (row["started_local"], s["first"]) if x)
            ended = max(x for x in (row["ended_local"], s["last"]) if x)
            self.conn.execute("UPDATE campaign_log_sessions SET events=?, started_local=?, ended_local=?,"
                              " character_hints=? WHERE id=?",
                              (row["events"] + s["n"], started, ended, db.pack(hints) if hints else None, sid))
            self.touched.add(sid)
        self.stats = {}


def _merge_hints(stored: list[dict[str, Any]], new: dict[tuple, dict[str, Any]]) -> list[dict[str, Any]]:
    merged = {(h["name"], h.get("class"), h["kind"]): dict(h) for h in stored}
    for (name, class_name, kind), add in new.items():
        h = merged.setdefault((name, class_name, kind),
                              {"name": name, "class": class_name, "level": None, "kind": kind, "count": 0})
        h["count"] += add["count"]
        if add["level"] is not None:
            h["level"] = max(h["level"] or 0, add["level"])
    return sorted(merged.values(), key=lambda h: (-h["count"], h["name"], h["kind"]))


# ---------------------------------------------------------------- sessions


def _ids(session_ids: Iterable[int]) -> list[int]:
    ids = sorted({int(i) for i in session_ids})
    if not ids:
        raise ValueError("no session ids given")
    return ids


def _previous(conn: sqlite3.Connection, ids: list[int]) -> dict[int, tuple[int | None, str]]:
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT id, scope_id, status FROM campaign_log_sessions WHERE id IN ({marks})", ids).fetchall()
    found = {r["id"]: (r["scope_id"], r["status"]) for r in rows}
    missing = [i for i in ids if i not in found]
    if missing:
        raise LookupError(f"unknown log session ids: {missing}")
    return found


def _set_sessions(conn: sqlite3.Connection, ids: list[int], sql: str, params: tuple) -> dict[int, tuple]:
    with _write(conn):
        previous = _previous(conn, ids)
        marks = ",".join("?" * len(ids))
        conn.execute(f"{sql} WHERE id IN ({marks})", (*params, *ids))
    return previous


def assign_sessions(conn: sqlite3.Connection, session_ids: Iterable[int], scope_id: int,
                    by: str = "user") -> dict[int, tuple[int | None, str]]:
    """Give sessions to a progress scope. Returns {session_id: (previous scope_id, previous status)}."""
    campaign_db.ensure(conn)
    if by not in ASSIGNED_BY:
        raise ValueError(f"assigned_by must be one of {ASSIGNED_BY}, got {by!r}")
    ids = _ids(session_ids)
    if conn.execute("SELECT 1 FROM campaign_scopes WHERE id=?", (int(scope_id),)).fetchone() is None:
        raise LookupError(f"no campaign scope with id {scope_id}")
    return _set_sessions(conn, ids, "UPDATE campaign_log_sessions SET scope_id=?, status='assigned', assigned_at=?,"
                         " assigned_by=?", (int(scope_id), _now(), by))


def unassign_sessions(conn: sqlite3.Connection, session_ids: Iterable[int]) -> dict[int, tuple[int | None, str]]:
    campaign_db.ensure(conn)
    return _set_sessions(conn, _ids(session_ids), "UPDATE campaign_log_sessions SET scope_id=NULL,"
                         " status='unassigned', assigned_at=NULL, assigned_by=NULL", ())


def ignore_sessions(conn: sqlite3.Connection, session_ids: Iterable[int]) -> dict[int, tuple[int | None, str]]:
    campaign_db.ensure(conn)
    return _set_sessions(conn, _ids(session_ids), "UPDATE campaign_log_sessions SET scope_id=NULL,"
                         " status='ignored', assigned_at=NULL, assigned_by=NULL", ())


def list_sessions(conn: sqlite3.Connection, *, status: str | None = None, scope_id: int | None = None,
                  cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Sessions, newest first: {items, next_cursor, total}. Items carry hints and counts, never lines."""
    campaign_db.ensure(conn)
    if status is not None and status not in SESSION_STATUSES:
        raise ValueError(f"status must be one of {SESSION_STATUSES}, got {status!r}")
    try:
        offset = int(cursor) if cursor not in (None, "") else 0
    except (TypeError, ValueError):
        raise ValueError(f"invalid cursor {cursor!r}: pass the next_cursor of the previous page") from None
    offset, limit = max(0, offset), max(1, min(int(limit), 500))
    where, params = [], []
    if status is not None:
        where.append("status=?")
        params.append(status)
    if scope_id is not None:
        where.append("scope_id=?")
        params.append(int(scope_id))
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = conn.execute(f"SELECT count(*) FROM campaign_log_sessions{clause}", params).fetchone()[0]
    rows = conn.execute(f"SELECT * FROM campaign_log_sessions{clause} ORDER BY started_local DESC, id DESC"
                        " LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
    counts: dict[int, dict[str, int]] = {r["id"]: {} for r in rows}
    if rows:
        marks = ",".join("?" * len(rows))
        for r in conn.execute(f"SELECT session_id, kind, count(*) n FROM campaign_log_events"
                              f" WHERE session_id IN ({marks}) GROUP BY session_id, kind", list(counts)):
            counts[r["session_id"]][r["kind"]] = r["n"]
    items = [_session_view(r, counts[r["id"]]) for r in rows]
    end = offset + len(rows)
    return {"items": items, "next_cursor": str(end) if end < total else None, "total": total}


def _session_view(row: sqlite3.Row, counts: dict[str, int]) -> dict[str, Any]:
    return {"session_id": row["id"], "file_id": row["file_id"], "started_local": row["started_local"],
            "ended_local": row["ended_local"], "start_reason": row["start_reason"], "events": row["events"],
            "counts": counts, "area_events": sum(counts.get(k, 0) for k in AREA_KINDS),
            "character_hints": db.unpack(row["character_hints"]) if row["character_hints"] else [],
            "scope_id": row["scope_id"], "status": row["status"], "assigned_at": row["assigned_at"],
            "assigned_by": row["assigned_by"]}


def events_for_scope(conn: sqlite3.Connection, scope_id: int) -> list[sqlite3.Row]:
    """Events of the sessions assigned to the scope, in log order."""
    campaign_db.ensure(conn)
    return conn.execute(
        "SELECT e.* FROM campaign_log_events e JOIN campaign_log_sessions s ON s.id = e.session_id"
        " WHERE s.scope_id=? AND s.status='assigned' ORDER BY e.local_time, e.tick, e.id", (int(scope_id),)).fetchall()


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    campaign_db.ensure(conn)
    files = [dict(r) for r in conn.execute(
        "SELECT id AS file_id, path, state, offset, size_seen, mtime_seen, first_import_at, last_import_at"
        " FROM campaign_log_files ORDER BY coalesce(last_import_at, first_import_at) DESC, id DESC")]
    sessions = {s: 0 for s in SESSION_STATUSES}
    for r in conn.execute("SELECT status, count(*) n FROM campaign_log_sessions GROUP BY status"):
        sessions[r["status"]] = r["n"]
    events = conn.execute("SELECT count(*) FROM campaign_log_events").fetchone()[0]
    return {"configured_path": configured_path(conn), "files": files, "sessions": sessions, "events": events,
            "follow": FOLLOWER.status()}


# ---------------------------------------------------------------- follow while the app runs


class Follower:
    """Imports new lines of one Client.txt every `interval` seconds on a daemon thread.

    The thread opens its own database connection. Not a service: the app starts it while it runs
    and calls stop() when it closes.
    """

    def __init__(self, connect: Callable[[], sqlite3.Connection] | None = None):
        self._connect = connect or campaign_db.connect
        # start()/stop() hold _control from check to thread creation, so concurrent calls (pywebview runs
        # each JS call on its own thread) never leave a second, unstoppable thread. The worker only takes
        # _state_lock, so joining it while holding _control cannot deadlock.
        self._control = threading.Lock()
        self._state_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._state: dict[str, Any] = {"path": None, "interval": None, "last_import_at": None,
                                       "last_result": None, "error": None}

    def start(self, path: str | os.PathLike, interval: float = 2.0) -> dict[str, Any]:
        path = os.path.abspath(os.fspath(path))
        with self._control:
            with self._state_lock:
                alive = self._thread is not None and self._thread.is_alive()
                same = alive and self._state["path"] == path
            if same:
                return self.status()
            self._stop_thread(timeout=5.0)
            with self._state_lock:
                self._stop = threading.Event()
                self._state = {"path": path, "interval": max(0.05, float(interval)), "last_import_at": None,
                               "last_result": None, "error": None}
                self._thread = threading.Thread(target=self._run, args=(path, self._state["interval"], self._stop),
                                                name="poe2c-campaign-log", daemon=True)
                self._thread.start()
        return self.status()

    def stop(self, timeout: float = 5.0) -> dict[str, Any]:
        with self._control:
            self._stop_thread(timeout)
        return self.status()

    def _stop_thread(self, timeout: float) -> None:
        """Signal and join the current thread. Caller holds _control."""
        with self._state_lock:
            thread, self._thread = self._thread, None
            self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def status(self) -> dict[str, Any]:
        with self._state_lock:
            running = self._thread is not None and self._thread.is_alive()
            return {"running": running, **self._state}

    def _run(self, path: str, interval: float, stop: threading.Event) -> None:
        try:
            conn = self._connect()
        except Exception as exc:  # noqa: BLE001 - reported through status(), the app keeps running
            self._record(stop, None, f"cannot open the database: {exc}")
            return
        try:
            while not stop.is_set():
                more = self._poll(conn, path, stop)
                if not more:
                    stop.wait(interval)
        finally:
            conn.close()

    def _poll(self, conn: sqlite3.Connection, path: str, stop: threading.Event) -> bool:
        """Import once; True when the read stopped at the byte limit and more is waiting."""
        try:
            result = import_file(conn, path, max_bytes=FOLLOW_MAX_BYTES)
        except Exception as exc:  # noqa: BLE001 - reported through status(), following continues
            log.warning("following %s failed: %s", path, exc)
            self._record(stop, None, f"{type(exc).__name__}: {exc}")
            return False
        self._record(stop, result, result.get("error"))
        return "error" not in result and result["offset"] < result["size"] and result["bytes_read"] >= FOLLOW_MAX_BYTES

    def _record(self, stop: threading.Event, result: dict[str, Any] | None, error: str | None) -> None:
        with self._state_lock:
            if stop is not self._stop:
                return  # a newer start() replaced this thread
            self._state["last_import_at"] = _now()
            self._state["last_result"] = result
            self._state["error"] = error


FOLLOWER = Follower()
