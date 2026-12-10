# NBA build progress (overnight run, 2026-12-10)

Coordinator: Atlas (CEO). One fresh ticket lead (Opus director) per ticket, one at a time.
Spec: issue #1. Design: `docs/nba-plan.md`. Branch: `wip` (never pushed to `main` in this run).

## Current state
Started. `wip` recreated from `main` at 9b2c7a7. The old `wip` snapshot (8bad71c, salary CSV upload UI in progress) is kept on branch `wip-backup-8bad71c`.

## Order
#2 shell → #3 game days → #5 box scores + rates (+ backfill) → #4 market-only projections → #9 DK salaries/slates → #6 implied minutes + 240 fill → #7 who's OUT → #8 simulation/Floor/Median/Ceiling/freeze → #10 refresh schedule → #11 optimizer → #13 daily backtest → #14 re-runs/tuning → #12 late swap.

## Tickets
| Ticket | Status | Commit | Issue closed |
|---|---|---|---|

## BLOCKED questions
(none yet)

## Backfill
Not started (begins in #5). Record PID, log path and resume command here.

## Decisions and why

## Next action
Start the ticket lead for #2.
