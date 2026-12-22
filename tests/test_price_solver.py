"""The price solver's direct scipy.special math against scipy.stats, for every NFL and NBA market."""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import optimize, stats

from fp import nba_markets
from fp.markets import MARKETS
from fp.model import nba_props, props

NFL = sorted(set(MARKETS) | set(props.IDP_EXTRA_MARKETS) | set(props.NB_SIZE))
CASES = [(props, m) for m in NFL] + [(nba_props, m) for m in nba_markets.MARKETS]
IDS = [mod.__name__.rsplit(".", 1)[-1] + "-" + m for mod, m in CASES]
LINES = (0, 0.5, 1, 1.5, 4, 7.5, 24.5, 60, 88.5, 265.5)
MEANS = (0.0, 1e-9, 1e-4, 0.3, 1.8, 7.7, 26.0, 71.3, 290.0, 1600.0)


def kicking_pmf(mean):
    """P(3 x FGs + XPs = n) from scipy.stats, long enough to hold all of it."""
    fg, xp = mean * props.KICK_PTS_FG_SHARE / 3, mean * (1 - props.KICK_PTS_FG_SHARE)
    n = int(3 * (fg + 8 * math.sqrt(fg) + 6) + xp + 8 * math.sqrt(xp) + 6)
    threes = np.zeros(3 * (n // 3) + 1)
    threes[::3] = stats.poisson.pmf(np.arange(n // 3 + 1), fg)
    return np.convolve(threes, stats.poisson.pmf(np.arange(n + 1), xp))[:n + 1]


def reference(mod, market, mean, line):
    mean = max(mean, 1e-9)
    if mod is props and market == "kicking_pts":
        pmf = kicking_pmf(mean)
        points = np.arange(len(pmf))
        return pmf[points > line].sum(), pmf[points < line].sum()
    if market in mod.POISSON:
        d = stats.poisson(mean)
    elif market in mod.NB_SIZE:
        r = mod.NB_SIZE[market]
        d = stats.nbinom(r, r / (r + mean))
    else:
        k = 1 / props.yards_cv(market, line) ** 2
        over = stats.gamma.sf(line, k, scale=mean / k)
        return over, 1 - over
    return d.sf(math.floor(line)), d.cdf(math.ceil(line) - 1)


@pytest.mark.parametrize("mod,market", CASES, ids=IDS)
def test_over_under_matches_scipy_stats(mod, market):
    for line in LINES:
        for mean in MEANS:
            assert mod.prob_over_under(market, mean, line) == pytest.approx(
                reference(mod, market, mean, line), rel=1e-9, abs=1e-12), (line, mean)


@pytest.mark.parametrize("mod,market", CASES, ids=IDS)
def test_solved_mean_matches_scipy_stats(mod, market):
    for line in (0, 0.5, 3, 7.5, 60.5):
        for p in (0.02, 0.31, 0.5, 0.77, 0.98):
            def gap(mean):
                over, under = reference(mod, market, mean, line)
                return over / (over + under) - p if over + under > 0 else 0.5 - p
            lo, hi = 1e-4, max(10.0, line * 6 + 10)
            want = lo if gap(lo) > 0 else hi if gap(hi) < 0 else optimize.brentq(gap, lo, hi, xtol=1e-6)
            if market in mod.POISSON and line == 0.5:
                want = -math.log(1 - p)
            assert mod.solve_mean(market, line, p) == pytest.approx(want, abs=1e-9), (line, p)


@pytest.mark.parametrize("mod,market", [(props, "rec"), (props, "rec_yds"), (nba_props, "pts")])
def test_no_mean_without_a_usable_quote(mod, market):
    assert mod.solve_mean(market, None, 0.5) is None
    assert mod.solve_mean(market, 4.5, None) is None
    assert mod.solve_mean(market, -0.5, 0.5) is None


@pytest.mark.parametrize("mod,market", CASES, ids=IDS)
def test_line_below_zero_is_always_over(mod, market):
    assert mod.prob_over_under(market, 3.0, -0.5) == pytest.approx((1.0, 0.0), abs=1e-6)
