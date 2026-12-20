# One branch and pull request per change; the Owner merges into main

Supersedes ADR 0008's `wip` branch (2026-12-20, Owner decision). `main` is still production: `start.command` and `start.bat` pull it on every start, so only tested code lands there. What changed is how work gets there.

- Every change gets its own branch (`feat/...`, `fix/...`, `docs/...`, `chore/...`) and a pull request into `main`. The PR holds the diff, test results (Python 3.9 included) and screenshots for UI changes.
- The Owner merging the PR is the approval. Agents never push to `main` directly.
- Each agent session works in its own git worktree, never in the shared project folder. Several sessions editing one folder had mixed four unrelated changes into one uncommitted pile on `main`, which could not be approved, shipped or undone separately.
- A PR that needs another unmerged PR is stacked on that branch and says so.
- ADR numbers are taken when the PR is opened; if two open PRs claim the same number, the later one renumbers.

`wip` is no longer used. GitHub refuses deleting it, so it stays as a stale branch.

Considered: keep `wip` (rejected: one shared force-pushed branch cannot show which change is approved, and overwrites history); push straight to `main` after tests (rejected: no Owner review before the launchers pull it).
