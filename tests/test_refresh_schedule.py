"""The Owner's refresh schedule (2026-12-22), with a controlled clock in US Central time.
NFL: once a day at 6:00 AM; on a game day every hour from 6:00 AM, then every 30 min from 90 min before the first kickoff, plus
5 min before every kickoff.
NBA: game days only, every hour from noon (from 6:00 AM when the first tip is before 3:00 PM), plus 15, 10 and 5 min before every tip-off."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from zoneinfo import ZoneInfo

from fp import db, nba_db, pipeline

CT = ZoneInfo("America/Chicago")
MIN = dt.timedelta(minutes=1)


def ct(text):
    """'2026-12-13 12:00' in US Central -> an aware time."""
    return dt.datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=CT)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    monkeypatch.setenv("FP_REFRESH_MIN", "30")
    for sp in pipeline.SPORTS:
        monkeypatch.setitem(pipeline._started_at, sp, None)
        monkeypatch.setitem(pipeline.status(sp), "running", False)
    db.connect().close()
    nba_db.connect().close()


def nfl_games(*kickoffs, status="scheduled"):
    con = db.connect()
    n = con.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    for i, k in enumerate(kickoffs, n):
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (f"g{i}", 2026, 14, ct(k).astimezone(dt.timezone.utc).isoformat(timespec="seconds"), "A", "B", status))
    con.commit()
    con.close()


def nba_games(day, *tips, status="scheduled"):
    con = nba_db.connect()
    n = con.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    for i, t in enumerate(tips, n):
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?)",
                    (f"g{i}", day, ct(t).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "A", "B", status))
    con.commit()
    con.close()


def refreshed(sport, text):
    pipeline.note_refresh_start(sport, ct(text))


def nxt(sport, now):
    v = pipeline.refresh_schedule(sport, ct(now), CT)["next_refresh"]
    return v and dt.datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(CT).strftime("%Y-%m-%d %H:%M")


def play(sport, start, end, takes=1):
    """Run the server's clock minute by minute; the local times refreshes started, each taking `takes` minutes."""
    now, stop, busy_until, out = ct(start).astimezone(dt.timezone.utc), ct(end), None, []
    while now < stop:
        if (busy_until is None or now >= busy_until) and pipeline.refresh_due(sport, now, CT):
            pipeline.note_refresh_start(sport, now)
            busy_until = now + takes * MIN
            out.append(now.astimezone(CT).strftime("%H:%M"))
        now += MIN
    return out


HOURS = ["%02d:00" % h for h in range(24)]


# ------------------------------------------------------------------ NFL
def test_nfl_day_without_a_game_refreshes_once_at_6_am():
    nfl_games("2026-12-13 12:00")
    refreshed("nfl", "2026-12-08 06:00")
    assert play("nfl", "2026-12-09 00:00", "2026-12-10 00:00") == ["06:00"]


def test_nfl_sunday_is_hourly_then_every_30_minutes_from_90_before_the_first_kickoff():
    nfl_games("2026-12-13 12:00", "2026-12-13 12:00", "2026-12-13 15:25", "2026-12-13 19:20")
    refreshed("nfl", "2026-12-12 12:00")
    assert play("nfl", "2026-12-13 00:00", "2026-12-14 00:00") == HOURS[6:11] + [
        "10:30", "11:00", "11:30", "11:55", "12:00", "12:30", "13:00", "13:30", "14:00", "14:30", "15:00", "15:20",
        "15:30", "16:00", "16:30", "17:00", "17:30", "18:00", "18:30", "19:00", "19:15"]


def test_nfl_sunday_with_a_london_game_starts_the_30_minutes_before_it():
    nfl_games("2026-10-11 08:30", "2026-10-11 12:00")
    refreshed("nfl", "2026-10-10 12:00")
    assert play("nfl", "2026-10-11 00:00", "2026-10-12 00:00") == HOURS[6:7] + [
        "07:00", "07:30", "08:00", "08:25", "08:30", "09:00", "09:30", "10:00", "10:30", "11:00", "11:30", "11:55",
        "12:00"]


def test_nfl_thursday_with_one_game_stops_at_its_kickoff():
    nfl_games("2026-12-10 19:15")
    refreshed("nfl", "2026-12-09 12:00")
    assert play("nfl", "2026-12-10 00:00", "2026-12-11 00:00") == HOURS[6:18] + ["17:45", "18:15", "18:45", "19:10", "19:15"]


@pytest.mark.parametrize("day", ["2026-11-01", "2027-03-14"])  # 1:00 comes twice / 2:00 does not exist
def test_times_stay_right_on_the_days_the_clocks_change(day):
    nfl_games(day + " 12:00")
    pipeline.note_refresh_start("nfl", ct(day + " 00:00") - 12 * 60 * MIN)
    assert play("nfl", day + " 00:00", day + " 23:59") == [
        "06:00", "07:00", "08:00", "09:00", "10:00", "10:30", "11:00", "11:30", "11:55", "12:00"]


def test_nfl_catches_up_at_once_only_after_a_whole_day_without_a_refresh():
    refreshed("nfl", "2026-12-08 04:00")
    assert nxt("nfl", "2026-12-09 04:00") == "2026-12-09 06:00"  # yesterday's was missed: not caught up
    assert nxt("nfl", "2026-12-10 04:00") == "2026-12-10 04:00"  # all of the 9th was missed: due now
    refreshed("nfl", "2026-12-10 04:00")
    assert nxt("nfl", "2026-12-10 04:01") == "2026-12-10 06:00"


def test_a_postponed_nfl_game_makes_no_game_day():
    nfl_games("2026-12-13 12:00", status="postponed")
    refreshed("nfl", "2026-12-12 12:00")
    assert play("nfl", "2026-12-13 00:00", "2026-12-14 00:00") == ["06:00"]


# ------------------------------------------------------------------ NBA
def test_nba_day_is_hourly_from_noon_plus_15_10_5_before_every_tip():
    nba_games("2026-12-22", "2026-12-22 18:00", "2026-12-22 19:00", "2026-12-22 21:30")
    refreshed("nba", "2026-12-21 21:00")
    assert play("nba", "2026-12-22 00:00", "2026-12-23 00:00") == [
        "12:00", "13:00", "14:00", "15:00", "16:00", "17:00", "17:45", "17:50", "17:55", "18:00",
        "18:45", "18:50", "18:55", "19:00", "20:00", "21:00", "21:15", "21:20", "21:25"]


def test_nba_day_without_a_game_has_no_refresh_and_shows_the_next_game_day():
    nba_games("2026-12-23", "2026-12-23 18:00")
    nba_games("2026-12-25", "2026-12-25 11:00", "2026-12-25 13:30")
    refreshed("nba", "2026-12-23 18:00")
    assert play("nba", "2026-12-24 00:00", "2026-12-25 00:00") == []
    assert nxt("nba", "2026-12-24 09:00") == "2026-12-25 06:00"
    # Christmas: the 11:00 game makes it an early day, hourly from 6:00 AM
    assert play("nba", "2026-12-25 00:00", "2026-12-26 00:00") == [
        "06:00", "07:00", "08:00", "09:00", "10:00", "10:45", "10:50", "10:55", "11:00", "12:00", "13:00",
        "13:15", "13:20", "13:25"]


@pytest.mark.parametrize("tip, first", [("14:59", "06:00"), ("15:00", "12:00")])
def test_nba_early_day_is_a_first_tip_before_3_pm(tip, first):
    nba_games("2026-12-26", "2026-12-26 21:00", "2026-12-26 " + tip)
    refreshed("nba", "2026-12-25 21:00")
    assert play("nba", "2026-12-26 00:00", "2026-12-27 00:00")[0] == first


def test_a_postponed_early_nba_game_does_not_make_an_early_day():
    nba_games("2026-12-26", "2026-12-26 11:00", status="postponed")
    nba_games("2026-12-26", "2026-12-26 18:00")
    refreshed("nba", "2026-12-25 21:00")
    assert play("nba", "2026-12-26 00:00", "2026-12-27 00:00")[0] == "12:00"


def test_nba_noon_tip():
    nba_games("2026-12-26", "2026-12-26 12:00")
    refreshed("nba", "2026-12-25 21:00")
    assert play("nba", "2026-12-26 00:00", "2026-12-27 00:00")== HOURS[6:12] + ["11:45", "11:50", "11:55", "12:00"]


def test_nba_tip_after_local_midnight_belongs_to_its_game_day():
    nba_games("2026-12-22", "2026-12-22 21:00", "2026-12-23 00:30")
    nba_games("2026-12-24", "2026-12-24 18:00")
    refreshed("nba", "2026-12-22 21:00")
    assert play("nba", "2026-12-22 21:01", "2026-12-23 23:59") == ["22:00", "23:00", "00:00", "00:15", "00:20", "00:25"]


def test_nba_tips_close_together_share_marks_at_the_same_minute():
    nba_games("2026-12-22", "2026-12-22 18:00", "2026-12-22 18:00", "2026-12-22 18:05", "2026-12-22 18:10")
    refreshed("nba", "2026-12-22 17:00")
    assert play("nba", "2026-12-22 17:01", "2026-12-23 00:00") == ["17:45", "17:50", "17:55", "18:00", "18:05"]


def test_a_postponed_nba_game_does_not_count():
    nba_games("2026-12-22", "2026-12-22 18:00", status="postponed")
    nba_games("2026-12-23", "2026-12-23 18:00")
    refreshed("nba", "2026-12-21 18:00")
    assert play("nba", "2026-12-22 00:00", "2026-12-23 00:00") == []


def test_nba_with_no_stored_game_ahead_looks_for_new_ones_once_a_day_at_noon():
    nba_games("2026-12-20", "2026-12-20 18:00")
    refreshed("nba", "2026-12-20 18:00")
    assert play("nba", "2026-12-22 00:00", "2026-12-24 00:00") == ["12:00", "12:00"]
    assert nxt("nba", "2026-12-24 08:00") == "2026-12-24 12:00"


# ------------------------------------------------------------------ missed, slow, manual, failed, off
def test_a_pc_turned_on_late_does_one_catch_up_refresh():
    nba_games("2026-12-22", "2026-12-22 18:00", "2026-12-22 19:30")
    refreshed("nba", "2026-12-21 18:00")
    assert play("nba", "2026-12-22 15:20", "2026-12-22 17:40") == ["15:20", "16:00", "17:00"]


def test_marks_before_a_tip_are_not_caught_up_once_it_started():
    nba_games("2026-12-22", "2026-12-22 18:30", "2026-12-22 19:30")
    refreshed("nba", "2026-12-22 18:00")
    assert nxt("nba", "2026-12-22 18:29") == "2026-12-22 18:25"  # still worth it: due now
    assert nxt("nba", "2026-12-22 18:31") == "2026-12-22 19:00"
    nfl_games("2026-12-13 12:10", "2026-12-13 15:25")
    refreshed("nfl", "2026-12-13 11:45")
    assert nxt("nfl", "2026-12-13 12:09") == "2026-12-13 12:05"
    refreshed("nfl", "2026-12-13 12:02")
    assert nxt("nfl", "2026-12-13 12:11") == "2026-12-13 12:10"  # the 30-minute one, not the missed 12:05


def test_nothing_is_caught_up_after_the_last_game_started():
    nba_games("2026-12-22", "2026-12-22 18:00")
    nba_games("2026-12-23", "2026-12-23 18:00")
    nfl_games("2026-12-13 12:00")
    refreshed("nba", "2026-12-21 18:00")
    refreshed("nfl", "2026-12-12 12:00")
    assert nxt("nba", "2026-12-22 20:00") == "2026-12-23 12:00"
    nba_games("2026-12-21", "2026-12-21 18:10")
    refreshed("nba", "2026-12-20 18:00")
    assert nxt("nba", "2026-12-21 18:09") == "2026-12-21 18:05"
    assert nxt("nba", "2026-12-21 18:11") == "2026-12-22 12:00"
    assert nxt("nfl", "2026-12-13 15:00") == "2026-12-14 06:00"


def test_a_slow_refresh_across_marks_is_followed_by_one_catch_up():
    nba_games("2026-12-22", "2026-12-22 18:00", "2026-12-22 21:30")
    refreshed("nba", "2026-12-22 17:00")
    assert play("nba", "2026-12-22 17:44", "2026-12-22 18:45", takes=12) == ["17:45", "17:57", "18:09"]


def test_a_manual_refresh_counts_only_for_marks_before_it():
    nba_games("2026-12-22", "2026-12-22 18:00")
    refreshed("nba", "2026-12-22 13:59")
    assert nxt("nba", "2026-12-22 14:00") == "2026-12-22 14:00"
    refreshed("nba", "2026-12-22 14:01")
    assert nxt("nba", "2026-12-22 14:02") == "2026-12-22 15:00"


def test_after_a_restart_the_newest_saved_run_counts():
    nba_games("2026-12-22", "2026-12-22 18:00")
    con = nba_db.connect()
    con.execute("INSERT INTO projection_runs (game_day, created_at) VALUES ('2026-12-22', '2026-12-22T20:01:00Z')")  # 14:01
    con.commit()
    con.close()
    assert nxt("nba", "2026-12-22 14:30") == "2026-12-22 15:00"


@pytest.fixture()
def client():
    from fp.api.app import app
    return TestClient(app)


@pytest.mark.parametrize("sport", ["nfl", "nba"])
def test_a_failed_refresh_waits_for_the_next_mark(sport, monkeypatch):
    from fp.api import app as app_mod
    nfl_games("2026-12-22 18:00")
    nba_games("2026-12-22", "2026-12-22 18:00")
    refreshed(sport, "2026-12-22 17:00")
    calls = []

    def broken(sport="nfl", **k):
        calls.append(sport)
        raise RuntimeError("database is locked")
    monkeypatch.setattr(app_mod, "_refresh", broken)
    monkeypatch.setattr(pipeline, "utc_now", lambda: ct("2026-12-22 17:55"))
    with pytest.raises(RuntimeError):
        app_mod._schedule_tick(sport)
    assert app_mod._schedule_tick(sport) is False and calls == [sport]


def test_a_refresh_that_fails_inside_the_pipeline_still_counts_as_started(monkeypatch):
    monkeypatch.setattr(pipeline, "utc_now", lambda: ct("2026-12-22 12:00"))

    def broken():
        raise OSError("no internet")
    monkeypatch.setattr(pipeline, "current_week", broken)
    refreshed("nfl", "2026-12-21 12:00")
    assert pipeline.refresh_due("nfl", tz=CT) is True
    assert pipeline.run(log=lambda *a: None) is None
    assert pipeline.refresh_due("nfl", tz=CT) is False


def test_auto_refresh_off_plans_nothing(client, monkeypatch):
    monkeypatch.setenv("FP_REFRESH_MIN", "0")
    nba_games("2026-12-22", "2026-12-22 18:00")
    monkeypatch.setattr(pipeline, "utc_now", lambda: ct("2026-12-22 17:45"))
    for sp in pipeline.SPORTS:
        assert client.get("/api/status", params={"sport": sp}).json()["next_refresh"] is None
        assert pipeline.refresh_due(sp) is False


def test_status_gives_the_next_refresh(client, monkeypatch):
    nba_games("2026-12-22", "2026-12-22 18:00")
    refreshed("nba", "2026-12-22 17:46")
    monkeypatch.setattr(pipeline, "utc_now", lambda: ct("2026-12-22 17:47"))
    s = client.get("/api/status", params={"sport": "nba"}).json()
    assert s["next_refresh"] == "2026-12-22T23:50:00Z"  # 17:50 US Central


def test_a_running_refresh_is_never_due(monkeypatch):
    nba_games("2026-12-22", "2026-12-22 18:00")
    monkeypatch.setitem(pipeline.status("nba"), "running", True)
    assert pipeline.refresh_due("nba", ct("2026-12-22 17:50"), CT) is False


def test_without_a_time_zone_the_computers_own_clock_is_used():
    """tz None (the server) must give 6:00 AM on this computer, summer and winter."""
    for day in (dt.date(2026, 7, 1), dt.date(2026, 12, 23)):
        (mark, _), = pipeline.refresh_marks("nfl", {}, day)
        local = mark.astimezone()
        assert (local.date(), local.hour, local.minute) == (day, 6, 0)


def test_espn_postponed_and_canceled_nfl_games_are_not_final():
    from fp.ingest import espn

    def event(name, state):
        return {"id": "1", "date": "2026-12-13T18:00Z", "status": {"type": {"name": name, "state": state}},
                "competitions": [{"competitors": [{"homeAway": "home", "score": "0", "team": {"abbreviation": "BUF"}},
                                                  {"homeAway": "away", "score": "0", "team": {"abbreviation": "NYJ"}}]}]}
    rows = [espn.parse_events({"events": [event(*a)]}, 2026, 14)[0] for a in (
        ("STATUS_POSTPONED", "post"), ("STATUS_CANCELED", "post"), ("STATUS_FINAL", "post"), ("STATUS_SCHEDULED", "pre"))]
    assert [r[7:] for r in rows] == [("postponed", None, None), ("canceled", None, None), ("final", 0, 0),
                                     ("scheduled", None, None)]


def test_a_postponed_nfl_game_is_still_not_projected():
    from fp.model.team import week_games
    con = db.connect()
    for gid, away, home, status in (("a", "NYJ", "BUF", "postponed"), ("b", "GB", "CHI", "scheduled")):
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status) "
                    "VALUES (?,2026,14,'2026-12-13T18:00:00+00:00',?,?,?)", (gid, away, home, status))
    assert list(week_games(con, 2026, 14)) == ["2026_14_GB_CHI"]
    con.close()
