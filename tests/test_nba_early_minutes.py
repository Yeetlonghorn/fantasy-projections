"""NBA minutes before the props are up (ADR 0045): the trees, their inputs, the rule, and a run."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from fp import nba_db
from fp.model import nba_backtest as B
from fp.model import nba_early_minutes as E
from fp.model import nba_early_minutes_fit as X
from fp.model import nba_minutes as M
from fp.model import nba_project
from test_api_nba_rerun import DAY, GAME, _seed, at

SETTING = nba_db.DEFAULT_SETTINGS["early_minutes"]
NYK = ["H1", "N1", "N2", "N3", "N4", "N5", "N6", "S1", "X1"]


@pytest.fixture()
def con(tmp_path):
    path = tmp_path / "nba.db"
    _seed(path)
    c = nba_db.connect(path)
    # last season for some, scores, fouls: whatever the inputs read
    c.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status, home_score, "
              "away_score) VALUES ('2026-03-01_BOS_NYK', '2026-03-01', 'BOS', 'NYK', 2026, 2, 'final', 121, 99)")
    for p, m in (("S1", 34), ("N6", 12), ("B1", 30)):
        c.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes) "
                  "VALUES ('2026-03-01_BOS_NYK',?,?,?,?,1,1,?)", ("e" + p, p, p, "BOS" if p == "B1" else "NYK", m))
    c.execute("UPDATE games SET home_score = 100 + CAST(substr(game_id, 10, 1) AS INTEGER) * 4, away_score = 104 "
              "WHERE status='final' AND season=2027")
    c.execute("UPDATE box_scores SET fga=10, fta=3, pf=2, plus_minus=4")
    # N6 is a deep reserve: benched twice, never a starter
    c.execute("UPDATE box_scores SET starter=0 WHERE player_id='N6'")
    c.execute("UPDATE box_scores SET played=0, minutes=NULL, pts=NULL WHERE player_id='N6' AND "
              "(game_id LIKE '2026-12-02%' OR game_id LIKE '2026-12-04%')")
    c.commit()
    yield c
    c.close()


def _settings(**k):
    return dict(json.loads(json.dumps(nba_db.DEFAULT_SETTINGS)), **k)


def _run(con, **k):
    return nba_project.compute_run(con, DAY, at(12), settings=_settings(**k))


def _of(res):
    return {r[0]: r for r in res["fp_rows"]}


def _inputs(con, day=DAY, players=NYK, out=(), starters=None):
    fill = E.load(SETTING["model"], True).fill
    return E.Past(con, day).inputs("NYK", "BOS", True, False, players, out, starters, {}, fill)


# ---- the trees ------------------------------------------------------------------------------------------------------
def test_the_saved_trees_give_the_researchs_minutes():
    want = json.loads((Path(__file__).parent / "fixtures" / "nba_early_minutes.json").read_text())
    x = {n: np.array([np.nan if v is None else v for v in c]) for n, c in want["inputs"].items()}
    assert any(np.isnan(v).any() for v in x.values())
    assert E.load("2026-12-25", True).predict(x) == pytest.approx(want["minutes"], abs=1e-9)


@pytest.mark.parametrize("confirmed", [True, False])
def test_the_site_has_the_files_its_setting_names(confirmed):
    t = E.load(SETTING["model"], confirmed)
    assert t.names == X.NAMES and len(t.arrays["roots"]) == X.ROUNDS
    assert set(t.fill) == {"fill_fit", "play_chance"}


def test_a_new_fit_reads_the_same_with_numpy(tmp_path):
    lightgbm = pytest.importorskip("lightgbm")
    rng = np.random.default_rng(0)
    x = {n: rng.normal(size=600) for n in ("a", "b", "c")}
    x["b"][rng.random(600) < 0.2] = np.nan
    y = np.clip(20 + 5 * x["a"] + np.nan_to_num(x["b"], nan=7.0), 0, 46)
    par = dict(X.PARAMS, min_data_in_leaf=20)
    t = X.fit(x, y, rounds=30, params=par, names=("a", "b", "c"))
    table = np.column_stack([x[n].astype(np.float32) for n in "abc"])
    model = lightgbm.train(par, lightgbm.Dataset(table, label=y), 30)
    assert t.predict(x) == pytest.approx(np.clip(model.predict(table), 0, 46), abs=1e-9)
    X.save(t, tmp_path / "t.npz")
    with np.load(str(tmp_path / "t.npz"), allow_pickle=False) as z:
        assert json.loads(str(z["fill"])) == json.loads(json.dumps(X.FILL)) and (z["feat"] == t.arrays["feat"]).all()


# ---- the inputs -----------------------------------------------------------------------------------------------------
def test_no_input_uses_the_days_or_later_games(con):
    before = _inputs(con)
    con.execute("UPDATE games SET status='final', home_score=150, away_score=80 WHERE game_day=?", (DAY,))
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status, home_score, "
                "away_score) VALUES ('2026-12-12_BOS_NYK', '2026-12-12', 'BOS', 'NYK', 2027, 2, 'final', 70, 140)")
    for gid in (GAME, "2026-12-12_BOS_NYK"):
        for p in NYK + ["B1", "B2"]:
            con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                        "pts, pf, plus_minus) VALUES (?,?,?,?,?,0,1,7,50,6,-30)",
                        (gid, "x" + p, p, p, "BOS" if p[0] == "B" else "NYK"))
    con.commit()
    after = _inputs(con)
    assert before[0] == after[0] == sorted(NYK)
    assert set(before[1]) == set(X.NAMES)
    for n in X.NAMES:
        np.testing.assert_array_equal(before[1][n], after[1][n], err_msg=n)
    later = _inputs(con, "2026-12-13")          # and they do count once they are past
    assert (later[1]["last1"] == 7).all() and (later[1]["tot"] != before[1]["tot"]).all()


def test_the_inputs_by_hand(con):
    ids, x = _inputs(con)
    v = {n: dict(zip(ids, c)) for n, c in x.items()}
    assert v["last1"]["N6"] == 10 and v["last2"]["N6"] == 0
    assert v["typ"]["N6"] == 10 and v["n"]["N6"] == 3 and v["gp5"]["N6"] == pytest.approx(0.6)
    assert v["all3"]["N6"] < v["ew3"]["N6"] == pytest.approx(10)
    assert v["prev_m"]["S1"] == 34 and v["prev_n"]["S1"] == 1 and np.isnan(v["prev_m"]["N1"])
    assert v["rest"]["S1"] == v["opp_rest"]["S1"] == 5 and v["home"]["S1"] == 1 and v["game_no"]["S1"] == 5
    assert np.isnan(v["elsewhere"]["S1"]) and v["simple"]["S1"] == 36
    assert v["share2"]["S1"] > v["share2"]["N6"] and sum(v["share2"].values()) == pytest.approx(M.TEAM_MINUTES)


def test_a_missing_regular_shows_in_his_teammates_inputs(con):
    ids, whole = _inputs(con)
    left = [p for p in NYK if p != "S1"]
    ids2, x = _inputs(con, players=left, out=["S1"])
    assert ids2 == left
    assert (x["out_now"] == 36).all() and (whole["out_now"] == 0).all()
    assert x["avail_typ"][0] == whole["avail_typ"][0] - 36
    assert np.isfinite(E.load(SETTING["model"], True).predict(x)).all()


def test_the_starters_are_guessed_from_the_last_game_until_a_lineup_is_posted(con):
    rows = E.box_rows(con, "AND g.season = 2027 AND b.team = 'NYK'")
    t = E.Team(rows)
    everyone = np.zeros(len(t.ids), bool)
    guess = t.last_starts(5, everyone)
    assert guess.sum() == 5 and not guess[t.ix["N6"]]              # eight started: the five who play most
    out = everyone.copy()
    out[t.ix["S1"]] = True
    assert not t.last_starts(5, out)[t.ix["S1"]]
    ids, x = _inputs(con, starters={"N6"})
    assert dict(zip(ids, x["starts"]))["N6"] == 1 and x["starts"].sum() == 1


@pytest.mark.parametrize("morning", [False, True])
def test_the_fit_and_the_site_make_the_same_inputs(con, morning):
    inputs, keys = X.past_cases(con, 2027, morning=morning)
    day, gid = "2026-12-05", "2026-12-05_BOS_NYK"
    mine = (keys["game_id"] == gid) & (keys["team"] == "NYK")
    ids = [str(p) for p in keys["player"][mine]]
    assert "N6" in ids and (keys["minutes"][mine] > 0).all()
    starters = None if morning else set(NYK) - {"N6"}
    got_ids, got = _inputs(con, day, players=ids, starters=starters)
    assert got_ids == ids
    for n in X.NAMES:
        np.testing.assert_allclose(got[n], inputs[n][mine], err_msg=n)


# ---- the rule -------------------------------------------------------------------------------------------------------
def test_the_models_minutes_are_moved_to_what_the_prop_players_leave():
    out = E.share_out({"A": 34.0, "B": 20.0, "C": 2.0, "PROP": 30.0}, {"A": 10.0, "B": 10.0, "C": 10.0}, 62.0)
    assert set(out) == {"A", "B", "C"} and sum(out.values()) == pytest.approx(62.0)
    assert out["A"] > out["B"] > out["C"] > 0
    assert out["B"] - 20.0 > out["C"] - 2.0                        # middling minutes move most


def test_a_player_the_model_cannot_score_keeps_the_fills_number():
    out = E.share_out({"A": 30.0, "B": 20.0}, {"A": 5.0, "B": 5.0, "NEW": 12.0}, 60.0)
    assert out["NEW"] == 12.0 and out["A"] + out["B"] == pytest.approx(48.0)
    assert E.share_out({}, {"A": 5.0}, 60.0) == {"A": 5.0}


def test_nobody_passes_46_minutes_or_falls_below_0():
    assert (E.to_total(np.array([40.0, 40.0]), 240.0) == E.MOST).all()
    low = E.to_total(np.array([5.0, 1.0, 0.0]), 0.5)
    assert (low >= 0).all() and low.sum() == pytest.approx(0.5, abs=0.2)


# ---- a run ----------------------------------------------------------------------------------------------------------
def _props(con, players):
    con.execute("DELETE FROM props")
    con.executemany("INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, market, book, line, over_price, "
                    "under_price) VALUES ('2026-12-10T12:00:00Z',?,?,?,?,'pts','fanduel',?,-110,-110)",
                    [(DAY, GAME, p, p, line) for p, line in players])
    con.commit()


LINES = [("S1", 18.5), ("H1", 18.5), ("N1", 10.5), ("N2", 9.5), ("N3", 8.5)]


def test_a_team_waiting_for_its_props_gets_the_models_minutes(con):
    _props(con, LINES[:2])
    con.execute("DELETE FROM team_totals")          # no points match: minutes as the model leaves them
    con.commit()
    new, old = _of(_run(con)), _of(_run(con, early_minutes=None))
    mine = {p: new[p][7] for p in NYK if p not in ("S1", "H1")}
    for p in ("S1", "H1"):
        assert new[p][7] == old[p][7] == new[p][8]                  # what their props imply
    left = M.TEAM_MINUTES - new["S1"][7] - new["H1"][7]
    assert sum(mine.values()) == pytest.approx(left)
    model = E.Past(con, DAY).minutes(E.load(SETTING["model"], False), "NYK", "BOS", True, False, NYK, [], None,
                                     {r[0]: r[1] for r in con.execute("SELECT player_id, position FROM players")})
    assert mine == pytest.approx(E.share_out(model, mine, left))
    assert any(abs(new[p][7] - old[p][7]) > 0.5 for p in mine)
    for p in mine:                                                  # ADR 0032 still holds
        assert new[p][24] * new[p][25] == pytest.approx(new[p][7])


def test_a_team_with_five_prop_players_is_left_alone(con):
    _props(con, LINES)
    new, old = _run(con), _run(con, early_minutes=None)
    assert [r for r in new["fp_rows"] if r[4] == "NYK"] == [r for r in old["fp_rows"] if r[4] == "NYK"]
    assert [r for r in new["fp_rows"] if r[4] == "BOS"] != [r for r in old["fp_rows"] if r[4] == "BOS"]    # none has props
    _props(con, LINES[:4])
    new, old = _run(con), _run(con, early_minutes=None)
    assert [r for r in new["fp_rows"] if r[4] == "NYK"] != [r for r in old["fp_rows"] if r[4] == "NYK"]


def test_team_minutes_still_add_up_with_a_team_total(con):
    for k in (0, 2, 4):
        _props(con, LINES[:k])
        team = {r[1]: r for r in _run(con)["team_rows"]}["NYK"]
        assert team[3] == pytest.approx(M.TEAM_MINUTES, abs=0.5)


def test_the_morning_trees_are_used_until_the_lineup_is_confirmed(con, monkeypatch):
    asked, load = [], E.load
    monkeypatch.setattr(E, "load", lambda name, confirmed: asked.append(confirmed) or load(name, confirmed))
    for lineup in ("expected", "confirmed"):
        con.execute("DELETE FROM lineups")
        con.execute("INSERT INTO lineups (fetched_at, game_day, game_id, team, player_id, raw_name, starter, lineup) "
                    "VALUES ('2026-12-10T12:00:00Z',?,?,'NYK','N1','N1',1,?)", (DAY, GAME, lineup))
        con.commit()
        del asked[:]
        _run(con)
        assert asked.count(True) == (1 if lineup == "confirmed" else 0) and asked.count(False) >= 1


def test_opening_night_and_a_newcomer_keep_the_old_minutes(con):
    con.execute("INSERT INTO players (player_id, full_name, search_name, position, team, status) "
                "VALUES ('R1','Rookie','rookie','SF','NYK','Active')")
    con.execute("INSERT INTO lineups (fetched_at, game_day, game_id, team, player_id, raw_name, starter, lineup) "
                "VALUES ('2026-12-10T12:00:00Z',?,?,'NYK','R1','R1',1,'expected')", (DAY, GAME))
    con.execute("DELETE FROM team_totals")
    con.execute("DELETE FROM props")
    con.commit()
    new, old = _of(_run(con)), _of(_run(con, early_minutes=None))
    assert new["R1"][7] == pytest.approx(old["R1"][7]) and new["N1"][7] != pytest.approx(old["N1"][7])
    con.execute("UPDATE games SET season=2026 WHERE status='final'")     # nobody has played this season
    con.commit()
    assert _run(con)["fp_rows"] == _run(con, early_minutes=None)["fp_rows"]


def test_it_switches_off_and_older_runs_never_had_it(con):
    s = _settings()
    s.pop("early_minutes")
    off = _run(con, early_minutes=None)
    assert nba_project.compute_run(con, DAY, at(12), settings=s)["fp_rows"] == off["fp_rows"]
    assert _run(con, fill_fit=None)["fp_rows"] == _run(con, fill_fit=None, early_minutes=None)["fp_rows"]
    old = json.dumps(s)
    assert B._effective_settings(None, old, {})["early_minutes"] is None
    assert B._effective_settings(None, json.dumps(_settings()), {})["early_minutes"] == SETTING
    nba_db.save_settings(con, {"early_minutes": None})              # the switch
    assert nba_db.get_settings(con)["early_minutes"] is None
    assert nba_project.compute_run(con, DAY, at(12))["fp_rows"] == off["fp_rows"]


def test_the_old_minutes_stay_scored_beside_the_new_ones():
    on, off = B.VARIANTS["props_off_early"], B.VARIANTS["props_off_fill"]
    assert on["options"] == off["options"] == {"props_off": True}
    for stored in (json.dumps(_settings()), json.dumps(_settings(early_minutes=None))):
        assert B._effective_settings(None, stored, on["settings"])["early_minutes"] == SETTING
        assert B._effective_settings(None, stored, off["settings"])["early_minutes"] is None
    before_0031 = json.dumps({k: v for k, v in _settings().items() if k not in ("fill_fit", "play_chance", "early_minutes")})
    for v in (on, off):                                             # the model needs the fitted fill on every run
        got = B._effective_settings(None, before_0031, v["settings"])
        assert got["fill_fit"] and got["play_chance"]
    for v in ("fill_fit", "fill_old", "play_chance"):               # the methods from before stay what they were
        assert B.VARIANTS[v]["settings"]["early_minutes"] is None
