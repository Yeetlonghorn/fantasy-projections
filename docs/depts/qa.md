# QA team — Director Sentry (Ran by me)
**Mission:** nothing reaches the Owner untested; owns releases to `main`.
**Workers:** Lint (code review), Probe (click-through, screenshots, Python 3.9) — subagents, Haiku.
**Owns:** `tests/test_e2e_*.py`, `docs/QA_REPORT.md`.
**Release checklist:** `python -m pytest -q` on 3.13 and 3.9; screenshot of changed pages; `start.command`/`start.bat` still work; push to `main` only tested code (work in progress goes to the `wip` branch).

## Status
- 102 tests passing on 3.13 and 3.9.
- 2026-12-09: Culture added (docs/COMPANY.md). Directors verify every worker report: diff, claim, skipped, and number check (data/projection work only). Agent files now named after active roster workers (scout, vault, poisson, gauss, euler, rook, pixel, quill, lint, probe), each with the worker culture block.
- 2026-12-11: tests added for the #9 review fixes (non-CSV body skipped, matching after a mid-fetch block, import vs lobby twin before/after lock, imports without dates refused, unknown team letters kept, block alone not a failed refresh, import 503 when the db is busy). `test_default_slate_skips_a_slate_that_has_finished` no longer depends on today's date.
- 2026-12-10 NBA overnight build (#2-#14) on `wip`: 359 tests pass on Python 3.11, 3.13 and 3.9 (last run at #12); every ticket had Lint, /code-review and Probe passes. Not released: `main` is untouched; release needs the Owner's approval of `wip` -> `main` plus the release checklist (start.command/start.bat not re-run for NBA). Gaps: live RotoWire NBA fetch untested; no real scored game day.
