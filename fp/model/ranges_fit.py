"""Fitting helpers shared by fp.model.nba_ranges_fit and fp.model.nfl_ranges_fit (ADR 0029)."""
from __future__ import annotations

from typing import Any, Callable, Dict, Sequence, Tuple

import numpy as np
from scipy import optimize

from fp.model import ranges

KS = (5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 320.0, 640.0, None)    # games everyone's range counts for; None = only it
DECAYS = (1.0, 0.5)                                              # what each older season of his own misses counts
MIN_POSITION_ROWS = 300


def clustered_se(diff, player) -> float:
    """Standard error of the mean difference, games of one player counted as related."""
    s = np.bincount(player, diff)
    k = np.bincount(player, minlength=len(s))
    return float(np.sqrt(((s - diff.mean() * k) ** 2).sum()) / len(diff))


def surrounding_average(player, season, x, h: int, least: int):
    """Mean of x over the player's h games either side in the same season, his own game left out; NaN with fewer than
    `least` of them. Rows in time order within a player."""
    order = np.argsort(player, kind="stable")
    p, s, v = np.asarray(player)[order], np.asarray(season)[order], np.asarray(x, dtype=float)[order]
    n = len(p)
    total, count = np.zeros(n), np.zeros(n)
    for k in [d for d in range(-h, h + 1) if d]:
        j = np.arange(n) + k
        inside = np.clip(j, 0, n - 1)
        ok = (j == inside) & (p[inside] == p) & (s[inside] == s)
        total += np.where(ok, v[inside], 0.0)
        count += ok
    out = np.full(n, np.nan)
    out[order] = np.where(count >= least, total / np.maximum(count, 1), np.nan)
    return out


def fit_count_shape(y, mean) -> Tuple[float, float]:
    """(phi, tau) of everyone's variance phi x mean + tau x mean^2, by negative binomial likelihood."""
    def loss(t):
        return -float(ranges.nb_logpmf(y, mean, ranges.nb_size(mean, 1.0, 1.0 + np.exp(t[0]), np.exp(t[1]))).mean())
    o = optimize.minimize(loss, [-1.0, -4.0], method="Nelder-Mead", options={"xatol": 0.02, "fatol": 1e-6})
    return round(float(1.0 + np.exp(o.x[0])), 4), round(float(np.exp(o.x[1])), 5)


def fit_blend(player, season, position, miss, counts, train, loglik: Callable, positions: Sequence[str],
              relative: bool) -> Tuple[Dict[str, Any], np.ndarray]:
    """The k / season_decay / position factors with the best log likelihood on the training rows, and every row's
    factor from the player's games before it. miss: scaled squared misses; counts: which rows have one.
    loglik(factor, rows) -> per row. relative: position factors against the average miss instead of 1."""
    used = train & counts
    capped = np.minimum(miss, ranges.MISS_CAP)
    miss_mean = round(float(capped[used].mean()), 4)
    v = np.stack([capped / miss_mean * counts, counts.astype(float)], axis=1)
    base = float(miss[used].mean()) if relative else 1.0
    pos = {q: round(float(miss[used & (position == q)].mean()) / base, 3) for q in positions
           if (used & (position == q)).sum() >= MIN_POSITION_ROWS}
    ref = np.array([pos.get(q, 1.0) for q in position])
    best = None
    for decay in DECAYS:
        before = ranges.past_sums(player, season, v, decay)[0]
        for by_position in ((False, True) if len(pos) > 1 else (False,)):
            for k in KS:
                if k is None and decay != DECAYS[0]:
                    continue
                f = ranges.blend_factor(before[:, 0], before[:, 1], k, ref if by_position else np.ones(len(miss)))
                ll = float(loglik(f, train).mean())
                if best is None or ll > best[0] + 1e-9:
                    best = (ll, {"k": k, "season_decay": decay, "miss_mean": miss_mean,
                                 "position": pos if by_position else {}}, f)
    return best[1], best[2]
