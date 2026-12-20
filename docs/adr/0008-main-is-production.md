# main is production; unreviewed work goes to wip

**Superseded in part by ADR 0027:** `main` is still production, but work now reaches it through one pull request per change; `wip` is no longer used.

start.command and start.bat git pull main on every start, so anything on main runs on the Owner's machine next launch. Only tested code is pushed to main; work-in-progress snapshots go to the wip branch (force-pushed). GitHub refuses deleting wip, so it stays.
