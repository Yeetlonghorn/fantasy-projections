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
    from fp.ingest import nba_rotowire
    monkeypatch.setattr(nba_rotowire, "download", lambda asked: None)
    monkeypatch.setattr(nba_rotowire, "save", lambda con, got, game_day=None, now=None: {})
    from fp.ingest import nba_lineups
    monkeypatch.setattr(nba_lineups, "download", lambda: "")
    monkeypatch.setattr(nba_lineups, "save", lambda con, html, asked=None, now=None: {})
    from fp.ingest import nba_draftkings
    monkeypatch.setattr(nba_draftkings, "download", lambda game_day, locked, pace=1.0: None)
    monkeypatch.setattr(nba_draftkings, "save", lambda con, got, game_day, now: {"slates": 0, "rows": 0})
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
    assert j == {"game_day": "2026-12-10", "run_id": None, "created_at": None, "notes": None, "rows": [],
                 "unmatched": [], "teams": []}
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
    assert calls == ["players", ("schedule", "2026-12-10"), ("box", "2026-11-26")]  # odds: patched to a no-op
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


def _rate_params(client, **per_stat):
    """PUT rate_params: every stat gets `all`, then per-stat overrides."""
    base = per_stat.pop("all")
    rp = {s: dict(base) for s in _STAT_COLS}
    for s, v in per_stat.items():
        rp[s] = v
    r = client.put("/api/nba/settings", json={"rate_params": rp})
    assert r.status_code == 200, r.text
    return r.json()


def test_rates_weigh_games_by_recency_and_season_per_stat_and_rookies_get_position_average(client, dbs):
    _history(dbs[1])
    _rate_params(client, all={"half_life": 1, "season_decay": 0.5, "shrinkage": 0},
                 reb={"half_life": None, "season_decay": 0.0, "shrinkage": 0})
    _, by = _rows(client)
    a = by["A"]
    assert a["rate_source"] == "history"
    # pts, half-life 1 game, decay .5: 12-01 (20 min, 5) x1, 11-20 (30, 15) x.5, 2026 (40, 20) x .25 x .5;
    # preseason, the DNP and the same-day game are ignored; 2023 is outside the 4-season window.
    assert a["rates"]["pts"] == pytest.approx((5 + 7.5 + 2.5) / (20 + 15 + 5))
    # reb, no recency, this season only: (3 + 1) / (30 + 20)
    assert a["rates"]["reb"] == pytest.approx(4 / 50)
    assert set(a["rates"]) == set(_STAT_COLS)
    assert a["history_minutes"] == 90
    assert by["C"]["rates"]["reb"] == pytest.approx(12 / 25)
    # Rookie PG: pooled rate of PGs with history (only A here), season-weighted without recency.
    assert by["B"]["rate_source"] == "position"
    assert by["B"]["rates"]["pts"] == pytest.approx((20 + .5 * 20) / (50 + .5 * 40))
    assert by["B"]["rates"]["reb"] == pytest.approx(4 / 50)
    assert by["B"]["history_minutes"] == 0


def test_shrinkage_pulls_a_rate_toward_the_position_pool(client, dbs):
    _history(dbs[1])
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("INSERT INTO players (player_id, full_name, search_name, position, team) VALUES ('E','Eps','eps','PG','NYK')")
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, pts, "
                "reb, ast, fg3m, stl, blk, tov) VALUES ('2026-12-01_NYK_BOS','5','E','x','NYK',0,1,10,10,0,0,0,0,0,0)")
    con.commit()
    con.close()
    _rate_params(client, all={"half_life": None, "season_decay": 0.0, "shrinkage": 40})
    _, by = _rows(client)
    pool = (20 + 10) / (50 + 10)          # PGs this season: A 20 pts / 50 min, E 10 / 10
    assert by["E"]["rates"]["pts"] == pytest.approx((10 + 40 * pool) / (10 + 40))
    assert by["A"]["rates"]["pts"] == pytest.approx((20 + 40 * pool) / (50 + 40))


def test_rate_params_and_recent_games_are_settings(client, dbs):
    from fp import nba_db
    _history(dbs[1])
    s = client.get("/api/nba/settings").json()
    assert s == {"rate_params": nba_db.DEFAULT_RATE_PARAMS, "recent_games": 5, "out_statuses": ["OUT", "DOUBT"],
                 "traded_factor": 0.75,
                 "sit_chance": {"DOUBT": 0.25, "QUES": 0.5, "GTD": 0.5, "DTD": 0.75, "PROB": 0.75},
                 "implied_weights": nba_db.DEFAULT_SETTINGS["implied_weights"],
                 "points_fit": True, "minutes_warning": 40.0, "starter_minutes": 27.0, "fill_flag_factor": 1.5,
                 "fill_fit": nba_db.DEFAULT_SETTINGS["fill_fit"],
                 "play_chance": nba_db.DEFAULT_SETTINGS["play_chance"],
                 "early_minutes": nba_db.DEFAULT_SETTINGS["early_minutes"],
                 "props_locked": True, "bench_split": nba_db.DEFAULT_SETTINGS["bench_split"],
                 "questionable_share": 0.63,
                 "ranges": nba_db.DEFAULT_RANGES, "one_sided_hold": 0.08,
                 "box_sim": nba_db.DEFAULT_BOX_SIM}
    one = {"half_life": None, "season_decay": 0.0, "shrinkage": 0.0}
    r = client.put("/api/nba/settings", json={"rate_params": {"pts": one}, "recent_games": 2})
    assert r.status_code == 200
    got = r.json()
    assert got["recent_games"] == 2 and got["rate_params"]["pts"] == one
    assert got["rate_params"]["reb"] == nba_db.DEFAULT_RATE_PARAMS["reb"]      # other stats kept
    _, by = _rows(client)
    assert by["A"]["rates"]["pts"] == pytest.approx(20 / 50)
    assert by["A"]["minutes"] == pytest.approx((30 + 20) / 2) and by["A"]["minutes_games"] == 2
    # Partial update keeps the other setting; bad values are refused.
    assert client.put("/api/nba/settings", json={"recent_games": 3}).json()["rate_params"]["pts"] == one
    for bad in ({"rate_params": {"pts": {"half_life": 0, "season_decay": .5, "shrinkage": 1}}},
                {"rate_params": {"pts": {"half_life": 5, "season_decay": 1.5, "shrinkage": 1}}},
                {"rate_params": {"pts": {"half_life": 5, "season_decay": .5, "shrinkage": -1}}},
                {"rate_params": {"pts": {"half_life": 5, "season_decay": .5}}},
                {"rate_params": {"dunks": one}}, {"recent_games": 0}, {"recent_games": 83}):
        assert client.put("/api/nba/settings", json=bad).status_code in (400, 422), bad
    s = client.get("/api/nba/settings").json()
    assert s["recent_games"] == 3 and s["rate_params"]["pts"] == one


def test_settings_with_season_weights_are_rated_the_old_way(dbs):
    """Projection runs stored before ADR 0016 carry season_weights: one list for every stat, no recency,
    shrinkage 150 (a rerun must reproduce them)."""
    from fp import nba_db
    from fp.model import nba_rates
    _history(dbs[1])
    con = nba_db.connect(dbs[1])
    r = nba_rates.player_rates(con, "2026-12-10", {"season_weights": [1.0, 0.5, 0.25, 0.125]}, ["A"])["A"]
    con.close()
    # A is the only PG with history, so the pool is his own rate and shrinkage leaves it: (20 + .5*20) / (50 + .5*40)
    assert r["rates"]["pts"] == pytest.approx(30 / 70)
    assert r["rates"]["reb"] == pytest.approx((4 + .5 * 4) / 70)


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


# --------------------------------------------------------------------------- #4 market-only projections
def _market_day(nba):
    """A seeded game day: two games, one projection run (Brunson all-market, Bridges with one filled stat),
    game lines with and without team totals, one unmatched prop name."""
    from fp import nba_db
    con = nba_db.connect(nba)
    con.executemany("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?)", [
        ("2026-12-10_NYK_CHA", "2026-12-10", "2026-12-11T00:00:00Z", "NYK", "CHA", "scheduled"),
        ("2026-12-10_OKC_PHX", "2026-12-10", "2026-12-11T03:00:00Z", "OKC", "PHX", "scheduled"),
    ])
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) VALUES (?,?,?,?,?,?)", [
        ("1", "Jalen Brunson", "jalen brunson", "PG", "NYK", None),
        ("2", "Mikal Bridges", "mikal bridges", "SG/SF", "NYK", "Questionable"),
    ])
    con.execute("INSERT INTO projection_runs (run_id, game_day, created_at, notes) "
                "VALUES (7, '2026-12-10', '2026-12-10T18:00:00+00:00', 'market-only')")
    con.executemany(
        "INSERT INTO fp_projections (run_id, player_id, scoring, name, position, team, opp, game_id, minutes, mean,"
        " market_share) VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
            (7, "1", "dk", "Jalen Brunson", "PG", "NYK", "CHA", "2026-12-10_NYK_CHA", 35.0, 46.0, 1.0),
            (7, "2", "dk", "Mikal Bridges", "SG/SF", "NYK", "CHA", "2026-12-10_NYK_CHA", 33.0, 30.0, 0.9),
        ])
    stats = [(7, "1", s, m, "market", 6) for s, m in
             (("pts", 27.0), ("reb", 3.5), ("ast", 7.0), ("fg3m", 2.6), ("stl", 0.9), ("blk", 0.2), ("tov", 2.8),
              ("pts_reb_ast", 37.4))]
    stats += [(7, "2", "pts", 17.5, "market", 5), (7, "2", "tov", 1.4, "fill", None)]
    con.executemany("INSERT INTO stat_projections (run_id, player_id, stat, mean, source, n_books) VALUES (?,?,?,?,?,?)",
                    stats)
    con.executemany(
        "INSERT INTO props (fetched_at, game_day, game_id, player_id, source_id, raw_name, team, market, book, line,"
        " over_price, under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
            ("2026-12-10T17:00:00+00:00", "2026-12-10", "2026-12-10_NYK_CHA", "1", "11", "Jalen Brunson", "NYK",
             "pts", "fanduel", 26.5, -110, -110),
            ("2026-12-10T17:00:00+00:00", "2026-12-10", "2026-12-10_NYK_CHA", None, "99", "Moussa Diabaté", "CHA",
             "reb", "fanduel", 6.5, -110, -110),
            ("2026-12-10T17:00:00+00:00", "2026-12-10", "2026-12-10_NYK_CHA", None, "99", "Moussa Diabaté", "CHA",
             "pts", "fanduel", 8.5, -110, -110),
        ])
    # NYK@CHA: team totals for both teams; OKC@PHX: spread + total only (PHX +9.5, total 228).
    con.executemany(
        "INSERT INTO game_lines (game_id, book, fetched_at, spread_home, spread_home_price, spread_away_price, total,"
        " over_price, under_price, home_ml, away_ml) VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
            ("2026-12-10_NYK_CHA", "fanduel", "2026-12-10T17:00:00+00:00", 4.5, -110, -110, 208.0, -110, -110, 160, -190),
            ("2026-12-10_OKC_PHX", "fanduel", "2026-12-10T17:00:00+00:00", 9.5, -110, -110, 228.0, -110, -110, 350, -450),
        ])
    con.executemany(
        "INSERT INTO team_totals (game_id, team, book, fetched_at, line, over_price, under_price) VALUES (?,?,?,?,?,?,?)", [
            ("2026-12-10_NYK_CHA", "NYK", "fanduel", "2026-12-10T17:00:00+00:00", 106.5, -110, -110),
            ("2026-12-10_NYK_CHA", "CHA", "fanduel", "2026-12-10T17:00:00+00:00", 101.5, -110, -110),
        ])
    con.commit()
    con.close()


def test_projections_rows_carry_stat_means_sources_dk_points_and_market_share(client, dbs):
    _market_day(dbs[1])
    j = client.get("/api/nba/projections", params={"game_day": "2026-12-10"}).json()
    assert j["run_id"] == 7 and j["created_at"] == "2026-12-10T18:00:00+00:00"
    rows = {r["player_id"]: r for r in j["rows"]}
    assert [r["name"] for r in j["rows"]] == ["Jalen Brunson", "Mikal Bridges"]  # DK points, highest first
    b = rows["1"]
    assert (b["team"], b["opp"], b["tip_utc"], b["mean"], b["market_share"], b["minutes"]) == (
        "NYK", "CHA", "2026-12-11T00:00:00Z", 46.0, 1.0, 35.0)
    assert {s: b[s] for s in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")} == {
        "pts": 27.0, "reb": 3.5, "ast": 7.0, "fg3m": 2.6, "stl": 0.9, "blk": 0.2, "tov": 2.8}
    assert b["sources"]["pts"] == "market" and b["n_books"]["pts"] == 6
    assert "pts_reb_ast" not in b["sources"]  # combos are a check, not table columns
    m = rows["2"]
    assert m["injury_status"] == "Questionable"
    assert (m["pts"], m["tov"], m["reb"]) == (17.5, 1.4, None)  # no number for a stat with no prop and no fill
    assert m["sources"] == {"pts": "market", "tov": "fill"}


def test_projections_report_unmatched_prop_names(client, dbs):
    _market_day(dbs[1])
    j = client.get("/api/nba/projections", params={"game_day": "2026-12-10"}).json()
    assert j["unmatched"] == [{"name": "Moussa Diabaté", "team": "CHA", "rows": 2}]
    assert client.get("/api/nba/projections", params={"game_day": "2026-12-11"}).json()["unmatched"] == []


def test_games_carry_lines_and_implied_points(client, dbs):
    _market_day(dbs[1])
    gs = {g["game_id"]: g for g in client.get("/api/nba/games", params={"game_day": "2026-12-10"}).json()["games"]}
    g = gs["2026-12-10_NYK_CHA"]  # team totals at even prices: implied = the line
    assert (g["spread_home"], g["total"]) == (4.5, 208.0)
    assert (round(g["away_implied"], 2), round(g["home_implied"], 2)) == (106.5, 101.5)
    assert (g["away_implied_source"], g["home_implied_source"]) == ("team_total", "team_total")
    g = gs["2026-12-10_OKC_PHX"]  # no team totals: home = 228/2 - 9.5/2, away = 228/2 + 9.5/2
    assert (round(g["home_implied"], 2), round(g["away_implied"], 2)) == (109.25, 118.75)
    assert g["home_implied_source"] == "spread_total"


def test_games_without_lines_have_no_implied_points(client, dbs):
    _games(dbs[1], [("2026-12-10_HOU_LAC", "2026-12-10", "2026-12-11T03:30:00Z", "HOU", "LAC", "scheduled", None, None)])
    g = client.get("/api/nba/games", params={"game_day": "2026-12-10"}).json()["games"][0]
    assert g["away_implied"] is None and g["home_implied"] is None and g["total"] is None


def test_nba_refresh_fetches_odds_for_the_default_day_then_builds_a_market_run(dbs, monkeypatch):
    from fp import nba_db, pipeline
    from fp.ingest import nba_espn, nba_rotowire
    from fp.model import nba_project
    calls = []

    def schedule(con, center, back=2, ahead=6):
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES "
                    "('2026-12-11_SAS_BOS', '2026-12-11', '2026-12-12T01:00:00Z', 'SAS', 'BOS', 'scheduled')")
        con.commit()
        return 1
    monkeypatch.setattr(nba_espn, "fetch_schedule", schedule)
    monkeypatch.setattr(nba_rotowire, "save", lambda con, got, game_day=None, now=None:
                        calls.append(("odds", game_day)) or {"props": 0, "unmatched": 0})
    monkeypatch.setattr(nba_project, "build_market_run", lambda con, game_day:
                        calls.append(("run", game_day)) or 42)
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    assert pipeline.run_nba(log=lambda *a: None) == 42
    assert calls == [("odds", "2026-12-11"), ("run", "2026-12-11")]
    st = pipeline.status("nba")
    assert st["last_error"] is None and st["last_ok"] and st["game_day"] == "2026-12-11"


def test_nba_refresh_still_builds_a_run_when_odds_fail(dbs, monkeypatch):
    from fp import pipeline
    from fp.ingest import nba_rotowire
    from fp.model import nba_project

    def blocked(asked):
        raise RuntimeError("RotoWire blocked automated access (HTTP 403)")
    monkeypatch.setattr(nba_rotowire, "download", blocked)
    monkeypatch.setattr(nba_project, "build_market_run", lambda con, game_day: 5)
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    assert pipeline.run_nba(log=lambda *a: None) == 5  # props saved by an earlier refresh still project
    assert "rotowire nba odds" in pipeline.status("nba")["last_error"]


# --------------------------------------------------------------------------- #9 DK salaries and slates
def _dk_day(nba):
    """Two Classic slates on 2026-12-10 (8:00pm ET tips) and one import on the 9th, seeded through SQL."""
    from fp import nba_db
    con = nba_db.connect(nba)
    con.executemany("INSERT INTO players (player_id, full_name, search_name, team) VALUES (?,?,?,?)",
                    [("p1", "Ann Guard", "ann guard", "MIA"), ("p2", "Bo Center", "bo center", "ORL")])
    con.executemany("INSERT INTO dk_slates (draft_group_id, game_day, label, source, games, start_utc, fetched_at)"
                    " VALUES (?,?,?,?,?,?,?)", [
                        (500, "2026-12-10", "Main", "lobby", 2, "2026-12-11T00:00:00Z", "2026-12-10T15:00:00Z"),
                        (501, "2026-12-10", "Turbo", "lobby", 1, "2026-12-11T00:00:00Z", "2026-12-10T15:00:00Z"),
                        (-9, "2026-12-09", "Imported", "import", 1, "2026-12-10T00:30:00Z", "2026-12-09T15:00:00Z")])
    rows = [
        (500, 1, "p1", "Ann Guard", "PG/SG", "PG/SG/G/UTIL", 7400, "MIA", "ORL", "2026-12-10_MIA_ORL", "Q"),
        (500, 2, "p2", "Bo Center", "C", "C/UTIL", 6000, "ORL", "MIA", "2026-12-10_MIA_ORL", ""),
        (500, 3, None, "Cy Unknown", "SF/PF", "SF/PF/F/UTIL", 3000, "DEN", "LAL", "2026-12-10_LAL_DEN", ""),
        (501, 11, "p1", "Ann Guard", "PG/SG", "PG/SG/G/UTIL", 7400, "MIA", "ORL", "2026-12-10_MIA_ORL", "Q"),
        (-9, 21, None, "Old Guy", "PG", "PG/G/UTIL", 5000, "BOS", "NYK", "2026-12-09_BOS_NYK", ""),
    ]
    con.executemany("""INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position,
                       roster_positions, salary, team, opp, game_id, game_day, tip_utc, dk_avg_pts, dk_status,
                       fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,'2026-12-10T15:00:00Z')""",
                    [r[:10] + (r[9][:10], "2026-12-11T00:00:00Z", r[10]) for r in rows])
    con.commit()
    con.close()


def test_slates_of_a_game_day_biggest_first_with_a_default(client, dbs):
    _dk_day(dbs[1])
    j = client.get("/api/nba/slates", params={"game_day": "2026-12-10"}).json()
    assert j["game_day"] == "2026-12-10" and j["blocked"] is None
    got = [(s["draft_group_id"], s["label"], s["source"], s["games"], s["players"], s["matched"], s["default"])
           for s in j["slates"]]
    assert got == [(500, "Main", "lobby", 2, 3, 2, True), (501, "Turbo", "lobby", 1, 1, 1, False)]
    s = j["slates"][0]
    assert s["start_utc"] == "2026-12-11T00:00:00Z" and s["locked"] in (True, False)
    j9 = client.get("/api/nba/slates", params={"game_day": "2026-12-09"}).json()
    assert [x["draft_group_id"] for x in j9["slates"]] == [-9]
    assert client.get("/api/nba/slates", params={"game_day": "2026-12-12"}).json()["slates"] == []
    assert client.get("/api/nba/slates", params={"game_day": "bad"}).status_code == 400


def test_default_slate_skips_a_slate_that_has_finished(client, dbs):
    _dk_day(dbs[1])
    from fp import nba_db
    con = nba_db.connect(dbs[1])
    con.execute("UPDATE dk_salaries SET tip_utc='2020-01-01T00:00:00Z' WHERE draft_group_id=500")
    # 501 tips in the future whatever today's date is (it used to rely on 2026-12-10 not having passed yet)
    con.execute("UPDATE dk_salaries SET tip_utc='2099-01-01T00:00:00Z' WHERE draft_group_id=501")
    con.execute("UPDATE dk_slates SET start_utc='2099-01-01T00:00:00Z' WHERE draft_group_id=501")
    con.commit()
    con.close()
    sl = client.get("/api/nba/slates", params={"game_day": "2026-12-10"}).json()["slates"]
    by = {s["draft_group_id"]: s for s in sl}
    assert by[500]["locked"] and by[500]["finished"] and not by[500]["default"]
    assert by[501]["default"]


def test_salaries_of_a_slate_with_roster_positions(client, dbs):
    _dk_day(dbs[1])
    j = client.get("/api/nba/salaries", params={"game_day": "2026-12-10", "draft_group_id": 500}).json()
    assert j["draft_group_id"] == 500 and sorted(j["game_ids"]) == ["2026-12-10_LAL_DEN", "2026-12-10_MIA_ORL"]
    ann = next(r for r in j["rows"] if r["name"] == "Ann Guard")
    assert {k: ann[k] for k in ("player_id", "team", "position", "roster_positions", "salary", "dk_status",
                                "game_id")} == {
        "player_id": "p1", "team": "MIA", "position": "PG/SG", "roster_positions": "PG/SG/G/UTIL",
        "salary": 7400, "dk_status": "Q", "game_id": "2026-12-10_MIA_ORL"}
    assert j["unmatched"] == [{"name": "Cy Unknown", "team": "DEN"}]
    assert client.get("/api/nba/salaries", params={"game_day": "2026-12-09", "draft_group_id": 500}
                      ).status_code == 404


def test_import_dk_salary_csv_for_nba(client, dbs, monkeypatch):
    from pathlib import Path
    from fp.ingest import nba_draftkings
    monkeypatch.setattr(nba_draftkings, "RAW", dbs[1].parent / "raw")  # keep test imports out of data/raw
    text = (Path(__file__).parent / "fixtures" / "nba" / "dk_nba_salaries_158098.csv").read_bytes()
    r = client.post("/api/nba/slates/import", params={"label": "DKSalaries"}, content=text,
                    headers={"Content-Type": "text/csv"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["game_day"] == "2026-12-10" and j["rows"] == 141 and j["games"] == 4 and j["label"] == "DKSalaries"
    sl = client.get("/api/nba/slates", params={"game_day": "2026-12-10"}).json()["slates"]
    assert [(s["draft_group_id"], s["source"], s["players"]) for s in sl] == [(j["draft_group_id"], "import", 141)]
    bad = client.post("/api/nba/slates/import", content=b"a,b\n1,2\n", headers={"Content-Type": "text/csv"})
    assert bad.status_code == 400 and "salary CSV" in bad.json()["detail"]
    assert client.post("/api/nba/slates/import", content=b"  ").status_code == 400


def test_a_dk_block_during_refresh_is_reported_plainly(client, dbs, monkeypatch):
    from fp import pipeline
    from fp.ingest import nba_draftkings

    def blocked(game_day, locked, pace=1.0):
        raise nba_draftkings.DraftKingsBlocked(nba_draftkings.BLOCKED_MSG)
    monkeypatch.setattr(nba_draftkings, "download", blocked)
    monkeypatch.setitem(pipeline.status("nba"), "dk_blocked", None)
    monkeypatch.setitem(pipeline.status("nba"), "last_ok", None)
    pipeline.run_nba("2026-12-10", log=lambda *a: None)
    st = client.get("/api/status", params={"sport": "nba"}).json()
    assert nba_draftkings.BLOCKED_MSG in st["last_error"]
    j = client.get("/api/nba/slates", params={"game_day": "2026-12-10"}).json()
    assert j["blocked"] == nba_draftkings.BLOCKED_MSG and j["slates"] == []
    # #9 review fix: a block alone is not a failed refresh, so "last updated" still moves forward
    assert pipeline.status("nba").get("last_ok") is not None and "failed" not in st["last_error"]


def test_nba_import_answers_503_when_the_database_is_busy(client, dbs, monkeypatch):
    import sqlite3
    from fp.ingest import nba_draftkings

    def busy(con, text, label=None, now=None):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(nba_draftkings, "import_salary_csv", busy)
    r = client.post("/api/nba/slates/import", content=b"Position,Name\nPG,X\n", headers={"Content-Type": "text/csv"})
    assert r.status_code == 503 and "busy" in r.json()["detail"]
