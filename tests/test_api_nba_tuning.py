"""NBA #14 part B: rates-only season-weight tuning on box-score history, read through
GET /api/nba/backtest/tuning over a seeded NBA database (fp.model.nba_tuning)."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from fp import db
from fp.model import nba_rates

NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture()
def nba(tmp_path, monkeypatch):
    from fp import nba_db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    db.connect().close()
    con = nba_db.connect(tmp_path / "nba.db")
    yield con
    con.close()


@pytest.fixture()
def client(nba):
    from fp.api.app import app
    return TestClient(app)


def player(con, pid, position="PG"):
    from fp.names import search_name
    con.execute("INSERT INTO players (player_id, full_name, search_name, team, position) VALUES (?,?,?,?,?)",
                (pid, "Player " + pid, search_name("Player " + pid), "AAA", position))


def game(con, day, season_type=2):
    from fp import nba_db
    gid = "%s_AAA_BBB" % day
    if con.execute("SELECT 1 FROM games WHERE game_id = ?", (gid,)).fetchone() is None:
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status, season, "
                    "season_type) VALUES (?,?,?,?,?,?,?,?)",
                    (gid, day, day + "T19:00:00Z", "AAA", "BBB", "final", nba_db.season_of(day), season_type))
    return gid


def box(con, day, pid, minutes, pts=0, reb=0, ast=0, played=1, season_type=2):
    gid = game(con, day, season_type)
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                "pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, "e" + pid, pid, "Player " + pid, "AAA", 0, played, minutes if played else None,
                 pts, reb, ast, 0, 0, 0, 0))


def tuned(con, now=NOW):
    from fp.model import nba_tuning
    con.commit()
    return nba_tuning.tune(con, now=now)


def get(client):
    r = client.get("/api/nba/backtest/tuning")
    assert r.status_code == 200, r.text
    return r.json()


def test_before_any_tuning_the_page_gets_null(client):
    assert get(client) == {"tuned_at": None}


DAY = "2026-12-05"


def seed_fidelity(con):
    for pid, pos in (("p1", "PG"), ("p2", "PG/SG"), ("p3", "SG/SF"), ("p4", "SG"), ("p5", None), ("p6", "C")):
        player(con, pid, pos)
    box(con, "2025-01-10", "p1", 30, 20, 5, 5)
    box(con, "2026-01-10", "p1", 32, 10, 8, 2)
    box(con, "2026-11-20", "p1", 28, 14, 3, 9)
    box(con, "2025-02-10", "p2", 20, 4, 4, 4)
    box(con, "2026-11-21", "p2", 25, 12, 6, 1)
    box(con, "2026-11-22", "p4", 22, 9, 2, 3)
    box(con, "2023-01-10", "p6", 30, 30, 10, 10)          # 4 seasons back: outside the window
    box(con, "2026-10-01", "p5", 10, 50, 50, 50, season_type=1)   # preseason: not counted
    box(con, "2026-11-23", "p5", 0, played=0)
    box(con, DAY, "p3", 30, 40, 9, 9)                    # on the day: must not feed its own day
    box(con, DAY, "p1", 30, 40, 9, 9)


@pytest.mark.parametrize("weights", [[1.0, 0.5, 0.25, 0.125], [1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0],
                                     [1.0, 0.75, 0.5, 0.25], [1.0, 0.5, 0.0, 0.0]])
def test_rates_used_equal_the_live_player_rates(nba, weights):
    from fp.model import nba_rates, nba_tuning
    seed_fidelity(nba)
    nba.commit()
    ids = [r[0] for r in nba.execute("SELECT player_id FROM players")]
    want = nba_rates.player_rates(nba, DAY, weights, ids)
    got = nba_tuning.rates_on(nba, DAY, weights)
    sources = set()
    for pid in ids:
        assert got[pid]["rate_source"] == want[pid]["rate_source"], pid
        sources.add(got[pid]["rate_source"])
        if want[pid]["rates"] is None:
            assert got[pid]["rates"] is None
        else:
            for s, v in want[pid]["rates"].items():
                assert got[pid]["rates"][s] == pytest.approx(v, rel=1e-9, abs=1e-12), (pid, s)
    if weights[0] == 1.0 and weights[1] == 0.5:
        assert sources == {"history", "position", "league"}


def seed_two_players(con):
    """History in 2023-24 (A rate 1.0, B rate 2.0 pts/min), then two days of 2024-25: a noisy first day, then the
    evaluated second day that matches the old history. Day 1 is skipped by this-season-only weights (no data yet),
    so it is dropped for every candidate: only day 2 (two rows) is scored."""
    player(con, "A", "PG")
    player(con, "B", "PG")
    box(con, "2024-01-10", "A", 10, 10)
    box(con, "2024-01-10", "B", 10, 20)
    box(con, "2024-12-01", "A", 10, 30)
    box(con, "2024-12-01", "B", 10, 0)
    box(con, "2024-12-02", "A", 10, 10)
    box(con, "2024-12-02", "B", 10, 20)


def cand(results, name):
    return [c for c in results["candidates"] if c["name"] == name][0]


def test_flat_weights_beat_this_season_only_by_hand_numbers(nba, client, monkeypatch):
    monkeypatch.setattr(nba_rates, "PRIOR_MINUTES", 0.0)   # hand numbers: unshrunk rates
    seed_two_players(nba)
    tuned(nba)
    res = get(client)["results"]
    assert res["rows"] == 2 and res["days"] == 1 and res["seasons"] == [2025]
    # this season only: A 30 pts/10 min -> 30 vs 10 (err 20); B 0 -> 0 vs 20 (err 20)
    assert cand(res, "decay 0.00")["dk_mae"] == pytest.approx(20.0)
    # flat: A 40 pts/20 min -> 20 (err 10); B 20/20 -> 10 (err 10); the errors cancel in bias
    flat = cand(res, "decay 1.00")
    assert flat["dk_mae"] == pytest.approx(10.0)
    assert flat["dk_bias"] == pytest.approx(0.0)
    assert flat["dk_rmse"] == pytest.approx(10.0)
    # current 0.5: A (30 + 0.5*10)/15 = 7/3 -> 23.33 (err 13.33); B 10/15 -> 6.67 (err 13.33)
    cur = cand(res, "decay 0.50")
    assert cur["current"] is True and cur["weights"] == [1.0, 0.5, 0.25, 0.125]
    assert cur["dk_mae"] == pytest.approx(40.0 / 3)
    assert res["best_mae"] == "decay 1.00"
    assert flat["paired"]["diff"] == pytest.approx(10.0 - 40.0 / 3)
    assert cur["paired"] == {"diff": 0.0, "se": 0.0}
    assert flat["sources"] == {"history": 2, "position": 0, "league": 0}
    assert get(client)["tuned_at"] == "2026-12-10T12:00:00Z"


def test_a_game_on_the_evaluated_day_does_not_change_that_days_predictions(nba, client, monkeypatch):
    monkeypatch.setattr(nba_rates, "PRIOR_MINUTES", 0.0)   # hand numbers: unshrunk rates
    seed_two_players(nba)
    player(nba, "C", "PG")
    box(nba, "2024-12-02", "C", 10, 1000)       # no history: priced from the position pool of earlier days only
    tuned(nba)
    res = get(client)["results"]
    assert res["rows"] == 3
    # flat pool before day 2: A+B 40 min, 60 pts -> 1.5 -> 15 vs 1000 (err 985)
    assert cand(res, "decay 1.00")["dk_mae"] == pytest.approx((10 + 10 + 985) / 3)
    assert cand(res, "decay 1.00")["sources"] == {"history": 2, "position": 1, "league": 0}
    # this season only: day-1 pool 30 pts / 20 min -> 15 as well
    assert cand(res, "decay 0.00")["dk_mae"] == pytest.approx((20 + 20 + 985) / 3)


def test_recent_minutes_use_this_season_only(nba, client):
    player(nba, "X", "PG")
    box(nba, "2026-01-10", "X", 40, 8)           # last season: never in recent minutes
    box(nba, "2026-11-01", "X", 10, 2)
    box(nba, "2026-11-02", "X", 20, 4)
    box(nba, "2026-11-03", "X", 30, 6)
    box(nba, "2026-11-04", "X", 25, 5)
    tuned(nba)
    res = get(client)["results"]
    by_n = {r["n"]: r for r in res["recent_n"]}
    assert sorted(by_n) == [3, 5, 7, 10, 15]
    # rows with a game this season before them: 11-02 (pred 10 vs 20), 11-03 (15 vs 30), 11-04 (20 vs 25)
    for n in (3, 5, 7, 10, 15):
        assert by_n[n]["rows"] == 3 and by_n[n]["minutes_mae"] == pytest.approx(10.0)
    assert "no-props fill uses each player's minutes in the team's last 10 games" in res["recent_label"]


def test_current_is_the_owners_saved_weights(nba, client):
    seed_two_players(nba)
    nba.commit()
    assert client.put("/api/nba/settings", json={"season_weights": [1, .75, .5, .25]}).status_code == 200
    tuned(nba)
    res = get(client)
    saved = cand(res["results"], "check 1/.75/.5/.25")
    assert saved["current"] is True and saved["paired"] == {"diff": 0.0, "se": 0.0}
    assert cand(res["results"], "decay 0.50")["current"] is False
    assert res["params"]["current"] == [1.0, 0.75, 0.5, 0.25]


def test_saved_weights_off_the_grid_are_appended_as_current(nba, client):
    seed_two_players(nba)
    nba.commit()
    client.put("/api/nba/settings", json={"season_weights": [1, .6, .3, .1]})
    tuned(nba)
    res = get(client)
    cur = cand(res["results"], "current")
    assert cur["current"] is True and cur["weights"] == [1.0, 0.6, 0.3, 0.1]
    assert [c["current"] for c in res["results"]["candidates"]].count(True) == 1
