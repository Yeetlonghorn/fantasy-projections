"""NBA minutes-first simulation of DK points (#8). Pure numpy, no database.

PROVISIONAL constants, pending the Owner on issue #8: N_SIMS 5000, MINUTES_SD 6.0 (normal minutes, clipped to
0-48), the stat dispersions of fp.model.nba_props (negative binomial for pts/reb/ast/fg3m, Poisson for
stl/blk/tov).

Method: draw minutes M ~ clip(Normal(projected minutes, MINUTES_SD), 0, 48); scale_i = M_i / mean(M) (so every
stat keeps its market mean). Each stat is then drawn given minutes with mean = market mean x scale_i. The
conditional dispersion is widened/narrowed so the TOTAL spread (minutes variation included) matches the market's
base distribution: cv2 = var(scale); NB size r_cond = (1 + cv2) / (1/r - cv2); Poisson when 1/r <= cv2 or
r_cond > 1000. DK points per draw = linear scoring + double-double (+1.5, two of pts/reb/ast/blk/stl at 10+) and
triple-double (+3 more, three of them) bonuses. Reported mean = exact linear mean + simulated mean bonus; p10 =
Floor, p50 = Median, p90 = Ceiling. Limitation: when the minutes variance alone is already as large as the market
spread (cv2 >= 1/r, roughly players under 27-30 minutes with MINUTES_SD 6) or for Poisson stats, the total spread
is WIDER than the prop distribution (minutes variance sits on top of it). Seeded per player and game day, so reruns give identical numbers.
"""
from __future__ import annotations

import zlib
from typing import Dict, Optional

import numpy as np

from fp import nba_markets
from fp.model import nba_props
from fp.model.simulate import summarize

N_SIMS = 5000
MINUTES_SD = 6.0
MAX_MINUTES = 48.0


def seed_for(game_day: str, player_id: str) -> int:
    return zlib.crc32(("%s|%s" % (game_day, player_id)).encode("utf-8"))


def _draw(rng: np.random.Generator, stat: str, mean: float, scale: np.ndarray) -> np.ndarray:
    n = len(scale)
    if mean <= 0:
        return np.zeros(n)
    mu = mean * scale
    if stat in nba_props.POISSON or stat not in nba_props.NB_SIZE:
        return rng.poisson(mu).astype(float)
    cv2 = float(scale.var())
    gap = 1.0 / nba_props.NB_SIZE[stat] - cv2
    if gap <= 1e-9:
        return rng.poisson(mu).astype(float)
    r = (1.0 + cv2) / gap
    if r > 1000:
        return rng.poisson(mu).astype(float)
    safe = np.maximum(mu, 1e-12)
    out = rng.negative_binomial(r, r / (r + safe)).astype(float)
    out[mu <= 0] = 0.0
    return out


def simulate_player(means: Dict[str, float], minutes: Optional[float], seed: int, n: int = N_SIMS) -> dict:
    """-> {mean, sd, p10, p50, p90, bonus, stat_sd {stat: sd}} for one player's stat means and projected minutes."""
    rng = np.random.default_rng(seed)
    if minutes is None or minutes <= 0:
        scale = np.ones(n)
    else:
        m = np.clip(rng.normal(minutes, MINUTES_SD, n), 0.0, MAX_MINUTES)
        scale = m / m.mean()
    draws = {s: _draw(rng, s, float(v), scale) for s, v in means.items() if s in nba_markets.DK_SCORING}
    pts = np.zeros(n)
    for s, d in draws.items():
        pts += nba_markets.DK_SCORING[s] * d
    n_dd = np.zeros(n)
    for s in nba_markets.DK_DD_STATS:
        if s in draws:
            n_dd += (draws[s] >= 10)
    bonus = nba_markets.DK_DOUBLE_DOUBLE * (n_dd >= 2) + nba_markets.DK_TRIPLE_DOUBLE * (n_dd >= 3)
    bonus_mean = float(bonus.mean())
    mean = nba_markets.dk_points(means) + bonus_mean
    out = summarize(pts + bonus, exact_mean=mean)
    out["bonus"] = bonus_mean
    out["stat_sd"] = {s: float(d.std()) for s, d in draws.items()}
    return out
