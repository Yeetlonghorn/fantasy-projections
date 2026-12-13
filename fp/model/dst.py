"""DraftKings DST projection from the opponent's implied total (+ recent defensive/opponent history).

Means (league priors scaled by d = 22.5 - opponent implied points, i.e. a weaker opposing offense
helps), blended with history when present:
  sacks        2.4*(1+0.025d)  -> 40% prior, 30% own recent sacks, 30% opponent's recent sacks taken
  INT          opposing starting QB's pass_int prop consensus (100%, ADR 0020); without that prop:
               0.75*(1+0.03d)  -> 70% prior, 30% own recent INTs
  fumble rec   0.55*(1+0.03d)  -> 70% prior, 30% own recent
  def/ST TD    0.14*(1+0.04d)  -> 80% prior, 20% own recent def_tds
  safety 0.02, blocked kick 0.04
Simulation: points allowed ~ round(Normal(opp implied, 4 + 0.25*implied)) floored at 0; turnovers/TDs are Poisson
with a multiplier exp(-0.035*(PA - implied)) (normalized to mean 1) so bad defensive days have fewer
splash plays. DK: sack 1, INT 2, FR 2, TD 6, safety 2, block 2; PA 0:10, 1-6:7, 7-13:4, 14-20:1,
21-27:0, 28-34:-1, 35+:-4.
"""
from __future__ import annotations

import zlib

import numpy as np

from fp.model.scoring import DST_WEIGHTS, dst_points_allowed
from fp.model.simulate import N_SIMS, summarize


def _blend(prior, hist, w):
    return prior if hist is None else (1 - w) * prior + w * hist


def dst_means(ctx: dict) -> dict:
    opp_imp = ctx["opp_implied"]
    d = 22.5 - opp_imp
    h, oh = ctx.get("hist") or {}, ctx.get("opp_hist") or {}
    qb_int = ctx.get("opp_qb_int")  # (mean, n_books) of the opposing starter's pass_int props, or None
    sack_prior = 2.4 * (1 + 0.025 * d)
    sacks = 0.4 * sack_prior + 0.3 * (h.get("sacks") if h.get("sacks") is not None else sack_prior) + \
        0.3 * (oh.get("sacks_taken") if oh.get("sacks_taken") is not None else sack_prior)
    return {
        "sacks": max(0.5, sacks),
        "def_int": qb_int[0] if qb_int else max(0.2, _blend(0.75 * (1 + 0.03 * d), h.get("def_int"), 0.3)),
        "fum_rec": max(0.15, _blend(0.55 * (1 + 0.03 * d), h.get("fumbles_rec"), 0.3)),
        "def_td": max(0.04, _blend(0.14 * (1 + 0.04 * d), h.get("def_tds"), 0.2)),
        "safety": 0.02, "blocked_kick": 0.04, "pts_allowed": opp_imp,
    }


def dst_sources(ctx: dict) -> dict:
    """stat -> n_books for the market-driven DST stats (def_int when the opposing QB has an INT prop)."""
    qb_int = ctx.get("opp_qb_int")
    return {"def_int": qb_int[1]} if qb_int else {}


def project_dst(ctx: dict, n: int = N_SIMS) -> tuple[dict, dict, dict]:
    """-> (stat means, stat sds, DK summary {mean, sd, p10, p50, p90})."""
    m = dst_means(ctx)
    rng = np.random.default_rng(zlib.crc32(("DST" + ctx["team"]).encode()))
    pa = np.maximum(0, np.round(rng.normal(m["pts_allowed"], 4.0 + 0.25 * m["pts_allowed"], n)))
    mult = np.exp(-0.035 * (pa - m["pts_allowed"]))
    mult /= mult.mean()
    draws = {"pts_allowed": pa}
    for k in DST_WEIGHTS:
        f = np.sqrt(mult) / np.sqrt(mult).mean() if k == "sacks" else mult
        draws[k] = rng.poisson(m[k] * f).astype(float)
    pts = sum(w * draws[k] for k, w in DST_WEIGHTS.items()) + dst_points_allowed(pa)
    m["pts_allowed"] = float(pa.mean())
    return m, {k: float(v.std()) for k, v in draws.items()}, summarize(pts)
