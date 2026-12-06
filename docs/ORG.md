# Company structure (Phases 0-2, lean)

| Role | Model | Owns |
|---|---|---|
| CEO / CTO | Opus | Contracts (`fp/db.py`, `fp/markets.py`, `fp/teams.py`, `fp/names.py`), `scripts/run_week.py`, integration, merges |
| Data Engineer (odds) | Sonnet | `fp/ingest/rotowire.py` |
| Feeds & ID Engineer | Sonnet | `fp/ingest/sleeper.py`, `fp/ingest/draftkings.py`, `fp/ingest/espn.py`, `fp/ingest/nflverse.py`, `fp/ids.py` |
| Quant Modeler | Opus | `fp/model/*` |
| Optimizer Engineer | Sonnet | `fp/optimizer/*` |
| App Engineer | Sonnet | `fp/api/*`, `web/*` |
| QA Analyst | Haiku | `tests/test_e2e_*.py`, `docs/QA_REPORT.md` |

Department heads are added once Phase 1 is stable. Backtesting starts after the first slate is played.
