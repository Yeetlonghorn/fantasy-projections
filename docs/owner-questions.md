# Questions for the Owner (NBA build)

Everything below is already built with a temporary answer (shown as **Now:**), so the site works today.
Answer any of them by commenting on the GitHub issue listed, or tell Claude. Details are in each issue's "BLOCKED" comment.
Most are numbers the backtest will eventually judge: the Backtest page says "Not proven yet" until 10 game days are scored.

## Do these first (quick yes/no)

- [ ] **DraftKings block counts as a successful refresh?** (#9) When DraftKings blocks a download, "last updated" still moves forward, because blocks are normal on your network. **Now:** yes.
- [ ] **When does "last updated" move forward?** (#10) **Now:** unless the odds step or the projections step failed. Other failures show as "Problem: ..." next to the time.
- [ ] **Faster refreshes before later games?** (#10) The 10-minute refreshes cover only the first tip of the day. **Now:** later tips stay on 30 minutes.
- [ ] **Allow edits to two test files?** (#9) A permission rule blocked edits to `tests/test_nba_draftkings.py` and `tests/test_api_nba.py`, so three #9 review fixes have no tests yet.
- [ ] **Add the NBA teams module to CLAUDE.md?** CLAUDE.md says teams go through `fp.teams.norm_team`. NBA uses `fp/nba_teams.py`.
- [ ] **What rule should change a default setting?** (#14) **Proposal:** at least 10 scored game days, the variant beats the same-settings re-run on most days with a range that excludes zero, and the history-only season-weight fit points the same way.

## How projections are built

**Market math (#4)**
- [ ] **Stats with no prop** (most players have no steal, block or turnover prop): **Now:** filled from rates × minutes. Alternative: leave them blank.
- [ ] **Prop distribution sizes:** **Now:** points 20, rebounds 25, assists 20, threes 40, combos 22–25; Poisson for steals, blocks and turnovers. For example, points 24.5 at -110/-110 gives a mean of 25.1.
- [ ] **Team points:** **Now:** team-score spread 12. When a team total is missing, total/2 ± spread/2.
- [ ] **Circa:** RotoWire has no Circa NBA player props, so Circa's 3× weight applies only to game lines. OK?

**History and rates (#5)**
- [ ] **Season weights:** **Now:** this season 1, last season 0.5, then 0.25, then 0.125. On box scores alone, faster decay (about 0.15 per season) did slightly better (+0.6%). Not applied.
- [ ] **Recent minutes:** **Now:** average of the last 5 games played.
- [ ] **Backfill range:** **Now:** this season plus 2023-24, 2024-25 and 2025-26.
- [ ] **Low-minute players:** pull small samples toward their position's average? **Now:** no.

**Minutes (#6)**
- [ ] **Market vs recent minutes blend:** **Now:** 0.7 toward the market, less for thin history.
- [ ] **Prop weights for implied minutes:** **Now:** points, rebounds and assists 1; threes 0.5; steals, blocks and turnovers 0.25.
- [ ] **Team minutes target:** **Now:** 241.5 (240 plus a 6% overtime chance).
- [ ] **Fill limits for players without props:** **Now:** 0.5× to 1.5× their recent minutes, at most 40 minutes. A team is flagged outside 0.67×–1.5×.
- [ ] **Points scaling:** **Now:** only points and threes move toward the team's implied points, at half strength, capped at ±15%.

**Injuries (#7)**
- [ ] **Which statuses take minutes away?** **Now:** only OUT. Alternative: scale by RotoWire's play probability (0/25/50/75/100%).
- [ ] **Where an OUT player's minutes go:** **Now:** half to teammates at his position, half to all teammates without props.
- [ ] **Pulled props warning:** **Now:** shown any time on the game day, not only near tip-off.
- [ ] **Just-traded starters:** **Now:** they use this season's recent minutes from any team.
- [ ] **Other days:** RotoWire's lineups for tomorrow are for subscribers only, so other days use Sleeper only. OK?

**Simulation (#8)**
- [ ] **Minutes spread:** **Now:** ±6 minutes (it matches about 29,000 past games). Larger for fill or questionable players?
- [ ] **Stats move together only through minutes:** **Now:** no extra points/rebounds/assists link. OK?
- [ ] **Questionable players:** add a chance they sit? **Now:** no.
- [ ] **Draws:** **Now:** 5,000 per player, seeded so reruns match. Floor, Median and Ceiling are the 10th, 50th and 90th percentiles.

**Tuning (#14)**
- [ ] **Count 2024-25 in the season-weight fit?** About a third of 2023-24 rows don't match current players. **Proposal:** report every season, decide on 2025-26 and 2026-27.
- [ ] **One rule for recent minutes?** **Now:** players with props use this season's last 5 games, and the rest use the team's last 5 games.

## Smaller follow-ups (no decision needed, just know)

- Importing a Showdown salary file gives "no feasible lineups".
- Late swap has no DraftKings entries-file import; you swap by hand.
- NFL page (bug from before this build): Download CSV runs the optimizer again, so with randomness on, the file can differ from the lineups on screen. Fix it?
- Two DraftKings names need alias rows: Alexandre Sarr (Alex Sarr) and EJ Harkless (Elijah Harkless).
- The header's Import button wraps to a second row on narrower screens.
