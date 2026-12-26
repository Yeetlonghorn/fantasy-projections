"""SQLite database: schema and connection helper.

This schema is the contract between teams. Change it only through the CEO.
Conventions:
  * player_id  = Sleeper player id (TEXT). Every source maps onto it via player_aliases.
  * team       = canonical abbreviation from fp.teams (e.g. 'JAX', 'WAS', 'LAR').
  * game_id    = '{season}_{week:02d}_{AWAY}_{HOME}' (nflverse style), e.g. '2026_14_DET_ATL'.
  * timestamps = ISO-8601 UTC strings.
  * American odds stored as integers (-115, +240).
"""
from __future__ import annotations
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("FP_DB", Path(__file__).resolve().parent.parent / "data" / "fp.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    player_id    TEXT PRIMARY KEY,          -- Sleeper id
    full_name    TEXT NOT NULL,
    search_name  TEXT NOT NULL,             -- fp.names.search_name(full_name)
    position     TEXT,                      -- QB RB WR TE K DEF, plus IDP: LB DB (DL later)
    team         TEXT,                      -- canonical, NULL if free agent
    gsis_id      TEXT,                      -- nflverse id, e.g. 00-0033873
    espn_id      TEXT,
    status       TEXT,                      -- Sleeper status (Active, Injured Reserve...)
    updated_at   TEXT
);
CREATE INDEX IF NOT EXISTS ix_players_search ON players(search_name);
CREATE INDEX IF NOT EXISTS ix_players_gsis ON players(gsis_id);

-- Any source's identifier -> player_id. source in ('rotowire','draftkings','espn','nflverse').
CREATE TABLE IF NOT EXISTS player_aliases (
    source       TEXT NOT NULL,
    source_key   TEXT NOT NULL,             -- source id, or search_name|team when the source has no id
    player_id    TEXT NOT NULL,
    PRIMARY KEY (source, source_key)
);

CREATE TABLE IF NOT EXISTS games (
    game_id      TEXT PRIMARY KEY,
    season       INTEGER NOT NULL,
    week         INTEGER NOT NULL,
    kickoff_utc  TEXT,
    away_team    TEXT NOT NULL,
    home_team    TEXT NOT NULL,
    espn_id      TEXT,
    status       TEXT,                      -- scheduled / in_progress / final / postponed / canceled
    away_score   INTEGER,
    home_score   INTEGER
);

-- One row per (game, book, fetch). Spread is from the HOME team's perspective (home -3.5 => -3.5).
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

-- Team total points lines, one row per (game, team, book, fetch).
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

-- Player props, one row per (player, market, book, line, fetch).
-- market is one of fp.markets.MARKETS. For yes/no markets (anytime_td) line=0.5, over_price=yes price.
CREATE TABLE IF NOT EXISTS props (
    fetched_at   TEXT NOT NULL,
    season       INTEGER NOT NULL,
    week         INTEGER NOT NULL,
    game_id      TEXT,
    player_id    TEXT,                      -- NULL if unmatched; raw_name kept for debugging
    raw_name     TEXT NOT NULL,
    team         TEXT,
    market       TEXT NOT NULL,
    book         TEXT NOT NULL,
    line         REAL,
    over_price   INTEGER,
    under_price  INTEGER
);
CREATE INDEX IF NOT EXISTS ix_props ON props(season, week, player_id, market);

CREATE TABLE IF NOT EXISTS dk_salaries (
    draft_group_id   INTEGER NOT NULL,
    dk_player_id     INTEGER NOT NULL,      -- the ID DraftKings needs in upload CSVs
    player_id        TEXT,                  -- NULL if unmatched
    name             TEXT NOT NULL,
    position         TEXT NOT NULL,         -- QB RB WR TE DST
    roster_positions TEXT NOT NULL,         -- e.g. 'RB/FLEX'
    salary           INTEGER NOT NULL,
    team             TEXT NOT NULL,
    opp              TEXT,
    game_id          TEXT,
    game_info        TEXT,
    kickoff_utc      TEXT,
    dk_avg_pts       REAL,
    fetched_at       TEXT NOT NULL,
    PRIMARY KEY (draft_group_id, dk_player_id)
);

CREATE TABLE IF NOT EXISTS injuries (
    player_id    TEXT,
    raw_name     TEXT NOT NULL,
    team         TEXT,
    status       TEXT,                      -- Out / Doubtful / Questionable / IR ...
    detail       TEXT,
    source       TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    news_updated REAL                       -- Sleeper: time of his latest news, epoch ms (ADR 0028)
);

-- Weekly box-score + usage history from nflverse (regular + post season).
CREATE TABLE IF NOT EXISTS player_week_stats (
    season INTEGER NOT NULL, week INTEGER NOT NULL,
    gsis_id TEXT NOT NULL, player_id TEXT, name TEXT, position TEXT, team TEXT, opp TEXT,
    pass_att REAL, pass_cmp REAL, pass_yds REAL, pass_tds REAL, pass_int REAL,
    rush_att REAL, rush_yds REAL, rush_tds REAL,
    targets REAL, rec REAL, rec_yds REAL, rec_tds REAL,
    fumbles_lost REAL, two_pt REAL,
    target_share REAL, air_yards_share REAL,
    offense_snaps REAL, offense_pct REAL,
    dk_pts REAL,
    fg_att REAL, fg_made REAL, fg_made_0_39 REAL, fg_made_40_49 REAL, fg_made_50p REAL, fg_missed REAL,
    xp_att REAL, xp_made REAL, xp_missed REAL,
    tackles_solo REAL, tackle_assists REAL, tackles REAL,   -- tackles = solo + assists
    defense_snaps REAL, defense_pct REAL,
    def_sacks REAL,
    PRIMARY KEY (season, week, gsis_id)
);
-- ID matching (fp.ids.resolve_all) updates by gsis_id alone; without this every update scans the table.
CREATE INDEX IF NOT EXISTS ix_player_week_stats_gsis ON player_week_stats(gsis_id);

-- Everyone with an offensive snap that week, players without a single stat included (they have no row above). Read by
-- the scorecard only (fp.model.nfl_scorecard): a player who was on the field and did nothing scored a real 0.
CREATE TABLE IF NOT EXISTS offense_snaps (
    season INTEGER NOT NULL, week INTEGER NOT NULL, team TEXT NOT NULL,
    search_name TEXT NOT NULL,              -- the snap file has no player id
    snaps REAL NOT NULL,
    PRIMARY KEY (season, week, team, search_name)
);

-- Team-level weekly totals (for usage shares + DST model).
CREATE TABLE IF NOT EXISTS team_week_stats (
    season INTEGER NOT NULL, week INTEGER NOT NULL, team TEXT NOT NULL, opp TEXT,
    points_for REAL, points_against REAL,
    pass_att REAL, rush_att REAL, plays REAL,
    sacks REAL, def_int REAL, fumbles_rec REAL, def_tds REAL,
    fg_att REAL, fg_made REAL, xp_att REAL, xp_made REAL,
    def_tackles REAL,                       -- team defensive tackles (solo + assists)
    PRIMARY KEY (season, week, team)
);

-- What the nflverse rows above were built from, so unchanged files are not loaded again (fp.ingest.nflverse).
-- Saved only with the rows they describe; one row per file each part of a season was built from.
CREATE TABLE IF NOT EXISTS nflverse_loads (
    part         TEXT NOT NULL,             -- 'player' (player_week_stats) / 'snaps' (there too, and offense_snaps), 'team' (team_week_stats)
    season       INTEGER NOT NULL,
    file         TEXT NOT NULL,
    etag         TEXT,                      -- the site's version tag, sent back as If-None-Match
    sha256       TEXT,                      -- of the file's content; NULL if the site did not have the file
    code         TEXT NOT NULL,             -- version of the code that built the rows
    loaded_at    TEXT NOT NULL,
    PRIMARY KEY (part, season, file)
);

-- Projection output. One run = one execution of the projection engine.
CREATE TABLE IF NOT EXISTS projection_runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    season       INTEGER NOT NULL,
    week         INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    notes        TEXT
);

-- Freeze rule: once a game kicks off (games.kickoff_utc <= now), every later run copies that game's
-- stat_projections and fp_projections rows unchanged from the last run created before kickoff,
-- and sets fp_projections.frozen_run_id to that run. Ingest keeps started games' props/lines too.

-- Per-stat projections. source = 'market' (from props) or 'model' (usage fill-in).
CREATE TABLE IF NOT EXISTS stat_projections (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, stat TEXT NOT NULL,
    mean REAL NOT NULL, sd REAL, source TEXT NOT NULL, n_books INTEGER,
    PRIMARY KEY (run_id, player_id, stat)
);

-- Fantasy points per scoring system: 'std', 'half', 'ppr', 'dk'.
CREATE TABLE IF NOT EXISTS fp_projections (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, scoring TEXT NOT NULL,
    name TEXT, position TEXT, team TEXT, opp TEXT, game_id TEXT,
    mean REAL NOT NULL, sd REAL, p10 REAL, p50 REAL, p90 REAL,
    market_share REAL,                     -- fraction of the mean that came from market data (0..1)
    frozen_run_id INTEGER,                 -- NULL = live; else the pre-kickoff run these numbers were copied from
    no_props INTEGER,                      -- 1 = no book had a prop on him close to kickoff: projected as not playing (ADR 0047)
    PRIMARY KEY (run_id, player_id, scoring)
);

-- What a player's simulated games need besides his stat means, so any league's scoring rules can be applied to the same
-- games later (fp.league.points). JSON: QB/RB/WR/TE {ranges}, K {rates}, DST {opp_implied}. Copied for frozen games.
-- A QB/RB/WR/TE of a game in box_sim_inputs has {steps} instead (fp.league.rules.step_means): his games are drawn from
-- there.
CREATE TABLE IF NOT EXISTS sim_inputs (
    run_id INTEGER NOT NULL, player_id TEXT NOT NULL, inputs TEXT NOT NULL,
    PRIMARY KEY (run_id, player_id)
);

-- What each simulated NFL game was drawn from (fp.model.nfl_box_sim.pack, ADR 0048), so the same game can be drawn again
-- with everybody in it. A started game keeps the row of its last run before kickoff (fp_projections.frozen_run_id).
CREATE TABLE IF NOT EXISTS box_sim_inputs (
    run_id INTEGER NOT NULL, game_id TEXT NOT NULL, inputs BLOB NOT NULL,
    PRIMARY KEY (run_id, game_id)
);

-- The Owner's ESPN leagues as last read (fp.league). A failed sync only sets last_error. The ESPN sign-in
-- is never stored here: this database is copied to other computers (/api/snapshot).
CREATE TABLE IF NOT EXISTS leagues (
    league_id        TEXT PRIMARY KEY,      -- ESPN's league number
    season           INTEGER NOT NULL,
    week             INTEGER NOT NULL,      -- the week the rosters are for (ESPN's scoring period)
    name             TEXT NOT NULL,
    my_team_id       INTEGER,               -- the Owner's fantasy team; NULL = not known yet
    slots            TEXT NOT NULL,         -- JSON {ESPN lineup slot id: count}
    scoring          TEXT NOT NULL,         -- JSON: ESPN's scoringItems
    synced_at        TEXT NOT NULL,
    last_error       TEXT,                  -- of the latest try; NULL = it worked
    matchups         TEXT                   -- JSON {weeks, pairs}: who plays whom this week (fp.league.espn._matchups)
);
CREATE TABLE IF NOT EXISTS league_teams (
    league_id        TEXT NOT NULL,
    team_id          INTEGER NOT NULL,
    name             TEXT NOT NULL,
    PRIMARY KEY (league_id, team_id)
);
-- Every player on a fantasy team (team_id set) and every player on waivers (team_id NULL). Anyone else is a free agent.
CREATE TABLE IF NOT EXISTS league_players (
    league_id        TEXT NOT NULL,
    espn_id          INTEGER NOT NULL,
    team_id          INTEGER,
    player_id        TEXT,                  -- NULL if unmatched
    name             TEXT NOT NULL,
    position         TEXT,                  -- ESPN's: QB RB WR TE K DST LB DB DL P HC
    nfl_team         TEXT,
    slot             INTEGER,               -- ESPN lineup slot id he is in (20 bench, 21 IR)
    eligible         TEXT NOT NULL,         -- JSON list of slot ids he may fill
    locked           INTEGER NOT NULL,      -- 1 = ESPN had locked him in his slot
    points           REAL,                  -- ESPN's league points this week, only once his game was final at the sync
    PRIMARY KEY (league_id, espn_id)
);
-- Both lineups as they stood at the last good sync before each kickoff of the week, to be scored later.
CREATE TABLE IF NOT EXISTS league_lineups (
    league_id        TEXT NOT NULL,
    season           INTEGER NOT NULL,
    week             INTEGER NOT NULL,
    kickoff_utc      TEXT NOT NULL,
    saved_at         TEXT NOT NULL,
    run_id           INTEGER NOT NULL,      -- projection run the points came from
    current_points   REAL NOT NULL,         -- projected, the lineup set on ESPN
    optimal_points   REAL NOT NULL,
    players          TEXT NOT NULL,         -- JSON: the roster with each player's ESPN slot, optimal slot and points
    matchup          TEXT,                  -- JSON: win chance and the opponent's lineup (fp.league.store.week_matchup)
    PRIMARY KEY (league_id, season, week, kickoff_utc)
);

-- DraftKings contest history, both sports (fp.contests; Owner uploads, ADR 0026). Lives here, not in nba.db,
-- so one file holds the Owner's whole profit/loss. Money in dollars. contest_key / entry_key = DK's ids.
-- Owner settings for these pages: key -> text (e.g. dk_username).
CREATE TABLE IF NOT EXISTS app_settings (
    key          TEXT PRIMARY KEY,
    value        TEXT
);

-- One row per Owner entry, from DK's "Download Entry History" CSV. P/L = winnings_cash + winnings_ticket - entry_fee.
CREATE TABLE IF NOT EXISTS dk_entries (
    entry_key        TEXT PRIMARY KEY,
    contest_key      TEXT,
    sport            TEXT NOT NULL,         -- 'nfl' / 'nba' / other DK sports in lower case
    game_type        TEXT,
    contest_name     TEXT,
    contest_date     TEXT,                  -- as DK gives it (Eastern), 'YYYY-MM-DD HH:MM:SS'
    place            INTEGER,
    points           REAL,
    winnings_cash    REAL,
    winnings_ticket  REAL,
    entry_fee        REAL,
    contest_entries  INTEGER,
    prize_pool       REAL,
    places_paid      INTEGER,
    imported_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_dk_entries_contest ON dk_entries(contest_key);

-- One row per uploaded full-results file ("contest standings" CSV).
CREATE TABLE IF NOT EXISTS dk_contest_results (
    contest_key      TEXT PRIMARY KEY,
    sport            TEXT NOT NULL,
    file_name        TEXT,
    raw_path         TEXT,                  -- copy under data/raw/dk_contests/
    n_entries        INTEGER,
    imported_at      TEXT NOT NULL
);

-- Every entry in an uploaded contest (the whole field), with its lineup as DK writes it.
CREATE TABLE IF NOT EXISTS dk_contest_standings (
    contest_key      TEXT NOT NULL,
    entry_key        TEXT NOT NULL,
    rank             INTEGER,
    entry_name       TEXT,                  -- 'username (3/20)'
    username         TEXT,                  -- entry_name without the '(n/m)' part
    points           REAL,
    lineup           TEXT,                  -- e.g. 'C Nikola Jokic F ... UTIL ...'
    PRIMARY KEY (contest_key, entry_key)
);

-- The players table of an uploaded contest: actual ownership and DK points.
CREATE TABLE IF NOT EXISTS dk_contest_players (
    contest_key      TEXT NOT NULL,
    name             TEXT NOT NULL,
    roster_position  TEXT NOT NULL,
    pct_drafted      REAL,                  -- percent, 0..100
    fpts             REAL,
    PRIMARY KEY (contest_key, name, roster_position)
);

-- Actual EV per finished contest (fp.dfs.contest_ev, ADR 0034), saved by fp.contests.save_ev. One row per contest,
-- dropped when its results file is uploaded again. method: fp.contests.EV_METHOD; rows of an older one are ignored.
CREATE TABLE IF NOT EXISTS contest_ev (
    contest_key      TEXT PRIMARY KEY,
    method           INTEGER NOT NULL,
    created_at       TEXT NOT NULL,
    detail           TEXT NOT NULL          -- JSON: what fp.dfs.contest_ev.work_out returns
);

-- What each place of a contest pays, typed in by the Owner: DraftKings' files don't say it (fp.contests.save_payouts).
CREATE TABLE IF NOT EXISTS dk_contest_payouts (
    contest_key      TEXT PRIMARY KEY,
    payouts          TEXT NOT NULL,         -- JSON: [[first place, last place, dollars each], ...]
    saved_at         TEXT NOT NULL
);

-- Contests the Owner deleted on the Contests page. Their rows above stay, but every total and list leaves them out,
-- so uploading the entry history again does not bring them back and a delete can be undone.
CREATE TABLE IF NOT EXISTS dk_deleted_contests (
    contest_id       TEXT PRIMARY KEY,      -- dk_entries.contest_key, or entry_key when DK gave no contest key
    deleted_at       TEXT NOT NULL
);

-- Lineups the Owner locked on the optimizer page, both sports, to late swap from later (fp.locked_lineups).
CREATE TABLE IF NOT EXISTS locked_lineups (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    sport            TEXT NOT NULL,         -- 'nfl' / 'nba'
    draft_group_id   INTEGER NOT NULL,
    lineup_key       TEXT NOT NULL,         -- sorted 'slot:dk_player_id', so one lineup is saved once
    salary           INTEGER NOT NULL,
    proj             REAL NOT NULL,         -- DK points when locked
    players          TEXT NOT NULL,         -- JSON, slot order: dk_player_id, slot, name, team, position, salary, start_utc, proj
    created_at       TEXT NOT NULL,
    UNIQUE (sport, draft_group_id, lineup_key)
);

-- Double-ups and 50/50s the Owner entered on the optimizer page, both sports, to build lineups for (fp.saved_contests).
CREATE TABLE IF NOT EXISTS saved_contests (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    sport            TEXT NOT NULL,         -- 'nfl' / 'nba'
    name             TEXT NOT NULL,         -- '' = the page describes it
    type             TEXT NOT NULL,         -- 'double_up' / 'fifty_fifty' / 'custom'
    entries          INTEGER NOT NULL,
    paid             INTEGER NOT NULL,      -- places paid
    fee              REAL NOT NULL,
    prize            REAL NOT NULL,         -- per paid place
    multi            INTEGER NOT NULL,      -- 1 = each user may enter more than once
    created_at       TEXT NOT NULL
);
"""

# Projected ownership per contest type (ADR 0030, 0035; types: fp.dfs.settings.CONTESTS), the same tables in both databases; written by fp.dfs.ownership.
# ownership_runs: every update of a slate, kept, so the numbers at lock and before each player's own game can be
# scored. created_at = when its projections were read. own / base = JSON {dk_player_id: percent}: the simulation and
# the simple baseline. ownership_lineups: the newest simulated lineups per slate and type, which late swap continues from.
OWNERSHIP_SCHEMA = """
CREATE TABLE IF NOT EXISTS ownership_runs (
    own_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_group_id   INTEGER NOT NULL,
    run_id           INTEGER NOT NULL,      -- projection run it was built from
    created_at       TEXT NOT NULL,
    lock_utc         TEXT NOT NULL,         -- the slate's first game
    n_lineups        INTEGER NOT NULL,
    settings         TEXT NOT NULL,         -- JSON: field settings and baseline steepness used
    own              TEXT NOT NULL,
    base             TEXT NOT NULL,
    contest          TEXT NOT NULL DEFAULT 'double_up'
);
CREATE INDEX IF NOT EXISTS ix_ownership_runs ON ownership_runs(draft_group_id, own_id);
CREATE TABLE IF NOT EXISTS ownership_lineups (
    draft_group_id   INTEGER NOT NULL,
    own_id           INTEGER NOT NULL,
    lineups          TEXT NOT NULL,         -- JSON: lists of dk_player_id in lineup-slot order
    contest          TEXT NOT NULL DEFAULT 'double_up',
    PRIMARY KEY (draft_group_id, contest)
);
-- The same, but only the newest from before lock: late swap goes on in the table above (the scorecard, ADR 0033).
CREATE TABLE IF NOT EXISTS ownership_lock_lineups (
    draft_group_id   INTEGER NOT NULL,
    own_id           INTEGER NOT NULL,
    lineups          TEXT NOT NULL,
    contest          TEXT NOT NULL DEFAULT 'double_up',
    PRIMARY KEY (draft_group_id, contest)
);
"""


def migrate_ownership_lineups(con: sqlite3.Connection) -> None:
    """Databases from before contest types (ADR 0035) hold one row per slate, all double-ups. The key gains the contest
    type, which SQLite only allows by rebuilding the table. All or nothing, and safe when two processes try at once."""
    def old() -> bool:
        have = {r[1] for r in con.execute("PRAGMA table_info(ownership_lineups)")}
        return bool(have) and "contest" not in have

    if not old():
        return
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        if old():
            con.execute("ALTER TABLE ownership_lineups RENAME TO ownership_lineups_old")
            con.execute("CREATE TABLE ownership_lineups (draft_group_id INTEGER NOT NULL, own_id INTEGER NOT NULL,"
                        " lineups TEXT NOT NULL, contest TEXT NOT NULL DEFAULT 'double_up',"
                        " PRIMARY KEY (draft_group_id, contest))")
            con.execute("INSERT INTO ownership_lineups (draft_group_id, own_id, lineups)"
                        " SELECT draft_group_id, own_id, lineups FROM ownership_lineups_old")
            con.execute("DROP TABLE ownership_lineups_old")
        con.commit()
    except BaseException:
        con.rollback()
        raise


# Cash % (ADR 0029), the same two tables in both databases. dk_quantiles: every player's simulated DK points "if he
# is active" per projection run (an injury tag is left out; an NBA player without props keeps the 0 of the games he
# never enters, ADR 0032) (fp.model.simulate.quantile_grid; written by the projection runs, read by fp.dfs.cash).
# cash_predictions: every Cash % shown before lock, kept so it can be scored once the contest's results are uploaded.
CASH_SCHEMA = """
CREATE TABLE IF NOT EXISTS dk_quantiles (
    run_id           INTEGER NOT NULL,
    player_id        TEXT NOT NULL,
    q                BLOB NOT NULL,
    PRIMARY KEY (run_id, player_id)
);
CREATE TABLE IF NOT EXISTS cash_predictions (
    cash_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_group_id   INTEGER NOT NULL,
    run_id           INTEGER NOT NULL,      -- projection run the player numbers came from
    created_at       TEXT NOT NULL,
    lock_utc         TEXT NOT NULL,
    contest          TEXT NOT NULL,         -- JSON: entries, paid, fee, prize
    field            TEXT NOT NULL,         -- JSON: where the opponents came from (saved ownership update or simulated)
    lineups          TEXT NOT NULL,         -- JSON: lists of dk_player_id
    cash             TEXT NOT NULL,         -- JSON: Cash % per lineup, 0-1
    plan             TEXT                   -- JSON: entry plans shown (ADR 0036), {way: the last one}, newest last
);
CREATE INDEX IF NOT EXISTS ix_cash_predictions ON cash_predictions(draft_group_id, cash_id);
"""


# The scorecard (ADR 0033), the same tables in both databases; written by fp.scorecard. Each measure of a slate is
# one ratio num / den over n results; slates are added up when the page is read. kind: 'day' = a game day,
# in its sport's database; 'contest' = an uploaded contest, both sports in fp.db.
SCORECARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS scorecard_slates (
    sport        TEXT NOT NULL,
    kind         TEXT NOT NULL,
    slate        TEXT NOT NULL,
    played       TEXT NOT NULL,             -- date, for the order
    scored_at    TEXT NOT NULL,
    counted      INTEGER NOT NULL,          -- 0 = kept but left out of every number
    info         TEXT NOT NULL,             -- JSON: what it was scored from
    PRIMARY KEY (sport, kind, slate)
);
CREATE TABLE IF NOT EXISTS scorecard_rows (
    sport        TEXT NOT NULL,
    kind         TEXT NOT NULL,
    slate        TEXT NOT NULL,
    measure      TEXT NOT NULL,             -- fp.scorecard.GOALS
    num          REAL NOT NULL,
    den          REAL NOT NULL,
    n            INTEGER NOT NULL,
    PRIMARY KEY (sport, kind, slate, measure)
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = Path(path or DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA + OWNERSHIP_SCHEMA + CASH_SCHEMA + SCORECARD_SCHEMA)
    _migrate(con)
    return con


# Columns added after v1. connect() adds any that an older database is missing. REAL unless a type is given.
_ADDED_COLUMNS = {
    "player_week_stats": [
        "fg_att", "fg_made", "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "fg_missed",
        "xp_att", "xp_made", "xp_missed", "tackles_solo", "tackle_assists", "tackles",
        "defense_snaps", "defense_pct", "def_sacks",
    ],
    "team_week_stats": ["fg_att", "fg_made", "xp_att", "xp_made", "def_tackles"],
    "fp_projections": ["frozen_run_id", "no_props INTEGER"],
    "injuries": ["news_updated"],
    "ownership_runs": ["contest TEXT NOT NULL DEFAULT 'double_up'"],
    "cash_predictions": ["plan TEXT"],
    "leagues": ["matchups TEXT"],
    "league_players": ["points REAL"],
    "league_lineups": ["matchup TEXT"],
}


def _migrate(con: sqlite3.Connection) -> None:
    for table, cols in _ADDED_COLUMNS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for c in cols:
            if have and c.split()[0] not in have:      # none = this connection was set up without that table
                con.execute(f"ALTER TABLE {table} ADD COLUMN {c if ' ' in c else c + ' REAL'}")
    con.commit()
    migrate_ownership_lineups(con)


def latest_run_id(con: sqlite3.Connection, season: int, week: int) -> int | None:
    r = con.execute(
        "SELECT MAX(run_id) FROM projection_runs WHERE season=? AND week=?", (season, week)
    ).fetchone()
    return r[0] if r else None
