# NBA points: the average comes from the plain price solve, the range from threes, twos and free throws

Since the player ranges (ADR 0029) players with props were projected about 1 minute too high and the bench too low. A prop gives the middle of a player's points; the average above it depends on the shape of the curve. The one curve fitted for points had the right width but too long a high side, so averages came out 2.2% too high. Higher points read as more minutes, and the bench lost them. The Owner asked to fix this rather than remove the ranges, and then asked for the better average from before Dec 21 as well (2026-12-24).

## Decisions
- **The average is solved the way it was before Dec 21**: `nba_props.solve_mean`, one negative binomial of size 20 for everyone, minutes left out. On past seasons (33,719 games, players averaging 8 points or more) it sets the average 0.4% too high (0.0 to 0.8), against 2.2% (1.7 to 2.8) for the Dec 21 curve and 1.1% (0.6 to 1.7) for the shots shape.
- **The range is points = 3 x threes + 2 x twos + free throws**, each its own count given his minutes, mixed as in his own past games. The simulation draws games around that average; Floor, Median and Ceiling come from there.
- **For NBA points this gives up a rule of ADR 0029**: that the solver and the simulation share one shape, so half of the simulated games land over a 50/50 line. One shape for both jobs was tried first (the shots shape, also as the solver) and still set the average too high. The average feeds minutes, the bench and every projection, so it goes first. The other stats keep the rule.
- **Removing the ranges was rejected.** The averages are about as good, but too many games of players with props fall outside Floor and Ceiling (14.0% and 11.3%, against 11.7% and 8.3%).
- **A player's own points range is gone.** How much he relies on threes and free throws now decides his width; it predicts held-out games better.
- The shape is fitted on box scores and judged on seasons left out, never on the 13 days it was then checked on.

## Evidence
Replay of 13 game days (Dec 10 to 22, 2026), 95% ranges with days drawn again:

| | Dec 21 curve | Now |
|---|---|---|
| With props (1,313 player-games): points average | 2.2% too high | 0.7% too low (-0.33 to +0.16 points) |
| With props: minutes too high | 1.21 (0.57 to 1.83) | 0.36 (-0.16 to 0.87) |
| With props: average DraftKings miss | 7.505 | 7.478 (0.01 to 0.05 better) |
| With props: under Floor / over Ceiling | 13.1% / 8.5% | 11.7% / 8.3% |
| Without props (1,124): minutes too low | 1.27 (0.60 to 1.89) | 0.28 (-0.27 to 0.81) |
| Without props: average DraftKings miss | 4.457 | 4.569 (0.03 to 0.21 worse) |
| Without props: over Ceiling | 14.7% | 10.9% |
| Priced minutes per team (real 196.1) | 205.6 | 199.5 |

What is left of the lean in points and minutes could be zero in either direction. The score of the whole range is better by 0.09% with props (-0.12 to +0.32) and 2.28% without (-0.25 to +4.51); both ranges include zero, so a better range on these days is not proven.

## Consequences
- **Simulated games go over a points line less often than the price says**: 1.5 percentage points less over all 11,526 prices of those days (1.47 to 1.59), 48.6% against a fair 50.0% on near-even lines. It is worst for low lines: 2.4 less under 12 points, 1.0 less from 12 to 20, 0.1 less from 20 up. Before, the difference was under 0.1. Nothing on the site shows or uses an over chance from the simulation; anything that wants one must take the price, not the draws.
- The bench's average DraftKings miss is 0.11 worse than with the Dec 21 curve, as in the table.
- The points fit (ADR 0019) is untouched: players with props still add up to about 3 minutes a team too many.
- Stored runs keep the curve they were made with, for the average and the range.
