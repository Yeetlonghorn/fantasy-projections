# NBA: prop players' minutes locked, the bench alone meets the team total

The points fit (ADR 0019) moved minutes between prop players and the bench until the team's points equalled its team total. So a prop player lost or gained minutes because of teammates nobody had priced, and bench players who usually play were held down. The Owner asked for prop players to be fully locked and for the bench alone to meet the total. Offered a trial or a switch, the Owner chose to switch the site (2026-12-25).

This replaces ADR 0019's minutes match for every team. ADR 0019 still rules stored runs from before it, and the site when the setting is off.

## Method (`fp/model/nba_bench.py`)
"Bench" here means every player without a single-stat prop, starters included.

1. **Locked.** Prop players keep the minutes their props imply. The bench shares what is left of 241.5.
2. **Steeper, only for a team with at least 5 prop players.** A quarter of each bench player's minutes now comes from a rule on what he usually plays. Usual = chance to play x average minutes of his last 10 games played this season. The bench minutes are split by usual ^ power, where power = (sum of usual / bench minutes) ^ 1.5, kept between 0.4 and 3. The fewer minutes there are, the larger the share of the men who usually play. Nobody passes 20 minutes, or 24 if he starts tonight. When all are at their limits, the limits rise together, never past 48.
3. **Rates.** One factor per team, between 0.3 and 2.5, multiplies the bench's points and threes so the team's points equal its team total. The other stats and all minutes stay. Prop players' numbers are not scaled, also not the points of a prop player without a points prop.

A team with fewer than 5 prop players, or none, gets steps 1 and 3: its bench keeps the minutes the team fill gives it. Without a team total, no rate moves.

## Decisions
- **Settings.** `props_locked` (true) switches it, over `PUT /api/nba/settings`. `bench_split` holds the numbers, in `nba_db.DEFAULT_SETTINGS`; the API does not change them, as with `fill_fit`. A stored run without `props_locked` re-runs with the points fit, exactly as it did.
- **Today's method keeps being scored.** Backtest variant `props_not_locked` re-runs every new day with the points fit. The older variant `points_fit` only turns the fit on for runs from before it, so it says nothing about new days.
- **Rejected, with numbers** (squared DraftKings miss of bench players, 45.4 with the points fit, 44.0 with this, each day left out of the fit): moving minutes between bench players until the points match (64.3), half minutes and half rates (56.5), no match at all (45.0, team points 3.2 off), locked and rates without the steeper split (45.0), scaling the whole stat line (44.7).
- 1.5, 0.25, 20 and 24 were fitted on the 14 days below. The 0.3 and 2.5 limits, the 0.4 and 3 limits and the 10 games were chosen by hand.
- **No steeper split under 5 prop players** (Owner, 2026-12-25). The split was fitted on teams with 5 to 10. Before props are up everybody counts as bench, and limits of 20 and 24 would flatten the regulars. A team's bench minutes therefore change during the day when its fifth prop player appears. A better minutes model for these teams is ADR 0040's subject and feeds the same step 3.

Choices made while building, not discussed with the Owner:
- **It needs `points_fit`.** With that setting off, every team gets the older scaling, as before.
- **Flags.** A team that still misses its total is flagged with the points missed ("points under the 115.3 team total by 7.3: ..."). The 40-minute warning named players the points fit had pushed up. Nobody is pushed up here, so a locked player over 40 gets no warning.
- **`team_minutes.points_scale` holds the rate factor** when the new column `team_minutes.props_locked` is 1. Otherwise it means what it did.
- **The scorecard keeps scoring the days through 12-22 with the points fit.** This method was fitted on those days, so scoring them with it would flatter it. On later days the props-off test uses the lock and the rates too.

## Evidence, teams with 5 or more prop players
Replay of 14 game days (Dec 10 to 23, 2026) through the site's own code. 1,177 bench player-games, 1,375 with props, 95% ranges with days drawn again.

| | Points fit | This |
|---|---|---|
| Bench: average miss, minutes | 4.28 | 4.20 |
| Bench: average miss, DraftKings points | 4.57 | 4.55 (-0.08 to +0.04) |
| Bench: squared miss, DraftKings points | 45.4 | 43.9 (-2.72 to -0.39) |
| Held-down bench players (164): too low by, minutes | 2.98 | 0.71 |
| Bench players the points fit gave 20 or more (38): too high by, minutes | 4.43 | -0.08 |
| With props: too high by, minutes | 0.77 | 0.42 |

"Held down" = averages 12 or more over his last 10, played 10 or more in his last game, and the points fit had him 3 or more under that average.

With each day left out of the fit, the squared miss improves by 1.37 (0.32 to 2.70).

The replay equals the research file for all 2,552 players within 0.0002 minutes, apart from two Atlanta players on 12-17 (up to 0.03 minutes). The research took a chance to play that the points fit had raised.

## Evidence, teams with fewer than 5
Props hidden down to each team's top 0, 2 or 4 prop players. 13 days, 184 teams, 2,443 player-games, everybody counted. Average DraftKings miss, without the double-double bonus, 95% range of the change:

| Prop players left | Points fit | This | Change |
|---|---|---|---|
| 0 | 6.649 | 6.617 | -0.03 (-0.06 to -0.01) |
| 2 | 6.481 | 6.496 | +0.01 (-0.01 to +0.04) |
| 4 | 6.396 | 6.405 | +0.01 (-0.01 to +0.03) |

So with today's minutes it is slightly better without props and about level at 2 and 4. The larger gain (6.37, 6.31 and 6.27) needs the new minutes model of ADR 0040. The test used the news from near the tip and assumed the stars' props come up first.

## Weak spots
- **The gain in average DraftKings miss is 0.02, and its range includes zero.** Only the squared miss, which counts large misses more, clearly improves.
- **The same 14 days were used to find the method and to test it.** No new day has been scored.
- **The factor is large.** It is 23% away from 1 on average. 3 of 214 teams hit the 2.5 limit and missed their total by 0.3 to 7.3 points.
- **On 3 of 214 teams the props alone filled the team's minutes.** The bench got 0, nothing could move, and the team missed its total by 2.6 to 4.1 points. All are flagged.
- Teams with exactly 5 prop players were rare in the test (4 of 214).
