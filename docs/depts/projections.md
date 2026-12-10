# Projections team — Director Euler (Ran by me; Opus subagent for big calls)
**Mission:** the best market-based NFL and NBA projections possible. Odds are the foundation; models fill gaps.
**Workers:** Poisson (odds math), Gauss (NFL incl. K/IDP/season-long/ROS), Dime (NBA) — Sonnet; Bayes (backtesting/calibration) — Opus, rare.
**Owns:** `fp/model/*`.
**Rules:** de-vig every price; weight sharp books; report market_share per player; p10 <= mean <= p90; freeze rule; any method change needs Owner approval and a backtest.

## Status
- NFL weekly: props -> means (Poisson/NB/gamma), team totals, usage fill, reconcile_passing (50/50), DST, K (kicking_pts + team model), IDP tackles (LB/DB). Monte Carlo bands.
- Next: NBA phase 2 per `docs/nba-plan.md` (implied minutes, 240 fill, minutes-first sim).
- Not built: NBA, backtesting vs results, DL IDP, season-long/ROS.
