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
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    pipeline.run_nba(log=lambda *a: None)
    st = pipeline.status("nba")
    assert calls == ["players", ("schedule", "2026-12-10")]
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
