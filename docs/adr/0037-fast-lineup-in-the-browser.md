# The best single lineup is worked out in the browser, by a second solver kept equal to the server's

**No longer in use:** the Owner had the section removed from both optimizers on 2026-12-25, and the solver and its test went with it. The server's optimizer is the only one again.

One lineup from the server takes about 2 seconds on the main NFL slate. The Owner wants the best lineup, the best single swap and player locks to answer right away, because the page is used minutes before lock (2026-12-23).

## Decisions
- **An exact solver in plain JS** (`web/fast_solver.js`): a knapsack over salary, with the rules it cannot hold (4 per team, 2 games, DST against own offense) split into cases until the best one breaks none. No approximation: it gives the server's total or says it could not finish.
- **Single lineup only.** Building many lineups stays on the server, unchanged. Speeding that up would change the optimizer itself and was rejected.
- **Two copies of the rules.** `fp/optimizer/` stays the reference. A rule changed there must change in `fast_solver.js` too; `tests/test_fast_solver.py` runs the page's file against the server's optimizer and fails when they differ.
- **It says what it leaves out.** Randomness, Min unique and Max % (other than 0) only make sense for many lineups.

## Consequences
- Those tests need Playwright's Chromium and are skipped without it, so run them on a machine that has it before changing a rule.
