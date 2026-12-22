"""A refresh downloads from different sites at the same time, one request at a time per site, and stores exactly what
the one-after-another order stored. All HTTP is faked at requests.get; the clock is fixed so timestamps compare equal."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys
import threading
import time
import types
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import pytest
import requests

from fp import db, nba_db, pipeline
from fp.ingest import (draftkings, espn, nba_draftkings, nba_espn, nba_lineups, nba_rotowire, nba_sleeper, nflverse,
                       rotowire, sleeper)
from fp.ingest.sites import ONE_REQUEST
from fp.model import nba_backtest, nba_implied_weights, nba_project, nba_tuning, project  # noqa: F401 (clock patches all)

FIX = Path(__file__).parent / "fixtures"
UTC = dt.timezone.utc
NFL_NOW = dt.datetime(2026, 12, 6, 15, 0, tzinfo=UTC)   # Sunday 10am ET, week 13, before kickoff
NBA_NOW = dt.datetime(2026, 12, 10, 20, 0, tzinfo=UTC)  # 3pm ET, before every tip
HOSTS = {"www.draftkings.com": "draftkings", "site.api.espn.com": "espn", "www.rotowire.com": "rotowire",
         "api.sleeper.app": "sleeper", "github.com": "nflverse", "raw.githubusercontent.com": "nflverse"}
_real_sleep = time.sleep

DK_NFL_LOBBY = {"DraftGroups": [
    {"DraftGroupId": g, "ContestTypeId": 21, "StartDateEst": "2026-12-06T13:00:00", "DraftGroupTag": "Featured",
     "ContestStartTimeSuffix": s, "GameCount": 1} for g, s in ((1, None), (2, " (Primetime)"))]}
DK_NFL_CSV = ("Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame,Status\n"
              "QB,Jared Goff (11),Jared Goff,11,QB,6000,DET@ATL 12/06/2026 01:00PM ET,DET,18.5,\n"
              "WR,Drake London (12),Drake London,12,WR/FLEX,7000,DET@ATL 12/06/2026 01:00PM ET,ATL,15.2,\n")
NFL_PLAYERS = {i: {"player_id": i, "full_name": n, "position": p, "fantasy_positions": [p], "team": t,
                   "status": "Active", "injury_status": inj}
               for i, n, p, t, inj in (("1", "Jared Goff", "QB", "DET", None), ("2", "Drake London", "WR", "ATL", "Questionable"))}
NBA_PLAYERS = {"9001": {"player_id": "9001", "full_name": "Shai Gilgeous-Alexander", "position": "PG",  # has props
                        "fantasy_positions": ["PG"], "team": "OKC", "status": "ACT"}}
NFL_SCOREBOARD = {"events": [{"id": "77", "date": "2026-12-06T18:00Z", "status": {"type": {"state": "pre"}}, "competitions": [
    {"competitors": [{"homeAway": "away", "team": {"abbreviation": "DET"}},
                     {"homeAway": "home", "team": {"abbreviation": "ATL"}}]}]}]}


class Resp:
    def __init__(self, body, code=200):
        self.content = body if isinstance(body, bytes) else body.encode("utf-8")
        self.status_code = code

    @property
    def text(self):
        return self.content.decode("utf-8-sig")

    def json(self):
        return json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("HTTP %d" % self.status_code, response=self)


class Web:
    """The fake internet. calls = [(site, url, params)]; busiest = most requests one site had open at once."""

    def __init__(self):
        self.calls, self.open, self.busiest = [], Counter(), Counter()
        self.lock = threading.Lock()
        self.broken = lambda site, url, params: None   # -> a status code to answer with instead
        self.arrive = lambda site, url: None           # called while the request is open

    def urls(self, site):
        return [(u, tuple(sorted((p or {}).items()))) for s, u, p in self.calls if s == site]

    def get(self, url, params=None, headers=None, timeout=None, **kw):
        assert timeout == 30 and headers["User-Agent"] == "Mozilla/5.0"
        site = HOSTS[urlparse(url).netloc]
        assert site == "nflverse" or ONE_REQUEST[site].locked(), url + " was requested outside its site's lock"
        with self.lock:
            self.calls.append((site, url, params))
            self.open[site] += 1
            self.busiest[site] = max(self.busiest[site], self.open[site])
        try:
            self.arrive(site, url)
            _real_sleep(0.005)
            code = self.broken(site, url, params)
            return Resp("no", code) if code else self.answer(url, params or {})
        finally:
            with self.lock:
                self.open[site] -= 1

    def answer(self, url, params):
        nba = FIX / "nba"
        if url == sleeper.URL:
            return Resp(json.dumps(NFL_PLAYERS))
        if url == espn.URL:
            return Resp(json.dumps(NFL_SCOREBOARD))
        if url == draftkings.LOBBY:
            return Resp(json.dumps(DK_NFL_LOBBY))
        if url == rotowire.PROPS_URL:
            return Resp((FIX / "rotowire" / "props_snippet.html").read_bytes())
        if url == rotowire.GAMES_URL:
            return Resp((FIX / "rotowire" / "games_snippet.json").read_bytes())
        if url == draftkings.CSV_URL:
            if params["contestTypeId"] == draftkings.CLASSIC:
                return Resp(DK_NFL_CSV)
            turbo = params["draftGroupId"] in (158096, 158097)
            return Resp((nba / ("dk_nba_salaries_158096.csv" if turbo else "dk_nba_salaries_158098.csv")).read_bytes())
        if url == nba_sleeper.URL:
            return Resp(json.dumps(dict(json.loads((nba / "sleeper_players.json").read_bytes()), **NBA_PLAYERS)))
        if url == nba_espn.URL:
            f = nba / "espn_scoreboard_{}.json".format(params["dates"])
            return Resp(f.read_bytes() if f.exists() else '{"events": []}')
        if url == nba_espn.SUMMARY_URL:
            return Resp((nba / "espn_summary_401937079.json").read_bytes())
        if url == nba_draftkings.LOBBY:
            return Resp((nba / "dk_nba_lobby_snippet.json").read_bytes())
        if url == nba_rotowire.PROPS_URL:
            return Resp((nba / "rotowire_props_snippet.html").read_bytes())
        if url == nba_rotowire.GAMES_URL:
            return Resp((nba / "rotowire_games_snippet.json").read_bytes())
        if url == nba_lineups.URL:
            return Resp((nba / "rotowire_lineups_20261210.html").read_bytes())
        return Resp("", 404)  # nflverse files


@pytest.fixture()
def web(monkeypatch):
    w = Web()
    monkeypatch.setattr(requests, "get", w.get)
    monkeypatch.setattr(requests.Session, "get", lambda self, url, **k: w.get(url, **k))  # nflverse
    return w


@pytest.fixture()
def sleeps(monkeypatch):
    out = []
    monkeypatch.setattr(time, "sleep", out.append)
    return out


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    """Databases and raw files in tmp_path; use(name) switches to an empty set."""
    def use(name):
        d = tmp_path / name
        monkeypatch.setattr(db, "DB_PATH", d / "fp.db")
        monkeypatch.setattr(nba_db, "DB_PATH", d / "nba.db")
        for m in (draftkings, espn, nba_draftkings, nba_espn, nba_sleeper, nflverse, sleeper):
            monkeypatch.setattr(m, "RAW", d / "raw")
        monkeypatch.setattr(rotowire, "RAW", d / "raw" / "rotowire")
        monkeypatch.setattr(nba_rotowire, "RAW", d / "raw" / "rotowire_nba")
    for sp in pipeline.SPORTS:
        for k in ("last_ok", "last_error", "last_run_id"):
            monkeypatch.setitem(pipeline.status(sp), k, None)
    use("a")
    return use


@pytest.fixture()
def clock(monkeypatch):
    """clock["now"] is the time everywhere in fp."""
    state = {"now": NBA_NOW}

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            t = state["now"].astimezone(tz) if tz else state["now"].replace(tzinfo=None)
            return cls(t.year, t.month, t.day, t.hour, t.minute, t.second, t.microsecond, t.tzinfo)
    fake_dt = types.SimpleNamespace(**dict(vars(dt), datetime=Clock))
    for name, m in list(sys.modules.items()):
        if name.startswith("fp."):
            if getattr(m, "datetime", None) is dt.datetime:
                monkeypatch.setattr(m, "datetime", Clock)
            if getattr(m, "dt", None) is dt:
                monkeypatch.setattr(m, "dt", fake_dt)
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)  # fits store how long they took
    return state


def dump(mod):
    con = mod.connect()
    try:
        return list(con.iterdump())
    finally:
        con.close()


def count(mod, sql):
    con = mod.connect()
    try:
        return con.execute(sql).fetchone()[0]
    finally:
        con.close()


def quiet(*a):
    pass


# ---- the same database contents, requests and pauses as one source after another ------------------

def one_by_one_nfl(odds_only, draft_group):
    con = db.connect()
    sleeper.fetch_players(con)
    if not odds_only:
        nflverse.fetch_weekly(con, [2025, 2026])
    espn.fetch_schedule(con, 2026, 13)
    if draft_group:
        draftkings.fetch_salaries(con, draft_group)
    else:
        draftkings.fetch_week_slates(con, 2026, 13)
    rotowire.fetch_props(con, 2026, 13)
    rotowire.fetch_game_lines(con, 2026, 13)
    pipeline.ids.resolve_all(con)
    project.run_projections(con, 2026, 13)
    con.close()


@pytest.mark.parametrize("odds_only,draft_group", [(False, None), (True, None), (True, 2)])
def test_nfl_refresh_stores_the_same_as_one_source_after_another(web, clock, files, odds_only, draft_group):
    clock["now"] = NFL_NOW
    one_by_one_nfl(odds_only, draft_group)
    want, sites = dump(db), {s: web.urls(s) for s in HOSTS.values()}
    files("b")
    web.calls.clear()
    assert pipeline.run(2026, 13, odds_only=odds_only, draft_group=draft_group, log=quiet)
    assert dump(db) == want
    assert {s: web.urls(s) for s in HOSTS.values()} == sites
    assert bool(web.urls("nflverse")) is not odds_only
    assert count(db, "SELECT COUNT(DISTINCT draft_group_id) FROM dk_salaries") == (1 if draft_group else 2)
    for t in ("players", "games", "props", "game_lines", "team_totals", "stat_projections"):
        assert count(db, "SELECT COUNT(*) FROM " + t) > 0, t


def one_by_one_nba():
    con = nba_db.connect()
    nba_sleeper.fetch_players(con)
    nba_espn.fetch_schedule(con, "2026-12-10")
    pipeline._nba_box_scores(con, "2026-12-10")
    nba_backtest.score_recent(con, "2026-12-10")
    day = nba_db.default_game_day(con)
    nba_draftkings.fetch(con, day)
    nba_rotowire.fetch(con, day)
    nba_lineups.fetch(con, day)
    nba_project.build_market_run(con, day)
    nba_backtest.rerun_recent(con, "2026-12-10")
    pipeline._nba_tuning(con)
    pipeline._nba_minutes_weights(con, "2026-12-10")
    con.close()


def test_nba_refresh_stores_the_same_as_one_source_after_another(web, clock, files, sleeps):
    one_by_one_nba()
    want, sites, paused = dump(nba_db), {s: web.urls(s) for s in HOSTS.values()}, sorted(sleeps)
    files("b")
    web.calls.clear()
    sleeps.clear()
    assert pipeline.run_nba(log=quiet)
    assert dump(nba_db) == want
    assert {s: web.urls(s) for s in HOSTS.values()} == sites
    assert sorted(sleeps) == paused and paused.count(1.0) == 3 and paused.count(0.5) >= 8  # DK's and ESPN's pauses
    assert pipeline.status("nba")["last_error"] is None
    for t in ("players", "games", "box_scores", "dk_salaries", "props", "game_lines", "lineups", "stat_projections"):
        assert count(nba_db, "SELECT COUNT(*) FROM " + t) > 0, t


# ---- different sites at once, one site never twice ------------------------------------------------

def _all_open_at_once(web, *first):
    """Hold the first request matching each (site, part of the URL) until all of them are open together."""
    together, seen = threading.Barrier(len(first), timeout=10), set()

    def arrive(site, url):
        for f in first:
            if f not in seen and site == f[0] and f[1] in url:
                seen.add(f)
                together.wait()  # one-after-another downloads would never fill it: BrokenBarrierError
    web.arrive = arrive
    return together


def test_nfl_downloads_from_different_sites_overlap(web, clock):
    clock["now"] = NFL_NOW
    b = _all_open_at_once(web, ("sleeper", ""), ("espn", ""), ("draftkings", ""), ("rotowire", ""))
    assert pipeline.run(2026, 13, log=quiet)
    assert not b.broken and max(web.busiest.values()) == 1


def test_nflverse_downloads_while_another_site_is_still_answering(web, clock):
    clock["now"] = NFL_NOW
    b = _all_open_at_once(web, ("nflverse", ""), ("rotowire", "games-by-market"))
    assert pipeline.run(2026, 13, log=quiet)
    assert not b.broken


def test_nba_downloads_from_different_sites_overlap_once_the_schedule_is_stored(web, clock, sleeps):
    b = _all_open_at_once(web, ("espn", "summary"), ("draftkings", ""), ("rotowire", ""))
    assert pipeline.run_nba(log=quiet)
    assert not b.broken and max(web.busiest.values()) == 1
    order = [(s, "scoreboard" in u) for s, u, _ in web.calls]
    last_schedule = max(i for i, x in enumerate(order) if x == ("espn", True))
    assert last_schedule < min(i for i, x in enumerate(order) if x[0] in ("draftkings", "rotowire"))


def test_an_nfl_and_an_nba_refresh_together_still_send_a_site_one_request_at_a_time(web, clock, sleeps):
    ts = [threading.Thread(target=pipeline.run, args=(2026, 13), kwargs={"log": quiet}),
          threading.Thread(target=pipeline.run_nba, kwargs={"log": quiet})]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert count(db, "SELECT COUNT(*) FROM props") and count(nba_db, "SELECT COUNT(*) FROM props")
    assert max(web.busiest[s] for s in ("draftkings", "espn", "rotowire", "sleeper")) == 1


# ---- one broken source leaves the others stored --------------------------------------------------

NFL_STEPS = {"sleeper players/injuries": ("players", "sleeper", ""), "espn schedule": ("games", "espn", ""),
             "rotowire props": ("props", "rotowire", "player-props"),
             "rotowire game lines": ("game_lines", "rotowire", "games-by-market")}


@pytest.mark.parametrize("bad", list(NFL_STEPS))
def test_one_failed_nfl_source_leaves_the_others_stored(web, clock, bad):
    clock["now"] = NFL_NOW
    _, site, part = NFL_STEPS[bad]
    web.broken = lambda s, u, p: 500 if s == site and part in u else None
    log = []
    pipeline.run(2026, 13, log=log.append)
    assert [x.split(":")[0] for x in log if x.startswith("[FAIL]")] == ["[FAIL] " + bad]
    for name, (table, _, _) in NFL_STEPS.items():
        assert bool(count(db, "SELECT COUNT(*) FROM " + table)) is (name != bad), name
    assert count(db, "SELECT COUNT(*) FROM dk_salaries")


def test_an_nfl_dk_block_midway_keeps_the_slate_before_it_and_is_not_retried(web, clock, capsys):
    clock["now"] = NFL_NOW
    web.broken = lambda s, u, p: 403 if (p or {}).get("draftGroupId") == 2 else None
    log = []
    assert pipeline.run(2026, 13, log=log.append)
    assert len(web.urls("draftkings")) == 3  # lobby, slate 1, the blocked slate 2
    assert capsys.readouterr().out.count(draftkings.BLOCKED_MSG) == 1
    assert any(x.startswith("[ok]   draftkings salaries: {}") for x in log)
    assert count(db, "SELECT COUNT(DISTINCT draft_group_id) FROM dk_salaries") == 1
    assert count(db, "SELECT COUNT(*) FROM props")


NBA_STEPS = {"sleeper nba players": ("players", "sleeper", ""), "espn nba box scores": ("box_scores", "espn", "summary"),
             "rotowire nba odds": ("props", "rotowire", "player-props"),
             "rotowire nba lineups": ("lineups", "rotowire", "lineups")}


@pytest.mark.parametrize("bad", list(NBA_STEPS))
def test_one_failed_nba_source_leaves_the_others_stored(web, clock, sleeps, bad):
    _, site, part = NBA_STEPS[bad]
    web.broken = lambda s, u, p: 403 if s == site and part in u else None
    pipeline.run_nba(log=quiet)
    st = pipeline.status("nba")
    assert st["last_error"] == "failed: %s (see console)" % bad and st["dk_blocked"] is None
    assert (st["last_ok"] is None) is (bad == "rotowire nba odds")
    assert (st["running"], st["step"], st["progress"]) == (False, None, 100)
    for name, (table, _, _) in NBA_STEPS.items():
        assert bool(count(nba_db, "SELECT COUNT(*) FROM " + table)) is (name != bad), name
    assert count(nba_db, "SELECT COUNT(*) FROM dk_slates") == 4


def test_an_nba_dk_block_midway_is_reported_keeps_the_slate_before_it_and_is_not_retried(web, clock, sleeps):
    csvs = []

    def broken(site, url, params):
        if site == "draftkings" and "draftGroupId" in (params or {}):
            csvs.append(params["draftGroupId"])
            return 403 if len(csvs) == 2 else None
    web.broken = broken
    assert pipeline.run_nba(log=quiet)
    st = pipeline.status("nba")
    assert st["dk_blocked"] == st["last_error"] == nba_draftkings.BLOCKED_MSG and st["last_ok"]
    assert len(csvs) == 2 and count(nba_db, "SELECT COUNT(*) FROM dk_slates") == 1
    for table in ("box_scores", "props", "lineups"):
        assert count(nba_db, "SELECT COUNT(*) FROM " + table), table


def test_a_database_error_in_the_dk_step_leaves_the_other_nba_sources_stored(web, clock, sleeps, monkeypatch):
    def broken(con, now):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(nba_draftkings, "locked_slates", broken)
    assert pipeline.run_nba(log=quiet)
    assert pipeline.status("nba")["last_error"] == "failed: dk nba salaries (see console)"
    for table in ("box_scores", "props", "lineups"):
        assert count(nba_db, "SELECT COUNT(*) FROM " + table), table


def test_dk_is_downloaded_again_when_the_box_score_step_moves_the_default_game_day(web, clock, sleeps, monkeypatch):
    asked = []
    real = nba_draftkings.download
    monkeypatch.setattr(nba_draftkings, "download", lambda day, locked: asked.append(day) or real(day, locked))

    def box_scores(con, since):  # stands in for its refetch of a day whose games were left live
        con.execute("UPDATE games SET status='final' WHERE game_day='2026-12-09'")
        con.commit()
        return 0
    monkeypatch.setattr(nba_espn, "fetch_box_scores", box_scores)
    con = nba_db.connect()
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, status) VALUES "
                "('2026-12-09_BOS_NYK', '2026-12-09', 'BOS', 'NYK', 'in_progress')")
    con.commit()
    con.close()
    web.broken = lambda s, u, p: 403 if s == "espn" and p.get("dates") == "20261209" else None
    con = nba_db.connect()  # today's games are stored already: the schedule step stops at the 9th
    nba_espn.store_games(con, "2026-12-10", nba_espn.parse_scoreboard(
        json.loads((FIX / "nba" / "espn_scoreboard_20261210.json").read_text(encoding="utf-8"))))
    con.close()
    pipeline.run_nba(log=quiet)
    assert asked == ["2026-12-09", "2026-12-10"] and pipeline.status("nba")["game_day"] == "2026-12-10"
    assert count(nba_db, "SELECT COUNT(*) FROM dk_slates WHERE game_day='2026-12-10'") == 4


# ---- prices keep the time they were downloaded ---------------------------------------------------

def test_prices_downloaded_before_tip_are_stored_with_that_time_even_if_a_game_tips_while_they_wait(
        web, clock, sleeps, monkeypatch):
    lineups_asked = threading.Event()  # the odds download has finished by then: same thread, one after another
    web.arrive = lambda site, url: lineups_asked.set() if url == nba_lineups.URL else None

    def slow_backtest(con, today):
        assert lineups_asked.wait(10)
        clock["now"] = NBA_NOW + dt.timedelta(hours=12)  # every game of the day has tipped
    monkeypatch.setattr(nba_backtest, "score_recent", slow_backtest)
    pipeline.run_nba(log=quiet)
    assert count(nba_db, "SELECT COUNT(*) FROM props") > 0
    assert count(nba_db, "SELECT MAX(fetched_at) FROM props") == NBA_NOW.isoformat(timespec="seconds")
