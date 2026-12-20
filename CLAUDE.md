# fantasy-projections

Personal fantasy site for one Owner: market-based NFL projections (NBA next) and a DraftKings optimizer.
Terms: `GLOSSARY.md`. Why things are the way they are: `docs/adr/`.
`GLOSSARY.md` is this repo's `CONTEXT.md` (for the domain-modeling / grill-with-docs skills): update it there, never create a `CONTEXT.md`; ADRs go in `docs/adr/` with the next number. What's built and next: `docs/backlog.md`.
Current status and rules per area (data, projections, DFS, product, league, testing): `docs/status/`.

## What we're building
The most accurate projections we can make, from betting markets and sound statistics, not opinion or narrative.
- **Market first, and say when it isn't.** Every projected number traces to a market price (de-vigged, sharp books weighted) or a labeled statistical fill. Never invent, copy or "estimate" a number to make something run; a missing market shows up as missing.
- **Evidence over opinion.** Method changes are justified with a backtest: numbers, ranges and sample sizes, judged out-of-sample. Predictions are saved before lock and scored after. Fewer than ~8-10 slates = "not proven yet".
- **No bias.** Guard against recency, narratives, contrarian-for-its-own-sake, survivorship and overfitting. Strategies (stacks, fades) stay off by default until a backtest shows they help.
- **Tell the truth about results.** Report what works, what doesn't and what was skipped; never "should work".

## How we work
- The Owner approves new features, new data sources and changes to how projections are calculated. Bug fixes and polish on approved features need no approval.
- Ask, don't guess: if a choice about data, numbers or the projection method would be a guess, stop and ask the Owner. Cosmetic calls (wording, spacing) may be made and flagged.
- Subagents are fine when they help (parallel independent work, a broad search, an independent review or second opinion on a big method call). Give them a brief with exact files and decisions, and check what they report (diff, test output, one spot-checked number when data changed) before trusting it. Skip them for small changes you already have the context for.
- Explain things to the Owner in plain English: short, no jargon.

## Run and test
- Serve with live data: `python scripts/run_week.py --serve` (week auto-detected from Sleeper).
- Offline demo data: `python scripts/seed_demo.py`.
- Tests: `python -m pytest -q`, and again on Python 3.9 (`uv venv -p 3.9 <dir>` then install `requirements.txt`). The Owner's Mac runs system Python 3.9.
- UI changes: screenshot the page with Playwright before reporting.

## Always-true rules
- `main` is what the Owner's launchers (`start.command`, `start.bat`) pull on every start. Never push to it: every change is its own branch and pull request into `main`, with tests (3.9 too) and screenshots for UI; the Owner merging it is the approval (ADR 0027).
- Work in your own git worktree, never in the shared project folder: other sessions may be editing it.
- Python 3.9+: `from __future__ import annotations` in every module, `Optional[...]`/`List[...]` in pydantic models, no backslashes inside f-string braces.
- SQL INSERTs name their columns; new columns go in `fp/db.py` `_ADDED_COLUMNS` so old databases migrate.
- Shared contracts (`fp/db.py`, `fp/nba_db.py`, `fp/markets.py`, `fp/teams.py`, `fp/names.py`) are used everywhere: change them deliberately, keep old databases migrating, and run the full test suite.
- Network fetches: 30s timeout, `User-Agent: Mozilla/5.0`, raw response saved under `data/raw/`. Ingest is idempotent per week.
- Teams through each sport's teams module (NFL `fp.teams.norm_team`, NBA `fp.nba_teams.norm_team`), names through `fp.names.search_name`.
- When a site blocks automated access, respect the block and offer a manual file import instead (ADR 0006).
- API change: bump `fp/pipeline.py` `VERSION` and `PAGE_VERSION` in `web/refresh.js` together; the page warns when the server is older.
- Plain HTML/JS front end, no new frameworks. Keep it simple and working.
- Before finishing: run the tests, update the Status in the matching `docs/status/` file, and report what works, what doesn't, how to run it.

## Agent skills

### Issue tracker

GitHub Issues on this repo, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.
