# Sleeper player IDs are the canonical player key

Every source (RotoWire, DraftKings, ESPN, nflverse) maps onto Sleeper's player_id through player_aliases. Sleeper has a free, complete player list including IDP positions and is also a league-sync target, so one ID serves projections and leagues.

NBA uses the same rule: Sleeper NBA player_id is the key, and RotoWire, DraftKings and ESPN map onto it by name + team, because Sleeper NBA has no ESPN IDs (in its own database, ADR 0014).
