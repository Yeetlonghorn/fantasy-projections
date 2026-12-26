# The optimizer can build for EV in a double-up or 50/50, next to projected points

The Owner asked on 2026-12-25 to choose between optimizing for EV and for projection. Until now nothing but projected points decided which lineups are built (ADR 0010, 0029).

## Decisions
- **EV is the expected profit the Cash % box already shows**: prize x Cash % - fee, in the contest set there. One definition, so the cards show what the build aimed for. With a flat prize the best EV is the best Cash %.
- **Double-ups and 50/50s only.** GPP EV needs the payout of every place and a GPP field. We only have a guess at that field (ADR 0035), so it is left out and the page says so.
- **Projection stays the default** (ADR 0010): the replay below shows no gain that would justify a change.
- **Same rules, one copy.** The optimizer builds each lineup as before. Then players are swapped, one or two at a time, while that raises the chance to cash, checked against the optimizer's own table of rules. It also starts from the best lineups of the simulated field. Writing the rules a third time (after `fast_solver.js`, since removed) was rejected.
- **It is a search, not a proof.** A better lineup may exist.
- **Built on other simulated games than the ones shown.** 10,000 games pick the lineup, 4,000 different ones give its Cash %. Judging on the same games would reward luck.
- **Randomness is off** when building for EV. It moves lineups away from the best on purpose. (Removed for both builds on 2026-12-26 at the Owner's request, with Min salary.)
- **A Questionable NBA player sits out in 37% of the games** while the optimizer counts him at 63% (ADR 0046). The Cash % on the card still assumes he plays.

## Evidence
Replay of the 14 uploaded double-ups (12 slates), with what the site had before lock and no randomness (`fp/dfs/ev_eval.py`). Averages, with the lowest and highest contest:

| | One lineup, NFL (4) | One lineup, NBA (10) | Ten lineups, NFL (4) | Ten lineups, NBA (10) |
|---|---|---|---|---|
| Change in Cash % points, new simulated games | 0.0 | +0.6 (0.0 to +3.2) | +0.0 (-0.1 to +0.2) | +0.2 (-0.5 to +1.2) |
| Really cashed, projection | 1 of 4 | 3 of 5 | 17 of 38 | 36 of 54 |
| Really cashed, EV | 1 of 4 | 4 of 7 | 17 of 39 | 33 of 55 |

These runs are from before NFL games were simulated whole (ADR 0048); with those games EV has only been tried on one open slate, where it built nearly the same lineups again.

The results files have points only for drafted players, so lineups with anyone else are left out of the last two rows. In a double-up the lineup with the most points is close to the one most likely to cash, so the two builds are nearly the same. Not proven.

## Consequences
- Before lock only, like Cash %. Late swap builds stay on projection.
- Any change to the field or to how players move together (ADR 0030, 0043, 0048) now also changes EV lineups.
