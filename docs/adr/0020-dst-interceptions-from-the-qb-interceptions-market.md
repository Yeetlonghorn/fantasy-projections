# DST interceptions come 100% from the opposing QB's interceptions market

Before this, a DST's expected interceptions were a league prior scaled by the opponent's implied total (0.75 x (1 + 0.03 x (22.5 - implied))), blended 70/30 with the defense's own last 6 games. Nothing about the quarterback it faces entered, except through the implied total.

The Owner decided (2026-12-13): the interceptions market sets 100% of a DST's interception points.

## How
- After every offense is allocated, each DST looks up the opposing team's starting QB (the starter `usage.allocate_team` picks: passing props > DK salary > recent attempts) and takes his `pass_int` prop consensus (`market_consensus`: de-vigged, book-weighted, Poisson line -> mean) as `def_int`. Source `market`, n_books = his books.
- No `pass_int` prop for the opposing starter (off the board, Questionable, no lines yet): the old model, unchanged.
- The simulation is unchanged: INTs are Poisson around the mean, scaled per draw by the points-allowed multiplier (mean 1).
- `fp_projections.market_share` for a DST = INT points / (sum of |stat points| + |expected points-allowed points|). It was always 0 before.

## Consequences
- Week 14 2026 (28 DSTs, all with a prop): mean INTs 0.77 model -> 0.72 market; DK change -0.92 (TB vs BAL) to +0.41 (PHI vs IND).
- The prop covers only the starter. INTs thrown by a backup who comes in mid-game, or on trick plays, are not counted, so the mean runs a little low (a few percent).
- Not backtested: there are only 2 weeks of props. The method can be checked once NFL backtesting exists (`docs/backlog.md`).
