"""NBA prop markets and DraftKings NBA Classic scoring (shared contract: change only through the CEO).

Market keys: the single stats are nba_db.STATS (pts reb ast fg3m stl blk tov); combos are named by their
parts. RotoWire's suffixes map onto these in fp.ingest.nba_rotowire.
Combos are stored and given a consensus, but stat means and DK points come from single stats only
(nba-plan: combos only as a check).
"""
from __future__ import annotations

from typing import Dict, Mapping, Optional, Tuple

from fp.nba_db import STATS

# Combo market -> the single stats it adds up.
COMBOS: Dict[str, Tuple[str, ...]] = {
    "pts_reb_ast": ("pts", "reb", "ast"),
    "pts_reb": ("pts", "reb"),
    "pts_ast": ("pts", "ast"),
    "reb_ast": ("reb", "ast"),
    "stl_blk": ("stl", "blk"),
}

MARKETS: Tuple[str, ...] = tuple(STATS) + tuple(COMBOS)

# DraftKings NBA Classic: points per unit of each stat.
DK_SCORING: Dict[str, float] = {
    "pts": 1.0, "fg3m": 0.5, "reb": 1.25, "ast": 1.5, "stl": 2.0, "blk": 2.0, "tov": -0.5,
}
# Bonuses, once per game, over these stats (10+ in two / three of them): double-double +1.5, triple-double +3.
# A triple-double also earns the double-double bonus (+4.5 in all), as DraftKings scores it.
# Applied by the simulation (#8), not by dk_points().
DK_DD_STATS: Tuple[str, ...] = ("pts", "reb", "ast", "blk", "stl")
DK_DOUBLE_DOUBLE = 1.5
DK_TRIPLE_DOUBLE = 3.0


def dk_points(stats: Mapping[str, Optional[float]]) -> float:
    """DK points of a stat line, without double/triple-double bonuses; missing or None stats count 0."""
    return sum(w * float(stats.get(s) or 0.0) for s, w in DK_SCORING.items())


def dk_bonus(stats: Mapping[str, Optional[float]]) -> float:
    """DD/TD bonus of one stat line: +1.5 for a double-double, +4.5 (1.5 + 3) for a triple-double."""
    n = sum(1 for s in DK_DD_STATS if (stats.get(s) or 0) >= 10)
    return (DK_DOUBLE_DOUBLE if n >= 2 else 0.0) + (DK_TRIPLE_DOUBLE if n >= 3 else 0.0)
