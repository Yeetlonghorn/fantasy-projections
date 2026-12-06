# fantasy-projections

Personal NFL fantasy projections site. Market-based: betting odds are the foundation, a usage model fills gaps.
Stack: Python 3.13, SQLite (`fp/db.py`), FastAPI + plain HTML/JS (`web/`), SciPy `milp` (HiGHS) for optimization.

## Company rules (all agents)
- `fp/db.py`, `fp/markets.py`, `fp/teams.py`, `fp/names.py` are shared contracts. Do not change them; ask the CEO.
- Only edit the files your role owns (see `docs/ORG.md`). Add tests under `tests/` named after your module.
- Every network fetch: timeout 30s, `User-Agent: Mozilla/5.0`, save raw responses under `data/raw/` for debugging.
- Ingest functions are idempotent: re-running for the same week replaces that week's rows, never duplicates.
- Team abbreviations go through `fp.teams.norm_team`; names through `fp.names.search_name`.
- Keep it simple and working. No new frameworks. Finish with a short report: what works, what doesn't, how to run it.
- Run `python -m pytest -q` before reporting.

## Run the week
`python scripts/run_week.py --season 2026 --week 13` (ingest -> project -> serve).
