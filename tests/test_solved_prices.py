"""Prices already solved are reused by the next refresh, without changing a number (both solves:
fp.model.props / nba_props, then nfl_ranges / nba_ranges)."""
from __future__ import annotations

import sys
import threading

import pytest

from fp import nba_db
from fp.model import nba_props, nba_ranges, nfl_ranges, props, ranges
from tests.test_ranges import DAY, _nba_con, _nfl

NFL = [("rec_yds", 60.5), ("rush_yds", 45.5), ("rec", 4.5), ("pass_att", 34.0), ("kicking_pts", 7.5), ("pass_tds", 1.5)]
NBA = [("pts", 22.5), ("reb", 8.0), ("ast", 5.5), ("pts_reb_ast", 35.5), ("stl", 1.5)]
SPORTS = pytest.mark.parametrize("module,markets", [(props, NFL), (nba_props, NBA)], ids=["nfl", "nba"])


@pytest.fixture(autouse=True)
def empty_caches():
    def clear():
        for solver in (props.solve_mean, nba_props.solve_mean):
            solver.cache_clear()
        for kept in (nba_ranges.solved_prices, nfl_ranges.solved_prices):
            kept.clear()
    clear()
    yield
    clear()


def rows(markets, moved=None):
    """One quote per market, each at its own price. moved: the market whose price changed."""
    return [{"player_id": "p1", "market": m, "book": "dk", "fetched_at": "t1", "line": line,
             "over_price": -(110 + 3 * i) - (1 if m == moved else 0), "under_price": -110}
            for i, (m, line) in enumerate(markets)]


def solved(module):
    return module.solve_mean.cache_info().misses


@SPORTS
def test_second_run_solves_only_the_moved_price(module, markets):
    first = module.consensus_from_rows(rows(markets))
    assert solved(module) == len(markets)
    assert module.consensus_from_rows(rows(markets)) == first
    assert solved(module) == len(markets)

    moved = markets[0][0]
    warm = module.consensus_from_rows(rows(markets, moved))
    assert solved(module) == len(markets) + 1
    assert warm[("p1", moved)]["mean"] > first[("p1", moved)]["mean"]

    module.solve_mean.cache_clear()
    assert module.consensus_from_rows(rows(markets, moved)) == warm      # exactly equal, not approximately


def test_sports_do_not_share_solved_prices():
    line, p = 5.5, 0.52
    combined = (props.solve_mean("tackles", line, p), nba_props.solve_mean("tackles", line, p))
    assert combined[0] is not None and combined[1] is None               # not an NBA market
    assert solved(props) == solved(nba_props) == 1


@SPORTS
def test_prices_kept_are_limited(module, markets):
    limit = module.solve_mean.cache_info().maxsize
    assert limit is not None and limit >= 20000                          # more than a full day / week of quotes
    for i in range(limit + 50):
        module.solve_mean("stl" if module is nba_props else "pass_tds", 0.5, 0.1 + 0.8 * i / (limit + 50))
    assert module.solve_mean.cache_info().currsize == limit


def test_both_sports_at_once_give_the_same_numbers():
    want = {m: m.consensus_from_rows(rows(mk)) for m, mk in ((props, NFL), (nba_props, NBA))}
    props.solve_mean.cache_clear()
    nba_props.solve_mean.cache_clear()
    got, old = [], sys.getswitchinterval()

    def work(module, markets):
        for _ in range(10):
            got.append((module, module.consensus_from_rows(rows(markets))))
    threads = [threading.Thread(target=work, args=a) for a in ((props, NFL), (nba_props, NBA)) * 2]
    sys.setswitchinterval(1e-5)
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(old)
    assert len(got) == 40
    assert all(result == want[module] for module, result in got)


# ---------------- the second solve, under the player's range ----------------
def quotes(**books):
    """{stat: {"quotes": {book: (line, fair P(over))}}} as consensus_from_rows returns it, as far as the solver reads."""
    return {stat: {"quotes": dict(b)} for stat, b in books.items()}


def test_nba_range_solve_reuses_only_what_did_not_move():
    r = nba_ranges.PlayerRanges(_nba_con(), DAY, dict(nba_db.DEFAULT_SETTINGS, ranges=nba_db.RANGES_DEC21))
    kept = nba_ranges.solved_prices
    before = {p: quotes(pts={"dk": (20.5, 0.5), "fd": (21.5, 0.45)}, reb={"dk": (reb, 0.5)})
              for p, reb in (("A", 5.5), ("B", 6.5))}
    minutes = {"A": 30.0, "B": 30.0}
    first = r.resolve(before, minutes)
    assert kept.solved == 6 and first["A"]["pts"]["mean"] != first["B"]["pts"]["mean"]     # their ranges differ
    assert r.resolve(before, minutes) == first and kept.solved == 6

    after = dict(before, A=quotes(pts={"dk": (20.5, 0.52), "fd": (21.5, 0.45)}, reb={"dk": (5.5, 0.5)}))
    r.resolve(after, minutes)
    assert kept.solved == 7                                               # the one price that moved
    warm = r.resolve(after, dict(minutes, B=33.0))
    assert kept.solved == 10                                              # B's minutes moved: his 3 prices again
    kept.clear()
    assert r.resolve(after, dict(minutes, B=33.0)) == warm                # exactly equal


def test_nfl_range_solve_reuses_only_what_did_not_move():
    r, kept = _nfl(), nfl_ranges.solved_prices

    def market(rec=0.5, yards=0.5):
        stats = quotes(rec={"dk": (5.5, rec)}, rec_yds={"dk": (60.5, yards), "fd": (62.5, 0.47)})
        out = {("P", m): c for m, c in stats.items()}
        out[("Q", "rec_yds")] = {"quotes": {"dk": (40.5, 0.5)}}
        return out
    pos = {"P": "WR", "Q": "WR"}
    first = nfl_ranges.resolve_market(market(), r, pos)
    assert kept.solved == 4
    assert nfl_ranges.resolve_market(market(), r, pos) == first and kept.solved == 4      # Q has no catches price
    nfl_ranges.resolve_market(market(yards=0.52), r, pos)
    assert kept.solved == 5
    warm = nfl_ranges.resolve_market(market(rec=0.55), r, pos)
    assert kept.solved == 8                                               # his yards are built on his catches
    kept.clear()
    assert nfl_ranges.resolve_market(market(rec=0.55), r, pos) == warm


def test_range_prices_kept_are_limited_and_drop_the_least_recently_used():
    kept = ranges.SolvedPrices(3)

    def ask(*keys):
        return kept.means([(k,) for k in keys], lambda rows: [10.0 * keys[i] for i in rows])
    assert ask(1, 2, 3, 2) == [10.0, 20.0, 30.0, 20.0] and kept.solved == 3
    ask(1)
    ask(4)                                                                # drops 3
    assert len(kept) == 3 and ask(1, 2, 4) == [10.0, 20.0, 40.0] and kept.solved == 4
    assert ask(5, 6, 7, 8) == [50.0, 60.0, 70.0, 80.0] and len(kept) == 3  # more than fit at once


def test_range_prices_kept_survive_threads():
    kept, wrong, old = ranges.SolvedPrices(20), [], sys.getswitchinterval()

    def work(start):
        for i in range(300):
            keys = [(k % 50,) for k in range(start + i, start + i + 15)]
            if kept.means(keys, lambda rows: [keys[j][0] * 2.0 for j in rows]) != [k * 2.0 for k, in keys]:
                wrong.append(i)
        done.append(start)
    done = []
    threads = [threading.Thread(target=work, args=(s,)) for s in range(4)]
    sys.setswitchinterval(1e-5)
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(old)
    assert len(done) == 4 and not wrong and len(kept) == 20
