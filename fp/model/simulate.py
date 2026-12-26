"""Monte Carlo per player: stat means -> joint draws -> fantasy distribution per scoring system.

Since ADR 0048 the projections draw both teams of a game together (fp.model.nfl_box_sim). This draws one player by
himself: runs from before that, replays without it, and a game the whole-game simulation cannot draw.

Structure (keeps volume and yards correlated, which drives sd and the DK 100/300-yard bonuses):
  passing:   att ~ NB(r=60); cmp ~ Bin(att, cmp%); yds ~ Gamma(1.2*cmp, ypc/1.2) (per-completion CV ~.9)
             TDs ~ Poisson(lam * (0.4 + 0.6*yds/E[yds])); INT ~ Poisson(lam * att/E[att])
  rushing:   att ~ NB(r=15); yds ~ Gamma(0.7*att, ypc/0.7) (per-carry CV ~1.2)
             TDs ~ Poisson(lam * (0.3 + 0.7*att/E[att]))
  receiving: tgt ~ NB(r=10); rec ~ Bin(tgt, catch%); yds ~ Gamma(1.2*rec, ypr/1.2)
             TDs ~ Poisson(lam * (0.3 + 0.7*rec/E[rec]))
  fumbles_lost, two_pt ~ Poisson.
Player ranges (ADR 0029): `ranges` (fp.model.nfl_ranges.NflRanges.for_player) replaces the fixed volume spread
(the r above) and yards-per-touch spread (the gamma shapes above) with the player's fitted ones, the same ones the
price solver used; a part that is None, or no ranges at all, keeps the fixed one.
TD multipliers have expectation 1, so stat means are preserved. Reported fantasy mean = exact linear
mean of the stat means (+ simulated expected bonus for dk); sd/quantiles come from the draws, shifted
by the small Monte Carlo error in the linear part. The band is widened if needed so p10 <= mean <= p90.
"""
from __future__ import annotations

import zlib

import numpy as np

from fp.markets import SCORING, SCORING_SYSTEMS
from fp.model.ranges import nb_size
from fp.model.scoring import points, points_draws

N_SIMS = 5000
# Each run also saves every player's simulated DK points "if he plays" as this many evenly spaced percentiles
# ((k + 0.5) / QUANTILES), for the Cash % simulation (fp.dfs.cash, ADR 0029). float16: 0.03 points apart at 60.
QUANTILES = 64
# The fixed spreads per group (volume r, yards-per-touch gamma shape), used where a player range is missing.
FIXED_SIZE = {"pass": 60.0, "rush": 15.0, "rec": 10.0}
FIXED_SHAPE = {"pass": 1.2, "rush": 0.7, "rec": 1.2}


def seed_of(key: str) -> int:
    return zlib.crc32(key.encode())


def _nb(rng, mean, r, n):
    if mean <= 0:
        return np.zeros(n)
    return rng.negative_binomial(r, r / (r + mean), n).astype(float)


def _gamma_sum(rng, count, mean_per, k):
    """Sum of `count` iid gammas with mean mean_per and shape k each."""
    shape = np.maximum(count * k, 1e-12)
    y = rng.gamma(shape, mean_per / k)
    return np.where(count > 0, y, 0.0)


def _poisson(rng, lam):
    return rng.poisson(np.maximum(lam, 0.0)).astype(float)


def volume_and_shape(ranges, group: str, volume_mean: float) -> tuple[float, float]:
    """(negative binomial size, gamma shape per touch) of one group."""
    size, shape = FIXED_SIZE[group], FIXED_SHAPE[group]
    r = (ranges or {}).get(group) or {}
    if r.get("volume") is not None:
        size = float(nb_size(volume_mean, *r["volume"]))
    return size, float(r["shape"]) if r.get("shape") is not None else shape


def simulate_stats(means: dict, n: int = N_SIMS, seed: int | str = 0, ranges: dict | None = None) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed_of(seed) if isinstance(seed, str) else seed)
    g = lambda k: float(means.get(k) or 0.0)  # noqa: E731
    d = {}
    # passing
    ma, mc, my = g("pass_att"), g("pass_cmp"), g("pass_yds")
    if ma > 0.5 and my > 0:
        mc = mc if 0 < mc < ma else 0.65 * ma
        size, shape = volume_and_shape(ranges, "pass", ma)
        att = _nb(rng, ma, size, n)
        cmp_ = rng.binomial(att.astype(int), min(mc / ma, 0.95)).astype(float)
        yds = _gamma_sum(rng, cmp_, my / mc, shape)
        d.update(pass_att=att, pass_cmp=cmp_, pass_yds=yds,
                 pass_tds=_poisson(rng, g("pass_tds") * (0.4 + 0.6 * yds / my)),
                 pass_int=_poisson(rng, g("pass_int") * att / ma))
    else:
        d.update(pass_att=np.full(n, ma), pass_cmp=np.full(n, mc), pass_yds=np.full(n, my),
                 pass_tds=_poisson(rng, np.full(n, g("pass_tds"))), pass_int=_poisson(rng, np.full(n, g("pass_int"))))
    # rushing
    mra, mry = g("rush_att"), g("rush_yds")
    if mra > 0.05 and mry > 0:
        size, shape = volume_and_shape(ranges, "rush", mra)
        att = _nb(rng, mra, size, n)
        yds = _gamma_sum(rng, att, mry / mra, shape)
        d.update(rush_att=att, rush_yds=yds, rush_tds=_poisson(rng, g("rush_tds") * (0.3 + 0.7 * att / mra)))
    else:
        d.update(rush_att=np.full(n, mra), rush_yds=np.full(n, mry), rush_tds=_poisson(rng, np.full(n, g("rush_tds"))))
    # receiving
    mt, mr, mry2 = g("targets"), g("rec"), g("rec_yds")
    if mr > 0.05 and mry2 > 0:
        if mt < mr:
            mt = mr / 0.7
        size, shape = volume_and_shape(ranges, "rec", mr)    # fitted on catches: a share of targets keeps their size
        tgt = _nb(rng, mt, size, n)
        rec = rng.binomial(tgt.astype(int), min(mr / mt, 0.98)).astype(float)
        yds = _gamma_sum(rng, rec, mry2 / mr, shape)
        d.update(targets=tgt, rec=rec, rec_yds=yds, rec_tds=_poisson(rng, g("rec_tds") * (0.3 + 0.7 * rec / mr)))
    else:
        d.update(targets=np.full(n, mt), rec=np.full(n, mr), rec_yds=np.full(n, mry2),
                 rec_tds=_poisson(rng, np.full(n, g("rec_tds"))))
    d["fumbles_lost"] = _poisson(rng, np.full(n, g("fumbles_lost")))
    d["two_pt"] = _poisson(rng, np.full(n, g("two_pt")))
    return d


def summarize(values: np.ndarray, exact_mean: float | None = None) -> dict:
    shift = 0.0 if exact_mean is None else exact_mean - float(values.mean())
    q10, q50, q90 = np.percentile(values, [10, 50, 90]) + shift
    mean = float(values.mean()) + shift
    # very skewed tiny projections (mostly-zero draws) can put the mean outside [p10, p90]; widen the band
    return {"mean": mean, "sd": float(values.std()), "p10": float(min(q10, mean)),
            "p50": float(q50), "p90": float(max(q90, mean))}


def quantile_grid(values: np.ndarray, shift: float = 0.0) -> bytes:
    """The saved form of one player's simulated DK points: QUANTILES percentiles, shifted like the reported mean."""
    q = np.percentile(values, (np.arange(QUANTILES) + 0.5) * 100.0 / QUANTILES) + shift
    return np.asarray(q, dtype="<f2").tobytes()


def unpack_quantiles(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f2").astype(float)


def fantasy_distribution(means: dict, n: int = N_SIMS, seed: int | str = 0, ranges: dict | None = None) -> tuple[dict, dict]:
    """-> ({scoring: {mean, sd, p10, p50, p90}, and for dk also "q": quantile_grid}, {stat: sd})."""
    return describe(means, simulate_stats(means, n, seed, ranges))


def describe(means: dict, draws: dict[str, np.ndarray]) -> tuple[dict, dict]:
    """fantasy_distribution of games already simulated."""
    out = {}
    for sc in SCORING_SYSTEMS:
        pts = points_draws(draws, sc)
        exact = points(means, sc)
        if sc == "dk":  # add the simulated expected yardage bonus to the exact linear mean
            exact += float((pts - sum(w * draws[k] for k, w in SCORING["dk"].items() if k in draws)).mean())
        out[sc] = summarize(pts, exact)
        if sc == "dk":
            out[sc]["q"] = quantile_grid(pts, exact - float(pts.mean()))
    return out, {k: float(v.std()) for k, v in draws.items()}
