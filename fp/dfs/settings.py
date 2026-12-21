"""Fitted double-up field settings, per sport and slate size (what each means: fp.dfs.field.DEFAULTS).

Copied by hand from `python -m fp.dfs.ownership_tuning` on 2026-12-21: 4 NFL and 6 NBA double-ups, Dec 10-20.
NFL swap_share is not measured: none of those slates had late news that changed a swap, so it is
still the starting guess. NBA swap_share is a rough estimate: the misses hardly differ between shares."""
from __future__ import annotations

SMALL_GAMES = 5   # "small" slate = this many games or fewer (ADR 0028)

FITTED = {
    "nfl": {"small": {"noise": 0.2, "fill_trust": 1.0, "swap_share": 0.25},
            "big": {"noise": 0.2, "fill_trust": 1.0, "swap_share": 0.25}},
    "nba": {"small": {"noise": 0.35, "fill_trust": 0.55, "swap_share": 0.5},
            "big": {"noise": 0.2, "fill_trust": 0.55, "swap_share": 0.5}},
}
STEEPNESS = {"nfl": 1.5, "nba": 0.3}   # the baseline's one setting (field.baseline), fitted the same way
