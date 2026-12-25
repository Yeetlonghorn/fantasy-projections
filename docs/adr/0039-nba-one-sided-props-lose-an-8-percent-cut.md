# NBA props with a price on one side only lose an 8% book cut

Many steals and blocks props show only the over. To get a fair chance from a single price we remove an assumed book cut: fair = implied chance / (1 + cut). The cut was 4.5%, an assumption. The Owner suspected that these props lean one way, and they do: the real cut is about 8%, so steals and blocks came out too high. The Owner chose 8% for every one-sided NBA player prop (2026-12-24).

## Decisions
- **One flat 8% for every NBA player prop with one price**, combined stats included, over or under. Only over-only prices were seen.
- **It is a run setting, `one_sided_hold`.** New runs store 0.08. A run stored without it re-runs at 4.5%, so old runs re-run to the same numbers as before this change. Runs of one day can differ, so every re-run asks for the consensus with its own cut.
- **A number per stat was rejected** (8.7% for steals, 8.0% for blocks). The results are nearly the same.
- **A second curve for steals and blocks was rejected**, as ADR 0038 has for points. On past seasons the current curve is 0.5% and 0.9% too low, the plain price 3.5% and 5.0% too low. It would have hidden the one-sided problem.
- **Not measured, so not changed**: NFL props with one price, and NBA team totals. Two-sided prices, book weights and which books count stay as they are.

## Evidence
Saved prices, 13 game days (Dec 10 to 22, 2026). Over-only share: blocks 78%, steals 75%, assists 11%, threes 5%, rebounds 4%, points 2%.

The same player and line, over-only against two-sided (95% ranges, days drawn again). This compares prices with prices and uses no results:

| Stat | Real cut | Pairs |
|---|---|---|
| Steals | 8.7% (8.4 to 9.0) | 3,143 |
| Blocks | 8.0% (7.4 to 8.5) | 1,460 |
| Assists | 7.9% (7.6 to 8.1) | 822 |
| Rebounds | 7.7% (7.1 to 8.2) | 346 |

Replay with today's settings of the same days the cut was measured on, so this is a check and not proof on new days, 92 games (4 left out because they cannot be reproduced):

| | 4.5% | 8% |
|---|---|---|
| With props (1,313 player-games who played): steals too high | 7.6% (3.6 to 12.2) | 4.6% (0.7 to 9.1) |
| With props: blocks too high | 9.8% (4.8 to 16.5) | 6.6% (1.7 to 13.1) |
| With props: average DraftKings miss | 7.478 | 7.470 (0.003 to 0.013 better) |
| With props: DraftKings points too high | 0.40 (-0.07 to 0.81) | 0.28 (-0.18 to 0.69) |
| Without props (1,124): steals too low | 15.3% (5.7 to 24.6) | 15.2% (5.5 to 24.4) |
| Without props: blocks too low | 11.1% (0.3 to 19.9) | 10.9% (0.2 to 19.7) |
| Without props: average DraftKings miss | 4.530 | 4.532 (0.018 better to 0.013 worse) |
| Without props: DraftKings points too low | 0.25 (-0.36 to 0.70) | 0.24 (-0.37 to 0.70) |

## Consequences
- Steals and blocks with props still lean high. It may be luck. No other correction is added; look again after a few more weeks.
- The gain in the average miss is small, 0.007 points.
- One of the 8,542 averages with a one-sided price went up instead of down (one player's blocks on Dec 14, 1.38 to 1.45): one low book moved just past the limit where a book counts as an outlier and was dropped.
- `prop_means`, the saved averages for the check of the implied-minutes weights, now records the cut of each day. Days saved with another cut are left out and computed again, at most 10 a refresh, so that check covers fewer days until the second daily fit.
- The scorecard scores all days again: days through Dec 22 with 8%, later days with their run's own cut.
- Backtest variant `one_sided_before` shows runs made with 8% as they would be with 4.5%.
