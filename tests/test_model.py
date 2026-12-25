from __future__ import annotations

import math
import sqlite3
from collections import defaultdict

import numpy as np
import pytest

from fp import db, injuries
from fp.markets import KICKER_STATS, PROJECTED_STATS
from fp.model import devig, idp, kicker, props, scoring, team, usage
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
    # NFL one-sided props keep 4.5% (the NBA passes its own cut, ADR 0039)
    row = {"player_id": "p", "market": "rec", "book": "dk", "fetched_at": "t", "line": 4.5, "over_price": -110,
           "under_price": None}
    assert props.consensus_from_rows([row])[("p", "rec")]["quotes"]["dk"] == (4.5, pytest.approx((110 / 210) / 1.045))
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


def test_dst_int_from_qb_prop_else_model():
    from fp.model import dst
    ctx = {"team": "KC", "opp_implied": 22.5, "implied": 22.5, "hist": {"def_int": 2.0}}
    c = dst.params()["means"]["def_int"]
    lg = dst.params()["league"]["own_def_int"]
    assert dst.dst_means(ctx)["def_int"] == pytest.approx(math.exp(c["const"] + c["own"] * (2.0 - lg)))
    assert dst.dst_sources(ctx) == {}
    ctx["opp_qb_int"] = (0.42, 3)
    assert dst.dst_means(ctx)["def_int"] == 0.42 and dst.dst_sources(ctx) == {"def_int": 3}


def test_dst_sacks_combine():
    """team sacks = c * sum(props) + model * (1 - share); c anchors the slate's level to the model (ADR 0022)."""
    from fp.model import dst_sacks
    model = {t: 2.4 for t in "ABCDEF"}
    props = {t: {"p1": (0.5, 3), "p2": (0.3, 2)} for t in "ABCDE"}
    props["F"] = {"p1": (1.6, 4)}
    share = {t: 0.5 for t in "ABCDEF"}
    out, c = dst_sacks.combine(model, props, share)
    assert c == pytest.approx(6 * 2.4 * 0.5 / (5 * 0.8 + 1.6))
    assert out["F"]["mean"] == pytest.approx(c * 1.6 + 1.2) and out["F"]["n_books"] == 4
    assert out["A"]["mean"] < 2.4 < out["F"]["mean"]
    assert sum(v["mean"] for v in out.values()) == pytest.approx(6 * 2.4)   # slate level unchanged
    del props["F"]
    assert dst_sacks.combine(model, {t: props[t] for t in "ABC"}, share) == ({}, None)  # < MIN_TEAMS: model only


def test_dst_sack_market_in_means():
    from fp.model import dst
    ctx = {"team": "KC", "opp_implied": 22.5, "implied": 22.5}
    base = dst.dst_means(ctx)["sacks"]
    assert base == pytest.approx(dst.model_sacks(ctx))
    ctx["sack_market"] = {"mean": 3.0, "market": 1.5, "share": 0.5, "n_books": 5}
    m = dst.dst_means(ctx)
    assert m["sacks"] == 3.0 and dst.dst_sources(ctx) == {"sacks": 5}
    assert dst.market_fraction(ctx, m) == {"sacks": 0.5}


def test_dst_sacks_from_defender_props_end_to_end(tmp_path, monkeypatch):
    """Defender sack props on enough teams -> DST sacks source 'market'; shares from player def_sacks history."""
    from fp.model import dst_sacks
    monkeypatch.setattr(dst_sacks, "MIN_TEAMS", 2)  # the fixture has 4 teams
    con = make_fixture_db(tmp_path / "fx.db")
    teams = [r[0] for r in con.execute("SELECT DISTINCT team FROM team_week_stats")]
    week = con.execute("SELECT MAX(week) FROM props").fetchone()[0]
    season = con.execute("SELECT MAX(season) FROM props").fetchone()[0]
    for i, t in enumerate(teams):
        pid = f"edge_{t}"
        con.execute("INSERT INTO players (player_id, full_name, position, team, search_name) VALUES (?,?,?,?,?)",
                    (pid, f"Edge {t}", "DL", t, f"edge {t.lower()}"))
        for w in range(1, 4):
            con.execute("INSERT INTO player_week_stats (season, week, gsis_id, player_id, name, position, team, def_sacks) "
                        "VALUES (?,?,?,?,?,?,?,?)", (season, w, f"g_{t}", pid, f"Edge {t}", "DL", t, 1.0))
        con.execute("INSERT INTO props (fetched_at, season, week, player_id, raw_name, team, market, book, line, "
                    "over_price, under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    ("t", season, week, pid, f"Edge {t}", t, "def_sacks", "draftkings", 0.5, 100 + 20 * i, -150))
    con.commit()
    rid = run_projections(con, season, week)
    src = {r[0]: r[1] for r in con.execute(
        "SELECT player_id, source FROM stat_projections WHERE run_id=? AND stat='sacks'", (rid,))}
    notes = con.execute("SELECT notes FROM projection_runs WHERE run_id=?", (rid,)).fetchone()[0]
    assert len(src) == 4 and set(src.values()) == {"market"}, notes
    assert "DST sacks from defender props: 4 teams" in notes
    sk = {r[0]: r[1] for r in con.execute(
        "SELECT player_id, mean FROM stat_projections WHERE run_id=? AND stat='sacks'", (rid,))}
    from fp.model import dst
    from fp.model.team import build_team_contexts
    from fp.model.project import week_games
    ctx = build_team_contexts(con, season, week, week_games(con, season, week))
    model = {t: dst.model_sacks(ctx[t]) for t in sk}
    by_player = {f"edge_{t}": {"def_sacks": v} for t, v in
                 ((k[0][5:], (m["mean"], m["n_books"])) for k, m in props.market_consensus(con, season, week).items()
                  if k[1] == "def_sacks")}
    pr = dst_sacks.defender_props(con, season, week, by_player)
    want, _ = dst_sacks.combine(model, pr, dst_sacks.shares(con, season, week, pr))
    for t in sk:
        assert sk[t] == pytest.approx(want[t]["mean"])
    # same history and share for every edge: the shortest over price (likeliest sack) adds the most to the model
    lift = {t: sk[t] - model[t] * (1 - want[t]["share"]) for t in sk}
    assert lift[teams[0]] > lift[teams[-1]]


def test_dst_fitted_model():
    """ADR 0021: fitted means, TDs from turnovers, lumpy points allowed with the right mean."""
    from fp.model import dst
    p = dst.params()
    weak = dst.dst_means({"team": "A", "opp_implied": 16.0, "implied": 26.0})
    strong = dst.dst_means({"team": "B", "opp_implied": 29.0, "implied": 19.0})
    assert weak["sacks"] > strong["sacks"] and weak["fum_rec"] > strong["fum_rec"]
    assert strong["pts_allowed"] - weak["pts_allowed"] == pytest.approx(13.0, abs=0.01)
    assert weak["pts_allowed"] == pytest.approx(16.0 + p["pa"]["offset"], abs=0.01)
    # a market INT number moves TDs too
    lo = dst.dst_means({"team": "A", "opp_implied": 22.0, "opp_qb_int": (0.4, 3)})
    hi = dst.dst_means({"team": "A", "opp_implied": 22.0, "opp_qb_int": (1.0, 3)})
    assert hi["def_td"] - lo["def_td"] == pytest.approx(0.6 * p["td"]["per_int"])
    # real scores are lumpy: 20 and 17 far likelier than 19 and 18
    pmf = dst._pmf(21.0)
    assert pmf.sum() == pytest.approx(1.0) and pmf[20] > 2 * pmf[19] and pmf[17] > 2 * pmf[18]
    # the simulation keeps the means (TDs built from INT/FR draws)
    m, sds, d = dst.project_dst({"team": "A", "opp_implied": 22.0, "implied": 23.0}, n=40000)
    ev = sum(w * m[k] for k, w in scoring.DST_WEIGHTS.items()) + float(pmf_tiers(dst._pmf(22.0)))
    assert d["mean"] == pytest.approx(ev, abs=0.1) and d["p10"] < d["p50"] < d["p90"]


def pmf_tiers(pmf):
    return pmf @ scoring.dst_points_allowed(np.arange(len(pmf)))


def test_team_history_turnovers_given_up():
    con = db.connect(":memory:")
    con.executemany("INSERT INTO team_week_stats (season, week, team, opp, def_int, fumbles_rec) VALUES(?,?,?,?,?,?)",
                    [(2026, 1, "KC", "BUF", 1, 0), (2026, 1, "BUF", "KC", 3, 2), (2026, 2, "KC", "DEN", 0, 1)])
    h = team.team_history(con, 2026, 3)
    assert h["KC"]["int_thrown"] == 3 and h["KC"]["fum_lost"] == 2   # DEN row missing: that game left out
    assert h["BUF"]["int_thrown"] == 1 and h["BUF"]["fum_lost"] == 0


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
    skill = [p for p in st if "_" in p and p.split("_")[1][:1] in "QRWT"]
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
    # DST INTs = the opposing starter's pass_int prop consensus (ADR 0020)
    from fp.model.props import market_consensus
    cons = market_consensus(fx, 2026, 13)
    for t, o in (("KC", "BUF"), ("BUF", "KC"), ("PHI", "NYG"), ("NYG", "PHI")):
        assert st[t]["def_int"] == (pytest.approx(cons[(f"{o}_QB1", "pass_int")]["mean"]), "market")
        assert 0 < fp[(t, "dk")]["market_share"] < 1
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
    rosters = build_rosters(fx, set(ctx), market, [], injuries.week_statuses(fx, 2026, 13))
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


# ---------------- kickers ----------------
def test_kicker_scoring_arithmetic():
    line = dict(fg_made_0_39=2, fg_made_40_49=1, fg_made_50p=1, fg_missed=1, xp_made=3, xp_missed=1)
    for sc in ("std", "half", "ppr"):
        assert scoring.points(line, sc) == pytest.approx(6 + 4 + 5 - 1 + 3 - 1)
    assert scoring.points(line, "dk") == 0  # DK has no kickers
    assert scoring.points(dict(tackles=7), "ppr") == 7 and scoring.points(dict(tackles=7), "dk") == 0


def test_kicking_pts_round_trip():
    for mean, line in ((7.8, 7.5), (6.2, 6.5), (9.4, 8.5)):
        o, u = props.prob_over_under("kicking_pts", mean, line)
        assert props.solve_mean("kicking_pts", line, o / (o + u)) == pytest.approx(mean, rel=1e-3)
    assert props.kicking_pts_pmf(8.0).sum() == pytest.approx(1.0, abs=1e-6)
    assert (np.arange(len(props.kicking_pts_pmf(8.0))) * props.kicking_pts_pmf(8.0)).sum() == pytest.approx(8.0, rel=1e-4)


def _ctx(implied=24.0, opp_implied=21.0):
    v = team.team_volume(implied, implied - opp_implied)
    return {"implied": implied, "hist": {}, **v}


def test_fg_distance_split_and_misses():
    rows = [dict(fg_att=3, fg_made=3, fg_made_0_39=0, fg_made_40_49=1, fg_made_50p=2, xp_att=2, xp_made=2)] * 6
    st, info = kicker.kicker_means(_ctx(), rows, {"kicking_pts": (8.5, 3)})
    bands = sum(st[k]["mean"] for k in ("fg_made_0_39", "fg_made_40_49", "fg_made_50p"))
    assert bands == pytest.approx(st["fg_made"]["mean"])
    assert st["fg_missed"]["mean"] == pytest.approx(st["fg_att"]["mean"] - st["fg_made"]["mean"])
    assert st["xp_missed"]["mean"] == pytest.approx(st["xp_att"]["mean"] - st["xp_made"]["mean"])
    # long-range kicker history moves his 50+ share above the league share, but shrunk (< raw 67%)
    assert kicker.LEAGUE_DIST[2] < st["fg_made_50p"]["mean"] / st["fg_made"]["mean"] < 0.5
    assert info["rates"]["fg_pct"] > kicker.LEAGUE_FG_PCT
    # simulated fantasy mean = exact linear mean
    dist, _ = kicker.kicker_distribution(st, info["rates"], n=20000, seed=3)
    assert dist["std"]["mean"] == pytest.approx(scoring.points({k: v["mean"] for k, v in st.items()}, "std"))
    assert dist["std"]["p10"] < dist["std"]["p50"] < dist["std"]["p90"]
    assert "dk" not in dist


def test_kicking_pts_market_blend():
    c = _ctx()
    m0, _ = kicker.kicker_means(c, None, {})
    model_pts = 3 * m0["fg_made"]["mean"] + m0["xp_made"]["mean"]
    m1, info = kicker.kicker_means(c, None, {"kicking_pts": (model_pts + 2.0, 5)})
    new_pts = 3 * m1["fg_made"]["mean"] + m1["xp_made"]["mean"]
    assert model_pts + 1.4 < new_pts < model_pts + 1.95        # mostly toward the market, blended
    assert m1["fg_made"]["mean"] > m0["fg_made"]["mean"] and m1["xp_made"]["mean"] > m0["xp_made"]["mean"]
    assert m1["fg_made"]["source"] == "market" and m0["fg_made"]["source"] == "model"
    assert 0.5 < kicker.market_share(m1, info) < 1


def test_kicker_volume_follows_implied_points():
    lo, _ = kicker.kicker_means(_ctx(17.0, 24.0), None)
    hi, _ = kicker.kicker_means(_ctx(29.0, 20.0), None)
    assert hi["xp_att"]["mean"] > lo["xp_att"]["mean"] + 1 and hi["fg_att"]["mean"] > lo["fg_att"]["mean"]


# ---------------- IDP ----------------
def test_tackle_prop_round_trip():
    for mean, line in ((8.3, 7.5), (4.6, 4.5), (10.2, 9.5)):
        o, u = props.prob_over_under("tackles", mean, line)
        assert props.solve_mean("tackles", line, o / (o + u)) == pytest.approx(mean, rel=1e-3)
    rows = [dict(player_id="d", market="tackles", book=b, fetched_at="t", line=6.5, over_price=-110, under_price=-110)
            for b in ("draftkings", "fanduel")]
    rows += [dict(player_id="e", market=m, book="draftkings", fetched_at="t", line=ln, over_price=-110, under_price=-110)
             for m, ln in (("tackles_solo", 4.5), ("tackle_assists", 1.5))]
    c = props.consensus_from_rows(rows, extra_markets=props.IDP_EXTRA_MARKETS)
    assert 6.6 < c[("d", "tackles")]["mean"] < 7.3 and c[("d", "tackles")]["n_books"] == 2
    mk = {k[1]: (v["mean"], v["n_books"]) for k, v in c.items() if k[0] == "e"}
    combined = idp.market_tackles(mk)[0]
    assert combined == pytest.approx(mk["tackles_solo"][0] + mk["tackle_assists"][0])
    solo_only = idp.market_tackles({"tackles_solo": mk["tackles_solo"]})[0]
    assert solo_only == pytest.approx(mk["tackles_solo"][0] / idp.SOLO_SHARE)


def _def_hist(team="DAL", weeks=6, lb=9, db=5, team_tk=60):
    rows, tw = {"lb": [], "db": []}, {}
    for wk in range(12, 12 - weeks, -1):
        rows["lb"].append(dict(season=2026, week=wk, team=team, tackles=lb))
        rows["db"].append(dict(season=2026, week=wk, team=team, tackles=db))
        tw[(2026, wk, team)] = team_tk
    return rows, tw


def test_team_tackles_fallback_scales_with_opponent_plays():
    rows, tw = _def_hist()
    roster = [dict(pid="lb", pos="LB", avail=1.0, rows=rows["lb"]), dict(pid="db", pos="DB", avail=1.0, rows=rows["db"]),
              dict(pid="new", pos="DB", avail=1.0, rows=None)]
    lo = idp.allocate_team_tackles(idp.expected_team_tackles(55, 1.0), roster, {}, tw)
    hi = idp.allocate_team_tackles(idp.expected_team_tackles(70, 1.0), roster, {}, tw)
    for p in ("lb", "db", "new"):
        assert hi[p]["mean"] == pytest.approx(lo[p]["mean"] * 70 / 55)
    assert 8 < hi["lb"]["mean"] < 11 and lo["new"]["mean"] < 1
    # team rate calibrated from history: def_tackles per opponent play
    team_rows = [dict(season=2026, week=w, team=t, opp=o, plays=pl, def_tackles=dt)
                 for w in range(5, 12) for t, o, pl, dt in (("DAL", "NYG", 60, 66), ("NYG", "DAL", 66, 60))]
    league, rates = idp.tackle_rates(team_rows, idp.team_week_tackles(team_rows, []))
    assert league == pytest.approx(1.0) and rates["DAL"] == pytest.approx(1.0)
    # more opponent plays through team.py -> more expected tackles
    assert team.team_volume(28, 7)["plays"] > team.team_volume(18, -7)["plays"]


def test_idp_injury_and_market():
    rows, tw = _def_hist()
    roster = [dict(pid="lb", pos="LB", avail=0.0, rows=rows["lb"]),
              dict(pid="lb2", pos="LB", avail=1.0, rows=[dict(r, tackles=4) for r in rows["lb"]]),
              dict(pid="db", pos="DB", avail=0.85, rows=rows["db"])]
    base = idp.allocate_team_tackles(60, [dict(r, avail=1.0) for r in roster], {}, tw)
    out = idp.allocate_team_tackles(60, roster, {"db": {"tackles": (6.0, 3)}}, tw)
    assert out["lb"]["mean"] == 0
    assert out["lb2"]["mean"] > base["lb2"]["mean"] * 1.5          # absorbs the injured starter's volume
    assert out["db"] == {"mean": pytest.approx(6.0 * 0.85), "source": "market", "n_books": 3}


def test_kickers_idp_end_to_end(fx):
    run_id = run_projections(fx, 2026, 13)
    st = _stats(fx, run_id)
    fp = {(r["player_id"], r["scoring"]): dict(r) for r in
          fx.execute("SELECT * FROM fp_projections WHERE run_id=?", (run_id,))}
    for t in IMPLIED:
        k = f"{t}_K1"
        assert set(KICKER_STATS) <= set(st[k])
        assert (k, "dk") not in fp and (f"{t}_LB1", "dk") not in fp
        f = fp[(k, "std")]
        assert f["position"] == "K" and f["team"] == t and f["game_id"] and 5 < f["mean"] < 11
        assert f["p10"] < f["p50"] < f["p90"]
        assert fp[(k, "std")]["mean"] == pytest.approx(fp[(k, "ppr")]["mean"])
        assert 6 < fp[(f"{t}_LB1", "std")]["mean"] < 11
        assert 0 < fp[(f"{t}_DB3", "std")]["mean"] < 1.2         # no props, no history -> replacement
    assert ("KC_K2", "std") not in fp                              # IR kicker skipped, K1 projected
    assert st["KC_K1"]["fg_made"][1] == "market" and st["NYG_K1"]["fg_made"][1] == "model"
    assert fp[("KC_K1", "std")]["market_share"] > 0.5 and fp[("NYG_K1", "std")]["market_share"] == 0
    assert st["BUF_LB1"]["tackles"][1] == "market"                 # from solo + assist props
    assert st["KC_DB1"]["tackles"][1] == "market" and st["KC_DB2"]["tackles"][1] == "model"
    assert fp[("NYG_LB2", "std")]["mean"] == 0                     # Out
    assert 2 < fp[("KC_LB2", "std")]["mean"] < 8 and fp[("KC_LB2", "std")]["opp"] == "BUF"


def test_kickers_idp_without_history_or_props(tmp_path):
    con = db.connect(tmp_path / "k.db")
    con.execute("INSERT INTO game_lines VALUES ('2026_13_DAL_NYG','dk','t',3.0,-110,-110,44.0,-110,-110,NULL,NULL)")
    con.executemany("INSERT INTO players(player_id, full_name, search_name, position, team) VALUES (?,?,?,?,?)",
                    [("k", "K K", "kk", "K", "DAL"), ("l", "L B", "lb", "LB", "NYG"), ("c", "C B", "cb", "CB", "NYG")])
    con.commit()
    run_id = run_projections(con, 2026, 13)
    rows = {r["player_id"]: dict(r) for r in con.execute(
        "SELECT * FROM fp_projections WHERE run_id=? AND scoring='std'", (run_id,))}
    assert 5 < rows["k"]["mean"] < 10 and rows["k"]["opp"] == "NYG"
    assert rows["c"]["position"] == "DB" and 0 < rows["l"]["mean"] < 1.5


# ---------------- freeze rule ----------------
def test_freeze_started_games(fx):
    from datetime import datetime, timezone
    ko_a = datetime(2026, 12, 6, 21, 25, tzinfo=timezone.utc)   # BUF@KC (game A)
    # NYG@PHI (game B) kicks off 18:00, i.e. earlier; push B's kickoff later so only A has started
    fx.execute("UPDATE dk_salaries SET kickoff_utc='2026-12-07T01:20:00+00:00' WHERE game_id='2026_13_NYG_PHI'")
    fx.execute("UPDATE games SET kickoff_utc='2026-12-06T21:25:00+00:00'")
    fx.commit()
    t1 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    r1 = run_projections(fx, 2026, 13, now=t1)
    assert fx.execute("SELECT COUNT(*) FROM fp_projections WHERE run_id=? AND frozen_run_id IS NOT NULL", (r1,)).fetchone()[0] == 0

    def snap(run, gid):
        fp = fx.execute("""SELECT player_id,scoring,name,position,team,opp,game_id,mean,sd,p10,p50,p90,market_share
                           FROM fp_projections WHERE run_id=? AND game_id=? ORDER BY 1,2""", (run, gid)).fetchall()
        st = fx.execute("""SELECT player_id,stat,mean,sd,source,n_books FROM stat_projections WHERE run_id=?
                           AND player_id IN (SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=?)
                           ORDER BY 1,2""", (run, run, gid)).fetchall()
        return [tuple(r) for r in fp], [tuple(r) for r in st]

    # change props: remove game A's, shift game B's
    fx.execute("DELETE FROM props WHERE game_id='2026_13_BUF_KC'")
    fx.execute("UPDATE props SET line=line+10 WHERE game_id='2026_13_NYG_PHI' AND market='rec_yds'")
    fx.commit()
    t2 = datetime(2026, 12, 6, 22, 0, tzinfo=timezone.utc)
    r2 = run_projections(fx, 2026, 13, now=t2)
    a1, a2 = snap(r1, "2026_13_BUF_KC"), snap(r2, "2026_13_BUF_KC")
    assert a1[0] and a1 == a2
    frz = lambda run, gid: {r[0] for r in fx.execute(  # noqa: E731
        "SELECT frozen_run_id FROM fp_projections WHERE run_id=? AND game_id=?", (run, gid))}
    assert frz(r2, "2026_13_BUF_KC") == {r1}
    assert frz(r2, "2026_13_NYG_PHI") == {None}
    assert snap(r1, "2026_13_NYG_PHI") != snap(r2, "2026_13_NYG_PHI")
    assert "2026_13_BUF_KC" in fx.execute("SELECT notes FROM projection_runs WHERE run_id=?", (r2,)).fetchone()[0]
    # run 3 later: A stays frozen at run 1
    r3 = run_projections(fx, 2026, 13, now=datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc))
    assert snap(r3, "2026_13_BUF_KC") == a1
    assert frz(r3, "2026_13_BUF_KC") == {r1}
    assert frz(r3, "2026_13_NYG_PHI") == {None}


def test_started_game_without_prekickoff_run_is_live(fx):
    from datetime import datetime, timezone
    r = run_projections(fx, 2026, 13, now=datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc))
    assert fx.execute("SELECT COUNT(*) FROM fp_projections WHERE run_id=? AND frozen_run_id IS NOT NULL", (r,)).fetchone()[0] == 0
    assert fx.execute("SELECT COUNT(*) FROM fp_projections WHERE run_id=?", (r,)).fetchone()[0] > 100


def test_final_game_copied_from_prekickoff_run(fx):
    from datetime import datetime, timezone
    r1 = run_projections(fx, 2026, 13, now=datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))
    n1 = fx.execute("SELECT COUNT(*) FROM fp_projections WHERE run_id=? AND game_id='2026_13_BUF_KC'", (r1,)).fetchone()[0]
    assert n1 > 0
    fx.execute("UPDATE games SET status='final' WHERE game_id='2026_13_BUF_KC'")
    fx.commit()
    r2 = run_projections(fx, 2026, 13, now=datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc))
    rows = fx.execute("SELECT frozen_run_id, mean FROM fp_projections WHERE run_id=? AND game_id='2026_13_BUF_KC'", (r2,)).fetchall()
    assert len(rows) == n1 and {r[0] for r in rows} == {r1}
    assert "2026_13_BUF_KC" in fx.execute("SELECT notes FROM projection_runs WHERE run_id=?", (r2,)).fetchone()[0]


def test_final_game_without_prekickoff_run_is_skipped(fx):
    from datetime import datetime, timezone
    fx.execute("UPDATE games SET status='final' WHERE game_id='2026_13_BUF_KC'")
    fx.commit()
    r = run_projections(fx, 2026, 13, now=datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc))
    assert fx.execute("SELECT COUNT(*) FROM fp_projections WHERE run_id=? AND game_id='2026_13_BUF_KC'", (r,)).fetchone()[0] == 0
