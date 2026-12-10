# NBA build progress (overnight run, 2026-12-10)

Coordinator: Atlas (CEO). One fresh ticket lead (Opus director) per ticket, one at a time.
Spec: issue #1. Design: `docs/nba-plan.md`. Branch: `wip` (never pushed to `main` in this run).

## Current state
#9 (DK NBA salaries and slates) done on `wip` (see table): each NBA Refresh downloads every DK NBA Classic slate of the game day (lobby `sport=NBA`, ContestTypeId 70; raw under `data/raw/dk_nba/`), stores salaries + DK roster positions per slate (`dk_slates`, `dk_salaries`), matches names to Sleeper ids. The NBA page has a Slate selector (plus "All games"), Salary and Value columns, and an Import DK salaries (CSV) button; a 403/429 is shown in plain words with the import as the way out (ADR 0006). API v8. 217 tests pass on Python 3.11, 3.13 and 3.9. Nothing pushed to `main`.
The old `wip` snapshot (8bad71c) is kept on branch `wip-backup-8bad71c`.

## Order
#2 shell → #3 game days → #5 box scores + rates (+ backfill) → #4 market-only projections → #9 DK salaries/slates → #6 implied minutes + 240 fill → #7 who's OUT → #8 simulation/Floor/Median/Ceiling/freeze → #10 refresh schedule → #11 optimizer → #13 daily backtest → #14 re-runs/tuning → #12 late swap.

## Tickets
| Ticket | Status | Commit | Issue closed |
|---|---|---|---|
| #2 Sport-aware shell | done | e3c7f62 | yes |
| #3 Game days | done | 39d557d | yes |
| #5 Box scores + rates (+ backfill) | done | c12b69d | yes |
| #4 Market-only projections | done | a373142 | yes |
| #9 DK salaries and slates | done | (see git log: "NBA #9") | see issue |

## BLOCKED questions
- #4 (issue comment): (1) stats with no prop filled with per-minute rate x recent minutes until #6; (2) DK points mean without DD/TD bonus until #8; (3) prop distributions (NB sizes pts 20, reb 25, ast 20, 3PM 40, combos 22-25; Poisson STL/BLK/TOV); (4) team points sd 12 / margin sd 12; (5) RotoWire has no Circa NBA props (Circa weighs 3x only on game lines). All built with these provisional values.
- #5 (issue comment): default season weights [1, .5, .25, .125]; recent minutes = last 5 games played; backfill scope = this season + 2023-24..2025-26; shrink small samples toward position average? All built with the provisional values (settings or one-line changes).

## Backfill
Started 2026-12-10 (restarted once on reviewed code; resumed cleanly). PID in `data/nba_backfill.pid` (97515 at start), log `data/nba_backfill.log` (one line per day: "DAY: N games, M box scores new, total T"). About 1,100 scoreboard days + ~5,000 games at 1 request/s: roughly 2.5-3 hours. Progress: `tail -1 data/nba_backfill.log`. Done when the log ends with "done: N box scores new".
Resume (safe to rerun any time; cached raw files and stored games are skipped):
`cd ~/Code/fantasy-projections && nohup .venv/bin/python -u -m fp.ingest.nba_backfill --seasons 3 --pace 1.0 >> data/nba_backfill.log 2>&1 < /dev/null & echo $! > data/nba_backfill.pid`
Stop: `kill $(cat data/nba_backfill.pid)`. HTTP 403 stops it with "STOPPED" (ADR 0006). Raw: `data/raw/nba_espn_box/*.json.gz`, `data/raw/nba_espn_scoreboard/*.json.gz` (~250 MB total expected).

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

- #5 Schema (shared contract): `box_scores` (game_id, espn_player_id PK; player_id NULL until matched; played=0 for DNPs with NULL stats), `team_box_scores` (sum of players; minutes 240+25/OT; a row = game stored), `settings` (key -> JSON), `games.season` (ESPN year = season end year, 2027 = 2026-27) and `games.season_type` (1 pre, 2 regular, 3 playoffs, 5 play-in). `nba_db.STATS` = pts reb ast fg3m stl blk tov (use these keys for props in #4). `nba_db.season_of(day)`, `get_settings`/`save_settings`, `DEFAULT_SETTINGS`.
- #5 Matching: ESPN player -> Sleeper id by alias (source 'espn'), then search_name+team, then unique search_name. Only rostered Sleeper players are in `players`, so out-of-league history (e.g. ~34% of 2023-24 rows) stays unmatched; it does not feed rates or position averages. Each refresh re-runs matching.
- #5 Rates (`fp/model/nba_rates.py`): only games strictly before the game day (backtest-safe), season types 2/3/5, minutes-weighted with season weights by `games.season`; no history -> primary-position pooled rate (`rate_source` 'position'), else league pool ('league'). No shrinkage (asked the Owner). Recent minutes = mean of last N games played, any season.
- #5 `default_game_day` ignores unsettled games more than 7 days before the newest final game (old backfilled 'suspended' games). `/api/nba/game_days` lists only the default day's season. Daily box step first refetches scoreboards of days whose games have NULL season_type (games stored before #5).
- #5 Season weights/recent games are settings via `GET/PUT /api/nba/settings` only; no settings UI yet.
- #5 Quill not used: the two empty-state messages were written by the ticket lead and built by Pixel.

- #4 Shared contracts: `fp/nba_markets.py` (MARKETS = STATS + combos pts_reb_ast/pts_reb/pts_ast/reb_ast/stl_blk; DK_SCORING; `dk_points` linear; `dk_bonus` DD +1.5, TD +3 on top = 4.5) and NBA `props`, `game_lines`, `team_totals` tables in `fp/nba_db.py` (keyed by game_day/game_id). stat_projections.source = 'market' | 'fill'; combos are check rows (not summed).
- #4 RotoWire NBA (`fp/ingest/nba_rotowire.py`): props page + games-by-market JSON serve only the current slate (no date param); gameDate is ET. Props carry all books per row (`{book}_{mkt}`); Circa has NBA game lines but no props/team totals. Keep rule: untipped games' rows are replaced on re-ingest; tipped games keep their last pre-tip rows forever (and a first fetch after tip stores nothing for that game). A page whose JSON tables don't all decode raises and stores nothing. Matching: alias 'rotowire' by RotoWire playerID, then search_name+team, then unique name; 9,817/9,817 real rows matched on 2026-12-10. Blocks (403/429) raise once and point to `python -m fp.ingest.nba_rotowire --props FILE --games FILE` (ADR 0006).
- #4 Math: `fp/model/nba_props.py` (push-excluded NB/Poisson solve, reuses `props.consensus_from_rows(markets=, solve=)`; pts 24.5 at -110/-110 -> 25.08), `fp/model/nba_team.py` (implied points: de-vigged team total, else total/2 -/+ spread/2, per team). `fp/model/nba_project.py` `build_market_run` = the run; pipeline steps 'rotowire nba odds' and 'nba projections' in `run_nba` (returns run_id; logs when RotoWire's slate is another day).
- #4 Known gaps: the backfill had reached only Nov 2023 when #4 was built and current-season box scores were missing in the live db, so fills (STL/BLK/TOV for most players) and Minutes came from thin, old history (e.g. SGA 2.9 STL fill from 21 games in 2023-24). Players with props but no history show only market stats ('–' for the rest, Market share 100%, DK points understated). No turnover props were posted when fixtures were saved (fixture rows hand-made). No freeze yet (#8), but runs for tipped games are rebuilt from kept pre-tip props and pre-day rates, so they don't move.

- #9 Shared contracts: NBA `dk_slates` (draft_group_id PK, game_day, label, source 'lobby'|'import', games, start_utc) and `dk_salaries` (draft_group_id, dk_player_id = DK draftable id per slate, player_id, position = DK listed 'PG/SG', roster_positions = slots 'PG/SG/G/UTIL', salary, team, opp, game_id, game_day, tip_utc, dk_avg_pts, dk_status) in `fp/nba_db.py`. API v8.
- #9 DK NBA (`fp/ingest/nba_draftkings.py`): lobby `getcontests?sport=NBA`, Classic = ContestTypeId 70 (Showdown 81, Tiers 73, Snake 188 etc. ignored); slates of the game day by `StartDateEst` date; label = DK's suffix ('Main' when none; 'Turbo', 'Night', ...; two Turbo slates can share a label, the selector adds games + first tip). DK served the Owner's network on 2026-12-10 (4 slates: Main 8 games/281, Turbo 2/70, Turbo 2/70, Night 4/141; 558/562 matched).
- #9 Keep rule: once a slate's first game has tipped its rows are never replaced or deleted, and Refresh no longer downloads it; a first fetch after lock is still stored (DK salaries of a draft group don't change after lock). Before lock a re-fetch replaces the slate.
- #9 Import: `import_salary_csv` (plain or lineup-template layout, via NFL `_parse_export`); same player-id set as a stored slate -> reuses that draft group (no duplicate of a fetched slate); else synthetic negative id (ADR 0006). Endpoint `POST /api/nba/slates/import`; button on the NBA Rankings page (no NBA optimizer yet). CLI `python -m fp.ingest.nba_draftkings [--game-day D] [--import FILE --label L]`.
- #9 Blocks: HTTP 403 or 429 raises `DraftKingsBlocked` (no retry); the pipeline puts the plain message in `last_error` and `status('nba')['dk_blocked']`, which `/api/nba/slates` returns as `blocked` and the page shows when there are no slates.
- #9 Matching: alias ('dk', 'search_name|TEAM') for manual fixes, then name+team, then unique name; no aliases are written. Unmatched on 2026-12-10: Alexandre Sarr (Sleeper: Alex Sarr), EJ Harkless (Sleeper: Elijah Harkless), Blake Wesley and Reece Beekman (not on Sleeper rosters). A ('dk', ...) alias row fixes the first two.
- #9 Value = DK points mean / (salary / 1000), computed in the page (as the NFL optimizer does); "All games" shows no salaries (pick a slate).

- #9 Review fixes (fetch skips a non-CSV body; matching runs even when a block stops the fetch midway; an imported slate is replaced by the identical lobby slate before lock (kept after); imports without Game Info dates are rejected; a DK block alone no longer marks the refresh failed (last_ok advances, message stays in last_error); unknown team abbreviations no longer give 'None' in game_id; import endpoint off the event loop with a plain 503 when the db is busy; page handles salary-load errors and imports for days outside the list) were checked by scratch scripts, NOT by new tests: the permission system denied the worker's edit of the test files. Owner/Atlas: approve adding those tests.

## Next action
Start the ticket lead for #6 (implied minutes + 240 fill; Euler reviews the weighting before it ships). Check the backfill (`tail -1 data/nba_backfill.log`; at #9's end it was at 2024-03-19, still running, PID in data/nba_backfill.pid); if it stopped, run the resume command above. After it finishes, run one NBA Refresh so current-season box scores load. The live data/nba.db has today's 4 DK slates but no props/projection run for 2026-12-10 yet (RotoWire had not posted that slate when #9 ran), so Value shows only after a Refresh with props. Open: add the 'dk' aliases for Alex Sarr / Elijah Harkless if the Owner wants them; #11 optimizer reads `dk_salaries.roster_positions` for eligibility. Owner answers to the #4 and #5 BLOCKED questions may change provisional values.
