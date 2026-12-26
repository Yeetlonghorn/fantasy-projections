"""DraftKings DST projection, every number fitted on 2015-2025 nflverse team-games (ADR 0021; fp.model.dst_fit
writes dst_params.json).

Means (d = opponent implied - 22.5, margin = own implied - opponent implied; history = last 6 games):
  sacks      exp(const + a*d + own*(own sacks avg - league) + opp*(opponent's sacks-taken avg - league));
             with defender sack props (ADR 0022): c * sum(listed defenders' props) + that model * (1 - their share)
  INT        opposing starting QB's pass_int prop consensus (100%, ADR 0020); without that prop:
             exp(const + a*d + b*margin + own*(own INTs avg - lg) + opp*(opponent's INTs-thrown avg - lg))
  fumble rec exp(const + a*d)   (own recoveries / opponent's fumbles lost carried no signal out of sample)
  def/ST TD  per_int * INT mean + per_fr * fumble rec mean + other (return and blocked-kick TDs)
  safety, blocked kick (punt/FG/PAT): league rates
Simulation: points allowed drawn from historical scores of offenses with a similar implied total (Gaussian kernel),
tilted so the mean = implied + the historical offset (keeps the real lumps at 3/7/10/13/14/17/20/24/27); sacks,
INTs, fumble recoveries Poisson around mean * exp(k*(PA - implied)) normalized to mean 1 (fitted k per stat);
TDs = Binomial(INT draws, per_int) + Binomial(FR draws, per_fr) + Poisson(other). DK: sack 1, INT 2, FR 2, TD 6,
safety 2, block 2; PA 0:10, 1-6:7, 7-13:4, 14-20:1, 21-27:0, 28-34:-1, 35+:-4.
"""
from __future__ import annotations

import json
import zlib
from functools import lru_cache

import numpy as np

from fp.model.dst_fit import PARAMS_PATH, pa_pmf, stat_mean
from fp.model.scoring import DST_WEIGHTS, dst_points_allowed
from fp.model.simulate import N_SIMS, quantile_grid, summarize

TD_PARTS = ("int_td", "fum_td", "kick_td")   # interception return, fumble return, kick / punt / blocked-kick return


@lru_cache(maxsize=1)
def params() -> dict:
    return json.loads(PARAMS_PATH.read_text())


@lru_cache(maxsize=256)
def _pmf(implied: float) -> np.ndarray:
    return pa_pmf(params(), implied)


def points_allowed_pmf(opp_implied: float) -> np.ndarray:
    """Chance of the opponent scoring 0, 1, 2, ... points."""
    return _pmf(round(float(opp_implied), 2))


def dst_means(ctx: dict) -> dict:
    p = params()
    opp_imp = ctx["opp_implied"]
    imp = ctx.get("implied", opp_imp)
    h, oh = ctx.get("hist") or {}, ctx.get("opp_hist") or {}
    qb_int = ctx.get("opp_qb_int")  # (mean, n_books) of the opposing starter's pass_int props, or None
    sacks = stat_mean(p, "sacks", opp_imp, imp, h.get("sacks"), oh.get("sacks_taken"))
    sm = ctx.get("sack_market")  # fp.model.dst_sacks: {'mean', 'market', 'share', 'n_books'} or None
    if sm:
        sacks = sm["mean"]
    ints = qb_int[0] if qb_int else stat_mean(p, "def_int", opp_imp, imp, h.get("def_int"), oh.get("int_thrown"))
    fr = stat_mean(p, "fum_rec", opp_imp, imp, h.get("fumbles_rec"), oh.get("fum_lost"))
    td = p["td"]
    pmf = points_allowed_pmf(opp_imp)
    return {"sacks": sacks, "def_int": ints, "fum_rec": fr,
            "def_td": td["per_int"] * ints + td["per_fr"] * fr + td["other"],
            "safety": p["safety"], "blocked_kick": p["blocked_kick"],
            "pts_allowed": float(pmf @ np.arange(len(pmf)))}


def model_sacks(ctx: dict) -> float:
    """The fitted sacks mean alone (no defender props)."""
    h, oh = ctx.get("hist") or {}, ctx.get("opp_hist") or {}
    return stat_mean(params(), "sacks", ctx["opp_implied"], ctx.get("implied", ctx["opp_implied"]),
                     h.get("sacks"), oh.get("sacks_taken"))


def dst_sources(ctx: dict) -> dict:
    """stat -> n_books for the market-driven DST stats: def_int when the opposing QB has an INT prop (ADR 0020),
    sacks when the team's defenders have sack props (ADR 0022)."""
    out = {}
    qb_int = ctx.get("opp_qb_int")
    if qb_int:
        out["def_int"] = qb_int[1]
    if ctx.get("sack_market"):
        out["sacks"] = ctx["sack_market"]["n_books"]
    return out


def market_fraction(ctx: dict, means: dict) -> dict:
    """stat -> part of its mean that comes from a market (INTs 1; sacks only the listed defenders' part)."""
    out = {}
    if ctx.get("opp_qb_int"):
        out["def_int"] = 1.0
    sm = ctx.get("sack_market")
    if sm and means.get("sacks"):
        out["sacks"] = min(sm["market"] / means["sacks"], 1.0)
    return out


def project_dst(ctx: dict, n: int = N_SIMS) -> tuple[dict, dict, dict]:
    """-> (stat means, stat sds, DK summary {mean, sd, p10, p50, p90, q: simulate.quantile_grid})."""
    m = dst_means(ctx)
    pts, sds = dst_draws(m, float(ctx["opp_implied"]), ctx["team"], n)
    return m, sds, dict(summarize(pts), q=quantile_grid(pts))


def dst_draws(m: dict, opp_imp: float, team: str, n: int = N_SIMS) -> tuple[np.ndarray, dict]:
    """(simulated DK points, stat sds) of one DST from its stat means and the opponent's implied points."""
    draws = dst_stat_draws(m, opp_imp, team, n)
    pts = sum(w * draws[k] for k, w in DST_WEIGHTS.items()) + dst_points_allowed(draws["pts_allowed"])
    return pts, {k: float(v.std()) for k, v in draws.items() if k not in TD_PARTS}


def td_means(m: dict) -> dict:
    """The def_td mean split into its TD_PARTS."""
    td = params()["td"]
    ints, fr = td["per_int"] * m["def_int"], td["per_fr"] * m["fum_rec"]
    return {"int_td": ints, "fum_td": fr, "kick_td": max(m["def_td"] - ints - fr, 0.0)}


def dst_stat_draws(m: dict, opp_imp: float, team: str, n: int = N_SIMS) -> dict[str, np.ndarray]:
    """Simulated games of one DST: stat -> n values, with def_td also split into TD_PARTS (they add up to it)."""
    p = params()
    rng = np.random.default_rng(zlib.crc32(("DST" + team).encode()))
    pmf = points_allowed_pmf(opp_imp)
    pa = rng.choice(len(pmf), size=n, p=pmf).astype(float)
    draws = {"pts_allowed": pa}
    for k in ("sacks", "def_int", "fum_rec"):
        mult = np.exp(p["bad_day"][k] * (pa - opp_imp))
        draws[k] = rng.poisson(m[k] * mult / mult.mean()).astype(float)
    td = p["td"]
    draws["int_td"] = rng.binomial(draws["def_int"].astype(np.int64), td["per_int"]).astype(float)
    draws["fum_td"] = rng.binomial(draws["fum_rec"].astype(np.int64), td["per_fr"]).astype(float)
    draws["kick_td"] = rng.poisson(td["other"], n).astype(float)
    draws["def_td"] = draws["int_td"] + draws["fum_td"] + draws["kick_td"]
    for k in ("safety", "blocked_kick"):
        draws[k] = rng.poisson(m[k], n).astype(float)
    return draws
