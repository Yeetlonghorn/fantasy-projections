# NBA players without props: chance to play x minutes if he plays

43% of the available players without props never enter the game. The fitted fill (ADR 0031) gave each of them one number that averaged over that. The Owner (2026-12-21) approved splitting it in two, and using the chance in Floor, Median and Ceiling. Players with props keep their method.

## Decisions
- **Simple chance model.** The chance is a logistic in the log of the fitted fill's minutes, its square, and whether he starts. A 20-input model was better at the chance on replayed box scores but no better on real days, and needs more inputs.
- **DK points and the optimizer use chance x minutes.** Nobody knows before lock who gets benched. Minutes if he plays would overrate the deep bench and push teams past 241.5 minutes.
- **A Median of 0 is fine** under a 50% chance.
- **Settings.** `play_chance` needs `fill_fit`. A run without it reproduces its old numbers. Backtest variants `play_chance` (the split) and `fill_fit` (the fill before it) are both scored every day.

## Method (`fp/model/nba_play_chance.py`)
1. The fitted fill runs for the team, before the points fit. Its minutes give the chance.
2. A second baseline leaves out the games he did not enter and has its own fitted numbers.
3. The minutes left are split by chance^1.86 x baseline^0.827, then the points fit runs as before, so teams still add up to 241.5.
4. Minutes if he plays = expected minutes / chance.
5. Simulation: he scores exactly 0 in 1 - chance of the draws. In the rest his minutes come from a Beta on 0-48 around minutes if he plays, with a fitted variance. The reported mean includes the zeros.

Choices made while building, not raised with the Owner:
- **Injury tags.** The chance is "if he is active". The tag's chance that he sits (`sit_chance`) multiplies it in the ranges only, as before. Tested on 5 tagged players only, so not proven.
- **No more than 46 minutes if he plays.** Past that the chance is raised, so chance x minutes always equals the minutes shown. This happened on 5 of 55,992 replayed rows and none of the 125 players on 12-21.
- **A team whose prop players already fill its minutes keeps the old fill**, and shows no chance.
- **The 1.5x flag and 'Spot starter' still compare with the ADR 0031 baseline**, which counts benched games as 0 like expected minutes do. On 12-21 the player flags went from 22 to 12.

## Fit (`python -m fp.model.nba_play_chance_fit`, about 3 minutes, writes no settings)
Same replay as ADR 0031, each season scored with numbers fitted on the others. The live numbers use all seasons and the current `fill_fit`: refit them when `fill_fit` changes. They were fitted on the database as of 2026-12-20, so 12-21 below is a day nothing was fitted on.

| no-prop players | rows | minutes MAE | minutes RMSE |
|---|---|---|---|
| all | 55,992 | 4.588 -> 4.237 | 6.287 -> 6.055 |
| entered the game | 30,646 | 5.378 -> 5.121 | 7.175 -> 6.775 |
| a 20+ minute teammate newly out | 16,304 | 5.530 -> 5.188 | 7.316 -> 7.026 |

Better in all four seasons. The chance is right on average in every band: players given 0-20% entered 14.0% of the time (said 14.4%), 40-60% entered 49.5% (said 49.7%), 90%+ entered 94.7% (said 95.2%).

## Real days, through the site's own code
Real props, statuses and lineups, today's ranges for both sides, numbers fitted without this season (+- = SE by game). In range allows 0.05 points, because the old Floor often sat a hair above 0.

| | n | minutes MAE | minutes RMSE | DK MAE | in range | Median error |
|---|---|---|---|---|---|---|
| no props, 12-10 to 12-20 | 954 | 4.616 -> 4.287 (-0.33 +- 0.04) | 6.250 -> 6.047 | 4.725 -> 4.498 (-0.23 +- 0.03) | 82.1% -> 85.2% | 4.357 -> 4.211 |
| ... entered | 540 | 5.773 -> 5.596 | 7.521 -> 7.290 | 6.323 -> 6.269 | 72.0% -> 74.3% | 6.774 -> 6.845 |
| ... did not enter | 414 | 3.106 -> 2.579 | 4.029 -> 3.866 | 2.642 -> 2.189 | 95.2% -> 99.5% | 1.205 -> 0.775 |
| no props, 12-21 (new day) | 124 | 4.823 -> 4.582 (-0.24 +- 0.08) | 6.894 -> 6.803 | 4.628 -> 4.564 (-0.06 +- 0.08) | 81.5% -> 82.3% | 4.451 -> 4.442 |
| with props, 12-10 to 12-20 | 1,133 | 4.068 -> 4.069 | 5.682 -> 5.693 | 7.560 -> 7.561 | 79.1% -> 79.1% | 7.527 -> 7.537 |

Minutes were closer on all 12 days, and DK points on all 12 except 12-11, which was level. The `rerun` variant gives exactly the numbers `main` stored for all 2,649 rows of the 12 days.

The live numbers, fitted on all seasons, give the same (minutes MAE 4.622 -> 4.284, DK MAE 4.730 -> 4.497).

## Together with the refitted fill (2026-12-22)
The numbers above were fitted on the fill before its refit (ADR 0031, "the replay knew the result"). Both changes were merged together. Real days 12-10 to 12-21, 1,091 no-prop players, today's ranges, +- = SE by game against the split on the old fill:

| | minutes MAE | DK MAE |
|---|---|---|
| neither | 4.749 | 4.684 |
| split only | 4.434 | 4.471 |
| refitted fill only | 4.675 | 4.634 |
| both, split numbers as they were (live) | 4.389 (-0.045 +- 0.008) | 4.440 (-0.031 +- 0.006) |
| both, split refitted on top | 4.403 (-0.031 +- 0.007) | 4.449 (-0.022 +- 0.006) |

Refitting the split did not do better on real days, so its numbers were not changed; that is the Owner's call. The refit gave chance [-1.55, 0.5972, 0.2911, 3.474]; `python -m fp.model.nba_play_chance_fit` prints the rest.

## Weak spots
- Players who enter still get about 3.9 minutes too few on the real days. With today's ranges (ADR 0029) players without props average 1.1 minutes too few with or without the split. That is a separate problem.
- Minutes if he plays runs about 1 minute high on the replay.
- On 12-21, the one untouched day, minutes were clearly better, DK points were level (MAE -0.06 +- 0.08) and DK RMSE was slightly worse.
- The real days also supplied the replay's facts (who had props, who was injured), and the simple version was picked after seeing results on them.
- How "injured or benched" is assumed was only varied for the 20-input version. The ranges were replayed on past seasons for current players only (32,337 rows), without this split's own minutes.
- An 80% in-range target does not fit these players. Their Floor is mostly 0 and nobody scores under it, so about 90% is expected.

- The chance curve turns up again under 0.33 fill minutes (9% there, 24% at 0.05). It is a side effect of the squared term. The points at stake are tiny.

## Consequences
- The spread (`sd`) of these players includes the zeros, so it is wider. The optimizer's randomness, off by default, moves them more.
- Ceiling is never shown below DK points (an older rule). For a player whose 90th percentile is under his average, usually one with a small chance, the two are the same number.
- Cash % (ADR 0029) saves each player's draws "if he is active". These players' saved draws keep the benched zeros, because nobody knows before lock who gets benched. Injury tags stay out of the saved draws, as for everyone.

The evidence scripts are in the git history (commit eb5422f, `prototypes/`).
