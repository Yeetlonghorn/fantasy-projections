# NBA fill: starters' 27-minute baseline, no 1.5x cap (flag instead)

On 2026-12-13 Boston (Pritchard, George, Queta OUT) had Ron Harper Jr., a confirmed RotoWire starter without props, projected at 12.2 minutes: his team-recent minutes (8.1) x the 1.5x fill cap. Every BOS fill player sat at the cap, and the points fit came up 1.4 points short of the 110.8 team total.

Spot starters in box scores (regular season 2023-24 to 2026-27; started that game after at most 2 starts in the team's last 10 games; team-recent minutes as the fill computes them):

| team-recent | spot starts | mean minutes | past 1.5x recent | bench players, mean / recent |
|---|---|---|---|---|
| 0-5 | 263 | 24.3 | 100% | 1.54 |
| 5-10 | 659 | 26.9 | 98% | 0.91 |
| 10-15 | 964 | 26.8 | 85% | 0.82 |
| 15-20 | 1,178 | 26.9 | 53% | 0.85 |
| 20-25 | 1,192 | 28.4 | 22% | 0.84 |
| 25-30 | 605 | 31.8 | 6% | 0.77 |

A spot starter plays about 27 minutes whatever his recent minutes; bench players play about 0.85x theirs. Weighting the fill by recent minutes alone gave starters too little and the bench too much.

The Owner decided (2026-12-13):

1. **No 1.5x cap.** A fill player is held only by the 48-minute limit. A fill player past **1.5x his baseline** is flagged on his own row: `20.3 min is 1.6x his 12.4-min baseline (flag above 1.5x)` ("starter baseline" for a starter). Setting `fill_flag_factor` (1.5).
3. **Flags on the player, not the team** (Owner, same day): both flags are `fp_projections.minutes_flag` (new column; API row key `minutes_flag`, v24), shown as the yellow "!" after the team on that player's row only (hover: "Minutes check: <name> at 20.3 min is 1.6x ..." or "<name>: Spot starter: ..."; merged into the team's "!" when the team is flagged too); the team flag (`team_minutes.flag`) keeps only the team-level checks (points fit, minutes warning, target not reached).
2. **Starters first.** A fill player listed as a RotoWire starter (expected or confirmed) has a baseline of max(team-recent minutes, `starter_minutes`) (27). A starter with no minutes at all joins the fill pool at 27. A starter whose baseline was raised is flagged `Spot starter: 8.1 team-recent min, fill baseline raised to 27`. The baseline replaces team-recent minutes as the fill's weight inside the position group and in the spill; the Minutes column (`recent_minutes`) and `team_minutes.fill_scale` still use team-recent minutes.

## Consequences
- The fill is still proportional: a starter gets 27 / (the group's baselines) of the group's need, not 27 minutes outright. When the prop players' implied minutes leave little, a starter gets less than 27 (Harper on 12-13: 12.2 -> 19.2; Boston then lands on 110.8).
- Settings without `starter_minutes` / `fill_flag_factor` (runs before this) keep the 1.5x / 40 cap and no floor, so `rerun` reproduces them. `nba_minutes` functions take `cap_factor` (None = no cap).
- The points fit's "fill players at their minutes caps" becomes "fill players at the 48-minute limit".
- 27 is one number over all teams and seasons; regular starters (8+ of the last 10) already sit near their recent minutes (x1.02-1.05) and rarely lack props. Not backtested on projection runs yet.
