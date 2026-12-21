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

from typing import Optional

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
    """Rows sorted oldest first per player. -> (before, after): `before[i]` = the player's sums over his rows before
    row i; `after` = [n players] sums over all his rows, decayed to his last season. values: [n, c]. Each season back
    counts season_decay as much."""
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


def solve_means(prob_over_under, line, p_over, lo=1e-4, steps: int = 45):
    """Vectorised: the means at which the push-excluded P(over) equals p_over (clipped to .02-.98), by bisection.
    prob_over_under(means) -> (P(X > line), P(X < line)) arrays, P(over) rising with the mean."""
    line = np.asarray(line, dtype=float)
    p = np.clip(np.asarray(p_over, dtype=float), 0.02, 0.98)
    a, b = np.full(line.shape, float(lo)), np.maximum(10.0, line * 6 + 10)
    for _ in range(steps):
        mid = (a + b) / 2.0
        over, under = prob_over_under(mid)
        tot = over + under
        high = np.where(tot > 0, over / np.maximum(tot, 1e-300), 0.5) > p
        b, a = np.where(high, mid, b), np.where(high, a, mid)
    return (a + b) / 2.0
