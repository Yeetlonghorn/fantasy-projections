# fantasy-projections

Personal fantasy site for one Owner: market-based NFL projections (NBA next) and a DraftKings optimizer.
Terms: `GLOSSARY.md`. Why things are the way they are: `docs/adr/`.
`GLOSSARY.md` is this repo's `CONTEXT.md` (for the domain-modeling / grill-with-docs skills): update it there, never create a `CONTEXT.md`; ADRs go in `docs/adr/` with the next number. What's built and next: `docs/backlog.md`.
How the agent company works (roles, teams, budget): `docs/COMPANY.md`; your team's playbook and status: `docs/depts/`.

## Run and test
- Serve with live data: `python scripts/run_week.py --serve` (week auto-detected from Sleeper).
- Offline demo data: `python scripts/seed_demo.py`.
- Tests: `python -m pytest -q`, and again on Python 3.9 (`uv venv -p 3.9 <dir>` then install `requirements.txt`). The Owner's Mac runs system Python 3.9.
- UI changes: screenshot the page with Playwright before reporting.

## Always-true rules
- `main` is what the Owner's launchers (`start.command`, `start.bat`) pull on every start: push only tested code there. Unreviewed work goes to the `wip` branch.
- Python 3.9+: `from __future__ import annotations` in every module, `Optional[...]`/`List[...]` in pydantic models, no backslashes inside f-string braces.
- SQL INSERTs name their columns; new columns go in `fp/db.py` `_ADDED_COLUMNS` so old databases migrate.
- Shared contracts (`fp/db.py`, `fp/markets.py`, `fp/teams.py`, `fp/names.py`) change only through the CEO.
- Network fetches: 30s timeout, `User-Agent: Mozilla/5.0`, raw response saved under `data/raw/`. Ingest is idempotent per week.
- Teams through each sport's teams module (NFL `fp.teams.norm_team`, NBA `fp.nba_teams.norm_team`), names through `fp.names.search_name`.
- When a site blocks automated access, respect the block and offer a manual file import instead (ADR 0006).
- API change: bump `fp/pipeline.py` `VERSION` and `PAGE_VERSION` in `web/refresh.js` together; the page warns when the server is older.
- Plain HTML/JS front end, no new frameworks. Keep it simple and working.
- Before finishing: run the tests, update your team file's Status in `docs/depts/`, and report what works, what doesn't, how to run it.

## Agent skills

### Issue tracker

GitHub Issues on this repo, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.
