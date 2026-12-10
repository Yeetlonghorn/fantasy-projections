# Projections team — Director Euler (Ran by me; Opus subagent for big calls)
**Mission:** the best market-based NFL and NBA projections possible. Odds are the foundation; models fill gaps.
**Workers:** Poisson (odds math), Gauss (NFL incl. K/IDP/season-long/ROS), Dime (NBA) — Sonnet; Bayes (backtesting/calibration) — Opus, rare.
**Owns:** `fp/model/*`.
**Rules:** de-vig every price; weight sharp books; report market_share per player; p10 <= mean <= p90; freeze rule; any method change needs Owner approval and a backtest.

## Status
- NFL weekly: props -> means (Poisson/NB/gamma), team totals, usage fill, reconcile_passing (50/50), DST, K (kicking_pts + team model), IDP tackles (LB/DB). Monte Carlo bands.
- NBA rates #5: `fp/model/nba_rates.py` `player_rates` (season-weighted per-minute rates from box scores strictly before the game day; no history -> primary-position pooled rate, labeled `position`) and `recent_minutes` (last N games played). Season weights and N are NBA settings (`/api/nba/settings`), provisional defaults [1, .5, .25, .125] and 5 pending the Owner (#5 BLOCKED comment). No shrinkage for small samples.
- NBA market-only #4: `fp/model/nba_project.py` `build_market_run(con, game_day)` writes a run from prop consensus (source 'market'); un-propped stats = per-minute rate x projected minutes (source 'fill'; #6); DK points without DD/TD bonus; combo-only players skipped.
- NBA #6 implied minutes + 240 fill: `fp/model/nba_minutes.py` (pure; every constant PROVISIONAL, BLOCKED on the Owner in issue #6) and `nba_project.build_market_run`. Implied minutes = reliability-weighted mean of prop mean / per-minute rate (pts/reb/ast 1, 3PM .5, stl/blk/tov .25, x e/(e+1)); combos a check only (`combo_minutes`). Projected = blend with this season's recent minutes, market weight 0.7 x min(1,W) x H/(H+150). Players without props: team-recent minutes (team's last 5 games this season, DNP = 0) scaled to 241.5 (240 + 6% OT x 25), capped 1.5x/40 min, floor 0.5x; odd scaling flagged per team (`team_minutes`). Fill players' PTS/3PM move halfway to the team's implied points, clip ±15%. Euler reviewed before ship (his MUSTs adopted). No OUT handling until #7.
- Next: #7 who's OUT, #8 minutes-first simulation.
- Not built: NBA OUT handling (#7), simulation/ranges (#8), backtesting vs results, DL IDP, season-long/ROS.
