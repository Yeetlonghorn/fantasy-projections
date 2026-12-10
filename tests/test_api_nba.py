"""NBA shell (#2): the HTTP API over an NBA database that lives apart from the NFL one (ADR 0014)."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from fp import db


@pytest.fixture(autouse=True)
def no_nba_network(monkeypatch):
    """NBA refreshes in these tests never reach Sleeper or ESPN (tests that care patch their own fakes)."""
    from fp.ingest import nba_espn, nba_sleeper
    monkeypatch.setattr(nba_sleeper, "fetch_players", lambda con: 0)
    monkeypatch.setattr(nba_espn, "fetch_schedule", lambda con, center, back=2, ahead=6: 0)
    monkeypatch.setattr(nba_espn, "fetch_box_scores", lambda con, since, pace=0.5: 0, raising=False)
    monkeypatch.setattr(nba_espn, "match_espn_players", lambda con: 0, raising=False)
    from fp import pipeline
    monkeypatch.setitem(pipeline.status("nba"), "last_ok", None)  # no stale state from an earlier test
    monkeypatch.setitem(pipeline.status("nba"), "last_error", None)


@pytest.fixture()
def dbs(tmp_path, monkeypatch):
    from fp import nba_db
    nfl, nba = tmp_path / "fp.db", tmp_path / "nba.db"
    monkeypatch.setattr(db, "DB_PATH", nfl)
    monkeypatch.setattr(nba_db, "DB_PATH", nba)
    db.connect().close()
    return nfl, nba


@pytest.fixture()
def client(dbs):
    from fp.api.app import app
    return TestClient(app)


def _tables(path):
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def test_empty_nba_has_no_game_days_and_gets_its_own_database(client, dbs):
    nfl, nba = dbs
    nfl_tables = _tables(nfl)
    assert not nba.exists()
    r = client.get("/api/nba/game_days")
    assert r.status_code == 200 and r.json() == []
    assert nba.exists()
    assert "game_day" in {c[1] for c in sqlite3.connect(nba).execute("PRAGMA table_info(projection_runs)")}
    assert _tables(nfl) == nfl_tables  # NFL database untouched


def _seed(nba):
    from fp import nba_db
    con = nba_db.connect(nba)
    con.executemany("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team) VALUES (?,?,?,?,?)", [
        ("2026-12-09_BOS_NYK", "2026-12-09", "2026-12-10T00:30:00Z", "BOS", "NYK"),
        ("2026-12-10_LAL_DEN", "2026-12-10", "2026-12-11T02:00:00Z", "LAL", "DEN"),
        ("2026-12-10_MIA_ORL", "2026-12-10", "2026-12-11T00:00:00Z", "MIA", "ORL"),
    ])
    con.execute("INSERT INTO projection_runs (game_day, created_at) VALUES ('2026-12-09', '2026-12-09T20:00:00+00:00')")
    con.commit()
    con.close()


def test_game_days_newest_first_with_game_counts_and_runs(client, dbs):
    _seed(dbs[1])
    days = client.get("/api/nba/game_days").json()
    assert [(d["game_day"], d["games"]) for d in days] == [("2026-12-10", 2), ("2026-12-09", 1)]
    assert days[0]["run_id"] is None and days[1]["run_id"] == 1


def test_nba_projections_empty_until_a_run_exists(client, dbs):
    _seed(dbs[1])
    j = client.get("/api/nba/projections", params={"game_day": "2026-12-10"}).json()
    assert j == {"game_day": "2026-12-10", "run_id": None, "rows": []}
    assert client.get("/api/nba/projections", params={"game_day": "12/10/2026"}).status_code == 400


def _wait_done(client, sport):
    import time
    for _ in range(100):
        s = client.get("/api/status", params={"sport": sport}).json()
        if not s["running"] and s["last_ok"]:
            return s
        time.sleep(0.05)
    raise AssertionError(f"{sport} refresh never finished")


def test_status_is_per_sport(client):
    from fp import pipeline
    nfl = client.get("/api/status").json()
    nba = client.get("/api/status", params={"sport": "nba"}).json()
    assert nfl["sport"] == "nfl" and nba["sport"] == "nba"
    assert nfl["version"] == nba["version"] == pipeline.VERSION
    assert "game_day" in nba and "week" in nfl
    assert client.get("/api/status", params={"sport": "nhl"}).status_code == 400
    assert client.post("/api/refresh", params={"sport": "nhl"}).status_code == 400


def test_nba_refresh_runs_while_nfl_refresh_is_busy(client, monkeypatch):
    from fp import pipeline
    nfl_lock = pipeline.lock("nfl")
    assert nfl_lock.acquire(blocking=False)
    monkeypatch.setitem(pipeline.status("nfl"), "running", True)
    try:
        assert client.post("/api/refresh").json()["started"] is False
        assert client.post("/api/refresh", params={"sport": "nba"}).json()["started"] is True
        nba = _wait_done(client, "nba")
        assert nba["last_error"] is None and nba["game_day"]
        assert client.get("/api/status").json()["running"] is True  # NFL status untouched
    finally:
        nfl_lock.release()


def test_page_version_matches_api_version():
    import re
    from pathlib import Path
    from fp import pipeline
    js = (Path(__file__).parent.parent / "web" / "refresh.js").read_text()
    assert int(re.search(r"PAGE_VERSION\s*=\s*(\d+)", js).group(1)) == pipeline.VERSION


def test_default_game_day_is_the_next_with_a_game_not_final(client, dbs):
    _seed(dbs[1])
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("UPDATE games SET status='final' WHERE game_day='2026-12-09'")
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, status) "
                "VALUES ('2027-04-11_BOS_MIA', '2027-04-11', 'BOS', 'MIA', 'scheduled')")
    con.commit()
    con.close()
    days = client.get("/api/nba/game_days").json()
    assert [d["game_day"] for d in days if d["default"]] == ["2026-12-10"]


def test_projections_reject_a_run_from_another_game_day(client, dbs):
    _seed(dbs[1])  # run 1 is for 2026-12-09
    assert client.get("/api/nba/projections", params={"game_day": "2026-12-10", "run_id": 1}).status_code == 404
    assert client.get("/api/nba/projections", params={"game_day": "2026-12-09", "run_id": 1}).json()["run_id"] == 1


def test_concurrent_first_requests_on_a_new_nba_database(tmp_path, monkeypatch):
    # The first page load and the NBA refresh thread both open the brand-new nba.db at once.
    import threading
    from fp import nba_db
    from fp.api.app import app
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    c = TestClient(app)
    for trial in range(15):
        monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / f"nba{trial}.db")
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(c.get("/api/status", params={"sport": "nba"}).status_code))
              for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert codes == [200] * 8, codes


# --------------------------------------------------------------------------- #3 game days
def _games(nba, rows):
    from fp import nba_db
    con = nba_db.connect(nba)
    con.executemany("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status, away_score, home_score) "
                    "VALUES (?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_games_for_a_day_in_tip_order_with_status_and_scores(client, dbs):
    _games(dbs[1], [
        ("2026-12-10_HOU_LAC", "2026-12-10", "2026-12-11T03:30:00Z", "HOU", "LAC", "scheduled", None, None),
        ("2026-12-10_NYK_CHA", "2026-12-10", "2026-12-11T00:00:00Z", "NYK", "CHA", "final", 101, 99),
        ("2026-12-08_BOS_ATL", "2026-12-08", "2026-12-09T00:00:00Z", "BOS", "ATL", "final", 111, 97),
    ])
    j = client.get("/api/nba/games", params={"game_day": "2026-12-10"}).json()
    assert j["game_day"] == "2026-12-10"
    assert [(g["away_team"], g["home_team"], g["tip_utc"], g["status"]) for g in j["games"]] == [
        ("NYK", "CHA", "2026-12-11T00:00:00Z", "final"), ("HOU", "LAC", "2026-12-11T03:30:00Z", "scheduled")]
    assert (j["games"][0]["away_score"], j["games"][0]["home_score"]) == (101, 99)
    assert client.get("/api/nba/games", params={"game_day": "2026-12-09"}).json()["games"] == []
    assert client.get("/api/nba/games", params={"game_day": "Dec 10"}).status_code == 400


def test_late_west_coast_game_keeps_the_default_on_its_game_day(client, dbs):
    # After midnight ET the 10:30pm ET game is still live: the default stays on 2026-12-10.
    _games(dbs[1], [
        ("2026-12-10_NYK_CHA", "2026-12-10", "2026-12-11T00:00:00Z", "NYK", "CHA", "final", 101, 99),
        ("2026-12-10_HOU_LAC", "2026-12-10", "2026-12-11T03:30:00Z", "HOU", "LAC", "in_progress", 80, 77),
        ("2026-12-11_SAS_BOS", "2026-12-11", "2026-12-12T01:00:00Z", "SAS", "BOS", "scheduled", None, None),
    ])
    days = client.get("/api/nba/game_days").json()
    assert [d["game_day"] for d in days if d["default"]] == ["2026-12-10"]
    _games(dbs[1], [])
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("UPDATE games SET status='final' WHERE game_id='2026-12-10_HOU_LAC'")
    con.commit()
    con.close()
    days = client.get("/api/nba/game_days").json()
    assert [d["game_day"] for d in days if d["default"]] == ["2026-12-11"]


def test_postponed_games_do_not_hold_the_default(client, dbs):
    _games(dbs[1], [
        ("2026-12-10_NYK_CHA", "2026-12-10", "2026-12-11T00:00:00Z", "NYK", "CHA", "final", 101, 99),
        ("2026-12-10_HOU_LAC", "2026-12-10", "2026-12-11T03:30:00Z", "HOU", "LAC", "postponed", None, None),
        ("2026-12-11_SAS_BOS", "2026-12-11", "2026-12-12T01:00:00Z", "SAS", "BOS", "scheduled", None, None),
    ])
    days = client.get("/api/nba/game_days").json()
    assert [d["game_day"] for d in days if d["default"]] == ["2026-12-11"]


def test_nba_refresh_ingests_players_and_schedule_and_picks_the_default_day(dbs, monkeypatch):
    from fp import nba_db, pipeline
    from fp.ingest import nba_espn, nba_sleeper
    calls = []
    monkeypatch.setattr(nba_sleeper, "fetch_players", lambda con: calls.append("players") or 0)

    def schedule(con, center, back=2, ahead=6):
        calls.append(("schedule", center))
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES "
                    "('2026-12-11_SAS_BOS', '2026-12-11', '2026-12-12T01:00:00Z', 'SAS', 'BOS', 'scheduled')")
        con.commit()
        return 1
    monkeypatch.setattr(nba_espn, "fetch_schedule", schedule)
    monkeypatch.setattr(nba_espn, "fetch_box_scores", lambda con, since, pace=0.5: calls.append(("box", since)) or 0,
                        raising=False)
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    pipeline.run_nba(log=lambda *a: None)
    st = pipeline.status("nba")
    assert calls == ["players", ("schedule", "2026-12-10"), ("box", "2026-11-26")]
    assert st["last_error"] is None and st["game_day"] == "2026-12-11"
    con = nba_db.connect()
    try:
        assert nba_db.default_game_day(con) == "2026-12-11"
    finally:
        con.close()


def test_nba_last_updated_survives_a_restart_without_projection_runs(client, dbs):
    # The NBA pipeline loads players/schedule but no projection run yet; after a restart the page
    # should still show when NBA data was last loaded, not "never".
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("INSERT INTO players (player_id, full_name, search_name, team, updated_at) "
                "VALUES ('2091', 'Cameron Johnson', 'cameron johnson', 'DEN', '2026-12-10T08:20:00+00:00')")
    con.commit()
    con.close()
    assert client.get("/api/status", params={"sport": "nba"}).json()["last_ok"] == "2026-12-10T08:20:00+00:00"


# --------------------------------------------------------------------------- #5 box-score history, rates, settings
_STAT_COLS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")


def _history(nba):
    """Seeded history (game day 2026-12-10, season 2027; weights default [1, .5, .25, .125]):
    A (NYK, PG) 2027: 30 min/15 pts, 20 min/5 pts, a DNP; 2026: 40 min/20 pts; 2023: 40 min/40 pts (outside window);
    a preseason game and a same-day game (both ignored). C (BOS, C) 2027: 25 min/10 pts/12 reb.
    B (NYK, PG) is a rookie with no box scores. D (MIA) is not playing. One unmatched ESPN row (player_id NULL)."""
    from fp import nba_db
    con = nba_db.connect(nba)
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) VALUES (?,?,?,?,?,?)", [
        ("A", "Alpha Guard", "alpha guard", "PG/SG", "NYK", "Active"),
        ("B", "Beta Rookie", "beta rookie", "PG", "NYK", "Active"),
        ("C", "Gamma Center", "gamma center", "C", "BOS", "Questionable"),
        ("D", "Delta Wing", "delta wing", "SF", "MIA", "Active"),
    ])
    games = [  # game_id, game_day, season, season_type, status
        ("2023-01-01_NYK_MIA", "2023-01-01", 2023, 2, "final"),
        ("2026-03-01_NYK_MIA", "2026-03-01", 2026, 2, "final"),
        ("2026-10-10_NYK_MIA", "2026-10-10", 2027, 1, "final"),
        ("2026-11-20_NYK_MIA", "2026-11-20", 2027, 2, "final"),
        ("2026-12-01_NYK_BOS", "2026-12-01", 2027, 2, "final"),
        ("2026-12-05_NYK_MIA", "2026-12-05", 2027, 2, "final"),
        ("2026-12-10_BOS_NYK", "2026-12-10", 2027, 2, "final"),
    ]
    con.executemany("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,?,?,?,?,?)",
                    [(g, d, g.split("_")[1], g.split("_")[2], s, t, st) for g, d, s, t, st in games])
    box = [  # game_id, espn id, player_id, team, played, minutes, pts, reb
        ("2023-01-01_NYK_MIA", "1", "A", "NYK", 1, 40, 40, 0),
        ("2026-03-01_NYK_MIA", "1", "A", "NYK", 1, 40, 20, 4),
        ("2026-10-10_NYK_MIA", "1", "A", "NYK", 1, 30, 30, 0),
        ("2026-11-20_NYK_MIA", "1", "A", "NYK", 1, 30, 15, 3),
        ("2026-12-01_NYK_BOS", "1", "A", "NYK", 1, 20, 5, 1),
        ("2026-12-01_NYK_BOS", "3", "C", "BOS", 1, 25, 10, 12),
        ("2026-12-01_NYK_BOS", "9", None, "BOS", 1, 30, 30, 30),
        ("2026-12-05_NYK_MIA", "1", "A", "NYK", 0, None, None, None),
        ("2026-12-10_BOS_NYK", "1", "A", "NYK", 1, 48, 48, 0),
    ]
    con.executemany(
        "INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, pts, reb, "
        "ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,?,?,?,?,?,?,?,?,?)",
        [(g, e, p, "x", t, pl, m, pts, reb) + ((0, 0, 0, 0, 0) if pl else (None,) * 5) for g, e, p, t, pl, m, pts, reb in box])
    con.commit()
    con.close()


def _rows(client, day="2026-12-10"):
    j = client.get("/api/nba/players", params={"game_day": day})
    assert j.status_code == 200, j.text
    return j.json(), {r["player_id"]: r for r in j.json()["rows"]}


def test_players_for_a_game_day_have_team_opp_and_recent_minutes(client, dbs):
    _history(dbs[1])
    j, by = _rows(client)
    assert j["game_day"] == "2026-12-10" and j["season"] == 2027
    assert set(by) == {"A", "B", "C"}  # D's team is not playing
    a, b, c = by["A"], by["B"], by["C"]
    assert (a["team"], a["opp"], a["game_id"]) == ("NYK", "BOS", "2026-12-10_BOS_NYK")
    assert (c["team"], c["opp"], c["injury_status"]) == ("BOS", "NYK", "Questionable")
    # Recent minutes: last 5 games played before the game day, any season (DNP, preseason, same-day excluded).
    assert a["minutes"] == pytest.approx((40 + 40 + 30 + 20) / 4) and a["minutes_games"] == 4
    assert b["minutes"] is None and b["minutes_games"] == 0
    assert [r["player_id"] for r in j["rows"]] == ["A", "C", "B"]  # recent minutes desc, none last
    assert client.get("/api/nba/players", params={"game_day": "Dec 10"}).status_code == 400


def test_rates_mix_seasons_by_weight_and_rookies_get_position_average(client, dbs):
    _history(dbs[1])
    _, by = _rows(client)
    a = by["A"]
    assert a["rate_source"] == "history"
    # (1*(15+5) + .5*20) / (1*(30+20) + .5*40); the 2023 season is outside the 4-season window.
    assert a["rates"]["pts"] == pytest.approx(30 / 70)
    assert a["rates"]["reb"] == pytest.approx((1 * 4 + .5 * 4) / 70)
    assert set(a["rates"]) == set(_STAT_COLS)
    assert a["history_minutes"] == 90
    assert by["C"]["rates"]["reb"] == pytest.approx(12 / 25)
    # Rookie PG: pooled rate of PGs with history (only A here).
    assert by["B"]["rate_source"] == "position"
    assert by["B"]["rates"]["pts"] == pytest.approx(30 / 70)
    assert by["B"]["history_minutes"] == 0


def test_season_weights_and_recent_games_are_settings(client, dbs):
    _history(dbs[1])
    s = client.get("/api/nba/settings").json()
    assert s == {"season_weights": [1.0, 0.5, 0.25, 0.125], "recent_games": 5}
    r = client.put("/api/nba/settings", json={"season_weights": [1, 0, 0, 0], "recent_games": 2})
    assert r.status_code == 200 and r.json() == {"season_weights": [1.0, 0.0, 0.0, 0.0], "recent_games": 2}
    _, by = _rows(client)
    assert by["A"]["rates"]["pts"] == pytest.approx(20 / 50)
    assert by["A"]["minutes"] == pytest.approx((30 + 20) / 2) and by["A"]["minutes_games"] == 2
    # Partial update keeps the other setting; bad values are refused.
    assert client.put("/api/nba/settings", json={"recent_games": 3}).json()["season_weights"] == [1.0, 0.0, 0.0, 0.0]
    for bad in ({"season_weights": [0, 0]}, {"season_weights": [1, -1]}, {"season_weights": []},
                {"season_weights": [1] * 7}, {"recent_games": 0}, {"recent_games": 83}):
        assert client.put("/api/nba/settings", json=bad).status_code in (400, 422), bad
    assert client.get("/api/nba/settings").json()["recent_games"] == 3


def test_players_before_any_history_have_no_rates(client, dbs):
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("INSERT INTO players (player_id, full_name, search_name, position, team) VALUES ('B','Beta','beta','PG','NYK')")
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, status) "
                "VALUES ('2026-12-10_BOS_NYK','2026-12-10','BOS','NYK','scheduled')")
    con.commit()
    con.close()
    _, by = _rows(client)
    assert by["B"]["rates"] is None and by["B"]["rate_source"] is None and by["B"]["minutes"] is None


def test_game_days_list_only_the_current_season(client, dbs):
    # The 3-season backfill fills games with history; the picker shows the default game day's season only.
    _history(dbs[1])
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                "VALUES ('2026-12-11_SAS_BOS','2026-12-11','SAS','BOS',2027,2,'scheduled')")
    con.commit()
    con.close()
    days = [d["game_day"] for d in client.get("/api/nba/game_days").json()]
    assert "2026-12-11" in days and "2026-11-20" in days
    assert "2026-03-01" not in days and "2023-01-01" not in days


def test_an_old_unsettled_backfilled_game_does_not_pull_the_default_back(client, dbs):
    # A 2024 game ESPN left 'suspended' (or a stale in_progress) must not make 2024 the default game day.
    _games(dbs[1], [
        ("2024-02-01_NYK_CHA", "2024-02-01", "2024-02-02T00:00:00Z", "NYK", "CHA", "suspended", 50, 48),
        ("2026-12-09_HOU_LAC", "2026-12-09", "2026-12-10T03:30:00Z", "HOU", "LAC", "final", 101, 99),
        ("2026-12-10_SAS_BOS", "2026-12-10", "2026-12-11T01:00:00Z", "SAS", "BOS", "scheduled", None, None),
    ])
    days = client.get("/api/nba/game_days").json()
    assert [d["game_day"] for d in days if d["default"]] == ["2026-12-10"]
