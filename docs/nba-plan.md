# NBA plan (agreed with the Owner 2026-12-09)

Scope: DraftKings NBA Classic only. Terms: Game day, Implied minutes, Late swap, Swap time (GLOSSARY.md). Storage: ADR 0014; IDs: ADR 0003.

## Decisions
- **Game day** (ET date) replaces week. Default: the next game day with a game not yet final.
- **Sources**: Sleeper NBA players; ESPN schedule + box scores (last 3 seasons, then daily); RotoWire NBA props, odds, lineups; DK salaries fetched, CSV import fallback. stats.nba.com is blocked and Basketball-Reference forbids scraping: not used.
- **History**: keep forever, per game day, the last pre-tip snapshot of props, odds, team totals, lineups/injury status and DK salaries, plus raw responses under `data/raw/`. Nothing pre-tip is deleted, so past game days can be re-run.
- **Who's OUT**: RotoWire lineups page, Sleeper injury status as fallback. Pulled props near tip = warning only.
- **Minutes**: multi-stat implied minutes (pts, reb, ast high weight; threes medium; stl/blk/tov low; combos only as a check), weighted by reliability, blended with recent minutes. Players without props fill the team to 240 (more in OT), scaling capped; flag teams needing extreme scaling.
- **Rates**: per-minute rates from this season plus the last 3 seasons; season weights are settings, tuned by backtest, not fixed.
- **Simulation**: minutes first, then stats given minutes; DK DD/TD bonuses inside DK points and Floor/Median/Ceiling.
- **Freeze** at tip-off (ADR 0005). Auto-refresh hourly from noon on game days (from 6 AM when the first tip is before 3 PM, 2026-12-25) and 15, 10 and 5 min before each tip (2026-12-22); NBA and NFL pipelines have separate locks, status and schedules; Refresh refreshes the sport on screen.
- **Page**: NFL | NBA header toggle (saved in browser). Columns: Player, Team, Opp, Tip time, Status, Minutes (implied minutes in tooltip), PTS, REB, AST, 3PM, STL, BLK, TOV, DK points, Floor, Median, Ceiling, Salary, Value, Market share. No DD%/TD% column.
- **Optimizer**: PG/SG/SF/PF/C/G/F/UTIL, $50k, existing locks/excludes/exposure, plus **exclude team** (all NBA builds). Strategies off by default (ADR 0010).
- **Late swap** (planning tool; since 2026-12-10 part of the optimizer: a Swap time menu replaced the team-exclude bar, players in earlier games are left out unless locked, no separate panel). Original design: one lineup, entered with a manual 8-slot builder. Owner picks a swap time from the day's tip-off times; players from games tipping before it are locked whatever the real clock says (banner if those games have really started already). Manual locks and team excludes apply. Output: "out -> in" list; the Owner swaps on DraftKings by hand.
- **Backtest**: after each game day, score projected vs actual minutes and DK points; re-run past game days under alternative settings (season weights, points-only vs multi-stat implied minutes). Results under ~8-10 game days: not proven yet.

## Build order (each phase to `wip`, to `main` once tested)
1. Data: `data/nba.db` schema, Sleeper, ESPN schedule + 3-season backfill, RotoWire props/odds/lineups, DK salaries.
2. Projections + page: implied minutes, 240 fill, simulation, DK scoring, NBA table, sport toggle.
3. Optimizer: Classic roster, exclude team, CSV export.
4. Late swap.
5. Backtest.
