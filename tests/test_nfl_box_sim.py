"""NFL games simulated whole (fp.model.nfl_box_sim, ADR 0048)."""
from __future__ import annotations

import json
import zlib
from datetime import timedelta

import numpy as np
import pytest

from fp import db
from fp.dfs import cash
from fp.league import matchup, points, rules
from fp.markets import PROJECTED_STATS
from fp.model import nfl_box_sim as sim
from fp.model import project
from fp.model.project import run_projections
from fp.model.simulate import N_SIMS, unpack_quantiles, volume_and_shape
from tests import fake_espn
from tests.fixtures_quant import SEASON, WEEK
from tests.test_league import BEFORE, DK_AS_ESPN, EARLY, con  # noqa: F401 - fixture

N = 4000
QB = dict(pass_att=34, pass_cmp=22.5, pass_yds=248, pass_tds=1.6, pass_int=.7, rush_att=4, rush_yds=18, rush_tds=.15, fumbles_lost=.2, two_pt=.05)
RB = dict(rush_att=15, rush_yds=66, rush_tds=.5, targets=4, rec=3.2, rec_yds=24, rec_tds=.1)
RB2 = dict(rush_att=8, rush_yds=33, rush_tds=.2, targets=2, rec=1.5, rec_yds=11, rec_tds=.05)
WR = dict(targets=9.5, rec=6.2, rec_yds=82, rec_tds=.55)
WR2 = dict(targets=7, rec=4.6, rec_yds=58, rec_tds=.4, rush_att=.3, rush_yds=2)
WR3 = dict(targets=4.5, rec=3, rec_yds=35, rec_tds=.2)
TE = dict(targets=5.5, rec=4, rec_yds=38, rec_tds=.3)
DST = dict(sacks=2.4, def_int=.7, fum_rec=.5, def_td=.12, safety=.02, blocked_kick=.05, pts_allowed=22.0)
ALL = [QB, RB, RB2, WR, WR2, WR3, TE]


def team(name, players=ALL, implied=24.0):
    return {"team": name, "implied": implied, "dst": DST, "kicker": name + "_K",
            "players": [{"player_id": "%s%d" % (name, i), "means": m, "ranges": None} for i, m in enumerate(players)]}


@pytest.fixture(scope="module")
def game():
    return sim.simulate_game([team("A"), team("B", implied=20.5)], 20000, 1)


def stat(res, side, s):
    return np.array([p[s] for p in res["players"][side]])


# --------------------------------------------------------------------------- one game
def test_every_simulated_game_adds_up(game):
    for k in (0, 1):
        s = {x: stat(game, k, x) for x in PROJECTED_STATS}
        for whole, part in (("pass_cmp", "rec"), ("pass_yds", "rec_yds"), ("pass_tds", "rec_tds")):
            assert np.allclose(s[whole].sum(0), s[part].sum(0)), whole
        assert (s["pass_cmp"][0] <= s["pass_att"][0]).all() and (s["rec"] <= s["targets"]).all()
        assert (s["rec_tds"] <= s["rec"]).all() and (s["rush_tds"] <= s["rush_att"]).all()
        assert (s["rec_yds"][s["rec"] == 0] == 0).all() and (s["rush_yds"][s["rush_att"] == 0] == 0).all()
        t = game["teams"][k]
        tds = s["rec_tds"].sum(0) + s["rush_tds"].sum(0)
        assert np.array_equal(tds, t["tds"])
        scored = 6 * (t["tds"] + t["returns"]) + t["kicks"]
        assert (scored <= t["pts"]).all()                       # the rest: 2-point tries and safeties
        assert ((t["pts"] - scored) % 2 == 0).all() and np.mean(t["pts"] == scored) > .8


def test_every_average_is_the_projected_one(game):
    for k in (0, 1):
        for i, means in enumerate(ALL):
            for s in PROJECTED_STATS:
                x, want = game["players"][k][i][s], means.get(s, 0.0)
                assert x.mean() == pytest.approx(want, abs=4.5 * x.std() / np.sqrt(len(x)) + .01 * want + 1e-9), (k, i, s)


@pytest.mark.parametrize("volume", [(1.0, 1.0, .05), (1.0, 1.0, .1)])
def test_a_players_own_range_is_kept(volume):
    r = {"rec": {"volume": volume}}
    size = volume_and_shape(r, "rec", WR["rec"])[0]
    a = team("A")
    a["players"][3]["ranges"] = r
    rec = sim.simulate_game([a, team("B")], 20000, 2)["players"][0][3]["rec"]
    assert rec.var() == pytest.approx(WR["rec"] + WR["rec"] ** 2 / size, rel=.12)


def test_games_move_together_as_in_real_ones(game):
    c = lambda a, b: np.corrcoef(a, b)[0, 1]  # noqa: E731
    a, b = game["players"]
    assert c(a[0]["pass_yds"], a[3]["rec_yds"]) > .3
    assert c(a[0]["pass_att"], game["teams"][1]["pts"]) > .05       # behind, a team throws more
    assert c(stat(game, 0, "rush_att").sum(0), game["teams"][0]["pts"] - game["teams"][1]["pts"]) > .15
    assert c(game["teams"][0]["dst"], b[0]["pass_yds"] * .04 + 4 * b[0]["pass_tds"] - b[0]["pass_int"]) < -.2


def test_the_same_seed_gives_the_same_game_after_saving():
    teams = [team("A"), team("B")]
    a, others = sim.player_games(sim.pack(teams, 9), N)
    b, _ = sim.player_games(sim.pack(json.loads(json.dumps(teams)), 9), N)
    assert all(np.array_equal(a[p][s], b[p][s]) for p in a for s in a[p]) and set(others) == {"A", "B", "A_K", "B_K"}
    assert not np.array_equal(a["A0"]["pass_yds"], sim.player_games(sim.pack(teams, 9), N, seed=1)[0]["A0"]["pass_yds"])


def test_a_saved_game_keeps_the_numbers_it_was_drawn_with(monkeypatch):
    box = sim.pack([team("A"), team("B")], 9)
    before = sim.player_games(box, N)[0]
    for at, name in ((sim, "params"), (sim.dst, "params"), (sim.dst, "points_allowed_pmf")):
        monkeypatch.setattr(at, name, lambda *a: 1 / 0)     # fitted again later: a saved game must not look at it
    assert np.array_equal(before["A3"]["rec_yds"], sim.player_games(box, N)[0]["A3"]["rec_yds"])


@pytest.mark.parametrize("players", [[], [QB], [WR, TE], [dict(rec=1e-9, targets=1e-9, rec_yds=1e-8)], [dict(rec_yds=5.0)]])
def test_odd_teams_still_give_numbers(players):
    res = sim.simulate_game([team("A", players), dict(team("B"), dst=None, kicker=None)], N, 3)
    for means, d in zip(players, res["players"][0]):
        for s, x in d.items():
            assert np.isfinite(x).all() and (x >= 0).all()
            assert x.mean() == pytest.approx(means.get(s, 0.0), abs=6 * x.std() / np.sqrt(N) + .03 * means.get(s, 0.0) + 1e-3), s


@pytest.mark.parametrize("players,why", [([QB, QB, WR], "two projected passers"), ([dict(RB, rush_tds=.2)], "touchdowns do not go with"),
                                         ([dict(QB, pass_tds=0.0)], "touchdowns do not go with"),
                                         (ALL + [dict(targets=30, rec=20, rec_yds=300, rec_tds=2)], "touchdowns do not go with")])
def test_projections_that_cannot_be_one_game_are_refused(players, why):
    """The run then draws them alone; it never shows a Ceiling from touchdowns nobody projected."""
    with pytest.raises(ValueError, match=why):
        sim.new_games([team("A", players), team("B")], 1, N)


def test_in_order_of_only_changes_which_game_is_which():
    rng = np.random.default_rng(0)
    values, nights = rng.random(500), rng.integers(0, 5, 500).astype(float)
    got = sim.in_order_of(values, nights, rng)
    assert np.array_equal(np.sort(got), np.sort(values)) and got[nights == 4].min() > got[nights == 0].max()


# --------------------------------------------------------------------------- a projection run
def rows(con, run, table="fp_projections"):  # noqa: F811
    return {(r["player_id"], r["scoring"]): dict(r) for r in con.execute("SELECT * FROM %s WHERE run_id=?" % table, (run,))}


def boxes(con, run):  # noqa: F811
    return {r[0]: r[1] for r in con.execute("SELECT game_id, inputs FROM box_sim_inputs WHERE run_id=?", (run,))}


def test_a_run_changes_no_projected_stat_and_nobody_elses_numbers(con):  # noqa: F811
    old, new = (run_projections(con, SEASON, WEEK, now=BEFORE, box_sim=on) for on in (False, True))
    assert boxes(con, old) == {} and len(boxes(con, new)) == 2
    stats = [{(r[0], r[1]): tuple(r)[2:] for r in con.execute(
        "SELECT player_id, stat, mean, source, n_books FROM stat_projections WHERE run_id=?", (run,))} for run in (old, new)]
    assert stats[0] == stats[1]
    a, b = rows(con, old), rows(con, new)
    assert set(a) == set(b)
    for k in a:
        if a[k]["position"] in ("QB", "RB", "WR", "TE"):
            assert b[k]["mean"] == pytest.approx(a[k]["mean"], abs=.25 if k[1] == "dk" else 1e-9)      # DK: the yardage bonuses
        else:
            assert all(a[k][c] == b[k][c] for c in ("mean", "sd", "p10", "p50", "p90"))


def test_the_same_games_come_back_from_what_a_run_saved(con):  # noqa: F811
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    saved, seen = rows(con, run), 0
    for box in boxes(con, run).values():
        for pid, d in sim.player_games(box, N_SIMS)[0].items():
            ppr = sim.points_draws(d, "ppr")
            r = saved[pid, "ppr"]
            assert np.percentile(ppr + (r["mean"] - ppr.mean()), 90) == pytest.approx(r["p90"], abs=.05), pid
            seen += 1
    assert seen > 20


def test_the_switch_goes_back_to_players_alone(con):  # noqa: F811
    path = con.execute("PRAGMA database_list").fetchone()[2]
    con.commit()
    assert sim.is_on(con) and sim.main(["off", "--db", path]) == 0 and not sim.is_on(con)
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    assert boxes(con, run) == {} and points.league_points(con, run, rules.parse(DK_AS_ESPN))
    assert sim.main(["on", "--db", path]) == 0 and boxes(con, run_projections(con, SEASON, WEEK, now=BEFORE))


def test_a_game_that_cannot_be_drawn_falls_back_and_says_so(con, monkeypatch):  # noqa: F811
    real = sim.new_games
    monkeypatch.setattr(project.nfl_box_sim, "new_games", lambda s, *a: 1 / 0 if s[0]["team"] == "BUF" else real(s, *a))
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    alone = run_projections(con, SEASON, WEEK, now=BEFORE, box_sim=False)
    assert set(boxes(con, run)) == {"2026_13_NYG_PHI"}
    assert "2026_13_BUF_KC: whole-game simulation failed" in con.execute(
        "SELECT notes FROM projection_runs WHERE run_id=?", (run,)).fetchone()[0]
    a, b = rows(con, run), rows(con, alone)
    assert a["KC_WR1", "dk"]["p90"] == b["KC_WR1", "dk"]["p90"] and a["NYG_WR1", "dk"]["p90"] != b["NYG_WR1", "dk"]["p90"]
    assert "KC_WR1" in points.league_points(con, run, rules.parse(DK_AS_ESPN))


def test_a_started_game_keeps_its_simulated_games(con):  # noqa: F811
    r = rules.parse(DK_AS_ESPN)
    first = run_projections(con, SEASON, WEEK, now=BEFORE)
    second = run_projections(con, SEASON, WEEK, now=EARLY + timedelta(hours=1))
    assert set(boxes(con, second)) == {"2026_13_BUF_KC"}        # the other one stays with the run before kickoff
    ids = ["PHI_QB1", "PHI_WR1", "NYG_RB1"]
    a, b = matchup.draws(con, first, r, ids), matchup.draws(con, second, r, ids)
    assert set(a) == set(ids) and all(np.array_equal(a[p], b[p]) for p in ids)


def test_the_matchup_uses_the_games_as_they_were_drawn(con):  # noqa: F811
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    got = matchup.draws(con, run, rules.parse(fake_espn.DEFAULTS["settings"]["scoringSettings"]["scoringItems"]), ["KC_QB1", "KC_WR1", "BUF", "KC_K1"])
    players = {}
    for box in boxes(con, run).values():
        players.update(sim.player_games(box, N_SIMS)[0])
    for pid in ("KC_QB1", "KC_WR1"):
        assert np.corrcoef(got[pid], sim.points_draws(players[pid], "ppr"))[0, 1] > .98
    assert np.corrcoef(got["KC_QB1"], got["BUF"])[0, 1] < -.15      # the DST he plays against
    assert np.corrcoef(got["KC_K1"], got["BUF"])[0, 1] < -.05


def test_cash_percent_keeps_each_players_numbers_and_uses_the_whole_games(con):  # noqa: F811
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    box = boxes(con, run)["2026_13_BUF_KC"]
    base = [{"dk_player_id": i, "player_id": r["player_id"], "game_id": "2026_13_BUF_KC", "team": r["team"], "position": r["position"],
             "proj": r["mean"], "q": unpack_quantiles(r["q"])} for i, r in enumerate(con.execute(
                 "SELECT f.*, q.q FROM fp_projections f JOIN dk_quantiles q USING (run_id, player_id) WHERE f.run_id=? AND"
                 " f.scoring='dk' AND f.game_id='2026_13_BUF_KC' ORDER BY f.player_id", (run,)))]
    base = [p for p in base if p["proj"] > 3]
    plain = cash.slate_draws("nfl", base, (1, 2), N)[0]
    got = cash.slate_draws("nfl", [dict(p, box=box) for p in base], (1, 2), N)[0]
    assert np.array_equal(np.sort(plain, axis=1), np.sort(got, axis=1)) and not np.array_equal(plain, got)
    games = sim.dk_points(box, N, 3)                # (1 + 2 + game 0)
    order = lambda x: np.argsort(np.argsort(x))  # noqa: E731
    i = next(i for i, p in enumerate(base) if p["player_id"] == "KC_WR1")
    assert np.corrcoef(order(games["KC_WR1"]), order(got[i]))[0, 1] > .99


def test_a_database_from_before_gets_the_table(tmp_path):
    c = db.connect(tmp_path / "x.db")
    c.execute("DROP TABLE box_sim_inputs")
    c.commit()
    c.close()
    assert db.connect(tmp_path / "x.db").execute("SELECT COUNT(*) FROM box_sim_inputs").fetchone()[0] == 0


def test_a_saved_game_is_small():
    assert len(sim.pack([team("A"), team("B")], 1)) < 6000 and json.loads(zlib.decompress(sim.pack([team("A"), team("B")], 1)))["seed"] == 1
