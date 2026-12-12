"""SQLite storage: one file, WAL mode so the desktop app and MCP server can share it."""

from __future__ import annotations

import json
import os
import sqlite3
import zlib
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) WITHOUT ROWID;

-- Game data extracted from Path of Building (PoE2). Rebuilt by `poe2c gamedata update`.
CREATE TABLE IF NOT EXISTS gems(
    gem_key    TEXT PRIMARY KEY,          -- last segment of the game metadata id, e.g. SkillGemIceShot
    name       TEXT NOT NULL,
    gem_type   TEXT,
    tags       TEXT,
    is_support INTEGER NOT NULL DEFAULT 0,
    family     TEXT                       -- e.g. "Elemental Armament" for tiers I/II/III
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS passives(
    string_id  TEXT PRIMARY KEY,          -- e.g. cold48
    skill      INTEGER NOT NULL,          -- numeric node id used by PoB and the GGG API
    name       TEXT,
    kind       TEXT NOT NULL,             -- small | notable | keystone | jewel | attribute | ascendancy_start
    ascendancy TEXT,
    stats      TEXT                       -- newline separated
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS passives_skill ON passives(skill);

-- Passive tree map (positions, links, names): one zlib-compressed JSON row, see passivemap.py.
CREATE TABLE IF NOT EXISTS tree_layout(
    id   INTEGER PRIMARY KEY CHECK (id = 1),
    data BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS ascendancies(
    code       TEXT PRIMARY KEY,          -- e.g. Ranger1
    class_name TEXT NOT NULL,
    name       TEXT NOT NULL
) WITHOUT ROWID;

-- Imported build guides. Only the latest version of each guide is kept.
CREATE TABLE IF NOT EXISTS builds(
    id           INTEGER PRIMARY KEY,
    title        TEXT NOT NULL UNIQUE,
    author       TEXT,
    link         TEXT,
    ascendancy   TEXT,
    source_name  TEXT,
    content_hash TEXT NOT NULL,
    imported_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS build_stages(
    build_id  INTEGER NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
    idx       INTEGER NOT NULL,
    name      TEXT NOT NULL,
    level_min INTEGER NOT NULL,
    level_max INTEGER NOT NULL,
    data      BLOB NOT NULL,              -- zlib-compressed JSON of the normalized stage
    PRIMARY KEY(build_id, idx)
) WITHOUT ROWID;

-- Character snapshots read from Path of Building saves or PoB codes. Identical content is stored once.
CREATE TABLE IF NOT EXISTS character_snapshots(
    id           INTEGER PRIMARY KEY,
    character    TEXT,                    -- character name when known
    level        INTEGER,
    saved_at     TEXT NOT NULL,           -- when the source was written (file mtime) or imported
    imported_at  TEXT NOT NULL,
    source       TEXT NOT NULL,           -- file path, or "pob-code"
    content_hash TEXT NOT NULL UNIQUE,
    data         BLOB NOT NULL            -- zlib-compressed JSON of the normalized snapshot
);
CREATE INDEX IF NOT EXISTS character_snapshots_by_char ON character_snapshots(character, saved_at);
"""


def data_dir() -> Path:
    override = os.environ.get("POE2C_HOME")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "poe2-companion"


def db_path() -> Path:
    return data_dir() / "poe2c.db"


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(gems)")}
    if "family" not in cols:  # added after the first release; filled by `gamedata update`
        conn.execute("ALTER TABLE gems ADD COLUMN family TEXT")


def pack(obj: Any) -> bytes:
    return zlib.compress(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 9)


def unpack(blob: bytes) -> Any:
    return json.loads(zlib.decompress(blob).decode("utf-8"))


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
