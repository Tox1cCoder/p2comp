"""Calculations with Path of Building (PoE2)'s own engine, run in a separate worker process.

Nothing here estimates: every number comes from PoB's calculation of the build with the items put
in their slots. When the engine cannot run (no PoB folder, not Windows x64, start failure) callers
get `EngineUnavailable` with the reason, and show raw modifier comparisons instead.

- `find_pob_dir` / `engine_status`: where PoB is and whether the engine can start.
- `Worker`: one `pobworker` process; JSON lines over pipes, a timeout per request, killed on timeout.
- `acquire()`: a worker shared inside this process, closed after a short idle time. Nothing keeps
  running after the app or MCP session ends: the worker exits when its stdin closes.
- `Session`: one build loaded with a fixed calculation setup (main skill, configuration).
- Results are cached in SQLite by everything that affects them (`calc_key`).
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import cleanup, db

START_TIMEOUT = 90.0
REQUEST_TIMEOUT = 60.0
IDLE_SECONDS = 120.0  # the worker holds about 550 MB of PoB data while it lives
# Rows are keyed by the PoB save, so each new save leaves the earlier ones unused; oldest go first.
# 5,000 rows is about 1.7 MB, a few optimisation runs (20,000 was about 9 MB, 6x the rest of the data).
CACHE_ROWS = 5000
REQUIRED_FILES = ("Launch.lua", "lua51.dll", "Modules/Calcs.lua", "Modules/Main.lua", "lua/dkjson.lua")

# Stats shown and compared, as (key, PoB output name, label, higher is better).
METRICS: list[tuple[str, str, str, bool]] = [
    ("dps", "CombinedDPS", "DPS skill (gồm ailment)", True),
    ("hit_dps", "TotalDPS", "DPS đòn đánh", True),
    ("full_dps", "FullDPS", "Full DPS", True),
    ("average_hit", "AverageHit", "Average Hit", True),
    ("attack_rate", "Speed", "Tốc độ dùng skill", True),
    ("hit_chance", "HitChance", "Tỉ lệ trúng", True),
    ("crit_chance", "CritChance", "Tỉ lệ chí mạng", True),
    ("life", "Life", "Life", True),
    ("energy_shield", "EnergyShield", "Energy Shield", True),
    ("mana", "Mana", "Mana", True),
    ("ehp", "TotalEHP", "Effective Hit Pool", True),
    ("armour", "Armour", "Armour", True),
    ("evasion", "Evasion", "Evasion", True),
    ("evade_chance", "EvadeChance", "Tỉ lệ né", True),
    ("block_chance", "BlockChance", "Block", True),
    ("deflect_chance", "DeflectChance", "Deflect", True),
    ("fire_res", "FireResist", "Fire Res", True),
    ("cold_res", "ColdResist", "Cold Res", True),
    ("lightning_res", "LightningResist", "Lightning Res", True),
    ("chaos_res", "ChaosResist", "Chaos Res", True),
    ("str", "Str", "Strength", True),
    ("dex", "Dex", "Dexterity", True),
    ("int", "Int", "Intelligence", True),
    ("spirit", "Spirit", "Spirit", True),
    ("spirit_unreserved", "SpiritUnreserved", "Spirit còn trống", True),
    ("movement_speed", "MovementSpeedMod", "Tốc độ chạy", True),
    ("phys_max_hit", "PhysicalMaximumHitTaken", "Max hit vật lý", True),
]
METRIC_OUTPUT = {k: out for k, out, _, _ in METRICS}
METRIC_LABEL = {k: label for k, _, label, _ in METRICS}


class EngineError(RuntimeError):
    code = "engine_error"


class EngineUnavailable(EngineError):
    code = "engine_unavailable"


class EngineTimeout(EngineError):
    code = "engine_timeout"


class EngineCancelled(EngineError):
    code = "cancelled"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- locating PoB


def _is_pob_dir(path: Path) -> bool:
    return all((path / f).is_file() for f in REQUIRED_FILES)


def find_pob_dir(conn: sqlite3.Connection) -> Path | None:
    """The PoB (PoE2) program folder: the configured one, the program's folder, or next to Builds\\."""
    from . import character, pobapp
    candidates: list[Path] = []
    configured = db.get_meta(conn, "pob_engine_dir")
    if configured:
        candidates.append(Path(configured))
    exe = pobapp.find_exe(conn)
    if exe:
        candidates.append(exe.parent)
    candidates.append(character.pob_builds_dir(conn).parent)
    for c in candidates:
        if _is_pob_dir(c):
            return c
    return None


def pob_version(pob_dir: Path) -> dict[str, str]:
    try:
        root = ET.parse(pob_dir / "manifest.xml").getroot()
        v = root.find("Version")
        if v is not None:
            return {k: v.get(k, "") for k in ("number", "branch", "platform")}
    except (OSError, ET.ParseError):
        pass
    return {}


def adapter_hash() -> str:
    from .pobworker import headless_script
    return hashlib.sha256(headless_script()).hexdigest()[:12]


def engine_version(pob_dir: Path) -> str:
    """PoB version plus this app's adapter: part of every cache key."""
    v = pob_version(pob_dir)
    return f"pob-{v.get('number') or '?'}-{v.get('branch') or '?'}+adapter-{adapter_hash()}"


def platform_problem() -> str | None:
    if sys.platform != "win32":
        return "the PoB engine runs only on Windows (PoB ships a Windows LuaJIT)"
    if sys.maxsize <= 2**32:
        return "a 64-bit Python is needed to load PoB's 64-bit LuaJIT"
    return None


def engine_status(conn: sqlite3.Connection) -> dict[str, Any]:
    problem = platform_problem()
    pob_dir = find_pob_dir(conn)
    out: dict[str, Any] = {"available": False, "pob_dir": str(pob_dir) if pob_dir else None}
    if problem:
        out["reason"] = problem
    elif pob_dir is None:
        out["reason"] = ("Path of Building (PoE2) folder not found (needs Launch.lua and lua51.dll): "
                         "choose the PoB program in Settings")
    else:
        out["available"] = True
        out["version"] = pob_version(pob_dir)
        out["engine_version"] = engine_version(pob_dir)
    out["verified"] = verification(conn, out.get("engine_version"))
    return out


def verification(conn: sqlite3.Connection, engine: str | None) -> dict[str, Any] | None:
    """The last tools/pob_probe.py --record run, if it checked this exact engine (PoB version + adapter)."""
    raw = db.get_meta(conn, "engine_verified")
    try:
        rec = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(rec, dict) or not engine or rec.get("engine_version") != engine:
        return None
    return rec


def record_verification(conn: sqlite3.Connection, report: dict[str, Any]) -> dict[str, Any]:
    """Keep a passing probe report's summary, so the app can say the engine was checked against PoB."""
    checks = report.get("checks") or {}
    ref = checks.get("reference_main_pass") or {}
    rec = {"engine_version": report.get("engine_version"), "at": _now(), "checks": len(checks),
           "stats_matched": ref.get("stats"), "median_ms": (report.get("timing_ms") or {}).get("median")}
    with conn:
        db.set_meta(conn, "engine_verified", json.dumps(rec))
    return rec


# ---------------------------------------------------------------- worker process


def worker_command(pob_dir: Path, user_dir: Path | None = None) -> list[str]:
    extra = [str(user_dir)] if user_dir else []
    if getattr(sys, "frozen", False):  # both packaged exes understand this switch (packaging/*.py)
        # The console exe is preferred: its standard handles are plain pipes even when started
        # from the window's exe (CREATE_NO_WINDOW keeps any console hidden).
        cli = Path(sys.executable).with_name("poe2c.exe")
        return [str(cli if cli.is_file() else Path(sys.executable)), "--pob-worker", str(pob_dir), *extra]
    # The real interpreter, not a venv launcher: a launcher would sit between this process and the
    # worker, so killing it on timeout might leave the worker running. pobworker.py needs only the
    # standard library, so it runs as a plain script.
    python = getattr(sys, "_base_executable", None) or sys.executable
    if not Path(python).is_file():
        python = sys.executable
    return [python, "-s", "-E", str(Path(__file__).with_name("pobworker.py")), str(pob_dir), *extra]


class Worker:
    """One PoB worker process. Not thread safe: use one caller at a time (see `acquire`)."""

    def __init__(self, pob_dir: Path, start_timeout: float = START_TIMEOUT):
        self.pob_dir = Path(pob_dir).resolve()
        self.start_timeout = start_timeout
        self.proc: subprocess.Popen | None = None
        self.user_dir: Path | None = None  # created here and removed here, even when the worker is killed
        self.ready: dict[str, Any] = {}
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr_tail: list[str] = []
        self.loaded_key: str | None = None
        self.loaded_info: dict[str, Any] | None = None
        self.requests = 0

    def start(self) -> dict[str, Any]:
        problem = platform_problem()
        if problem:
            raise EngineUnavailable(problem)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.user_dir = Path(tempfile.mkdtemp(prefix=cleanup.temp_prefix("pob")))  # swept if this process dies
        try:
            self.proc = subprocess.Popen(
                worker_command(self.pob_dir, self.user_dir), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, creationflags=flags, cwd=str(self.pob_dir), close_fds=True)
        except OSError as e:
            self._drop_user_dir()
            raise EngineUnavailable(f"could not start the PoB worker: {e}") from None
        threading.Thread(target=self._read_stdout, daemon=True, name="pob-stdout").start()
        threading.Thread(target=self._read_stderr, daemon=True, name="pob-stderr").start()
        line = self._next_line(self.start_timeout)
        try:
            self.ready = json.loads(line)["ready"]
        except (ValueError, KeyError, TypeError):
            self.kill()
            raise EngineUnavailable(f"the PoB worker sent an unexpected first line: {line[:200]}") from None
        if not self.ready.get("ok") or self.ready.get("init_error"):
            self.kill()
            raise EngineUnavailable(self.ready.get("init_error") or self.ready.get("error") or "PoB did not start")
        return self.ready

    def _read_stdout(self) -> None:
        assert self.proc and self.proc.stdout
        for raw in self.proc.stdout:
            self._lines.put(raw.decode("utf-8", "replace"))
        self._lines.put(None)

    def _read_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        for raw in self.proc.stderr:  # PoB's own messages only (the adapter never prints item text)
            self._stderr_tail.append(raw.decode("utf-8", "replace").rstrip())
            del self._stderr_tail[:-30]

    def _next_line(self, timeout: float) -> str:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            self.kill()
            raise EngineTimeout(f"no answer from the PoB worker within {timeout:.0f} s") from None
        if line is None:
            code = self.proc.poll() if self.proc else None
            tail = " | ".join(self._stderr_tail[-5:])
            self.kill()  # reap it and remove its folder
            raise EngineUnavailable(f"the PoB worker stopped (exit code {code}){': ' + tail if tail else ''}")
        return line

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def request(self, payload: dict[str, Any], timeout: float = REQUEST_TIMEOUT) -> dict[str, Any]:
        if not self.alive:
            self.kill()  # reap a worker that died on its own, and remove its folder
            raise EngineUnavailable("the PoB worker is not running")
        assert self.proc and self.proc.stdin
        try:
            self.proc.stdin.write((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError as e:
            self.kill()
            raise EngineUnavailable(f"the PoB worker stopped: {e}") from None
        self.requests += 1
        reply = json.loads(self._next_line(timeout))
        if not reply.get("ok"):
            raise EngineError(reply.get("error") or "PoB calculation failed")
        return reply

    def close(self) -> None:
        if self.proc is None:
            self._drop_user_dir()
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.kill()
        self.proc = None
        self._drop_user_dir()

    def kill(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.proc = None
        self._drop_user_dir()

    def _drop_user_dir(self) -> None:
        if self.user_dir is not None:
            shutil.rmtree(self.user_dir, ignore_errors=True)
            self.user_dir = None

    def __enter__(self) -> Worker:
        if not self.alive:
            self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class _Pool:
    """At most one idle worker per PoB folder in this process, closed after IDLE_SECONDS unused.
    Workers handed out are tracked too, so that `shutdown` can stop one in the middle of a run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle: dict[str, tuple[Worker, float]] = {}
        self._busy: set[Worker] = set()
        self._timer: threading.Timer | None = None

    def take(self, pob_dir: Path) -> Worker:
        key = str(pob_dir)
        with self._lock:
            entry = self._idle.pop(key, None)
        if entry and not entry[0].alive:
            entry[0].close()
            entry = None
        if entry:
            w = entry[0]
        else:
            w = Worker(pob_dir)
            w.start()
        with self._lock:
            self._busy.add(w)
        return w

    def drop(self, worker: Worker) -> None:
        """A worker that failed in use: killed, not kept."""
        with self._lock:
            self._busy.discard(worker)
        worker.kill()

    def give_back(self, worker: Worker) -> None:
        with self._lock:
            self._busy.discard(worker)
        if not worker.alive:
            worker.close()
            return
        key = str(worker.pob_dir)
        with self._lock:
            old = self._idle.pop(key, None)
            self._idle[key] = (worker, time.monotonic())
            self._schedule()
        if old and old[0] is not worker:
            old[0].close()

    def _schedule(self) -> None:
        if self._timer is None:
            self._timer = threading.Timer(IDLE_SECONDS / 3, self._reap)
            self._timer.daemon = True
            self._timer.start()

    def _reap(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._timer = None
            stale = [k for k, (_, t) in self._idle.items() if now - t > IDLE_SECONDS]
            workers = [self._idle.pop(k)[0] for k in stale]
            if self._idle:
                self._schedule()
        for w in workers:
            w.close()

    def close_all(self) -> None:
        with self._lock:
            workers = [w for w, _ in self._idle.values()]
            self._idle.clear()
        for w in workers:
            w.close()

    def shutdown(self) -> None:
        """Process exit: close idle workers and kill those still calculating (their runs are marked
        interrupted on the next start)."""
        with self._lock:
            busy = list(self._busy)
            self._busy.clear()
        self.close_all()
        for w in busy:
            w.kill()


POOL = _Pool()


@contextmanager
def acquire(pob_dir: Path) -> Iterator[Worker]:
    """A running worker for this caller only; returned to the pool afterwards (or killed if broken)."""
    worker = POOL.take(pob_dir)
    try:
        yield worker
    except BaseException:
        POOL.drop(worker)
        raise
    POOL.give_back(worker)


# ---------------------------------------------------------------- calculation setup


@dataclass
class CalcConfig:
    """What a calculation is for. Everything unset is taken from the PoB save as it is."""
    socket_group: int | None = None      # PoB socket group (1-based) of the main skill
    active_skill: int | None = None      # active skill inside that group (1-based)
    skill_part: int | None = None
    config: dict[str, Any] = field(default_factory=dict)  # PoB configuration inputs, e.g. resistancePenalty

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> CalcConfig:
        d = d or {}
        cfg = d.get("config") or {}
        if not isinstance(cfg, dict):
            raise ValueError("config must be an object of PoB configuration inputs")
        clean = {}
        for k, v in cfg.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_ ]{0,60}", str(k)) or not isinstance(v, (int, float, str, bool)):
                raise ValueError(f"unsupported configuration input: {k}")
            clean[str(k)] = v
        def opt_int(name: str) -> int | None:
            v = d.get(name)
            return None if v in (None, "") else int(v)
        return cls(opt_int("socket_group"), opt_int("active_skill"), opt_int("skill_part"), clean)

    def to_dict(self) -> dict[str, Any]:
        return {"socket_group": self.socket_group, "active_skill": self.active_skill,
                "skill_part": self.skill_part, "config": dict(sorted(self.config.items()))}

    def key(self) -> str:
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()[:16]


def xml_hash(xml: str) -> str:
    return hashlib.sha256(xml.encode("utf-8")).hexdigest()


def calc_key(engine: str, xml_digest: str, cfg: CalcConfig, replacements: list[dict[str, Any]]) -> str:
    reps = sorted((r["slot"], hashlib.sha256((r.get("text") or "").encode()).hexdigest() if r.get("text") else "empty")
                  for r in replacements)
    blob = json.dumps({"e": engine, "x": xml_digest, "c": cfg.to_dict(), "r": reps}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def cache_get(conn: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT result FROM calc_cache WHERE key=?", (key,)).fetchone()
    return db.unpack(row["result"]) if row else None


def cache_put(conn: sqlite3.Connection, items: list[tuple[str, dict[str, Any]]]) -> None:
    if not items:
        return
    now = _now()
    with conn:
        conn.executemany("INSERT OR REPLACE INTO calc_cache(key, result, created_at) VALUES(?,?,?)",
                         [(k, db.pack(v), now) for k, v in items])
        n = conn.execute("SELECT count(*) FROM calc_cache").fetchone()[0]
        if n > CACHE_ROWS:
            conn.execute("DELETE FROM calc_cache WHERE key IN (SELECT key FROM calc_cache ORDER BY created_at LIMIT ?)",
                         (n - CACHE_ROWS,))


def metrics(output: dict[str, Any] | None) -> dict[str, float | None]:
    out = output or {}
    return {k: out.get(name) for k, name in METRIC_OUTPUT.items()}


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per metric: before, after, change and % change (None when a side is missing or before is 0, and
    for resistances: they are percentages already, and a relative change of -11% to 22% says nothing)."""
    res = {}
    for k, _, label, higher in METRICS:
        b, a = before.get(k), after.get(k)
        entry: dict[str, Any] = {"label": label, "before": b, "after": a, "change": None, "percent": None,
                                 "higher_is_better": higher}
        if isinstance(b, (int, float)) and isinstance(a, (int, float)):
            entry["change"] = a - b
            entry["percent"] = (a - b) / abs(b) * 100 if b and not k.endswith("_res") else None
        res[k] = entry
    return res


class Session:
    """A build loaded in a worker with a fixed calculation setup; evaluates item replacements."""

    def __init__(self, worker: Worker, xml: str, cfg: CalcConfig, conn: sqlite3.Connection | None = None):
        self.worker, self.xml, self.cfg, self.conn = worker, xml, cfg, conn
        self.shared: dict[str, str] = {}
        self.xml_digest = xml_hash(xml)
        self.engine = engine_version(worker.pob_dir)
        self.info = self._load()

    @property
    def key(self) -> str:
        return f"{self.xml_digest}:{self.cfg.key()}"

    def _load(self) -> dict[str, Any]:
        key = self.key
        if self.worker.loaded_key == key and self.worker.loaded_info:
            return self.worker.loaded_info
        self.worker.loaded_key = None
        info = self.worker.request({"cmd": "load", "xml": self.xml})
        c = self.cfg
        if c.socket_group or c.active_skill or c.skill_part or c.config:
            req: dict[str, Any] = {"cmd": "set_main"}
            if c.socket_group:
                req["socket_group"] = c.socket_group
            if c.active_skill:
                req["active_skill"] = c.active_skill
            if c.skill_part:
                req["skill_part"] = c.skill_part
            if c.config:
                req["config"] = c.config
            changed = self.worker.request(req)
            info.update(main_skill=changed["main_skill"], main_output=changed["main_output"], config=changed["config"])
        self.worker.loaded_key, self.worker.loaded_info = key, info
        return info

    def evaluate(self, sets: list[list[dict[str, Any]]], chunk: int = 25,
                 cancel: threading.Event | None = None) -> list[dict[str, Any]]:
        """One result per replacement list ({slot, text} or {slot, empty: True}); [] = the build as saved."""
        if self.shared:
            pairs = {**self.shared, **{b: a for a, b in self.shared.items()}}
            sets = [changes + [{**c, "slot": pairs[c["slot"]]} for c in changes if c["slot"] in pairs]
                    for changes in sets]
        results: list[dict[str, Any] | None] = [None] * len(sets)
        keys = [calc_key(self.engine, self.xml_digest, self.cfg, s) for s in sets]
        if self.worker.loaded_key != self.key:  # another session used the worker since
            self.info = self._load()
        todo = []
        for i, k in enumerate(keys):
            hit = cache_get(self.conn, k) if self.conn is not None else None
            if hit is not None:
                hit["cached"] = True
                results[i] = hit
            else:
                todo.append(i)
        for start in range(0, len(todo), chunk):
            if cancel is not None and cancel.is_set():
                raise EngineCancelled("cancelled")
            batch = todo[start:start + chunk]
            reply = self.worker.request({"cmd": "evaluate", "sets": [sets[i] for i in batch]})
            fresh = []
            for i, r in zip(batch, reply["results"]):
                r = self._normalize(r)
                results[i] = r
                if r.get("ok"):
                    fresh.append((keys[i], r))
            if self.conn is not None:
                cache_put(self.conn, fresh)
        return [r for r in results if r is not None]

    def _normalize(self, r: dict[str, Any]) -> dict[str, Any]:
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error"), "problems": r.get("problems") or []}
        return {"ok": True, "metrics": metrics(r.get("output")), "unmet": r.get("unmet") or [],
                "problems": r.get("problems") or [], "skill": r.get("main_skill"),
                "seconds": r.get("seconds")}

    def parse_items(self, texts: list[str]) -> list[dict[str, Any]]:
        return self.worker.request({"cmd": "parse_items", "texts": texts})["items"]


def describe_setup(info: dict[str, Any], cfg: CalcConfig) -> dict[str, Any]:
    """What the numbers are for: main skill, socket groups to choose from, and the configuration used."""
    ms = info.get("main_skill") or {}
    conf = info.get("config") or {}
    penalty = conf.get("resistancePenalty")
    return {
        "skill": ms.get("skill"), "skill_part": ms.get("skill_part_name"), "socket_group": ms.get("socket_group"),
        "group_label": ms.get("group_label"), "group_enabled": ms.get("enabled"),
        "socket_groups": [{"index": g["index"], "label": g.get("label"), "enabled": g.get("enabled"),
                           "skills": [s["name"] for s in g.get("skills") or []], "source": g.get("source")}
                          for g in info.get("socket_groups") or []],
        "level": info.get("level"),
        "resistance_penalty": penalty if penalty is not None else "PoB default",
        "enemy_is_boss": conf.get("enemyIsBoss"),
        "config_overrides": cfg.config,
        "tree_version": info.get("tree_version"),
    }
