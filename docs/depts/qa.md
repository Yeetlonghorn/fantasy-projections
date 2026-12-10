# QA team — Director Sentry (Ran by me)
**Mission:** nothing reaches the Owner untested; owns releases to `main`.
**Workers:** Lint (code review), Probe (click-through, screenshots, Python 3.9) — subagents, Haiku.
**Owns:** `tests/test_e2e_*.py`, `docs/QA_REPORT.md`.
**Release checklist:** `python -m pytest -q` on 3.13 and 3.9; screenshot of changed pages; `start.command`/`start.bat` still work; push to `main` only tested code (work in progress goes to the `wip` branch).

## Status
- 102 tests passing on 3.13 and 3.9.
- 2026-12-09: Culture added (docs/COMPANY.md). Directors verify every worker report: diff, claim, skipped, and number check (data/projection work only). Agent files now named after active roster workers (scout, vault, poisson, gauss, euler, rook, pixel, quill, lint, probe), each with the worker culture block.
