# Backlog

The Owner approves everything that moves into "Thursday" or "Later". Order within a section is the Owner's call.

## Built
- NFL market-based projections: std, half-PPR, PPR, DraftKings; floor/median/ceiling; market share.
- Kickers; IDP LB and DB (tackles only, 1 pt solo or assisted).
- Freeze at kickoff; game-window filter (TNF & later, 12:00 & later, 3:00 & later…).
- Refresh button with last-updated time and % complete; auto-refresh on game-day schedules (NFL from 6 AM, NBA from noon, or 6 AM when the first tip is before 3 PM, extra just before each game).
- DK optimizer: locks/excludes, per-player and global exposure, min unique, optional stacks/bring-back/salary floor, randomness, many lineups, CSV export.
- Slate selector incl. Primetime (SNF–MNF); Import DK salaries (CSV) when DraftKings blocks downloads.
- Runs on the Owner's PC/Mac, reachable via Tailscale.

## Thursday build (approved 2026-12-08)
- Product: save all settings in the browser, plus "Reset to original".
- League: ESPN sync, league scoring, optimal lineup and matchup win chance (2026-12-25) are built (`docs/status/league.md`). Next: a yards-allowed projection for DSTs (own backtest), scoring the saved lineups, Sleeper sync, waivers, trades; optional password lock.
- DFS: field-simulation ownership; cash and GPP win rate and EV of lineups. Cash % built (2026-12-21, not proven yet; see `docs/status/dfs.md`); Entry plan (how often to play each lineup) built (2026-12-23); GPP ownership shown as a guess (2026-12-23, ADR 0035), to be fitted on uploaded GPP results; "Optimize for: Projection or EV" for double-ups and 50/50s built (2026-12-25, ADR 0049, not proven yet); GPP win rate and EV not started.
- NBA (DK Classic): data, projections, optimizer, late swap, backtest. Design and build order: `docs/nba-plan.md`. Tickets #2-#14 are BUILT ON `wip` (2026-12-10), awaiting Owner release to `main`; the Owner answers the BLOCKED questions (#4-#8, #14) first. Detail: `docs/nba-progress.md`.

## Later (approved)
- NBA locked props and bench match (ADR 0044, live 2026-12-25): after 10 new game days, bring the Owner the Backtest page's comparison with the points fit (variant `props_not_locked`), which decides whether it stays.
- NBA minutes before props (ADR 0045): after 10 scored game days, compare `props_off_early` with `props_off_fill`, and the morning trees with the tip-off trees before lineups are confirmed.
- NBA implied-minutes weights from props (tracking, Owner 2026-12-12): the box-score weights are live (ADR 0018); the props fit (`fp/model/nba_implied_weights.py`, daily in the NBA refresh, Backtest page section) keeps scoring them against the old weights and its own fitted set. Once it has 14 game days, bring its verdict to the Owner, who may switch to the props-fitted weights.
- NFL whole games (ADR 0048): after 8 to 10 scored weeks, compare the scorecard's ranges and stack games with the old simulation.
- Season-long projections.
- Rest-of-season (ROS) projections.

## Proposed, awaiting Owner approval
- NBA on/off court minutes in the fill (ADR 0031): stints from ESPN play-by-play; small proven gain (-0.04 min MAE), needs a new table and backfill.
- Backtest projections against actual results.
- DL IDP projections (tackle props exist).
- DK Showdown slates.
- Project status page on the site.
- NBA: import DK entries CSV so late swap exports an upload file and handles many entries.
- NBA: a Showdown CSV imported by hand gives only "no feasible lineups"; give a clear message.
- NFL: Median column next to Floor/Ceiling.

## Known issues
- RotoWire has no FG-made / XP-made props, so kickers lean on the team-points model.
- The Owner's Mac database lacks pre-kickoff week-13 Sunday data (app wasn't running then).
- `wip` branch can't be deleted (GitHub refuses).
