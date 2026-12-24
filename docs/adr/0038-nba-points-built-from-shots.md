# NBA points are built from threes, twos and free throws, not one curve

Since the player ranges (ADR 0029) players with props were projected about 1 minute too high and the bench too low. A prop gives the middle of a player's points; the average above it depends on the shape of the curve. The one curve fitted for points had the right width but too long a high side, so averages came out 2.2% too high. Higher points read as more minutes, and the bench lost them. The Owner asked to fix this rather than remove the ranges (2026-12-24).

## Decisions
- **Points = 3 x threes + 2 x twos + free throws**, each its own count given his minutes, mixed as in his own past games. The price solver and the simulation use the same shape, so half of the simulated games still land over a 50/50 line.
- **Going back to the ranges before Dec 21 was rejected.** It removes more of the lean, but the bench's average miss gets 0.13 points worse and too many games fall outside Floor and Ceiling.
- **A player's own points range is gone.** How much he relies on threes and free throws now decides his width; it predicts held-out games better.
- Fitted on box scores and judged on seasons left out, never on the 13 days it was then checked on.

## Consequences
- It fixes the average, about a third of the extra minutes, not all of them. The rest sits in how a team's minutes are made to fit its total (ADR 0019), which this does not touch.
- Stored runs keep the curve they were made with.
