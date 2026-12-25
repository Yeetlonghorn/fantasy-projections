# The entry plan picks how often to play each built lineup, by long-run bankroll growth or by the user's own limit

The Owner asked whether several lineups reduce variance in double-ups and 50/50s, and when that is worth the lower expected profit (2026-12-23). Cash % (ADR 0029) judges each lineup alone, so it cannot say. The entry plan counts, on the same simulated nights, how often the built lineups win and miss together.

> Amended by ADR 0040: single or multi entry is chosen in the Cash % panel and also picks the simulated field.

## Decisions
- **Single entry**: the lineup with the highest expected profit, or skip the contest when none beats break-even.
- **My bankroll**: the counts with the highest expected profit - variance / (2 x stake x bankroll), the Kelly growth rule. Fewer entries than allowed, or none, is a valid answer: a small bankroll calls for fewer entries before it calls for more lineups. It never costs more than the bankroll.
- **Half stake by default** (a quarter and the full stake are the other settings), because a Cash % that is too high would make the full rule enter too much.
- **My own choice** ignores the bankroll and plays all the entries: the smallest swing within a limit on the expected profit given up, set with a slider. Its far end is the smallest swing that is not expected to earn less than an even split; without that floor it filled up with the weakest lineup, because one that nearly always misses swings little. The Owner wants someone with a big bankroll to be able to prefer calmer nights. A fixed limit as the only rule was rejected.
- **NBA gets the bankroll plan too** (Owner, 2026-12-23), although its Cash % beat a simple guess in only 2 of 6 past contests. Holding it back until NBA Cash % shows skill was the first plan; the page warns instead.
- **Counted, not modeled**: no assumed correlation between lineups. The user's own entries do not compete with each other in the nights, so the page warns above 10% of a contest.
- **A lineup with a player who scores 0** (OUT, or no simulated numbers) is never entered: it nearly always misses, which looks like a small swing.
- **It only chooses among built lineups** (ADR 0010, 0029).

## Consequences
- The last plan of each way to decide is saved before lock with the Cash % it came from, so both can be scored later. No plan has been scored yet.
- The simulated nights stay in the server's memory for the last few requests; after a restart, or when someone is newly ruled OUT, Cash % is worked out again first.
