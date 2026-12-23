# Projected ownership is for double-ups first, tuned on the Owner's own contests

> Amended by ADR 0033: GPP ownership is shown too, as a labeled guess.

ADR 0011 planned to calibrate the field simulation on large GPPs, with actuals from STAT-API and a benchmark from Fantasy Team Advice. The Owner plays double-ups: all 10 full results files uploaded by 2026-12-20 are double-ups, and their fields crowd onto the same players far more than GPP fields. So (Owner, 2026-12-20) projected ownership means *double-up* ownership, for NFL and NBA Classic slates, tuned and scored per sport on the contest results the Owner uploads (ADR 0026).

Kept from ADR 0011: the field simulation itself, and only a few broad settings, no per-player tweaks. Each slate is scored with settings fitted on the other slates.

After the slate locks, ownership keeps updating but never starts over: each simulated lineup keeps its players whose games have started, and only its open spots can change (Owner, 2026-12-20). Small and big slates have separate settings.

## Consequences
- GPP ownership waits for uploaded GPP results; double-up numbers must not be shown as GPP ownership.
- No outside ownership source. The comparison is a simple baseline from our own salaries and projections.
- Ownership is information only: it does not change which lineups the optimizer builds until a backtest shows that helps (ADR 0010).
- "Small" is 5 games or fewer. With few slates per group, each group's settings start near its sport's shared settings and move away as its own slates add up.
- How much of the field late swaps can't be read from the results files: lineups holding a ruled-out player always swap, plus a tuned share of the rest, which stays a rough estimate for now.
- "Not proven yet" is judged per group (sport and size) on the *final* number, each player's last one saved before his own game starts (Owner's choice over the number at lock, which is shown beside it). It comes off after 10 slates saved that way, in contests of at least 50 entries, with a smaller average miss than the baseline on most of them. The baseline gets the same late news. Contests from before this was built are for tuning only and don't count. The optimizer pages carry no such label (Owner, 2026-12-21, after seeing the accuracy); the rule still decides when we call ownership proven.

## Definitions fixed when it was built (2026-12-21)
- *Baseline*: a player's projection minus what that slate's players at his salary usually project for (a straight line), turned into ownership with one fitted steepness per sport, adding up to full lineups. Its form was fixed before any result was seen.
- *Average miss*: the mean gap between projected and actual ownership over everyone who had a projection at lock or was drafted. The set does not depend on the settings.
- Three settings per group: each entrant's own noise, how much of a projection with no market behind it the field believes (`fill_trust`), and the late-swap share. `fill_trust` was added after the first results showed the field ignoring cheap NBA players whose minutes come only from our fill, so the evidence for it from those slates is weaker than the held-out scores suggest; slates saved from now on are the real test.
- A group's settings start from its sport's, which count as five slates of the group's own.
- Held out means fully: slates that share games with the judged one (an afternoon slate inside the main slate) don't help fit it either.
