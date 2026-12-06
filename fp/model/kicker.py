"""Kicker projections (position K): KICKER_STATS + std/half/ppr fantasy distributions (no DK: no kickers).

Model (team.py volume, kicker history):
  FG attempts = team.py FGs (1.2 + 0.02*implied, i.e. the FG/TD split of implied points) / 0.85,
                blended 75/25 with the team's recent FG attempts when team history has >= 3 games.
  XP attempts = 0.93 * (offensive TDs + 0.12 non-offensive TDs)   (~7% of TDs go for two).
  make rates  = kicker's FG% / XP% over his last <= 20 games, shrunk to league 85% (20 pseudo-attempts)
                and 95% (40 pseudo-attempts).
  model means: fg_made F0 = FGA*FG%, xp_made X0 = XPA*XP%.
Market (props.py de-vig; fg_made / xp_made Poisson, kicking_pts = 3*Poisson + Poisson):
  F, X = weighted least squares over the observations
           F ~ F0 (sd 0.30), X ~ X0 (sd 0.60)                 model prior
           F ~ fg_made mkt (sd 0.15), X ~ xp_made mkt (sd 0.20), 3F + X ~ kicking_pts mkt (sd 0.50)
  With kicking_pts alone (the only kicker market RotoWire actually carries) this is a blended scale:
  ~82% of the gap between the market and the model's 3*F0 + X0 is closed, split between FG and XP
  points roughly in proportion to their share of kicking points (9*0.3^2 : 0.6^2 ~ 2.25 : 1, vs a
  typical 5.1 : 2.4). With fg_made / xp_made markets too, kicking_pts is extra evidence for both. Market share = 1 - posterior var / prior var (per stat; fp market_share uses 3F + X).
  Attempts follow from made / make rate; misses = attempts - made.
Distance split of FG made into 0-39 / 40-49 / 50+: kicker's made-FG distance shares (last <= 20 games)
shrunk to league 52/28/20 (nflverse 2025-26 actual: 51/29/20) with 12 pseudo-makes.
Simulation: game factor g ~ Gamma(40, 1/40) shared by FGA ~ Binomial(6, FGA*g/6) and XPA ~ Binomial(7, XPA*g/7)
(binomial attempts: real weekly kicker points sd is ~4.8 at a mean of ~8.2; Poisson attempts gave ~6);
made ~ Binomial(att, rate); FG made split multinomially by distance.
"""
from __future__ import annotations

import zlib

import numpy as np

from fp.markets import KICKER_STATS
from fp.model.scoring import points, points_draws
from fp.model.simulate import N_SIMS, summarize

LEAGUE_FG_PCT = 0.85
LEAGUE_XP_PCT = 0.95
LEAGUE_DIST = (0.52, 0.28, 0.20)        # share of FG made 0-39 / 40-49 / 50+ (nflverse 2025-26: .51/.29/.20)
FGA_MAX, XPA_MAX = 6, 7                 # attempts ~ Binomial(max, mean/max): under-dispersed vs Poisson
FG_PSEUDO, XP_PSEUDO, DIST_PSEUDO = 20.0, 40.0, 12.0
KICK_GAMES = 20
XP_PER_TD = 0.93
NON_OFF_TD = 0.12
TEAM_FGA_HIST_W = 0.25
PRIOR_SD = {"fg_made": 0.30, "xp_made": 0.60}
MKT_SD = {"fg_made": 0.15, "xp_made": 0.20, "kicking_pts": 0.50}
FANTASY_SYSTEMS = ("std", "half", "ppr")
BANDS = ("fg_made_0_39", "fg_made_40_49", "fg_made_50p")


def _v(r: dict, k: str) -> float:
    x = r.get(k)
    return float(x) if x is not None else 0.0


def kicker_rates(rows: list[dict] | None) -> dict:
    """Shrunk FG% / XP% / FG distance shares from a kicker's recent player_week_stats rows."""
    rows = rows or []
    fga = sum(_v(r, "fg_att") for r in rows)
    fgm = sum(_v(r, "fg_made") for r in rows)
    xpa = sum(_v(r, "xp_att") for r in rows)
    xpm = sum(_v(r, "xp_made") for r in rows)
    bands = [sum(_v(r, b) for r in rows) for b in BANDS]
    banded = sum(bands)
    fg_pct = (fgm + LEAGUE_FG_PCT * FG_PSEUDO) / (fga + FG_PSEUDO)
    xp_pct = (xpm + LEAGUE_XP_PCT * XP_PSEUDO) / (xpa + XP_PSEUDO)
    shares = [(b + s * DIST_PSEUDO) / (banded + DIST_PSEUDO) for b, s in zip(bands, LEAGUE_DIST)]
    tot = sum(shares)
    return {"fg_pct": min(max(fg_pct, 0.6), 0.97), "xp_pct": min(max(xp_pct, 0.8), 0.995),
            "dist": [s / tot for s in shares], "n_games": sum(1 for r in rows if r.get("fg_att") is not None
                                                             or r.get("xp_att") is not None)}


def team_kick_volume(ctx: dict) -> dict:
    """Expected team FG and XP attempts from implied points (team.py split) + recent FG attempts."""
    fga = ctx["fgs"] / LEAGUE_FG_PCT
    th = ctx.get("hist") or {}
    if th.get("fg_att") is not None and (th.get("n") or 0) >= 3:
        fga = (1 - TEAM_FGA_HIST_W) * fga + TEAM_FGA_HIST_W * th["fg_att"]
    xpa = XP_PER_TD * (ctx["off_td"] + NON_OFF_TD)
    return {"fg_att": max(fga, 0.3), "xp_att": max(xpa, 0.3)}


def combine_market(f0: float, x0: float, mkt: dict) -> tuple[float, float, float, float]:
    """Weighted least squares of (fg_made, xp_made) given the model prior and kicker markets.
    mkt: {'fg_made'|'xp_made'|'kicking_pts': mean}.
    Returns (F, X, market share F, market share X, market share of 3F+X), share = 1 - post var / prior var."""
    obs = [((1.0, 0.0), f0, PRIOR_SD["fg_made"]), ((0.0, 1.0), x0, PRIOR_SD["xp_made"])]
    rows = {"fg_made": (1.0, 0.0), "xp_made": (0.0, 1.0), "kicking_pts": (3.0, 1.0)}
    for k, a in rows.items():
        if mkt.get(k) is not None:
            obs.append((a, float(mkt[k]), MKT_SD[k]))
    P = np.zeros((2, 2))
    b = np.zeros(2)
    for a, y, sd in obs:
        a = np.array(a)
        P += np.outer(a, a) / sd ** 2
        b += a * y / sd ** 2
    F, X = np.linalg.solve(P, b)
    C = np.linalg.inv(P)
    C0 = np.diag([PRIOR_SD["fg_made"] ** 2, PRIOR_SD["xp_made"] ** 2])
    a = np.array([3.0, 1.0])
    sf = 1 - C[0, 0] / C0[0, 0]
    sx = 1 - C[1, 1] / C0[1, 1]
    sp = 1 - (a @ C @ a) / (a @ C0 @ a)  # share of the kicking-points total pinned down by markets
    return max(float(F), 0.0), max(float(X), 0.0), float(max(sf, 0.0)), float(max(sx, 0.0)), float(max(sp, 0.0))


def kicker_means(ctx: dict, rows: list[dict] | None, mkt: dict | None = None, avail: float = 1.0) -> tuple[dict, dict]:
    """-> ({stat: {mean, source, n_books}} for KICKER_STATS, info {rates, share_fg, share_xp})."""
    mkt = mkt or {}
    rates = kicker_rates(rows)
    vol = team_kick_volume(ctx)
    f0, x0 = vol["fg_att"] * rates["fg_pct"], vol["xp_att"] * rates["xp_pct"]
    mk_means = {k: v[0] for k, v in mkt.items() if k in MKT_SD}
    F, X, sf, sx, sp = combine_market(f0, x0, mk_means)
    F, X = F * avail, X * avail
    fga, xpa = F / rates["fg_pct"], X / rates["xp_pct"]
    nb = max([v[1] for k, v in mkt.items() if k in MKT_SD] or [0])
    src_f = "market" if sf >= 0.25 else "model"   # kicking_pts alone: FG ~0.57, XP ~0.25
    src_x = "market" if sx >= 0.25 else "model"
    m = {"fg_att": (fga, src_f), "fg_made": (F, src_f), "fg_missed": (fga - F, src_f),
         "xp_att": (xpa, src_x), "xp_made": (X, src_x), "xp_missed": (xpa - X, src_x)}
    for b, s in zip(BANDS, rates["dist"]):
        m[b] = (F * s, src_f)
    out = {k: {"mean": m[k][0], "source": m[k][1], "n_books": nb if m[k][1] == "market" else 0}
           for k in KICKER_STATS}
    return out, {"rates": rates, "share_fg": sf, "share_xp": sx, "share_pts": sp, "model_fg": f0, "model_xp": x0}


def simulate_kicker(means: dict, rates: dict, n: int = N_SIMS, seed: int | str = 0) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(zlib.crc32(seed.encode()) if isinstance(seed, str) else seed)
    g = rng.gamma(40.0, 1 / 40.0, n)   # mild shared game-script factor (FG and XP volume move together)
    fga = rng.binomial(FGA_MAX, np.minimum(means["fg_att"] * g / FGA_MAX, 1.0))
    fgm = rng.binomial(fga, rates["fg_pct"])
    bands = rng.multinomial(fgm, rates["dist"])
    xpa = rng.binomial(XPA_MAX, np.minimum(means["xp_att"] * g / XPA_MAX, 1.0))
    xpm = rng.binomial(xpa, rates["xp_pct"])
    d = {"fg_att": fga, "fg_made": fgm, "fg_missed": fga - fgm, "xp_att": xpa, "xp_made": xpm,
         "xp_missed": xpa - xpm}
    for i, b in enumerate(BANDS):
        d[b] = bands[:, i]
    return {k: v.astype(float) for k, v in d.items()}


def kicker_distribution(stats: dict, rates: dict, n: int = N_SIMS, seed: int | str = 0) -> tuple[dict, dict]:
    """-> ({scoring: {mean, sd, p10, p50, p90}} for std/half/ppr, {stat: sd})."""
    means = {k: v["mean"] for k, v in stats.items()}
    draws = simulate_kicker(means, rates, n, seed)
    out = {sc: summarize(points_draws(draws, sc), points(means, sc)) for sc in FANTASY_SYSTEMS}
    return out, {k: float(v.std()) for k, v in draws.items()}


def market_share(stats: dict, info: dict) -> float:
    """Fraction of the fantasy mean driven by market data: how much of the uncertainty in the kicker's
    3*FG + XP total the markets removed (distance bonus and misses follow the same split)."""
    return info["share_pts"]
