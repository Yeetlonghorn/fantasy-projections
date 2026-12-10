# Product team — Director Juno (Ran by me)
**Mission:** everything the Owner sees and clicks. If it takes more than 5 seconds to figure out, it's wrong.
**Workers:** Pixel (pages/UI), Quill (help text, notices, company status page) — subagents, Sonnet.
**Owns:** `web/*`, `fp/api/*`.
**Rules:** plain HTML/JS, no frameworks; bump `pipeline.VERSION` when the API changes; test on a hard refresh.

## Status
- Rankings (tabs, positions incl. K/LB/DB/IDP, Games window), Optimizer (pool, settings, lineup cards, exposure, import salaries, CSV download), Refresh with last-updated and progress.
- NFL | NBA header toggle (`web/sport.js`, saved in localStorage `fp.sport`; switching reloads the page). NBA mode: Rankings shows a game-day picker and an empty state, Optimizer shows a "not built yet" notice; Refresh and status follow the sport on screen (`/api/status?sport=`, `/api/refresh?sport=`). API v4. (#2, on `wip`)
- Next: NBA table, NBA optimizer, late-swap builder per `docs/nba-plan.md`.
- Next (approved): save all settings in browser local storage + "Reset to original" button.
- NBA game days (#3): game-day picker with game counts + games table with tip times and status.
- NBA market-only table (#4): games table gains Spread/Total/Implied; players table gains PTS/REB/AST/3PM/STL/BLK/TOV, DK points, Market share (fill stats muted), default sort DK points, run/unmatched message line. Screenshots `docs/screenshots/nba4_table.png`, `nba4_narrow.png`.
- NBA players table (#5): under the games table, Player/Team/Opp/Tip/Status/Minutes (recent minutes, tooltip) with search and sortable headers, from `/api/nba/players`. API v6.
- NBA DK salaries and slates (#9): Slate picker (default = first unfinished, remembered per game day) plus "All games"; slate filters the players table and adds Salary, Value (DK points per $1k) and the DK position chip; "Import DK salaries (CSV)" button; no-slates notice (shows the DraftKings block text if any). API v8: `/api/nba/slates`, `/api/nba/salaries`, `/api/nba/slates/import`. Value not yet seen with numbers (no projection run in the test db).
- NBA implied minutes (#6): Minutes = projected minutes, with a per-cell tooltip (implied by props / combos / recent, or the fill scale and team target); a team needing extreme scaling gets a "!" badge next to the team (tooltip = reason) and a count in the message line; message line notes injuries are not handled yet. API v9 (`teams` in `/api/nba/projections`). Screenshots `docs/screenshots/nba6_minutes.png`, `nba6_tooltip.png`.
- NBA who's OUT (#7): Status column (OUT red/bold, Doubtful/Questionable/Probable/GTD/DTD, "S" chip for expected/confirmed starter, tooltip with the source), sortable with OUT first; OUT rows muted with 0.0 minutes; amber "props pulled" chip (warning only); message line counts OUT / props pulled / no-RotoWire note; Minutes header and team tooltips mention OUT minutes. API v10. Screenshots `docs/screenshots/nba7_status.png`, `nba7_tooltip.png`, `nba7_pulled.png`.
- NBA Floor/Median/Ceiling (#8): p10/p50/p90 of simulated DK points as sortable columns after DK points; DK points tooltip mentions the 5,000-game simulation and the expected DD/TD bonus (per-cell +bonus when > 0.05); lock icon on frozen rows; message line counts "N frozen at tip-off". API v11. Screenshot `docs/screenshots/nba8-floor-median-ceiling.png`.
- NBA refresh schedule (#10): header status always shows "Last updated"; adds "next h:mm" (and "every 10 min before tip-off" when pre_tip) and a warning-coloured "Problem: ..." (full text in tooltip) when a source failed but the run finished.
