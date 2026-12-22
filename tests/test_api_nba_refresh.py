"""NBA refreshes (#10): NBA and NFL refreshes run apart; a failing NBA source is reported and the run still finishes.
The times are tested in test_refresh_schedule.py."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fp import db


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    from fp import nba_db, pipeline
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    db.connect().close()
    monkeypatch.setenv("FP_REFRESH_MIN", "30")
    for sp in pipeline.SPORTS:
        for k, v in (("started", None), ("finished", None), ("last_ok", None), ("last_error", None), ("running", False)):
            monkeypatch.setitem(pipeline.status(sp), k, v)
        monkeypatch.setitem(pipeline._started_at, sp, None)
    monkeypatch.setitem(pipeline._full_started_at, "nba", None)
    monkeypatch.setattr(pipeline, "_nba_failed", [])


@pytest.fixture()
def client():
    from fp.api.app import app
    return TestClient(app)


def nba_status(client):
    return client.get("/api/status", params={"sport": "nba"}).json()


def _no_nba_network(monkeypatch, build=lambda con, game_day: 7):
    from fp.ingest import nba_draftkings, nba_espn, nba_lineups, nba_rotowire, nba_sleeper
    from fp.model import nba_project
    monkeypatch.setattr(nba_sleeper, "fetch_players", lambda con: 0)
    monkeypatch.setattr(nba_espn, "fetch_schedule", lambda con, center, back=2, ahead=6: 0)
    monkeypatch.setattr(nba_espn, "fetch_box_scores", lambda con, since, pace=0.5: 0)
    monkeypatch.setattr(nba_espn, "match_espn_players", lambda con: 0)
    monkeypatch.setattr(nba_draftkings, "download", lambda game_day, locked, pace=1.0: None)
    monkeypatch.setattr(nba_draftkings, "save", lambda con, got, game_day, now: {"slates": 0})
    monkeypatch.setattr(nba_rotowire, "download", lambda asked: None)
    monkeypatch.setattr(nba_rotowire, "save", lambda con, got, game_day=None, now=None: {})
    monkeypatch.setattr(nba_lineups, "download", lambda: "")
    monkeypatch.setattr(nba_lineups, "save", lambda con, html, asked=None, now=None: {})
    monkeypatch.setattr(nba_project, "build_market_run", build)


def test_nba_and_nfl_refreshes_never_wait_on_each_other(client, monkeypatch):
    from fp import pipeline
    from fp.api import app as app_mod
    _no_nba_network(monkeypatch)
    with pipeline.lock("nfl"):  # an NFL refresh is running: NBA still runs to the end
        pipeline.status("nfl")["running"] = True
        assert pipeline.run_nba(log=lambda *a: None) == 7
        assert pipeline.status("nba")["running"] is False and pipeline.status("nba")["last_ok"]
        assert client.get("/api/status", params={"sport": "nba"}).json()["running"] is False
    pipeline.status("nfl")["running"] = False
    calls = []
    monkeypatch.setattr(app_mod, "_refresh", lambda odds_only=True, sport="nfl", **k: calls.append(sport))
    with pipeline.lock("nba"):  # an NBA refresh is running: the NFL button and schedule still start
        pipeline.status("nba")["running"] = True
        assert client.post("/api/refresh", params={"sport": "nfl"}).json()["started"] is True
        assert client.post("/api/refresh", params={"sport": "nba"}).json()["started"] is False
        # the NFL never refreshed: due now
        assert app_mod._schedule_tick("nfl") is True
        assert app_mod._schedule_tick("nba") is False  # already running
    pipeline.status("nba")["running"] = False


def test_one_failing_nba_source_is_reported_and_the_run_still_finishes(client, monkeypatch):
    from fp import pipeline
    from fp.ingest import nba_lineups
    _no_nba_network(monkeypatch)

    def broken():
        raise ValueError("lineups page changed")
    monkeypatch.setattr(nba_lineups, "download", broken)
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    assert pipeline.run_nba(log=lambda *a: None) == 7
    s = nba_status(client)
    assert s["running"] is False and s["progress"] == 100 and s["last_run_id"] == 7
    assert "rotowire nba lineups" in s["last_error"]
    assert s["last_ok"]  # the run finished with new projections: it counts as an update


def test_last_updated_moves_only_when_the_market_odds_came_in(client, monkeypatch):
    from fp import pipeline
    from fp.ingest import nba_rotowire
    _no_nba_network(monkeypatch)

    def blocked(asked):
        raise RuntimeError("RotoWire blocked automated access (HTTP 403)")
    monkeypatch.setattr(nba_rotowire, "download", blocked)
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    assert pipeline.run_nba(log=lambda *a: None) == 7  # old props still project
    s = nba_status(client)
    assert "rotowire nba odds" in s["last_error"] and s["last_ok"] is None


def test_nfl_auto_refresh_loads_history_on_an_empty_database(monkeypatch):
    from fp import pipeline
    from fp.api import app as app_mod
    calls = []
    monkeypatch.setattr(pipeline, "run", lambda season=None, week=None, odds_only=False, **k: calls.append(odds_only))
    app_mod._refresh()
    assert calls == [False]  # no nflverse history yet: a full refresh, not odds only
