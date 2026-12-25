# Double-up ownership is projected apart for single and multi entry

> Amends ADR 0035, which had one double-up type, and ADR 0029 and 0036: Cash % and the entry plan use the field of the contest played.

Earlier on 2026-12-24 the Owner chose to wait before splitting double-ups. Later that day the Owner asked for a refit with the NBA slates of Dec 22 and 23 and for single and multi entry to be kept apart. Those are the first two slates with full results of both kinds. In the multi entry contests 83 and 88 users made 574 entries, most of them one lineup entered many times.

## Decisions
- **Two double-up types.** `double_up` is now single entry; `double_up_multi` is new. All 12 contests the double-up settings now rest on are single entry (3 by name, 9 because nobody entered twice), so saved `double_up` numbers keep their meaning. An upload goes to one type by its name tag, else by whether somebody entered twice.
- **Single entry keeps its settings.** Fitted again on 8 NBA and 4 NFL contests, they came out the same.
- **Multi entry changes one setting: `noise`, 0.15, NBA only.** On both nights the best noise was 0.15 for the multi entry contest and 0.2 for the single entry one on the same slate. `fill_trust` and `swap_share` are taken from single entry. Fitted on its own, multi entry picks `fill_trust` 1.0, but the single entry contests of the same two nights show little difference there either, and four earlier slates clearly reject it. That is those two slates, not multi entry.
- **Multi entry NFL has no results**, so it uses the single entry settings and the page calls it a guess.
- **Cash % plays against the field of the contest entered** (Owner, 2026-12-24): multi entry against the multi entry field, single entry against the single entry one, 50/50s the same way. One "Entries allowed" choice in the Cash % panel picks the field and sets the entry plan; it moved there from the entry plan.

## Evidence
Average miss at lock in points, three draws of 400 lineups, noise fitted on the other night:

| Slate | Before the split | Multi entry settings | Players 10%+ owned, before | after |
|---|---|---|---|---|
| Dec 22, 3 games | 4.34 | 3.73 | 13.2 | 14.2 |
| Dec 23, 11 games | 1.38 | 1.30 | 16.1 | 16.3 |

Better over all players, not on the popular ones. Two slates: not proven. Part of the Dec 22 gain is that slate, not multi entry: its single entry contest also fitted better with less noise than small slates use.

Cash % error caused by ownership (every real entry's Cash % against our field and against the real one, average gap in points), from what was saved before lock:

| Contest | Single entry field | Multi entry field |
|---|---|---|
| Dec 22, multi entry | 4.2 | **3.3** |
| Dec 23, multi entry | 1.7 | **1.1** |
| Dec 22, single entry | **3.3** | 4.3 |
| Dec 23, single entry | **1.5** | 3.8 |

The matching field was closer in all four. Against who really cashed, the multi entry field did worse on Dec 22 (Brier score 0.236 against 0.227) and slightly better on Dec 23 (0.271 against 0.275). Two nights: not proven.

## Later
`python -m fp.dfs.ownership_tuning --contest double_up_multi` fits noise only (`NOISE_ONLY`). Once multi entry has about as many slates as single entry had when it was first fitted (6), take it out of `NOISE_ONLY` and let it fit every setting.
