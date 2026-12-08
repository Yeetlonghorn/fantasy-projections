# fantasy-projections

Personal NFL fantasy projections site. Market-based: betting odds are the foundation, a usage model fills gaps.
Stack: Python 3.13, SQLite (`fp/db.py`), FastAPI + plain HTML/JS (`web/`), SciPy `milp` (HiGHS) for optimization.

## Company rules (all agents)
- `fp/db.py`, `fp/markets.py`, `fp/teams.py`, `fp/names.py` are shared contracts. Do not change them; ask the CEO.
- Read `docs/COMPANY.md` and your team file in `docs/depts/`. Only edit the files your team owns. Add tests under `tests/` named after your module.
- Every network fetch: timeout 30s, `User-Agent: Mozilla/5.0`, save raw responses under `data/raw/` for debugging.
- Ingest functions are idempotent: re-running for the same week replaces that week's rows, never duplicates.
- Team abbreviations go through `fp.teams.norm_team`; names through `fp.names.search_name`.
- Keep it simple and working. No new frameworks. Finish with a short report: what works, what doesn't, how to run it.
- Before finishing, update the Status section of your team file in `docs/depts/`.
- Run `python -m pytest -q` before reporting.
- SQL INSERTs must name their columns (`INSERT INTO t (a,b) VALUES (?,?)`), so adding a column never breaks them.
- Code must run on Python 3.9+ (Mac system Python): keep `from __future__ import annotations`, use `Optional[...]` in pydantic models, no backslashes inside f-string braces.

## Run the week
`python scripts/run_week.py --season 2026 --week 13` (ingest -> project -> serve).
