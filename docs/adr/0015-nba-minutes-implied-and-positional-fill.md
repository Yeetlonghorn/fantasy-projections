# NBA minutes: props alone for prop players, a positional fill for the rest

The Owner decided (2026-12-10) that a prop player's projected minutes are his implied minutes only. Blending in his recent minutes (0.7 / 0.3) was dropped: recent games carry injury exits, blowouts and foul trouble the market has already seen past. The blend also guarded thin histories; that guard moved into the rates, which are now pulled toward the position average by 150 weighted minutes (`fp/model/nba_rates.py` `PRIOR_MINUTES`).

The team fill now runs in a fixed order. Prop players' minutes are fixed. If they are over 241.5 (240 + expected overtime, kept by the Owner), the players without props get 0 and the team is flagged. That is the only way a team projects over 241.5. Otherwise the minutes left are split by position group (G, F, C). Each group's need is the team's recent share of minutes at that group times 241.5, minus the prop players' minutes there. Each need then goes to that group's players by team-recent minutes, with caps; minutes a group cannot place spill to the other groups. We rejected the old single scale factor, because its 0.5x floor pushed teams over the target (MIN and NYK at 243 on 2026-12-10). It also ignored positions, so a team short a center filled the gap with guards.

OUT players need no separate handoff any more. Their minutes are in the team's position mix, so their group's need grows.

Team-recent minutes (fill players) = minutes in the team's last 10 games / the games he played, at least 5. Counting every missed game as 0 (the old rule) shrank players back from injury. Dividing only by games played made one garbage-time appearance look like a rotation role (Kevon Looney, 1 of 10 games). The 5-game minimum sits between the two. No injury history is stored, so an injury DNP cannot yet be told apart from a coach's decision.

## Consequences
- Prop players' minutes now move fully with their lines. A line that rises because of usage (a star teammate OUT) still reads as more minutes and now squeezes the fill harder. The Owner will take that up separately (stat weights in implied minutes, issue to come).
- On 2026-12-10 every team landed on 241.5; prop players moved -0.4 min on average (dropping the blend raised minutes, the rate pull lowered them).
- `team_minutes.fill_scale` is now a summary (fill minutes / fill recent minutes), not a scale that was applied.
- All new constants (10 games, at least 5, 150 prior minutes, the G/F/C split) are PROVISIONAL, pending the backtest.
