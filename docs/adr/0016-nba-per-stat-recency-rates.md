# NBA per-minute rates: per-stat settings with recency, fitted leave-one-season-out

The Owner decided (2026-12-11) to replace the single season-weight list (1 / .5 / .25 / .125 for every stat, shrinkage 150, no recency) with per-stat rate settings fitted on box-score history. For each stat a past game weighs `0.5 ** (his games since / half_life) x season_decay ** (seasons back)`, over this season and the 3 before. The rate is pulled toward his position's pooled rate by `shrinkage` weighted minutes. The position pool is season-weighted but has no recency. Settings key: `rate_params` (`fp/nba_db.py` `DEFAULT_RATE_PARAMS`); code: `fp/model/nba_rates.py`.

| Stat | Half-life (games) | Season decay | Shrinkage (min) |
|---|---|---|---|
| pts | 17 | 0.5 | 25 |
| ast | 17 | 0.4 | 50 |
| reb | 34 | 0.5 | 50 |
| fg3m | 34 | 0.5 | 25 |
| tov | 34 | 0.5 | 100 |
| blk | 46 | 0.8 | 150 |
| stl | 46 | 0.8 | 250 |

## Evidence
Stats predicted as rate x actual minutes over 55,329 played player-games (2024-25 to 2026-27 through Dec 10), DK points error. Each season was predicted by settings fitted on the other two (leave one season out), so every scored row is out of sample. Error changes vs the old settings: one shared setting -0.043, shared + recency -0.053, per stat -0.048, per stat + recency -0.063 ± 0.007 (about 1.1%). Per stat + recency won every season (-0.059, -0.070, -0.053) and every one of 2,000 player bootstrap resamples. Head to head it beat the shared setting by 0.021 (z 5.8). Each fold picked nearly the same settings. Recency helps points and assists most; per-stat shrinkage helps steals and blocks most.

We also tried the earlier in-sample pick (decay 0.15 with shrinkage held at 150). Out of sample it gained only -0.022, and nothing this season (-0.007 ± 0.014). Most of the gain needs shrinkage fitted with the decay: 150 was too strong for points, assists and 3s.

## Consequences
- Settings stored with `season_weights` (projection runs before this change, the `rates_before` backtest variant) are still rated the old way, so re-runs reproduce what the site showed.
- `fp/model/nba_tuning.py` re-runs the leave-one-season-out fit daily (evidence only) and shows the site's settings next to the refit on the Backtest page. The site's own row is in sample there, because these defaults were fitted on the same seasons.
- Not yet proven on the whole projection: the fit scores rates with actual minutes. Rates also turn prop lines into implied minutes, and that effect shows only in the daily backtest's `rates_before` variant as game days are scored.
- Replaces ADR 0015's fixed `PRIOR_MINUTES` 150 (shrinkage is now per stat). `props-thin` still means under 150 raw history minutes.
