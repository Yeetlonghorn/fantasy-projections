# Data team — Director Rhea (Ran by me)
**Mission:** find any data other teams need; keep permanent history (pre-kickoff projections, DK salaries, actual ownership, contest results, box scores).
**Workers:** Scout (NFL feeds), Swish (NBA feeds), Vault (history + imports) — subagents, Sonnet.
**Owns:** `fp/ingest/*`, `fp/ids.py`, `data/raw/` layout. Schema changes go through the CEO (`fp/db.py`).
**Rules:** 30s timeout, `User-Agent: Mozilla/5.0`, save raw responses under `data/raw/`; ingest is idempotent; never bypass a block, login or paywall — offer a manual import instead; started games keep their props/lines (freeze rule).

## Status
- NFL: RotoWire props + game lines/team totals, Sleeper players/injuries/state, ESPN schedule, nflverse history all working.
- DraftKings lobby returns 403 on the Owner's network; `import_salary_csv` handles DK-exported CSVs.
- Next: NBA phase 1 per `docs/nba-plan.md` (separate `data/nba.db`, keep every pre-tip snapshot).
- Not built: NBA feeds, ownership/contest-results import, history tables for ownership.
