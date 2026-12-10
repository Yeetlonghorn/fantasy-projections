"""NBA SQLite database (`data/nba.db`): schema and connection helper. ADR 0014.

Separate from the NFL database (`fp.db`). Shared contract: change it only through the CEO.
Conventions:
  * player_id  = Sleeper NBA player id (TEXT). Every source maps onto it via player_aliases (ADR 0003).
  * game_day   = US-Eastern calendar date 'YYYY-MM-DD' (GLOSSARY: Game day). Replaces (season, week).
  * team       = canonical NBA abbreviation (NBA teams module, added with the schedule ticket).
  * game_id    = '{game_day}_{AWAY}_{HOME}', e.g. '2026-12-10_BOS_NYK'.
  * timestamps = ISO-8601 UTC strings.
Tables for feeds (props, odds, lineups, box scores, DK salaries) are added by the tickets that ingest them.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

DB_PATH = Path(os.environ.get("FP_NBA_DB", Path(__file__).resolve().parent.parent / "data" / "nba.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    player_id    TEXT PRIMARY KEY,          -- Sleeper NBA id
    full_name    TEXT NOT NULL,
    search_name  TEXT NOT NULL,             -- fp.names.search_name(full_name)
    position     TEXT,                      -- PG SG SF PF C (Sleeper may list several)
    team         TEXT,                      -- canonical, NULL if free agent
    espn_id      TEXT,
    status       TEXT,
    updated_at   TEXT
);
CREATE INDEX IF NOT EXISTS ix_players_search ON players(search_name);

-- Any source's identifier -> player_id.
CREATE TABLE IF NOT EXISTS player_aliases (
    source       TEXT NOT NULL,
    source_key   TEXT NOT NULL,             -- source id, or search_name|team when the source has no id
    player_id    TEXT NOT NULL,
    PRIMARY KEY (source, source_key)
);

CREATE TABLE IF NOT EXISTS games (
    game_id      TEXT PRIMARY KEY,
    game_day     TEXT NOT NULL,             -- ET date
    tip_utc      TEXT,
    away_team    TEXT NOT NULL,
    home_team    TEXT NOT NULL,
    espn_id      TEXT,
    status       TEXT,                      -- scheduled / in_progress / suspended / final / postponed / canceled
    away_score   INTEGER,
    home_score   INTEGER
);
CREATE INDEX IF NOT EXISTS ix_games_day ON games(game_day);

-- Projection output. One run = one execution of the projection engine for one game day.
CREATE TABLE IF NOT EXISTS projection_runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    game_day     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    notes        TEXT
);

-- Freeze rule (ADR 0005): once a game tips off, later runs copy its rows from the last run before tip.
CREATE TABLE IF NOT EXISTS stat_projections (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, stat TEXT NOT NULL,
    mean REAL NOT NULL, sd REAL, source TEXT NOT NULL, n_books INTEGER,
    PRIMARY KEY (run_id, player_id, stat)
);

-- DK points per player. scoring = 'dk'.
CREATE TABLE IF NOT EXISTS fp_projections (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, scoring TEXT NOT NULL,
    name TEXT, position TEXT, team TEXT, opp TEXT, game_id TEXT,
    minutes REAL,
    mean REAL NOT NULL, sd REAL, p10 REAL, p50 REAL, p90 REAL,
    market_share REAL,
    frozen_run_id INTEGER,
    PRIMARY KEY (run_id, player_id, scoring)
);
"""


_init_lock = threading.Lock()
_ready: Set[str] = set()  # database files this process has already created / migrated


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    """Open the NBA database, creating and migrating it on first use in this process.

    Setup runs once per file under a lock: the page and a refresh thread often open a brand-new
    file at the same moment, and two concurrent WAL switches fail with "database is locked".
    """
    p = Path(path or DB_PATH)
    key = str(p.resolve())
    if key not in _ready:
        with _init_lock:
            if key not in _ready:
                p.parent.mkdir(parents=True, exist_ok=True)
                con = sqlite3.connect(p, timeout=30)
                try:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.executescript(SCHEMA)
                    _migrate(con)
                finally:
                    con.close()
                _ready.add(key)
    con = sqlite3.connect(p, timeout=30)
    con.row_factory = sqlite3.Row
    return con


# Columns added after the first NBA schema: table -> [(column, SQL type)]. connect() adds missing ones.
_ADDED_COLUMNS: Dict[str, List[Tuple[str, str]]] = {}


def _migrate(con: sqlite3.Connection) -> None:
    for table, cols in _ADDED_COLUMNS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for c, typ in cols:
            if c not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {c} {typ}")
    con.commit()


def latest_run_id(con: sqlite3.Connection, game_day: str) -> Optional[int]:
    r = con.execute("SELECT MAX(run_id) FROM projection_runs WHERE game_day=?", (game_day,)).fetchone()
    return r[0] if r else None


# Game statuses that will not be played (any more) on their game day.
DONE_STATUSES = ("final", "postponed", "canceled")


def default_game_day(con: sqlite3.Connection) -> Optional[str]:
    """The next game day with a game not yet final (postponed/canceled games don't count), else the newest
    game day with games, else None. Status-based, not clock-based: a late West Coast game still live after
    midnight ET keeps its own game day as the default."""
    marks = ",".join("?" * len(DONE_STATUSES))
    r = con.execute(f"SELECT MIN(game_day) FROM games WHERE COALESCE(status, '') NOT IN ({marks})",
                    DONE_STATUSES).fetchone()
    if r and r[0]:
        return r[0]
    r = con.execute("SELECT MAX(game_day) FROM games").fetchone()
    return r[0] if r else None
