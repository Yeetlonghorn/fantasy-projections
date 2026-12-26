# NBA games are simulated as whole box scores

> Amended by ADR 0048: NFL games are simulated whole too.

The Owner asked for "a true simulation of an NBA box score", with stats that are not independent (2026-12-25). Until now every player was drawn by himself: his own stats shared his minutes, but teammates did not share 240 minutes, nobody needed a teammate's basket for an assist, and a rebound needed no miss. Cash % linked players afterwards with fitted correlations (ADR 0029).

## Decisions
- **Both teams are drawn together, top down** (`fp/model/nba_box_sim.py`): possessions, shots and both scores first; then minutes that add up to 240 (+25 an overtime), with regulars sitting and the bench coming in when the score is lopsided; then who took the team's shots, rebounds, assists, steals and blocks. In every simulated game points add up to the team's score, assists never pass teammates' baskets, rebounds never pass misses, steals never pass the other team's turnovers, blocks never pass its misses.
- **No projection moves.** Each player's average minutes and stats are set to the projected ones, and his minutes spread as far as before (ADR 0029, 0032). DK points move by at most a few hundredths, through the simulated double-double bonus.
- **Fitted stat ranges (ADR 0029, 0038) no longer draw the games.** They still set the averages from the prices. A stat's width now comes from sharing the team's shots, misses and baskets, plus one set of night-to-night swings for everyone. The swings for threes and assists were raised once, after a first replay of the 14 days, so games go over a line about as often as the price says (threes the same, assists 0.2 percentage points more; points 1.1 less, 1.5 before). The small personal part of the rebound and assist ranges is gone; minutes keep theirs.
- **Correlating separate draws was rejected.** It is simpler, but the games would still not add up.
- **Cash % and actual EV use the same box scores.** Each run saves what its games were drawn from (`box_sim_inputs`, about 2 KB a game). Each player keeps his saved numbers; only which night they fall on comes from new box scores. NFL, and NBA runs from before this, keep the fitted correlations.
- **Setting `box_sim`.** Runs without it work as before, so old days re-run exactly. Backtest variant: `players_alone`.

## Evidence
How real games move together (leftovers after minutes and season rates; swings tuned on 2023-24 to 2025-26, compared here on 454 games of 2026-27; the plain league averages, such as shooting percentages, come from all four seasons):

| Correlation | Real | Simulated |
|---|---|---|
| A player's points and rebounds, minutes not known | 0.27 | 0.24 |
| A player's points and assists, minutes not known | 0.18 | 0.15 |
| A player's assists and a teammate's points | 0.060 | 0.044 |
| Two teammates' points | -0.038 | -0.051 |
| A player's steals and an opponent's turnovers | 0.061 | 0.062 |
| Minutes of 30+ minute players, 30+ point games against games within 6 | -5.9 | -6.2 |
| Games in overtime | 4.0% | 4.5% |

Once minutes are known, one player's stats are close to independent in real games too: the largest link except threes and points is 0.08. Minutes and the team are what ties a box score together.

Replay of 14 game days (Dec 10 to 23, 2026), 95% ranges with days drawn again:

| | Players alone | Whole box scores | Should be |
|---|---|---|---|
| Real game total inside the middle 80% (126 games at most) | 91.6% (86.1 to 96.5) | 82.2% (72.7 to 90.1) | 80% |
| Real team total inside the middle 80% | 89.7% (86.1 to 93.8) | 78.5% (74.6 to 83.4) | 80% |
| Score of game totals | | 3.7% better (1.4 to 5.7) | |
| With props (1,522): inside Floor to Ceiling | 79.5% | 79.3% | 80% |
| Without props (1,328): inside Floor to Ceiling | 78.1% | 78.6% | 80% |
| Whole-spread score, with / without props | | 0.1% better, both ranges include zero | |

- Cash % on 10 uploaded double-ups (7 days, every real entry): the same, -0.01 percentage points of its lead over guessing (-0.34 to +0.31).

## Consequences
- **Better for totals, not for single players.** Floor, Median and Ceiling are as good as before, not better. No gain in Cash % is proven.
- Scorecard days are scored again (`METHOD` 3); game and team totals there come straight from the simulated games.
- A refresh takes about 0.25 seconds longer per game.
- Runs saved before this lack `box_sim_inputs`: their games keep the fitted correlations.
- The simulation does not say who missed a shot, and plays no fouls or defensive matchups. Shot misses are kept per team, only so that rebounds, steals and blocks have something to come from.
- Where a team is projected for more than 241.5 minutes, its simulated minutes add up to that sum, not 240. Fixing that is a change to the projections.
- Real scores of two opponents move together a bit less (0.21) than simulated ones (0.28).
- To check again: the scripts in `research/box_sim` (`facts.py`, then `realism.py`, `replay.py` + `report.py`, `cash_check.py`).
