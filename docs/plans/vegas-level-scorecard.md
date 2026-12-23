# Plan: strict goals and a scorecard on the Backtest page

Status: approved by the Owner, 2026-12-23. The goals and scoring rules are recorded in ADR 0033. What is built is in `docs/status/`.

## What "Vegas level" means here

The Owner (2026-12-23) means a very strict quality standard, not only "match the sportsbooks". So every measure has three levels: **Solid**, **Pro** and **Met**. Met is the last one and is hard to earn. The scorecard covers five areas: minutes, rates, score ranges and the simulator, ownership, and Cash %.

Closing prices are still the best yardstick for minutes and rates. Players with props already get their numbers from the sportsbooks, so scoring those mostly scores the books. We therefore also run a **props-off test**: hide every player prop, project the slate ourselves with team totals still on, and compare with the closing prices and the real results.

No sportsbook posts a line for most of these, so each uses the closest honest yardstick:

| Area | Yardstick |
|---|---|
| Minutes | Minutes implied by closing props, and actual minutes |
| Rates | The per-minute rate implied by closing props, both multiplied by actual minutes |
| Score ranges and simulator | How often real scores land in each part of the simulated spread |
| Ownership | The real field in contests the Owner uploads |
| Cash % | Who cashed, and guessing the paid share for every lineup |

## Where we stand

NBA minutes and rates: 13 game days, Dec 10 to 22, 1,311 games by players with props. Ownership and Cash %: the 10 uploaded double-ups. Brackets are 95% ranges.

- **Rates are close to the market.** Given actual minutes, our points rate misses by 1.7% more than the market's (0.6 to 2.6). Rebounds, assists and threes are 0.8% to 1.3% worse, which could be luck. Steals and blocks are level.
- **Minutes are the biggest gap.** With props off, our minutes miss by 4.54 and the market's by 3.97. A plain average of a player's last 10 games misses by 4.28, so it beats our own model on these players. Our no-props model was built for bench players, so this test is hard on it, but it shows where to work.
- **Props-off stats land 10% to 11% from the closing number** for points, rebounds, assists and threes. One book differs from the others by 1.3% to 2.4%.
- **Our market average is as good as any single book.** None of the 10 books clearly beat the average of the others.
- **Score ranges are close for players with props, but not for players without.** Players without props beat their Ceiling 16% of the time, and it should be 10%. Players with props fall under their Floor 13% of the time, and it should be 10%.
- **Simulated game totals are too spread out.** The real total landed inside the middle 80% of simulated totals in 91% of 92 games. The likely reason is that the simulator lets everyone on a team play long minutes on the same night. That is not tested yet.
- **NFL Cash % beats guessing. NBA Cash % does not.** NBA's simulated field is usually too strong.

## Goals

- **Solid:** good enough to rely on, with known weak spots.
- **Pro:** the quality to expect from a serious paid service.
- **Met:** the strict final standard.

"Level now" uses the label rules further down. A number that already reaches the Met column still shows Pro until its whole 95% range is inside it.

### Player minutes (NBA)

| Measure | Now | Solid | Pro | Met | Level now |
|---|---|---|---|---|---|
| Players with props, average miss | 3.97 (3.63 to 4.23) | 4.2 or less | 4.0 or less | 3.9 or less | Pro |
| Players with props, average too high or low | +0.43 (-0.27 to +1.09) | within 0.5 | within 0.3 | within 0.15 | Solid |
| Props off, extra miss compared with the market | +0.57 (0.36 to 0.79) | +0.30 or less | +0.15 or less | +0.05 or less | Not yet |
| Props off, distance from the market's minutes | 2.9 (2.7 to 3.1) | 2.4 or less | 1.8 or less | 1.2 or less | Not yet |
| Players without props, average miss | 4.31 (4.02 to 4.59) | 4.3 or less | 4.0 or less | 3.8 or less | Not yet, just short |

A much smaller miss for players with props is not realistic. Over the last two seasons, players averaging 20+ minutes landed about 4.1 to 4.3 minutes from their own typical game, even when that was worked out from the games before and after.

### Player rates (NBA)

| Measure | Now | Solid | Pro | Met | Level now |
|---|---|---|---|---|---|
| Points, extra miss compared with the market | +1.7% (0.6 to 2.6) | +2% or less | +1% or less | +0.5% or less | Solid |
| Rebounds | +0.8% (-0.5 to 2.1) | +2% or less | +1% or less | +0.5% or less | Pro |
| Assists | +1.3% (-0.4 to 3.3) | +2% or less | +1% or less | +0.5% or less | Solid |
| Threes | +0.8% (-0.2 to 1.8) | +2% or less | +1% or less | +0.5% or less | Pro |
| Steals | -0.6% (-1.4 to 0.2) | +2% or less | +1% or less | 0% or less | Pro |
| Blocks | -0.7% (-1.8 to 0.6) | +2% or less | +1% or less | 0% or less | Pro |
| Props off, distance from closing points, rebounds, assists, threes | 10%, 10%, 11%, 11% | 8% or less | 5% or less | 2.5% or less | Not yet |

The last row mixes minutes and rates. Better minutes should bring most of the gain. The market's rate is its projected stat divided by our implied minutes, so it is an estimate and not a posted price.

### Score ranges and the simulator

The simulator plays each player's game thousands of times. The result is his full spread of DraftKings scores, and Floor, Median and Ceiling are three points on it. The test: put each real score on the player's simulated spread and count where it landed. If the spread is right, every tenth of it holds 10% of real scores.

NBA, 13 game days, today's settings replayed on the prices from before tip-off: 1,313 games by players with props and 1,124 by players without.

| Measure | Should be | Solid | Pro | Met |
|---|---|---|---|---|
| Inside Floor to Ceiling | 80% | 75% to 85% | 77% to 83% | 78% to 82% |
| Under Floor | 10% | 6% to 14% | 8% to 12% | 9% to 11% |
| Over Ceiling | 10% | 6% to 14% | 8% to 12% | 9% to 11% |
| Under Median | 50% | 45% to 55% | 47% to 53% | 48% to 52% |
| Inside the middle half | 50% | 45% to 55% | 47% to 53% | 48% to 52% |
| Very bad games, lowest 2% | 2% | 1% to 4% | 1.25% to 3% | 1.5% to 2.5% |
| Very good games, highest 2% | 2% | 1% to 4% | 1.25% to 3% | 1.5% to 2.5% |

| Measure | With props now | Level | Without props now | Level |
|---|---|---|---|---|
| Inside Floor to Ceiling | 78.2% (76.2 to 80.6) | Pro | 76.1% (73.9 to 78.7) | Solid |
| Under Floor | 13.0% (10.9 to 14.7) | Solid | 7.7% (6.3 to 9.3) | Solid |
| Over Ceiling | 8.8% (7.6 to 9.9) | Pro | 16.2% (12.6 to 19.1) | Not yet |
| Under Median | 51.9% (49.9 to 54.3) | Pro | 46.0% (43.2 to 49.5) | Solid |
| Inside the middle half | 51.6% (50.2 to 53.4) | Pro | 49.9% (47.2 to 54.8) | Pro |
| Very bad games, lowest 2% | 4.4% (3.4 to 5.4) | Not yet | 2.6% (1.7 to 3.4) | Pro |
| Very good games, highest 2% | 2.0% (1.5 to 2.4) | Met, barely | 5.2% (3.5 to 6.5) | Not yet |

| Simulator measure | Should be | Now | Solid | Pro | Met | Level now |
|---|---|---|---|---|---|---|
| Real game total inside the middle 80% of simulated totals | 80% | 91% of 92 games | 72% to 88% | 75% to 85% | 78% to 82% | Not yet |
| Same for one team's players with props | 80% | 83% of 184 teams | 72% to 88% | 75% to 85% | 78% to 82% | Pro |
| Floor to Ceiling, worst position or projection size with 300+ games | 80% | with props, 77% | 73% to 87% | 75% to 85% | 77% to 83% | Pro |
| Spread of minutes and of each stat | 80% | not measured | 75% to 85% | 77% to 83% | 78% to 82% | Not measured |
| Change in a lineup's Cash % when only the random draws change | 0 | not measured | 3 points or less | 2 or less | 1 or less | Not measured |

- **Wide ranges can't cheat.** Very wide ranges could pass some of these tests and still be useless. So the page also shows one score for the whole spread that rewards being right and narrow. It has to beat a simple spread made from the player's own recent games.
- **Ties are split evenly.** Many bench players score exactly 0, the same as their Floor. The test shares those out, so the 80% target is fair for them too.
- **NFL:** in weeks 14 and 15 about 74% of mostly-market players landed inside Floor to Ceiling, under the older ranges. Full NFL spreads are saved from week 16 on, and the same levels apply.

### NFL

The NFL version of minutes is volume: pass attempts, carries and targets. The NFL version of rates is yards, catches and touchdowns per chance. We have no props-off number yet, so I won't invent one. The levels start as the same relative ones: volume and rates each within 2%, 1% and 0.5% of the market's miss. The Owner confirms or changes them after the first props-off measurement.

### Ownership

| Measure | NFL now | NBA now | Solid | Pro | Met |
|---|---|---|---|---|---|
| Cash % error caused by ownership | 2.9 points | 7.4 points | 5 or less | 3 or less | 1.5 or less |
| Simulated field strength, distance from the real field in projected points | 1.4 | 5.5 | 4 or less | 2 or less | 1 or less |
| Miss on players 10%+ owned | 12 | 14 | 12 or less | 8 or less | 5 or less |
| Slates where it beats the simple baseline | 4 of 4 | 6 of 6 | 7 of 10 | 9 of 10 | 10 of 10 |

- **Level now: Not enough data** for both sports. So far NFL's numbers sit at Pro on the first two rows and Solid on the third. NBA's sit below Solid on all three.
- Only contests with 50 or more entries count, as in ADR 0030. The numbers above include three with 23.
- In a small contest, luck in who enters causes part of the miss. The page shows how much a perfect projection would still have missed.

### Cash %

| Measure | NFL now | NBA now | Solid | Pro | Met |
|---|---|---|---|---|---|
| Error score compared with guessing the paid share | 8% better | 2% worse | 2% better | 5% better | 10% better |
| Slates that beat guessing | 4 of 4 | not used, see below | 7 of 10 | 8 of 10 | 9 of 10 |
| Lineups given 60% really cash | not enough slates | not enough slates | 50% to 70% | 55% to 65% | 57% to 63% |

- **Level now: Not enough data** for both sports. So far NFL's error score sits at Pro and NBA's below Solid.
- The first two rows can be judged after 10 slates saved before lock.
- The last row needs about 100 slates per sport before it gets any level, and about 1,000 to prove 57% to 63%. It will probably stop at Pro. The page shows the range, so we can still see it getting closer.
- The saved NBA re-run "with today's method" lost many pre-lock prices, so it is dropped. My NBA score, 0.254, also differs from the 0.268 in `docs/status/dfs.md`. Part 3 has to explain that before the NBA number is shown.

## What the Backtest page will show

A **How close are we?** section goes at the top, with one card each for minutes, rates, ranges and simulator, ownership and Cash %. NFL and NBA follow the header toggle. Each line shows:

- the number now with its range, and the level it is at
- a progress bar with three marks, Solid, Pro and Met, and what is still needed for the next one
- slates counted, and the last 10 slates compared with all of them
- one of five labels: **Met**, **Pro**, **Solid**, **Not yet**, **Not enough data**
- for ranges, a chart of ten bars, one per tenth of the spread, with a line at 10% where each bar should end

Example with today's numbers:

```
Props off: extra minutes missed compared with the market
now +0.57 (0.36 to 0.79)        Not yet     13 game days
[...........|...........|...........|]
         Solid 0.30   Pro 0.15    Met 0.05
Next: 0.27 better to reach Solid
Simple guess (average of the last 10 games): +0.31
```

**Label rules, fixed before we score**
- "Not enough data": fewer than 10 slates, or fewer than 100 for "lineups given 60% really cash".
- "Solid" and "Pro": the number itself reaches that level.
- "Met": the whole 95% range is inside the Met level. A lucky week can't earn it. Floor to Ceiling needs about 60 game days for that.
- "So many of 10" rows have no range, so all three levels go by the count over the last 10 slates.
- "Not yet": the number is short of Solid.
- A level can be lost again when new slates come in. Each area's card shows the lowest level among its measures, so one good number can't hide a bad one.
- Ranges are worked out by slate, because players on one night share the same luck.
- A level changes only with the Owner's approval, and the page keeps the date it was set.

## Build order

Each part is its own branch and pull request, with tests on current Python and 3.9, and a screenshot for page changes.

**Part 1. Stop losing prices.** Each refresh replaces the earlier prices, so we can't replay a slate as it stood at lock. Keep a compressed, time-stamped copy of every RotoWire props and odds response under `data/raw/`. A copy is roughly 0.1 to 0.4 MB. This goes first because every day without it is lost.
- Files: `fp/ingest/nba_rotowire.py`, `fp/ingest/rotowire.py`.
- Check: replaying a saved copy gives the same market averages as the run that used it.

**Part 2. NBA minutes, rates, ranges and simulator.** Add the props-off test as a variant in `fp/model/nba_backtest.py`. Add `fp/scorecard.py` for the goals, ranges and labels. Store one row per slate and measure, so the page opens fast. Backfill from Dec 10.
- Include score ranges and the simulator: save where each real score landed on its simulated spread, for DraftKings points, minutes, each stat, and team and game totals. Uses `fp/model/nba_simulate.py` and `fp/model/together.py` as they are.
- Check: the backfill reproduces the "Now" numbers above.

**Part 3. Ownership and Cash %.** When the Owner uploads contest results, score that contest in the background: our saved field, the real field, and guessing. New contests use only the numbers saved before lock. The first 10 contests are shown as "tuning, doesn't count".
- Files: `fp/dfs/cash_eval.py`, `fp/dfs/ownership_tuning.py`, `fp/contests.py`.

**Part 4. NFL.** The Backtest page is NBA-only today. Score each finished week's last projections and ranges before kickoff, run the props-off test, and bring the first numbers to the Owner to set the NFL levels. Weeks 14 and 15 can be scored now. Week 13 has too few players.

Parts 2 to 4 change the API, so each bumps `VERSION` and `PAGE_VERSION` together. New tables name their columns and don't touch existing ones.

## How we then reach the goals

The scorecard doesn't make projections better. This is the order I would work in, largest measured gap first. Every change is tested out of sample and needs the Owner's approval.

1. **NBA minutes without props.** Test the last-10 average, our model and a blend of the two on past seasons.
2. **NBA field strength.** Find out why the simulated field is too strong. Real entrants may pick weaker lineups or follow different projections.
3. **NBA ranges.** Raise the Ceiling for players without props, lower the Floor for players with props, and test whether tying teammates' minutes together fixes the game totals.
4. **NBA points rate.** Work on this after minutes, because the gap is much smaller.
5. **NBA Cash %.** Check it again after 1 to 3. Even with the real field it only just beat guessing, 0.245 against 0.249, so ownership is not the whole problem.

## Limits

- 13 NBA days, 10 contests and 3 NFL weeks are a small sample. The "Now" numbers will move.
- The ownership settings were tuned on those same 10 contests, so new contests may score worse.
- "Closing" means our last refresh before tip-off, up to 5 minutes early.
- The levels for minutes, rates and ownership are my judgment, based on today's gaps and how far books differ from each other. They are not published industry standards. The range levels allow a set distance from what a correct spread would give.
- Some no-props settings were chosen after seeing 11 of these 13 days, so new days are the real test.

## Decisions for the Owner

- Decided 2026-12-23: three levels, with Met as the final one. The standard is very strict, and ranges and the simulator are tested too.
- Decided 2026-12-23: the plan is approved, including keeping a copy of every price download (Part 1).
