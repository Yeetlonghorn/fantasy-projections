"""Range math shared by the NBA and NFL player ranges (ADR 0029). Pure numpy/scipy, no database.

A count stat with mean m has variance  factor x (phi x m + tau x m^2),  drawn as a negative binomial (Poisson when
that variance is not above m). phi and tau are the shape for everyone. factor is the blend for one player:

    factor = (sum of his past scaled squared misses + k x position factor) / (number of past games + k)

A scaled squared miss is (actual - expected)^2 / everyone's variance, capped at MISS_CAP (one freak game must not set
a player's range) and divided by the cap's own average, so an average player's factor is 1. k is how many games the
position / everyone part is worth; k = None means his own history adds nothing and only that part is used. phi, tau,
k and the position factors are fitted (fp.model.nba_ranges_fit, fp.model.nfl_ranges_fit).
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np
from scipy import special

MISS_CAP = 6.0
_MIN_EXCESS = 1e-3     # variance / mean - 1 below this is drawn as (nearly) Poisson


def nb_size(mu, factor, phi: float, tau: float):
    """Negative binomial size r whose variance is factor x (phi mu + tau mu^2) at mean mu."""
    mu = np.maximum(np.asarray(mu, dtype=float), 1e-9)
    excess = np.asarray(factor, dtype=float) * (phi + tau * mu) - 1.0     # variance / mean - 1
    return mu / np.maximum(excess, _MIN_EXCESS)


def nb_cdf(k, mu, r):
    """P(X <= k), vectorised; k < 0 gives 0."""
    k = np.floor(np.asarray(k, dtype=float))
    mu = np.maximum(np.asarray(mu, dtype=float), 1e-9)
    return np.where(k < 0, 0.0, special.betainc(r, np.maximum(k, 0.0) + 1.0, r / (r + mu)))


def nb_logpmf(y, mu, r):
    mu = np.maximum(np.asarray(mu, dtype=float), 1e-9)
    return (special.gammaln(y + r) - special.gammaln(r) - special.gammaln(y + 1.0) + r * np.log(r / (r + mu))
            + y * np.log(mu / (r + mu)))


def blend_factor(miss_sum, games, k: Optional[float], position=1.0):
    """The player's range factor (see the module text)."""
    if k is None:
        return np.asarray(position, dtype=float) * np.ones_like(np.asarray(games, dtype=float))
    return (np.asarray(miss_sum, dtype=float) + k * np.asarray(position, dtype=float)) / (np.asarray(games) + k)


def past_sums(player, season, values, season_decay: float):
    """Rows sorted oldest first per player. -> (before, after, last): `before[i]` = the player's sums over his rows
    before row i; `after` = [n players] sums over all his rows as of `last`, his last season. values: [n, c]. Each
    season back counts season_decay as much."""
    player, season = np.asarray(player), np.asarray(season)
    values = np.asarray(values, dtype=float)
    n_p = int(player.max()) + 1 if len(player) else 0
    state = np.zeros((n_p, values.shape[1]))
    last = np.zeros(n_p, dtype=int)
    before = np.zeros_like(values)
    for g in by_game_number(player):
        p = player[g]
        gap = np.where(last[p] > 0, season[g] - last[p], 0)
        state[p] *= (float(season_decay) ** gap)[:, None]
        before[g] = state[p]
        state[p] += values[g]
        last[p] = season[g]
    return before, state, last


def player_factors(player, season, miss, counts, part: Dict[str, Any], positions: Sequence[Optional[str]],
                   this_season: int):
    """Every player's factor going into this_season's next game. part: the fitted {k, season_decay, miss_mean,
    position}; miss / counts: per past game, the scaled squared miss and whether it counts; positions: per player."""
    by_position = part.get("position") or {}
    ref = np.array([float(by_position.get(p, 1.0)) for p in positions])
    if part.get("k") is None or not len(player):
        return ref
    v = np.stack([np.minimum(miss, MISS_CAP) / part["miss_mean"] * counts, counts.astype(float)], axis=1)
    _, sums, last = past_sums(player, season, v, part["season_decay"])
    sums = sums * (float(part["season_decay"]) ** np.maximum(this_season - last, 0))[:, None]
    return blend_factor(sums[:, 0], sums[:, 1], part["k"], ref)


def by_game_number(player):
    """[row indices of every player's 1st row, of every player's 2nd row, ...]."""
    player = np.asarray(player)
    if not len(player):
        return []
    order = np.argsort(player, kind="stable")
    p = player[order]
    start = np.r_[0, np.flatnonzero(np.diff(p)) + 1]
    counts = np.diff(np.r_[start, len(p)])
    number = np.empty(len(p), dtype=int)
    number[order] = np.arange(len(p)) - np.repeat(start, counts)
    idx = np.argsort(number, kind="stable")
    return np.split(idx, np.flatnonzero(np.diff(number[idx])) + 1)


class SolvedPrices:
    """Means already solved, kept in memory so the next refresh solves only the prices whose inputs moved. A key must
    hold every input of its price, unrounded. The least recently used are dropped past `limit`; safe across threads."""

    def __init__(self, limit: int):
        self.limit = limit
        self.solved = 0          # how many prices were solved, not reused
        self._means: Dict[tuple, float] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._means)

    def clear(self) -> None:
        with self._lock:
            self._means.clear()
            self.solved = 0

    def means(self, keys: Sequence[tuple], solve: Callable[[np.ndarray], Sequence[float]]) -> List[float]:
        """The mean of every key. solve(row numbers) -> the means of those rows, asked once per key not known yet."""
        with self._lock:
            out = {k: self._means[k] for k in keys if k in self._means}
        new = {k: i for i, k in enumerate(keys) if k not in out}
        if new:
            out.update(zip(new, (float(m) for m in solve(np.array(list(new.values()))))))
        with self._lock:
            self.solved += len(new)
            for k in keys:
                self._means.pop(k, None)
                self._means[k] = out[k]                  # last = most recently used
            while len(self._means) > self.limit:
                del self._means[next(iter(self._means))]
        return [out[k] for k in keys]


def solve_means(prob_over_under, line, p_over):
    """Vectorised: the means at which the push-excluded P(over) equals p_over (clipped to .02-.98), by bisection.
    prob_over_under(means) -> (P(X > line), P(X < line)) arrays, P(over) rising with the mean."""
    line = np.asarray(line, dtype=float)
    p = np.clip(np.asarray(p_over, dtype=float), 0.02, 0.98)
    a, b = np.full(line.shape, 1e-4), np.maximum(10.0, line * 6 + 10)
    for _ in range(45):
        mid = (a + b) / 2.0
        over, under = prob_over_under(mid)
        tot = over + under
        high = np.where(tot > 0, over / np.maximum(tot, 1e-300), 0.5) > p
        b, a = np.where(high, mid, b), np.where(high, a, mid)
    return (a + b) / 2.0
