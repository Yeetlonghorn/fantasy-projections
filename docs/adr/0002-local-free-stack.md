# Free local stack: SQLite, FastAPI, plain JS, hosted on the Owner's computer

Budget is $0 and the site is personal, so it runs on the Owner's own PC/Mac (start.bat / start.command) and is reached from other devices over Tailscale (Owner chose this, "Option C") rather than a paid or public host. SQLite + FastAPI + vanilla HTML/JS keep it one process with no build step that AI agents can maintain.

## Consequences
- Data only refreshes while the Owner's computer is on.
- The Owner's network, not ours, is what sites see (see ADR 0006).
