"""NBA SQLite database (`data/nba.db`): schema and connection helper. ADR 0014.

Separate from the NFL database (`fp.db`). Shared contract: change it only through the CEO.
Conventions:
  * player_id  = Sleeper NBA player id (TEXT). Every source maps onto it via player_aliases (ADR 0003).
  * game_day   = US-Eastern calendar date 'YYYY-MM-DD' (GLOSSARY: Game day). Replaces (season, week).
  * team       = canonical NBA abbreviation (NBA teams module, added with the schedule ticket).
  * game_id    = '{game_day}_{AWAY}_{HOME}', e.g. '2026-12-10_BOS_NYK'.
  * timestamps = ISO-8601 UTC strings.
  * season     = ESPN season year = the year the season ends (2026-27 -> 2027); see season_of().
  * stats      = STATS keys (pts reb ast fg3m stl blk tov), the DraftKings NBA counting stats.
Tables for feeds (props, odds, lineups) are added by the tickets that ingest them; DK slates/salaries: #9.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fp.db import CASH_SCHEMA, OWNERSHIP_SCHEMA, SCORECARD_SCHEMA, migrate_ownership_lineups

DB_PATH = Path(os.environ.get("FP_NBA_DB", Path(__file__).resolve().parent.parent / "data" / "nba.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    player_id    TEXT PRIMARY KEY,          -- Sleeper NBA id
    full_name    TEXT NOT NULL,
    search_name  TEXT NOT NULL,             -- fp.names.search_name(full_name)
    position     TEXT,                      -- PG SG SF PF C (Sleeper may list several)
    team         TEXT,                      -- canonical, NULL if free agent
    espn_id      TEXT,
    status       TEXT,                      -- Sleeper roster status (ACT, TWO-WAY, ...), not injuries
    injury_status TEXT,                     -- Sleeper injury_status as given (Out, GTD, DTD, IR, ...), NULL = none (#7)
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

-- Last time ESPN's schedule for a game day was read successfully (a day without games leaves no games rows).
CREATE TABLE IF NOT EXISTS schedule_checks (
    game_day     TEXT PRIMARY KEY,          -- ET date
    checked_at   TEXT NOT NULL
);

-- Projection output. One run = one execution of the projection engine for one game day.
CREATE TABLE IF NOT EXISTS projection_runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    game_day     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    notes        TEXT
);

-- Freeze rule (ADR 0005): once a game tips off, later runs copy its rows from the last run before tip.
-- stat: nba_markets.MARKETS (combos are check rows, not summed). source: 'market' (prop consensus, n_books)
-- or 'fill' (per-minute rate x minutes, no prop for that stat).
CREATE TABLE IF NOT EXISTS stat_projections (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, stat TEXT NOT NULL,
    mean REAL NOT NULL, sd REAL, source TEXT NOT NULL, n_books INTEGER,
    PRIMARY KEY (run_id, player_id, stat)
);

-- ESPN box scores (#5): one row per player per game, DNPs included (played=0). Final games only.
-- player_id is NULL until the ESPN player is matched to a Sleeper id (player_aliases source 'espn').
CREATE TABLE IF NOT EXISTS box_scores (
    game_id        TEXT NOT NULL,
    espn_player_id TEXT NOT NULL,
    player_id      TEXT,
    name           TEXT NOT NULL,
    team           TEXT NOT NULL,
    espn_position  TEXT,                    -- ESPN's G/F/C/PG/... as listed in the box score
    starter        INTEGER NOT NULL,        -- 1/0
    played         INTEGER NOT NULL,        -- 0 = did not play (minutes and stats NULL)
    minutes        REAL,
    pts INTEGER, reb INTEGER, ast INTEGER, fg3m INTEGER, stl INTEGER, blk INTEGER, tov INTEGER,
    fgm INTEGER, fga INTEGER, fg3a INTEGER, ftm INTEGER, fta INTEGER, oreb INTEGER, dreb INTEGER,
    pf INTEGER, plus_minus INTEGER,
    PRIMARY KEY (game_id, espn_player_id)
);
CREATE INDEX IF NOT EXISTS ix_box_player ON box_scores(player_id);

-- Team totals per game (sum of the team's players, ESPN 'totals'). minutes = 240 + 25 per overtime.
-- A row here means the game's box score is stored: ingest and backfill skip such games.
CREATE TABLE IF NOT EXISTS team_box_scores (
    game_id      TEXT NOT NULL,
    team         TEXT NOT NULL,
    opp          TEXT NOT NULL,
    periods      INTEGER NOT NULL,
    minutes      REAL NOT NULL,
    pts INTEGER, reb INTEGER, ast INTEGER, fg3m INTEGER, stl INTEGER, blk INTEGER, tov INTEGER,
    fgm INTEGER, fga INTEGER, fg3a INTEGER, ftm INTEGER, fta INTEGER, oreb INTEGER, dreb INTEGER,
    pf INTEGER,
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (game_id, team)
);

-- Owner-editable NBA settings: key -> JSON value. Defaults in DEFAULT_SETTINGS; see get_settings().
CREATE TABLE IF NOT EXISTS settings (
    key          TEXT PRIMARY KEY,
    value        TEXT NOT NULL
);

-- RotoWire NBA player props (#4), one row per (player, market, book, line, fetch). market: fp.nba_markets.MARKETS.
-- player_id NULL = unmatched (raw_name/team kept and reported). A re-ingest replaces the rows of games that
-- have not tipped; tipped games keep their last pre-tip rows forever (nba-plan History).
CREATE TABLE IF NOT EXISTS props (
    fetched_at   TEXT NOT NULL,
    game_day     TEXT NOT NULL,
    game_id      TEXT,
    player_id    TEXT,
    source_id    TEXT,                      -- RotoWire playerID
    raw_name     TEXT NOT NULL,
    team         TEXT,
    market       TEXT NOT NULL,
    book         TEXT NOT NULL,
    line         REAL,
    over_price   INTEGER,
    under_price  INTEGER,
    pulled_at    TEXT                       -- #7: set when a re-fetch no longer had any prop of this player for
                                            -- this untipped game; the rows are kept (projection unchanged) and the
                                            -- page warns. A player whose props come back gets fresh rows.
);
CREATE INDEX IF NOT EXISTS ix_props_day ON props(game_day, player_id, market);

-- Game lines per book (#4). spread_home < 0 = home favored. Same keep-pre-tip rule as props.
CREATE TABLE IF NOT EXISTS game_lines (
    game_id      TEXT NOT NULL,
    book         TEXT NOT NULL,
    fetched_at   TEXT NOT NULL,
    spread_home  REAL,
    spread_home_price INTEGER,
    spread_away_price INTEGER,
    total        REAL,
    over_price   INTEGER,
    under_price  INTEGER,
    home_ml      INTEGER,
    away_ml      INTEGER
);
CREATE INDEX IF NOT EXISTS ix_game_lines ON game_lines(game_id, fetched_at);

-- Team points lines per book (#4). Same keep-pre-tip rule as props.
CREATE TABLE IF NOT EXISTS team_totals (
    game_id      TEXT NOT NULL,
    team         TEXT NOT NULL,
    book         TEXT NOT NULL,
    fetched_at   TEXT NOT NULL,
    line         REAL NOT NULL,
    over_price   INTEGER,
    under_price  INTEGER
);
CREATE INDEX IF NOT EXISTS ix_team_totals ON team_totals(game_id, team);

-- DraftKings NBA Classic slates (#9), one row per draft group. Fetched from the DK lobby (source 'lobby',
-- real DraftGroupId) or imported from a DK salary CSV (source 'import', synthetic negative id; ADR 0006).
-- label = DK's name for the slate ('Main', 'Turbo', 'Night', ...) or the import label. start_utc = first tip.
CREATE TABLE IF NOT EXISTS dk_slates (
    draft_group_id INTEGER PRIMARY KEY,
    game_day     TEXT NOT NULL,             -- ET date of the slate's games
    label        TEXT NOT NULL,
    source       TEXT NOT NULL,             -- 'lobby' | 'import'
    games        INTEGER NOT NULL,          -- distinct games in the salary rows
    start_utc    TEXT,
    fetched_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_dk_slates_day ON dk_slates(game_day);

-- DK NBA salaries per slate (#9). dk_player_id = DK's draftable ID (per draft group). position = DK listed
-- position ('PG/SG'); roster_positions = the lineup slots the player may fill ('PG/SG/G/UTIL').
-- player_id NULL = not matched to a Sleeper id. Keep rule: once a slate's first game has tipped, its rows are
-- never replaced or deleted (nba-plan History); before that a re-fetch/re-import replaces the slate's rows.
CREATE TABLE IF NOT EXISTS dk_salaries (
    draft_group_id   INTEGER NOT NULL,
    dk_player_id     INTEGER NOT NULL,
    player_id        TEXT,
    name             TEXT NOT NULL,
    position         TEXT NOT NULL,
    roster_positions TEXT NOT NULL,
    salary           INTEGER NOT NULL,
    team             TEXT NOT NULL,
    opp              TEXT,
    game_id          TEXT,
    game_day         TEXT,
    tip_utc          TEXT,
    dk_avg_pts       REAL,
    dk_status        TEXT,                  -- DK CSV 'Status' (OUT, Q, ...), '' = none
    fetched_at       TEXT NOT NULL,
    PRIMARY KEY (draft_group_id, dk_player_id)
);
CREATE INDEX IF NOT EXISTS ix_dk_salaries_player ON dk_salaries(player_id);

-- RotoWire NBA lineups (#7): one row per player listed on a game's lineup card (the five starters, then the
-- "may not play" list; a starter who is also in that list is one row with starter = 1). Same keep rule as props:
-- a re-fetch replaces the rows of games that have not tipped; tipped games keep their last pre-tip rows forever.
-- player_id NULL = unmatched (raw_name/team kept). Who's OUT is resolved in fp/nba_status.py.
CREATE TABLE IF NOT EXISTS lineups (
    fetched_at   TEXT NOT NULL,
    game_day     TEXT NOT NULL,
    game_id      TEXT,
    team         TEXT NOT NULL,
    player_id    TEXT,
    source_id    TEXT,                      -- RotoWire player id (same ids as props.source_id)
    raw_name     TEXT NOT NULL,
    position     TEXT,                      -- card slot: PG SG SF PF C for starters, G F C in the may-not-play list
    starter      INTEGER NOT NULL,          -- 1 = one of the five
    lineup       TEXT,                      -- the team card's status: 'expected' | 'confirmed' (other words lowercased)
    injury       TEXT,                      -- RotoWire tag as shown: Out, OFS, Doubt, Ques, Prob; NULL = none
    play_pct     INTEGER                    -- RotoWire play probability class: 0, 25, 50, 75, 100
);
CREATE INDEX IF NOT EXISTS ix_lineups_day ON lineups(game_day, player_id);

-- Team minutes per run (#6): the 240-minute fill. target_minutes = 240 + expected overtime minutes;
-- minutes_sum = sum of the team's projected minutes; market_minutes = players with props (kept as is);
-- fill_scale = factor on the recent minutes of players without props; points_scale = points fit (ADR 0019):
-- fitted / pre-fit fill minutes; runs before it: factor on fill players' pts/3PM toward the team's implied points
-- (NULL = no implied points); flag = plain-words reason, NULL = fine.
-- props_locked (ADR 0044) = 1: this team's prop players kept their implied minutes and points_scale = the factor on its
-- bench's pts/3PM; 0: the points fit or older; NULL: a run before the column.
-- out_minutes (#7) = team-recent minutes of the team's OUT players, handed to the fill players.
CREATE TABLE IF NOT EXISTS team_minutes (
    run_id INTEGER NOT NULL, team TEXT NOT NULL, game_id TEXT,
    target_minutes REAL NOT NULL, minutes_sum REAL NOT NULL, market_minutes REAL NOT NULL,
    fill_scale REAL, points_scale REAL, implied_points REAL, flag TEXT, out_minutes REAL,
    props_locked INTEGER,
    PRIMARY KEY (run_id, team)
);

-- DK points per player. scoring = 'dk'. minutes = projected minutes (#6); implied_minutes = what the props
-- imply (NULL without single-stat props); recent_minutes = last-N average; combo_minutes = combos' check;
-- minutes_source 'props' (implied blended with recent) | 'props-position' (implied from position-average rates, no
-- history) | 'props-thin' (implied, little history and no recent minutes this season) | 'recent' (props imply no
-- minutes) | 'fill' (team-recent minutes scaled by the team fill) | 'out' (#7: status OUT, 0 minutes) | NULL (no
-- minutes). status/status_source/starter (#7) = fp.nba_status at run time (kept with the run, so a tipped game's
-- pre-tip status stays); props_pulled_at = when the player's props disappeared (warning only).
-- #8 simulation (minutes first, then stats given minutes): mean = DK points INCLUDING the expected double/triple-
-- double bonus (bonus = that expected bonus); sd, p10 (Floor), p50 (Median), p90 (Ceiling) of simulated DK points
-- (all 0 for OUT rows). frozen_run_id = NULL live; else the last pre-tip run these rows were copied from (freeze).
CREATE TABLE IF NOT EXISTS fp_projections (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, scoring TEXT NOT NULL,
    name TEXT, position TEXT, team TEXT, opp TEXT, game_id TEXT,
    minutes REAL, implied_minutes REAL, recent_minutes REAL, combo_minutes REAL, minutes_source TEXT,
    status TEXT, status_source TEXT, starter TEXT, props_pulled_at TEXT,
    mean REAL NOT NULL, sd REAL, p10 REAL, p50 REAL, p90 REAL,
    market_share REAL,
    frozen_run_id INTEGER,
    bonus REAL,
    PRIMARY KEY (run_id, player_id, scoring)
);

-- Daily backtest (#13): finished game days scored against box scores. variant 'live' = the frozen pre-tip
-- projections (for each final game, the latest run of the day created before its tip with rows for it); other
-- variants (#14) are re-runs of the same source runs under other settings (fp.model.nba_backtest.VARIANTS), never
-- written as projection runs; their run_id = the source run. One row per player: projected rows of the source run plus players who played without a
-- projection (proj_* NULL). act_minutes/act_dk = 0 for a projected player who did not play or has no box row.
-- p10/p50/p90 = Floor/Median/Ceiling of the scored projection (NULL in runs before the #8 simulation).
-- resolved: 'id' (box row matched by player_id) | 'name' (unmatched box row found by search_name + team) |
-- 'none' (no box row and the team has no unmatched rows with minutes: did not play) | 'unresolved' (no box row
-- but the team has unmatched rows with minutes: may have played; left out of every metric).
-- base_dk = DK's own average points (dk_salaries.dk_avg_pts) from a salary row fetched before the tip: the naive
-- baseline; kept from the first scoring on re-scores (a later DK average would include the game itself).
CREATE TABLE IF NOT EXISTS backtest_rows (
    game_day     TEXT NOT NULL,
    variant      TEXT NOT NULL,
    player_id    TEXT NOT NULL,
    game_id      TEXT NOT NULL,
    run_id       INTEGER,                   -- the scored (pre-tip) run; NULL = played without a projection
    team         TEXT,
    minutes_source TEXT,
    status       TEXT,
    proj_minutes REAL, proj_dk REAL, p10 REAL, p50 REAL, p90 REAL,
    base_dk      REAL,
    act_minutes  REAL NOT NULL,
    act_dk       REAL NOT NULL,
    played       INTEGER NOT NULL,          -- 1 = played in the box score
    resolved     TEXT NOT NULL,
    PRIMARY KEY (game_day, variant, player_id)
);

-- One summary per scored game day and variant (#13); a day is stored once at least one game is scored.
-- Metrics (JSON): see fp/model/nba_backtest.py.
CREATE TABLE IF NOT EXISTS backtest_days (
    game_day     TEXT NOT NULL,
    variant      TEXT NOT NULL,
    scored_at    TEXT NOT NULL,
    settings     TEXT,                      -- distinct settings JSONs of the scored runs, as a JSON list
    run_ids      TEXT,                      -- comma-separated scored runs
    games_scored INTEGER NOT NULL,
    games_skipped INTEGER NOT NULL,         -- final games with no pre-tip run (or no tip time)
    games_pending INTEGER NOT NULL,         -- games not final yet / box score not stored
    metrics      TEXT NOT NULL,             -- JSON, see fp/model/nba_backtest.py
    PRIMARY KEY (game_day, variant)
);

-- Rates-only tuning on box-score history (#14): one row per tuning run and kind ('season_weights'). Evidence only:
-- the live settings never change from it. params/results: JSON, see fp/model/nba_tuning.py.
CREATE TABLE IF NOT EXISTS backtest_tuning (
    kind         TEXT NOT NULL,
    tuned_at     TEXT NOT NULL,             -- UTC 'YYYY-MM-DDTHH:MM:SSZ'
    params       TEXT NOT NULL,
    results      TEXT NOT NULL,
    PRIMARY KEY (kind, tuned_at)
);

-- Single-stat prop consensus means of finished game days, kept for the implied-minutes stat-weight fit
-- (fp/model/nba_implied_weights.py): the consensus takes ~30 s a day, so each finished day is computed once.
CREATE TABLE IF NOT EXISTS prop_means (
    game_day     TEXT NOT NULL,
    player_id    TEXT NOT NULL,
    market       TEXT NOT NULL,             -- a STATS key
    mean         REAL NOT NULL,
    PRIMARY KEY (game_day, player_id, market)
);
-- What each simulated game was drawn from (fp.model.nba_box_sim.pack), so Cash % can draw the same game with everybody
-- in it. A started game keeps the row of its last run before the tip (fp_projections.frozen_run_id).
CREATE TABLE IF NOT EXISTS box_sim_inputs (
    run_id       INTEGER NOT NULL,
    game_id      TEXT NOT NULL,
    inputs       BLOB NOT NULL,
    PRIMARY KEY (run_id, game_id)
);
-- One row per finished game day whose means are in prop_means (also days with no matched props).
CREATE TABLE IF NOT EXISTS prop_means_days (
    game_day     TEXT PRIMARY KEY,
    computed_at  TEXT NOT NULL,
    hold         REAL                       -- setting one_sided_hold the means were made with; NULL = before ADR 0039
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
                    con.executescript(SCHEMA + OWNERSHIP_SCHEMA + CASH_SCHEMA + SCORECARD_SCHEMA)
                    _migrate(con)
                finally:
                    con.close()
                _ready.add(key)
    con = sqlite3.connect(p, timeout=30)
    con.row_factory = sqlite3.Row
    return con


# Columns added after the first NBA schema: table -> [(column, SQL type)]. connect() adds missing ones.
_ADDED_COLUMNS: Dict[str, List[Tuple[str, str]]] = {
    # #5: ESPN season year (2027 = 2026-27) and type (1 preseason, 2 regular, 3 playoffs, 5 play-in).
    "games": [("season", "INTEGER"), ("season_type", "INTEGER")],
    # #6: implied minutes and the 240-minute fill.
    "fp_projections": [("implied_minutes", "REAL"), ("recent_minutes", "REAL"), ("combo_minutes", "REAL"),
                       ("minutes_source", "TEXT"),
                       # #7: who's OUT and pulled props.
                       ("status", "TEXT"), ("status_source", "TEXT"), ("starter", "TEXT"),
                       ("props_pulled_at", "TEXT"),
                       # #8: expected DD/TD bonus inside mean.
                       ("bonus", "REAL"),
                       # ADR 0023: flags on this player's minutes (spot starter, past 1.5x his baseline); NULL = none.
                       ("minutes_flag", "TEXT"),
                       # ADR 0032: a no-prop player's chance to enter the game (if he is active) and his minutes if he
                       # does; minutes = the product. NULL: props, OUT, runs before it.
                       ("play_chance", "REAL"), ("minutes_if_plays", "REAL")],
    "players": [("injury_status", "TEXT")],
    # #13: JSON of the NBA settings a run was built with, and code_version = fp.pipeline.VERSION (the API
    # version: it is not bumped by model-only changes, so it does not identify the projection code exactly).
    "projection_runs": [("settings", "TEXT"), ("code_version", "INTEGER")],
    "props": [("pulled_at", "TEXT")],
    "team_minutes": [("out_minutes", "REAL"), ("props_locked", "INTEGER")],     # ADR 0044
    "prop_means_days": [("hold", "REAL")],     # ADR 0039
    "ownership_runs": [("contest", "TEXT NOT NULL DEFAULT 'double_up'")],   # ADR 0035
    "cash_predictions": [("plan", "TEXT")],
}


def _migrate(con: sqlite3.Connection) -> None:
    for table, cols in _ADDED_COLUMNS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for c, typ in cols:
            if have and c not in have:      # none = this connection was set up without that table
                con.execute(f"ALTER TABLE {table} ADD COLUMN {c} {typ}")
    con.commit()
    migrate_ownership_lineups(con)


def latest_run_id(con: sqlite3.Connection, game_day: str) -> Optional[int]:
    r = con.execute("SELECT MAX(run_id) FROM projection_runs WHERE game_day=?", (game_day,)).fetchone()
    return r[0] if r else None


# Game statuses that will not be played (any more) on their game day.
DONE_STATUSES = ("final", "postponed", "canceled")


# Unsettled games more than this many days before the newest final game are ignored for the default
# (an old backfilled game ESPN left 'suspended' must not pull the default back years).
STALE_DAYS = 7


def default_game_day(con: sqlite3.Connection) -> Optional[str]:
    """The next game day with a game not yet final (postponed/canceled games don't count), else the newest
    game day with games, else None. Status-based, not clock-based: a late West Coast game still live after
    midnight ET keeps its own game day as the default. Unsettled games older than the newest final game
    minus STALE_DAYS are ignored."""
    marks = ",".join("?" * len(DONE_STATUSES))
    r = con.execute(f"""SELECT MIN(game_day) FROM games WHERE COALESCE(status, '') NOT IN ({marks})
                        AND game_day >= COALESCE((SELECT date(MAX(game_day), '-{STALE_DAYS} days') FROM games
                                                  WHERE status = 'final'), '')""",
                    DONE_STATUSES).fetchone()
    if r and r[0]:
        return r[0]
    r = con.execute("SELECT MAX(game_day) FROM games").fetchone()
    return r[0] if r else None


# DraftKings NBA counting stats, the keys used for box scores, rates and (later) props.
STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")

# Season types whose box scores count (ESPN): 2 regular season, 3 playoffs, 5 play-in. Preseason (1) does not.
COUNTED_SEASON_TYPES = (2, 3, 5)


def season_of(game_day: str) -> int:
    """ESPN season year of an ET game day: Aug-Dec belong to the season ending next year."""
    y, m = int(game_day[:4]), int(game_day[5:7])
    return y + 1 if m >= 8 else y


# rate_params (ADR 0016): per stat, how per-minute rates weigh box-score history (fp.model.nba_rates). A past game
#   counts 0.5 ** (games he has played since / half_life) x season_decay ** (seasons back), over this season and
#   the 3 before; the rate is pulled toward his position's average by `shrinkage` weighted minutes. half_life None =
#   no recency. Defaults fitted on 2024-25 to 2026-27 box scores, each season scored by a fit on the other two
#   (fp.model.nba_tuning re-runs that fit daily as evidence). Replaced `season_weights` (one list for every stat,
#   no recency, shrinkage 150); settings that still carry season_weights (older projection runs) are rated that way.
#   recent_games = games played averaged for the Minutes column (recent minutes).
DEFAULT_RATE_PARAMS: Dict[str, Dict[str, Any]] = {
    "pts": {"half_life": 17.0, "season_decay": 0.5, "shrinkage": 25.0},
    "reb": {"half_life": 34.0, "season_decay": 0.5, "shrinkage": 50.0},
    "ast": {"half_life": 17.0, "season_decay": 0.4, "shrinkage": 50.0},
    "fg3m": {"half_life": 34.0, "season_decay": 0.5, "shrinkage": 25.0},
    "stl": {"half_life": 46.0, "season_decay": 0.8, "shrinkage": 250.0},
    "blk": {"half_life": 46.0, "season_decay": 0.8, "shrinkage": 150.0},
    "tov": {"half_life": 34.0, "season_decay": 0.5, "shrinkage": 100.0},
}
# Player ranges (ADR 0029): how far minutes and stats spread, per player (fp.model.nba_ranges). Fitted on 2024-25 to
#   2026-27 box scores by fp.model.nba_ranges_fit; a stat missing here (tov) did not beat its old range on the seasons
#   left out and keeps it. k = how many games everyone's range counts against the player's own past (None = his own past
#   adds nothing); season_decay = what each older season of it counts. Since 2026-12-24 points' simulated games
#   are threes, twos and free throws ("shots", fp.model.nba_shots) around the average of the first solve
#   (fp.model.nba_props.solve_mean); POINTS_CURVE_DEC21 is the one curve that did both before (ADR 0038).
DEFAULT_RANGES: Dict[str, Any] = {
    "minutes": {"k": 20.0, "season_decay": 0.5, "miss_mean": 0.9151, "position": {"C": 0.916, "PF": 0.993, "PG": 0.96,
        "SF": 1.052, "SG": 1.062}, "fill": [58.0429, -0.49576, -0.01128], "props": [49.57797, -0.25551, -0.01354]},
    "stats": {
        "pts": {"shots": {"mix": [0.346, 0.158], "prior": 10.0, "season_decay": 0.5, "spread": [1.084, 1.05, 2.047]}},
        "reb": {"k": 640.0, "season_decay": 0.5, "miss_mean": 0.9383, "position": {}, "phi": 1.0653, "tau": 0.00497},
        "ast": {"k": 320.0, "season_decay": 0.5, "miss_mean": 0.9065, "position": {}, "phi": 1.0866, "tau": 0.00868},
        "fg3m": {"k": None, "season_decay": 1.0, "miss_mean": 0.8397, "position": {}, "phi": 1.077, "tau": 0.0},
        "stl": {"k": None, "season_decay": 1.0, "miss_mean": 0.9169, "position": {}, "phi": 1.0436, "tau": 0.0},
        "blk": {"k": None, "season_decay": 1.0, "miss_mean": 0.8008, "position": {}, "phi": 1.0191, "tau": 0.07423},
    },
}
POINTS_CURVE_DEC21 = {"k": 80.0, "season_decay": 1.0, "miss_mean": 0.8758, "position": {}, "phi": 2.5421, "tau": 0.0}
RANGES_DEC21: Dict[str, Any] = dict(DEFAULT_RANGES, stats=dict(DEFAULT_RANGES["stats"], pts=POINTS_CURVE_DEC21))
ONE_SIDED_HOLD_BEFORE = 0.045     # the cut before ADR 0039; fixed here, so old runs re-run the same
# Whole box scores (ADR 0043, fp.model.nba_box_sim), measured on 2023-24 to 2025-26 box scores.
DEFAULT_BOX_SIM: Dict[str, Any] = {
    "two_pct": 0.545, "three_pct": 0.361, "ft_pct": 0.781,
    "pace_sd": 0.028, "own_pace_sd": 0.015,         # possessions, as a share: both teams together, each team apart
    "assisted": [0.535, 0.854],                     # assists per made two and per made three
    "oreb_share": {"G": 0.212, "F": 0.255, "C": 0.315},
    "late_tie": 0.2,
    "catch_up": 0.0025,         # made shots of the team behind (ahead) go up (down) by this share per point
    "blowout": 0.40,            # minutes a regular loses per point of margin past 8
    "enter": [0.65, 0.25],      # how much the margin decides whether a player with a 40% / 80% chance to play gets in
    # night to night swing of a player's share of the team's shots, threes, rebounds, ... on top of plain luck
    "active": 0.16,             # one swing for all of a player's rebounds, assists, steals, blocks and turnovers ...
    "active_shots": 0.4,        # ... and, to this power, for his shots
    "form": {"shots": 0.0, "fg3m": 0.25, "ftm": 0.0, "reb": 0.0, "ast": 0.16, "stl": 0.15, "blk": 0.25, "tov": 0.0},
}
DEFAULT_SETTINGS: Dict[str, Any] = {
    "rate_params": DEFAULT_RATE_PARAMS,
    "recent_games": 5,
    # Owner decisions 2026-12-11 (docs/owner-questions.md). A run's stored settings without one of these keys
    # (runs before that day) keep the old behavior, so re-runs reproduce what the site showed.
    "out_statuses": ["OUT", "DOUBT"],   # statuses that take a player's minutes away (old: OUT only)
    "traded_factor": 0.75,              # a just-traded non-starter without props: his minutes for his old team
                                        # this season x this (old: no minutes until he plays for the new team)
    # Chance to play by status: Floor/Median/Ceiling include the chance an injury-tagged player sits; DK points
    # stay as if he plays. Stored as the table itself, so a change re-runs exactly (True = the first table,
    # fp.model.nba_simulate.PLAY_CHANCE_V1, with DTD 0.5; Owner moved DTD to 0.75 on 2026-12-11).
    "sit_chance": {"DOUBT": 0.25, "QUES": 0.5, "GTD": 0.5, "DTD": 0.75, "PROB": 0.75},
    # Implied-minutes stat weights (ADR 0018, Owner decision 2026-12-12): how much each propped stat's minutes guess
    # counts. Fitted on 2024-25 to 2026-27 box scores by fp.model.nba_minutes_weights (how close each stat's rate
    # comes to what players do next); the props fit (fp.model.nba_implied_weights) is the check. A run's settings
    # without this key (runs before that day) use nba_minutes.BASE_WEIGHT, the old 1 / .5 / .25.
    "implied_weights": {"pts": 0.55, "reb": 1.0, "ast": 0.15, "fg3m": 0.5, "stl": 0.45, "blk": 0.5, "tov": 0.25},
    # Points fit (ADR 0019, Owner decision 2026-12-12): fill-player minutes are fitted so each team's projected
    # points equal its team total, prop players' minutes moving the other way by position group. minutes_warning:
    # any player fitted over this many minutes is flagged (the fit is not stopped; 48 is the hard limit). A run's
    # settings without points_fit (runs before that day) keep the old half-way points scaling of fill pts/3PM.
    "points_fit": True,
    "minutes_warning": 40.0,
    # Props locked (ADR 0044, Owner decision 2026-12-25): prop players keep the minutes their props imply and only the
    # points and threes of the others move to the team total. With at least min_props prop players the others' minutes are
    # split steeper first (meaning of each number: fp.model.nba_bench). It replaces the points fit, so it needs
    # points_fit. props_locked False, or a run's settings without this key: the points fit.
    "props_locked": True,
    "bench_split": {"min_props": 5, "games": 10, "power": 1.5, "power_range": [0.4, 3.0], "share": 0.25, "limit": 20.0,
                    "limit_starter": 24.0, "rate_range": [0.3, 2.5]},
    # Fill baseline (ADR 0023, Owner decision 2026-12-13): a RotoWire starter without props has a fill baseline of
    # at least starter_minutes (spot starters with under 20 recent minutes averaged ~27 in 2023-26 box scores); the
    # old fill cap (1.5x team-recent, 40 most) is gone, and a fill player past fill_flag_factor x his baseline flags
    # his team. A run's settings without these keys keep the old cap and no starter floor.
    "starter_minutes": 27.0,
    "fill_flag_factor": 1.5,
    # Fitted fill (ADR 0031, Owner decision 2026-12-21): the baseline minutes of players without props and how the
    # fill is split, all fitted on 2023-24 to 2026-27 box scores by fp.model.nba_fill_fit (refitted 2026-12-22 with
    # the predicted game's own result taken out of the inputs; meaning of each number: fp.model.nba_fill). None, or a
    # run's settings without this key: the rules above (starter_minutes, strict groups).
    "fill_fit": {"memory_games": 2.53, "memory_decay": 2.02, "sim_all": 1.02, "sim_same": 0.437,
                 "prior_games": 0.208, "prior_starter": 17.8, "prior_bench": 5.91, "traded_share": 0.223,
                 "power": 0.872, "group_weight": 0.193, "injured": [-4.08, 0.245]},
    # Chance to play x minutes if he plays (ADR 0032, Owner decision 2026-12-21), for players without props; needs
    # fill_fit and is fitted on top of its numbers by fp.model.nba_play_chance_fit (meaning of each number:
    # fp.model.nba_play_chance). None, or a run's settings without this key: fill_fit alone.
    "play_chance": {"chance": [-1.881, 0.7042, 0.315, 3.43],
                    "minutes": {"memory_games": 1.8, "memory_decay": 2.17, "sim_all": 0.284, "sim_same": 0.182,
                                "prior_games": 3.32, "prior_starter": 13.3, "prior_bench": 8.34,
                                "traded_share": 0.00569, "power": 0.827, "group_weight": 0.036, "chance_power": 1.86},
                    "spread": [30.7, -0.06031, 0.04363]},
    # Minutes before the props are up (ADR 0045, Owner decision 2026-12-25), needs fill_fit: on a team with fewer than
    # under_props players with a single-stat prop, the minutes of its players without props come from the trees named here
    # (fp/model/nba_early_minutes_<model>_*.npz, fitted by fp.model.nba_early_minutes_fit). None, or a run's settings
    # without this key: the fill above.
    "early_minutes": {"model": "2026-12-25", "under_props": 5},
    # What the optimizer counts of a Questionable player's DK points until the news is in (ADR 0046, Owner decision
    # 2026-12-25; fp.optimizer.nba.play_share). The projection itself never changes. 1 = off. A run's settings without
    # this key (runs before that day) count him in full.
    "questionable_share": 0.63,
    # Player ranges (ADR 0029). A run's settings without this key (runs before 2026-12-21) keep the old fixed ranges.
    "ranges": DEFAULT_RANGES,
    # The book's cut taken off a player prop with a price on one side only (ADR 0039, Owner decision 2026-12-24):
    # measured against two-sided prices of the same player and line. A run's settings without this key (runs before
    # that day) keep ONE_SIDED_HOLD_BEFORE.
    "one_sided_hold": 0.08,
    # Both teams simulated together as one box score (ADR 0043). Runs without this key drew every player by himself.
    "box_sim": DEFAULT_BOX_SIM,
}


def get_settings(con: sqlite3.Connection) -> Dict[str, Any]:
    """DEFAULT_SETTINGS overlaid with the stored values."""
    out = json.loads(json.dumps(DEFAULT_SETTINGS))      # deep copy: rate_params is nested
    for k, v in con.execute("SELECT key, value FROM settings"):
        if k in out:
            out[k] = json.loads(v)
    return out


def save_settings(con: sqlite3.Connection, values: Dict[str, Any]) -> Dict[str, Any]:
    """Store known keys (caller validates values); returns the merged settings."""
    with con:
        con.executemany("INSERT INTO settings(key, value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        [(k, json.dumps(v)) for k, v in values.items() if k in DEFAULT_SETTINGS])
    return get_settings(con)
