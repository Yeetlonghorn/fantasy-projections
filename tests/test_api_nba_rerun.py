"""NBA #14: re-run variants of the backtest (nba_backtest.score_variants / compare), checked through
GET /api/nba/backtest and GET /api/nba/backtest/compare over a seeded NBA database."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from fp import db

DAY = "2026-12-10"
GAME = "2026-12-10_BOS_NYK"
GAME2 = "2026-12-10_MIA_ORL"
TIP1 = "2026-12-10T19:00:00Z"
TIP2 = "2026-12-11T00:30:00Z"
SCORE_NOW = dt.datetime(2026, 12, 12, 12, 0, tzinfo=dt.timezone.utc)


def at(h, m=0, day=10):
    return dt.datetime(2026, 12, day, h, m, tzinfo=dt.timezone.utc)


@pytest.fixture()
def nba(tmp_path, monkeypatch):
    from fp import nba_db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    db.connect().close()
    return tmp_path / "nba.db"


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    from fp import nba_status
    monkeypatch.setattr(nba_status, "today_et", lambda: DAY)


@pytest.fixture()
def client(nba):
    from fp.api.app import app
    return TestClient(app)


# player_id, name, position, team, recent games (minutes, pts per game); reb = 0.15/min, ast = 0.1/min.
ROSTER = [
    ("S1", "Star Prop", "PG", "NYK", [(36, 27)] * 5),
    ("H1", "High Usage", "C", "NYK", [(36, 30)] * 5),
    ("N1", "Nyk Wing", "SG", "NYK", [(30, 15)] * 5),
    ("N2", "Nyk Forward", "SF", "NYK", [(28, 12)] * 5),
    ("N3", "Nyk Big", "C", "NYK", [(26, 12)] * 5),
    ("N4", "Nyk Bench", "PF", "NYK", [(22, 8)] * 5),
    ("N5", "Nyk Guard", "PG", "NYK", [(18, 6)] * 5),
    ("N6", "Nyk Deep", "SF", "NYK", [(10, 3)] * 5),
    ("X1", "Nyk Out Starter", "PG", "NYK", [(30, 14)] * 5),
    ("B1", "Bos One", "PG", "BOS", [(32, 16)] * 5),
    ("B2", "Bos Two", "SF", "BOS", [(30, 14)] * 5),
    ("B3", "Bos Three", "C", "BOS", [(28, 12)] * 5),
    ("B4", "Bos Four", "PF", "BOS", [(26, 10)] * 5),
    ("B5", "Bos Five", "SG", "BOS", [(24, 9)] * 5),
    ("M1", "Mia One", "SF", "MIA", [(32, 18)] * 5),
    ("M2", "Mia Two", "C", "MIA", [(26, 10)] * 5),
    ("O1", "Orl One", "PG", "ORL", [(34, 20)] * 5),
    ("O2", "Orl Two", "SF", "ORL", [(24, 9)] * 5),
]
PROPS = [("S1", "pts", 26.5), ("H1", "pts", 30.5), ("H1", "reb", 11.5), ("H1", "ast", 9.5),
         ("B1", "pts", 16.5), ("M1", "pts", 18.5), ("O1", "pts", 20.5), ("M2", "reb", 4.5)]


def _seed(path, tip1=None, status1="scheduled", tip2=TIP2):
    from fp import nba_db
    con = nba_db.connect(path)
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) "
                    "VALUES (?,?,?,?,?,?)",
                    [(p, n, n.lower(), pos, t, "Active") for p, n, pos, t, _ in ROSTER])
    hist_days = ["2026-12-0%d" % d for d in range(1, 6)]
    games = [(GAME, DAY, tip1, "BOS", "NYK", 2027, 2, status1), (GAME2, DAY, tip2, "MIA", "ORL", 2027, 2, "scheduled")]
    for d in hist_days:
        games += [(d + "_BOS_NYK", d, None, "BOS", "NYK", 2027, 2, "final"),
                  (d + "_MIA_ORL", d, None, "MIA", "ORL", 2027, 2, "final")]
    con.executemany("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,?,?,?,?,?,?)", games)
    box = []
    for p, n, pos, team, hist in ROSTER:
        for d, (mins, pts) in zip(hist_days, hist):
            gid = d + ("_MIA_ORL" if team in ("MIA", "ORL") else "_BOS_NYK")
            box.append((gid, "e" + p, p, n, team, mins, pts, round(0.15 * mins), round(0.1 * mins), 1, 1, 0, 2))
    con.executemany(
        "INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, pts, reb,"
        " ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,1,?,?,?,?,?,?,?,?)", box)
    con.executemany(
        "INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, team, market, book, line, over_price,"
        " under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [("2026-12-10T12:00:00+00:00", DAY, GAME2 if p in ("M1", "O1", "M2") else GAME, p, p, None, m, "fanduel",
          line, -110, -110) for p, m, line in PROPS])
    con.executemany(
        "INSERT INTO team_totals (game_id, team, book, fetched_at, line, over_price, under_price) VALUES (?,?,?,?,?,?,?)",
        [(GAME, "NYK", "fanduel", "2026-12-10T12:00:00+00:00", 115.5, -110, -110),
         (GAME, "BOS", "fanduel", "2026-12-10T12:00:00+00:00", 108.5, -110, -110)])
    con.commit()
    con.close()


def _edit(path, sql, args=()):
    from fp import nba_db
    con = nba_db.connect(path)
    con.execute(sql, args)
    con.commit()
    con.close()


def _run(path, now, day=DAY):
    from fp import nba_db
    from fp.model import nba_project
    con = nba_db.connect(path)
    rid = nba_project.build_market_run(con, day, now=now)
    con.close()
    return rid


def _lineup_out(path, pid="X1"):
    _edit(path, "INSERT INTO lineups (fetched_at, game_day, game_id, team, player_id, raw_name, position, starter, "
                "lineup, injury) VALUES ('2026-12-10T12:00:00+00:00', ?, ?, 'NYK', ?, ?, 'PG', 1, 'expected', 'Out')",
          (DAY, GAME, pid, pid))


def _finish(path, actual_pts=None):
    """Both games final with team and player box scores for the day (actual pts default 20 for everyone)."""
    from fp import nba_db
    con = nba_db.connect(path)
    con.execute("UPDATE games SET status='final' WHERE game_day=?", (DAY,))
    for gid, a, h in ((GAME, "BOS", "NYK"), (GAME2, "MIA", "ORL")):
        for t, o in ((a, h), (h, a)):
            con.execute("INSERT INTO team_box_scores (game_id, team, opp, periods, minutes, fetched_at) "
                        "VALUES (?,?,?,?,?,?)", (gid, t, o, 4, 240, "2026-12-11T06:00:00Z"))
    for p, n, pos, team, _ in ROSTER:
        if p == "X1":
            continue
        gid = GAME2 if team in ("MIA", "ORL") else GAME
        pts = (actual_pts or {}).get(p, 20)
        con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, "
                    "minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,1,?,?,?,?,?,?,?,?)",
                    (gid, "d" + p, p, n, team, 30, pts, 5, 4, 1, 1, 0, 2))
    con.commit()
    con.close()


def _score(path, variants, day=DAY):
    from fp import nba_db
    from fp.model import nba_backtest
    con = nba_db.connect(path)
    out = nba_backtest.score_variants(con, day, variants, now=SCORE_NOW)
    con.close()
    return out


def _score_live(path, day=DAY):
    from fp import nba_db
    from fp.model import nba_backtest
    con = nba_db.connect(path)
    out = nba_backtest.score_day(con, day, "live", now=SCORE_NOW)
    con.close()
    return out


def _rows(client, variant, day=DAY):
    r = client.get("/api/nba/backtest", params={"variant": variant, "game_day": day})
    assert r.status_code == 200, r.text
    return r.json(), {x["player_id"]: x for x in r.json()["rows"]}


def _compare(client):
    r = client.get("/api/nba/backtest/compare")
    assert r.status_code == 200, r.text
    return r.json()


CMP = ("proj_minutes", "proj_dk", "p10", "p50", "p90", "minutes_source", "status", "run_id", "team", "game_id")


def test_rerun_reproduces_live_exactly_with_an_earlier_source_run_and_an_out_player(client, nba):
    _seed(nba, tip1=TIP1)
    _lineup_out(nba)
    r1 = _run(nba, at(18))
    r2 = _run(nba, at(19, 30))      # game 1 has tipped: frozen in run 2, so its source run is r1
    _finish(nba)
    _score_live(nba)
    _score(nba, ["rerun"])
    live_d, live = _rows(client, "live")
    re_d, rer = _rows(client, "rerun")
    assert live["S1"]["run_id"] == r1 and live["M1"]["run_id"] == r2      # two different source runs
    assert live["X1"]["status"] == "OUT" and live["X1"]["minutes_source"] == "out"
    assert set(rer) == set(live)
    for pid, row in live.items():
        assert {c: rer[pid][c] for c in CMP} == {c: row[c] for c in CMP}, pid
    assert re_d["days"][0]["metrics"]["mismatch_vs_live"] == 0
    assert re_d["days"][0]["run_ids"] == [r1, r2]


def test_rerun_still_equals_live_after_sleeper_team_and_injury_change_after_the_run(client, nba):
    _seed(nba, tip1=TIP1)
    _lineup_out(nba)
    _run(nba, at(18))
    _run(nba, at(19, 30))
    _finish(nba)
    _score_live(nba)
    # after the run: S1 is hurt on Sleeper, N5 is traded to ORL (a team that plays that day), N3 is cut (no team)
    _edit(nba, "UPDATE players SET injury_status='Out' WHERE player_id='S1'")
    _edit(nba, "UPDATE players SET team='ORL' WHERE player_id='N5'")
    _edit(nba, "UPDATE players SET team=NULL WHERE player_id='N3'")
    _score(nba, ["rerun"])
    _, live = _rows(client, "live")
    re_d, rer = _rows(client, "rerun")
    assert live["S1"]["status"] != "OUT" and live["N5"]["team"] == "NYK"
    assert set(rer) == set(live)
    for pid, row in live.items():
        assert {c: rer[pid][c] for c in CMP} == {c: row[c] for c in CMP}, pid
    assert re_d["days"][0]["metrics"]["mismatch_vs_live"] == 0


def test_points_only_gives_a_reb_only_player_his_recent_minutes(client, nba):
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _finish(nba)
    _score_live(nba)
    _score(nba, ["rerun", "points_only"])
    _, rer = _rows(client, "rerun")
    _, po = _rows(client, "points_only")
    assert rer["M2"]["minutes_source"] in ("props", "props-thin") and rer["M2"]["proj_minutes"] != 26.0
    assert po["M2"]["minutes_source"] == "recent" and po["M2"]["proj_minutes"] == pytest.approx(26.0)
    assert po["S1"]["minutes_source"] in ("props", "props-thin")     # a points prop still implies minutes


ACT_DK = 33.75   # every box row: 20 pts, 5 reb, 4 ast, 1 fg3m, 1 stl, 0 blk, 2 tov = 20+6.25+6+0.5+2-1


def _prior_season_history(path):
    """Last season's games: S1 and H1 scored far more per minute then, so season weights change their rates."""
    from fp import nba_db
    con = nba_db.connect(path)
    for i in range(1, 9):
        d = "2025-11-%02d" % i
        gid = d + "_BOS_NYK"
        con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,?,?,?,?,?)", (gid, d, "BOS", "NYK", 2026, 2, "final"))
        for p, n, t in (("S1", "Star Prop", "NYK"), ("H1", "High Usage", "NYK"), ("B1", "Bos One", "BOS")):
            con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, "
                        "minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,1,?,?,?,?,?,?,?,?)",
                        (gid, "o" + p + d, p, n, t, 36, 45, 5, 5, 3, 1, 0, 2))
    con.commit()
    con.close()


def _setup_before(nba):
    _seed(nba, tip1=TIP1)
    _prior_season_history(nba)
    _run(nba, at(12))
    _finish(nba)
    _score_live(nba)
    _score(nba, ["rerun", "rates_before"])


def test_different_settings_change_the_numbers_and_compare_pairs_only_shared_players(client, nba):
    _setup_before(nba)
    _, rer = _rows(client, "rerun")
    _, flat = _rows(client, "rates_before")
    assert flat["S1"]["proj_dk"] != rer["S1"]["proj_dk"]
    # minutes of a fill player: S1 is at the 48-minute limit in both
    assert abs(flat["N2"]["proj_minutes"] - rer["N2"]["proj_minutes"]) > 0.001
    assert flat["B1"]["proj_dk"] != rer["B1"]["proj_dk"]
    # break the pairing by hand: N6 has no rates_before row, M2 is unresolved in that run
    _edit(nba, "DELETE FROM backtest_rows WHERE variant='rates_before' AND player_id='N6'")
    _edit(nba, "UPDATE backtest_rows SET resolved='unresolved' WHERE variant='rates_before' AND player_id='M2'")
    _, rer = _rows(client, "rerun")
    _, flat = _rows(client, "rates_before")
    # shared population: 18 rostered - X1 (OUT, 0 projected, did not play) - N6 - M2 = 15 players
    # shared population: the 18 rostered players minus N6 (no rates_before row) and M2 (unresolved) = 16. X1 is not OUT
    # here (no lineup row): projected, did not play, actual 0; everybody else scored ACT_DK.
    shared = sorted(p for p in rer if p not in ("N6", "M2"))
    assert len(shared) == 16
    act = {p: (0.0 if p == "X1" else ACT_DK) for p in shared}
    mae_rer = sum(abs(rer[p]["proj_dk"] - act[p]) for p in shared) / 16
    mae_flat = sum(abs(flat[p]["proj_dk"] - act[p]) for p in shared) / 16
    c = _compare(client)
    v = {x["variant"]: x for x in c["variants"]}["rates_before"]
    assert [x["variant"] for x in c["variants"]] == ["points_only", "rates_before", "points_fit", "props_not_locked",
                                                              "fill_fit", "fill_old", "play_chance", "ranges_before",
                                           "points_one_curve", "one_sided_before", "players_alone", "props_off",
                                           "props_off_early", "props_off_fill"]
    assert v["label"].startswith("Rates as before Dec 11, 2026")
    assert v["settings_override"] == {"season_weights": [1.0, 0.5, 0.25, 0.125]} and v["options"] == {}
    p = v["paired"]
    assert p["n"] == 16
    assert p["dk_mae_base"] == pytest.approx(mae_rer, abs=1e-3)
    assert p["dk_mae_variant"] == pytest.approx(mae_flat, abs=1e-3)
    assert p["dk_mae_diff"] == pytest.approx(mae_flat - mae_rer, abs=1e-3)
    assert v["days_scored"] == 1 and len(v["days"]) == 1
    day = v["days"][0]
    assert day["game_day"] == DAY and day["n"] == 16 and day["dk_mae_diff"] == p["dk_mae_diff"]
    assert day["mismatch_vs_live"] == 0
    assert p["days_better"] == (1 if mae_flat < mae_rer else 0)


def test_compare_is_unproven_with_one_day_and_has_no_band(client, nba):
    _setup_before(nba)
    c = _compare(client)
    assert c["proven_days"] == 10
    for v in c["variants"]:
        if v["variant"] == "rates_before":
            assert v["label_proven"] == "Not proven yet: 1 of 10 game days" and v["paired"]["diff_band"] is None
        else:
            assert v["days_scored"] == 0 and v["paired"]["n"] == 0     # not scored: nothing to compare
    assert c["reproduction"] == {"days": [{"game_day": DAY, "mismatch_vs_live": 0, "not_reproducible_games": 0}],
                                 "total_mismatch": 0}


def test_variants_include_the_rates_before_adr_0016():
    from fp.model import nba_backtest
    assert list(nba_backtest.VARIANTS) == ["live", "rerun", "points_only", "rates_before", "points_fit",
                                           "props_not_locked", "fill_fit",
                                           "fill_old", "play_chance", "ranges_before",
                                           "points_one_curve", "one_sided_before", "players_alone", "props_off",
                                           "props_off_early", "props_off_fill"]
    assert nba_backtest.VARIANTS["rates_before"]["settings"] == {"season_weights": [1.0, 0.5, 0.25, 0.125]}


def test_unknown_variant_is_a_400(client, nba):
    # needs the 400 in fp/api/app.py (lead's change)
    r = client.get("/api/nba/backtest", params={"variant": "nope"})
    assert r.status_code == 400


def test_a_game_whose_props_were_refetched_after_the_run_is_not_reproducible(client, nba):
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _edit(nba, "UPDATE props SET fetched_at='2026-12-10T12:30:00+00:00' WHERE game_id=? AND player_id='S1'", (GAME,))
    _finish(nba)
    _score_live(nba)
    _score(nba, ["rerun", "rates_before"])
    live_d, live = _rows(client, "live")
    re_d, rer = _rows(client, "rerun")
    assert "S1" in live and "S1" not in rer and "B1" not in rer        # the whole game is left out
    assert "M1" in rer                                                 # the other game is not touched
    assert re_d["days"][0]["metrics"]["not_reproducible_games"] == 1
    assert re_d["days"][0]["games_scored"] == 1 and live_d["days"][0]["games_scored"] == 2
    assert re_d["days"][0]["metrics"]["mismatch_vs_live"] == 0         # live rows of the left-out game do not count
    assert _compare(client)["reproduction"]["days"][0]["not_reproducible_games"] == 1


def test_a_box_score_stored_after_the_run_makes_every_game_of_that_run_not_reproducible(client, nba):
    _seed(nba, tip1=TIP1)
    _edit(nba, "INSERT INTO team_box_scores (game_id, team, opp, periods, minutes, fetched_at) "
               "VALUES ('2026-12-05_BOS_NYK','BOS','NYK',4,240,'2026-12-10T13:00:00Z')")
    _run(nba, at(12))
    _finish(nba)
    _score_live(nba)
    _score(nba, ["rerun"])
    d, rer = _rows(client, "rerun")
    assert rer == {} or all(r["run_id"] is None for r in rer.values())
    assert _rows(client, "live")[0]["days_scored"] == 1


def test_daily_diff_band_needs_five_days_and_days_better_counts(client, nba):
    from fp import nba_db
    con = nba_db.connect(nba)
    diffs = [1.0, 2.0, 3.0, 2.0, 2.0]    # variant MAE minus rerun MAE per day; mean 2, sd sqrt(0.5)
    for i, diff in enumerate(diffs):
        d = "2026-11-%02d" % (i + 1)
        for variant, err in (("rerun", 10.0), ("points_only", 10.0 + diff)):
            con.execute("INSERT INTO backtest_days (game_day, variant, scored_at, settings, run_ids, games_scored, "
                        "games_skipped, games_pending, metrics) VALUES (?,?,?,?,?,?,?,?,?)",
                        (d, variant, "2026-12-10T00:00:00Z", None, "1", 1, 0, 0, json.dumps({"mismatch_vs_live": 0})))
            con.execute("INSERT INTO backtest_rows (game_day, variant, player_id, game_id, run_id, team, proj_minutes,"
                        " proj_dk, p10, p50, p90, act_minutes, act_dk, played, resolved) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (d, variant, "P", "g", 1, "AAA", 30.0, 30.0 + err, 0, 30, 100, 30.0, 30.0, 1, "id"))
    con.commit()
    con.close()
    v = {x["variant"]: x for x in _compare(client)["variants"]}["points_only"]
    p = v["paired"]
    assert v["days_scored"] == 5 and v["label_proven"] == "Not proven yet: 5 of 10 game days"
    assert p["dk_mae_base"] == 10.0 and p["dk_mae_variant"] == 12.0 and p["dk_mae_diff"] == 2.0
    assert p["days_better"] == 0
    # t(0.975, 4) = 2.776445; sd = sqrt(0.5) = 0.707107; half = 2.776445 * 0.707107 / sqrt(5) = 0.878
    assert p["diff_band"] == [pytest.approx(1.122, abs=1e-3), pytest.approx(2.878, abs=1e-3)]


def test_rerun_recent_runs_missing_days_once(nba):
    from fp import nba_db
    from fp.model import nba_backtest
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _finish(nba)
    _score_live(nba)
    con = nba_db.connect(nba)
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == [DAY]
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == []
    con.execute("UPDATE backtest_days SET games_pending=1 WHERE variant='live'")
    con.commit()
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == [DAY]
    con.close()


def _fake_live_day(con, day, games_scored=0):
    con.execute("INSERT INTO backtest_days (game_day, variant, scored_at, settings, run_ids, games_scored, "
                "games_skipped, games_pending, metrics) VALUES (?,?,?,?,?,?,?,?,?)",
                (day, "live", "2026-12-10T00:00:00Z", None, "", games_scored, 0, 0, "{}"))


def test_rerun_recent_does_at_most_max_days_most_recent_first_and_only_inside_the_window(nba):
    from fp import nba_db
    from fp.model import nba_backtest
    con = nba_db.connect(nba)
    for d in ("2026-06-01", "2026-12-09", "2026-12-10", "2026-12-11"):
        _fake_live_day(con, d)
    con.commit()
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == ["2026-12-11", "2026-12-10"]
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == ["2026-12-09"]
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == []     # 2026-06-01 is outside the window
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW, max_days=5) == []
    con.close()


def test_a_day_where_every_game_is_not_reproducible_is_stored_once_and_not_counted(client, nba):
    from fp import nba_db
    from fp.model import nba_backtest
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _edit(nba, "UPDATE props SET fetched_at='2026-12-10T12:30:00+00:00'")
    _finish(nba)
    _score_live(nba)
    con = nba_db.connect(nba)
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == [DAY]
    assert nba_backtest.rerun_recent(con, "2026-12-12", now=SCORE_NOW) == []
    con.close()
    d = client.get("/api/nba/backtest", params={"variant": "rerun"}).json()
    assert d["days_scored"] == 0 and d["label"] == "Not proven yet: 0 of 10 game days"
    c = _compare(client)
    assert all(v["days_scored"] == 0 for v in c["variants"])
    assert c["reproduction"]["days"] == [{"game_day": DAY, "mismatch_vs_live": 0, "not_reproducible_games": 2}]


def test_variants_use_the_base_dk_that_live_kept(client, nba):
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _edit(nba, "INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, roster_positions, "
               "salary, team, game_id, dk_avg_pts, fetched_at) VALUES (1,1,'S1','Star Prop','PG','PG/UTIL',9000,"
               "'NYK',?,41.5,'2026-12-10T13:00:00Z')", (GAME,))
    _finish(nba)
    _score_live(nba)
    _edit(nba, "DELETE FROM dk_salaries")      # DK's page is gone later: only live's kept value is left
    _score(nba, ["rerun", "rates_before"])
    for v in ("live", "rerun", "rates_before"):
        assert _rows(client, v)[1]["S1"]["base_dk"] == 41.5, v


def test_a_run_before_the_points_fit_reruns_with_the_old_points_scaling():
    # ADR 0019: stored settings without points_fit re-run as the site showed them; the variant turns the fit on.
    import json
    from fp.model import nba_backtest
    old = json.dumps({"recent_games": 5})
    assert nba_backtest._effective_settings(None, old, {})["points_fit"] is False
    assert nba_backtest._effective_settings(None, old, nba_backtest.VARIANTS["points_fit"]["settings"])["points_fit"]
    new = json.dumps({"recent_games": 5, "points_fit": True})
    assert nba_backtest._effective_settings(None, new, {})["points_fit"] is True


def test_a_run_before_adr_0031_reruns_with_the_fill_it_had():
    from fp import nba_db
    from fp.model import nba_backtest as B
    old = json.dumps({"recent_games": 5, "points_fit": True, "starter_minutes": 27.0})
    assert B._effective_settings(None, old, {})["fill_fit"] is None
    assert B._effective_settings(None, old, B.VARIANTS["fill_fit"]["settings"])["fill_fit"] \
        == nba_db.DEFAULT_SETTINGS["fill_fit"]
    new = json.dumps({"points_fit": True, "fill_fit": {"power": 1.0}})
    assert B._effective_settings(None, new, {})["fill_fit"] == {"power": 1.0}
    assert B._effective_settings(None, new, B.VARIANTS["fill_old"]["settings"])["fill_fit"] is None


def test_rerun_ignores_a_player_who_joined_a_playing_team_after_the_source_run(client, nba):
    # A player traded since the source run showed up on both his teams and broke the scoring.
    from fp.model import nba_project
    _setup_before(nba)
    con = sqlite3.connect(nba)
    con.row_factory = sqlite3.Row
    rid = con.execute("SELECT MAX(run_id) FROM projection_runs WHERE game_day=?", (DAY,)).fetchone()[0]
    from fp.model.nba_backtest import _snapshot
    snap = _snapshot(con, rid)
    gone = "N1"
    del snap[gone]   # the source run did not project him; the players table has him on NYK today
    res = nba_project.compute_run(con, DAY, snapshot=snap, freeze=False)
    con.close()
    assert gone not in {r[0] for r in res["fp_rows"]} and res["fp_rows"]


def test_a_run_before_the_player_ranges_reruns_with_the_old_ranges():
    from fp import nba_db
    from fp.model import nba_backtest
    old = json.dumps({"recent_games": 5, "points_fit": True})
    assert nba_backtest._effective_settings(None, old, {})["ranges"] is None
    new = json.dumps(nba_db.DEFAULT_SETTINGS)
    assert nba_backtest._effective_settings(None, new, {})["ranges"] == nba_db.DEFAULT_RANGES
    assert nba_backtest._effective_settings(None, new, nba_backtest.VARIANTS["ranges_before"]["settings"])["ranges"] is None


def test_ranges_before_is_compared_only_on_days_run_with_the_new_ranges(client, nba):
    from fp import nba_db
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _finish(nba)
    _score_live(nba)
    _score(nba, ["rerun", "ranges_before"])
    v = {x["variant"]: x for x in _compare(client)["variants"]}["ranges_before"]
    assert v["days_scored"] == 1
    # the same day as an older run (no ranges in its settings): both re-runs are the same, so it is no evidence
    con = nba_db.connect(nba)
    s = json.loads(con.execute("SELECT settings FROM projection_runs").fetchone()[0])
    s.pop("ranges")
    con.execute("UPDATE projection_runs SET settings=?", (json.dumps(s),))
    con.commit()
    con.close()
    _score(nba, ["rerun", "ranges_before"])
    assert _rows(client, "rerun")[1]["S1"]["p90"] == _rows(client, "ranges_before")[1]["S1"]["p90"]
    v = {x["variant"]: x for x in _compare(client)["variants"]}["ranges_before"]
    assert v["days_scored"] == 0 and v["paired"]["n"] == 0


def _over_only_day(nba):
    """Two runs of one day: BOS-NYK's source run from before ADR 0039 (4.5%, no setting stored), MIA-ORL's with 8%."""
    from fp import nba_db
    _seed(nba, tip1=TIP1)
    _edit(nba, "UPDATE props SET under_price=NULL")
    _edit(nba, "INSERT INTO settings (key, value) VALUES ('one_sided_hold', '0.045')")
    first = _run(nba, at(12))
    _edit(nba, "DELETE FROM settings")
    con = nba_db.connect(nba)
    s = json.loads(con.execute("SELECT settings FROM projection_runs WHERE run_id=?", (first,)).fetchone()[0])
    del s["one_sided_hold"]
    con.execute("UPDATE projection_runs SET settings=? WHERE run_id=?", (json.dumps(s), first))
    con.commit()
    con.close()
    _run(nba, at(20))
    _finish(nba)
    _score_live(nba)


def test_runs_of_one_day_with_different_cuts_each_rerun_with_their_own(client, nba):
    _over_only_day(nba)
    out = _score(nba, ["rerun", "one_sided_before"])
    assert out["rerun"]["mismatch_vs_live"] == 0
    rer, before = _rows(client, "rerun")[1], _rows(client, "one_sided_before")[1]
    assert before["S1"]["proj_dk"] == rer["S1"]["proj_dk"]          # his run had 4.5% already
    assert before["O1"]["proj_dk"] > rer["O1"]["proj_dk"] + 0.1     # 8% takes more off an over than 4.5%
