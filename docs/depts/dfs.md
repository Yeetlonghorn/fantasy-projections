# DFS team — Director Laplace (Ran by me)
**Mission:** find proven statistical edges in DraftKings DFS: ownership projections, field simulations, expected win rate and EV of lineups for cash and GPP.
**Workers:** Rook (optimizer), Monte (simulation/ownership), Fisher (backtests) — subagents, Sonnet.
**Owns:** `fp/optimizer/*`, future `fp/dfs/*`.

## Evidence rules
1. No strategy (stacks, fades, bring-backs) on by default without a backtest showing +EV.
2. Tune on some slates, judge on others (out-of-sample).
3. Report ranges: "54% ± 6% over 12 slates", never a bare number.
4. Beat the rake: cash needs ~56% win rate to break even.
5. Fewer than ~8–10 slates = "not proven yet".
6. Save predictions before lock; score after.
Biases to guard against: recency, narratives, contrarian-for-its-own-sake, survivorship, overfitting.

## Ownership plan (approved direction)
Field sim: ~1,000 lineups, each redrawing player projections from their distribution. Calibrate 3–4 broad settings (noise, value tilt, name tilt, QB-stack rate) on pooled large-field main-slate GPPs, shrunk toward defaults. Benchmark weekly vs Fantasy Team Advice. Separate settings for small slates/Showdown.

## Status
- Optimizer: SciPy milp, locks/excludes, exposures, optional stacking, min salary, randomness, CSV export; per-lineup "exposure sum" vs set average.
- NBA Classic optimizer built in `fp/optimizer/nba.py` (slot MILP, exclude team, locks/exposure/min-unique/randomness, DK CSV); shares its outer loop with NFL (`dk.build_lineups`).
- Next: NBA late swap (#12); the NBA model callback can take fixed player-slot rows.
- Not built: field sim, ownership, cash/GPP win rate & EV, Showdown (NFL and NBA), NBA late swap.
- Known (pre-existing, NFL page): "Download DK CSV" re-runs the optimizer, so with randomness on the file can differ from the cards on screen (fixed on the NBA page only).
