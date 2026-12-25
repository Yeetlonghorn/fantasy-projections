"""Whole NBA box scores (fp.model.nba_box_sim, ADR 0043): every simulated game adds up, and no average moves."""
from __future__ import annotations

import json

import numpy as np
import pytest

from fp import nba_db
from fp.dfs import cash
from fp.model import nba_box_sim as sim

N = 6000
MINUTES = [36, 34, 33, 31, 29, 24, 20, 16, 11]
POSITIONS = ["PG", "SF", "C", "SG", "PF", "PG", "C", "SF", "SG"]


def player(pid, minutes, position, split=None):
    m = minutes if split is None else split["chance"] * split["minutes"]
    return {"player_id": pid, "position": position, "minutes": m, "minutes_sd": 5.5, "split": split,
            "means": {"pts": .47 * m, "fg3m": .054 * m, "reb": .18 * m, "ast": .11 * m, "stl": .033 * m,
                      "blk": .02 * m, "tov": .056 * m}, "three_share": .35, "free_share": .16}


def team(name):
    out = [player("%s%d" % (name, i), m, p) for i, (m, p) in enumerate(zip(MINUTES, POSITIONS))]
    return out + [player(name + "bench", 0, "PF", {"chance": .5, "minutes": 15.0, "variance": 40.0})]


@pytest.fixture(scope="module")
def game():
    teams = [team("A"), team("B")]
    return teams, sim.simulate_game(teams, N, 7)


def stat(res, side, s):
    return np.array([p[s] for p in res["players"][side]])


def test_every_simulated_game_adds_up_like_a_box_score(game):
    _, res = game
    planned = sum(MINUTES) + 7.5
    for k in (0, 1):
        assert planned == 241.5
        minutes = 240 + 25 * res["overtimes"]
        assert np.allclose(stat(res, k, "minutes").sum(0), minutes * planned / minutes.mean(), atol=0.01)
        assert np.array_equal(stat(res, k, "pts").sum(0), res["teams"][k]["pts"])
        made = res["teams"][k]["made"]
        assert (stat(res, k, "ast").sum(0) <= made).all()
        assert (stat(res, k, "fg3m").sum(0) <= made).all()
        assert (3 * stat(res, k, "fg3m") <= stat(res, k, "pts")).all()
        assert (stat(res, k, "stl").sum(0) <= res["teams"][1 - k]["tov"]).all()
        assert (stat(res, k, "blk").sum(0) <= res["teams"][1 - k]["misses"]).all()
    rebounds = stat(res, 0, "reb").sum(0) + stat(res, 1, "reb").sum(0)
    assert (rebounds <= res["teams"][0]["misses"] + res["teams"][1]["misses"]).all()
    assert (res["teams"][0]["pts"] != res["teams"][1]["pts"]).mean() > .999            # nobody ties


def test_averages_and_minutes_ranges_are_the_projected_ones(game):
    teams, res = game
    for k in (0, 1):
        for p, got in zip(teams[k], res["players"][k]):
            for s, want in p["means"].items():
                assert got[s].mean() == pytest.approx(want, abs=.03 * want + .05), (p["player_id"], s)
            assert got["minutes"].mean() == pytest.approx(p["minutes"], abs=.1)
            if p["split"]:
                on = got["minutes"] > 0
                assert on.mean() == pytest.approx(.5, abs=.001)
                assert all((got[s][~on] == 0).all() for s in p["means"])
            else:
                assert got["minutes"].std() == pytest.approx(5.5, abs=.4)


def test_stats_move_together_as_in_real_games(game):
    _, res = game
    r = lambda a, b: np.corrcoef(a, b)[0, 1]  # noqa: E731
    a, b = res["players"]
    assert r(a[0]["pts"], a[0]["reb"]) > .1                                 # both need minutes
    assert r(a[0]["minutes"], a[1]["minutes"]) < .15                        # 240 minutes to share
    assert r(stat(res, 0, "ast").sum(0), stat(res, 0, "pts").sum(0)) > .3   # assists are teammates' baskets
    assert r(stat(res, 0, "stl").sum(0), res["teams"][1]["tov"]) > .3       # steals are their turnovers
    margin = np.abs(res["teams"][0]["pts"] - res["teams"][1]["pts"])
    regulation = res["overtimes"] == 0
    close, blowout = regulation & (margin <= 6), margin >= 25
    assert a[0]["minutes"][close].mean() - a[0]["minutes"][blowout].mean() > 3
    assert (a[-1]["minutes"][blowout] > 0).mean() - (a[-1]["minutes"][close] > 0).mean() > .3
    assert a[0]["minutes"][~regulation].mean() > a[0]["minutes"][regulation].mean() + 3
    assert .02 < (~regulation).mean() < .08


def test_the_same_seed_gives_the_same_game_even_when_settings_were_saved(game):
    teams, res = game
    saved = json.loads(json.dumps(nba_db.DEFAULT_BOX_SIM, sort_keys=True))
    again = sim.simulate_game(teams, N, 7, saved)
    assert np.array_equal(stat(res, 0, "pts"), stat(again, 0, "pts"))
    assert not np.array_equal(stat(res, 0, "pts"), stat(sim.simulate_game(teams, N, 8), 0, "pts"))


@pytest.mark.parametrize("teams", [
    [[player("A", 34, "PG")], []],                                                       # one projected player
    [[player("A", 34, "PG")], [dict(player("B", 0, "C"), minutes=None)]],                # no minutes
    [[player("A%d" % i, 40, "PG") for i in range(8)], team("B")],                        # 320 minutes
    [[dict(player("A", 30, "C"), means={"reb": 11.0})], [player("B", 30, None)]],        # only a rebounds price
])
def test_odd_teams_still_give_numbers(teams):
    res = sim.simulate_game(teams, 2000, 1)
    for rows, lines in zip(teams, res["players"]):
        assert len(rows) == len(lines)
        for p, got in zip(rows, lines):
            assert set(got) == set(p["means"]) | {"minutes"}
            assert all(np.isfinite(got[s]).all() for s in p["means"])
            if p["minutes"] and "pts" in p["means"]:
                assert got["pts"].mean() == pytest.approx(p["means"]["pts"], rel=.08)


def test_cash_percent_keeps_each_players_numbers_and_uses_the_box_score_nights():
    teams = [team("A"), team("B")]
    box = sim.pack(teams, 5, nba_db.DEFAULT_BOX_SIM)
    rows = [p for t in teams for p in t]
    q = np.sort(np.random.default_rng(0).gamma(4, 6, (len(rows), 64)), axis=1)
    base = [{"dk_player_id": i, "player_id": p["player_id"], "game_id": "G", "team": p["player_id"][0],
             "position": p["position"], "proj": 20.0, "q": q[i], "out": i == 3} for i, p in enumerate(rows)]
    plain = cash.slate_draws("nba", base, (1, 2), 4000)[0]
    got = cash.slate_draws("nba", [dict(p, box=box) for p in base], (1, 2), 4000)[0]
    assert np.array_equal(np.sort(plain, axis=1), np.sort(got, axis=1))
    assert (got[3] == 0).all() and not np.array_equal(plain, got)
    points = sim.dk_points(box, 4000, 3)            # (1 + 2 + game 0)
    order = lambda x: np.argsort(np.argsort(x))  # noqa: E731
    assert np.corrcoef(order(points["A0"]), order(got[0]))[0, 1] > .99
