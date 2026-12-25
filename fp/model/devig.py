"""Odds conversion and vig removal.

* american_to_prob: implied probability incl. vig.
* two_way_novig:    multiplicative normalization over/(over+under). Simple, unbiased enough for
                    near-even prop markets (power/Shin methods matter mainly for longshots).
* one_way_novig:    yes-only markets (anytime TD usually) have no "no" price to normalize against,
                    so we remove an assumed hold: p_fair = p_implied / (1 + hold).
                    Defaults: anytime_td 7% (books price yes-only TD at ~5-10% margin), any other
                    one-sided market 4.5% (half of a -110/-110 book). NBA player props pass their own hold
                    (setting one_sided_hold, 8%, ADR 0039); the defaults are the NFL's and the NBA team totals'.
"""
from __future__ import annotations

DEFAULT_HOLD = {"anytime_td": 0.07, "def_sacks": 0.07}  # yes-only sack bets: assumed like anytime TD
DEFAULT_HOLD_OTHER = 0.045


def american_to_prob(odds: float | int | None) -> float | None:
    if odds is None:
        return None
    o = float(odds)
    if o == 0 or -100 < o < 100:  # invalid American odds (e.g. 0, +50)
        return None
    return -o / (-o + 100.0) if o < 0 else 100.0 / (o + 100.0)


def prob_to_american(p: float) -> int:
    if p >= 0.5:
        return int(round(-100.0 * p / (1.0 - p)))
    return int(round(100.0 * (1.0 - p) / p))


def two_way_novig(over_odds, under_odds) -> float | None:
    """No-vig probability of the OVER side."""
    po, pu = american_to_prob(over_odds), american_to_prob(under_odds)
    if po is None or pu is None:
        return None
    return po / (po + pu)


def one_way_novig(odds, market: str | None = None, hold: float | None = None) -> float | None:
    """Fair probability of a side whose opposite is not offered."""
    p = american_to_prob(odds)
    if p is None:
        return None
    h = hold if hold is not None else DEFAULT_HOLD.get(market or "", DEFAULT_HOLD_OTHER)
    return min(p / (1.0 + h), 0.999)


def novig_over(over_odds, under_odds, market: str | None = None, hold: float | None = None) -> float | None:
    """Best available fair P(over): two-way if both sides priced, else one-way on whichever side exists (hold: the
    cut removed there, None = the market's default)."""
    p = two_way_novig(over_odds, under_odds)
    if p is not None:
        return p
    if over_odds is not None:
        return one_way_novig(over_odds, market, hold)
    if under_odds is not None:
        q = one_way_novig(under_odds, market, hold)
        return None if q is None else 1.0 - q
    return None
