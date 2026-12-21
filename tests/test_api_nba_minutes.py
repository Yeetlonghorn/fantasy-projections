"""NBA #6: implied minutes and the 240-minute fill, checked through the HTTP API over a seeded game day."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fp import db

DAY = "2026-12-10"
GAME = "2026-12-10_BOS_NYK"


@pytest.fixture()
def nba(tmp_path, monkeypatch):
    from fp import nba_db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    db.connect().close()
    return tmp_path / "nba.db"


@pytest.fixture()
def client(nba):
    from fp.api.app import app
    return TestClient(app)


# player_id, name, position, team, recent games (minutes, pts per game) -- every game also has reb = 0.15/min,
# ast = 0.1/min (rounded), 1 three, 1 steal, 0 blocks, 2 turnovers.
ROSTER = [
    ("S1", "Star Prop", "PG", "NYK", [(36, 27)] * 5),        # pts prop at his usual rate -> ~36 implied minutes
    ("R1", "Rookie Prop", "SG", "NYK", []),                  # pts prop, no history: position (SG) rates
    ("N1", "Nyk Wing", "SG", "NYK", [(30, 15)] * 5),
    ("N2", "Nyk Forward", "SF", "NYK", [(28, 12)] * 5),
    ("N3", "Nyk Big", "C", "NYK", [(26, 12)] * 5),
    ("N4", "Nyk Bench", "PF", "NYK", [(22, 8)] * 5),
    ("N5", "Nyk Guard", "PG", "NYK", [(18, 6)] * 5),
    ("N6", "Nyk Deep", "SF", "NYK", [(10, 3)] * 5),
    ("B1", "Bos One", "PG", "BOS", [(20, 10)] * 5),         # BOS: only three players with history ->
    ("B2", "Bos Two", "SF", "BOS", [(20, 10)] * 5),         # 60 recent minutes cannot reach 240 under the cap
    ("B3", "Bos Three", "C", "BOS", [(20, 10)] * 5),
    ("B9", "Bos Unknown", "PF", "BOS", []),                  # no history, no props: no projection
    ("M1", "Mia Idle", "SF", "MIA", [(30, 15)] * 5),         # team not playing today
]


def _seed(path, extra_props=(), extra_roster=(), setup=None):
    from fp import nba_db
    roster = ROSTER + list(extra_roster)
    con = nba_db.connect(path)
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) "
                    "VALUES (?,?,?,?,?,?)",
                    [(p, n, n.lower(), pos, t, "Active") for p, n, pos, t, _ in roster])
    hist_days = ["2026-12-0%d" % d for d in range(1, 6)]
    games = [(GAME, DAY, "BOS", "NYK", 2027, 2, "scheduled")]
    for d in hist_days:
        games += [(d + "_BOS_NYK", d, "BOS", "NYK", 2027, 2, "final"), (d + "_MIA_ORL", d, "MIA", "ORL", 2027, 2, "final")]
    con.executemany("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,?,?,?,?,?)", games)
    box = []
    for p, n, pos, team, hist in roster:
        for d, (mins, pts) in zip(hist_days, hist):
            gid = d + ("_MIA_ORL" if team == "MIA" else "_BOS_NYK")
            box.append((gid, "e" + p, p, n, team, mins, pts, round(0.15 * mins), round(0.1 * mins), 1, 1, 0, 2))
    con.executemany(
        "INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, pts, reb,"
        " ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,1,?,?,?,?,?,?,?,?)", box)
    props = [("S1", "pts", 26.5), ("R1", "pts", 10.5)] + list(extra_props)
    con.executemany(
        "INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, team, market, book, line, over_price,"
        " under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [("2026-12-10T17:00:00+00:00", DAY, GAME, p, p, None, m, "fanduel", line, -110, -110) for p, m, line in props])
    con.executemany(
        "INSERT INTO team_totals (game_id, team, book, fetched_at, line, over_price, under_price) VALUES (?,?,?,?,?,?,?)",
        [(GAME, "NYK", "fanduel", "2026-12-10T17:00:00+00:00", 115.5, -110, -110),
         (GAME, "BOS", "fanduel", "2026-12-10T17:00:00+00:00", 108.5, -110, -110)])
    con.commit()
    if setup is not None:
        setup(con)
        con.commit()
    from fp.model import nba_project
    run_id = nba_project.build_market_run(con, DAY)
    con.close()
    return run_id


def _get(client):
    r = client.get("/api/nba/projections", params={"game_day": DAY})
    assert r.status_code == 200, r.text
    j = r.json()
    return j, {r["player_id"]: r for r in j["rows"]}, {t["team"]: t for t in j["teams"]}


def test_every_player_with_recent_minutes_on_a_playing_team_is_projected(client, nba):
    assert _seed(nba) is not None
    _, rows, _ = _get(client)
    assert set(rows) == {"S1", "R1", "N1", "N2", "N3", "N4", "N5", "N6", "B1", "B2", "B3"}
    for pid in ("N1", "N2", "N3", "N4", "N5", "N6", "B1", "B2", "B3"):
        r = rows[pid]
        assert r["minutes_source"] == "fill" and r["minutes"] > 0
        assert all(r[s] is not None for s in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov"))
        assert r["market_share"] == 0


def test_nyk_minutes_sum_to_target_and_team_rows(client, nba):
    _seed(nba)
    j, rows, teams = _get(client)
    nyk = teams["NYK"]
    assert nyk["target_minutes"] >= 240 and nyk["game_id"] == GAME
    assert nyk["minutes_sum"] == pytest.approx(nyk["target_minutes"], abs=0.5)
    assert sum(r["minutes"] for r in rows.values() if r["team"] == "NYK") == pytest.approx(nyk["minutes_sum"])
    assert nyk["market_minutes"] == pytest.approx(rows["S1"]["minutes"] + rows["R1"]["minutes"])
    assert nyk["flag"] is None
    assert nyk["implied_points"] == pytest.approx(115.5, abs=0.5)
    assert nyk["fill_scale"] > 0 and nyk["points_scale"] > 0
    assert set(teams) == {"NYK", "BOS"}


def _old_fill(monkeypatch):
    # Runs before ADR 0023: settings without starter_minutes / fill_flag_factor keep the 1.5x / 40 fill cap.
    from fp import nba_db
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "starter_minutes")
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "fill_flag_factor")
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028


def test_bos_without_the_cap_goes_to_48_and_flags_players_past_1_5x(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    # ADR 0023: no 1.5x cap; the three BOS fill players go to the 48-minute limit (144 of 241.5, still flagged
    # short) and each is named in the flag.
    _seed(nba)
    _, rows, teams = _get(client)
    bos = teams["BOS"]
    assert bos["minutes_sum"] == pytest.approx(3 * 48.0, abs=0.01) and "capped at 144" in bos["flag"]
    assert "baseline" not in bos["flag"]   # the 1.5x flag is on the player's row, not the team's
    for pid in ("B1", "B2", "B3"):
        assert rows[pid]["minutes"] == pytest.approx(48.0)
        assert rows[pid]["minutes_flag"] == "48.0 min is 2.4x his 20.0-min baseline (flag above 1.5x)"


def test_bos_cannot_reach_target_is_flagged_and_capped(client, nba, monkeypatch):
    _old_fill(monkeypatch)
    _seed(nba)
    _, rows, teams = _get(client)
    bos = teams["BOS"]
    assert isinstance(bos["flag"], str) and bos["flag"]
    assert bos["minutes_sum"] < bos["target_minutes"] - 0.5
    for pid in ("B1", "B2", "B3"):
        assert rows[pid]["minutes"] <= 1.5 * 20 + 1e-9


def test_prop_players_keep_market_minutes_and_fill_players_move(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "points_fit", False)   # the fill before the points fit
    own = {"half_life": None, "season_decay": 0.5, "shrinkage": 0.0}   # own rate: implied = 36 by hand
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "rate_params", {s: own for s in nba_db.STATS})
    _seed(nba)
    _, rows, _ = _get(client)
    s1 = dict(rows["S1"])
    n1 = rows["N1"]["minutes"]
    assert s1["minutes_source"] == "props"
    assert s1["implied_minutes"] == pytest.approx(36, abs=1.0)
    assert rows["N1"]["implied_minutes"] is None
    # Seed again with one more NYK fill player: props players unchanged, fill players get fewer minutes.
    from fp import nba_db
    other = nba.with_name("nba2.db")
    monkeypatch.setattr(nba_db, "DB_PATH", other)
    _seed(other, extra_roster=[("N7", "Nyk Extra", "PF", "NYK", [(24, 10)] * 5)])
    _, rows2, _ = _get(client)
    assert rows2["S1"]["minutes"] == pytest.approx(s1["minutes"])
    assert rows2["S1"]["implied_minutes"] == pytest.approx(s1["implied_minutes"])
    assert rows2["N1"]["minutes"] < n1
    assert "N7" in rows2


def test_rookie_with_prop_gets_position_rates(client, nba):
    _seed(nba)
    _, rows, _ = _get(client)
    r1 = rows["R1"]
    assert r1["minutes_source"] == "props-position"
    assert all(r1[s] is not None for s in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov"))
    assert 0 < r1["market_share"] < 1
    assert r1["sources"]["pts"] == "market" and r1["sources"]["reb"] == "fill"


def test_player_without_minutes_in_team_last_ten_games_is_not_projected(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    # O1 played for NYK only on Oct 30, before NYK's last 10 final games (Nov 20-24, Dec 1-5): no fill.
    def setup(con):
        con.executemany("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                        "VALUES (?,?,'BOS','NYK',2027,2,'final')",
                        [("2026-11-%d_BOS_NYK" % d, "2026-11-%d" % d) for d in range(20, 25)])
        con.execute("INSERT INTO players (player_id, full_name, search_name, position, team, status) "
                    "VALUES ('O1','Old Hist','old hist','SF','NYK','Active')")
        con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES ('2026-10-30_BOS_NYK','2026-10-30','BOS','NYK',2027,2,'final')")
        con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, "
                    "minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES ('2026-10-30_BOS_NYK','eO1','O1','Old Hist',"
                    "'NYK',1,1,25,10,3,2,1,0,0,1)")
    _seed(nba, setup=setup)
    _, rows, _ = _get(client)
    assert "O1" not in rows and "N1" in rows


def test_stale_prior_season_minutes_do_not_drag_a_prop_player(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "points_fit", False)   # implied minutes before the points fit
    # W1's only box scores are 6-minute games from the previous season; his pts prop implies ~40 minutes.
    def setup(con):
        for d in range(1, 6):
            gid = "2026-03-0%d_BOS_NYK" % d
            con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                        "VALUES (?,?,?,?,2026,2,'final')", (gid, "2026-03-0%d" % d, "BOS", "NYK"))
            con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, "
                        "minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,'eW1','W1','Wing Ware','NYK',1,1,"
                        "6,3,1,0,0,0,0,0)", (gid,))
    _seed(nba, extra_props=[("W1", "pts", 20.5)],
          extra_roster=[("W1", "Wing Ware", "C", "NYK", [])], setup=setup)
    _, rows, _ = _get(client)
    w1 = rows["W1"]
    assert w1["recent_minutes"] is None
    assert w1["minutes"] == pytest.approx(w1["implied_minutes"]) and w1["minutes"] > 30
    assert w1["minutes_source"] == "props-thin"


def test_team_recent_minutes_divide_by_games_found_not_five(client, nba):
    # NYK has only 2 final games this season: N1's 30 minutes per game stays 30, not 30*2/5.
    def setup(con):
        for d in ("2026-12-03", "2026-12-04", "2026-12-05"):
            con.execute("DELETE FROM box_scores WHERE game_id=?", (d + "_BOS_NYK",))
            con.execute("DELETE FROM games WHERE game_id=?", (d + "_BOS_NYK",))
    _seed(nba, setup=setup)
    _, rows, _ = _get(client)
    assert rows["N1"]["recent_minutes"] == pytest.approx(30.0)


def test_opening_night_falls_back_to_recent_minutes_of_any_season(client, nba):
    # NYK has no final game in the game day's season: pool = players with recent minutes from any season.
    def setup(con):
        con.execute("UPDATE games SET season=2026 WHERE status='final' AND game_id LIKE '%_BOS_NYK'")
    _seed(nba, setup=setup)
    _, rows, _ = _get(client)
    assert rows["N1"]["minutes_source"] == "fill" and rows["N1"]["recent_minutes"] == pytest.approx(30.0)
    assert rows["B1"]["minutes_source"] == "fill"


def test_traded_player_without_props_gets_old_team_minutes_times_traded_factor(client, nba):
    # T1 is now on NYK, but every box row is for BOS (Owner 2026-12-11: old team's minutes x 0.75).
    def setup(con):
        con.execute("UPDATE box_scores SET team='BOS' WHERE player_id='T1'")
    _seed(nba, extra_roster=[("T1", "Traded Guy", "SG", "NYK", [(25, 10)] * 5)], setup=setup)
    _, rows, _ = _get(client)
    t1 = rows["T1"]
    assert t1["minutes_source"] == "fill" and t1["minutes"] > 0
    assert t1["recent_minutes"] == pytest.approx(25 * 0.75) and "N1" in rows


def test_traded_player_without_props_gets_no_fill_under_the_old_settings(client, nba, monkeypatch):
    # Runs stored before 2026-12-11 have no traded_factor: he waits until he plays for his new team.
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "traded_factor", None)
    def setup(con):
        con.execute("UPDATE box_scores SET team='BOS' WHERE player_id='T1'")
    _seed(nba, extra_roster=[("T1", "Traded Guy", "SG", "NYK", [(25, 10)] * 5)], setup=setup)
    _, rows, _ = _get(client)
    assert "T1" not in rows and "N1" in rows


def test_fill_points_move_toward_team_implied_points_in_old_runs(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "points_fit", False)   # runs before ADR 0019
    _seed(nba)
    _, rows, teams = _get(client)
    nyk_pts = sum(r["pts"] for r in rows.values() if r["team"] == "NYK")
    ps = teams["NYK"]["points_scale"]
    # Unscaled fill pts = scaled / points_scale; the unscaled total must be farther from 115.5.
    prop_pts = rows["S1"]["pts"] + rows["R1"]["pts"]
    unscaled = prop_pts + (nyk_pts - prop_pts) / ps
    assert abs(nyk_pts - 115.5) <= abs(unscaled - 115.5) + 1e-9
    assert ps == pytest.approx(1.0, abs=0.15) and teams["NYK"]["flag"] is None


def test_points_fit_lands_team_points_on_the_team_total(client, nba):
    # ADR 0019: NYK's projected points equal its 115.5 team total; prop players keep their market pts.
    _seed(nba)
    _, rows, teams = _get(client)
    nyk = [r for r in rows.values() if r["team"] == "NYK"]
    t = teams["NYK"]
    assert t["implied_points"] == pytest.approx(115.5, abs=0.5)
    assert t["flag"] is None
    assert sum(r["pts"] for r in nyk) == pytest.approx(t["implied_points"], abs=0.05)
    assert all(r["minutes"] <= 48.0 + 1e-9 for r in nyk)
    assert sum(r["minutes"] for r in nyk) == pytest.approx(t["minutes_sum"])
    for p in ("S1", "R1"):
        assert rows[p]["sources"]["pts"] == "market"
    # fill players' whole line moves with minutes: reb / minutes is the player's rate, not scaled
    n1 = rows["N1"]
    assert n1["pts"] / n1["minutes"] == pytest.approx(15 / 30, rel=0.2)


def test_combo_only_player_is_fill_and_combo_minutes_reported(client, nba, monkeypatch):
    from fp import nba_db
    own = {"half_life": None, "season_decay": 0.5, "shrinkage": 0.0}   # own rates: hand number holds
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "rate_params", {s: own for s in nba_db.STATS})
    _seed(nba, extra_props=[("N1", "pts_reb", 22.5), ("S1", "pts_reb", 33.5)])
    _, rows, _ = _get(client)
    assert rows["N1"]["minutes_source"] == "fill" and rows["N1"]["implied_minutes"] is None
    assert rows["N1"]["market_share"] == 0
    assert rows["S1"]["minutes_source"] == "props"
    assert rows["S1"]["combo_minutes"] == pytest.approx(36, abs=3.0)


def test_team_recent_minutes_skip_missed_games_but_divide_by_at_least_five(client, nba):
    # ADR 0015: N9 played 3 of NYK's 5 games (30 each) -> 90 / 5 = 18 (fewer than 5 played: divide by 5);
    # Q1 played 1 game (20) -> 4, not 20. A player in every game keeps his real average (N1: 30).
    def setup(con):
        con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) "
                        "VALUES (?,?,?,?,?,?)", [("N9", "Nyk Back", "nyk back", "SF", "NYK", "Active"),
                                                 ("Q1", "Nyk Once", "nyk once", "C", "NYK", "Active")])
        for pid, days in (("N9", (3, 4, 5)), ("Q1", (2,))):
            for d in days:
                con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, "
                            "played, minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,'x','NYK',0,1,?,"
                            "8,3,2,1,0,0,1)", ("2026-12-0%d_BOS_NYK" % d, "e" + pid, pid, 30 if pid == "N9" else 20))
    _seed(nba, setup=setup)
    _, rows, _ = _get(client)
    assert rows["N9"]["recent_minutes"] == pytest.approx(18.0)
    assert rows["Q1"]["recent_minutes"] == pytest.approx(4.0)
    assert rows["N1"]["recent_minutes"] == pytest.approx(30.0)
