"""Reusing the player history between runs (fp.model.reuse): the second run skips the work, every change to what the
history is built from brings it back, and the numbers are always those of a run with nothing saved."""
from __future__ import annotations

import copy
import datetime as dt
import sqlite3
import threading

import pytest

from fp import db, nba_db
from fp.model import nba_project, nba_rates, project, reuse
from tests.fixtures_quant import make_fixture_db

DAY = "2026-12-10"
NOW = dt.datetime(2026, 12, 10, 17, tzinfo=dt.timezone.utc)
SEASON, WEEK = 2026, 13
NFL_NOW = dt.datetime(2026, 12, 6, 12, tzinfo=dt.timezone.utc)


@pytest.fixture(autouse=True)
def empty_stores():
    reuse.NBA.clear()
    reuse.NFL.clear()
    yield
    reuse.NBA.clear()
    reuse.NFL.clear()


# ---------------- NBA ----------------
def _box(con, gid, espn, pid, team, minutes, pts, position="G"):
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, espn_position, starter, played, "
                "minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,?,1,1,?,?,5,4,2,1,1,2)",
                (gid, espn, pid, espn, team, position, minutes, pts))


def _nba(path):
    con = nba_db.connect(path)
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team) VALUES (?,?,?,?,?)",
                    [("A", "A", "a", "PG", "NYK"), ("B", "B", "b", "SG", "NYK"), ("C", "C", "c", "C", "BOS"),
                     ("D", "D", "d", "SF", "BOS"), ("T", "T", "t", "PF", "NYK"), ("U", "U", "u", "PF", "BOS")])
    con.executemany("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,?,?,2027,2,?)",
                    [("%s_BOS_NYK" % d, d, "BOS", "NYK", "final") for d in
                     ["2026-11-%02d" % i for i in range(2, 22, 2)]] +
                    [("2026-11-25_MIA_LAL", "2026-11-25", "MIA", "LAL", "final"),
                     ("2026-12-10_BOS_NYK", DAY, "BOS", "NYK", "scheduled"),
                     ("2026-12-12_BOS_NYK", "2026-12-12", "BOS", "NYK", "scheduled")])
    for i in range(2, 22, 2):
        gid = "2026-11-%02d_BOS_NYK" % i
        for espn, pid, team, minutes, pts in (("1", "A", "NYK", 34, 20 + i % 3), ("2", "B", "NYK", 28, 12 + i % 5),
                                              ("3", "C", "BOS", 30, 15 + i % 4), ("4", "D", "BOS", 25, 9),
                                              ("6", None, "BOS", 20, 8)):
            _box(con, gid, espn, pid, team, minutes, pts)
    _box(con, "2026-11-25_MIA_LAL", "5", "T", "MIA", 22, 10)             # traded to NYK since
    for pid, market, line in (("A", "pts", 21.5), ("A", "reb", 5.5), ("C", "pts", 15.5)):
        con.execute("INSERT INTO props (fetched_at, game_day, player_id, raw_name, market, book, line, over_price, "
                    "under_price) VALUES ('t',?,?,'n',?,'dk',?,-115,-105)", (DAY, pid, market, line))
    con.commit()
    return con


def _nba_run(con, day=DAY, settings=None):
    r = nba_project.compute_run(con, day, NOW, settings=settings)
    return r["fp_rows"], r["stat_rows"], r["team_rows"], r["notes"]


@pytest.fixture
def nba(tmp_path):
    con = _nba(tmp_path / "nba.db")
    yield con
    con.close()


@pytest.fixture
def nba_work(monkeypatch):
    """How often each piece of NBA history was calculated."""
    n = {"rates": 0, "ranges": 0, "season": 0, "games": 0, "early": 0}

    def count(owner, name, key):
        real = getattr(owner, name)

        def wrapped(*a, **k):
            n[key] += 1
            return real(*a, **k)
        monkeypatch.setattr(owner, name, wrapped)
    count(nba_rates, "RateTables", "rates")
    count(nba_project.nba_ranges, "PlayerRanges", "ranges")
    count(nba_project.nba_fill, "season_before", "season")
    count(nba_project, "_season_games", "games")
    count(nba_project.nba_early_minutes, "Past", "early")
    return n


def test_nba_second_run_reuses_the_history(nba, nba_work):
    first = _nba_run(nba)
    assert set(nba_work.values()) == {1}
    assert _nba_run(nba) == first
    assert set(nba_work.values()) == {1}


def test_nba_prices_injuries_lineups_and_todays_scores_do_not_bring_it_back(nba, nba_work):
    before = _nba_run(nba)
    nba.execute("UPDATE props SET line=line+3")
    nba.execute("UPDATE players SET injury_status='Out' WHERE player_id='D'")
    nba.execute("INSERT INTO props (fetched_at, game_day, player_id, raw_name, market, book, line, over_price, "
                "under_price) VALUES ('t',?,'B','n','pts','dk',14.5,-110,-110)", (DAY,))       # another player to rate
    nba.execute("UPDATE games SET status='in_progress' WHERE game_day=?", (DAY,))
    _box(nba, "2026-12-10_BOS_NYK", "1", "A", "NYK", 40, 50)
    nba.commit()
    after = _nba_run(nba)
    assert set(nba_work.values()) == {1} and after != before
    reuse.NBA.clear()
    assert _nba_run(nba) == after


NBA_CHANGES = {
    "new box score": lambda c: _box(c, "2026-11-25_MIA_LAL", "9", "B", "MIA", 30, 31),
    "corrected stat": lambda c: c.execute("UPDATE box_scores SET pts=pts+1 WHERE game_id LIKE '2026-11-10%' AND "
                                          "player_id='A'"),
    "corrected shots": lambda c: c.execute("UPDATE box_scores SET fga=25 WHERE player_id='D'"),
    "corrected fouls": lambda c: c.execute("UPDATE box_scores SET pf=5 WHERE player_id='D'"),
    "corrected plus-minus": lambda c: c.execute("UPDATE box_scores SET plus_minus=20 WHERE player_id='D'"),
    "corrected score": lambda c: c.execute("UPDATE games SET home_score=160, away_score=70 WHERE status='final'"),
    "corrected minutes": lambda c: c.execute("UPDATE box_scores SET minutes=30.5 WHERE game_id LIKE '2026-11-10%' AND "
                                             "player_id='A'"),
    "two corrections that cancel out": lambda c: c.executemany(
        "UPDATE box_scores SET pts=pts+? WHERE game_id LIKE '2026-11-10%' AND player_id=?", [(1, "A"), (-1, "B")]),
    "did not play after all": lambda c: c.execute("UPDATE box_scores SET played=0, minutes=NULL WHERE player_id='B' AND "
                                                  "game_id LIKE '2026-11-20%'"),
    "position": lambda c: c.execute("UPDATE players SET position='C' WHERE player_id='A'"),
    "newly matched player": lambda c: c.execute("UPDATE box_scores SET player_id='U' WHERE espn_player_id='6'"),
    "game moved to another season type": lambda c: c.execute("UPDATE games SET season_type=1 WHERE game_id LIKE "
                                                             "'2026-11-20%'"),
    "game removed": lambda c: c.execute("DELETE FROM box_scores WHERE game_id LIKE '2026-11-02%'"),
}


@pytest.mark.parametrize("change", sorted(NBA_CHANGES))
def test_nba_any_change_to_the_history_recalculates_it(nba, nba_work, tmp_path, change):
    before = _nba_run(nba)
    other = sqlite3.connect(tmp_path / "nba.db")         # another process: a backfill, say
    NBA_CHANGES[change](other)
    other.commit()
    other.close()
    after = _nba_run(nba)
    assert set(nba_work.values()) == {2} and after != before
    reuse.NBA.clear()
    assert _nba_run(nba) == after


def test_nba_past_game_with_an_odd_id_is_checked_too(nba, nba_work):
    nba.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                "VALUES ('x','2026-11-28','BOS','NYK',2027,2,'final')")
    _box(nba, "x", "1", "A", "NYK", 30, 20)
    nba.commit()
    _nba_run(nba)
    nba.execute("UPDATE box_scores SET pts=44 WHERE game_id='x'")
    nba.commit()
    _nba_run(nba)
    assert nba_work["rates"] == 2


def test_nba_settings_day_and_database_are_kept_apart(nba, nba_work, tmp_path):
    base = nba_db.get_settings(nba)
    first = _nba_run(nba, settings=base)
    other = copy.deepcopy(base)
    other["ranges"]["stats"]["pts"]["shots"]["mix"] = [0.5, 0.3]        # everyone's share of points from threes, free throws
    assert _nba_run(nba, settings=other) != first
    assert nba_work["rates"] == 1 and nba_work["ranges"] == 2      # only the ranges use that setting
    other["rate_params"]["pts"]["half_life"] = 3.0
    changed = _nba_run(nba, settings=other)
    assert nba_work["rates"] == 2 and nba_work["ranges"] == 3
    reuse.NBA.clear()
    assert _nba_run(nba, settings=other) == changed
    assert _nba_run(nba, settings=base) == first

    n = nba_work["rates"]
    _nba_run(nba, "2026-12-12")
    assert nba_work["rates"] == n + 1
    second = _nba(tmp_path / "copy.db")
    assert _nba_run(second) == first and nba_work["rates"] == n + 2
    second.close()


def test_nba_settings_changed_after_a_run_do_not_reach_the_saved_history(nba):
    settings = nba_db.get_settings(nba)
    first = _nba_run(nba, settings=settings)
    settings["ranges"]["stats"]["pts"]["shots"]["spread"][2] = 9.0   # the caller's own dict, edited in place
    assert _nba_run(nba, settings=nba_db.get_settings(nba)) == first


def test_nba_saved_history_is_read_only(nba):
    history = nba_project._history(nba, DAY, nba_db.get_settings(nba))
    with pytest.raises(ValueError):
        history.rates._own_m[0, 0] = 1.0
    with pytest.raises(ValueError):
        history.ranges._factors["minutes"][0] = 1.0
    with pytest.raises(TypeError):
        history.games["A"] = ()
    assert isinstance(history.season, tuple)
    rates = history.rates.rates(["A", "U"])
    rates["A"]["rates"]["pts"] = rates["U"]["rates"]["pts"] = 99.0         # each run gets its own dicts
    assert history.rates.rates(["A", "U"])["A"]["rates"]["pts"] < 2 > history.rates.rates(["U"])["U"]["rates"]["pts"]


# ---------------- NFL ----------------
def _nfl_run(con, week=WEEK, **kw):
    rid = project.run_projections(con, SEASON, week, now=NFL_NOW, **kw)
    rows = [[tuple(r)[1:] for r in con.execute("SELECT * FROM %s WHERE run_id=? ORDER BY player_id, 3" % t, (rid,))]
            for t in ("stat_projections", "fp_projections")]
    return rows, con.execute("SELECT notes FROM projection_runs WHERE run_id=?", (rid,)).fetchone()[0]


@pytest.fixture
def nfl(tmp_path):
    con = make_fixture_db(tmp_path / "fp.db")
    yield con
    con.close()


@pytest.fixture
def nfl_work(monkeypatch):
    n = {"usage_history": 0, "NflRanges": 0, "kick_idp_history": 0}
    for name in n:
        real = getattr(project, name)

        def wrapped(*a, _real=real, _name=name, **k):
            n[_name] += 1
            return _real(*a, **k)
        monkeypatch.setattr(project, name, wrapped)
    return n


def test_nfl_second_run_reuses_the_history(nfl, nfl_work):
    first = _nfl_run(nfl)
    nfl.execute("UPDATE games SET kickoff_utc=kickoff_utc")
    nfl.commit()
    assert _nfl_run(nfl) == first and set(nfl_work.values()) == {1}
    nfl.execute("UPDATE props SET line=line+2 WHERE market='rec_yds'")
    nfl.commit()
    moved = _nfl_run(nfl)
    assert moved != first and set(nfl_work.values()) == {1}
    reuse.NFL.clear()
    assert _nfl_run(nfl) == moved


NFL_CHANGES = {
    "new week of stats": "INSERT INTO player_week_stats (season, week, gsis_id, player_id, position, team, targets, rec, "
                         "rec_yds) SELECT season, 6, gsis_id, player_id, position, team, 15, 12, 150 "
                         "FROM player_week_stats WHERE week=7 AND name LIKE '%WR3'",
    "corrected stat": "UPDATE player_week_stats SET rec_yds=rec_yds+9 WHERE week=12 AND position='WR'",
    "corrected to a fraction": "UPDATE player_week_stats SET tackles=tackles+0.5 WHERE week=12 AND position='LB'",
    "position": "UPDATE player_week_stats SET position='WR' WHERE position='TE'",
    "team stats": "UPDATE team_week_stats SET def_tackles=def_tackles+20",
}


@pytest.mark.parametrize("change", sorted(NFL_CHANGES))
def test_nfl_any_change_to_the_history_recalculates_it(nfl, nfl_work, tmp_path, change):
    before = _nfl_run(nfl)
    other = sqlite3.connect(tmp_path / "fp.db")
    assert other.execute(NFL_CHANGES[change]).rowcount > 0
    other.commit()
    other.close()
    after = _nfl_run(nfl)
    assert set(nfl_work.values()) == {2} and after != before
    reuse.NFL.clear()
    assert _nfl_run(nfl) == after


def test_nfl_newly_matched_player_recalculates(nfl, nfl_work):
    who = nfl.execute("SELECT player_id, gsis_id FROM players WHERE player_id='KC_WR3'").fetchone()
    nfl.execute("UPDATE player_week_stats SET player_id=NULL WHERE gsis_id=?", (who["gsis_id"],))
    nfl.execute("UPDATE players SET gsis_id=NULL WHERE player_id='KC_WR3'")
    nfl.commit()
    before = _nfl_run(nfl)
    nfl.execute("UPDATE players SET gsis_id=? WHERE player_id='KC_WR3'", (who["gsis_id"],))
    nfl.commit()
    after = _nfl_run(nfl)
    assert after != before and set(nfl_work.values()) == {2}
    nfl.execute("UPDATE player_week_stats SET player_id='KC_WR3' WHERE gsis_id=?", (who["gsis_id"],))
    nfl.commit()
    assert _nfl_run(nfl) == after and set(nfl_work.values()) == {3}


def test_nfl_ranges_week_and_database_are_kept_apart(nfl, nfl_work, tmp_path):
    first = _nfl_run(nfl)
    assert _nfl_run(nfl, ranges_cfg={}) != first
    assert nfl_work == {"usage_history": 1, "NflRanges": 2, "kick_idp_history": 1}
    assert _nfl_run(nfl) == first
    _nfl_run(nfl, week=WEEK + 1)
    assert nfl_work["usage_history"] == 2
    second = make_fixture_db(tmp_path / "copy.db")
    assert _nfl_run(second) == first and nfl_work["usage_history"] == 3
    second.close()


def test_nfl_saved_history_is_read_only(nfl):
    gsis = {}
    hist = project.usage_history(nfl, SEASON, WEEK, gsis)
    kd = project.kick_idp_history(nfl, SEASON, WEEK, gsis)
    for change in (lambda: hist["KC_WR1"].update(targets=0), lambda: hist.pop("KC_WR1"),
                   lambda: kd.rows["KC_K1"][0].update(fg_att=9), lambda: kd.team_tackles.clear()):
        with pytest.raises(AttributeError):
            change()


def test_nfl_a_failed_piece_is_not_saved_and_the_run_goes_on(nfl, monkeypatch):
    good = _nfl_run(nfl)
    reuse.NFL.clear()
    real = project.NflRanges

    def broken(con, season, week, gsis_map, cfg=None):
        if cfg:
            raise ValueError("boom")
        return real(con, season, week, gsis_map, cfg)
    monkeypatch.setattr(project, "NflRanges", broken)
    assert "old fixed ranges used: boom" in _nfl_run(nfl)[1]
    monkeypatch.setattr(project, "NflRanges", real)
    assert _nfl_run(nfl) == good


def test_nfl_a_read_error_is_not_saved_as_an_empty_history(nfl, monkeypatch):
    good = _nfl_run(nfl)
    reuse.NFL.clear()
    real = project.load_history

    def broken(*_a):
        raise sqlite3.OperationalError("disk is full")
    monkeypatch.setattr(project, "load_history", broken)
    assert "usage history failed, replacement levels used: disk is full" in _nfl_run(nfl)[1]
    monkeypatch.setattr(project, "load_history", real)
    assert _nfl_run(nfl) == good


# ---------------- everything the history reads is checked ----------------
def _reads(con, work):
    """{(table, column)} the SQL inside work() reads."""
    seen = set()

    def allow(action, table, column, _db, _trigger):
        if action == sqlite3.SQLITE_READ and column and not table.startswith("sqlite_"):
            seen.add((table, column))
        return sqlite3.SQLITE_OK
    con.set_authorizer(allow)
    work()
    con.set_authorizer(lambda *_a: sqlite3.SQLITE_OK)
    return seen


def test_every_stored_column_the_history_reads_is_checked(nba, nfl, tmp_path):
    checked = _reads(nba, lambda: reuse.fingerprint(nba, nba_project._history_checks(DAY)))
    con = nba_db.connect(tmp_path / "nba.db")
    s = nba_db.get_settings(con)
    used = _reads(con, lambda: (nba_rates.RateTables(con, DAY, s), nba_project.nba_ranges.PlayerRanges(con, DAY, s),
                                nba_project.nba_fill.season_before(con, DAY), nba_project._season_games(con, DAY),
                                nba_project.nba_early_minutes.Past(con, DAY)))
    con.close()
    assert used and not used - checked

    checked = _reads(nfl, lambda: reuse.fingerprint(nfl, project._history_checks(SEASON, WEEK)))
    con = db.connect(tmp_path / "fp.db")
    used = _reads(con, lambda: (project.usage_history(con, SEASON, WEEK, {}), project.NflRanges(con, SEASON, WEEK, {}),
                                project.kick_idp_history(con, SEASON, WEEK, {})))
    con.close()
    assert used and not used - checked


# ---------------- the store ----------------
CHECK = [("SELECT " + reuse.text("a") + ", " + reuse.real("b") + " FROM t", ())]


@pytest.fixture
def table(tmp_path):
    con = sqlite3.connect(tmp_path / "t.db")
    con.execute("CREATE TABLE t (a TEXT, b REAL)")
    con.execute("INSERT INTO t VALUES ('x', 1.0)")
    con.commit()
    yield con
    con.close()


def _get(store, con, slate, value, part="p", settings=None):
    with store.open(con, slate, CHECK) as saved:
        return saved.get(part, settings, lambda: value)


def test_backtests_of_past_days_never_push_out_today(table):
    store = reuse.Store(keep=3)
    assert _get(store, table, "2026-12-22", "today") == "today"
    for i in range(1, 22):
        assert _get(store, table, "2026-12-%02d" % i, i) == i       # its own value, never today's
        assert len(store.slates()) <= 3
    assert _get(store, table, "2026-12-22", "again") == "today"


def test_values_that_look_alike_are_told_apart(table):
    seen = set()
    for a, b in (("x", 1.0), ("x", None), (None, 1.0), ("", 1.0), ("x", 1.5), ("x", -1.0), ("x", -2.0), ("x", 0.1),
                 ("x", 0.1 + 2e-17), ("x", 1e300)):
        table.execute("UPDATE t SET a=?, b=?", (a, b))
        seen.add(reuse.fingerprint(table, CHECK))
    assert len(seen) == 10


def test_one_moment_of_the_database_is_read_and_the_connection_is_left_free(table, tmp_path):
    table.execute("PRAGMA journal_mode=WAL")
    store = reuse.Store()

    def count():
        other = sqlite3.connect(tmp_path / "t.db")                 # a write between the check and the calculation
        other.execute("INSERT INTO t VALUES ('y', 2.0)")
        other.commit()
        other.close()
        return table.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    with store.open(table, 1, CHECK) as saved:
        assert saved.get("n", None, count) == 1
    assert not table.in_transaction
    with store.open(table, 1, CHECK) as saved:
        assert saved.get("n", None, lambda: table.execute("SELECT COUNT(*) FROM t").fetchone()[0]) == 2


def test_in_memory_and_partial_databases_are_never_saved(tmp_path):
    store = reuse.Store()
    memory = sqlite3.connect(":memory:")
    memory.execute("CREATE TABLE t (a TEXT, b REAL)")
    partial = sqlite3.connect(tmp_path / "old.db")                  # no table t
    for con in (memory, partial):
        assert [_get(store, con, 1, v) for v in ("first", "second")] == ["first", "second"]
    assert store.slates() == []
    memory.close()
    partial.close()


def test_an_open_write_is_left_alone(table):
    table.execute("INSERT INTO t VALUES ('mine', 3.0)")
    _get(reuse.Store(), table, 1, "v")
    assert table.in_transaction
    table.rollback()
    assert table.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1


def test_both_sports_at_once_match_one_at_a_time(nba, nfl, tmp_path):
    want = _nba_run(nba), _nfl_run(nfl)
    reuse.NBA.clear()
    reuse.NFL.clear()
    got = {}

    def work(name, connect, run):
        con = connect()
        got[name] = [run(con), run(con)]
        con.close()
    threads = [threading.Thread(target=work, args=("nba", lambda: nba_db.connect(tmp_path / "nba.db"), _nba_run)),
               threading.Thread(target=work, args=("nfl", lambda: db.connect(tmp_path / "fp.db"), _nfl_run))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == {"nba": [want[0]] * 2, "nfl": [want[1]] * 2}
