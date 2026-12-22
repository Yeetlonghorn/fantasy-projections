"""NBA chance to play x minutes if he plays (ADR 0032): the model, the simulation, a run, and the fit."""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

from fp import nba_db
from fp.model import nba_fill as F
from fp.model import nba_fill_fit as X
from fp.model import nba_minutes as M
from fp.model import nba_play_chance as P
from fp.model import nba_play_chance_fit as PX
from fp.model import nba_project
from fp.model.nba_simulate import simulate_player
from test_api_nba_rerun import DAY, _seed, at
from test_nba_fill import FACTS, POS, _facts, _fake_history, _rows
from test_nba_fill import Q as FILL

Q = {"chance": [-1.5, 0.3, 0.3, 0.5],
     "minutes": dict({k: v for k, v in FILL.items() if k != "injured"}, chance_power=1.0), "spread": [30.0, 1.0, -0.03]}


# ---- model ----------------------------------------------------------------------------------------------------------
def test_benched_games_lower_his_chance_not_his_minutes_if_he_plays():
    rows = _rows([{"DEEP": (0, 8), "BIG": (0, 20)}, {"DEEP": (0, 0), "BIG": (0, 20)}, {"DEEP": (0, 8), "BIG": (0, 20)}])
    now = {"DEEP": 5.0, "BIG": 20.0}
    p, w, mix = P.team_split(rows, "NYK", now, {"DEEP", "BIG"}, set(), Q, FILL["injured"], POS)
    assert p["DEEP"] == pytest.approx(1 / (1 + np.exp(-(-1.5 + 0.3 * np.log(5) + 0.3 * np.log(5) ** 2))))
    assert p["BIG"] > p["DEEP"]
    assert w["DEEP"] == pytest.approx(p["DEEP"] * 8.0) and w["BIG"] == pytest.approx(p["BIG"] * 20.0)
    assert sum(mix.values()) == pytest.approx(1.0)


def test_a_starter_has_the_better_chance_and_no_minutes_do_not_break_it():
    a, b = P.chance(Q["chance"], [10.0, 10.0], [True, False])
    assert a > b
    assert 0 < P.chance(Q["chance"], [0.0], [False])[0] < 1


def test_expected_minutes_are_always_chance_times_minutes_if_he_plays():
    assert P.if_he_plays(6.0, 0.5) == (0.5, 12.0)
    for expected, p in ((30.0, 0.5), (47.0, 0.9), (48.0, 1.0)):     # 60 minutes if he plays cannot be: raise the chance
        q, m = P.if_he_plays(expected, p)
        assert q * m == pytest.approx(expected) and p <= q <= 1.0 and m <= 48.0
    assert P.if_he_plays(30.0, 0.5)[1] == pytest.approx(P.MAX_IF_PLAYS)


# ---- simulation -----------------------------------------------------------------------------------------------------
MEANS = {"pts": 4.0, "reb": 2.0, "ast": 1.0, "fg3m": 0.4, "stl": 0.3, "blk": 0.2, "tov": 0.5}


def _sim(chance, minutes=10.0, **k):
    return simulate_player(MEANS, minutes, 7, split={"chance": chance, "minutes": minutes / chance, "variance": 40.0}, **k)


def test_the_mean_stays_the_expected_one_and_a_benched_night_is_exactly_zero():
    from fp import nba_markets
    s = _sim(0.4)
    assert s["mean"] == pytest.approx(nba_markets.dk_points(MEANS) + s["bonus"])
    assert s["p10"] == 0.0 and s["p50"] == 0.0       # under a 50% chance the Median is 0
    assert s["p90"] > s["mean"]
    s = _sim(0.7)
    assert s["p10"] == 0.0 and s["p50"] > 0


def test_a_player_who_enters_and_scores_nothing_has_no_floor_below_zero():
    tiny = {"pts": 0.3, "reb": 0.1}
    s = simulate_player(tiny, 0.9, 7, split={"chance": 0.25, "minutes": 3.6, "variance": 30.0})
    assert s["p10"] == 0.0 and s["mean"] == pytest.approx(0.3 + 0.125 + s["bonus"])


def test_the_ceiling_is_his_night_if_he_plays():
    assert _sim(0.5)["p90"] > _sim(0.99)["p90"] + 2


def test_an_injury_tag_comes_on_top_of_the_chance_in_the_ranges_only():
    free, tagged = _sim(0.8), _sim(0.8, play_chance=0.5)
    assert tagged["mean"] == free["mean"] and tagged["bonus"] == free["bonus"]
    assert free["p50"] > 0 and tagged["p50"] == 0.0          # 0.8 x 0.5 = 40% to play
    assert tagged["p90"] < free["p90"]


@pytest.mark.parametrize("chance,minutes", [(0.05, 0.01), (0.1, 0.3), (0.99, 46.0), (1.0, 48.0)])
def test_extreme_minutes_still_simulate(chance, minutes):
    s = _sim(chance, minutes)
    assert all(np.isfinite(s[k]) for k in ("mean", "sd", "p10", "p50", "p90", "bonus"))


def test_without_the_split_nothing_changes():
    assert simulate_player(MEANS, 10.0, 7) == simulate_player(MEANS, 10.0, 7, split=None)


# ---- a run ----------------------------------------------------------------------------------------------------------
@pytest.fixture()
def con(tmp_path):
    path = tmp_path / "nba.db"
    _seed(path)
    c = nba_db.connect(path)
    # deep reserves: X1 is benched in three of the five games, N6 in two
    for pid, days in (("X1", "123"), ("N6", "24")):
        for d in days:
            c.execute("UPDATE box_scores SET played=0, starter=0, minutes=NULL, pts=NULL, reb=NULL, ast=NULL, fg3m=NULL,"
                      " stl=NULL, blk=NULL, tov=NULL WHERE player_id=? AND game_id LIKE ?", (pid, "2026-12-0" + d + "%"))
    c.commit()
    yield c
    c.close()


def _settings(**k):
    return dict(json.loads(json.dumps(nba_db.DEFAULT_SETTINGS)), **k)


def _rows_of(res):
    return {r[0]: r for r in res["fp_rows"]}


def test_a_run_splits_the_minutes_of_players_without_props(con):
    new = nba_project.compute_run(con, DAY, at(12), settings=_settings(play_chance=Q))
    old = nba_project.compute_run(con, DAY, at(12), settings=_settings(play_chance=None))
    rows, before = _rows_of(new), _rows_of(old)
    fill = [p for p, r in rows.items() if r[11] == "fill" and r[7] > 0]
    assert {"N1", "X1", "N6", "B2"} <= set(fill)
    for p in fill:
        assert 0 < rows[p][24] <= 1 and rows[p][24] * rows[p][25] == pytest.approx(rows[p][7])
    assert all(r[24] is None and r[25] is None for p, r in rows.items() if p not in fill)
    assert all(r[24] is None and r[25] is None for r in before.values())
    for t in (t for t in new["team_rows"] if t[1] == "NYK"):     # the others are too few to fill 241.5
        assert t[3] == pytest.approx(M.TEAM_MINUTES, abs=0.5)
    for p in ("M1", "O1"):       # no team total: prop players keep their minutes
        assert rows[p][7] == pytest.approx(before[p][7])


def test_the_split_needs_the_fitted_fill_and_older_settings_have_no_split(con):
    a = nba_project.compute_run(con, DAY, at(12), settings=_settings(play_chance=Q, fill_fit=None))
    b = nba_project.compute_run(con, DAY, at(12), settings=_settings(play_chance=None, fill_fit=None))
    assert a["fp_rows"] == b["fp_rows"]
    s = _settings()
    s.pop("play_chance")
    assert nba_project.compute_run(con, DAY, at(12), settings=s)["fp_rows"] \
        == nba_project.compute_run(con, DAY, at(12), settings=_settings(play_chance=None))["fp_rows"]


def test_a_team_its_prop_players_already_fill_keeps_the_fill_it_had(con):
    for p in ("N1", "N2", "N3", "N4", "N5"):
        con.execute("INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, market, book, line, "
                    "over_price, under_price) VALUES ('2026-12-10T12:00:00Z',?,?,?,?,'pts','fanduel',45.5,-110,-110)",
                    (DAY, DAY + "_BOS_NYK", p, p))
    con.commit()
    rows = _rows_of(nba_project.compute_run(con, DAY, at(12), settings=_settings(play_chance=Q)))
    assert rows["X1"][24] is None and rows["B2"][24] is not None


def test_the_chance_is_stored_and_copied_with_a_frozen_game(con):
    assert nba_db.DEFAULT_SETTINGS["play_chance"]
    a = nba_project.build_market_run(con, DAY, now=at(12))
    con.execute("UPDATE games SET tip_utc='2026-12-10T19:00:00Z', status='in_progress' WHERE game_id=?", (DAY + "_BOS_NYK",))
    con.commit()
    b = nba_project.build_market_run(con, DAY, now=dt.datetime(2026, 12, 10, 20, tzinfo=dt.timezone.utc))
    get = "SELECT play_chance, minutes_if_plays, minutes, frozen_run_id FROM fp_projections WHERE run_id=? AND player_id='N6'"
    x, y = tuple(con.execute(get, (a,)).fetchone()), tuple(con.execute(get, (b,)).fetchone())
    assert x[0] is not None and x[0] * x[1] == pytest.approx(x[2]) and x[3] is None
    assert y[:3] == x[:3] and y[3] == a


def test_an_older_database_gets_the_new_columns(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = nba_db.connect(p)
    for col in ("play_chance", "minutes_if_plays"):
        c.execute("ALTER TABLE fp_projections DROP COLUMN " + col) if sqlite3.sqlite_version_info >= (3, 35) else \
            pytest.skip("this SQLite cannot drop columns")
    c.commit()
    c.close()
    nba_db._ready.discard(str(p.resolve()))
    c = nba_db.connect(p)
    assert {"play_chance", "minutes_if_plays"} <= {r[1] for r in c.execute("PRAGMA table_info(fp_projections)")}
    c.close()


def test_a_run_before_adr_0032_reruns_without_the_chance():
    from fp.model import nba_backtest as B
    old = json.dumps({"points_fit": True, "fill_fit": nba_db.DEFAULT_SETTINGS["fill_fit"]})
    assert B._effective_settings(None, old, {})["play_chance"] is None
    assert B._effective_settings(None, old, B.VARIANTS["play_chance"]["settings"])["play_chance"] \
        == nba_db.DEFAULT_SETTINGS["play_chance"]
    new = json.dumps(nba_db.DEFAULT_SETTINGS)
    assert B._effective_settings(None, new, {})["play_chance"] == nba_db.DEFAULT_SETTINGS["play_chance"]
    for v in ("fill_fit", "fill_old"):
        assert B._effective_settings(None, new, B.VARIANTS[v]["settings"])["play_chance"] is None


# ---- the fit --------------------------------------------------------------------------------------------------------
def test_the_fit_and_the_site_compute_the_same_minutes(monkeypatch):
    hist = X.histories(_fake_history())
    seen, orig = [], F.features
    monkeypatch.setattr(F, "features", lambda *a: seen.append(a) or orig(*a))
    facts = _facts(hist)
    d = X.build(hist, facts)
    monkeypatch.undo()
    fill = nba_db.DEFAULT_SETTINGS["fill_fit"]
    now = X.predict(d, fill)
    p = P.chance(Q["chance"], now, d["starts"])
    q = dict(Q, minutes=dict(Q["minutes"], power=0.8, group_weight=0.2, prior_games=2.0, chance_power=1.9))
    pred = PX.predict(d, q, p)
    m = dict(q["minutes"], injured=FACTS["injured"])
    for case in range(0, len(seen), 25):
        a, r = seen[case], d["case"] == case
        b, mix = F.baselines(m, F.features(*a), a[6][a[4]], d["elsewhere"][r], if_plays=True)
        names = [str(i) for i in range(len(b))]
        posn = {n: "/".join(g for g, x in zip(("PG", "SF", "C"), s) if x > 0) for n, s in zip(names, d["P"][r])}
        got, _ = M._place(float(d["left"][case]), dict(zip(names, P.weight(m, p[r], b))), posn,
                          dict(zip(M.GROUPS, d["prop_groups"][case])), mix, M.TEAM_MINUTES, None, m["group_weight"])
        assert [got[n] for n in names] == pytest.approx(list(pred[r]), abs=1e-6)


def test_the_fit_scores_each_season_on_the_other():
    hist = X.histories(_fake_history(2, 15))
    d = X.build(hist, _facts(hist))
    res = PX.evaluate(d, nba_db.DEFAULT_SETTINGS["fill_fit"], workers=1)
    q = res["fitted"]
    assert len(q["chance"]) == 4 and set(q["minutes"]) == set(P.PARAMS) and len(q["spread"]) == 3
    assert [s["season"] for s in res["seasons"]] == [2026, 2027]
    assert res["all"]["fitted"]["rows"] == res["all"]["before"]["rows"] == len(d["y"])
    assert sum(c["rows"] for c in res["chance"]) == len(d["y"])


def test_the_api_gives_the_chance_and_the_page_shows_it(con, monkeypatch, tmp_path):
    from pathlib import Path

    from fastapi.testclient import TestClient

    from fp.api.app import app
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    nba_project.build_market_run(con, DAY, now=at(12))
    rows = {r["player_id"]: r for r in TestClient(app).get("/api/nba/projections?game_day=" + DAY).json()["rows"]}
    assert rows["N6"]["play_chance"] * rows["N6"]["minutes_if_plays"] == pytest.approx(rows["N6"]["minutes"])
    assert rows["S1"]["play_chance"] is None and rows["S1"]["minutes_if_plays"] is None
    js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    assert '["play_chance","Play %","r"],["minutes_if_plays","If plays","r"]' in js


def test_the_draws_saved_for_cash_percent_keep_the_games_he_never_enters():
    from fp.model.simulate import unpack_quantiles
    q = unpack_quantiles(_sim(0.6)["q"])
    assert (q == 0).mean() == pytest.approx(0.4, abs=0.05)
    assert q.mean() == pytest.approx(_sim(0.6)["mean"], rel=0.05)
    assert (unpack_quantiles(_sim(0.6, play_chance=0.5)["q"]) == q).all()     # an injury tag stays out of them
