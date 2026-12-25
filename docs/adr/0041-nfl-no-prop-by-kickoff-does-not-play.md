# NFL: no prop by kickoff means he does not play

The Owner asked for this build on 2026-12-25. In weeks 14 and 15 the site projected 394 running backs, receivers and tight ends who had no prop from any book at kickoff. 390 of them did not play. We had given the 394 a total of 265 DraftKings points, 135 carries and 179 targets.

**The rule** (`fp/model/no_props.py`). From 12 hours before his game, a RB, WR or TE without a prop from any book is projected as not playing: no volume, 0 points. What he had goes to his teammates through the existing usage split.

- It runs for a team only when at least 5 of its RB, WR, TE and QB have a price fetched in the last 2 hours. If props fail to load, nothing changes.
- Quarterbacks, kickers, defenses and IDP are not covered. No prop is normal there.
- It is not an injury status. The page shows NO PROPS next to his name, and the injury tag stays as it is. `fp_projections.no_props` = 1 marks him in the run.
- It wins over ADR 0028: last week's Out with no news is projected as playing only until this rule starts.
- The optimizer never picks him, unless the Owner locks him. He stays at 0 points, and Cash % counts him as 0. The NFL site has no other manual setting for a player.
- A prop whose name we could not match to a player may be his. Anyone on that team with the same last name is left alone. This was not in the request. It is there because it happened: in week 15 Zonovan Knight's props said Bam Knight, and the last run before kickoff had no price for him. He scored 3.4. That nickname is known now, the next one is not. No prop in weeks 13 to 16 is unmatched today, so the check changed nothing in the replays.
- When a price for him appears, the next run projects him as usual.

**Why 12 hours.** The test was: the earliest time at which at least 95% did not play in every week, with every later time passing too. Counted from the runs the site saved (`python -m fp.model.no_props_check`), only for teams where the rule would have run:

| Hours before kickoff | Week 14: teams counted | No prop | Played | Did not play | Week 15: teams counted | No prop | Played | Did not play |
|---|---|---|---|---|---|---|---|---|
| 24 | 28 of 30 | 191 | 16 | 91.6% | 32 of 32 | 220 | 13 | 94.1% |
| 12 | 24 of 30 | 154 | 5 | 96.8% | 30 of 32 | 194 | 3 | 98.5% |
| 6 | 28 of 30 | 179 | 6 | 96.6% | 32 of 32 | 206 | 3 | 98.5% |
| 3 | 28 of 30 | 177 | 3 | 98.3% | 32 of 32 | 207 | 2 | 99.0% |
| 2 | 30 of 30 | 190 | 3 | 98.4% | 32 of 32 | 207 | 2 | 99.0% |
| 1 | 30 of 30 | 190 | 3 | 98.4% | 32 of 32 | 208 | 2 | 99.0% |
| Last run before kickoff | 30 of 30 | 188 | 3 | 98.4% | 32 of 32 | 207 | 2 | 99.0% |

A team is not counted when the site had no run in the 2 hours before that time.

One of the two in week 15 is Knight, whose props match now. That leaves 4 of 394 at kickoff:

| Player | Our points before | His points |
|---|---|---|
| J. Michael Sturdivant, GB, week 14 | 0.5 | 0.0 |
| Jalen Cropper, NO, week 14 | 0.2 | 0.0 |
| Devin Singletary, NYG, week 14 | 1.5 | 1.3 |
| Jalen Cropper, NO, week 15 | 0.1 | 0.0 |

**What it changes**, weeks 14 and 15 replayed at kickoff, 62 team games. Ranges are 95%, team games drawn again.

| | Players | Average miss before, after | Squared miss before, after |
|---|---|---|---|
| Left out by the rule, DK points | 394 | 0.670, 0.003 | 0.650, 0.004 |
| Everyone else who played, DK points | 746 | 3.875, 3.919 (+0.024 to +0.065) | 31.58, 31.51 (-0.25 to +0.14) |
| Same, carries | 746 | 0.871, 0.895 (+0.013 to +0.037) | 4.12, 4.15 (-0.01 to +0.06) |
| Same, targets | 746 | 1.253, 1.260 (-0.005 to +0.018) | 3.27, 3.25 (-0.05 to +0.02) |
| Everyone we projected, DK points | 1,191 | 2.678, 2.493 (-0.201 to -0.168) | 20.03, 19.79 (-0.35 to -0.12) |

The teammates' average miss grows by 0.04 points, and the range leaves out zero. Their squared miss does not change by an amount we can tell from zero. Their total points move toward the real one: 5,293 before, 5,430 after, 5,495 real. So do their targets: 1,876, 1,915, 1,924. Their carries go from 18 too few to 19 too many: 1,679, 1,716, 1,697.

**The rule is on.** The build was to be the default only if teammates got no worse, or after reporting that they did. The Owner saw these numbers on 2026-12-25 and chose on. `DEFAULT` in `fp/model/no_props.py` holds it; `python -m fp.model.no_props off` (or `on`) sets it for one database, in `app_settings`.

## Consequences
- ADR 0017 asks for 10 scored game days before a default changes. This is two weeks. The Owner knew the evidence was thinner and asked for the build anyway.
- Between 12 hours and kickoff a player whose props come late is at 0 for a while. In week 14 Isiah Pacheco had no prop 5 hours before kickoff, had one by 4 hours, and scored 8.7.
- A star whose props are taken down on game day goes to 0 as well.
- Runs from before this have no mark and are scored as before. The scorecard's props-off test puts marked players back in when prices are hidden, because without prices nobody could have known. A marked player who did play counts in the range scores as our miss.
- `no_props_check` scores today's method and the rule side by side for every finished week, whichever is on.
