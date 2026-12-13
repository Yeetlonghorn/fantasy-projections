# DST sacks from the defenders' sack props

Before this, a DST's expected sacks came only from the fitted model (ADR 0021): the opponent's implied total, the defense's own sacks and the opponent's sacks taken over the last 6 games. No market entered.

The Owner decided (2026-12-13) to build team sacks from the per-defender sack props. No feed we use, and no odds API we checked (The Odds API, SportsGameOdds), carries a team sacks or QB sacks-taken market; RotoWire carries per-defender sack props from up to 9 books.

## How
- RotoWire's `sack` market is now ingested as the extra market `def_sacks`. FanDuel and DraftKings also quote a yes-only "to record a sack" bet, which RotoWire shows as a 0.25 line with no under: it is stored as a 0.5 line, de-vigged with an assumed 7% hold (the same assumption as anytime TD).
- Each defender's mean = the usual consensus (de-vigged, book-weighted, Poisson line -> mean).
- Books list only 2-5 defenders a team (101-132 defenders on 28 teams in week 14), so the team number is built up (`fp/model/dst_sacks.py`):

  `team sacks = c x sum(listed defenders' prop means) + model sacks x (1 - share)`

  - **share**: the listed defenders' part of their team's sacks. Each defender's sacks per game over his last 17 appearances (any team; nflverse `def_sacks`, a new `player_week_stats` column), shrunk toward the slate's average listed-defender rate by 4 games, divided by the team's sacks per game over its last 17 games; capped at 0.85.
  - **c**: one factor per slate, so that the market part sums to what the model gives the same defenders (`sum(model x share) / sum(props)`). Prop means run high: half sacks can cash an over 0.5, and the yes-only hold is assumed. So the fitted model sets the slate's level, and the market decides which teams get more or fewer.
  - The model keeps defenders with no line, and every team without sack props. With props for fewer than 6 teams (a late run with one game left), no market sacks: c would be too noisy.
- The simulation is unchanged: sacks are Poisson around the new mean, scaled per draw by the bad-day multiplier.
- `stat_projections` source for sacks = `market` (n_books = the most books on any of the team's defenders). `fp_projections.market_share` counts only the market part of sack points (market part / mean), plus INT points as before.

## Consequences
- Week 14 2026 (28 un-frozen DSTs, all with sack props; c = 0.997): sacks −0.48 (ATL) to +0.63 (PIT), slate mean unchanged at 2.45, spread across teams 0.41 -> 0.39. DK mean −0.48 to +0.63. DST market_share about 0.2 -> 0.3-0.55.
- All 132 week-14 sack-prop defenders matched a player id.
- Players' sacks history counts only games where nflverse has a row for them (games with any stat), so a defender's rate runs slightly high. Because c rescales the slate, this matters only between teams.
- Not backtested: only week 14 has a full sack-props page (week 13's was saved after most games). c, the share shrinkage and the 17-game window are judgment calls, to be checked once the NFL backtest exists (`docs/backlog.md`). Props must be fetched close to lock every week for this to work.
