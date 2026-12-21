# DFS
**Goal:** find proven statistical edges in DraftKings DFS: ownership projections, field simulations, expected win rate and EV of lineups for cash and GPP.
**Owns:** `fp/optimizer/*`, future `fp/dfs/*`.

## Evidence rules
1. No strategy (stacks, fades, bring-backs) on by default without a backtest showing +EV.
2. Tune on some slates, judge on others (out-of-sample).
3. Report ranges: "54% ± 6% over 12 slates", never a bare number.
4. Beat the rake: cash needs ~56% win rate to break even.
5. Fewer than ~8–10 slates = "not proven yet".
6. Save predictions before lock; score after.
Biases to guard against: recency, narratives, contrarian-for-its-own-sake, survivorship, overfitting.

## Ownership plan (approved direction)
Field sim: ~1,000 lineups, each redrawing player projections from their distribution. Calibrate 3–4 broad settings (noise, value tilt, name tilt, QB-stack rate) on pooled large-field main-slate GPPs, shrunk toward defaults. Benchmark weekly vs Fantasy Team Advice. Separate settings for small slates/Showdown.

## Status
- Players of one game move together, NFL and NBA (2026-12-21, Owner-approved plan, ADR 0029, step 4 of Cash %): `fp/model/together.py` + `together.json`, fitted by `python -m fp.model.together_fit [--write]`. For the Cash % simulation only and **used nowhere yet**: `move_together` rearranges which simulated game each DK number belongs to, so no mean, Floor, Median, Ceiling or ranking can change. Tests: `tests/test_together.py`.
  - Fit: what was left of each player's DK points after his surrounding games' average and what was known before the game (NFL: closing lines; NBA: both teams' season scoring, home court, rotation players out; no old NBA lines exist). Seasons left out, gain = log chance per game over players moving alone: NFL 3,028 games 2015-2025 +.743 +- .023, better in all 11 seasons; NBA 4,225 games since 2023-24 +.021 +- .004, better in all 4 (the last one partial).
  - NFL is big: QB with WR1 +.33, WR2 +.31, TE1 +.27; the two QBs +.22; DST against the other QB -.37, its RB1 -.23. Spread of a whole team (standard scores): actual 3.34, model 3.34, moving alone 3.09. A backup QB moves alone.
  - NBA is small: a team's top 3 projected players rise a little together (guard + center +.07) and with the other team's top 3 (+.01 to +.05: close games keep starters in); two centers of one team -.09 to -.20; the rest about 0. Whole team: actual 2.76, model 2.76, moving alone 2.83.
  - Found in review: counting everyone who played as "known before the game" let blowouts in through the bench and made NBA teammates look negative (-.03). Only the 8 biggest roles count now.
  - Check against our own saved projections (one-off, not proven yet): NFL weeks 13-15 (32 games) QB with his WR/TE +.30 +- .08 (model +.27); NBA 11 days (83 games) top 3 of a team +.04 +- .03 (+.04), all teammates -.024 +- .013 (-.007), opponents -.027 +- .011 (-.006): NBA may be a little more negative than modeled.
  - Known gap: very big games come together a bit more often than modeled (QB and WR1 both in their top 10%: 2.7% of games, model 2.3%, moving alone 1.0%).
- Slot locks + Locked lineup board, NFL and NBA optimizers (2026-12-20, Owner request): once a player is locked, a box next to Lock pins him in one slot (NFL: his position or FLEX; NBA: any slot DK lists him for). "Any" keeps the old behaviour. `slot_locks` {dk_player_id: slot} on `/api/optimize` and `/api/nba/optimize` (and /csv); a slot-locked player is also locked; a wrong slot or too many in one slot gives a plain 422. NFL: a RB/WR/TE in FLEX forces his position's own slots to be filled by others; one pinned at his position never takes FLEX. NBA: the solver's slot variable is fixed. The "Locked lineup" panel shows the slots with locked players, salary used/left and $ per open spot; ✕ unlocks. Slots are remembered per slate with the locks. API v27. Checked on live data copies: NFL Chase pinned in FLEX in all 10 lineups, NBA Tatum in UTIL in all 10. Not a strategy claim.
- "Leave out low-market players" checkbox, NFL and NBA optimizers (2026-12-20, Owner request): off by default; when ticked, every red-! player (under 50% of the projection from markets; NFL DST only at 0%) is sent as an exclude unless locked, and their pool rows grey out. Page-only (no API change); remembered with the other settings. Checked on live data: NFL 510 of 837 pool players flagged, 10 lineups built with none of them; NBA 10 lineups built. Not a strategy claim: no backtest of whether it helps.
- Optimizer pages remember your work in the browser: settings for all slates; locks, excludes, max % and swap time per slate.
- Late-swap slot order (2026-12-20, Owner request): NBA lineups now put later tip-offs in UTIL, then G/F, and earlier ones in PG SG SF PF C (`fp/optimizer/nba.assign_slots`, tries every legal assignment of the 8). Same tip-off: the higher projection takes the position slot (PG over G). NFL already put the latest kickoff in FLEX with the same tie rule; now tested. Page/CSV order follows. A slot lock always wins over this order (`assign_slots(..., fixed)`). Tests pass on 3.12 and 3.9.
- NFL late swap (2026-12-13, Owner request): `swap_utc` on `/api/optimize` (and /csv) leaves out players whose game kicks off before it unless locked, same rule as NBA (shared `_swap_excludes` in `fp/api/app.py`). API v25.
- Optimizer: SciPy milp, locks/excludes, exposures, optional stacking, min salary, randomness, CSV export; per-lineup "exposure sum" vs set average.
- NFL Download CSV is built in the page from the lineups on screen (2026-12-11, Owner answer), like NBA: no second optimizer run, so randomness can no longer make the file differ from the cards. `/api/optimize/csv` stays for scripts.
- NBA Classic optimizer built in `fp/optimizer/nba.py` (slot MILP, exclude team, locks/exposure/min-unique/randomness, DK CSV); shares its outer loop with NFL (`dk.build_lineups`).
- NBA late swap is part of the optimizer (2026-12-10, Owner request): `swap_utc` on `/api/nba/optimize` (and /csv) leaves out players whose game tips before it unless locked; `tips` on `/api/nba/pool`. The separate engine (`nba.late_swap`, `optimize(fixed=)`) and `POST /api/nba/late_swap` were removed. API v19.
- NBA #11 and #12 built on `wip`, awaiting Owner release. Not proven: optimizer and late swap were checked on a scratch copy of real data only (no locked slate seen); no backtest of lineups. Late swap has no DK entries-file import (Owner swaps by hand on DraftKings; backlog follow-up). A non-Classic (Showdown) CSV imported by hand gives only "no feasible lineups" (not fixed). No open BLOCKED questions for DFS.
- Not built: field sim, ownership, cash/GPP win rate & EV, Showdown (NFL and NBA).
- Known (pre-existing, NFL page): "Download DK CSV" re-runs the optimizer, so with randomness on the file can differ from the cards on screen (fixed on the NBA page only); awaiting the Owner's go-ahead to fix it (backlog).
