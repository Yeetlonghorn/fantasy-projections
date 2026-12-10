"""NBA shell (#2): the HTTP API over an NBA database that lives apart from the NFL one (ADR 0014)."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from fp import db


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
