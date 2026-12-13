# The PC server owns the databases; other computers load its snapshot

The Owner runs the site 24/7 on a Windows PC and codes on a Mac at the same time, both on the home network, and wants the same results on both (2026-12-13). Results come from `data/fp.db` and `data/nba.db`; simulations and the optimizer are seeded, so the same database gives the same numbers.

Rejected: databases in git (`fp.db` ~150 MB, over GitHub's 100 MB file limit, changes every refresh); a Dropbox / Google Drive copy swapped between the computers (only one can write at a time, and both run at once).

## Decision
- **The PC is the one source of truth.** `start.bat` serves with `--host 0.0.0.0`, so the Mac's browser reaches it at `http://<PC address>:8000` (the console prints the address). Refreshes and imports happen there.
- **`GET /api/snapshot?sport=nfl|nba`** returns a consistent copy of the server's database (SQLite backup API, safe while the site writes). Only this computer and private / link-local addresses may download; anything else gets 403. API v26.
- **`run_week.py --serve --from-pc <PC address>`** (`fp/snapshot.py`) downloads both, checks them (`quick_check`), keeps the previous local copies in `data/backups/*.before-pull`, and serves them with auto-refresh off. Either both are replaced or neither is. The address is saved in `data/server.txt`, so later starts (including `start.command`) load from the PC; `--live` refreshes locally instead. If the PC can't be reached, the local copy is served.
- **Setting up (once):** the Mac had the full history, so the PC first takes the Mac's databases: Mac `run_week.py --serve --host 0.0.0.0 --live`, then PC `run_week.py --serve --host 0.0.0.0 --copy-from <Mac address>` (downloads, then runs as a normal live server; the address is not saved).

## Consequences
- The Mac shows the PC's numbers as of its start; restart to load newer ones. The page's Refresh button on the Mac refreshes that local copy, which then drifts from the PC.
- Changes made on the Mac's copy (imports, settings) don't go back to the PC: do those on the PC's site.
- Windows asks once to let Python through the firewall; allow it on private networks.
