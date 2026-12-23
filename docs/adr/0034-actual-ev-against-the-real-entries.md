# Actual EV plays the Owner's entries against the lineups really entered

The Owner wants each finished contest to show what the entries were worth given the real ownership (2026-12-23). The uploaded results file (ADR 0026) holds every entry's lineup, so those lineups are the opponents. Drawing lineups to match the "% Drafted" column was rejected: it loses which players were drafted together, which the file has exactly.

## Decisions
- **Same simulated games as Cash %** (ADR 0029). The actual scores are never used: they would turn EV back into the result.
- **Each player's last projection before his own game**, because the lineups in the file are the final ones, after late swaps.
- **Double-ups, 50/50s and contests paying one place need nothing extra.** DraftKings' files give the prize pool and the places paid, not what each place wins. For any other contest the Owner types the payouts in (Owner request, 2026-12-23); they are never guessed. They are refused unless they have DraftKings' number of places paid and add up to its prize pool, which catches typing mistakes. A contest with the same name, prize pool and places paid as an earlier one gets that one's payouts filled in as a suggestion, and the Owner still saves them.
- **Contests with typed payouts get 20,000 simulated nights** (4,000 otherwise, fewer than 20,000 above 10,000 entries for time), because their EV hangs on rare big wins. The leftover luck of the simulation is shown as ±, two standard errors. They have their own total and never count toward the 10 slates.
- **All or nothing.** No EV when entries are missing from the file, the slate wasn't saved, or nothing was projected before lock. A drafted player who was ruled out or had no projection scores 0 and is named with his ownership.
- **Older slates** (before simulated numbers were saved, 2026-12-22) are simulated again from their saved averages, and refused if that does not reproduce the mean and Ceiling the site showed.
- Worked out on request and saved (`contest_ev`); uploading the results file again drops it.

## Consequences
- It is only as good as our projections. The optimizer picks the players our projections like most, so the same errors that got a player picked also raise his EV: expect it to be too high.
- "Not proven yet" shows until it covers 10 slates per sport, as for Cash % (contests that start together are one slate). Contests with typed payouts always say not proven: the check so far only covers cashing in double-ups, and saved simulated numbers stop at a player's top 1% of games, which matters most for first places. Ten slates are also far too few to call the gap between EV and profit luck.
