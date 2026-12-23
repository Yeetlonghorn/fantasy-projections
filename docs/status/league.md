# League
**Goal:** sync the Owner's ESPN and Sleeper leagues; start/sit, waivers, trades, matchup win probability. Optional simple password lock for the site.
**Owns:** future `fp/league/*`.
**Rules:** Sleeper by username (public API). Private ESPN leagues need the Owner's espn_s2 and SWID cookies, stored locally and never committed. Advice is evidence-first: show projected points and win-probability change.

## Status
- Not built. ESPN league sync on NFL Rankings is designed (Owner's answers, 2026-12-23; terms in `GLOSSARY.md`):
  - NFL, several ESPN leagues with a picker. Read-only. Sleeper, NBA, waiver suggestions and win chance are later.
  - My players green, Available blue (small W = on waivers), Taken dimmed with the fantasy team's name; filter All / Mine / Available / Taken; on every scoring tab.
  - "My league" scoring tab from the league's ESPN rules; opens first once connected, then the last tab and league are remembered. Yardage bonuses, Floor and Ceiling come from the simulated games. Rules we do not project are named; DSTs are marked "yards allowed not included" when the league scores it (a yards-allowed projection is a later project with its own backtest).
  - Optimal lineup: most projected points from the Owner's roster only, in a collapsible panel above the table (collapsed on a phone), next to the current ESPN lineup with swaps and points gained. Started players stay put. Questionable uses the model's number and shows the tag; bye, Out and Doubtful = 0. No projection (DL, unmatched) = left in place, labeled, not in the totals. IR slot is never used.
  - Current week only. Syncs on every scheduled refresh and with a button; a failed sync keeps the last good rosters and warns.
  - Both lineups are saved as they stood before each kickoff, for scoring later. No results page yet.
  - Cookies are entered only in a browser on the PC, kept in a git-ignored file outside the database (so not in the Mac's snapshot), never shown again.
  - Checked 2026-12-23: `lm-api-reads.fantasy.espn.com` answers from the PC (401 for a private league without cookies). Sleeper has no `espn_id` for most projected players: match by id, then name + team, and list who is left.
