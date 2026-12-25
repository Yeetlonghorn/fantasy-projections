# NBA fill: no-prop players' minutes fitted on box scores, by who is available

The team fill split the minutes left by the prop players strictly by position group (G/F/C), then by a flat average of the team's last 10 games (at least 5; RotoWire starters at least 27). The Owner (2026-12-20/21) wanted what a teammate's absence did last time to count, less the longer ago it was; players not boxed into one position; every number fitted instead of chosen; and the result made the default if it is proven better.

Since ADR 0040 this fill decides the minutes only for teams with 5 or more prop players, and for players the model there cannot score.

## Method (`fp/model/nba_fill.py`, setting `fill_fit`)
A player's baseline is the weighted mean of his minutes in the team's earlier games this season, plus a small prior. A game counts more when:
- **it is recent**: weight (1 + games ago / 2.11)^-1.85. It falls fast but keeps a tail, which beat a plain half-life (MSE -0.26 +- 0.07): a month-old game still decides when it is the one that looks like today;
- **the same players were available**: every teammate who played then and is missing today (or the reverse) lowers it by his typical minutes, more when he shares the player's position.

Only games in today's role (starter / bench) count. A game he did not play counts as 0 minutes unless he was probably injured (logistic in his typical minutes, fitted on our saved statuses). Without a posted lineup, everyone keeps his last role. The fill then splits the minutes left by baseline^0.804: 19% of them through the position groups, the rest over the whole team. The points fit (ADR 0019) works as before on top of this split.

It replaces the last-10-games window, the divide-by-5 rule, the 27-minute floor, the 0.75 traded factor and the strict groups. The 48-minute limit and the 1.5x flag (ADR 0023) stay; the flag now compares with the fitted baseline, so more deep-bench players show it. The pool is every available player without props who has played for the team this season, not only in its last 10 games.

## Fit (`python -m fp.model.nba_fill_fit`, about 1-2 minutes, writes no settings)
8,000 team-games from 2023-24 on are replayed. Box scores have no props, so who had props and how far prop-implied minutes miss are drawn from the saved days. Squared minutes error is minimized; each season is scored with numbers fitted on the others.

| no-prop players | rows | MAE before | MAE fitted | RMSE before | RMSE fitted |
|---|---|---|---|---|---|
| all | 56,010 | 5.32 | 4.59 | 8.05 | 6.29 |
| a 20+ minute teammate newly out | 16,342 | 6.56 | 5.54 | 9.80 | 7.32 |

Better in every season; the fitted numbers barely move between seasons. Tried and left out because they added nothing: last season's average, carrying minutes over from the other role.

## Real days
The 11 finished days we have (2026-12-10 to 12-20, 79 games, real props, statuses and lineups, points fit on), old fill vs fitted fill on identical inputs (+- = SE by game):

| | n | minutes MAE | minutes RMSE | DK points MAE |
|---|---|---|---|---|
| no-prop players | 954 | 5.25 -> 4.60 (-0.65 +- 0.14) | 7.10 -> 5.99 | 5.27 -> 4.87 (-0.40 +- 0.10) |
| ... who played | 540 | 6.33 -> 5.22 | 8.10 -> 6.80 | 6.84 -> 6.11 |
| prop players | 1,133 | 4.01 -> 4.00 | 5.55 -> 5.55 | 7.53 -> 7.53 |

Minutes were closer on all 11 days, DK points on 10 of 11 (12-20 level). Numbers fitted without this season give the same (minutes MAE 4.60). Left open: no-prop players who play still get about 3 minutes too few, because 43% of them never enter the game and the projection averages over that; the statuses and prop errors behind the fit come from these same 11 days.

## Refit 2026-12-22: the replay knew the result
The replay took a prop player's real minutes of the very game it was predicting, plus a random error. In a blowout those are low, because he sat out the end, so the minutes left to split already told the result. Real props are set before the game: on the saved days they were 1.9 minutes above the real minutes in games decided by 20+, and 0.4 below in the others. The fit now takes the part explained by the final margin and overtime out of those minutes and out of the saved prop errors (`fit_margin`, `margin_effect`). The site never saw a result; only the fitted numbers were a little off. The numbers above are from the first fit, with the leak; the recency curve is now (1 + games ago / 2.53)^-2.02, the split baseline^0.872.

On the fixed replay (56,230 no-prop player-games, each season scored on the others): minutes MAE 4.571, RMSE 6.273 (rule before ADR 0031: 5.314, 7.994). Real days (the same 11, +- = SE by game), old numbers vs refitted:

| | n | minutes MAE | minutes RMSE | DK points MAE |
|---|---|---|---|---|
| no-prop players | 954 | 4.604 -> 4.530 (-0.074 +- 0.011) | 5.993 -> 5.957 | 4.865 -> 4.816 (-0.050 +- 0.008) |
| ... who played | 540 | 5.222 -> 5.201 (-0.021 +- 0.017) | 6.801 -> 6.785 | 6.107 -> 6.112 (+0.006 +- 0.013) |
| prop players | 1,133 | 4.000 -> 4.002 | 5.545 -> 5.546 | 7.530 -> 7.531 |

Minutes were closer on 10 of 11 days; numbers fitted without this season give 4.524. Most of the gain is on players who never got in. The prop errors in the fit come from these same days. Foul trouble and injuries during a game still leak in: box scores do not mark them.

## Past blowouts (looked into, not built)
Against games decided by 0-9, a 30+ margin costs a starter 4.9 minutes and gives a deep-bench player (under 12 a game) 4.4. On the fixed replay, each season scored on the others: a blowout counting less, minutes MAE -0.006 +- 0.001; its minutes adjusted to an average game (smooth in margin and typical minutes), -0.030 +- 0.003, better in all four seasons, -0.20 when the team's last game was decided by 20+; dropping 20+ games, +0.073 +- 0.006 (worse). Overtime added nothing. Real days: -0.008 +- 0.016 for the average-game adjustment, not proven. Owner's call whether to track it as a backtest variant.

## On/off court minutes (looked into, not built)
ESPN's play-by-play (same feed as the box scores) lists every substitution; stints rebuilt from it match box minutes within 0.27 minutes. On 1,655 games of 2025-26 and 2026-27, adding "how much more he plays when the missing player sits" to this model gave RMSE 6.468 -> 6.442 (MSE -0.33 +- 0.09; newly out -0.76 +- 0.25), MAE about -0.04 minutes, cross-validated. Real but small, and it needs a new table and a backfill. Owner's call.

## Consequences
- A run's settings without `fill_fit` (older runs), or `fill_fit` null, keep the ADR 0023 fill, so re-runs reproduce them. Backtest variants `fill_fit` and `fill_old` keep scoring both every day.
- Re-runs now know only the source run's players. A player traded since then used to land on both teams and stop the day's scoring.
- 'Spot starter' is flagged when a starter has no earlier start for the team this season.
