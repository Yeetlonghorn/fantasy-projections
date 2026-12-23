"""Entry plan (fp.dfs.entry_plan, ADR 0033): how many times to play each built lineup. The maths is checked against
trying every possible split."""
from __future__ import annotations

import itertools

import numpy as np
import pytest

from fp.dfs import entry_plan as ep


def splits(n_lineups, total, exact):
    """Every way to put up to (or exactly) `total` entries on the lineups."""
    for c in itertools.product(range(total + 1), repeat=n_lineups):
        if sum(c) == total or (not exact and sum(c) < total):
            yield np.array(c)


def nights(rng, n_lineups, n=400):
    """Random [lineups, nights] prize shares that win and miss together to some degree, with a few ties."""
    shared, own, k = rng.normal(size=n), rng.normal(size=(n_lineups, n)), rng.uniform(.2, .9)
    won = (k * shared + (1 - k) * own > rng.uniform(-.5, .3, size=(n_lineups, 1))).astype(float)
    won[rng.random(won.shape) < .03] = 0.5
    return won


# ---- the worked examples from the planning (fee $10, prize $20, 55%, correlation 0.5)
def worked(n):
    return np.full(n, 1.0), 99.0 * (0.5 * np.eye(n) + 0.5)      # profit per entry, covariance: 20^2 x .55 x .45 = 99


def growth(counts, bankroll):
    c = np.asarray(counts)
    m, v = worked(len(c))
    return ep.growth_value(c, m, v, bankroll)


def test_growth_value_matches_the_worked_examples():
    assert growth([17], 10000) == pytest.approx(15.57, abs=.005)
    assert growth([17], 1000) == pytest.approx(2.69, abs=.005)
    assert growth([17], 500) == pytest.approx(-11.61, abs=.005)
    assert growth([1] * 17, 500) == pytest.approx(1.85, abs=.005)
    assert growth([5], 500) == pytest.approx(2.52, abs=.006)
    for n, share in ((3, .82), (5, .77), (17, .73)):
        _, v = worked(n)
        assert np.sqrt(np.full(n, 1 / n) @ v @ np.full(n, 1 / n) / 99) == pytest.approx(share, abs=.006)


def test_a_small_bankroll_plays_fewer_entries_before_more_lineups():
    m, v = worked(17)
    c = ep.best_for_bankroll(m, v, 17, 500)
    assert c.sum() == 10 and c.max() == 1          # n - 0.0495 n (n + 1) is highest at n = 10


# ---- against every possible split
@pytest.mark.parametrize("seed", range(25))
def test_bankroll_plan_is_the_best_of_every_split(seed):
    rng = np.random.default_rng(seed)
    won = nights(rng, 4)
    m, v = ep.moments(won, 10.0, 20.0)
    for bankroll in (60, 200, 700, 3000, 50000):
        best = max(ep.growth_value(c, m, v, bankroll) for c in splits(4, 7, exact=False))
        c = ep.best_for_bankroll(m, v, 7, bankroll)
        assert c.sum() <= 7 and ep.growth_value(c, m, v, bankroll) == pytest.approx(best, abs=1e-6)


@pytest.mark.parametrize("seed", range(25))
def test_smallest_swing_plan_is_the_best_of_every_split_within_the_limit(seed):
    rng = np.random.default_rng(100 + seed)
    m, v = ep.moments(nights(rng, 4), 10.0, 20.0)
    every = [(float(m @ c), float(c @ v @ c)) for c in splits(4, 7, exact=True)]
    top, swings = 7 * m.max(), []
    for give_up in (0, .1, .25, .5, .75, 1):
        c, limit = ep.smallest_swing(m, v, 7, give_up)
        assert c.sum() == 7 and m @ c >= top - limit - 1e-6
        best = min(s for p, s in every if p >= top - limit - 1e-9)
        assert np.sqrt(c @ v @ c) <= np.sqrt(best) * 1.005 + 1e-9
        swings.append(float(c @ v @ c))
    assert all(a >= b - 1e-6 for a, b in zip(swings, swings[1:]))      # more given up never swings more


def test_the_ends_of_the_slider():
    m, v = ep.moments(nights(np.random.default_rng(3), 5), 10.0, 20.0)
    c, limit = ep.smallest_swing(m, v, 9, 0)
    assert limit == 0 and c[int(np.argmax(m))] == 9
    c, limit = ep.smallest_swing(m, v, 9, 1)
    even = ep.even_split(m, 9)
    assert limit <= 9 * m.max() - m @ even + 1e-9
    assert c @ v @ c == pytest.approx(min(x @ v @ x for x in splits(5, 9, exact=True) if m @ x >= 9 * m.max() - limit - 1e-9), rel=.005)


def test_smallest_swings_is_not_the_weakest_lineup():
    # A lineup that nearly always misses swings little. The right end must not fill up with it.
    won = nights(np.random.default_rng(6), 5, 2000)
    won[4] = np.random.default_rng(7).random(2000) < .04
    p = ep.plan(won, 10.0, 20.0, "choice", max_entries=10, give_up=1)
    assert p["counts"][4] <= 2                                                    # an even split plays it twice
    assert p["plan"]["profit"] >= p["even"]["profit"] - 1e-6 and p["plan"]["swing"] <= p["even"]["swing"] + 1e-6


def test_lineups_that_only_pay_together_are_found():
    a = np.array([1, 0] * 50 + [1, 1] * 5, dtype=float)
    won = np.vstack([a, np.r_[1 - a[:100], np.ones(10)]])                         # one of the two always cashes
    p = ep.plan(won, 10.0, 20.0, "bankroll", max_entries=5, bankroll=30, stake="aggressive")
    assert min(p["counts"]) >= 1 and p["skip"] is None


# ---- the numbers in the table
WON = np.array([[1, 1, 0, 0], [0, 1, 1, 0], [.5, 0, 0, 0]], dtype=float)


def test_table_row_counts_the_real_nights():
    r = ep.row(np.array([2, 1, 0]), WON, 10.0, 20.0)         # nights: won 2, 3, 1, 0 prizes = +10, +30, -10, -30
    assert (r["entries"], r["cost"], r["profit"]) == (3, 30.0, 0.0)
    assert r["swing"] == pytest.approx(np.std([10, 30, -10, -30]))
    assert r["lose"] == 0.5 and r["all_miss"] == 0.25
    tie = ep.row(np.array([0, 0, 1]), WON, 10.0, 20.0)       # half a prize = the fee back: not a loss, not a miss
    assert tie["lose"] == .75 and tie["all_miss"] == .75


def test_single_entry_takes_the_best_lineup_or_skips():
    p = ep.plan(np.array([[1, 1, 0, 0], [1, 1, 1, 0]], dtype=float), 10.0, 20.0, "single")
    assert p["counts"] == [0, 1] and p["skip"] is None and p["plan"]["profit"] == 5.0
    p = ep.plan(np.array([[1, 1, 0, 0], [1, 0, 0, 0]], dtype=float), 10.0, 20.0, "single")    # 50% = break-even
    assert p["counts"] == [0, 0] and p["skip"] == "break_even"


def test_even_split_and_best_only_play_as_many_entries_as_the_plan():
    won = nights(np.random.default_rng(8), 3)
    p = ep.plan(won, 10.0, 20.0, "choice", max_entries=8, give_up=.5)
    assert sum(p["counts"]) == p["plan"]["entries"] == p["best"]["entries"] == p["even"]["entries"] == 8
    order = list(np.argsort(-won.mean(axis=1), kind="stable"))
    assert sorted(p["even"]["counts"]) == [2, 3, 3] and p["even"]["counts"][order[-1]] == 2   # the extra ones on the best
    assert p["best"]["counts"][order[0]] == 8
    assert p["best"]["profit"] >= p["plan"]["profit"] >= p["best"]["profit"] - p["limit"] - .01


def test_bankroll_plan_can_say_no_entries_and_why():
    good, bad = np.array([[1, 1, 1, 0, 0]], dtype=float), np.array([[1, 1, 0, 0, 0]], dtype=float)
    kw = dict(max_entries=5, stake="balanced")
    p = ep.plan(good, 10.0, 20.0, "bankroll", bankroll=20, **kw)
    assert p["counts"] == [0] and p["skip"] == "bankroll" and p["best"]["entries"] == 5   # shows what is being skipped
    assert ep.plan(bad, 10.0, 20.0, "bankroll", bankroll=1e6, **kw)["skip"] == "break_even"
    assert ep.plan(good, 10.0, 20.0, "bankroll", bankroll=1e6, **kw)["counts"] == [5]


def test_a_plan_never_costs_more_than_the_bankroll():
    won = np.ones((1, 50))
    won[0, 0] = 0                                             # 98%: the growth rule alone would stake more than there is
    assert ep.plan(won, 10.0, 20.0, "bankroll", max_entries=20, bankroll=45, stake="aggressive")["counts"] == [4]


def test_stake_settings_are_a_quarter_half_and_full_of_the_bankroll():
    won = nights(np.random.default_rng(1), 4) * 1.0
    m, v = ep.moments(won, 10.0, 20.0)
    for stake, f in (("cautious", .25), ("balanced", .5), ("aggressive", 1)):
        got = ep.plan(won, 10.0, 20.0, "bankroll", max_entries=30, bankroll=1000, stake=stake)["counts"]
        assert got == ep.best_for_bankroll(m, v, 30, 1000 * f).tolist()


def test_a_lineup_with_an_out_player_is_never_entered_to_shrink_the_swings():
    won = np.vstack([nights(np.random.default_rng(2), 3), np.zeros((1, 400))])     # the last one scores next to nothing
    p = ep.plan(won, 10.0, 20.0, "choice", max_entries=6, give_up=1, usable=[True, True, True, False])
    assert p["counts"][3] == 0 and sum(p["counts"]) == 6
    with pytest.raises(ValueError, match="is OUT"):
        ep.plan(won, 10.0, 20.0, "choice", max_entries=6, give_up=1, usable=[False] * 4)


@pytest.mark.parametrize("kw", [dict(way="bankroll", max_entries=5), dict(way="bankroll", max_entries=5, bankroll=0),
                                dict(way="choice"), dict(way="choice", max_entries=0), dict(way="gpp", max_entries=5),
                                dict(way="bankroll", max_entries=5, bankroll=100, stake="yolo"),
                                dict(way="choice", max_entries=5, give_up=1.5)])
def test_missing_or_wrong_settings_are_refused(kw):
    with pytest.raises(ValueError):
        ep.plan(WON, 10.0, 20.0, **kw)


def test_the_biggest_request_is_quick():
    import time
    won = nights(np.random.default_rng(4), 150, 4000)
    t = time.time()
    ep.plan(won, 3.0, 6.0, "choice", max_entries=ep.MAX_ENTRIES, give_up=.5)
    ep.plan(won, 3.0, 6.0, "bankroll", max_entries=ep.MAX_ENTRIES, bankroll=1e5)
    assert time.time() - t < 10
