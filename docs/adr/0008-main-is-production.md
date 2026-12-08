# main is production; unreviewed work goes to wip

start.command and start.bat git pull main on every start, so anything on main runs on the Owner's machine next launch. Only tested code is pushed to main; work-in-progress snapshots go to the wip branch (force-pushed). GitHub refuses deleting wip, so it stays.
