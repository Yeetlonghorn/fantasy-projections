"""NBA #7: who's OUT, checked through the HTTP API over a seeded game day (same seed as the #6 tests)."""
from __future__ import annotations

import datetime as dt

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


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    from fp import nba_status
    monkeypatch.setattr(nba_status, "today_et", lambda: DAY)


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


def _seed(path, extra_props=(), extra_roster=(), setup=None, lineups=(), sleeper=None, pulled=()):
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
    con.executemany(
        "INSERT INTO lineups (fetched_at, game_day, game_id, team, player_id, raw_name, position, starter, lineup, "
        "injury) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [("2026-12-10T17:00:00+00:00", DAY, GAME, team, pid, pid, "PG", starter, "expected", inj)
         for pid, team, starter, inj in lineups])
    for pid, inj in (sleeper or {}).items():
        con.execute("UPDATE players SET injury_status=? WHERE player_id=?", (inj, pid))
    for pid in pulled:
        con.execute("UPDATE props SET pulled_at='2026-12-10T18:00:00+00:00' WHERE player_id=?", (pid,))
    con.commit()
    if setup is not None:
        setup(con)
        con.commit()
    from fp.model import nba_project
    run_id = nba_project.build_market_run(con, DAY, now=dt.datetime(2026, 12, 10, 17, tzinfo=dt.timezone.utc))
    con.close()
    return run_id


def _get(client, run_id=None):
    params = {"game_day": DAY}
    if run_id is not None:
        params["run_id"] = run_id
    r = client.get("/api/nba/projections", params=params)
    assert r.status_code == 200, r.text
    j = r.json()
    return j, {r["player_id"]: r for r in j["rows"]}, {t["team"]: t for t in j["teams"]}


# X1 = NYK PG starter with 30 team-recent minutes; N8 = C with the same minutes as N5 (PG, 18).
X1 = ("X1", "Nyk Out Starter", "PG", "NYK", [(30, 14)] * 5)
N8 = ("N8", "Nyk Center Two", "C", "NYK", [(18, 6)] * 5)


def _variant(client, nba, monkeypatch, name, **kw):
    """Seed a second database with the given options and return (json, rows, teams) of its projections."""
    from fp import nba_db
    other = nba.with_name(name)
    monkeypatch.setattr(nba_db, "DB_PATH", other)
    _seed(other, **kw)
    return _get(client)


def test_out_starter_gets_zero_minutes_and_same_position_teammate_gains_more(client, nba):
    _seed(nba, extra_roster=[X1, N8], lineups=[("X1", "NYK", 1, "Out")])
    _, rows, teams = _get(client)
    x1 = rows["X1"]
    assert x1["minutes"] == 0 and x1["minutes_source"] == "out" and x1["mean"] == 0
    assert x1["status"] == "OUT" and x1["status_source"] == "rotowire" and x1["starter"] == "expected"
    assert x1["market_share"] is None and x1["implied_minutes"] is None and x1["pts"] is None
    # N5 (PG) and N8 (C) both have 18 recent minutes; the OUT player is a PG.
    assert rows["N5"]["minutes"] > rows["N8"]["minutes"]
    nyk = teams["NYK"]
    assert nyk["minutes_sum"] == pytest.approx(241.5, abs=0.5)
    assert nyk["out_minutes"] == pytest.approx(30.0)


def test_out_player_with_props_leaves_market_minutes_and_fill_players_absorb_them(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "points_fit", False)   # the fill before the points fit
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "starter_minutes")      # the capped fill before ADR 0023
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "fill_flag_factor")
    props = [("N1", "pts", 14.5)]
    _, base, bteams = _variant(client, nba, monkeypatch, "b.db", extra_props=props)
    _, rows, teams = _variant(client, nba, monkeypatch, "o.db", extra_props=props,
                              lineups=[("N1", "NYK", 0, "Out")])
    n1 = rows["N1"]
    assert n1["minutes"] == 0 and n1["minutes_source"] == "out" and n1["mean"] == 0
    assert all(n1[s] is None for s in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")) and n1["sources"] == {}
    assert bteams["NYK"]["market_minutes"] - teams["NYK"]["market_minutes"] == pytest.approx(
        base["N1"]["minutes"])
    assert rows["S1"]["minutes"] == pytest.approx(base["S1"]["minutes"])   # prop teammates unchanged
    fill = lambda rs: sum(r["minutes"] for r in rs.values() if r["team"] == "NYK" and r["minutes_source"] == "fill")
    # The fill players absorb them up to their caps (1.5x recent / 40 minutes), which bind here.
    room = sum(min(1.5 * r["recent_minutes"], 40.0) for r in rows.values()
               if r["team"] == "NYK" and r["minutes_source"] == "fill") - fill(base)
    assert fill(rows) - fill(base) == pytest.approx(min(base["N1"]["minutes"], room), abs=0.01)
    # The caps leave the team short of 241.5 here; that is flagged in words, never hidden.
    assert teams["NYK"]["minutes_sum"] < 241.5 - 0.5 and "capped" in teams["NYK"]["flag"]
    assert teams["NYK"]["out_minutes"] == pytest.approx(30.0)


def test_sleeper_fallback_and_non_out_statuses_change_nothing(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    _, base, _ = _variant(client, nba, monkeypatch, "b.db", extra_roster=[X1])
    _, out, teams = _variant(client, nba, monkeypatch, "s.db", extra_roster=[X1], sleeper={"X1": "Out"})
    assert out["X1"]["minutes"] == 0 and out["X1"]["status"] == "OUT" and out["X1"]["status_source"] == "sleeper"
    assert out["X1"]["starter"] is None and teams["NYK"]["out_minutes"] == pytest.approx(30.0)
    assert out["N1"]["minutes"] > base["N1"]["minutes"]
    _, gtd, _ = _variant(client, nba, monkeypatch, "g.db", extra_roster=[X1], sleeper={"X1": "GTD"})
    assert gtd["X1"]["status"] == "GTD" and gtd["X1"]["status_source"] == "sleeper"
    assert gtd["X1"]["minutes"] == pytest.approx(base["X1"]["minutes"]) and gtd["X1"]["minutes"] > 0
    assert gtd["N1"]["minutes"] == pytest.approx(base["N1"]["minutes"])
    _, ques, _ = _variant(client, nba, monkeypatch, "q.db", extra_roster=[X1], lineups=[("X1", "NYK", 1, "Ques")])
    assert ques["X1"]["status"] == "QUES" and ques["X1"]["status_source"] == "rotowire"
    assert ques["X1"]["minutes"] == pytest.approx(base["X1"]["minutes"])
    assert ques["N1"]["minutes"] == pytest.approx(base["N1"]["minutes"])


def test_pulled_props_are_reported_but_change_no_number(client, nba, monkeypatch):
    _, base, _ = _variant(client, nba, monkeypatch, "b.db")
    _, pulled, _ = _variant(client, nba, monkeypatch, "p.db", pulled=["S1"])
    assert pulled["S1"]["props_pulled_at"] == "2026-12-10T18:00:00+00:00" and base["S1"]["props_pulled_at"] is None
    assert pulled["S1"]["minutes"] == pytest.approx(base["S1"]["minutes"])
    assert pulled["S1"]["mean"] == pytest.approx(base["S1"]["mean"])
    assert pulled["N1"]["props_pulled_at"] is None


def test_an_earlier_runs_status_is_kept_after_the_lineups_change(client, nba):
    from fp import nba_db
    from fp.model import nba_project
    first = _seed(nba, extra_roster=[X1], lineups=[("X1", "NYK", 1, "Out")])
    con = nba_db.connect(nba)
    con.execute("UPDATE lineups SET injury=NULL WHERE player_id='X1'")
    con.commit()
    second = nba_project.build_market_run(con, DAY, now=dt.datetime(2026, 12, 10, 18, tzinfo=dt.timezone.utc))
    con.close()
    assert second != first
    _, old, _ = _get(client, run_id=first)
    _, new, _ = _get(client, run_id=second)
    assert old["X1"]["status"] == "OUT" and old["X1"]["minutes"] == 0
    assert new["X1"]["status"] is None and new["X1"]["minutes"] > 0


def test_traded_rotowire_starter_without_props_gets_fill_minutes(client, nba):
    def setup(con):
        con.execute("UPDATE box_scores SET team='BOS' WHERE player_id='T1'")
    _seed(nba, extra_roster=[("T1", "Traded Guy", "SG", "NYK", [(25, 10)] * 5)], setup=setup,
          lineups=[("T1", "NYK", 1, None)])
    _, rows, _ = _get(client)
    t1 = rows["T1"]
    assert t1["minutes_source"] == "fill" and t1["minutes"] > 0 and t1["recent_minutes"] == pytest.approx(25.0)
    assert t1["starter"] == "expected" and t1["status"] is None and t1["status_source"] == "rotowire"


def test_doubtful_takes_minutes_away_like_out_and_old_settings_keep_his_minutes(client, nba, monkeypatch):
    from fp import nba_db
    _, rows, teams = _variant(client, nba, monkeypatch, "d.db", extra_roster=[X1], lineups=[("X1", "NYK", 1, "Doubt")])
    x1 = rows["X1"]
    assert x1["status"] == "DOUBT" and x1["minutes"] == 0 and x1["minutes_source"] == "out" and x1["mean"] == 0
    assert teams["NYK"]["out_minutes"] == pytest.approx(30.0)
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "out_statuses", ["OUT"])   # runs before 2026-12-11
    _, old, _ = _variant(client, nba, monkeypatch, "d0.db", extra_roster=[X1], lineups=[("X1", "NYK", 1, "Doubt")])
    assert old["X1"]["status"] == "DOUBT" and old["X1"]["minutes"] > 0


def test_questionable_sit_chance_lowers_floor_but_not_dk_points_or_minutes(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    _, base, _ = _variant(client, nba, monkeypatch, "b.db", extra_roster=[X1])
    _, ques, _ = _variant(client, nba, monkeypatch, "q.db", extra_roster=[X1], lineups=[("X1", "NYK", 1, "Ques")])
    b, q = base["X1"], ques["X1"]
    assert q["minutes"] == pytest.approx(b["minutes"]) and q["mean"] == pytest.approx(b["mean"])
    assert q["p10"] == 0 and b["p10"] > 0            # a 50% chance he sits: the Floor is 0
    assert q["mean"] <= q["p90"] < b["p90"] and q["sd"] > b["sd"]   # Ceiling = his 80th percentile if he plays
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "sit_chance", False)       # runs before 2026-12-11
    _, old, _ = _variant(client, nba, monkeypatch, "q0.db", extra_roster=[X1], lineups=[("X1", "NYK", 1, "Ques")])
    assert old["X1"]["p10"] == pytest.approx(b["p10"]) and old["X1"]["sd"] == pytest.approx(b["sd"])


def test_players_endpoint_carries_status_starter_and_pulled(client, nba):
    _seed(nba, extra_roster=[X1], lineups=[("X1", "NYK", 1, "Out"), ("N1", "NYK", 1, "Ques")],
          sleeper={"N2": "GTD"}, pulled=["S1"])
    r = client.get("/api/nba/players", params={"game_day": DAY})
    assert r.status_code == 200
    rows = {x["player_id"]: x for x in r.json()["rows"]}
    assert (rows["X1"]["status"], rows["X1"]["status_source"], rows["X1"]["starter"], rows["X1"]["injury"]) == (
        "OUT", "rotowire", "expected", "Out")
    assert rows["N1"]["status"] == "QUES" and rows["N1"]["starter"] == "expected"
    assert rows["N2"]["status"] == "GTD" and rows["N2"]["status_source"] == "sleeper" and rows["N2"]["starter"] is None
    assert rows["S1"]["props_pulled_at"] == "2026-12-10T18:00:00+00:00" and rows["N1"]["props_pulled_at"] is None
    assert rows["N3"]["status"] is None and rows["N3"]["status_source"] is None


def test_past_game_day_ignores_sleeper_out_but_rotowire_out_still_applies(client, nba, monkeypatch):
    from fp import nba_status
    monkeypatch.setattr(nba_status, "today_et", lambda: "2026-12-12")
    _, rows, _ = _variant(client, nba, monkeypatch, "p.db", extra_roster=[X1, N8], sleeper={"X1": "Out"},
                          lineups=[("N8", "NYK", 1, "Out")])
    assert rows["X1"]["minutes"] > 0 and rows["X1"]["status"] is None
    assert rows["N8"]["minutes"] == 0 and rows["N8"]["status"] == "OUT"


def test_dtd_plays_three_times_in_four_so_his_median_stays_and_old_runs_keep_half(client, nba, monkeypatch):
    from fp import nba_db
    from fp.model import nba_simulate
    _, base, _ = _variant(client, nba, monkeypatch, "b.db", extra_roster=[X1])
    _, dtd, _ = _variant(client, nba, monkeypatch, "t.db", extra_roster=[X1], sleeper={"X1": "DTD"})
    assert dtd["X1"]["status"] == "DTD" and dtd["X1"]["mean"] == pytest.approx(base["X1"]["mean"])
    assert dtd["X1"]["p10"] == 0 and dtd["X1"]["p50"] > 0     # 25% sits: Floor 0, Median still a real game
    assert nba_simulate.play_chances(True)["DTD"] == 0.5        # runs stored with sit_chance = true (first table)
    assert nba_simulate.play_chances(False) == {} and nba_simulate.play_chances(None) == {}
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "sit_chance", True)
    _, old, _ = _variant(client, nba, monkeypatch, "t0.db", extra_roster=[X1], sleeper={"X1": "DTD"})
    assert old["X1"]["p50"] < dtd["X1"]["p50"]


# N9 = a second SF with N6's 10 team-recent minutes.
N9 = ("N9", "Nyk Deep Two", "SF", "NYK", [(10, 3)] * 5)


def test_a_rotowire_starter_without_props_fills_from_a_27_minute_baseline(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    # ADR 0023: spot starters average ~27 minutes whatever their recent minutes; a fill starter's baseline is at
    # least starter_minutes. N6 and N9 are the same player but for N6 starting.
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "points_fit", False)
    _seed(nba, extra_roster=[N9], lineups=[("N6", "NYK", 1, None)])
    _, rows, teams = _get(client)
    n6, n9 = rows["N6"], rows["N9"]
    assert n6["recent_minutes"] == pytest.approx(10.0) and n9["recent_minutes"] == pytest.approx(10.0)
    assert n6["minutes"] / n9["minutes"] == pytest.approx(2.7, abs=0.01)   # same group, baselines 27 vs 10
    assert n6["minutes_flag"].startswith("Spot starter: 10.0 team-recent min, fill baseline raised to 27")
    assert n9["minutes_flag"] is None or "Spot starter" not in n9["minutes_flag"]
    assert teams["NYK"]["flag"] is None or "Spot starter" not in teams["NYK"]["flag"]
    assert teams["NYK"]["minutes_sum"] == pytest.approx(241.5, abs=0.5)


def test_a_starter_with_no_minutes_at_all_joins_the_fill_at_the_baseline(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    # B9 has no history and no props: no projection unless he starts; starting, he joins the BOS fill.
    _seed(nba, lineups=[("B9", "BOS", 1, None)])
    _, rows, _ = _get(client)
    assert rows["B9"]["minutes_source"] == "fill" and rows["B9"]["minutes"] > 0
    assert rows["B9"]["recent_minutes"] is None
    assert rows["B9"]["minutes_flag"].startswith("Spot starter: no team-recent min")


def test_old_runs_have_no_starter_floor(client, nba, monkeypatch):
    from fp import nba_db
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "fill_fit", None)   # the fill before ADR 0028
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "points_fit", False)
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "starter_minutes")
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "fill_flag_factor")
    _seed(nba, extra_roster=[N9], lineups=[("N6", "NYK", 1, None)])
    _, rows, _ = _get(client)
    assert rows["N6"]["minutes"] == pytest.approx(rows["N9"]["minutes"])
