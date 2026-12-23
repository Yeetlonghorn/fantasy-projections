# League
**Goal:** sync the Owner's ESPN and Sleeper leagues; start/sit, waivers, trades, matchup win probability. Optional simple password lock for the site.
**Owns:** `fp/league/*`, `web/league.js`.
**Rules:** Sleeper by username (public API). Private ESPN leagues need the Owner's espn_s2 and SWID cookies, stored locally in `data/espn_cookies.json` and never committed, logged or returned. Advice is evidence-first: show projected points and win-probability change.

## Status
- ESPN league sync on NFL Rankings is built (2026-12-23, API v36). **No real league of the Owner's has been synced yet.** To connect one: on the PC open http://localhost:8000, "Connect ESPN league", paste the league link and the two cookies. Then compare the roster, the scoring rules (the note under the lineup names what is not scored) and a few taken players with ESPN.
- How it works:
  - `espn.py` reads teams, rosters, settings and the waiver list and keeps the raw answer in `data/raw/` without members and owners (the Owner's SWID is half of the sign-in). `store.py` matches players by ESPN id if the names agree, else by name and team, and stores the league. An older read never replaces a newer one; an old season's refresh does not sync.
  - `points.py` draws the run's own simulated games again (stat means in `stat_projections`, the rest in `sim_inputs`, same seeds) and applies `rules.py`. Nothing is projected anew and the other scorings' numbers did not change. Runs from before v36 have no `sim_inputs`, so no league points or lineup (LB and DB points only): refresh once. Games already started at that first refresh stay "no projection".
  - `lineup.py` finds the optimal lineup by exact assignment. `league_lineups` holds one row per kickoff, rewritten at every good sync until that kickoff has passed, so it is the state at the last good sync before it.
  - Connecting, picking the team and removing a league work only at localhost on the PC; every device can view and press Sync.
- Named and not scored: solo and assisted tackles worth different points (we project one number), 2pt conversions or return TDs worth different points by kind, return TDs by offense, and anything else without a projection. FGs of 60+ yards count at the 50-59 value, and the page says so. Category leagues are refused.
- Checked 2026-12-23: ESPN's stat ids against 2026 box scores (5,498 player-games, 454 kicker-games, 448 DST-games: core stats, bonuses and points-allowed steps exact; a few targets, 2pt and lost fumbles are counted differently; tackles equal in 347 to 385 of 395 defender-games). On a copy of the live data, ESPN's PPR rules give our PPR numbers for every QB, RB, WR and TE. Matched to our list: QB 131/131, RB 244/249, WR 388/391, TE 206/208, K 58/58, DST 32/32, LB 215/289, DB 442/619. The form of ESPN's answer was checked on one public league (2019).
- Not checked: a private league with real cookies, a live waiver list in a league, a game locking during a real week. League points and lineups have no backtest of their own; the saved lineups are for that.
- Screenshots (made-up league): `docs/screenshots/league_desktop.png`, `league_phone.png`, `league_phone_lineup.png`, `league_connect.png`.
- The agreed design (Owner's answers, 2026-12-23; terms in `GLOSSARY.md`):
  - NFL, several ESPN leagues with a picker. Read-only. Sleeper, NBA, waiver suggestions and win chance are later.
  - My players green, Available blue (small W = on waivers), Taken dimmed with the fantasy team's name; filter All / Mine / Available / Taken; on every scoring tab.
  - "My league" scoring tab from the league's ESPN rules; opens first once connected, then the last tab and league are remembered. Yardage bonuses, Floor and Ceiling come from the simulated games. Rules we do not project are named; DSTs are marked "yards allowed not included" when the league scores it (a yards-allowed projection is a later project with its own backtest).
  - Optimal lineup: most projected points from the Owner's roster only, in a collapsible panel above the table (collapsed on a phone), next to the current ESPN lineup with swaps and points gained. Started players stay put. Questionable uses the model's number and shows the tag; bye, Out and Doubtful = 0. No projection (DL, unmatched) = left in place, labeled, not in the totals. IR slot is never used.
  - Current week only. Syncs on every scheduled refresh and with a button; a failed sync keeps the last good rosters and warns.
  - Both lineups are saved as they stood before each kickoff, for scoring later. No results page yet.
  - Cookies are entered only in a browser on the PC, kept in a git-ignored file outside the database (so not in the Mac's snapshot), never shown again.
  - Checked 2026-12-23: `lm-api-reads.fantasy.espn.com` answers from the PC (401 for a private league without cookies). Sleeper has no `espn_id` for most projected players: match by id, then name + team, and list who is left.
