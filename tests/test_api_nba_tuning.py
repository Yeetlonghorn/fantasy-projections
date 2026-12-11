"""NBA #14 part B: per-stat rate settings fitted on box-score history (ADR 0016), read through
GET /api/nba/backtest/tuning over a seeded NBA database (fp.model.nba_tuning)."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from fp import db

NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)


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


def game(con, day, season_type=2):
    from fp import nba_db
    gid = "%s_AAA_BBB" % day
    if con.execute("SELECT 1 FROM games WHERE game_id = ?", (gid,)).fetchone() is None:
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status, season, "
                    "season_type) VALUES (?,?,?,?,?,?,?,?)",
                    (gid, day, day + "T19:00:00Z", "AAA", "BBB", "final", nba_db.season_of(day), season_type))
    return gid


def box(con, day, pid, minutes, pts=0, reb=0, ast=0, played=1, season_type=2):
    gid = game(con, day, season_type)
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                "pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, "e" + pid, pid, "Player " + pid, "AAA", 0, played, minutes if played else None,
                 pts, reb, ast, 0, 0, 0, 0))


def tuned(con, now=NOW):
    from fp.model import nba_tuning
    con.commit()
    return nba_tuning.tune(con, now=now)


def get(client):
    r = client.get("/api/nba/backtest/tuning")
    assert r.status_code == 200, r.text
    return r.json()


def test_before_any_tuning_the_page_gets_null(client):
    assert get(client) == {"tuned_at": None}


DAY = "2026-12-05"


def seed_fidelity(con):
    for pid, pos in (("p1", "PG"), ("p2", "PG/SG"), ("p3", "SG/SF"), ("p4", "SG"), ("p5", None), ("p6", "C")):
        player(con, pid, pos)
    box(con, "2025-01-10", "p1", 30, 20, 5, 5)
    box(con, "2026-01-10", "p1", 32, 10, 8, 2)
    box(con, "2026-11-20", "p1", 28, 14, 3, 9)
    box(con, "2025-02-10", "p2", 20, 4, 4, 4)
    box(con, "2026-11-21", "p2", 25, 12, 6, 1)
    box(con, "2026-11-22", "p4", 22, 9, 2, 3)
    box(con, "2023-01-10", "p6", 30, 30, 10, 10)          # 4 seasons back: outside the window
    box(con, "2026-10-01", "p5", 10, 50, 50, 50, season_type=1)   # preseason: not counted
    box(con, "2026-11-23", "p5", 0, played=0)
    box(con, DAY, "p3", 30, 40, 9, 9)                    # on the day: must not feed its own day
    box(con, DAY, "p1", 30, 40, 9, 9)


def rp(hl, decay, k, **per_stat):
    from fp import nba_db
    out = {s: {"half_life": hl, "season_decay": decay, "shrinkage": k} for s in nba_db.STATS}
    for s, v in per_stat.items():
        out[s] = {"half_life": v[0], "season_decay": v[1], "shrinkage": v[2]}
    return {"rate_params": out}


@pytest.mark.parametrize("settings", [
    rp(None, 0.5, 150.0), rp(None, 0.0, 0.0), rp(1.0, 0.5, 0.0), rp(3.0, 1.0, 40.0),
    rp(17.0, 0.5, 25.0, reb=(None, 0.0, 300.0), ast=(2.0, 0.9, 0.0), stl=(46.0, 0.8, 250.0)),
])
def test_rates_used_equal_the_live_player_rates(nba, settings):
    from fp.model import nba_rates, nba_tuning
    seed_fidelity(nba)
    nba.commit()
    ids = [r[0] for r in nba.execute("SELECT player_id FROM players")]
    want = nba_rates.player_rates(nba, DAY, settings, ids)
    got = nba_tuning.rates_on(nba, DAY, settings)
    sources = set()
    for pid in ids:
        assert got[pid]["rate_source"] == want[pid]["rate_source"], pid
        sources.add(got[pid]["rate_source"])
        if want[pid]["rates"] is None:
            assert got[pid]["rates"] is None
        else:
            for s, v in want[pid]["rates"].items():
                assert got[pid]["rates"][s] == pytest.approx(v, rel=1e-9, abs=1e-12), (pid, s)
    if settings["rate_params"]["pts"]["season_decay"] == 0.5:
        assert sources == {"history", "position", "league"}


def seed_two_players(con):
    """History in 2023-24 (A rate 1.0, B rate 2.0 pts/min), then two days of 2024-25: a noisy first day, then the
    evaluated second day that matches the old history. Day 1 is skipped by this-season-only weights (no data yet),
    so it is dropped for every candidate: only day 2 (two rows) is scored."""
    player(con, "A", "PG")
    player(con, "B", "PG")
    box(con, "2024-01-10", "A", 10, 10)
    box(con, "2024-01-10", "B", 10, 20)
    box(con, "2024-12-01", "A", 10, 30)
    box(con, "2024-12-01", "B", 10, 0)
    box(con, "2024-12-02", "A", 10, 10)
    box(con, "2024-12-02", "B", 10, 20)


def setup(results, name):
    return [x for x in results["setups"] if x["name"] == name][0]


# seed_two_players, day 2 with the pre-ADR-0016 rates (no recency, decay .5, shrinkage 150):
# PG pool (A + B) = (30 + .5 x 30) / (20 + .5 x 20) = 1.5 pts/min.
# A: (30 + .5 x 10 + 150 x 1.5) / (10 + .5 x 10 + 150) x 10 min = 2600/165 vs 10 -> error 950/165
# B: (0 + .5 x 20 + 150 x 1.5) / 165 x 10 = 2350/165 vs 20 -> error 950/165
PREVIOUS_MAE = 950 / 165


def test_previous_rates_by_hand_numbers_and_the_shape(nba, client):
    seed_two_players(nba)
    tuned(nba)
    out = get(client)
    res = out["results"]
    assert out["tuned_at"] == "2026-12-10T12:00:00Z"
    # day 1 is dropped: this-season-only grid points have no pool yet; day 2 has two rows
    assert res["rows"] == 2 and res["days"] == 1 and res["seasons"] == [2025]
    assert [x["name"] for x in res["setups"]] == ["current", "previous", "shared", "shared_recency", "per_stat",
                                                  "per_stat_recency"]
    prev = setup(res, "previous")
    assert prev["dk_mae"] == pytest.approx(PREVIOUS_MAE)
    assert prev["dk_bias"] == pytest.approx(0.0)
    assert setup(res, "current")["paired"] == {"diff": 0.0, "se": 0.0}
    assert set(prev["folds"]) == {"2025"} and prev["folds"]["2025"]["pts"] == {
        "half_life": None, "season_decay": 0.5, "shrinkage": 150.0}
    assert sum(x["bootstrap_best"] for x in res["setups"]) == pytest.approx(1.0)
    assert [x["stat"] for x in res["per_stat"]] == ["pts", "reb", "ast", "fg3m", "stl", "blk", "tov"]
    assert set(res["fitted"]) == set(res["current"]) and res["recommendation"]
    assert out["params"]["current"] == res["current"]


def test_current_is_the_owners_saved_settings(nba, client):
    seed_two_players(nba)
    nba.commit()
    assert client.put("/api/nba/settings", json=rp(None, 0.5, 150.0)).status_code == 200
    tuned(nba)
    res = get(client)
    cur = setup(res["results"], "current")
    assert cur["dk_mae"] == pytest.approx(PREVIOUS_MAE)          # the same settings as 'previous'
    assert res["params"]["current"]["pts"] == {"half_life": None, "season_decay": 0.5, "shrinkage": 150.0}


def test_saved_settings_off_the_grid_are_added_to_it(nba, client):
    seed_two_players(nba)
    nba.commit()
    client.put("/api/nba/settings", json=rp(13.0, 0.55, 33.0))
    tuned(nba)
    res = get(client)
    assert 13.0 in res["params"]["half_lives"] and 0.55 in res["params"]["season_decays"]
    assert 33.0 in res["params"]["shrinkages"]
    assert setup(res["results"], "current")["folds"]["2025"]["ast"] == {
        "half_life": 13.0, "season_decay": 0.55, "shrinkage": 33.0}


def test_each_season_is_scored_by_settings_fitted_on_the_others(nba, client):
    """Two evaluation seasons: a stat whose rate only matches the season it is scored on must not be fitted there."""
    player(nba, "A", "PG")
    player(nba, "B", "PG")
    box(nba, "2024-01-10", "A", 10, 10)
    box(nba, "2024-01-10", "B", 10, 10)
    for d in ("2024-11-01", "2024-11-02", "2024-11-03"):
        box(nba, d, "A", 10, 10)
        box(nba, d, "B", 10, 10)
    for d in ("2025-11-01", "2025-11-02", "2025-11-03"):
        box(nba, d, "A", 10, 30)
        box(nba, d, "B", 10, 0)
    tuned(nba)
    res = get(client)["results"]
    assert res["seasons"] == [2025, 2026]
    ps = setup(res, "per_stat")["folds"]
    assert set(ps) == {"2025", "2026"}
    by = setup(res, "per_stat")["by_season"]
    assert by["2025"]["n"] + by["2026"]["n"] == res["rows"]


def test_recent_minutes_use_this_season_only(nba, client):
    player(nba, "X", "PG")
    box(nba, "2026-01-10", "X", 40, 8)           # last season: never in recent minutes
    box(nba, "2026-11-01", "X", 10, 2)
    box(nba, "2026-11-02", "X", 20, 4)
    box(nba, "2026-11-03", "X", 30, 6)
    box(nba, "2026-11-04", "X", 25, 5)
    tuned(nba)
    res = get(client)["results"]
    by_n = {r["n"]: r for r in res["recent_n"]}
    assert sorted(by_n) == [3, 5, 7, 10, 15]
    # rows with a game this season before them: 11-02 (pred 10 vs 20), 11-03 (15 vs 30), 11-04 (20 vs 25)
    for n in (3, 5, 7, 10, 15):
        assert by_n[n]["rows"] == 3 and by_n[n]["minutes_mae"] == pytest.approx(10.0)
    assert "no-props fill uses each player's minutes in the team's last 10 games" in res["recent_label"]
