"""Fitted NBA fill baseline (ADR 0031): what each earlier game counts for, the split, and the fit itself."""
from __future__ import annotations

import numpy as np
import pytest

from fp import nba_db
from fp.model import nba_fill as F
from fp.model import nba_fill_fit as X
from fp.model import nba_minutes as M

Q = {"memory_games": 2.0, "memory_decay": 1.0, "sim_all": 1.0, "sim_same": 0.0, "prior_games": 0.0,
     "prior_starter": 18.0, "prior_bench": 5.0, "traded_share": 0.5, "power": 1.0, "group_weight": 0.0,
     "injured": [-50.0, 5.0]}    # did not play: hurt from 10 typical minutes up, benched below
POS = {"STAR": "PG", "SUB": "SG", "BIG": "C", "DEEP": "SF", "NEW": "SF"}


def _rows(games, team="NYK"):
    """games = [{player: (starter, minutes)}], oldest first."""
    return [(2027, "2026-11-%02d" % (i + 1), "g%02d" % i, team, p, st, float(m), POS[p])
            for i, g in enumerate(games) for p, (st, m) in g.items()]


WITH = {"STAR": (1, 36), "SUB": (0, 10), "BIG": (0, 20)}
WITHOUT = {"STAR": (0, 0), "SUB": (0, 30), "BIG": (0, 21)}


def _base(rows, pool, available, starters=(), **q):
    return F.team_baselines(rows, "NYK", pool, set(available), set(starters) if starters is not None else None,
                            dict(Q, **q), POS)


def test_games_with_the_same_players_out_count_more():
    rows = _rows([WITHOUT] + [WITH] * 4)
    out, _, _ = _base(rows, ["SUB"], ["SUB", "BIG"])
    same, _, _ = _base(rows, ["SUB"], ["SUB", "BIG"], sim_all=0.0)
    playing, _, _ = _base(rows, ["SUB"], ["SUB", "BIG", "STAR"])
    assert out["SUB"] > same["SUB"] > playing["SUB"]
    # by hand: star's 36 / 48 on the four games he played; ages 4..0
    w = np.array([1 / 3.0] + [np.exp(-0.75) / (1 + a / 2.0) for a in (3, 2, 1, 0)])
    assert out["SUB"] == pytest.approx((w @ np.array([30, 10, 10, 10, 10])) / w.sum())


def test_recent_games_count_more_and_old_ones_still_count():
    b, _, _ = _base(_rows([{"SUB": (0, 30)}] + [{"SUB": (0, 10)}] * 9), ["SUB"], ["SUB"])
    assert 10 < b["SUB"] < 12
    b, _, _ = _base(_rows([{"SUB": (0, 10)}] * 9 + [{"SUB": (0, 30)}]), ["SUB"], ["SUB"])
    assert b["SUB"] > 14


def test_a_benched_game_counts_as_zero_an_injured_one_does_not_count():
    deep = _rows([{"DEEP": (0, 4)}, {"DEEP": (0, 0)}])
    b, _, _ = _base(deep, ["DEEP"], ["DEEP"])
    assert b["DEEP"] == pytest.approx(4 * (1 / 1.5) / (1 / 1.5 + 1))
    star = _rows([{"STAR": (0, 30)}, {"STAR": (0, 0)}])
    b, _, _ = _base(star, ["STAR"], ["STAR"])
    assert b["STAR"] == pytest.approx(30.0)


def test_only_games_in_todays_role_count_and_a_first_start_is_the_prior():
    rows = _rows([{"SUB": (1, 32)}, {"SUB": (0, 12)}])
    assert _base(rows, ["SUB"], ["SUB"], ["SUB"])[0]["SUB"] == pytest.approx(32.0)
    assert _base(rows, ["SUB"], ["SUB"])[0]["SUB"] == pytest.approx(12.0)
    b, _, new = _base(_rows([{"SUB": (0, 12)}]), ["SUB"], ["SUB"], ["SUB"], prior_games=0.2)
    assert b["SUB"] == pytest.approx(18.0) and new == {"SUB"}


def test_no_lineup_posted_keeps_each_players_last_role():
    rows = _rows([{"SUB": (0, 12), "BIG": (0, 20)}, {"SUB": (1, 32), "BIG": (0, 20)}, {"SUB": (0, 0), "BIG": (0, 20)}])
    b, _, _ = _base(rows, ["SUB", "BIG"], ["SUB", "BIG"], None)
    assert b["SUB"] == pytest.approx(32.0) and b["BIG"] == pytest.approx(20.0)


def test_a_traded_player_leans_on_his_minutes_elsewhere():
    rows = _rows([WITH]) + _rows([{"NEW": (0, 25)}, {"NEW": (0, 15)}, {"NEW": (0, 0)}], team="BOS")
    b, _, _ = _base(rows, ["NEW"], ["NEW", "BIG"], prior_games=0.2)
    assert b["NEW"] == pytest.approx(5 + 0.5 * (20 - 5))


def test_no_earlier_team_game_gives_nothing():
    assert _base([], ["SUB"], ["SUB"]) == ({}, {}, set())


def test_place_splits_group_weight_through_the_groups_and_the_rest_over_everyone():
    w, pos = {"g": 10.0, "c": 10.0}, {"g": "PG", "c": "C"}
    args = (40.0, w, pos, {"G": 100.0, "F": 0.0, "C": 0.0}, {"G": 0.4, "F": 0.4, "C": 0.2}, 200.0, None)
    strict, _ = M._place(*args)
    half, _ = M._place(*args, group_weight=0.5)
    even, _ = M._place(*args, group_weight=0.0)
    assert even == pytest.approx({"g": 20.0, "c": 20.0})
    assert half["c"] == pytest.approx((strict["c"] + 20.0) / 2) and sum(half.values()) == pytest.approx(40.0)


def _fake_history(n_teams=4, n_games=30, seed=0):
    rng, rows = np.random.default_rng(seed), []
    pos = ["PG", "SG", "SF", "PF", "C"] * 2 + ["SF"]
    for season in (2026, 2027):
        for t in range(n_teams):
            for g in range(n_games):
                m = np.array([34, 33, 32, 30, 28, 24, 20, 16, 12, 8, 3], dtype=float) + rng.normal(0, 3, 11)
                m[rng.integers(0, 5)] = 0
                m = np.maximum(m, 0) * 240 / np.maximum(m, 0).sum()
                rows += [(season, "%d-%03d" % (season, g), "%d-%d-%d" % (season, t, g), "T%d" % t, "p%d-%d" % (t, i),
                          int(i < 5), float(m[i]), pos[i]) for i in range(11)]
    return rows


FACTS = {"injured": np.array([-4.0, 0.25]), "prop": np.array([-6.9, 0.37, 2.4]),
         "prop_error": np.array([-5.0, 0.0, 5.0]), "rows": 0}


def _facts(hist, by_game=None, **more):
    """FACTS plus the margin fit; every game decided by 5 unless told otherwise."""
    by_game = by_game or {(g, t): (5, 0) for _s, t, h in hist for g in h.game_ids}
    return dict(FACTS, margin=X.fit_margin(hist, by_game, FACTS["prop"]), **more)


def test_the_replay_does_not_know_the_result_of_the_game_it_predicts():
    # Every third game is a 30-point blowout in which everyone plays a quarter less (8 minutes for a starter). The
    # minutes left by the prop players must not tell a blowout from any other game.
    rows = []
    for r in _fake_history(n_games=60):
        blowout = int(r[2].split("-")[2]) % 3 == 0
        rows.append(r[:6] + (r[6] * (0.75 if blowout else 1.0),) + r[7:])
    hist = X.histories(rows)
    by_game = {(g, t): (30 if int(g.split("-")[2]) % 3 == 0 else 5, 0) for _s, t, h in hist for g in h.game_ids}
    facts = _facts(hist, by_game, prop_error=np.zeros(1))
    e = X.margin_effect(facts["margin"], "2026-0-3", "T0", np.array([32.0]))
    calm = X.margin_effect(facts["margin"], "2026-0-4", "T0", np.array([32.0]))
    assert (e - calm)[0] == pytest.approx(-8, abs=1.5)
    off = dict(facts, margin=dict(facts["margin"], beta=facts["margin"]["beta"] * 0))

    def gap(f):
        seen, orig = [], F.features
        try:
            F.features = lambda *a: seen.append(len(a[0])) or orig(*a)
            d = X.build(hist, f)
        finally:
            F.features = orig
        big = np.array(seen) % 3 == 0
        return d["left"][big].mean() - d["left"][~big].mean()
    assert gap(off) > 15          # the leak: starters who sat leave more minutes to split
    assert abs(gap(facts)) < 5


def test_the_fit_and_the_site_compute_the_same_minutes():
    # predict() works on flat arrays; the site runs team_baselines + _place. Same numbers (no one near 48).
    hist = X.histories(_fake_history())
    d = X.build(hist, _facts(hist))
    q = dict(nba_db.DEFAULT_SETTINGS["fill_fit"])
    seen, orig = [], F.features
    try:
        F.features = lambda *a: seen.append(a) or orig(*a)
        X.build(hist, _facts(hist))
    finally:
        F.features = orig
    pred = X.predict(d, q)
    assert len(seen) == len(d["left"]) > 100
    for case in range(0, len(seen), 25):
        a, r = seen[case], d["case"] == case
        b, mix = F.baselines(q, F.features(*a), a[6][a[4]], d["elsewhere"][r])
        names = [str(i) for i in range(len(b))]
        posn = {n: "/".join(g for g, x in zip(("PG", "SF", "C"), p) if x > 0) for n, p in zip(names, d["P"][r])}
        got, _ = M._place(float(d["left"][case]), dict(zip(names, b ** q["power"])), posn,
                          dict(zip(M.GROUPS, d["prop_groups"][case])), mix, M.TEAM_MINUTES, None, q["group_weight"])
        assert [got[n] for n in names] == pytest.approx(list(pred[r]), abs=1e-6)


def test_the_fit_beats_its_start_and_scores_each_season_on_the_other():
    hist = X.histories(_fake_history(2, 15))
    d = X.build(hist, _facts(hist))
    res = X.evaluate(d, workers=1)
    assert set(res["fitted"]) == set(F.PARAMS) and [s["season"] for s in res["seasons"]] == [2026, 2027]
    mse = lambda q: ((X.predict(d, q) - d["y"]) ** 2).mean()
    assert mse(res["fitted"]) < mse(X.START)
    assert res["all"]["fitted"]["rows"] == len(d["y"]) and res["all"]["before"]["rows"] == len(d["y"])
