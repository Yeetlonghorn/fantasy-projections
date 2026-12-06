"""Fantasy scoring from fp.markets (std / half / ppr / dk) plus DraftKings DST scoring."""
from __future__ import annotations

import numpy as np

from fp.markets import DK_BONUSES, SCORING, SCORING_SYSTEMS

DST_WEIGHTS = {"sacks": 1, "def_int": 2, "fum_rec": 2, "def_td": 6, "safety": 2, "blocked_kick": 2}


def points(stats: dict, scoring: str) -> float:
    """Linear points from a stat dict (means or one realized line). DK bonuses NOT included."""
    return sum(w * (stats.get(k) or 0.0) for k, w in SCORING[scoring].items())


def dk_bonus(stats: dict) -> float:
    """DK yardage bonuses for one realized stat line."""
    return sum(b for k, (thr, b) in DK_BONUSES.items() if (stats.get(k) or 0.0) >= thr)


def game_points(stats: dict, scoring: str) -> float:
    """Points for a realized stat line (bonuses included for dk)."""
    return points(stats, scoring) + (dk_bonus(stats) if scoring == "dk" else 0.0)


def points_draws(draws: dict[str, np.ndarray], scoring: str) -> np.ndarray:
    n = len(next(iter(draws.values())))
    pts = np.zeros(n)
    for k, w in SCORING[scoring].items():
        if k in draws:
            pts += w * draws[k]
    if scoring == "dk":
        for k, (thr, b) in DK_BONUSES.items():
            if k in draws:
                pts += b * (draws[k] >= thr)
    return pts


def dst_points_allowed(pa):
    """DK DST points-allowed tiers; works on scalars or arrays."""
    pa = np.asarray(pa)
    return np.select([pa <= 0, pa <= 6, pa <= 13, pa <= 20, pa <= 27, pa <= 34], [10, 7, 4, 1, 0, -1], -4)


def dst_points(stats: dict) -> float:
    return sum(w * (stats.get(k) or 0.0) for k, w in DST_WEIGHTS.items()) + float(
        dst_points_allowed(stats.get("pts_allowed", 21)))


__all__ = ["SCORING_SYSTEMS", "points", "dk_bonus", "game_points", "points_draws", "dst_points",
           "dst_points_allowed", "DST_WEIGHTS"]
