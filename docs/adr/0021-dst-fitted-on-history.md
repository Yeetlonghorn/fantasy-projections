# DST model fitted on 2015-2025 history; TDs from turnovers; lumpy points allowed

The Owner decided (2026-12-13) that every DST constant should be fitted on historical data instead of set by hand, that points allowed should follow the real distribution of NFL scores, and that defensive TDs should follow the turnovers.

## Data
6,056 team-games, 2015-2025 regular season and playoffs, each with a closing line. The data comes from three sources:
- nflverse `games.csv`: spread and total, giving implied points = total/2 ± spread/2.
- nflverse `stats_team_week`, read through the same `team_rows` that fills the database.
- The history the live model would have seen before that game: `team_history`, last 6 games, this season and last.

2015 is the start because the extra point moved back that year, which changed which scores are common.

`fp/model/dst_fit.py` builds the dataset, fits it, evaluates it and writes `fp/model/dst_params.json`. `fp/model/dst.py` reads that file. To refit, run `python -m fp.model.dst_fit --write` (about 5 s; add `--no-eval` to skip the leave-one-season-out run).

## Model
- **Sacks, INTs (only when the opposing QB has no prop, ADR 0020), fumble recoveries**: Poisson regressions on the opponent's implied total, the margin, own 6-game average and the opponent's 6-game average allowed. Each stat keeps only the terms that helped on 2015-22 → 2023-25:
  - Sacks use the opponent's implied total, own sacks and the opponent's sacks taken. Weight on the opponent's sacks taken is about 0.27 and on own sacks about 0.11; the old model gave each 0.30.
  - INTs use all four terms. The margin helps a little.
  - Fumble recoveries use only the opponent's implied total. Own recoveries and the opponent's fumbles lost carried no signal; the old 70/30 blend did worse than a flat average on 2023-25.
  - `team_history` gained `int_thrown` and `fum_lost`. Each comes from the opponent's row of the same game.
- **TDs** = 0.097 × INTs + 0.086 × fumble recoveries + 0.034 (return and blocked-kick TDs). The INT market now moves TDs. In the simulation, TDs are Binomial(INT draws) + Binomial(FR draws) + Poisson(other), so a pick-six can only happen in a draw that has an interception.
- **Points allowed**: historical scores of offenses with a similar implied total (Gaussian kernel, 2.5 pts), exponentially tilted to a mean of implied + 0.20. The +0.20 is because lines sit a little under the mean score, which is skewed right. This keeps the real lumps: 20 points is the most common score (7.2%), and 13, 20 and 27 sit at the top of better DK tiers. The old Normal(implied, 4 + 0.25 × implied) was too narrow for weak offenses and too wide for strong ones. The real spread is about 8.5-9.7 at every total.
- **Bad-day effect** (the drop in sacks, INTs and FRs when the defense gets scored on), fitted per stat: sacks −0.024, INTs −0.033, FRs −0.023. The old value was −0.035 for all, with half that for sacks.
- **Safety** 0.028 a game, was 0.02. **Blocked kick** 0.076, was 0.04; it counts punt, FG and PAT blocks. Whether DK's "blocked kick" includes PATs is assumed, not checked.

## Evidence (leave-one-season-out, every season refit without itself, model INTs on both sides)
- Poisson deviance improves for every stat: sacks 8130→8070, INT 7149→7053, FR 6268→6201, TD 3761→3738, safety 1250→1234, blocks 2586→2431.
- Points-allowed tier log loss: 1.6262 → 1.6204 (+0.0058 ± 0.0015 a game).
- Expected DK points: bias −0.16 → +0.01, RMSE 5.736 → 5.727 (MSE gain 0.11 ± 0.08: not significant). MAE gets slightly worse, 4.424 → 4.443. That is expected: the outcome is skewed right, MAE rewards a projection pulled toward the median, and the old model ran low.

The gains that are proven are in each stat and in the shape of the distribution (Floor, Ceiling, tiers). The DK mean barely moves in accuracy: a DST's week is mostly noise.

## Consequences
- Week 14 2026 (30 un-frozen DSTs): DK mean +0.16 on average, from −0.31 (PIT) to +0.93 (CHI vs MIA). Ceilings for strong DSTs rise (CHI p90 20 → 23).
- ADR 0020 still holds: market INTs set 100% of INT points. They now also set part of the TD points, but `market_share` still counts only INT points.
- The parameters are a fixed file. They change only by refitting and committing it, and older runs are not reproduced with old constants. NFL runs keep no settings.
- Not checked against our own live projections (no NFL backtest yet). The fit uses closing lines; live, the implied totals come from the team totals at run time.
