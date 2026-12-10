# Data team — Director Rhea (Ran by me)
**Mission:** find any data other teams need; keep permanent history (pre-kickoff projections, DK salaries, actual ownership, contest results, box scores).
**Workers:** Scout (NFL feeds), Swish (NBA feeds), Vault (history + imports) — subagents, Sonnet.
**Owns:** `fp/ingest/*`, `fp/ids.py`, `data/raw/` layout. Schema changes go through the CEO (`fp/db.py`).
**Rules:** 30s timeout, `User-Agent: Mozilla/5.0`, save raw responses under `data/raw/`; ingest is idempotent; never bypass a block, login or paywall — offer a manual import instead; started games keep their props/lines (freeze rule).

## Status
- NFL: RotoWire props + game lines/team totals, Sleeper players/injuries/state, ESPN schedule, nflverse history all working.
- DraftKings lobby returns 403 on the Owner's network; `import_salary_csv` handles DK-exported CSVs.
- NBA database shell (#2): `fp/nba_db.py` (shared contract, CEO-owned) creates `data/nba.db` (env `FP_NBA_DB`) with players, player_aliases, games (game_day, tip_utc), projection_runs (game_day), stat_projections, fp_projections (+minutes). Feed tables (props, odds, lineups, box scores, DK salaries) are added by the tickets that ingest them, through the CEO. `game_id` = `{game_day}_{AWAY}_{HOME}`.
- NBA ingest #3: `fp/ingest/nba_sleeper.py` (Sleeper NBA players, released players keep id and lose team) and `fp/ingest/nba_espn.py` (ESPN scoreboard one ET day per request, `fetch_schedule` window skips settled past days); tests in `tests/test_nba_feeds.py`.
- NBA teams: `fp/nba_teams.py` `norm_team` (shared contract; canonical NBA.com/Sleeper abbreviations GSW NOP SAS NYK UTA WAS PHX; maps ESPN GS/NO/SA/NY/UTAH/WSH, DK PHO). Sleeper NBA `espn_id` is null for every player, so ESPN box scores (#5) need name+team matching.
- NBA box scores #5: `fp/ingest/nba_espn.py` `parse_box_score`/`fetch_box_score(s)` (ESPN summary, raw gz cache `data/raw/nba_espn_box/{espn_id}.json.gz`), `box_scores` (per player-game, DNPs included) + `team_box_scores` (team totals, minutes 240+25/OT); `match_espn_players` maps ESPN ids by alias, then name+team, then unique name. Daily refresh step fetches final games of the last 14 days. Backfill `python -m fp.ingest.nba_backfill` (current season + 3 previous, paced 1s, cached under `data/raw/nba_espn_scoreboard/*.json.gz`, rerun to resume; 403 stops it). `games.season`/`season_type` (1 pre, 2 regular, 3 playoffs, 5 play-in); preseason box scores are not stored.
- NBA RotoWire #4: `fp/ingest/nba_rotowire.py` (props for 12 markets incl. combos, game lines, team totals; `fetch`/`import_files`, CLI `python -m fp.ingest.nba_rotowire [--props FILE --games FILE]`; raw gz `data/raw/rotowire_nba/`; 403/429 stops and points to the file import). Per-game keep rule: tipped games keep their rows, untipped are replaced. Players matched by alias 'rotowire', then name+team, then unique name; `unmatched()` lists the rest. Tests `tests/test_nba_rotowire.py` (13, fixtures only; live fetch not run).
- Next: NBA lineups/injuries, DK NBA salaries.
- Not built: NBA props/odds, lineups, DK NBA salaries, ownership/contest-results import, history tables for ownership.
