# NBA minutes projection: resources

## Knowledge

- [Code: fp/model/nba_minutes.py](../fp/model/nba_minutes.py)
  The module docstring at the top is the whole method in 15 lines, with every constant. Use for: implied minutes, the blend, the 240 fill, OUT redistribution.
- [Code: fp/model/nba_project.py](../fp/model/nba_project.py) (lines 1-30 and 184-267)
  How players get sorted into prop / fill / OUT groups and how the pieces are wired. Use for: who gets which method.
- [Code: fp/model/nba_rates.py](../fp/model/nba_rates.py)
  Per-minute rates (season-weighted) and recent minutes. Use for: where the divisor in implied minutes comes from.
- [GLOSSARY.md](../GLOSSARY.md)
  The repo's official terms: implied minutes, recent minutes, OUT minutes. Lessons use these words exactly.
- Live data: `data/nba.db`, tables `fp_projections` (minutes, implied_minutes, recent_minutes, minutes_source) and `stat_projections`.

## Wisdom (Communities)

- Not yet chosen. Candidates to look into: DFS-focused NBA modelling communities (e.g. r/dfsports) for how others turn prop lines into minutes.

## Gaps

- No outside write-up yet on "implied minutes from props" as a method. Worth finding one to check this approach against.
