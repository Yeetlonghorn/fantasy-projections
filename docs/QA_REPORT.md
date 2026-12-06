# QA Report: 2026 Week 13 projections

Scope: `data/fp.db` opened read-only. Run = 1 (only run, created 2026-12-06T07:18). DK main slate = draft_group 157298 (579 rows, 22 teams). Projections use the `dk` scoring unless noted. No code edited, no git commit.

## Summary

| # | Check | Result |
|---|-------|--------|
| 1 | Coverage (slate skill/DST rows have a dk projection) | PASS (570/570) with WARN on zero-projection rows |
| 2 | Injured (Out/IR/Doubtful/PUP) project ~0 | PASS |
| 3 | Exactly 1 QB > 12 dk pts per team | FAIL (ARI, MIA) |
| 4 | Team rec / rec_yds vs QB pass_cmp / pass_yds within 10% | FAIL (14 of 26 teams) |
| 5 | Ranges: p10 <= p50 <= p90, mean in [p10, p90], no negatives | FAIL (212 rows mean > p90) |
| 6 | Scoring order ppr >= half >= std (RB/WR/TE) | PASS |
| 7 | Outliers (value > 4.0, proj > 2x dk_avg) | WARN |
| 8 | Market share < 0.5 on salary >= $5000 | WARN (15 players) |
| 9 | `python -m pytest -q` | PASS (56 passed) |
| 10 | Optimizer smoke test (5 lineups, qb_stack=1) | PASS |

## 1. Coverage: WARN
- All 570 slate QB/RB/WR/TE/DST rows with a player_id have a dk row. No gaps.
- 9 slate rows have no player_id and no projection: TE Wagner, Fraboni, DePaola, Wood, Mann, Underwood, Deckers, Ott (all $2,500) and RB Scott Matlock ($4,000). The optimizer treats these as 0.
- Salary >= $4000 with proj < 2: 146 players. 44 are Out/IR/PUP/Questionable (consistent with check 2). 102 have no injury row. Most are backup QBs and depth RBs at $4000 to $4700, e.g. Joe Flacco (CIN, $4700), Jalon Daniels (TB, $4500), Jonathon Brooks (CAR, $4700, proj 2.0).
- Healthy-looking QB at 0: Mac Jones (SF, $5400, injury Questionable, ankle) projects 0.0. Check whether he is a backup in this week's model.

## 2. Injuries: PASS
- Latest status per player (from injuries): IR 104, Out 43, PUP 5, Questionable 103, NA 34. Doubtful: none.
- 152 players with a player_id and latest status Out/IR/Doubtful/PUP. None has dk proj > 1.
- Named starters checked: Drake Maye (Out), Jalen Hurts (IR), Deshaun Watson (IR), Tyler Shough (Out), Jeremiyah Love (IR), Bhayshul Tuten (Out), Cam Skattebo (Out), Deebo Samuel Sr. (Out), Parker Washington (Out). All 0.0.

## 3. One QB > 12 per team: FAIL
- ARI: no QB above 12. Top is Kedon Slovis 11.6 ($4100).
- MIA: no QB above 12. Top is Kyle McCord 7.9 ($4400).
- Other 20 teams have exactly one QB above 12.

## 4. Team consistency: FAIL
- 14 of 26 teams have rec or rec_yds more than 10% off the QB's pass_cmp or pass_yds. Receiving sums are above the QB totals on 23 of 26 teams (median +10.1%, max +18.9%).
- Systematic overcount in the receiving projections relative to QB volume. Flagged teams include ATL (Penix +17.6%), MIA (McCord +18.9% cmp, +16.6% yds), NO (Rattler +18.3%), NE (DeVito +15.0% cmp, +17.5% yds), NYG (McCarthy +15.5%), CHI (Williams +15.1%).
- Caveat: the sums use only the 673 projected players in fp_projections, so missing backups would push the gap the other way. The bias is still one-directional.

## 5. Ranges: FAIL
- p10 <= p50 <= p90: 0 violations. No nulls. No negative means (DST floor -2 not needed).
- Mean outside [p10, p90]: 212 rows (TE 111, WR 77, RB 24; all four scorings). Means range 0.04 to 0.53. Example: Cameron Latu dk mean 0.197, p10 = p50 = p90 = 0.082; Brayden Willis dk mean 0.254, p50 = p90 = 0.083.
- 808 of 2,796 rows have p10 = p50 = p90 (zero-width band). This is a degenerate distribution for low-mean players. Fix in the model, not the report.

## 6. Scoring order: PASS
- 0 RB/WR/TE players with ppr < half or half < std.

## 7. Outliers: WARN
- Top 10 dk projections: Jahmyr Gibbs 28.5, Jaxon Smith-Njigba 27.6, Bijan Robinson 24.9, Josh Allen 22.9, Bucky Irving 22.4, Justin Jefferson 21.4, Christian McCaffrey 21.3, Brock Purdy 21.2, Amon-Ra St. Brown 21.0, CeeDee Lamb 20.9.
- Value > 4.0 per $1k: none.
- Proj > 2x dk_avg_pts (dk_avg >= 5), 3 players:
  - Shedeur Sanders (CLE QB, $4900): proj 14.25 vs dk_avg 5.7
  - Tommy DeVito (NE QB, $4800): proj 13.2 vs dk_avg 6.5
  - Devin Singletary (NYG RB, $4600): proj 12.1 vs dk_avg 5.6
- Sanders and DeVito are likely the starters after the injuries above. The gap to market average is worth a look.

## 8. Market share: WARN
- 15 slate players with salary >= $5000 and market_share < 0.5:
  - 13 at 0.0 and proj 0.0 (Out/IR or unpriced): Tyler Shough, Mac Jones, Deshaun Watson, Bhayshul Tuten, Cam Skattebo, Jeremiyah Love, Tyrone Tracy Jr., Kenny Gainwell, Brian Robinson Jr., Parker Washington, Deebo Samuel Sr., Denzel Boston, Colston Loveland.
  - Michael Penix Jr. (ATL QB, $5100): market_share 0.06 with proj 13.2. Mostly model-driven, Questionable (back).
  - Kaleb Johnson (RB, $5000): market_share 0.38.
- No salary >= $5000 player has a null market_share.

## 9. Pytest: PASS
- `python -m pytest -q`: 56 passed in 7.8s.

## 10. Optimizer smoke test: PASS
- `load_pool(con, 1, 157298)`: 579 rows. `optimize(pool, n=5, qb_stack=1)`: 5 lineups.
- Each lineup: 9 players, salary $50,000 (<= $50,000), slots valid (QB, RB x2, WR x3, TE, FLEX, DST). Projections about 142.9 to 143.2.
- Lineups 0 to 3 all use Jared Goff, so the QB stack has low variety. The optimizer's qb_stack rule is met.

## Other notes
- The 1st check run hung once from a shell-wrapping issue, not a DB issue. The DB opens instantly with `mode=ro`.
- I accidentally created an empty file at `/tmp/x` during setup. Nothing was written to the repo or to `data/fp.db`.
