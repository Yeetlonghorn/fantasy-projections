# NBA build progress (overnight run, 2026-12-10)

Coordinator: Atlas (CEO). One fresh ticket lead (Opus director) per ticket, one at a time.
Spec: issue #1. Design: `docs/nba-plan.md`. Branch: `wip` (never pushed to `main` in this run).

## Current state
#2 (shell) done on `wip` (e3c7f62): NFL | NBA toggle, `data/nba.db` via `fp/nba_db.py`, per-sport lock and status, API v4. 111 tests pass on Python 3.11, 3.13 and 3.9. Nothing pushed to `main`.
The old `wip` snapshot (8bad71c) is kept on branch `wip-backup-8bad71c`.

## Order
#2 shell → #3 game days → #5 box scores + rates (+ backfill) → #4 market-only projections → #9 DK salaries/slates → #6 implied minutes + 240 fill → #7 who's OUT → #8 simulation/Floor/Median/Ceiling/freeze → #10 refresh schedule → #11 optimizer → #13 daily backtest → #14 re-runs/tuning → #12 late swap.

## Tickets
| Ticket | Status | Commit | Issue closed |
|---|---|---|---|
| #2 Sport-aware shell | done | e3c7f62 | yes |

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
- #2 NBA teams/markets/scoring modules not created yet (not needed by the shell): #3 adds the NBA teams module, #4/#8 markets and DK NBA scoring.

## Next action
Start the ticket lead for #3 (game days). Known cosmetic leftover: on the NFL optimizer at 1300px the "Import DK salaries (CSV)" button wraps to a second header row. Pre-existing (not new): no `tzdata` in requirements.txt, so ZoneInfo can fail on Windows without it (NFL code already depends on it).
