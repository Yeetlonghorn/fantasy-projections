# Backlog

The Owner approves everything that moves into "Thursday" or "Later". Order within a section is the Owner's call.

## Built
- NFL market-based projections: std, half-PPR, PPR, DraftKings; floor/median/ceiling; market share.
- Kickers; IDP LB and DB (tackles only, 1 pt solo or assisted).
- Freeze at kickoff; game-window filter (TNF & later, 12:00 & later, 3:00 & later…).
- Refresh button with last-updated time and % complete; auto-refresh every 30 min.
- DK optimizer: locks/excludes, per-player and global exposure, min unique, optional stacks/bring-back/salary floor, randomness, many lineups, CSV export.
- Slate selector incl. Primetime (SNF–MNF); Import DK salaries (CSV) when DraftKings blocks downloads.
- Lineup exposure sum vs set average, with sort.
- Runs on the Owner's PC/Mac, reachable via Tailscale.

## Thursday build (approved 2026-12-08)
- Product: save all settings in the browser, plus "Reset to original".
- League: ESPN + Sleeper sync; start/sit, waivers, trades, matchup win probability; optional password lock.
- DFS: field-simulation ownership; cash and GPP win rate and EV of lineups.
- NBA (DK Classic): data, projections, optimizer, late swap, backtest. Design and build order: `docs/nba-plan.md`. Tickets #2-#14 are BUILT ON `wip` (2026-12-10), awaiting Owner release to `main`; the Owner answers the BLOCKED questions (#4-#8, #14) first. Detail: `docs/nba-progress.md`.

## Later (approved)
- Season-long projections.
- Rest-of-season (ROS) projections.

## Proposed, awaiting Owner approval
- Ownership-results CSV import and weekly ownership accuracy tracking (needed to calibrate ADR 0011).
- Backtest projections against actual results.
- DL IDP projections (tackle props exist).
- DK Showdown slates.
- Correlation between teammates/opponents in simulations.
- Company status page on the site.
- NBA: import DK entries CSV so late swap exports an upload file and handles many entries.
- NFL: "Download DK CSV" re-runs the optimizer, so with randomness on the file can differ from the cards (fixed on the NBA page only).
- NBA: a Showdown CSV imported by hand gives only "no feasible lineups"; give a clear message.
- NBA: add the missing tests for the #9 review fixes (a permission denial blocked edits to `tests/test_nba_draftkings.py` and `tests/test_api_nba.py`).
- Docs: CLAUDE.md should name `fp/nba_teams.py` `norm_team` for NBA teams and list it among shared contracts (CEO/Owner edit).
- NBA: 'dk' aliases for Alex Sarr / Elijah Harkless.
- NFL: Median column next to Floor/Ceiling.

## Known issues
- RotoWire has no FG-made / XP-made props, so kickers lean on the team-points model.
- The Owner's Mac database lacks pre-kickoff week-13 Sunday data (app wasn't running then).
- `wip` branch can't be deleted (GitHub refuses).
