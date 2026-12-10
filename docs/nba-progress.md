# NBA build progress (overnight run, 2026-12-10)

Coordinator: Atlas (CEO). One fresh ticket lead (Opus director) per ticket, one at a time.
Spec: issue #1. Design: `docs/nba-plan.md`. Branch: `wip` (never pushed to `main` in this run).

## Current state
#3 (game days) done on `wip` (see table): NBA Refresh loads Sleeper NBA players (527 rostered) and the ESPN schedule (2 days back, 6 ahead, plus any older day with unsettled games); the NBA page shows a game-day picker with game counts and the day's games with tip times and status. API v5. 129 tests pass on Python 3.11, 3.13 and 3.9. Nothing pushed to `main`.
The old `wip` snapshot (8bad71c) is kept on branch `wip-backup-8bad71c`.

## Order
#2 shell → #3 game days → #5 box scores + rates (+ backfill) → #4 market-only projections → #9 DK salaries/slates → #6 implied minutes + 240 fill → #7 who's OUT → #8 simulation/Floor/Median/Ceiling/freeze → #10 refresh schedule → #11 optimizer → #13 daily backtest → #14 re-runs/tuning → #12 late swap.

## Tickets
| Ticket | Status | Commit | Issue closed |
|---|---|---|---|
| #2 Sport-aware shell | done | e3c7f62 | yes |
| #3 Game days | done | 39d557d | yes |

## BLOCKED questions
(none yet)

## Backfill
Not started (begins in #5). Record PID, log path and resume command here.

## Decisions and why
- #2 NBA schema starts small (players, player_aliases, games, projection_runs, stat_projections, fp_projections with `minutes`). Feed tables are added by the ticket that ingests them, in `fp/nba_db.py` (shared contract; ticket lead wears the CEO hat). `_ADDED_COLUMNS` there takes `(column, SQL type)` pairs.
- #2 NBA ids: `game_day` = ET 'YYYY-MM-DD'; `game_id` = `{game_day}_{AWAY}_{HOME}`; `games.tip_utc` (not kickoff_utc).
- #2 NBA endpoints are twins under `/api/nba/*` (ADR 0014 allows twins); `/api/status` and `/api/refresh` take `?sport=nfl|nba` (default nfl). `pipeline.lock(sport)` / `pipeline.status(sport)`; `pipeline.STATUS` and `_lock` stay as the NFL ones.
- #2 `pipeline.run_nba` is a shell: opens the NBA db and sets status; default game day is today (ET) until #3 adds the schedule. #3 should add its steps there (and a progress plan like NFL's `_WEIGHTS`).
- #2 `/api/nba/game_days` marks `default` = earliest game day with a game whose status is not 'final' (nba-plan rule); the page selects it. #3 must write `games.status` = 'final' for finished games or the default sticks on an old day.
- #2 `nba_db.connect()` runs schema/WAL setup once per file per process under a lock (concurrent first opens raised "database is locked"). A second *process* (e.g. the #5 backfill) opening a brand-new file at the same moment could still race; create the db before starting it.
- #2 NBA auto-refresh is off (`refresh_minutes` = 0 for NBA; `run_week.py --sport nba --serve` sets FP_REFRESH_MIN=0). Schedule comes in #10.
- #2 NBA markets/scoring modules not created yet: #4/#8 add markets and DK NBA scoring.
- #3 NBA teams: `fp/nba_teams.py` `norm_team` (shared contract). Canonical = NBA.com/Sleeper abbreviations (GSW NOP SAS NYK UTA WAS PHX BKN CHA); aliases for ESPN (GS NO SA NY UTAH WSH) and DK (PHO). CLAUDE.md still says "Teams through `fp.teams.norm_team`"; for NBA it is `fp.nba_teams.norm_team` (Atlas: consider adding that line and the module to the shared-contract list in CLAUDE.md; I did not edit CLAUDE.md).
- #3 Sources: `fp/ingest/nba_sleeper.py` (players with a team only; released players keep their id and lose their team; a payload under half the rostered count skips un-rostering, an empty one raises) and `fp/ingest/nba_espn.py` (scoreboard one ET day per request; `dates=` ranges return HTTP 400). Raw: `data/raw/nba_sleeper_players.json`, `data/raw/nba_espn_scoreboard_YYYYMMDD.json`.
- #3 Sleeper NBA `espn_id` is null for every player: #5 box scores must match ESPN players by name+team (player_aliases), not by id.
- #3 `game_day` = ET date of the tip (a 10:30pm ET tip at 03:30Z stays on its day); `tip_utc` = 'YYYY-MM-DDTHH:MM:SSZ'. games.status: scheduled / in_progress / suspended / final / postponed / canceled. `nba_db.default_game_day(con)` = earliest game day with a game not final/postponed/canceled (status-based, not clock-based, so late West Coast games don't flip it); API and pipeline both use it.
- #3 `players.position` = Sleeper fantasy_positions in PG/SG/SF/PF/C order joined by '/' (e.g. 'SG/SF/PF'). DK positions will come from DK salaries (#9).
- #3 `/api/status?sport=nba` falls back to the last players load time when there is no NBA projection run yet.
- #3 Added `tzdata` to requirements.txt (zoneinfo needs it on Windows; NBA game days depend on ET).
- #3 Not covered by a live fixture: in-progress, suspended and postponed games (no such games existed when fixtures were saved); covered by edited copies in tests only.

## Next action
Start the ticket lead for #5 (box scores + rates + 3-season backfill). Create/open `data/nba.db` before starting the backfill process. Known cosmetic leftover: on the NFL optimizer at 1300px the "Import DK salaries (CSV)" button wraps to a second header row.
