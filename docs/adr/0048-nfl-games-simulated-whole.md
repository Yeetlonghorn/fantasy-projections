# NFL games are simulated whole

The Owner asked on 2026-12-25 for the NFL version of ADR 0043, expecting it to matter most for GPPs, where a quarterback and his receivers rise and fall together. Until now every NFL player was drawn by himself. In a simulated game his receivers' yards did not add up to the quarterback's, and touchdowns had nothing to do with the score. Cash %, actual EV and the ESPN win chance linked players afterwards with fitted correlations (ADR 0029). The Owner chose to build it whatever the first measurement showed.

## Decisions
- **Both teams are drawn together, top down** (`fp/model/nfl_box_sim.py`). First both scores, from real scores of teams with a similar implied total. Then each score is split into touchdowns, field goals and extra points. Then attempts, completions, carries and yards follow how the game went, and are shared out by each player's role. In every simulated game the receivers' catches, yards and touchdowns are the quarterback's, every touchdown is one of the catches or carries, and the touchdowns fit the score.
- **No projected stat moves.** DraftKings points move only through the simulated 100 and 300 yard bonuses: by at most 0.10 on the week 16 slate.
- **A player's own range stays** (ADR 0029). Over that slate, catches and pass attempts spread within 3% of it. Most runners are within 10%, the furthest 17%.
- **DSTs, kickers and defenders keep their own simulated numbers.** The game only decides which of a DST's and a kicker's nights are the good ones. Individual defenders still move alone.
- **Everything that needs whole games draws the same ones again.** Each run saves what its games were drawn from (`box_sim_inputs` in fp.db, about 3 KB a game). League points and the ESPN win chance use the run's own games. Cash % and actual EV keep each player's saved numbers and take only the order of the nights from new games.
- **Older runs are untouched.** Without a saved game they keep their own simulation and the fitted correlations.
- **A game that cannot be drawn whole falls back** to players alone, and the run's notes say so. That happens with two projected passers on a team, or touchdowns that do not go with the team's points. No game of week 16 did.
- **It can be switched off:** `python -m fp.model.nfl_box_sim off`, from the next run on.

## Evidence
Past seasons have no stored prop lines. The stand-in projection is each player's surrounding games plus the closing spread and total, as in ADR 0029. The design was chosen on 2015 to 2019. The tables are 2020 to 2026, each season judged with numbers fitted without it: 1,727 games, 3,454 stacks. Ranges are 95%, with games drawn again.

How often a whole stack has a huge game together, each player in his own best games:

| In % of stacks | Real | Before | Whole games | Players alone |
|---|---|---|---|---|
| QB + 2 receivers, all in their top 30% | 6.05 (5.27 to 6.83) | 5.27 | 6.52 | 2.70 |
| QB + 2 receivers, all in their top 20% | 2.40 (1.91 to 2.92) | 2.06 | 2.85 | 0.80 |
| QB + 2 receivers, all in their top 10% | 0.58 (0.35 to 0.84) | 0.42 | 0.71 | 0.10 |
| The same + an opposing receiver, top 30% | 2.06 (1.59 to 2.58) | 1.83 | 2.13 | 0.81 |
| The same + an opposing receiver, top 20% | 0.55 (0.32 to 0.81) | 0.51 | 0.65 | 0.16 |
| The same + an opposing receiver, top 10% | never | 0.06 | 0.09 | 0.01 |

**The old method was already close.** It had slightly too few big stack games and whole games have slightly too many. In the first five rows both are inside the real range, and the last row is too rare to judge, so neither is proven better at this. The quarterback and his top receiver: correlation 0.37 real, 0.32 before, 0.42 now. The quarterback and an opposing receiver: 0.08 real, 0.08 before, 0.05 now, so whole games link opponents a little too weakly.

Totals and players. "Better" is the score of the whole simulated spread:

| | Before | Whole games | Better by |
|---|---|---|---|
| Points of QB + 2 receivers + opposing receiver, inside the middle 80% | 77.9% | 79.4% | 0.15% (0.03 to 0.27) |
| All DK points of a game, inside the middle 80% | 77.1% | 79.9% | 0.09% (-0.04 to 0.22) |
| All DK points of a team, inside the middle 80% | 78.0% | 81.0% | -0.01% (-0.15 to 0.12) |
| Players projected 3+ (27,382), Floor to Ceiling | 77.9% | 78.6% | 0.04% (0.01 to 0.07) |
| Quarterbacks (3,454), Floor to Ceiling | 79.2% | 77.6% | 0.13% (0.03 to 0.22) |

A stack passed the simulated top 5% in 5.2% of games before and 4.3% now, and the top 1% in 1.1% before and 0.8% now.

Our own saved runs, weeks 13 to 16 (33 games, 494 players): players 0.31% worse (0.64 worse to 0.02 better), stacks 0.08% better (0.66 worse to 0.75 better). Too few games to tell.

Cash % on the 4 uploaded NFL double-ups: its lead over guessing went 8.9% to 8.8%, 9.6% to 10.4%, 19.6% to 18.6% and 3.2% to 1.9%. That is 0.4 points lower on average. Four contests, two of which share games, prove nothing either way.

The left-out seasons were run twice. In the first run the fit had failed to settle for three seasons (2020, 2024, 2025). The fitting code was repaired and the run repeated. The simulator itself was not changed after seeing either result.

## Consequences
- **Small proven gains** in the point spread of stacks and of single players. **No proven gain** in how often stacks boom, in game or team totals, or in Cash %.
- Floor, Median and Ceiling change. On week 16 the largest moves were 1.2, 1.1 and 2.1 points. Quarterbacks get a slightly higher Floor and lower Ceiling, runners the reverse.
- A refresh takes about 1 second longer.
- GPP win rate and expected profit are not built. This gives them games to run on.

## Limits
- Not modeled: a quarterback leaving early, overtime, who missed a target. Two teams can tie more often than they really do.
- Targets can pass the quarterback's attempts where the projections do: a team's projected targets average 4.6% more than the attempts.
- To check again: `research/nfl_box_sim` (`data.py`, then `fit.py`, `compare.py` + `report.py`, `realism.py`, `saved_runs.py`, `cash_check.py`). Look again after 8 to 10 scored weeks.
