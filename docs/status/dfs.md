# DFS
**Goal:** find proven statistical edges in DraftKings DFS: ownership projections, field simulations, expected win rate and EV of lineups for cash and GPP.
**Owns:** `fp/optimizer/*`, `fp/dfs/*`.

## Evidence rules
1. No strategy (stacks, fades, bring-backs) on by default without a backtest showing +EV.
2. Tune on some slates, judge on others (out-of-sample).
3. Report ranges: "54% ± 6% over 12 slates", never a bare number.
4. Beat the rake: cash needs ~56% win rate to break even.
5. Fewer than ~8–10 slates = "not proven yet".
6. Save predictions before lock; score after.
Biases to guard against: recency, narratives, contrarian-for-its-own-sake, survivorship, overfitting.

## Ownership plan (approved direction)
Double-ups first, tuned on the Owner's uploaded results: ADR 0028. GPP ownership waits for uploaded GPP results.

## Status
- Projected double-up ownership, NFL and NBA Classic (2026-12-21, ADR 0028): simulated, saved and scored, **shown on no page yet** (waiting for the Owner's reply on the accuracy). `fp/dfs/field.py` builds 500 lineups per slate; `ownership.py` saves every update (`ownership_runs`, `ownership_lineups` in both databases); `ownership_job.py` runs it after each refresh in a separate low-priority process (about 15 s per NBA slate) for slates locking that day. A slate first seen after its lock gets no numbers. Accuracy on the 10 uploaded double-ups, each scored with settings fitted on the others (average miss in points, baseline in brackets): NFL 4 slates 1.6 (5.8), NBA 6 slates 3.4 (7.5); players 10%+ owned: NFL 12 (32), NBA 14 (31). Better than the baseline on 10 of 10. **Not proven yet**: 2-3 slates per group, no slate saved before lock scored yet, and the baseline is weak. NFL tuning kept the starting settings; NFL swap share is not measurable yet. Known misses: a cheap NBA player our fill gives far more minutes than usual (Dru Smith 12/18: projected 70%, actual 0%). Re-run: `python -m fp.dfs.ownership_tuning` (about 2.5 min; use a copy of the databases via FP_DB / FP_NBA_DB).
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
- Not built: ownership on the pages, GPP ownership, cash/GPP win rate & EV, Showdown (NFL and NBA).
- Known (pre-existing, NFL page): "Download DK CSV" re-runs the optimizer, so with randomness on the file can differ from the cards on screen (fixed on the NBA page only); awaiting the Owner's go-ahead to fix it (backlog).
