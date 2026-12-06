import math
import sqlite3
from collections import defaultdict

import numpy as np
import pytest

from fp import db
from fp.markets import PROJECTED_STATS
from fp.model import devig, props, scoring, team, usage
from fp.model.project import run_projections
from fp.model.simulate import fantasy_distribution
from tests.fixtures_quant import IMPLIED, make_fixture_db


# ---------------- devig ----------------
def test_american_to_prob():
    assert devig.american_to_prob(-110) == pytest.approx(110 / 210)
    assert devig.american_to_prob(150) == pytest.approx(0.4)
    assert devig.american_to_prob(None) is None
    assert devig.american_to_prob(0) is None


def test_two_way_and_one_way():
    assert devig.two_way_novig(-110, -110) == pytest.approx(0.5)
    po, pu = 150 / 250, 100 / 230
    assert devig.two_way_novig(-150, 130) == pytest.approx(po / (po + pu))
    assert devig.one_way_novig(-110, hold=0.05) == pytest.approx((110 / 210) / 1.05)
    assert devig.one_way_novig(200, "anytime_td") == pytest.approx((1 / 3) / 1.07)
    # under-only quote -> 1 - fair(under)
    assert devig.novig_over(None, -110, "rec") == pytest.approx(1 - (110 / 210) / 1.045)


def test_prob_to_american_roundtrip():
    for p in (0.2, 0.45, 0.5, 0.6, 0.85):
        assert devig.american_to_prob(devig.prob_to_american(p)) == pytest.approx(p, abs=0.003)


# ---------------- props ----------------
@pytest.mark.parametrize("market,mean,line", [
    ("pass_yds", 265.0, 255.5), ("rec_yds", 70.0, 64.5), ("rush_yds", 18.0, 15.5), ("rec", 5.4, 4.5),
    ("pass_att", 34.0, 34.0), ("pass_tds", 1.8, 1.5), ("pass_int", 0.7, 0.5), ("rush_att", 15.0, 14.5),
])
def test_mean_solving_round_trip(market, mean, line):
    o, u = props.prob_over_under(market, mean, line)
    p_fair = o / (o + u)
    assert props.solve_mean(market, line, p_fair) == pytest.approx(mean, rel=1e-3)


def test_anytime_td_lambda():
    assert props.solve_mean("anytime_td", 0.5, 0.5) == pytest.approx(math.log(2))
    assert props.solve_mean("anytime_td", 0.5, 0.3) == pytest.approx(-math.log(0.7))


def test_yards_mean_above_line_at_even_odds():
    m = props.solve_mean("rec_yds", 60.5, 0.5)
    assert 61 < m < 68  # right-skewed: mean above the median-ish line


def test_consensus_latest_snapshot_and_weights():
    rows = [
        dict(player_id="p1", market="rec", book="draftkings", fetched_at="2026-12-05", line=9.5, over_price=-110, under_price=-110),
        dict(player_id="p1", market="rec", book="draftkings", fetched_at="2026-12-06", line=4.5, over_price=-110, under_price=-110),
        dict(player_id="p1", market="rec", book="pinnacle", fetched_at="2026-12-06", line=5.5, over_price=-110, under_price=-110),
        dict(player_id=None, market="rec", book="fanduel", fetched_at="2026-12-06", line=1.5, over_price=-110, under_price=-110),
    ]
    c = props.consensus_from_rows(rows)
    assert set(c) == {("p1", "rec")}
    r = c[("p1", "rec")]
    assert r["n_books"] == 2
    m_dk, m_pin = r["books"]["draftkings"], r["books"]["pinnacle"]
    assert m_dk < 6 and m_pin > m_dk
    assert r["mean"] == pytest.approx((m_dk + 3 * m_pin) / 4)  # pinnacle weight 3


# ---------------- scoring ----------------
def test_scoring_arithmetic():
    line = dict(pass_yds=310, pass_tds=2, pass_int=1, rush_yds=20, rush_tds=1, rec=0, fumbles_lost=1)
    # std: 12.4 + 8 - 2 + 2 + 6 - 2
    assert scoring.points(line, "std") == pytest.approx(24.4)
    # dk: 12.4 + 8 - 1 + 2 + 6 - 1 + 3 bonus
    assert scoring.game_points(line, "dk") == pytest.approx(29.4)
    wr = dict(rec=8, rec_yds=104, rec_tds=1)
    assert scoring.game_points(wr, "half") == pytest.approx(4 + 10.4 + 6)
    assert scoring.game_points(wr, "ppr") == pytest.approx(8 + 10.4 + 6)
    assert scoring.game_points(wr, "dk") == pytest.approx(8 + 10.4 + 6 + 3)


def test_dst_scoring():
    assert [int(scoring.dst_points_allowed(x)) for x in (0, 6, 7, 13, 14, 20, 21, 27, 28, 34, 35)] == \
        [10, 7, 4, 4, 1, 1, 0, 0, -1, -1, -4]
    s = dict(sacks=3, def_int=1, fum_rec=1, def_td=1, safety=0, blocked_kick=0, pts_allowed=17)
    assert scoring.dst_points(s) == pytest.approx(3 + 2 + 2 + 6 + 1)


def test_simulation_preserves_mean_and_bonus():
    means = dict(rec=6, targets=9, rec_yds=85, rec_tds=0.6)
    dist, sds = fantasy_distribution(means, n=20000, seed=1)
    assert dist["ppr"]["mean"] == pytest.approx(6 + 8.5 + 3.6)
    assert dist["dk"]["mean"] > dist["ppr"]["mean"] + 0.3  # expected 100-yd bonus
    assert dist["dk"]["p10"] < dist["dk"]["p50"] < dist["dk"]["p90"]
    assert 25 < sds["rec_yds"] < 70


# ---------------- team ----------------
def test_implied_points_and_volume():
    v = team.team_volume(28.0, 7.0)
    w = team.team_volume(21.0, -7.0)
    assert v["rush_att"] > w["rush_att"] and v["pass_att"] < w["pass_att"]
    assert v["off_td"] > w["off_td"]
    assert v["pass_att"] + v["rush_att"] + v["sacks"] == pytest.approx(v["plays"])
    # ~3 TDs for 28 points, ~2 for 21
    assert 2.8 < v["off_td"] < 3.5 and 1.8 < w["off_td"] < 2.5


@pytest.fixture()
def fx(tmp_path):
    con = make_fixture_db(tmp_path / "quant.db")
    yield con
    con.close()


def test_games_and_contexts(fx):
    g = team.week_games(fx, 2026, 13)
    assert set(g) == {"2026_13_BUF_KC", "2026_13_NYG_PHI"}  # NYG@PHI only in dk_salaries / lines
    ctx = team.build_team_contexts(fx, 2026, 13, g)
    # spread+total fallback for PHI/NYG (no team_totals): latest lines only, consensus -7.5 / 42.5
    assert ctx["PHI"]["implied"] == pytest.approx(25.0, abs=0.01)
    assert ctx["NYG"]["implied"] == pytest.approx(17.5, abs=0.01)
    # team totals preferred for KC/BUF
    assert ctx["KC"]["has_team_totals"]
    assert ctx["KC"]["implied"] > 25.5 and ctx["BUF"]["implied"] == pytest.approx(23.5, abs=0.01)


# ---------------- end to end ----------------
def _stats(con, run_id):
    d = defaultdict(dict)
    for r in con.execute("SELECT player_id, stat, mean, source FROM stat_projections WHERE run_id=?", (run_id,)):
        d[r["player_id"]][r["stat"]] = (r["mean"], r["source"])
    return d


def test_run_projections_fixture(fx):
    run_id = run_projections(fx, 2026, 13)
    st = _stats(fx, run_id)
    fp = {(r["player_id"], r["scoring"]): dict(r) for r in
          fx.execute("SELECT * FROM fp_projections WHERE run_id=?", (run_id,))}
    # every skill player has all stats and all 4 scorings; 4 DSTs
    skill = [p for p in st if "_" in p]
    assert len(skill) == 33
    for p in skill:
        assert set(PROJECTED_STATS) <= set(st[p])
        for sc in ("std", "half", "ppr", "dk"):
            assert (p, sc) in fp
    for t in IMPLIED:
        assert fp[(t, "dk")]["position"] == "DST" and 3 < fp[(t, "dk")]["mean"] < 11
    dk = lambda p: fp[(p, "dk")]["mean"]  # noqa: E731
    # sanity targets
    assert 20 <= dk("KC_QB1") <= 26
    for t in ("KC", "PHI", "BUF"):
        assert 15 <= dk(f"{t}_RB1") <= 23
        assert 15 <= dk(f"{t}_WR1") <= 22
    # sources
    assert st["KC_WR1"]["rec_yds"][1] == "market" and st["KC_WR3"]["rec_yds"][1] == "model"
    assert fp[("KC_WR1", "dk")]["market_share"] > 0.9 and fp[("KC_WR3", "dk")]["market_share"] == 0
    # injured player zeroed, backup QB zeroed, rookie low but positive
    assert dk("PHI_WR2") == 0 and dk("KC_QB2") == 0
    assert 0.5 < dk("NYG_WR4") < 6
    # no-props player with history gets a real projection
    assert 5 < dk("KC_WR3") < 15
    assert fp[("KC_WR1", "dk")]["game_id"] == "2026_13_BUF_KC" and fp[("KC_WR1", "dk")]["opp"] == "BUF"
    # DK mean >= PPR mean (bonuses), p10 < p50 < p90
    for p in skill:
        f = fp[(p, "dk")]
        assert f["mean"] >= fp[(p, "ppr")]["mean"] - 1e-9
        if f["mean"] > 1:
            assert f["p10"] < f["p50"] < f["p90"]


def test_team_volume_adds_up(fx):
    g = team.week_games(fx, 2026, 13)
    ctx = team.build_team_contexts(fx, 2026, 13, g)
    from fp.model.project import build_rosters
    gsis = {r["gsis_id"]: r["player_id"] for r in fx.execute("SELECT gsis_id, player_id FROM players")}
    hist = usage.load_history(fx, 2026, 13, gsis)
    market = props.market_consensus(fx, 2026, 13)
    by_p = defaultdict(dict)
    for (pid, m), v in market.items():
        by_p[pid][m] = (v["mean"], v["n_books"])
    rosters = build_rosters(fx, set(ctx), market, [])
    for t, roster in rosters.items():
        for p in roster:
            p["hist"] = hist.get(p["pid"])
        out, T = usage.allocate_team(ctx[t], roster, by_p)
        tot = lambda s: sum(v[s]["mean"] for v in out.values())  # noqa: E731
        # volume matches the team total unless a residual-scale clip binds (then within a few %)
        assert tot("targets") == pytest.approx(T["targets"], rel=0.03)
        # carries: when markets claim nearly all team carries the residual-scale clip binds and the team
        # total rises (market wins over the league-average volume model) -- never falls short
        assert T["rush_att"] * 0.97 <= tot("rush_att") <= T["rush_att"] * 1.1
        assert tot("pass_att") == pytest.approx(T["pass_att"], rel=1e-6)
        # passing game reconciled: receivers == QB exactly
        qb = out[T["starter_qb"]]
        assert tot("rec_yds") == pytest.approx(qb["pass_yds"]["mean"], rel=1e-9)
        assert tot("rec") == pytest.approx(qb["pass_cmp"]["mean"], rel=1e-9)
        assert tot("rec_tds") == pytest.approx(qb["pass_tds"]["mean"], rel=1e-9)
        assert qb["pass_yds"]["mean"] == pytest.approx(T["pass_yds"], rel=0.1)
        # team TDs consistent with implied points
        tds = tot("rush_tds") + tot("rec_tds")
        assert tds == pytest.approx(ctx[t]["off_td"], rel=0.2)


def test_reconcile_passing_meets_in_between():
    def st(**kw):
        d = {k: {"mean": 0.0, "source": "model", "n_books": 0} for k in PROJECTED_STATS}
        for k, v in kw.items():
            d[k] = {"mean": v, "source": "market", "n_books": 5}
        return d
    out = {"qb": st(pass_yds=250.0, pass_cmp=22.0, pass_tds=1.6),
           "a": st(targets=10, rec=7.0, rec_yds=90.0, rec_tds=0.8),
           "b": st(targets=6, rec=5.0, rec_yds=60.0, rec_tds=0.5),
           "c": st(targets=15, rec=12.0, rec_yds=150.0, rec_tds=0.7)}   # receivers: 300 yds, 24 rec, 2.0 TD
    usage.reconcile_passing(out, "qb")
    yds = [out[p]["rec_yds"]["mean"] for p in "abc"]
    assert sum(yds) == pytest.approx(275.0) and out["qb"]["pass_yds"]["mean"] == pytest.approx(275.0)
    assert yds[0] / yds[1] == pytest.approx(1.5)                       # shares preserved
    assert out["qb"]["pass_cmp"]["mean"] == pytest.approx(23.0)
    assert sum(out[p]["rec"]["mean"] for p in "abc") == pytest.approx(23.0)
    assert out["qb"]["pass_tds"]["mean"] == pytest.approx(1.8)
    assert sum(out[p]["rec_tds"]["mean"] for p in "abc") == pytest.approx(1.8)
    assert out["a"]["rec_yds"]["source"] == "market" and out["a"]["rec_yds"]["n_books"] == 5


def test_band_contains_mean_for_tiny_projection():
    dist, _ = fantasy_distribution(dict(rush_att=0.2, rush_yds=0.8, rush_tds=0.01, fumbles_lost=0.001), seed=3)
    for d in dist.values():
        assert d["p10"] <= d["mean"] <= d["p90"]


def test_out_player_volume_redistributed():
    ctx = dict(team.team_volume(22.5, 0.0), off_td=2.4)
    h = lambda t, c: {"w": 3.0, "targets": t * 3, "rec": t * 2, "rec_yds": t * 24, "rec_tds": 0.3,  # noqa: E731
                      "rush_att": c * 3, "rush_yds": c * 12, "rush_tds": 0.3, "tgt_share": t / 30, "car_share": c / 25}
    roster = [{"pid": "qb", "pos": "QB", "avail": 1, "hist": None, "salary": 6000},
              {"pid": "a", "pos": "WR", "avail": 1, "hist": h(10, 0)},
              {"pid": "b", "pos": "WR", "avail": 1, "hist": h(10, 0)},
              {"pid": "rb", "pos": "RB", "avail": 1, "hist": h(4, 20)}]
    base, _ = usage.allocate_team(ctx, roster, {})
    roster[2]["avail"] = 0
    hurt, T = usage.allocate_team(ctx, roster, {})
    assert hurt["b"]["targets"]["mean"] == 0
    assert hurt["a"]["targets"]["mean"] > base["a"]["targets"]["mean"] * 1.4
    assert sum(v["targets"]["mean"] for v in hurt.values()) == pytest.approx(T["targets"])


def test_empty_db_does_not_crash(tmp_path):
    con = db.connect(tmp_path / "empty.db")
    run_id = run_projections(con, 2026, 13)
    assert run_id is not None
    assert "no games" in con.execute("SELECT notes FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()[0]


def test_lines_without_props_or_history(tmp_path):
    con = db.connect(tmp_path / "lines.db")
    con.execute("INSERT INTO game_lines VALUES ('2026_13_DAL_NYG','dk','t',3.0,-110,-110,44.0,-110,-110,NULL,NULL)")
    con.execute("INSERT INTO players(player_id, full_name, search_name, position, team) VALUES ('x','A B','ab','WR','DAL')")
    con.commit()
    run_id = run_projections(con, 2026, 13)
    r = con.execute("SELECT * FROM fp_projections WHERE run_id=? AND player_id='x' AND scoring='dk'", (run_id,)).fetchone()
    assert r is not None and r["mean"] > 0 and r["team"] == "DAL" and r["opp"] == "NYG"
    assert con.execute("SELECT COUNT(*) FROM fp_projections WHERE run_id=? AND position='DST'", (run_id,)).fetchone()[0] == 8
