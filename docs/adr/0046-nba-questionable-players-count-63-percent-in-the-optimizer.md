# NBA Questionable players count at 63% of their points in the optimizer until the news is in

Three hours before the tip, NBA players tagged QUES, GTD or DTD were given 25.2 minutes and got 15.8, because about 63% of them played (13 days, Dec 10 to 22, 2026). ADR 0017 kept their DK points "as if he plays", in the optimizer too. The Owner changed that for the optimizer only (2026-12-25).

## Decisions
- **The optimizer counts 0.63 x his DK points.** Setting `questionable_share`, one number for QUES, GTD and DTD. DOUBT stays OUT and PROB counts in full.
- **It ends when the news is in:** his tag is gone, or RotoWire shows him as a confirmed starter. An expected starter is still in doubt. Once he is OUT, the OUT rule applies.
- **Optimizer only.** His projection (minutes, DK points, Floor, Median, Ceiling) does not change. Rankings keep his full DK points and show the lowered number next to them. Value uses the lowered number on both pages. We rejected cutting him on every page.
- **He can still be picked, locked or excluded** at his normal salary. A lock keeps him in the lineup, and he still counts at 63% in its total.
- **One number, not two.** Players with a betting line played 64% of the time and players without one 40%, but the second group is too small to set a number.
- **Teammates get nothing extra.** Giving them his minutes did not make their projections better.
- **The rest already holds the doubt, so it is not cut again.** Floor, Median, Ceiling and the spread behind Randomness include a tagged player's chance to sit (`sit_chance`). `play_chance` (ADR 0032) is something else: the chance that a player without props enters the game if he is active. Both apply to a tagged player without props.

## Evidence
The 63% is rough: about 95 to 124 tagged players, depending on how they are counted. ADR 0017 asks for 10 scored game days that show a gain before a default changes. No test shows one here. The Owner knew that and asked for this build on 2026-12-25.

Replay of the saved projections and DraftKings salaries, lineups scored on the real box scores. 35 slates on 12 days (Dec 10 to 23, 2026), no randomness, 95% ranges with days drawn again:

| Projections as of | Lineups | Full points | At 63% | Change | Slates better / worse |
|---|---|---|---|---|---|
| 3 hours before the slate's first tip | the best one | 259.4 | 256.9 | -2.5 (-5.7 to +0.4) | 4 / 6 |
| | average of ten | 253.4 | 255.9 | +2.5 (-1.1 to +9.1) | 11 / 6 |
| the last run before the first tip | the best one | 258.5 | 259.2 | +0.6 (0.0 to +1.7) | 2 / 0 |
| | average of ten | 257.0 | 258.0 | +1.1 (-0.4 to +3.7) | 2 / 2 |

All four ranges include zero, so a gain is not proven, and neither is a loss. Three hours before, the best lineup changed on 10 of 35 slates, and one of them (Dec 20, Night) lost 56.5 points. Slates of one day share games, the 63% was measured on mostly the same days, and nobody was swapped out after the lineup was built, as the Owner would do.

## Consequences
- The server lowers the points when it loads the player pool, so the lineups built there, the ones worked out in the browser (ADR 0037), the totals and Value all use one number. The DraftKings file holds only player ids.
- The number is stored with each projection run. A run from before this change counts everyone in full, and a change of the setting shows from the next refresh on. To turn it off, set `questionable_share` to 1 (`PUT /api/nba/settings`).
- After the tip his row is frozen with the tag he had, so a Questionable player who turns out to play stays at 63% in the totals of a late swap. It changes no lineup: he is either locked or no longer available.
- Cash %, ownership and the entry plan still take a tagged player as active, and the lineup card already warns about him by name. So a lineup's total counts him at 63% while its Cash % counts him in full.
- Floor, Median and Ceiling still use ADR 0017's chances to play (50% for QUES and GTD, 75% for DTD), not 63%. Making them agree would change the projections and needs its own decision.
- The scorecard and backtest score projections, which are the same with and without this, so neither can tell whether it helps. Only a replay of lineups can.
