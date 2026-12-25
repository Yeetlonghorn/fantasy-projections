"""Points built from threes, twos and free throws (ADR 0038): the curve, the average kept from the
first solve, and runs stored before it unchanged."""
from __future__ import annotations

import numpy as np
import pytest

from fp import nba_db
from fp.model import nba_props, nba_ranges, nba_shots, nba_simulate
from tests.test_ranges import DAY, _nba_con

SPREAD = nba_db.DEFAULT_RANGES["stats"]["pts"]["shots"]["spread"]


@pytest.mark.parametrize("mean,mix", [(4.0, (0.6, 0.05)), (20.0, (0.35, 0.16)), (31.0, (0.15, 0.33)), (3.0, (1.0, 0.0))])
def test_curve_matches_drawn_points_and_keeps_the_average(mean, mix):
    draws = nba_shots.draw_points(np.random.default_rng(1), mean, np.ones(200000), SPREAD, mix)
    assert draws.mean() == pytest.approx(mean, abs=0.06)
    if mix[0] < nba_shots.MOST_THREES:
        x = np.array([mean // 2, mean, mean * 1.5])
        got = nba_shots.Curves(x, [mix] * 3, SPREAD)(np.full((3, 1), mean))[:, 0]
        assert got == pytest.approx([(draws <= v).mean() for v in x], abs=0.006)


def test_curve_edges():
    c = nba_shots.Curves([-1, 0, 200], [(0.3, 0.1)] * 3, SPREAD)
    assert c(np.zeros((3, 1)))[:, 0] == pytest.approx([0.0, 1.0, 1.0])                # no average: always 0 points
    assert c(np.full((3, 1), 20.0))[2, 0] == pytest.approx(1.0)
    rising = nba_shots.Curves([20], [(0.3, 0.1)], SPREAD)(np.linspace(0, 85, 400)[None])[0]
    assert (np.diff(rising) <= 1e-9).all()                                        # a higher average, fewer nights under


def test_threes_are_the_same_shots_in_points_and_in_the_threes_stat():
    rng = np.random.default_rng(2)
    threes = rng.poisson(3.0, 50000).astype(float)
    pts = nba_shots.draw_points(rng, 20.0, np.ones(50000), SPREAD, (0.35, 0.16), threes, 3.0)
    assert (pts >= 3 * threes).all() and pts.mean() == pytest.approx(20.0, abs=0.1)
    # threes that alone would pass his points are not used
    low = nba_shots.draw_points(rng, 5.0, np.ones(50000), SPREAD, (0.35, 0.16), threes, 3.0)
    assert low.mean() == pytest.approx(5.0, abs=0.1)


@pytest.mark.parametrize("line,p", [(24.5, 0.5), (24.5, 0.58), (8.5, 0.45), (20.0, 0.5)])
@pytest.mark.parametrize("pid,minutes", [("B", 34.0), ("C", 18.0)])
def test_points_average_is_the_first_solve_and_the_simulated_games_land_on_it(line, p, pid, minutes):
    first = nba_props.solve_mean("pts", line, p)
    single = {pid: {"pts": {"mean": first, "n_books": 1, "books": {"x": first}, "quotes": {"x": (line, p)}},
                    "reb": {"mean": 7.0, "n_books": 1, "books": {"x": 7.0}, "quotes": {"x": (6.5, 0.5)}}}}
    r = nba_ranges.PlayerRanges(_nba_con(), DAY, nba_db.DEFAULT_SETTINGS)
    old = nba_ranges.PlayerRanges(_nba_con(), DAY, dict(nba_db.DEFAULT_SETTINGS, ranges=nba_db.RANGES_DEC21))
    now, dec21 = r.resolve(single, {pid: minutes})[pid], old.resolve(single, {pid: minutes})[pid]
    assert now["pts"] == single[pid]["pts"]
    assert now["reb"] == dec21["reb"] and now["reb"]["mean"] != 7.0               # the other stats are solved again
    assert dec21["pts"]["mean"] != first
    got = {}
    nba_simulate.simulate_player({"pts": first}, minutes, 3, n=200000, ranges=r.for_player(pid, minutes, True),
                                 keep_draws=lambda _m, stats: got.update(stats))
    assert got["pts"].mean() == pytest.approx(first, abs=0.1)
    over, under = (got["pts"] > line).mean(), (got["pts"] < line).mean()
    # the known cost (ADR 0038): the share over the line is close to the price, no longer equal to it
    assert over / (over + under) == pytest.approx(p, abs=0.05)


def test_mix_comes_from_his_past_games_only():
    con = _nba_con()                                          # 20 points a game, 2 threes, no free throws stored
    con.execute("UPDATE box_scores SET ftm=6 WHERE player_id='A'")
    r = nba_ranges.PlayerRanges(con, DAY, nba_db.DEFAULT_SETTINGS)
    assert r.shots("A")["mix"] == pytest.approx([0.3, 0.3], abs=0.01)
    assert r.shots("B")["mix"][1] < 0.01
    assert r.shots("nobody")["mix"] == nba_db.DEFAULT_RANGES["stats"]["pts"]["shots"]["mix"]
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                "VALUES ('x',?,'BOS','NYK',2027,2,'final')", (DAY,))
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, pts, "
                "fg3m, ftm) VALUES ('x','A','A','A','NYK',1,1,30,60,20,0)")
    assert nba_ranges.PlayerRanges(con, DAY, nba_db.DEFAULT_SETTINGS).shots("A") == r.shots("A")


def test_a_run_stored_before_keeps_one_curve():
    r = nba_ranges.PlayerRanges(_nba_con(), DAY, dict(nba_db.DEFAULT_SETTINGS, ranges=nba_db.RANGES_DEC21))
    mine = r.for_player("A", 30.0, True)
    assert mine["shots"] is None and mine["stats"]["pts"][1] == 2.5421
    means = {"pts": 20.0, "fg3m": 2.0, "reb": 5.0}
    before = {k: v for k, v in mine.items() if k != "shots"}      # what the code passed then
    assert nba_simulate.simulate_player(means, 30.0, 1, ranges=mine) == \
        nba_simulate.simulate_player(means, 30.0, 1, ranges=before)
