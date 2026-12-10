# Product team — Director Juno (Ran by me)
**Mission:** everything the Owner sees and clicks. If it takes more than 5 seconds to figure out, it's wrong.
**Workers:** Pixel (pages/UI), Quill (help text, notices, company status page) — subagents, Sonnet.
**Owns:** `web/*`, `fp/api/*`.
**Rules:** plain HTML/JS, no frameworks; bump `pipeline.VERSION` when the API changes; test on a hard refresh.

## Status
- Rankings (tabs, positions incl. K/LB/DB/IDP, Games window), Optimizer (pool, settings, lineup cards, exposure, import salaries, CSV download), Refresh with last-updated and progress.
- Next: NBA page (sport toggle, NBA table, late-swap builder) per `docs/nba-plan.md`.
- Next (approved): save all settings in browser local storage + "Reset to original" button.
