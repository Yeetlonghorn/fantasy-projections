# Every measure has three fixed levels, scored on a scorecard; every price download is kept

The Owner wants a very strict standard for the projections ("Vegas level", 2026-12-23) and a page that says how far away we are. The full tables, first numbers and reasons are in `docs/plans/vegas-level-scorecard.md`. This work measures. It changes no projection, range, ownership or Cash % number.

## Decisions
- **Three levels: Solid, Pro, Met.** Met is the last one. Two levels, and one goal with a "Close" label, were tried and rejected by the Owner.
- **Levels are fixed before scoring.** A level changes only with the Owner's approval, and the page keeps the date it was set.
- **Labels.** Fewer than 10 slates is "Not enough data" (100 for "lineups given 60% really cash"). Solid and Pro go by the number itself. Met needs the whole 95% range inside the Met level, so a lucky week can't earn it. "So many of 10" rows go by the last 10 slates. Short of Solid is "Not yet". A level can be lost again when new slates come in. An area shows the lowest level among its measures.
- **Ranges are worked out by slate**, because players on one night share the same luck: slates are drawn again with repeats and the measure is worked out on each draw.
- **Props-off test.** Players with props get their numbers from the sportsbooks, so scoring those scores the books. We also hide every player prop, project the slate with team totals still on, and compare with the closing prices and the results.
- **Score ranges are tested on the whole spread**, not only at Floor and Ceiling. Ties with the simulated spread are split evenly, because many bench players score exactly 0. Players with props who did not play are left out (their spread is "if he is active"). Players without props keep their zeros.
- **Ownership is scored against the real field**, because Cash % also depends on projections and ranges and needs about 100 slates. Field strength is its own measure: contests with nearly equal misses on popular players had Cash % errors of 2 and 16 points.
- **NFL is scored by week, from week 14.** Volume (pass attempts, carries, targets) takes the place of minutes. Groups are "mostly from props" (half or more of the projection from markets) and "mostly from our own numbers". NFL ranges are "if he is active" for everyone, so a player who did not play is left out of both, and so is one projected for nothing. A player on the field without a stat scored a real 0 and counts. Rushing rates and catches per target are not scored: no book we read prices carries or targets.
- **The first 10 uploaded contests don't count.** The ownership settings were tuned on them. Contests from then on are scored only from numbers saved before lock, and only with 50 or more entries.
- **Every RotoWire props and odds response is kept**, compressed and time-stamped, under `data/raw/*/history/`. The databases keep only a game's last prices before it starts, so a slate with several start times lost the prices it had at its lock.

## Consequences
- The NFL volume and rates levels start as the NBA rates levels (2%, 1%, 0.5%). The first props-off numbers (weeks 14 and 15: pass attempts +4.3%, carries +27.3%, targets +13.1%) are in; the Owner has not confirmed or changed the levels yet.
- The minutes, rates and ownership levels were set by judgment from the first gaps measured. They are not published industry standards.
- The price copies are about 0.03 MB (odds) to 0.5 MB (props) each, about 10 MB on a full NBA game day. Days before 2026-12-23 cannot be replayed.
- `cash_eval`'s NBA "today" re-run used prices that the refreshes had already replaced, so its published number is unreliable. It is removed.
