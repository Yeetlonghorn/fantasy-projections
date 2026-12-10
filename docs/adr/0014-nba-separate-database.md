# NBA lives in its own database, keyed by game day

NBA data goes in a separate SQLite file (`data/nba.db`) with its own schema module, keyed by game day (an ET date) instead of `(season, week)`. We rejected adding a `sport` column to every table in `fp.db`: that would touch every NFL query and migration on `main`, NBA and NFL team abbreviations collide (DAL, DEN, DET, HOU, LAC, MIA, MIN, PHI…), and NBA has no weeks.

## Consequences
- NFL tables, queries and migrations stay untouched.
- Ingest, API and pipeline code that is shared gets parameterised by sport (or gets an NBA twin) instead of filtering on a column.
- Cross-sport views (e.g. one page of all lineups) would need to read two databases.
