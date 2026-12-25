# Questions for the Owner (NBA build)

All answered on 2026-12-11 ("all suggestions"). New questions go at the top of this file.
Most answers keep the temporary number until the backtest has 10 scored game days (the Backtest page says "Not proven yet" until then). After that, a default changes only by the rule in answer 5.

## Answers (2026-12-11)

**Quick yes/no**
1. **DraftKings block counts as a successful refresh:** yes, plus a note on the Rankings and NBA Optimizer pages when the slates on screen were saved before a block. *Built.*
2. **"Last updated" moves forward** unless the odds or projections step fails. *Unchanged.*
3. **Edits to `tests/test_nba_draftkings.py`:** allowed. The #9 review fixes now have tests. *Built.*
4. **CLAUDE.md:** teams go through each sport's teams module (NFL `fp.teams.norm_team`, NBA `fp.nba_teams.norm_team`). *Done.*
5. **Rule to change a default setting:** at least 10 scored game days; the variant beats the same-settings re-run on most days with a range that excludes zero; and the history fit (per-stat rates or implied-minutes weights) points the same way. The Owner approves each change (ADR 0017).

**Market math**
6. **Stats with no prop:** keep filling them from rates × minutes (greyed on the page).
7. **Prop distribution sizes:** keep; refit from Floor-Ceiling coverage once the backtest has data.
8. **Team-score spread:** keep 12.
9. **Circa 3× on game lines only:** OK.

**History**
10. **Backfill range:** keep this season plus 3 back.

**Minutes**
11. **Prop weights for implied minutes:** fitted on box scores now (2026-12-12, ADR 0018); the props fit (14 game days) is the check.
12. **Points scaling for players without props:** keep (half strength, ±15%).

**Injuries**
13. **Doubtful counts as OUT** (setting `out_statuses`). Questionable is handled by answer 19. *Built.*
14. **Pulled-props warning:** any time on the game day. *Unchanged.*
15. **Just-traded players without props:** 0.75 × their old team's recent minutes this season (setting `traded_factor`). *Built.*
16. **Other days use Sleeper only:** OK, with a "lineups not posted yet" note on the Rankings page for later days. *Built.*

**Simulation**
17. **Minutes spread:** keep ±6. After 10 scored days, check Floor-Ceiling coverage for players without props; widen to ±8 if they're missed more.
18. **Stats move together only through minutes:** keep. Revisit if Ceiling comes in too low.
19. **Questionable players' sit chance:** in Floor, Median and Ceiling only. DK points stay as if he plays (setting `sit_chance`; QUES/GTD 50%, DTD/PROB 75% to play; DTD moved from 50% the same day). *Built.* Changed 2026-12-25 for the optimizer only: it counts 63% of the DK points until the news is in (ADR 0046).
20. **Draws:** keep 5,000.

## Smaller follow-ups (no decision needed)

- NFL Download CSV now writes the lineups on screen instead of running the optimizer again. *Fixed 2026-12-11.*
- Importing a Showdown salary file gives "no feasible lineups".
- Late swap is now the optimizer's Swap time menu: players in games before the swap time are left out unless locked. There is no DraftKings entries-file import, so you lock your held players and swap on DraftKings by hand.
- Two DraftKings names need alias rows: Alexandre Sarr (Alex Sarr) and EJ Harkless (Elijah Harkless).
- The header's Import button wraps to a second row on narrower screens.
