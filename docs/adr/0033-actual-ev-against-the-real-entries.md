# Actual EV plays the Owner's entries against the lineups really entered

The Owner wants each finished contest to show what the entries were worth given the real ownership (2026-12-23). The uploaded results file (ADR 0026) holds every entry's lineup, so those lineups are the opponents. Drawing lineups to match the "% Drafted" column was rejected: it loses which players were drafted together, which the file has exactly.

## Decisions
- **Same simulated games as Cash %** (ADR 0029). The actual scores are never used: they would turn EV back into the result.
- **Each player's last projection before his own game**, because the lineups in the file are the final ones, after late swaps.
- **Double-ups and 50/50s, plus contests paying one place.** DraftKings' files give the prize pool and the places paid, not what each place wins, so a GPP's EV would be a guess. It needs a payout table first.
- **All or nothing.** No EV when entries are missing from the file, the slate wasn't saved, or nothing was projected before lock. A drafted player who was ruled out or had no projection scores 0 and is named with his ownership.
- **Older slates** (before simulated numbers were saved, 2026-12-22) are simulated again from their saved averages, and refused if that does not reproduce the mean and Ceiling the site showed.
- Worked out on request and saved (`contest_ev`); uploading the results file again drops it.

## Consequences
- It is only as good as our projections. The optimizer picks the players our projections like most, so the same errors that got a player picked also raise his EV: expect it to be too high.
- "Not proven yet" shows until it covers 10 slates per sport, as for Cash % (contests that start together are one slate). Ten slates are also far too few to call the gap between EV and profit luck.
