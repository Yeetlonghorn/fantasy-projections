"""NBA #13: daily backtest of the frozen pre-tip projections against box scores, checked through
GET /api/nba/backtest over a seeded NBA database (scored with nba_backtest.score_day)."""
from __future__ import annotations

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from fp import db

DAY = "2026-12-05"
GA, GB, GC, GD, GE = ("2026-12-05_BOS_NYK", "2026-12-05_MIA_ORL", "2026-12-05_DEN_LAL", "2026-12-05_PHX_SAC",
                      "2026-12-05_CHI_DET")
TIP_A = "2026-12-05T19:00:00Z"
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


def player(con, pid, name, team):
    from fp.names import search_name
    con.execute("INSERT INTO players (player_id, full_name, search_name, team) VALUES (?,?,?,?)",
                (pid, name, search_name(name), team))


def game(con, gid, tip, status="final", day=DAY, box_totals=True, away="AAA", home="BBB"):
    con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?)",
                (gid, day, tip, away, home, status))
    if box_totals:
        for t, o in ((away, home), (home, away)):
            con.execute("INSERT INTO team_box_scores (game_id, team, opp, periods, minutes, fetched_at) "
                        "VALUES (?,?,?,?,?,?)", (gid, t, o, 4, 240, "2026-12-06T00:00:00Z"))


def run(con, created, day=DAY, settings=None):
    return con.execute("INSERT INTO projection_runs (game_day, created_at, settings) VALUES (?,?,?)",
                       (day, created, settings)).lastrowid


def proj(con, rid, pid, gid, team, minutes, mean, p10=None, p50=None, p90=None, status=None, src="props",
         frozen=None):
    con.execute("INSERT INTO fp_projections (run_id, player_id, scoring, game_id, team, minutes, minutes_source, "
                "status, mean, p10, p50, p90, frozen_run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid, pid, "dk", gid, team, minutes, src, status, mean, p10, p50, p90, frozen))


def box(con, gid, pid, name, team, minutes, pts=0, reb=0, ast=0, played=1, espn=None):
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                "pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, espn or ("e" + str(pid)), pid, name, team, 0, played, minutes if played else None,
                 pts, reb, ast, 0, 0, 0, 0))


def score(con, day=DAY, now=NOW):
    from fp.model import nba_backtest
    con.commit()
    return nba_backtest.score_day(con, day, "live", now=now)


def get(client, **params):
    r = client.get("/api/nba/backtest", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def seed_day(con):
    """Game A scored (pre-tip run, '+00:00' created_at vs 'Z' tip); B has only a post-tip run; C has no tip time;
    D is not final; E is postponed."""
    for pid, n, t in (("P1", "Alpha One", "AAA"), ("P2", "Beta Two", "AAA"), ("P3", "Gamma Three", "BBB"),
                      ("P4", "Delta Four", "BBB"), ("P5", "Eps Five", "AAA"), ("P6", "Zeta Six", "BBB"),
                      ("PB", "Bee Bee", "AAA"), ("PC", "Cee Cee", "AAA")):
        player(con, pid, n, t)
    game(con, GA, TIP_A, away="AAA", home="BBB")
    game(con, GB, "2026-12-05T18:00:00Z")
    game(con, GC, None)
    game(con, GD, "2026-12-05T22:00:00Z", status="scheduled", box_totals=False)
    game(con, GE, "2026-12-05T22:00:00Z", status="postponed", box_totals=False)
    early = run(con, "2026-12-05T10:00:00+00:00", settings='{"k": 0}')
    proj(con, early, "P1", GA, "AAA", 99, 99, 1, 1, 1)  # superseded by the later pre-tip run
    pre = run(con, "2026-12-05T17:00:00+00:00", settings='{"k": 1}')
    proj(con, pre, "P1", GA, "AAA", 30, 30, 20, 29, 40, status="ACT")
    proj(con, pre, "P2", GA, "AAA", 20, 15, 8, 14, 24)
    proj(con, pre, "P3", GA, "BBB", 25, 20, 10, 18, 30)
    proj(con, pre, "P4", GA, "BBB", 0, 0, 0, 0, 0, status="OUT", src="out")
    proj(con, pre, "P5", GA, "AAA", 0, 0, 0, 0, 0, status="OUT", src="out")
    post = run(con, "2026-12-05T19:01:00+00:00")  # one minute after the tip: must be ignored
    proj(con, post, "P1", GA, "AAA", 50, 77, 70, 75, 80)
    proj(con, post, "PB", GB, "AAA", 30, 22, 10, 20, 30)
    box(con, GA, "P1", "Alpha One", "AAA", 34, pts=20, reb=10, ast=5)   # 20+12.5+7.5 + 1.5 DD = 41.5
    box(con, GA, "P2", "Beta Two", "AAA", 18, pts=10, reb=2, ast=2)     # 10+2.5+3 = 15.5
    box(con, GA, "P3", "Gamma Three", "BBB", 0, played=0)               # projected, did not play
    box(con, GA, "P5", "Eps Five", "AAA", 5, pts=2)                     # OUT but played: 2
    box(con, GA, "P6", "Zeta Six", "BBB", 12, pts=6)                    # played, no projection: 6
    box(con, GB, "PB", "Bee Bee", "AAA", 30, pts=20)
    box(con, GC, "PC", "Cee Cee", "AAA", 30, pts=20)
    con.commit()


def test_scores_only_the_frozen_pre_tip_run_with_exact_metrics(nba, client):
    seed_day(nba)
    day = score(nba)
    assert day is not None
    d = get(client)
    assert d["days_scored"] == 1 and d["proven"] is False
    one = d["days"][0]
    assert (one["games_scored"], one["games_skipped"], one["games_pending"]) == (1, 2, 1)
    assert one["run_ids"] == [2]            # the 17:00 run, not the 10:00 one, not the post-tip one
    assert one["settings"] == ['{"k": 1}']
    m = d["overall"]
    # E = P1, P2, P3, P5 (P4 is OUT and did not play: trivial row left out)
    assert m["n"] == 4
    assert m["minutes_mae"] == 9.0 and m["minutes_bias"] == 4.5 and m["minutes_rmse"] == 12.942
    assert m["dk_mae"] == 8.5 and m["dk_bias"] == 1.5 and m["dk_rmse"] == 11.581
    # C = P1 (above ceiling), P2 (inside), P3 (0 < Floor)
    assert m["coverage_n"] == 3 and m["coverage"] == 0.333
    assert m["below_floor"] == 0.333 and m["above_ceiling"] == 0.333 and m["below_p50"] == 0.333
    assert m["minutes_coverage_n"] == 3 and m["minutes_coverage"] == 0.667   # P3 projected 25 min, played 0
    assert m["dnp"] == 1 and m["out_played"] == 1
    assert m["unprojected"] == 1 and m["unprojected_minutes"] == 12.0
    assert m["unresolved"] == 0 and m["name_matched"] == 0
    rows = {r["player_id"]: r for r in get(client, game_day=DAY)["rows"]}
    assert rows["P1"]["act_dk"] == 41.5 and rows["P1"]["proj_dk"] == 30 and rows["P1"]["name"] == "Alpha One"
    assert rows["P3"]["act_dk"] == 0 and rows["P3"]["played"] == 0
    assert rows["P6"]["run_id"] is None and rows["P6"]["act_dk"] == 6
    assert "PB" not in rows and "PC" not in rows


def _mini_day(con, tip=TIP_A):
    for pid, n, t in (("P1", "Alpha One", "AAA"), ("P2", "Beta Two", "AAA")):
        player(con, pid, n, t)
    game(con, GA, tip)
    rid = run(con, "2026-12-05T17:00:00Z")
    return rid


def test_unmatched_box_row_is_resolved_by_name_and_unresolved_is_excluded(nba, client):
    rid = _mini_day(nba)
    proj(nba, rid, "P1", GA, "AAA", 30, 30, 20, 29, 40)
    proj(nba, rid, "P2", GA, "AAA", 20, 15, 8, 14, 24)
    box(nba, GA, None, "Alpha  One", "AAA", 34, pts=20, reb=10, ast=5, espn="e1")   # same search_name as P1
    box(nba, GA, None, "Somebody Else", "AAA", 15, pts=5, espn="e2")                # nobody's: P2 may be him
    score(nba)
    d = get(client, game_day=DAY)
    rows = {r["player_id"]: r for r in d["rows"]}
    assert rows["P1"]["resolved"] == "name" and rows["P1"]["act_dk"] == 41.5 and rows["P1"]["played"] == 1
    assert rows["P2"]["resolved"] == "unresolved"
    m = d["overall"]
    assert m["n"] == 1 and m["dk_mae"] == 11.5          # P2 is in no metric
    assert (m["name_matched"], m["unresolved"]) == (1, 1)
    assert m["unmatched_box"] == 1 and m["unmatched_minutes"] == 15.0
    assert nba.execute("SELECT COUNT(*) FROM player_aliases").fetchone()[0] == 0   # read only, no aliases written


def test_projected_player_without_box_row_and_no_unmatched_minutes_did_not_play(nba, client):
    rid = _mini_day(nba)
    proj(nba, rid, "P1", GA, "AAA", 30, 30, 20, 29, 40)
    box(nba, GA, "P2", "Beta Two", "AAA", 20, pts=10)
    score(nba)
    r = {x["player_id"]: x for x in get(client, game_day=DAY)["rows"]}["P1"]
    assert (r["resolved"], r["played"], r["act_dk"], r["act_minutes"]) == ("none", 0, 0, 0)


def test_base_dk_comes_from_a_pre_tip_salary_row_and_survives_a_rescore(nba, client):
    rid = _mini_day(nba)
    proj(nba, rid, "P1", GA, "AAA", 30, 30, 20, 29, 40)
    proj(nba, rid, "P2", GA, "AAA", 20, 15, 8, 14, 24)
    box(nba, GA, "P1", "Alpha One", "AAA", 34, pts=20, reb=10, ast=5)   # 41.5
    box(nba, GA, "P2", "Beta Two", "AAA", 18, pts=10, reb=2, ast=2)     # 15.5

    def salary(dk_id, pid, avg, fetched):
        nba.execute("INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, "
                    "roster_positions, salary, team, game_id, dk_avg_pts, fetched_at) VALUES "
                    "(1,?,?,?,?,?,?,?,?,?,?)", (dk_id, pid, pid, "PG", "PG/UTIL", 5000, "AAA", GA, avg, fetched))
    salary(1, "P1", 25.0, "2026-12-05T12:00:00+00:00")
    salary(2, "P1", 40.0, "2026-12-05T21:00:00Z")      # after the tip: includes the game
    salary(3, "P2", 40.0, "2026-12-05T21:00:00Z")      # only a post-tip row: no baseline
    score(nba)
    rows = {r["player_id"]: r for r in get(client, game_day=DAY)["rows"]}
    assert rows["P1"]["base_dk"] == 25.0 and rows["P2"]["base_dk"] is None
    m = get(client)["overall"]
    assert m["base_n"] == 1 and m["dk_mae_base"] == 16.5 and m["dk_mae_same"] == 11.5 and m["skill"] == 0.303
    nba.execute("UPDATE dk_salaries SET dk_avg_pts=99 WHERE dk_player_id=1")   # DK's average moves later
    score(nba)
    rows = {r["player_id"]: r for r in get(client, game_day=DAY)["rows"]}
    assert rows["P1"]["base_dk"] == 25.0


def test_rescoring_a_day_is_idempotent(nba, client):
    seed_day(nba)
    score(nba)
    first = get(client, game_day=DAY)
    score(nba)
    again = get(client, game_day=DAY)
    assert again["days_scored"] == 1 and again["rows"] == first["rows"] and again["overall"] == first["overall"]
    assert nba.execute("SELECT COUNT(*) FROM backtest_rows").fetchone()[0] == len(first["rows"])


def test_naive_and_offset_time_formats_compare_as_instants(nba, client):
    rid = nba.execute("INSERT INTO projection_runs (game_day, created_at) VALUES (?,?)",
                      (DAY, "2026-12-05 18:00:00")).lastrowid   # naive = UTC; before the 14:00-05:00 = 19:00Z tip
    for pid, n in (("P1", "Alpha One"),):
        player(nba, pid, n, "AAA")
    game(nba, GA, "2026-12-05T14:00:00-05:00")
    proj(nba, rid, "P1", GA, "AAA", 30, 30, 20, 29, 40)
    box(nba, GA, "P1", "Alpha One", "AAA", 30, pts=30)
    score(nba)
    assert get(client)["days"][0]["games_scored"] == 1


def test_label_counts_game_days_and_clears_at_ten(nba, client):
    seed_day(nba)
    score(nba)
    d = get(client)
    assert d["label"] == "Not proven yet: 1 of 10 game days" and d["proven_days"] == 10 and d["proven"] is False
    for i in range(9):
        nba.execute("INSERT INTO backtest_days (game_day, variant, scored_at, settings, run_ids, games_scored, "
                    "games_skipped, games_pending, metrics) VALUES (?,?,?,?,?,?,?,?,?)",
                    ("2026-11-%02d" % (i + 1), "live", "2026-12-10T00:00:00Z", None, "", 1, 0, 0, "{}"))
    nba.commit()
    d = get(client)
    assert d["days_scored"] == 10 and d["proven"] is True and d["label"] is None
    assert d["days"][0]["game_day"] == DAY and "rows" not in d     # newest first; rows only with game_day


def test_unknown_variant_is_an_error_to_score_and_empty_to_read(nba, client):
    from fp.model import nba_backtest
    with pytest.raises(ValueError):
        nba_backtest.score_day(nba, DAY, "nope", now=NOW)
    assert client.get("/api/nba/backtest", params={"variant": "nope"}).status_code == 400   # #14: unknown -> 400


def test_score_recent_scores_new_days_and_the_last_three(nba):
    from fp.model import nba_backtest
    seed_day(nba)
    nba.commit()
    assert nba_backtest.score_recent(nba, "2026-12-06", now=NOW) == [DAY]
    assert nba_backtest.score_recent(nba, DAY, now=NOW) == []    # today's games are not scored


def test_build_market_run_stores_settings_and_code_version(tmp_path, monkeypatch, nba):
    from fp import nba_status, pipeline
    from tests import test_api_nba_sim as sim
    monkeypatch.setattr(nba_status, "today_et", lambda: sim.DAY)
    sim._seed(tmp_path / "nba.db")
    rid = sim._run(tmp_path / "nba.db", sim.at(12))
    r = nba.execute("SELECT settings, code_version FROM projection_runs WHERE run_id=?", (rid,)).fetchone()
    s = json.loads(r["settings"])
    assert "season_weights" in s and r["settings"] == json.dumps(s, sort_keys=True)
    assert r["code_version"] == pipeline.VERSION


def test_splits_by_minutes_source_and_minutes_bucket(nba, client):
    rid = _mini_day(nba)
    # (pid, source, projected minutes, projected DK, actual minutes, actual pts = actual DK); error = proj - actual
    for pid, src, pm, mean, am, pts in (("a", "props", 15, 10, 14, 8), ("b", "props", 25, 20, 26, 24),
                                        ("c", "fill", 28, 18, 28, 20), ("d", "fill", 35, 30, 35, 25),
                                        ("e", None, 32, 25, 32, 30)):
        player(nba, pid, "Name " + pid, "AAA")
        proj(nba, rid, pid, GA, "AAA", pm, mean, src=src)
        box(nba, GA, pid, "Name " + pid, "AAA", am, pts=pts)
    score(nba)
    sp = get(client)["splits"]
    src = sp["minutes_source"]
    assert src["props"] == {"n": 2, "minutes_mae": 1.0, "minutes_bias": 0.0, "dk_mae": 3.0, "dk_bias": -1.0,
                            "coverage": None}
    assert (src["fill"]["n"], src["fill"]["dk_mae"], src["fill"]["dk_bias"]) == (2, 3.5, 1.5)
    assert (src["none"]["n"], src["none"]["dk_mae"], src["none"]["dk_bias"]) == (1, 5.0, -5.0)
    b = sp["minutes_bucket"]
    assert [(k, b[k]["n"], b[k]["dk_mae"]) for k in ("<20", "20-30", "30+")] == [
        ("<20", 1, 2.0), ("20-30", 2, 3.0), ("30+", 2, 5.0)]


def _coverage_day(con, day, flags):
    """One game, players projected 30 min / 20 DK with Floor-Ceiling 10..30; in-band = scored 20, else 40."""
    gid = day + "_AAA_BBB"
    game(con, gid, day + "T19:00:00Z", day=day)
    rid = run(con, day + "T17:00:00Z", day=day)
    for i, inside in enumerate(flags):
        pid = "%s-%d" % (day, i)
        player(con, pid, "Name %s %d" % (day.replace("-", ""), i), "AAA")
        proj(con, rid, pid, gid, "AAA", 30, 20, 10, 20, 30)
        box(con, gid, pid, "Name", "AAA", 30, pts=20 if inside else 40)
    score(con, day)


def test_coverage_band_needs_two_days_then_is_pooled_plus_minus_two_standard_errors(nba, client):
    _coverage_day(nba, "2026-12-01", [True, False])               # daily 0.5
    d = get(client)
    assert d["overall"]["coverage"] == 0.5 and d["overall"]["coverage_band"] is None
    _coverage_day(nba, "2026-12-02", [True, True])                # daily 1.0
    # pooled 3/4; sd(0.5, 1.0) = 0.35355; 2 * sd / sqrt(2) = 0.5
    d = get(client)
    assert d["overall"]["coverage"] == 0.75 and d["overall"]["coverage_band"] == [0.25, 1.25]
    _coverage_day(nba, "2026-12-03", [False])                     # daily 0.0
    # pooled 3/5 = 0.6; sd(0.5, 1, 0) = 0.5; 2 * 0.5 / sqrt(3) = 0.57735
    d = get(client)
    assert d["overall"]["coverage"] == 0.6 and d["overall"]["coverage_band"] == [0.023, 1.177]


def test_the_nba_refresh_scores_past_days(nba, client, monkeypatch):
    from fp import pipeline
    from tests.test_api_nba_refresh import _no_nba_network
    seed_day(nba)
    nba.commit()
    _no_nba_network(monkeypatch)
    monkeypatch.setattr(pipeline, "today_et", lambda: "2026-12-10")
    assert pipeline.run_nba(log=lambda *a: None) == 7
    assert [r["game_day"] for r in nba.execute("SELECT game_day FROM backtest_days WHERE variant='live'")] == [DAY]
    assert get(client)["days_scored"] == 1


def _final_pair(con, day, pending=False):
    """Two games on a day, one run before both tips; the second game is 'scheduled' while pending."""
    for gid, pid, t in ((day + "_A_B", day + "x", "AAA"), (day + "_C_D", day + "y", "CCC")):
        player(con, pid, "Name " + pid.replace("-", ""), t)
    ga, gc = day + "_A_B", day + "_C_D"
    game(con, ga, day + "T19:00:00Z", day=day)
    game(con, gc, day + "T20:00:00Z", status="scheduled" if pending else "final", box_totals=not pending, day=day)
    rid = run(con, day + "T17:00:00Z", day=day)
    proj(con, rid, day + "x", ga, "AAA", 30, 20, 10, 20, 30)
    proj(con, rid, day + "y", gc, "CCC", 30, 20, 10, 20, 30)
    box(con, ga, day + "x", "Name", "AAA", 30, pts=20)
    box(con, gc, day + "y", "Name", "CCC", 30, pts=20)
    con.commit()


def test_score_recent_rescores_a_day_that_had_games_pending_but_not_old_unscored_days(nba, client):
    from fp.model import nba_backtest
    _final_pair(nba, "2026-11-25", pending=True)          # within 14 days of today, one game pending
    _final_pair(nba, "2026-10-01")                         # far older and never scored: not retried
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):   # the last 3 run days
        _coverage_day(nba, d, [True])
    nba.execute("DELETE FROM backtest_days WHERE game_day IN ('2026-11-25','2026-10-01')")
    nba.commit()
    nba_backtest.score_day(nba, "2026-11-25", now=NOW)
    days = {x["game_day"]: x for x in get(client)["days"]}
    assert days["2026-11-25"]["games_pending"] == 1
    nba.execute("UPDATE games SET status='final' WHERE game_id='2026-11-25_C_D'")
    nba.execute("INSERT INTO team_box_scores (game_id, team, opp, periods, minutes, fetched_at) "
                "VALUES ('2026-11-25_C_D','CCC','DDD',4,240,'x')")
    nba.commit()
    scored = nba_backtest.score_recent(nba, "2026-12-04", now=NOW)
    assert "2026-11-25" in scored and "2026-10-01" not in scored
    days = {x["game_day"]: x for x in get(client)["days"]}
    assert days["2026-11-25"]["games_pending"] == 0 and days["2026-11-25"]["games_scored"] == 2
    assert "2026-10-01" not in days


def test_player_projected_for_one_game_and_playing_in_another_does_not_break_the_day(nba, client):
    """Traded between runs: projected for game A with his old team, his box row sits in game B."""
    for pid, n, t in (("T1", "Trade Guy", "AAA"), ("Q1", "Quiet Guy", "AAA")):
        player(nba, pid, n, t)
    game(nba, GA, TIP_A)
    game(nba, GB, "2026-12-05T20:00:00Z")
    rid = run(nba, "2026-12-05T17:00:00Z")
    proj(nba, rid, "T1", GA, "AAA", 30, 20, 10, 20, 30)
    proj(nba, rid, "Q1", GB, "CCC", 30, 20, 10, 20, 30)
    box(nba, GA, "Q1", "Quiet Guy", "AAA", 30, pts=20)
    box(nba, GB, "T1", "Trade Guy", "CCC", 30, pts=25)
    assert score(nba) is not None
    d = get(client, game_day=DAY)
    assert d["days_scored"] == 1
    t1 = [r for r in d["rows"] if r["player_id"] == "T1"]
    assert len(t1) == 1 and t1[0]["run_id"] == rid          # the projected row wins
