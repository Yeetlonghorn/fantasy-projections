# Projected ownership per contest type, GPPs on a labeled guess

> Amended by ADR 0040: double-ups are two types, single and multi entry.

> Amends ADR 0030, which made GPP ownership wait for uploaded GPP results.

The Owner is starting GPPs and multi-entry and asked (2026-12-23) for ownership per contest type now, on a guess, to be adjusted once GPP results are uploaded. No GPP result has been uploaded yet: all 10 are double-ups.

## Decisions
- **Four types.** Double-up; GPP single entry / 3-max; GPP up to 20 entries each; GPP up to 150 entries each. The entry limit is what splits the GPPs, because DraftKings puts it in the contest name.
- **The guess changes one setting.** A GPP field is the fitted double-up field with entrants who disagree more (`noise`), so ownership is spread over more players, and more so the more entries each may have. Values: `GUESSED_NOISE` in `fp/dfs/settings.py`. Nothing measured supports the sizes, only the direction (GPP fields are less crowded than double-ups).
- **The page says so.** Every GPP number carries "Guess, not measured yet" until settings fitted on results replace it for that type and sport.
- **Every type is saved before lock**, with its own lineups for late swap, so the guess itself can be scored.
- **Cash % keeps the double-up field.** Ownership still never changes which lineups are built.

## Replacing a guess
Upload the entry history and the full results of GPPs on the Contests page, then run `python -m fp.dfs.ownership_tuning --contest gpp_20` (or another type). It sorts contests by name ("[Single Entry]", "[20 Entry Max]"); without a tag it uses the most entries one user had. It prints the miss of the settings in use beside settings fitted on the other slates. Copy the fitted ones into `FITTED` by hand when they beat the guess on slates they were not fitted on. One slate can't show that.

## Known gaps
- GPP fields stack a quarterback with his receivers more than this field does. Stacking is left out: it would be a second guess on top of the first.
- The comparison baseline still uses the double-up steepness for GPPs, which makes it an easy opponent until it is fitted too.
