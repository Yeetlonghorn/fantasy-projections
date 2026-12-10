"""NBA #8: minutes-first simulation, DK double/triple-double bonus, Floor/Median/Ceiling and the freeze at tip-off,
checked through the HTTP API over a seeded game day. Every run passes an explicit `now` (time-independent)."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from fp import db, nba_markets

DAY = "2026-12-10"
GAME = "2026-12-10_BOS_NYK"
GAME2 = "2026-12-10_MIA_ORL"
TIP1 = "2026-12-10T19:00:00Z"
TIP2 = "2026-12-11T00:30:00Z"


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
         ("B1", "pts", 16.5), ("M1", "pts", 18.5), ("O1", "pts", 20.5)]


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
        [("2026-12-10T12:00:00+00:00", DAY, GAME2 if p in ("M1", "O1") else GAME, p, p, None, m, "fanduel", line,
          -110, -110) for p, m, line in PROPS])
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


def _run(path, now):
    from fp import nba_db
    from fp.model import nba_project
    con = nba_db.connect(path)
    rid = nba_project.build_market_run(con, DAY, now=now)
    con.close()
    return rid


def _get(client, run_id=None):
    params = {"game_day": DAY}
    if run_id is not None:
        params["run_id"] = run_id
    r = client.get("/api/nba/projections", params=params)
    assert r.status_code == 200, r.text
    j = r.json()
    return j, {r["player_id"]: r for r in j["rows"]}, {t["team"]: t for t in j["teams"]}


def _lineup_out(path, pid="X1"):
    _edit(path, "INSERT INTO lineups (fetched_at, game_day, game_id, team, player_id, raw_name, position, starter, "
                "lineup, injury) VALUES ('2026-12-10T12:00:00+00:00', ?, ?, 'NYK', ?, ?, 'PG', 1, 'expected', 'Out')",
          (DAY, GAME, pid, pid))


COLS = ("minutes", "mean", "sd", "p10", "p50", "p90", "bonus", "status", "pts", "reb", "ast", "market_share")


def test_quantiles_ordered_and_out_rows_are_zero(client, nba):
    _seed(nba)
    _lineup_out(nba)
    _run(nba, at(12))
    _, rows, _ = _get(client)
    assert len(rows) > 10
    for r in rows.values():
        assert r["p10"] <= r["p50"] <= r["p90"] and r["p10"] <= r["mean"] <= r["p90"], r["player_id"]
    x1 = rows["X1"]
    assert x1["minutes_source"] == "out"
    assert (x1["mean"], x1["sd"], x1["p10"], x1["p50"], x1["p90"], x1["bonus"]) == (0, 0, 0, 0, 0, 0)
    assert all(rows[p]["sd"] > 0 for p in ("S1", "H1", "N1"))


def test_double_double_bonus_is_inside_the_mean(client, nba):
    _seed(nba)
    _run(nba, at(12))
    _, rows, _ = _get(client)
    h = rows["H1"]
    assert h["bonus"] > 0.5
    linear = nba_markets.dk_points({s: h[s] for s in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")})
    assert h["mean"] == pytest.approx(linear + h["bonus"], rel=1e-6)
    assert rows["N6"]["minutes_source"] == "fill" and rows["N6"]["bonus"] < 0.05


def test_identical_data_and_now_give_identical_numbers(client, nba):
    _seed(nba)
    a, b = _run(nba, at(12)), _run(nba, at(12))
    assert a != b
    _, ra, _ = _get(client, a)
    _, rb, _ = _get(client, b)
    for pid in ra:
        assert {c: ra[pid][c] for c in COLS} == {c: rb[pid][c] for c in COLS}, pid


def test_started_game_is_frozen_at_its_last_pre_tip_run(client, nba):
    _seed(nba, tip1=TIP1)
    r1 = _run(nba, at(18))
    j1, rows1, teams1 = _get(client, r1)
    _edit(nba, "UPDATE props SET line=33.5 WHERE player_id='S1' AND market='pts'")
    _edit(nba, "UPDATE props SET line=24.5 WHERE player_id='O1'")
    r2 = _run(nba, at(19, 30))
    j2, rows2, teams2 = _get(client, r2)
    for pid, a in rows1.items():
        if a["team"] in ("BOS", "NYK"):
            b = rows2[pid]
            assert {c: a[c] for c in COLS} == {c: b[c] for c in COLS}, pid
            assert b["frozen_run_id"] == r1 and b["run_id"] == r2 and a["frozen_run_id"] is None
    for t in ("BOS", "NYK"):
        keep = ("target_minutes", "minutes_sum", "market_minutes", "fill_scale", "points_scale", "implied_points",
                "flag", "out_minutes", "game_id")
        assert {k: teams1[t][k] for k in keep} == {k: teams2[t][k] for k in keep}
    assert rows2["O1"]["mean"] != rows1["O1"]["mean"] and rows2["O1"]["frozen_run_id"] is None
    assert rows2["M1"]["frozen_run_id"] is None
    assert "frozen: %s (from run %d)" % (GAME, r1) in j2["notes"]
    r3 = _run(nba, at(20))
    _, rows3, _ = _get(client, r3)
    assert rows3["S1"]["frozen_run_id"] == r1 and rows3["S1"]["mean"] == rows1["S1"]["mean"]
    assert rows3["N1"]["frozen_run_id"] == r1


def test_started_game_without_a_pre_tip_run_is_projected_live(client, nba):
    _seed(nba, tip1=TIP1)
    r1 = _run(nba, at(19, 30))
    j, rows, _ = _get(client, r1)
    assert rows["S1"]["frozen_run_id"] is None and rows["S1"]["mean"] > 0
    assert "started without a pre-tip run (projected live): %s" % GAME in j["notes"]


def test_postponed_game_with_a_past_tip_is_not_frozen(client, nba):
    _seed(nba, tip1=TIP1)
    r1 = _run(nba, at(18))
    _, rows1, _ = _get(client, r1)
    _edit(nba, "UPDATE games SET status='postponed' WHERE game_id=?", (GAME,))
    _edit(nba, "UPDATE props SET line=33.5 WHERE player_id='S1' AND market='pts'")
    r2 = _run(nba, at(19, 30))
    j, rows2, _ = _get(client, r2)
    assert rows2["S1"]["frozen_run_id"] is None and rows2["S1"]["mean"] != rows1["S1"]["mean"]
    assert "frozen" not in (j["notes"] or "") and "without a pre-tip" not in (j["notes"] or "")


def test_only_frozen_games_still_write_a_run(client, nba):
    _seed(nba, tip1=TIP1, tip2=TIP1)
    r1 = _run(nba, at(18))
    r2 = _run(nba, at(19, 30))
    assert r2 is not None and r2 > r1
    _, rows, _ = _get(client, r2)
    assert rows["S1"]["frozen_run_id"] == r1 and rows["M1"]["frozen_run_id"] == r1


def test_player_who_changed_teams_after_tip_keeps_his_frozen_row(client, nba):
    _seed(nba, tip1=TIP1)
    _edit(nba, "INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, team, market, book, line, "
               "over_price, under_price) VALUES ('2026-12-10T12:00:00+00:00', ?, ?, 'N5', 'N5', NULL, 'pts', "
               "'fanduel', 7.5, -110, -110)", (DAY, GAME))
    r1 = _run(nba, at(18))
    _, rows1, _ = _get(client, r1)
    assert rows1["N5"]["game_id"] == GAME
    _edit(nba, "UPDATE players SET team='ORL' WHERE player_id='N5'")
    r2 = _run(nba, at(19, 30))
    assert r2 is not None
    _, rows2, _ = _get(client, r2)
    assert rows2["N5"]["game_id"] == GAME and rows2["N5"]["frozen_run_id"] == r1
    assert rows2["N5"]["mean"] == rows1["N5"]["mean"]


def test_naive_now_is_treated_as_utc(client, nba):
    _seed(nba, tip1=TIP1)
    r1 = _run(nba, dt.datetime(2026, 12, 10, 18))
    r2 = _run(nba, dt.datetime(2026, 12, 10, 19, 30))
    _, rows, _ = _get(client, r2)
    assert rows["S1"]["frozen_run_id"] == r1


def test_run_of_frozen_copies_is_written_when_nothing_else_can_be_projected(client, nba):
    _seed(nba, tip1=TIP1, tip2=TIP1)
    r1 = _run(nba, at(18))
    _edit(nba, "DELETE FROM props")
    _edit(nba, "DELETE FROM box_scores")
    r2 = _run(nba, at(19, 30))
    assert r2 is not None and r2 > r1
    _, rows, _ = _get(client, r2)
    assert rows["S1"]["frozen_run_id"] == r1 and rows["M1"]["frozen_run_id"] == r1
