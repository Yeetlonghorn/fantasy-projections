# Projections team — Director Euler (Ran by me; Opus subagent for big calls)
**Mission:** the best market-based NFL and NBA projections possible. Odds are the foundation; models fill gaps.
**Workers:** Poisson (odds math), Gauss (NFL incl. K/IDP/season-long/ROS), Dime (NBA) — Sonnet; Bayes (backtesting/calibration) — Opus, rare.
**Owns:** `fp/model/*`.
**Rules:** de-vig every price; weight sharp books; report market_share per player; p10 <= mean <= p90; freeze rule; any method change needs Owner approval and a backtest.

## Status
- NFL weekly: props -> means (Poisson/NB/gamma), team totals, usage fill, reconcile_passing (50/50), DST, K (kicking_pts + team model), IDP tackles (LB/DB). Monte Carlo bands.
- NBA rates #5: `fp/model/nba_rates.py` `player_rates` (season-weighted per-minute rates from box scores strictly before the game day; no history -> primary-position pooled rate, labeled `position`) and `recent_minutes` (last N games played). Season weights and N are NBA settings (`/api/nba/settings`), provisional defaults [1, .5, .25, .125] and 5 pending the Owner (#5 BLOCKED comment). No shrinkage for small samples.
- NBA market-only #4: `fp/model/nba_project.py` `build_market_run(con, game_day)` writes a run from prop consensus (source 'market'); un-propped stats = per-minute rate x recent minutes (source 'fill', provisional until #6); DK points without DD/TD bonus; combo-only players skipped.
- Next: NBA phase 2 per `docs/nba-plan.md` (implied minutes, 240 fill, minutes-first sim).
- Not built: NBA projections (props, implied minutes, simulation), backtesting vs results, DL IDP, season-long/ROS.
