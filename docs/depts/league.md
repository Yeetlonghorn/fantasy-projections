# League team — Director Marshal (Ran by me)
**Mission:** sync the Owner's ESPN and Sleeper leagues; start/sit, waivers, trades, matchup win probability. Optional simple password lock for the site.
**Workers:** Ledger (connections, rosters, login), Waiver (advice) — subagents, Sonnet.
**Owns:** future `fp/league/*`.
**Rules:** Sleeper by username (public API). Private ESPN leagues need the Owner's espn_s2 and SWID cookies, stored locally and never committed. Advice is evidence-first: show projected points and win-probability change.

## Status
- Not built.
