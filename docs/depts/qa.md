# QA team — Director Sentry (Ran by me)
**Mission:** nothing reaches the Owner untested; owns releases to `main`.
**Workers:** Lint (code review), Probe (click-through, screenshots, Python 3.9) — subagents, Haiku.
**Owns:** `tests/test_e2e_*.py`, `docs/QA_REPORT.md`.
**Release checklist:** `python -m pytest -q` on 3.13 and 3.9; screenshot of changed pages; `start.command`/`start.bat` still work; push to `main` only tested code (work in progress goes to the `wip` branch).

## Status
- 102 tests passing on 3.13 and 3.9.
