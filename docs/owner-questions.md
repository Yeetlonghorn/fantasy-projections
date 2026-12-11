# Questions for the Owner (NBA build)

Everything below is already built with a temporary answer (shown as **Now:**), so the site works today.
Answer any of them by commenting on the GitHub issue listed, or tell Claude. Details are in each issue's "BLOCKED" comment.
Most are numbers the backtest will eventually judge: the Backtest page says "Not proven yet" until 10 game days are scored.

## Do these first (quick yes/no)

- [ ] **DraftKings block counts as a successful refresh?** (#9) When DraftKings blocks a download, "last updated" still moves forward, because blocks are normal on your network. **Now:** yes.
- [ ] **When does "last updated" move forward?** (#10) **Now:** unless the odds step or the projections step failed. Other failures show as "Problem: ..." next to the time.
- [ ] **Allow edits to `tests/test_nba_draftkings.py`?** (#9) A permission rule blocked it, so three #9 review fixes (DraftKings salaries and slates) still have no tests. `tests/test_api_nba.py` was blocked too but has been edited since, so only this file is left.
- [ ] **Add the NBA teams module to CLAUDE.md?** CLAUDE.md says teams go through `fp.teams.norm_team`. NBA uses `fp/nba_teams.py`.
- [ ] **What rule should change a default setting?** (backtest) **Proposal:** at least 10 scored game days, the variant beats the same-settings re-run on most days with a range that excludes zero, and the daily box-score fit (per-stat rates, ADR 0016) or the implied-minutes weight fit points the same way.

## How projections are built

**Market math (#4)**
- [ ] **Stats with no prop** (most players have no steal, block or turnover prop): **Now:** filled from rates × minutes. Alternative: leave them blank.
- [ ] **Prop distribution sizes:** **Now:** points 20, rebounds 25, assists 20, threes 40, combos 22–25; Poisson for steals, blocks and turnovers. For example, points 24.5 at -110/-110 gives a mean of 25.1.
- [ ] **Team points:** **Now:** team-score spread 12. When a team total is missing, total/2 ± spread/2.
- [ ] **Circa:** RotoWire has no Circa NBA player props, so Circa's 3× weight applies only to game lines. OK?

**History and rates (#5)**
- [ ] **Backfill range:** **Now:** this season plus the 3 before (2023-24, 2024-25, 2025-26). ADR 0016's rate fit uses 2024-25 on; 2023-24 still feeds the rates, at season decay 0.4–0.8 cubed. Keep 3 back seasons?

**Minutes (#6)**
- [ ] **Prop weights for implied minutes:** **Now:** points, rebounds and assists 1; threes 0.5; steals, blocks and turnovers 0.25. Points lines rise with usage (a star teammate OUT), which now reads fully as more minutes. A daily fit on the Backtest page scores other weight sets against actual minutes and recommends a change after 14 game days. Change now (for example points at half weight), or wait for the fit?
- [ ] **Points scaling for players without props:** **Now:** only their points and threes move toward what's left of the team's implied points after prop players, at half strength, capped at ±15%. Prop players are never scaled.

**Injuries (#7)**
- [ ] **Which statuses take minutes away?** **Now:** only OUT. Alternative: scale by RotoWire's play probability (0/25/50/75/100%).
- [ ] **Pulled props warning:** **Now:** shown any time on the game day, not only near tip-off.
- [ ] **Just-traded players:** **Now:** a traded player listed as a RotoWire starter gets this season's recent minutes from any team. A traded player who is not a starter and has no props gets 0 minutes until he plays a game for his new team. Give him his old team's minutes instead?
- [ ] **Other days:** RotoWire's lineups for tomorrow are for subscribers only, so other days use Sleeper only. OK?

**Simulation (#8)**
- [ ] **Minutes spread:** **Now:** ±6 minutes for everyone (it matches about 29,000 past games). Larger for players without props or questionable players?
- [ ] **Stats move together only through minutes:** **Now:** no extra points/rebounds/assists link. OK?
- [ ] **Questionable players:** add a chance they sit? **Now:** no.
- [ ] **Draws:** **Now:** 5,000 per player, seeded so reruns match. Floor, Median and Ceiling are the 10th, 50th and 90th percentiles.

## Smaller follow-ups (no decision needed, just know)

- Importing a Showdown salary file gives "no feasible lineups".
- Late swap is now the optimizer's Swap time menu: players in games before the swap time are left out unless locked. There is no DraftKings entries-file import, so you lock your held players and swap on DraftKings by hand.
- NFL page (bug from before this build): Download CSV runs the optimizer again, so with randomness on, the file can differ from the lineups on screen. Fix it?
- Two DraftKings names need alias rows: Alexandre Sarr (Alex Sarr) and EJ Harkless (Elijah Harkless).
- The header's Import button wraps to a second row on narrower screens.
