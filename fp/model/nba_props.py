"""NBA player props -> per-stat market means (market-only, #4).

PROVISIONAL distribution choices, pending the Owner and the backtest (#14):
  * Negative binomial (var = m + m^2/r), size r:
      pts 20, reb 25, ast 20, fg3m 40, pts_reb_ast 25, pts_reb 22, pts_ast 22, reb_ast 25.
  * Poisson: stl, blk, tov, stl_blk.
Same method as fp.model.props: de-vig, then solve the mean so the push-excluded P(over) matches the
fair over probability (p clipped to .02-.98; Poisson closed form -ln(1-p) at 0.5 lines).
Consensus (book weights, outlier drop) is fp.model.props.consensus_from_rows with NBA markets/solver.
A prop with a price on one side only (in practice the over: most steals and blocks) loses an assumed book cut, setting
one_sided_hold (8%, ADR 0039). Runs can differ in it, so a consensus belongs to one cut: pass the run's own.
"""
from __future__ import annotations

import math
import sqlite3
from functools import lru_cache
from typing import Callable, Dict, Optional, Tuple

from scipy import optimize

from fp import nba_db, nba_markets
from fp.model import props

NB_SIZE: Dict[str, float] = {"pts": 20.0, "reb": 25.0, "ast": 20.0, "fg3m": 40.0, "pts_reb_ast": 25.0,
                             "pts_reb": 22.0, "pts_ast": 22.0, "reb_ast": 25.0}
POISSON = {"stl", "blk", "tov", "stl_blk"}


def prob_over_under(market: str, mean: float, line: float) -> Tuple[float, float]:
    """(P(X > line), P(X < line)) under the market's distribution with the given mean."""
    mean = max(mean, 1e-9)
    if market in POISSON:
        return props.poisson_over_under(mean, line)
    return props.nbinom_over_under(NB_SIZE[market], mean, line)


@lru_cache(maxsize=props.SOLVED_PRICES_KEPT)
def solve_mean(market: str, line: Optional[float], p_over: Optional[float]) -> Optional[float]:
    """Mean such that the (push-excluded) P(over) equals p_over. Kept in memory like fp.model.props.solve_mean,
    separately: the two sports share market names but not ranges."""
    if line is None or p_over is None or line < 0 or market not in nba_markets.MARKETS:
        return None
    p = min(max(p_over, 0.02), 0.98)
    if market in POISSON and abs(line - 0.5) < 1e-9:
        return -math.log(1.0 - p)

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


def one_sided_hold(settings: dict) -> float:
    """The cut a run with these settings takes off a one-sided price; settings without it are from before ADR 0039."""
    return settings.get("one_sided_hold", nba_db.ONE_SIDED_HOLD_BEFORE)


def consensus_from_rows(rows, hold: Optional[float] = None) -> dict:
    """hold: the cut taken off a one-sided price (None = today's default)."""
    if hold is None:
        hold = one_sided_hold(nba_db.DEFAULT_SETTINGS)
    return props.consensus_from_rows(rows, markets=nba_markets.MARKETS, solve=solve_mean, hold=hold)


def consensus(con: sqlite3.Connection, game_day: str, hold: Optional[float] = None) -> dict:
    """{(player_id, market): {"mean", "n_books", "books", "quotes"}} from the game day's matched NBA props. hold: the
    cut taken off a one-sided price (None = today's default); a run passes its own, one_sided_hold(settings)."""
    rows = con.execute(
        """SELECT player_id, market, book, fetched_at, line, over_price, under_price FROM props
           WHERE game_day=? AND player_id IS NOT NULL""", (game_day,)).fetchall()
    return consensus_from_rows([dict(r) for r in rows], hold)


def consensus_by_hold(con: sqlite3.Connection, game_day: str) -> Callable[[float], dict]:
    """hold -> the day's consensus with that cut, each computed once: re-runs of one day share them, and its runs can
    have different cuts."""
    return lru_cache(maxsize=None)(lambda hold: consensus(con, game_day, hold))
