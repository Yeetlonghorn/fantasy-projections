"""Sharing a team's total out to its players in every simulated game (fp.model.nba_box_sim, fp.model.nfl_box_sim)."""
from __future__ import annotations

import numpy as np

ROUNDS = 6                      # passes to bring averages onto the projected ones
TINY = 1e-12


def share_out(rng: np.random.Generator, total: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """[players, n] counts adding up to total [n], by weight [players, n]."""
    s = weight.sum(0)
    p = (weight / np.maximum(s, TINY)).T
    out = rng.multinomial(np.where(s > 0, total, 0).astype(np.int64), p).T
    return out.astype(float)


def weights(target: np.ndarray, total: np.ndarray, minutes: np.ndarray, form: np.ndarray) -> np.ndarray:
    """[players, n] weights whose shares of `total` average out to each player's target."""
    base = minutes * form
    if target.sum() <= 0:
        return np.zeros_like(base)
    want = target / target.sum() * total.mean()
    c = np.where(base.mean(1) > 0, target / np.maximum(base.mean(1), TINY), 0.0)
    for _ in range(ROUNDS):
        w = c[:, None] * base
        got = (w * (total / np.maximum(w.sum(0), TINY))).mean(1)
        c = c * np.where(got > 0, want / np.maximum(got, TINY), 0.0)
    return c[:, None] * base
