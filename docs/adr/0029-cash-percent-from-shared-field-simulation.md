# Cash % comes from playing each lineup against a simulated field; ranges are fitted per player around the market median

The Owner wants each optimizer lineup's chance of cashing (2026-12-21). It covers double-ups and 50/50s, NFL and NBA Classic. The lineup and the ownership field simulation's opponent lineups (ADR 0030) are scored in the same simulated games, so a popular player's big night lifts both. A fixed cash line from past contests was rejected: it ignores that overlap, and the Owner's NFL cash lines ranged from 136 to 163.

> Amended by ADR 0040: a multi entry contest is played against the multi entry field.
>
> Amended by ADR 0048: NFL players of one game come from whole simulated games; the fitted correlations are kept for older runs.

## Decisions
- **Ranges first.** Each stat's spread is a blend of the player's own history, his position and everyone, weighted by what predicts held-out games. Purely personal spreads were rejected: a split-half check found a clear personal pattern in NBA minutes (0.72) and points (0.50) and NFL passing yards (0.63), but almost none in rebounds (0.02).
  Fitted (2026-12-21): once a player's average level is accounted for, his own history helps NBA minutes and points
  and NFL carries, pass attempts and yards per carry or catch; for everything else it adds little or nothing. A stat
  changes only when it beats the old range on seasons left out by more than two standard errors: NBA turnovers and NFL
  yards per completion did not and keep the old one.
- **The market's 50/50 point stays fixed.** When a stat's spread changes, its mean is solved again from the same fair price, so projections can move. Keeping the mean and letting the median drift was rejected because the median is what the price states.
- **Players in the same game move together** by amounts measured on past box scores, in the Cash % simulation only.
- **A tie at the cash line counts as the share of the prize it pays**, so Cash % and expected profit agree.
- **Before lock only**, and every player in the lineup is assumed to play; tagged players get a warning.
- **It never changes which lineups are built** (ADR 0010). Amended by ADR 0049: only when the Owner picks "Optimize for: EV".

## Consequences
- "Not proven yet" stays until, per sport, 10 slates predicted before lock beat guessing the paid share for every lineup, and lineups given 60% cash about 60% of the time within the margin of error. A contest is one slate, however many entries it has.
- Build order: ranges, ownership field, players moving together, Cash % on the page.
