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
    imported_at  TEXT NOT NULL,
    current_stage TEXT                    -- stage key the player chose (phase name or "lo-hi"); NULL = by level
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

-- Guide updates replace build_stages. Keep user notes outside that table, by stable stage key:
-- the level range ("22-30") of a leveled stage, the phase name ("Midgame") of a stage without one.
CREATE TABLE IF NOT EXISTS guide_notes(
    build_id INTEGER NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
    levels   TEXT NOT NULL,  -- empty for notes common to all stages
    body     TEXT NOT NULL,
    PRIMARY KEY(build_id, levels)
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

-- Base item types from Path of Building (PoE2) game data: item type and slot lookups for stash items.
CREATE TABLE IF NOT EXISTS item_bases(
    name      TEXT PRIMARY KEY,           -- e.g. Broadhead Quiver
    type      TEXT NOT NULL,              -- PoB item type: Bow, Quiver, Ring, Body Armour...
    sub_type  TEXT,
    req_level INTEGER,
    req_str   INTEGER,
    req_dex   INTEGER,
    req_int   INTEGER
) WITHOUT ROWID;

-- Stash: items the player owns, collected by copying them in game (Ctrl+C), pasting, or from PoB saves.
-- One scope per profile and league; every change to its items bumps `revision` in the same transaction.
CREATE TABLE IF NOT EXISTS stash_scopes(
    id           INTEGER PRIMARY KEY,
    profile      TEXT NOT NULL,
    league       TEXT NOT NULL,
    revision     INTEGER NOT NULL DEFAULT 0,
    confirmed_at TEXT,                    -- last time the player confirmed the stash is up to date
    created_at   TEXT NOT NULL,
    UNIQUE(profile, league)
);

CREATE TABLE IF NOT EXISTS stash_sessions(
    id           INTEGER PRIMARY KEY,
    scope_id     INTEGER NOT NULL REFERENCES stash_scopes(id) ON DELETE CASCADE,
    source       TEXT NOT NULL,           -- clipboard | paste | pob
    tab          TEXT,
    started_at   TEXT NOT NULL,
    heartbeat_at TEXT,
    ended_at     TEXT,
    end_reason   TEXT,                    -- stopped | timeout | app_closed | interrupted
    added        INTEGER NOT NULL DEFAULT 0,
    review       INTEGER NOT NULL DEFAULT 0,
    duplicates   INTEGER NOT NULL DEFAULT 0,
    ignored      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS stash_items(
    id              INTEGER PRIMARY KEY,
    scope_id        INTEGER NOT NULL REFERENCES stash_scopes(id) ON DELETE CASCADE,
    tab             TEXT,
    external_id     TEXT,                 -- the game's unique item id when known (PoB imports)
    fingerprint     TEXT NOT NULL,
    name            TEXT,
    base            TEXT,
    item_type       TEXT,
    slot            TEXT,                 -- first equipment slot it fits (PoB slot name), NULL if none
    category        TEXT,
    rarity          TEXT,
    required_level  INTEGER,
    status          TEXT NOT NULL CHECK (status IN ('pending', 'available', 'archived')),
    review_reason   TEXT,                 -- why a pending item needs the player: duplicate | equipped | unknown_base...
    archived_reason TEXT,                 -- sold | discarded | replaced | merged
    duplicate_of    INTEGER,
    source          TEXT NOT NULL,        -- clipboard | paste | pob
    session_id      INTEGER,
    raw             TEXT NOT NULL,        -- original text, kept so newer parsers can read it again
    parsed          BLOB NOT NULL,        -- db.pack of itemtext.parse() without the raw text
    parser_version  INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    last_seen       TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS stash_items_scope_status_slot ON stash_items(scope_id, status, slot);
CREATE INDEX IF NOT EXISTS stash_items_scope_fingerprint ON stash_items(scope_id, fingerprint);
CREATE UNIQUE INDEX IF NOT EXISTS stash_items_scope_external ON stash_items(scope_id, external_id)
    WHERE external_id IS NOT NULL AND status != 'archived';

CREATE TABLE IF NOT EXISTS stash_events(
    id            INTEGER PRIMARY KEY,
    scope_id      INTEGER NOT NULL REFERENCES stash_scopes(id) ON DELETE CASCADE,
    session_id    INTEGER,
    item_id       INTEGER,
    kind          TEXT NOT NULL,          -- add | update | archive | restore | resolve | delete
    before_data   BLOB,                   -- db.pack of the item row before the change (whole row for delete), NULL for add
    after_version INTEGER,                -- item version right after the change (undo only if still equal)
    created_at    TEXT NOT NULL,
    undone_at     TEXT
);
CREATE INDEX IF NOT EXISTS stash_events_scope ON stash_events(scope_id, id);

-- Gear optimisation and build comparison runs. The process that starts a run owns its worker and
-- writes progress here; any process can ask for cancellation through `cancel_requested`.
CREATE TABLE IF NOT EXISTS optimization_runs(
    id               INTEGER PRIMARY KEY,
    kind             TEXT NOT NULL,       -- upgrades | optimize | compare_builds
    scope_id         INTEGER,
    revision         INTEGER,
    snapshot_id      INTEGER,
    snapshot_hash    TEXT,
    config_hash      TEXT NOT NULL,
    engine_version   TEXT,
    state            TEXT NOT NULL,       -- queued | running | done | cancelled | failed | interrupted
    progress         BLOB,
    request          BLOB,
    result           BLOB,
    owner_pid        INTEGER,
    heartbeat_at     TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    finished_at      TEXT
);
CREATE INDEX IF NOT EXISTS optimization_runs_lookup ON optimization_runs(kind, config_hash, id);

-- Results of single PoB calculations, keyed by everything that affects them (see evaluator.py).
CREATE TABLE IF NOT EXISTS calc_cache(
    key        TEXT PRIMARY KEY,
    result     BLOB NOT NULL,
    created_at TEXT NOT NULL
) WITHOUT ROWID;
"""

# PRAGMA user_version: 0 = before stash, 1 = stash/optimizer/cache, 2 = local guide notes,
# 3 = guide phases (stages without a level range) and the stage the player chose.
# Increment when changing the schema so existing databases run the upgrade on their next open.
SCHEMA_VERSION = 3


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
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        return conn
    _backup_before_migration(conn, path, version)
    conn.executescript(SCHEMA)
    _migrate(conn)
    if version < 3:
        _migrate_phases(conn)
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return conn


def _backup_before_migration(conn: sqlite3.Connection, path: Path, version: int) -> None:
    """Copy a database that already holds data before new tables are added (SQLite online backup)."""
    has_data = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('builds', 'character_snapshots')").fetchone()[0]
    if not has_data:
        return
    target = path.parent / "backups" / f"{path.stem}-schema{version}.db"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    dst = sqlite3.connect(target)
    try:
        conn.backup(dst)
    finally:
        dst.close()


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(gems)")}
    if "family" not in cols:  # added after the first release; filled by `gamedata update`
        conn.execute("ALTER TABLE gems ADD COLUMN family TEXT")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(builds)")}
    if "current_stage" not in cols:
        conn.execute("ALTER TABLE builds ADD COLUMN current_stage TEXT")


def _migrate_phases(conn: sqlite3.Connection) -> None:
    """Version 3: stages without a level range are phases.

    Before, they were sorted by name after the leveled stages, and all shared the note key "1-100".
    Put them in phase order, and give a "1-100" note to the first phase when no stage really covers
    levels 1-100 (the note was shown on every phase; it was most likely written for the first).
    """
    from . import buildfile  # buildfile -> gamedata -> db: import here, not at module load

    with conn:
        for (build_id,) in conn.execute("SELECT id FROM builds").fetchall():
            rows = conn.execute("SELECT idx, name, level_min, level_max FROM build_stages WHERE build_id=? ORDER BY idx",
                                (build_id,)).fetchall()
            ordered = sorted(rows, key=lambda r: buildfile.stage_order(r["name"], r["level_min"], r["level_max"]))
            if [r["idx"] for r in ordered] != [r["idx"] for r in rows]:
                # Two steps: (build_id, idx) is the primary key.
                for new, r in enumerate(ordered):
                    conn.execute("UPDATE build_stages SET idx=? WHERE build_id=? AND idx=?", (-1 - new, build_id, r["idx"]))
                conn.execute("UPDATE build_stages SET idx=-1-idx WHERE build_id=? AND idx<0", (build_id,))
            phases = [p for r in ordered if (p := buildfile.stage_phase(r["name"]))]
            leveled_full = any(buildfile.stage_phase(r["name"]) is None and (r["level_min"], r["level_max"]) == (1, 100)
                               for r in ordered)
            if phases and not leveled_full:
                conn.execute("UPDATE OR IGNORE guide_notes SET levels=? WHERE build_id=? AND levels='1-100'",
                             (phases[0], build_id))


def pack(obj: Any) -> bytes:
    return zlib.compress(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 9)


def unpack(blob: bytes) -> Any:
    return json.loads(zlib.decompress(blob).decode("utf-8"))


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
