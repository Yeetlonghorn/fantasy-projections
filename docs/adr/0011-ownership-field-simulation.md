# Ownership comes from a field simulation calibrated on free actuals

> Amended by ADR 0028: double-ups first, tuned on the Owner's uploaded contests, no outside sources.

Projected ownership is the share of ~1,000 simulated lineups (projections redrawn from each player's range) containing a player. Paid projected-ownership feeds are out (budget, ADR 0006). We calibrate only 3–4 broad settings (noise, value tilt, name tilt, QB-stack rate) on pooled large-field main-slate GPPs, using actual ownership from the Owner's DK contests and STAT-API's free tiers, and benchmark against Fantasy Team Advice's free projections. One slate has hundreds of precise ownership values, but few slates means per-player tweaks would overfit.

## Consequences
- Small slates and Showdown need separate settings.
- Expect trustworthy settings after ~8–10 main slates (around season end).
