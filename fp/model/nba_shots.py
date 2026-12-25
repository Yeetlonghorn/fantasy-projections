"""NBA points built from made shots (ADR 0038): points = 3 x threes + 2 x twos + free throws, each a count of its own.

One bell-like count for points (negative binomial, ADR 0029) has the right width but too long a high side. Made shots
come closer to the real shape: threes and twos are close to Poisson, free throws come in bunches. Only the simulation
uses it (draw_points); his average comes from fp.model.nba_props.solve_mean. Curves is for the fit.

Fitted part (nba_db.DEFAULT_RANGES["stats"]["pts"]["shots"], fp.model.nba_ranges_fit):
  spread        variance / average of made threes, twos and free throws, given his minutes
  mix           everyone's share of points from threes and from free throws
  prior         how many points everyone's mix counts for against the player's own
  season_decay  what each older season of his own points counts
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np
from scipy import special

TOP = 110                                                              # more points than this never happens
_THREES = np.array([0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.75, 0.9])     # grid: share of points from threes ...
_FREE = np.array([0.0, 0.06, 0.12, 0.22, 0.35, 0.6])                   # ... and from free throws
_MEANS = np.concatenate([np.arange(0.0, 6.0, 0.25), np.arange(6.0, 20.0, 0.5), np.arange(20.0, 86.0, 1.0)])
MOST_THREES = 0.9          # threes never carry more than this share of a player's average points


def player_mix(sums, part: Dict[str, Any]) -> np.ndarray:
    """[n, 2] shares of points from threes and free throws. sums: [n, 3] his past points, points from threes, points
    from free throws, older seasons already faded."""
    sums = np.asarray(sums, dtype=float).reshape(-1, 3)
    prior = float(part["prior"])
    return (sums[:, 1:] + prior * np.asarray(part["mix"], dtype=float)) / (sums[:, :1] + prior)


def _pmf(mean: np.ndarray, spread: float, step: int) -> np.ndarray:
    """[means, TOP] chance of `step` x count points; mean = average count."""
    k = np.arange((TOP - 1) // step + 1)
    mean = np.maximum(mean, 1e-12)[:, None]
    r = mean / (spread - 1.0)
    out = np.zeros((len(mean), TOP))
    out[:, ::step] = np.exp(special.gammaln(k + r) - special.gammaln(r) - special.gammaln(k + 1.0)
                            - r * np.log(spread) + k * np.log((spread - 1.0) / spread))
    return out


@lru_cache(maxsize=4)
def _table(spread: Tuple[float, float, float]) -> np.ndarray:
    """P(points <= x) on the grid: [threes share, free throw share, average, x]."""
    size = 2 * TOP
    out = np.empty((len(_THREES), len(_FREE), len(_MEANS), TOP))
    for i, a in enumerate(_THREES):
        three = np.fft.rfft(_pmf(_MEANS * a / 3.0, spread[0], 3), size)
        for j, b in enumerate(_FREE):
            b = min(b, 1.0 - a)
            two = np.fft.rfft(_pmf(_MEANS * (1.0 - a - b) / 2.0, spread[1], 2), size)
            free = np.fft.rfft(_pmf(_MEANS * b, spread[2], 1), size)
            # two steps: a product of three would wrap past `size`
            both = np.fft.rfft(np.fft.irfft(three * two, size)[:, :TOP], size)
            out[i, j] = np.cumsum(np.maximum(np.fft.irfft(both * free, size)[:, :TOP], 0.0), axis=1)
    np.minimum(out, 1.0, out=out)
    out.flags.writeable = False
    return out


def _at(grid: np.ndarray, v) -> Tuple[np.ndarray, np.ndarray]:
    v = np.clip(np.asarray(v, dtype=float), grid[0], grid[-1])
    i = np.clip(np.searchsorted(grid, v, side="right") - 1, 0, len(grid) - 2)
    return i, (v - grid[i]) / (grid[i + 1] - grid[i])


class Curves:
    """P(points <= x) of each row at any average: rows share nothing, x and the mix are fixed per row."""

    def __init__(self, x, mix, spread: Sequence[float]):
        x = np.floor(np.asarray(x, dtype=float)).astype(int)
        mix = np.asarray(mix, dtype=float).reshape(-1, 2)
        t = _table(tuple(float(s) for s in spread))
        (i, a), (j, b) = _at(_THREES, mix[:, 0]), _at(_FREE, mix[:, 1])
        k = np.clip(x, 0, TOP - 1)
        rows = 0.0
        for di, wi in ((0, 1.0 - a), (1, a)):
            for dj, wj in ((0, 1.0 - b), (1, b)):
                rows = rows + (wi * wj)[:, None] * t[i + di, j + dj, :, k]
        self._rows = np.where(x[:, None] < 0, 0.0, rows)

    def __call__(self, mean) -> np.ndarray:
        """[rows, n] averages -> [rows, n] chances."""
        i, w = _at(_MEANS, mean)
        r = np.arange(len(self._rows))[:, None]
        return self._rows[r, i] * (1.0 - w) + self._rows[r, i + 1] * w


def _count(rng: np.random.Generator, mean: float, scale: np.ndarray, spread: float) -> np.ndarray:
    if mean <= 0:
        return np.zeros(len(scale))
    mu = np.maximum(mean * scale, 1e-9)
    return rng.negative_binomial(mu / (spread - 1.0), 1.0 / spread).astype(float)


def draw_points(rng: np.random.Generator, mean: float, scale: np.ndarray, spread: Sequence[float], mix: Sequence[float],
                threes: Optional[np.ndarray] = None, threes_mean: float = 0.0) -> np.ndarray:
    """Points of every simulated game with this average. threes: his threes in the same games, so a hot night from
    deep is one night in both stats; drawn here when he has none, or when they alone would pass his points."""
    if mean <= 0:
        return np.zeros(len(scale))
    if threes is None or threes_mean <= 0 or 3.0 * threes_mean > MOST_THREES * mean:
        threes_mean = mean * min(mix[0], MOST_THREES) / 3.0
        threes = _count(rng, threes_mean, scale, spread[0])
    rest = mean - 3.0 * threes_mean
    free = rest * min(mix[1] / max(1.0 - mix[0], 1e-9), 1.0)
    return 3.0 * threes + 2.0 * _count(rng, (rest - free) / 2.0, scale, spread[1]) + _count(rng, free, scale, spread[2])
