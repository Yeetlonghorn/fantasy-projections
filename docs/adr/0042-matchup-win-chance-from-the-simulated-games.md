# Matchup win chance comes from the games the projections already simulate

> Amended by ADR 0048: NFL games are simulated whole, so starters of one game (kickers too) are already in the same games.

The Owner asked for the chance to beat this week's opponent once an ESPN league is synced (2026-12-25).

## Decisions
- **Same games, no new projection.** Each starter still to play uses the league points of his own simulated games, the ones behind his projection, Floor and Ceiling. Players of one NFL game move together as in Cash % (ADR 0029), across both fantasy teams. Those links were fitted on DraftKings points; here they only order the simulated games. Kickers and individual defenders move alone.
- **Both lineups are the ones set on ESPN at the last sync.** The opponent's empty spots, byes and Outs count as 0 and are named, because the opponent may still fix them.
- **Finished games count ESPN's points. A game being played counts the projection from before kickoff**, and the page names those players. We have no model of the rest of a game, and points so far without one would be a guess.
- **Matchups of several weeks show the chance to lead after this week.** Later weeks have no projections, so a chance to win the whole matchup would be made up.
- **A tie counts half.** Leagues' own tie rules are not read.
- **"Not proven yet" is not on the page** (Owner, 2026-12-26; it was until then). It still holds until enough saved matchups have been scored, and `docs/status/league.md` says so. Every sync saves the chance for each kickoff to come.
