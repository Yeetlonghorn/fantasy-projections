"""The short NBA refresh 15, 10 and 5 minutes before a tip-off: only injuries, odds, lineups and projections."""
from __future__ import annotations

import datetime as dt

import pytest

from fp import db, nba_db, pipeline
from fp.api import app as app_mod

TIP = dt.datetime(2026, 12, 23, 0, 0, tzinfo=dt.timezone.utc)
MIN = dt.timedelta(minutes=1)
SHORT = ["players", "odds", "lineups", "projections"]
FULL = ["players", "schedule", "box scores", "backtest", "salaries", "odds", "lineups", "projections", "re-runs",
        "tuning", "minutes weights"]


@pytest.fixture(autouse=True)
def ran(tmp_path, monkeypatch):
    """The steps that ran, in order; nothing touches the network."""
    from fp.dfs import ownership_job
    from fp.ingest import nba_draftkings, nba_espn, nba_lineups, nba_rotowire, nba_sleeper
    from fp.model import nba_backtest, nba_project
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    monkeypatch.setenv("FP_REFRESH_MIN", "30")
    monkeypatch.setitem(pipeline._started_at, "nba", None)
    monkeypatch.setitem(pipeline._full_started_at, "nba", None)
    monkeypatch.setattr(pipeline, "_nba_failed", [])
    for k, v in (("running", False), ("last_ok", None), ("last_error", None), ("dk_blocked", None)):
        monkeypatch.setitem(pipeline.status("nba"), k, v)
    out = []

    def fake(mod, name, step, result=0):
        monkeypatch.setattr(mod, name, lambda *a, **k: (out.append(step), result)[1])
    fake(nba_sleeper, "fetch_players", "players")
    fake(nba_espn, "fetch_schedule", "schedule")
    fake(pipeline, "_nba_box_scores", "box scores")
    fake(nba_backtest, "score_recent", "backtest")
    for mod in (nba_draftkings, nba_rotowire, nba_lineups):
        monkeypatch.setattr(mod, "download", lambda *a, **k: None)
    fake(nba_draftkings, "save", "salaries")
    fake(nba_rotowire, "save", "odds", {})
    fake(nba_lineups, "save", "lineups")
    fake(nba_project, "build_market_run", "projections", 7)
    fake(nba_backtest, "rerun_recent", "re-runs")
    fake(pipeline, "_nba_tuning", "tuning")
    fake(pipeline, "_nba_minutes_weights", "minutes weights")
    fake(ownership_job, "start", "ownership")
    con = nba_db.connect()
    con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) "
                "VALUES ('g', '2026-12-22', '2026-12-23T00:00:00Z', 'NYK', 'BOS', 'scheduled')")
    con.commit()
    con.close()
    return out


def tick(monkeypatch, ran, at):
    """One server tick; the steps it ran (None = nothing was due)."""
    monkeypatch.setattr(pipeline, "utc_now", lambda: at)
    ran.clear()
    return list(ran) if app_mod._schedule_tick("nba") else None


@pytest.mark.parametrize("before", [15, 10, 5])
def test_15_10_and_5_minutes_before_a_tip_run_the_short_refresh(monkeypatch, ran, before):
    pipeline.note_refresh_start("nba", TIP - 60 * MIN, full=True)
    pipeline.note_refresh_start("nba", TIP - (before + 1) * MIN)
    assert tick(monkeypatch, ran, TIP - before * MIN) == SHORT + ["ownership"]


def test_an_hourly_refresh_is_full(monkeypatch, ran):
    pipeline.note_refresh_start("nba", TIP - 121 * MIN, full=True)
    assert tick(monkeypatch, ran, TIP - 120 * MIN) == FULL + ["ownership"]


def test_an_hourly_and_a_before_tip_refresh_at_the_same_time_run_the_short_one(monkeypatch, ran):
    con = nba_db.connect()
    con.execute("UPDATE games SET tip_utc = '2026-12-23T00:15:00Z'")  # its 15 minute refresh is on the hour
    con.commit()
    con.close()
    pipeline.note_refresh_start("nba", TIP - 60 * MIN, full=True)
    assert tick(monkeypatch, ran, TIP) == SHORT + ["ownership"]


def test_a_full_refresh_runs_when_the_last_full_one_is_over_2_hours_old_or_unknown(monkeypatch, ran):
    assert tick(monkeypatch, ran, TIP - 15 * MIN) == FULL + ["ownership"]  # just started: none known
    pipeline.note_refresh_start("nba", TIP - 131 * MIN, full=True)
    pipeline.note_refresh_start("nba", TIP - 15 * MIN)  # a short one does not count as full
    assert tick(monkeypatch, ran, TIP - 10 * MIN) == FULL + ["ownership"]
    pipeline.note_refresh_start("nba", TIP - 125 * MIN, full=True)
    pipeline.note_refresh_start("nba", TIP - 10 * MIN)
    assert tick(monkeypatch, ran, TIP - 5 * MIN) == SHORT + ["ownership"]  # exactly 2 hours


def test_the_refresh_button_is_always_full(ran):
    from fp.api.app import _refresh
    _refresh(sport="nba")
    assert ran == FULL + ["ownership"]


def test_a_short_refresh_never_asks_draftkings(monkeypatch, ran):
    from fp.ingest import nba_draftkings
    asked = []
    monkeypatch.setattr(nba_draftkings, "download", lambda *a, **k: asked.append(a))
    pipeline.run_nba(short=True, log=lambda *a: None)
    assert (ran, asked) == (SHORT, [])
    pipeline.run_nba(log=lambda *a: None)
    assert len(asked) == 1


def test_a_short_refresh_keeps_a_draftkings_block_and_skipped_failures_in_the_status(monkeypatch, ran):
    from fp.ingest import nba_draftkings, nba_rotowire

    def blocked(*a, **k):
        raise nba_draftkings.DraftKingsBlocked("DraftKings blocked us")

    def broken(*a, **k):
        raise ValueError("changed")
    ok = nba_draftkings.download, pipeline._nba_box_scores
    monkeypatch.setattr(nba_draftkings, "download", blocked)
    monkeypatch.setattr(pipeline, "_nba_box_scores", broken)
    st = pipeline.status("nba")
    pipeline.run_nba(log=lambda *a: None)
    full_error = st["last_error"]
    assert "DraftKings blocked us" in full_error and "espn nba box scores" in full_error
    for _ in range(2):
        st["last_ok"] = None
        pipeline.run_nba(short=True, log=lambda *a: None)
        assert (st["dk_blocked"], st["last_error"], st["progress"]) == ("DraftKings blocked us", full_error, 100)
        assert st["last_ok"]
    # its own failure is reported too, and cleared once the step works again
    odds = nba_rotowire.download
    monkeypatch.setattr(nba_rotowire, "download", broken)
    st["last_ok"] = None
    pipeline.run_nba(short=True, log=lambda *a: None)
    assert "rotowire nba odds" in st["last_error"] and st["last_ok"] is None
    monkeypatch.setattr(nba_rotowire, "download", odds)
    pipeline.run_nba(short=True, log=lambda *a: None)
    assert st["last_error"] == full_error
    # the next full refresh checks them again
    monkeypatch.setattr(nba_draftkings, "download", ok[0])
    monkeypatch.setattr(pipeline, "_nba_box_scores", ok[1])
    pipeline.run_nba(log=lambda *a: None)
    assert (st["dk_blocked"], st["last_error"]) == (None, None)
