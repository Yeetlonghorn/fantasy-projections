"""Implied-minutes stat-weight fit on past props (fp.model.nba_implied_weights), read through
GET /api/nba/backtest/implied-weights over a seeded NBA database."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fp import db
from fp.model import nba_implied_weights as iw
from fp.model import nba_minutes

NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)
TODAY = "2026-12-10"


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


def game(con, day, status="final"):
    from fp import nba_db
    gid = "%s_AAA_BBB" % day
    if con.execute("SELECT 1 FROM games WHERE game_id = ?", (gid,)).fetchone() is None:
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status, season, "
                    "season_type) VALUES (?,?,?,?,?,?,?,?)",
                    (gid, day, day + "T23:00:00Z", "AAA", "BBB", status, nba_db.season_of(day), 2))
    return gid


def box(con, day, pid, minutes, pts=0, reb=0, ast=0, played=1):
    gid = game(con, day)
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                "pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, "e" + pid, pid, "Player " + pid, "AAA", 0, played, minutes if played else None,
                 pts, reb, ast, 0, 0, 0, 0))


def prop(con, day, pid, market, line):
    con.execute("INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, team, market, book, line, "
                "over_price, under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (day + "T17:00:00+00:00", day, "%s_AAA_BBB" % day, pid, pid, None, market, "fanduel", line,
                 -110, -110))


def get(client):
    r = client.get("/api/nba/backtest/implied-weights")
    assert r.status_code == 200, r.text
    return r.json()


def test_before_any_fit_the_page_gets_null(client):
    assert get(client) == {"tuned_at": None}


def test_predict_matches_live_implied_minutes():
    rng = np.random.default_rng(1)
    S = len(iw.STATS)
    w = nba_minutes.BASE_WEIGHT
    for _ in range(200):
        rates = {s: float(rng.uniform(0.005, 0.8)) for s in iw.STATS}
        means = {s: float(rng.uniform(0.2, 40)) for s in iw.STATS if rng.random() < 0.6}
        recent = None if rng.random() < 0.2 else float(rng.uniform(5, 40))
        live, _w = nba_minutes.implied_minutes(means, rates, recent)
        live = nba_minutes.projected_minutes(live, recent)
        x = np.full((1, S), np.nan)
        c = np.zeros((1, S))
        for j, s in enumerate(iw.STATS):
            if s in means:
                x[0, j] = min(max(means[s] / rates[s], 0), nba_minutes.MAX_MINUTES)
                e = rates[s] * (recent if recent is not None else nba_minutes.DEFAULT_RECENT)
                c[0, j] = e / (e + 1)
        got = iw.predict(x, c, np.array([np.nan if recent is None else recent]),
                         np.array([w[s] for s in iw.STATS]))[0]
        if live is None:
            assert np.isnan(got)
        else:
            assert got == pytest.approx(live, rel=1e-9)


def test_fit_drops_a_noisy_stat():
    rng = np.random.default_rng(7)
    n = 600
    y = rng.uniform(15, 38, n)
    S = len(iw.STATS)
    X = np.full((n, S), np.nan)
    j = {s: i for i, s in enumerate(iw.STATS)}
    X[:, j["pts"]] = np.clip(y + rng.normal(0, 9, n), 0, 48)     # usage-noisy
    X[:, j["reb"]] = np.clip(y + rng.normal(0, 1.5, n), 0, 48)
    X[:, j["ast"]] = np.clip(y + rng.normal(0, 1.5, n), 0, 48)
    C = np.where(np.isnan(X), 0.0, 0.9)
    w = iw.fit(X, C, y, np.full(n, np.nan))
    assert w.max() == pytest.approx(1.0)
    assert w[j["pts"]] < 0.15 and w[j["reb"]] > 0.5 and w[j["ast"]] > 0.5
    assert w[j["stl"]] == 0.0      # no props for it: stays 0


def seed(con, days):
    for pid in ("p1", "p2", "p3"):
        player(con, pid)
    # last season: rates pts .5/min, reb .25/min, ast .2/min
    for k in range(10):
        day = "2026-01-%02d" % (k + 1)
        for pid in ("p1", "p2", "p3"):
            box(con, day, pid, 30, 15, 7.5, 6)
    for i, day in enumerate(days):
        for pid in ("p1", "p2"):
            prop(con, day, pid, "pts", 15.5)
            prop(con, day, pid, "reb", 7.5)
            prop(con, day, pid, "ast", 5.5)
            box(con, day, pid, 28 + i % 5, 14, 7, 6)
        prop(con, day, "p3", "pts", 10.5)   # p3 has props but did not play
        box(con, day, "p3", 0, played=0)
    con.commit()


def days_list(n):
    start = dt.date(2026, 11, 1)
    return [(start + dt.timedelta(days=i)).isoformat() for i in range(n)]


def test_fit_runs_over_finished_days_and_api_reads_it(nba, client):
    days = days_list(4)
    seed(nba, days)
    game(nba, "2026-11-20", status="scheduled")          # not finished: left out
    prop(nba, "2026-11-20", "p1", "pts", 20.5)
    nba.commit()
    out = iw.tune(nba, TODAY, now=NOW)
    r = out["results"]
    assert r["days"] == 4 and r["rows"] == 8 and r["did_not_play"] == 4
    assert r["first_day"] == days[0] and r["last_day"] == days[-1]
    assert r["recommendation"].startswith("Not enough game days yet: 4 of %d" % iw.MIN_DAYS)
    names = [c["name"] for c in r["candidates"]]
    assert names[0] == "current" and any(c["fitted"] for c in r["candidates"])
    cur = r["candidates"][0]
    from fp import nba_db
    assert cur["weights"] == nba_db.DEFAULT_SETTINGS["implied_weights"]       # current = the settings' weights
    old = next(c for c in r["candidates"] if c["name"] == "old 1 / .5 / .25")
    assert old["weights"]["pts"] == 1.0 and old["weights"]["stl"] == 0.25
    assert cur["paired"] == {"diff": None, "se": None} and cur["minutes_mae"] is not None
    ps = {x["stat"]: x for x in r["per_stat"]}
    assert ps["pts"]["rows"] == 8 and ps["stl"]["rows"] == 0
    # the cache holds the finished days only
    cached = [x[0] for x in nba.execute("SELECT game_day FROM prop_means_days ORDER BY game_day")]
    assert cached == days
    got = get(client)
    assert got["tuned_at"] == "2026-12-10T12:00:00Z" and got["results"]["days"] == 4


def test_cache_is_limited_per_run_and_reused(nba):
    days = days_list(3)
    seed(nba, days)
    r1 = iw.tune(nba, TODAY, now=NOW, limit=2)["results"]
    assert r1["days"] == 2 and r1["days_waiting"] == 1
    r2 = iw.tune(nba, TODAY, now=NOW + dt.timedelta(hours=1), limit=2)
    assert r2["params"]["new_days_cached"] == 1 and r2["results"]["days"] == 3 and r2["results"]["days_waiting"] == 0
    r3 = iw.tune(nba, TODAY, now=NOW + dt.timedelta(hours=2), limit=2)
    assert r3["params"]["new_days_cached"] == 0


def test_days_saved_with_the_old_cut_are_computed_again_and_never_mixed_in(nba):
    """ADR 0039: prop_means of a day without a stored cut were made with 4.5%."""
    from fp import nba_db
    days = days_list(3)
    seed(nba, days)
    nba.execute("UPDATE props SET under_price=NULL")
    assert iw.cache_means(nba, days, nba_db.ONE_SIDED_HOLD_BEFORE, NOW) == 3
    nba.execute("UPDATE prop_means_days SET hold=NULL")
    nba.commit()
    old = {tuple(r)[:3]: r[3] for r in nba.execute("SELECT * FROM prop_means")}
    r1 = iw.tune(nba, TODAY, now=NOW, limit=2)
    assert r1["params"]["new_days_cached"] == 2 and r1["params"]["one_sided_hold"] == 0.08
    assert r1["results"]["days"] == 2 and r1["results"]["days_waiting"] == 1       # the third still has the old cut
    r2 = iw.tune(nba, TODAY, now=NOW, limit=2)["results"]
    assert r2["days"] == 3 and r2["days_waiting"] == 0
    new = {tuple(r)[:3]: r[3] for r in nba.execute("SELECT * FROM prop_means")}
    assert set(new) == set(old) and all(new[k] < old[k] for k in new)


def test_no_props_gives_an_empty_fit(nba):
    r = iw.tune(nba, TODAY, now=NOW)["results"]
    assert r["days"] == 0 and r["rows"] == 0 and r["folds"] == 0
    assert r["recommendation"].startswith("Not enough game days yet: 0")


def test_pipeline_step_skips_when_fresh(nba, monkeypatch):
    from fp import pipeline
    first = pipeline._nba_minutes_weights(nba, TODAY)
    assert first.startswith("fitted on 0 days")
    assert pipeline._nba_minutes_weights(nba, TODAY).startswith("fresh")
