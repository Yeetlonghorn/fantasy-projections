"""NBA refresh schedule (#10): every 10 min in the 90 min before each tip-off plus one last refresh 5 min before it,
the normal schedule otherwise; NBA and NFL refreshes run apart; a failing NBA source is reported and the run still finishes."""
from __future__ import annotations

import datetime as dt
import pytest
from fastapi.testclient import TestClient

from fp import db

UTC = dt.timezone.utc
FIRST_TIP = dt.datetime(2026, 12, 11, 0, 0, tzinfo=UTC)  # 2026-12-10 7:00pm ET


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
    con = nba_db.connect()
    con.executemany("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?)", [
        ("2026-12-10_MIA_ORL", "2026-12-10", "2026-12-11T00:00:00Z", "MIA", "ORL", "scheduled"),
        ("2026-12-10_LAL_DEN", "2026-12-10", "2026-12-11T02:00:00Z", "LAL", "DEN", "scheduled"),
        ("2026-12-11_SAS_BOS", "2026-12-11", "2026-12-12T00:30:00Z", "SAS", "BOS", "scheduled"),
        ("2026-12-11_NYK_CHA", "2026-12-11", "2026-12-11T23:00:00Z", "NYK", "CHA", "postponed")])
    con.commit()
    con.close()


@pytest.fixture()
def client():
    from fp.api.app import app
    return TestClient(app)


def started(sport, t):
    from fp import pipeline
    pipeline.status(sport)["started"] = t.isoformat(timespec="seconds")


def nba_status(client):
    return client.get("/api/status", params={"sport": "nba"}).json()


def test_nba_refreshes_every_10_minutes_in_the_90_minutes_before_the_first_tip(client, monkeypatch):
    from fp import pipeline
    now = FIRST_TIP - dt.timedelta(minutes=60)
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nba", now - dt.timedelta(minutes=4))
    s = nba_status(client)
    assert s["refresh_minutes"] == 10
    assert s["next_refresh"] == "2026-12-10T23:06:00Z"


def test_outside_the_window_nba_follows_the_normal_schedule_until_the_window_opens(client, monkeypatch):
    from fp import pipeline
    now = FIRST_TIP - dt.timedelta(hours=4)  # 20:00 UTC; window opens 22:30
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nba", now - dt.timedelta(minutes=5))
    s = nba_status(client)
    assert (s["refresh_minutes"], s["next_refresh"], s["pre_tip"]) == (30, "2026-12-10T20:25:00Z", False)
    now = FIRST_TIP - dt.timedelta(minutes=100)  # 22:20; next normal run 22:45, but the window opens 22:30
    started("nba", now - dt.timedelta(minutes=5))
    s = nba_status(client)
    assert (s["refresh_minutes"], s["next_refresh"], s["pre_tip"]) == (30, "2026-12-10T22:30:00Z", False)


def test_later_tips_get_their_own_pre_tip_window_and_postponed_games_dont_count(client, monkeypatch):
    from fp import pipeline
    now = FIRST_TIP + dt.timedelta(minutes=10)  # 7pm game under way; the 02:00 game's window opened at 00:30
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nba", now - dt.timedelta(minutes=5))
    s = nba_status(client)
    assert (s["refresh_minutes"], s["next_refresh"], s["pre_tip"]) == (30, "2026-12-11T00:30:00Z", False)
    now = FIRST_TIP + dt.timedelta(minutes=60)  # 01:00, in the 02:00 game's window
    started("nba", now - dt.timedelta(minutes=5))
    s = nba_status(client)
    assert (s["refresh_minutes"], s["next_refresh"], s["pre_tip"]) == (10, "2026-12-11T01:05:00Z", True)
    now = dt.datetime(2026, 12, 11, 22, 30, tzinfo=UTC)  # the postponed 23:00 game would put this in a window
    started("nba", now - dt.timedelta(minutes=5))
    assert nba_status(client)["pre_tip"] is False
    now = dt.datetime(2026, 12, 11, 23, 30, tzinfo=UTC)  # 60 min before the 00:30 tip
    started("nba", now - dt.timedelta(minutes=5))
    s = nba_status(client)
    assert (s["refresh_minutes"], s["next_refresh"], s["pre_tip"]) == (10, "2026-12-11T23:35:00Z", True)


def test_one_last_refresh_runs_5_minutes_before_each_tip(client, monkeypatch):
    from fp import pipeline
    now = FIRST_TIP - dt.timedelta(minutes=8)  # 23:52; last refresh ended 23:51, the 10-min one would be after tip
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nba", now - dt.timedelta(minutes=1))
    assert nba_status(client)["next_refresh"] == "2026-12-10T23:55:00Z"
    now = FIRST_TIP - dt.timedelta(seconds=270)  # 23:55:30, the final refresh has not run yet: due now
    s = nba_status(client)
    assert s["next_refresh"] == "2026-12-10T23:55:30Z"
    now = FIRST_TIP - dt.timedelta(minutes=2)  # it ran and ended at 23:56: nothing more before tip
    started("nba", FIRST_TIP - dt.timedelta(minutes=4))
    assert nba_status(client)["next_refresh"] == "2026-12-11T00:26:00Z"  # back to the normal 30 min
    now = dt.datetime(2026, 12, 11, 1, 49, tzinfo=UTC)  # 02:00 tip: refresh ended 01:48, 10-min mark 01:58 is too late
    started("nba", now - dt.timedelta(minutes=1))
    assert nba_status(client)["next_refresh"] == "2026-12-11T01:55:00Z"


def test_the_pre_tip_schedule_runs_only_for_nba(client, monkeypatch):
    from fp import pipeline
    now = FIRST_TIP - dt.timedelta(minutes=60)
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nfl", now - dt.timedelta(minutes=4))
    s = client.get("/api/status", params={"sport": "nfl"}).json()
    assert (s["refresh_minutes"], s["next_refresh"], s["pre_tip"]) == (30, "2026-12-10T23:26:00Z", False)


def test_auto_refresh_off_means_no_schedule_for_either_sport(client, monkeypatch):
    from fp import pipeline
    monkeypatch.setenv("FP_REFRESH_MIN", "0")
    monkeypatch.setattr(pipeline, "utc_now", lambda: FIRST_TIP - dt.timedelta(minutes=60))
    for sp in ("nfl", "nba"):
        s = client.get("/api/status", params={"sport": sp}).json()
        assert (s["refresh_minutes"], s["next_refresh"]) == (0, None)


def test_the_server_schedule_starts_an_nba_refresh_only_when_due(client, monkeypatch):
    from fp import pipeline
    from fp.api import app as app_mod
    calls = []
    monkeypatch.setattr(app_mod, "_refresh", lambda odds_only=True, sport="nfl": calls.append(sport))
    now = FIRST_TIP - dt.timedelta(minutes=60)
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nba", now - dt.timedelta(minutes=9))
    assert app_mod._schedule_tick("nba") is False and calls == []
    started("nba", now - dt.timedelta(minutes=10))
    assert app_mod._schedule_tick("nba") is True and calls == ["nba"]
    started("nfl", now - dt.timedelta(minutes=10))
    assert app_mod._schedule_tick("nfl") is False and calls == ["nba"]  # NFL keeps its 30 min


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
    monkeypatch.setattr(app_mod, "_refresh", lambda odds_only=True, sport="nfl": calls.append(sport))
    with pipeline.lock("nba"):  # an NBA refresh is running: the NFL button and schedule still start
        pipeline.status("nba")["running"] = True
        assert client.post("/api/refresh", params={"sport": "nfl"}).json()["started"] is True
        assert client.post("/api/refresh", params={"sport": "nba"}).json()["started"] is False
        pipeline.status("nfl")["started"] = None
        monkeypatch.setattr(pipeline, "_last_refresh", lambda sport: None)  # never refreshed: due now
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


def test_a_slow_refresh_is_followed_by_a_full_gap_not_an_immediate_rerun(client, monkeypatch):
    from fp import pipeline
    now = FIRST_TIP - dt.timedelta(minutes=89)  # 22:31, in the window
    monkeypatch.setattr(pipeline, "utc_now", lambda: now)
    started("nba", now - dt.timedelta(minutes=13))  # 22:18 start, took 12 min
    pipeline.status("nba")["finished"] = (now - dt.timedelta(minutes=1)).isoformat(timespec="seconds")
    assert nba_status(client)["next_refresh"] == "2026-12-10T22:40:00Z"  # 10 min after it ended, not right away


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
