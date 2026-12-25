"""Player props -> per-stat market means.

For each (player, market, book) we take the latest snapshot, de-vig it, and solve for the mean of an
assumed distribution such that P(X > line) equals the fair over probability (pushes excluded on
integer lines: we match P(X>line) / (P(X>line) + P(X<line))).

NFL volume and yards means are then solved again from the same quotes under each player's fitted range
(fp.model.nfl_ranges.resolve_market, ADR 0029); the choices below are the first solve, and stay for everything else.

Distribution choices (documented assumptions):
  * TDs / INTs:            Poisson. anytime_td: lambda = -ln(1 - p).
  * defender sacks:        Poisson (def_sacks, an extra market used by fp.model.dst_sacks).
  * receptions:            negative binomial, size r=12  (mild overdispersion vs Poisson)
  * rush attempts:         negative binomial, r=20
  * pass attempts:         negative binomial, r=60  (near Poisson; sd ~6-7 at 35 att)
  * pass completions:      negative binomial, r=100
  * kickers: fg_made, xp_made Poisson; kicking_pts (3*FG + XP) = 3*Poisson(f) + Poisson(x) with the
                           mean split FG-points 68% / XP 32% (league-typical), solved exactly by convolution.
  * IDP tackles (solo+assist): negative binomial r=15 (LB 8.5 -> sd ~3.3); tackles_solo r=15,
                           tackle_assists r=6 (assists are the noisier half). Solo/assist markets are not in
                           MARKETS: consensus_from_rows(rows, extra_markets=...) lets fp.model.idp use them.
  * yards:                 gamma with market CV. Lines sit near the median; gamma right-skew puts the
                           mean a few % above the line. CVs are deliberately moderate because public
                           books also shade popular overs:
                             pass_yds .28, pass_rush_yds .27, rush_rec_yds .45,
                             rec_yds  clip(.35 + 10/line, .45, .75)   (60.5 line -> .52)
                             rush_yds clip(.32 + 10/line, .42, .80)   (QB 20.5 line -> .80)
                           i.e. sd grows slower than the mean, so big lines get a smaller mean-over-line gap.
Consensus = weighted mean of book means; sharp books weigh more. Books > 35% from the weighted
median are dropped when >= 3 books quote (stale/bad lines).
"""
from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from functools import lru_cache

import numpy as np
from scipy import optimize, special

from fp.markets import MARKETS
from fp.model.devig import novig_over

POISSON = {"pass_tds", "pass_int", "rush_tds", "rec_tds", "anytime_td", "fg_made", "xp_made", "def_sacks"}
NB_SIZE = {"rec": 12.0, "rush_att": 20.0, "pass_att": 60.0, "pass_cmp": 100.0, "targets": 10.0,
           "tackles": 15.0, "tackles_solo": 15.0, "tackle_assists": 6.0}
KICK_PTS_FG_SHARE = 0.68   # share of kicking points from FGs (league ~1.65 FG made, ~2.35 XP made)
IDP_EXTRA_MARKETS = ("tackles_solo", "tackle_assists", "def_sacks")
BOOK_WEIGHTS = {"pinnacle": 3.0, "circa": 3.0, "circasports": 3.0, "bookmaker": 2.0, "betcris": 2.0, "betonline": 1.5}
SOLVED_PRICES_KEPT = 50_000   # per sport; a full NFL week or NBA day is about 6,000 different prices


def yards_cv(market: str, line: float | None = None) -> float:
    """Coefficient of variation for yardage markets. Yardage sd grows slower than the mean, so CV falls
    with the line (receiving: 0.75 at a 20.5 line, ~0.52 at 60, 0.45 floor for 100+)."""
    ln = max(line or 0.0, 1.0)
    if market == "rec_yds":
        return min(max(0.35 + 10.0 / ln, 0.45), 0.75)
    if market == "rush_yds":
        return min(max(0.32 + 10.0 / ln, 0.42), 0.80)
    return {"pass_yds": 0.28, "pass_rush_yds": 0.27, "rush_rec_yds": 0.45}.get(market, 0.5)


# The solver calls these thousands of times per refresh, so they use scipy.special directly: building a
# scipy.stats distribution object on every step was most of the projection time. Same numbers.
def poisson_over_under(mean: float, line: float) -> tuple[float, float]:
    """(P(X > line), P(X < line)) for a Poisson count."""
    k_over, k_under = math.floor(line), math.ceil(line) - 1
    return (float(special.pdtrc(k_over, mean)) if k_over >= 0 else 1.0,
            float(special.pdtr(k_under, mean)) if k_under >= 0 else 0.0)


def nbinom_over_under(size: float, mean: float, line: float) -> tuple[float, float]:
    """(P(X > line), P(X < line)) for a negative binomial count (variance mean + mean^2 / size)."""
    k_over, k_under = math.floor(line), math.ceil(line) - 1
    # P(X > k) = 1 - I_p(size, k+1) = I_(1-p)(k+1, size): exact in the tail and works on every scipy
    return (float(special.betainc(k_over + 1, size, mean / (size + mean))) if k_over >= 0 else 1.0,
            float(special.betainc(size, k_under + 1, size / (size + mean))) if k_under >= 0 else 0.0)


def _poisson_pmf(mean: float, k):
    return np.exp(special.xlogy(k, mean) - special.gammaln(k + 1) - mean)


def kicking_pts_pmf(mean: float, fg_share: float = KICK_PTS_FG_SHARE, nmax: int | None = None):
    """pmf of 3*Poisson(fg) + Poisson(xp) with 3*fg + xp = mean (array indexed by points)."""
    fg = max(mean, 1e-9) * fg_share / 3.0
    xp = max(mean, 1e-9) * (1.0 - fg_share)
    nmax = nmax or int(3 * (fg + 8 * math.sqrt(fg) + 6) + xp + 8 * math.sqrt(xp) + 6)
    pf = _poisson_pmf(fg, np.arange(nmax // 3 + 1))
    px = _poisson_pmf(xp, np.arange(nmax + 1))
    out = np.zeros(nmax + 1)
    for f, w in enumerate(pf):
        out[3 * f:] += w * px[: nmax + 1 - 3 * f]
    return out


def prob_over_under(market: str, mean: float, line: float) -> tuple[float, float]:
    """(P(X > line), P(X < line)) under the market's distribution with the given mean."""
    mean = max(mean, 1e-9)
    if market == "kicking_pts":
        pmf = kicking_pts_pmf(mean)
        under = float(pmf[: max(math.ceil(line), 0)].sum())
        over = float(pmf[math.floor(line) + 1:].sum())
        return over, under
    if market in POISSON:
        return poisson_over_under(mean, line)
    if market in NB_SIZE:
        return nbinom_over_under(NB_SIZE[market], mean, line)
    cv = yards_cv(market, line)
    k = 1.0 / cv ** 2
    over = float(special.gammaincc(k, max(line, 0.0) * k / mean))
    return over, 1.0 - over


@lru_cache(maxsize=SOLVED_PRICES_KEPT)
def solve_mean(market: str, line: float, p_over: float) -> float | None:
    """Mean such that the (push-excluded) P(over) equals p_over. Depends on nothing but its arguments, so solved
    prices are kept in memory and the next refresh solves only the ones that moved."""
    if line is None or p_over is None or line < 0:
        return None
    p = min(max(p_over, 0.02), 0.98)
    if market in POISSON and abs(line - 0.5) < 1e-9:
        return -math.log(1.0 - p)                       # closed form
    def f(m):
        o, u = prob_over_under(market, m, line)
        tot = o + u
        return (o / tot if tot > 0 else 0.5) - p
    lo, hi = 1e-4, max(10.0, line * 6 + 10)
    try:
        if f(lo) > 0:
            return lo
        if f(hi) < 0:
            return hi
        return float(optimize.brentq(f, lo, hi, xtol=1e-6))
    except Exception:
        return None


def book_weight(book: str) -> float:
    return BOOK_WEIGHTS.get((book or "").lower().replace(" ", "").replace("_", ""), 1.0)


def combine_books(books: dict) -> dict:
    """{book: mean} -> {"mean", "n_books", "books"}: outliers dropped, sharp books weighted."""
    items = list(books.items())
    if len(items) >= 3:
        vals = sorted(m for _, m in items)
        med = vals[len(vals) // 2]
        kept = [(b, m) for b, m in items if med <= 0 or abs(m - med) / med <= 0.35]
        items = kept or items
    w = sum(book_weight(b) for b, _ in items)
    mean = sum(book_weight(b) * m for b, m in items) / w
    return {"mean": mean, "n_books": len(items), "books": dict(items)}


def consensus_from_rows(rows, extra_markets=(), markets=None, solve=None, hold: float | None = None) -> dict:
    """rows: iterables of dicts with player_id, market, book, fetched_at, line, over_price, under_price.
    markets / solve replace MARKETS / solve_mean (the NBA module passes its own). hold: the cut taken off a price
    with one side only (None = fp.model.devig's defaults).
    Returns {(player_id, market): {'mean', 'n_books', 'books': {book: mean},
    'quotes': {book: (line, fair P(over))}}}; quotes let a stat's mean be solved again under another range."""
    allowed = MARKETS if markets is None else markets
    solve = solve or solve_mean
    latest: dict = {}
    for r in rows:
        if not r["player_id"] or (r["market"] not in allowed and r["market"] not in extra_markets):
            continue
        k = (r["player_id"], r["market"], r["book"])
        if k not in latest or r["fetched_at"] > latest[k][0]:
            latest[k] = (r["fetched_at"], [r])
        elif r["fetched_at"] == latest[k][0]:
            latest[k][1].append(r)
    per_pm = defaultdict(dict)
    quotes = defaultdict(dict)
    for (pid, market, book), (_, rs) in latest.items():
        best = None
        for r in rs:  # alt lines in the same snapshot: use the one priced closest to even
            line = 0.5 if market == "anytime_td" and r["line"] is None else r["line"]
            p = novig_over(r["over_price"], r["under_price"], market, hold)
            if p is None or line is None:
                continue
            if best is None or abs(p - 0.5) < abs(best[1] - 0.5):
                best = (line, p)
        if best is None:
            continue
        m = solve(market, best[0], best[1])
        if m is not None and math.isfinite(m):
            per_pm[(pid, market)][book] = m
            quotes[(pid, market)][book] = best
    return {key: dict(combine_books(books), quotes=quotes[key]) for key, books in per_pm.items()}


def market_consensus(con: sqlite3.Connection, season: int, week: int) -> dict:
    rows = con.execute(
        """SELECT player_id, market, book, fetched_at, line, over_price, under_price FROM props
           WHERE season=? AND week=? AND player_id IS NOT NULL""", (season, week)).fetchall()
    return consensus_from_rows([dict(r) for r in rows], extra_markets=IDP_EXTRA_MARKETS)
