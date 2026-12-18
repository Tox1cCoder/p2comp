"""Campaign tables, created next to the core schema without touching db.SCHEMA_VERSION.

The campaign feature keeps its own version in meta (`campaign_schema_version`), so it never
competes with PRAGMA user_version owned by db.py (stash/optimizer) or with other features.
`ensure(conn)` is idempotent and cheap (one meta read once the tables exist): every campaign
entry point calls it before its first query. Version 1 only adds new tables, so no data that
existed before is touched and no backup is needed; a later version that alters campaign tables
must copy the database first (see db._backup_before_migration).
"""

from __future__ import annotations

import sqlite3

from . import db

VERSION = 1
META_KEY = "campaign_schema_version"

SCHEMA = """
-- One progress scope per profile, character and league. `patch` is the game version the player
-- plays; `catalog_version` the catalog last used (a newer one maps old objective ids through id_map).
CREATE TABLE IF NOT EXISTS campaign_scopes(
    id              INTEGER PRIMARY KEY,
    profile         TEXT NOT NULL DEFAULT 'default',
    character       TEXT NOT NULL,
    league          TEXT NOT NULL,
    patch           TEXT,
    catalog_version TEXT,
    current_act     INTEGER,                  -- set by the player; NULL = take it from the evidence
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE(profile, character, league)
);

-- Every change the player (or an import) makes is one action: the unit of undo.
CREATE TABLE IF NOT EXISTS campaign_actions(
    id         INTEGER PRIMARY KEY,
    scope_id   INTEGER NOT NULL REFERENCES campaign_scopes(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,                 -- record | correct | screenshot | assign_session | unassign_session | catalog_upgrade
    summary    TEXT,
    payload    BLOB,                          -- db.pack of what undo needs (e.g. previous session owner)
    created_at TEXT NOT NULL,
    undone_at  TEXT
);
CREATE INDEX IF NOT EXISTS campaign_actions_scope ON campaign_actions(scope_id, id);

-- Observations from the player and PoB (and screenshots, in older versions). Log events are not copied here: they are read
-- from campaign_log_events of the sessions assigned to the scope. Undo sets revoked_at, never deletes.
CREATE TABLE IF NOT EXISTS campaign_evidence(
    id              INTEGER PRIMARY KEY,
    scope_id        INTEGER NOT NULL REFERENCES campaign_scopes(id) ON DELETE CASCADE,
    action_id       INTEGER REFERENCES campaign_actions(id) ON DELETE SET NULL,
    objective_id    TEXT,
    reward_id       TEXT,
    area_id         TEXT,
    kind            TEXT NOT NULL,            -- campaign_contracts.EVIDENCE_KINDS
    value           TEXT,
    source          TEXT NOT NULL,            -- manual | screenshot | pob
    confidence      TEXT NOT NULL DEFAULT 'high',
    is_correction   INTEGER NOT NULL DEFAULT 0,
    observed_at     TEXT,
    tz_certain      INTEGER NOT NULL DEFAULT 0,
    recorded_at     TEXT NOT NULL,
    note            TEXT,
    detail          BLOB,                     -- db.pack of extra fields (screenshot field values, image hash)
    catalog_version TEXT,
    revoked_at      TEXT
);
CREATE INDEX IF NOT EXISTS campaign_evidence_scope ON campaign_evidence(scope_id, objective_id);

-- Client.txt files read so far. A file is known by its identity (volume + file index on Windows),
-- the hash of its first bytes, and the checkpoint just before `offset`; any mismatch means the file
-- was replaced or truncated and is read again from the start (events are deduplicated by key).
CREATE TABLE IF NOT EXISTS campaign_log_files(
    id              INTEGER PRIMARY KEY,
    path            TEXT NOT NULL,
    file_key        TEXT NOT NULL,
    head_hash       TEXT,
    offset          INTEGER NOT NULL DEFAULT 0,   -- bytes consumed, always at a line boundary
    checkpoint_hash TEXT,                         -- hash of the bytes just before offset
    size_seen       INTEGER,
    mtime_seen      REAL,
    state           TEXT NOT NULL DEFAULT 'active',  -- active | replaced | missing
    first_import_at TEXT NOT NULL,
    last_import_at  TEXT,
    UNIQUE(path, file_key)
);

-- Play sessions split at "LOG FILE OPENING" and long gaps. A session belongs to a scope only after
-- the player assigns it (status 'assigned'); hints are character names seen in level-up lines.
CREATE TABLE IF NOT EXISTS campaign_log_sessions(
    id              INTEGER PRIMARY KEY,
    session_key     TEXT NOT NULL UNIQUE,     -- stable across re-imports of the same history
    file_id         INTEGER REFERENCES campaign_log_files(id) ON DELETE SET NULL,
    started_local   TEXT,
    ended_local     TEXT,
    start_reason    TEXT,                     -- log_opened | gap | file_start
    events          INTEGER NOT NULL DEFAULT 0,
    character_hints BLOB,                     -- db.pack: [{name, class, level, kind, count}]
    scope_id        INTEGER REFERENCES campaign_scopes(id) ON DELETE SET NULL,
    status          TEXT NOT NULL DEFAULT 'unassigned',  -- unassigned | assigned | ignored
    assigned_at     TEXT,
    assigned_by     TEXT                      -- user | rule
);
CREATE INDEX IF NOT EXISTS campaign_log_sessions_scope ON campaign_log_sessions(scope_id, status);

-- Parsed events only: no raw lines, chat or seeds. `event_key` makes re-imports idempotent.
CREATE TABLE IF NOT EXISTS campaign_log_events(
    id             INTEGER PRIMARY KEY,
    event_key      TEXT NOT NULL UNIQUE,
    file_id        INTEGER REFERENCES campaign_log_files(id) ON DELETE SET NULL,
    byte_offset    INTEGER,
    session_id     INTEGER REFERENCES campaign_log_sessions(id) ON DELETE SET NULL,
    kind           TEXT NOT NULL,             -- log_opened | area_generated | area_entered | level_up | death
    local_time     TEXT NOT NULL,             -- 'YYYY-MM-DDTHH:MM:SS' as the PC clock wrote it
    utc_offset_min INTEGER,                   -- offset assumed when importing; NULL = unknown
    tz_certain     INTEGER NOT NULL DEFAULT 0,
    tick           INTEGER,                   -- the client's millisecond counter on the line
    area_id        TEXT,
    area_level     INTEGER,                   -- monster level of the area, NOT the character level
    area_name      TEXT,
    character      TEXT,
    class_name     TEXT,
    level          INTEGER,                   -- character level from a level-up line
    imported_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS campaign_log_events_session ON campaign_log_events(session_id, local_time);
"""


def ensure(conn: sqlite3.Connection) -> None:
    """Create or upgrade the campaign tables. Call outside an open transaction."""
    stored = db.get_meta(conn, META_KEY)
    if stored == str(VERSION):
        return
    if stored is not None and stored.isdigit() and int(stored) > VERSION:
        return  # written by a newer app: never downgrade its tables or version
    if conn.in_transaction:
        raise RuntimeError("campaign_db.ensure must run before a transaction is opened")
    conn.executescript(SCHEMA)
    with conn:
        db.set_meta(conn, META_KEY, str(VERSION))


def connect() -> sqlite3.Connection:
    """A connection with the core and campaign tables ready (one connection per thread)."""
    conn = db.connect()
    ensure(conn)
    return conn
