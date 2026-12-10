# Data team — Director Rhea (Ran by me)
**Mission:** find any data other teams need; keep permanent history (pre-kickoff projections, DK salaries, actual ownership, contest results, box scores).
**Workers:** Scout (NFL feeds), Swish (NBA feeds), Vault (history + imports) — subagents, Sonnet.
**Owns:** `fp/ingest/*`, `fp/ids.py`, `data/raw/` layout. Schema changes go through the CEO (`fp/db.py`).
**Rules:** 30s timeout, `User-Agent: Mozilla/5.0`, save raw responses under `data/raw/`; ingest is idempotent; never bypass a block, login or paywall — offer a manual import instead; started games keep their props/lines (freeze rule).

## Status
- NFL: RotoWire props + game lines/team totals, Sleeper players/injuries/state, ESPN schedule, nflverse history all working.
- DraftKings lobby returns 403 on the Owner's network; `import_salary_csv` handles DK-exported CSVs.
- NBA database shell (#2): `fp/nba_db.py` (shared contract, CEO-owned) creates `data/nba.db` (env `FP_NBA_DB`) with players, player_aliases, games (game_day, tip_utc), projection_runs (game_day), stat_projections, fp_projections (+minutes). Feed tables (props, odds, lineups, box scores, DK salaries) are added by the tickets that ingest them, through the CEO. `game_id` = `{game_day}_{AWAY}_{HOME}`.
- Next: NBA phase 1 per `docs/nba-plan.md` (#3 game days + NBA teams module, keep every pre-tip snapshot).
- Not built: NBA feeds, ownership/contest-results import, history tables for ownership.
