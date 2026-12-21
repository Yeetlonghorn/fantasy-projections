# 0026: DraftKings contest history from Owner uploads; profit/loss from the entry history

The Owner wants past DraftKings contests saved for analysis and a profit/loss record for NFL and NBA (2026-12-20). DraftKings has no public API and we never automate a login (ADR 0006), so the data comes from two files the Owner downloads from draftkings.com and uploads on the Contests page (`web/contests.html`, `fp/contests.py`):

- **Entry history** (My Contests > History > Download Entry History): one row per Owner entry with entry fee and winnings, every sport. It is the only source of profit/loss (Owner's choice over typing fees by hand), because the full results file has no fees or prizes. Ticket winnings count as winnings (shown separately).
- **Full contest results** (contest-standings-<contest id>.csv): every entry in the field with rank, points and lineup, plus actual ownership and DK points per player. The contest id comes from the file name, else from the Owner's entry ids found in the entry history, else typed by the Owner.

The Owner's DraftKings username is saved (Owner's OK) in `app_settings` to find their lineups in a results file. All tables live in `fp.db` (not split by sport) so one database holds the whole record and the PC snapshot (ADR 0024) carries it. Columns are found by header name, and both imports are idempotent; the uploaded file is kept under `data/raw/dk_contests/`. Contest players are stored by DraftKings name only, not yet matched to Sleeper ids.

**Update 2026-12-21 (Owner's request):** the page shows NFL and NBA together with filters, and contests can be deleted. A delete is a marker in `dk_deleted_contests`, not removed rows: the entry history file always holds every contest, so really removing rows would bring them back on the next upload. Deleting changes the profit/loss record, so the page always says how many contests are left out and their profit/loss, and can restore them.
