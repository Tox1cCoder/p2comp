"""Battle Optimizer tables, next to the campaign tables, with their own version in meta.

Like campaign_db, this never touches PRAGMA user_version (db.py) or `campaign_schema_version`:
the key is `battlefield_schema_version`. Version 1 only adds tables, so data that existed before
(stash, optimizer runs, campaign progress) is never altered and no backup is needed. Every row
hangs off a campaign scope (character + league), so deleting a scope removes its army too.
"""

from __future__ import annotations

import sqlite3

from . import campaign_db, db

VERSION = 1
META_KEY = "battlefield_schema_version"

SCHEMA = """
-- An army record (bản quân) of one character in one league. Its content lives in revisions:
-- every save adds one, the latest is the current army. Old revisions are kept for staleness checks.
CREATE TABLE IF NOT EXISTS army_rosters(
    id               INTEGER PRIMARY KEY,
    scope_id         INTEGER NOT NULL REFERENCES campaign_scopes(id) ON DELETE CASCADE,
    label            TEXT,
    current_revision INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS army_rosters_scope ON army_rosters(scope_id, id);

CREATE TABLE IF NOT EXISTS army_revisions(
    id                INTEGER PRIMARY KEY,
    roster_id         INTEGER NOT NULL REFERENCES army_rosters(id) ON DELETE CASCADE,
    revision          INTEGER NOT NULL,
    patch             TEXT,
    source            TEXT NOT NULL DEFAULT 'manual',   -- manual (PoB and the character API have no troops)
    confirmation      TEXT NOT NULL DEFAULT 'draft',    -- draft | confirmed (the player checked it in game)
    reserve_complete  INTEGER,                          -- NULL unknown, 0 some Reserve cards not entered, 1 all
    capacity          INTEGER,                          -- Your Army slots the player confirmed; NULL unknown
    army_power_shown  INTEGER,                          -- Your Army Power the game shows (second source)
    observed_at       TEXT,                             -- when the player looked at the game, if known
    entered_at        TEXT NOT NULL,
    note              TEXT,
    UNIQUE(roster_id, revision)
);

-- One troop card (nhóm quân). stack_id is stable across revisions: two cards of the same type
-- keep different ids. Power: unit_power x quantity when both are known; stack_power is the
-- tooltip total; power_source says where the unit Power came from.
CREATE TABLE IF NOT EXISTS army_stacks(
    id            INTEGER PRIMARY KEY,
    revision_id   INTEGER NOT NULL REFERENCES army_revisions(id) ON DELETE CASCADE,
    stack_id      TEXT NOT NULL,
    position      INTEGER NOT NULL,
    compartment   TEXT NOT NULL,                       -- army | reserve
    troop_key     TEXT,                                -- battlefield catalog key; NULL = custom
    variant       TEXT NOT NULL DEFAULT '',
    custom_name   TEXT,
    quantity      INTEGER,                             -- NULL = not read yet
    unit_power    INTEGER,
    stack_power   INTEGER,
    power_source  TEXT,                                -- tooltip | manual | catalog | NULL
    locked        INTEGER NOT NULL DEFAULT 0,          -- stays in its compartment when optimising
    note          TEXT,
    UNIQUE(revision_id, stack_id)
);

-- One preparation (lần chuẩn bị) of a battle: the conditions read on the battle screen before
-- placing troops. NULL = not known. objective_id is NULL for an "other battle" (custom_name).
-- Nothing here is written to campaign progress.
CREATE TABLE IF NOT EXISTS battle_preps(
    id                 INTEGER PRIMARY KEY,
    scope_id           INTEGER NOT NULL REFERENCES campaign_scopes(id) ON DELETE CASCADE,
    objective_id       TEXT,
    custom_name        TEXT,
    act                INTEGER,
    revision           INTEGER NOT NULL DEFAULT 1,
    roster_id          INTEGER REFERENCES army_rosters(id) ON DELETE SET NULL,  -- link the player confirmed
    required_power     INTEGER,
    enemy_power        INTEGER,
    tray_power         INTEGER,
    deployed_power     INTEGER,
    supplies_required  INTEGER,
    supplies_available INTEGER,
    requires_siege     INTEGER,
    siege_ready        INTEGER,
    field_empty        INTEGER,
    capacity           INTEGER,
    tray               TEXT,                           -- JSON: [quantity, ...] of the tray cards, if read
    min_reserve        TEXT,                           -- JSON: [{troop_key, variant, quantity}]
    note               TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS battle_preps_scope ON battle_preps(scope_id, objective_id, id);

-- Recommendations saved by the desktop window, with the revisions they were computed from:
-- a newer army or preparation revision makes them stale.
CREATE TABLE IF NOT EXISTS battle_recommendations(
    id               INTEGER PRIMARY KEY,
    prep_id          INTEGER NOT NULL REFERENCES battle_preps(id) ON DELETE CASCADE,
    prep_revision    INTEGER NOT NULL,
    roster_id        INTEGER REFERENCES army_rosters(id) ON DELETE SET NULL,
    roster_revision  INTEGER,
    created_at       TEXT NOT NULL,
    result           TEXT NOT NULL                     -- JSON of battlefield.recommend
);
CREATE INDEX IF NOT EXISTS battle_recommendations_prep ON battle_recommendations(prep_id, id);
"""


def ensure(conn: sqlite3.Connection) -> None:
    """Create the battlefield tables (and the campaign tables they reference). Idempotent."""
    campaign_db.ensure(conn)
    stored = db.get_meta(conn, META_KEY)
    if stored == str(VERSION):
        return
    if stored is not None and stored.isdigit() and int(stored) > VERSION:
        return  # written by a newer app: never downgrade its tables or version
    if conn.in_transaction:
        raise RuntimeError("battlefield_db.ensure must run before a transaction is opened")
    conn.executescript(SCHEMA)
    with conn:
        db.set_meta(conn, META_KEY, str(VERSION))
