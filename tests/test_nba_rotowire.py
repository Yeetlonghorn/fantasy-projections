"""RotoWire NBA props / game lines ingest: parsing, keep-pre-tip storage, player matching. No network."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fp import nba_db
from fp.ingest import nba_rotowire as rw
from fp.nba_markets import MARKETS

FIX = Path(__file__).parent / "fixtures" / "nba"
PROPS_HTML = (FIX / "rotowire_props_snippet.html").read_text()
GAMES_ROWS = json.loads((FIX / "rotowire_games_snippet.json").read_text())
FETCHED = "2026-12-10T15:00:00+00:00"


@pytest.fixture
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    yield c
    c.close()


@pytest.fixture
def games():
    return rw.parse_games(GAMES_ROWS)


@pytest.fixture
def props(games):
    return rw.parse_props(PROPS_HTML, games, "2026-12-10", FETCHED)


def _find(rows, name, market, book):
    return [r for r in rows if r[5] == name and r[7] == market and r[8] == book]


def test_parse_games(games):
    g = games["3038762"]
    assert g == {"game_id": "2026-12-10_NYK_CHA", "game_day": "2026-12-10", "away": "NYK", "home": "CHA"}
    assert "2026-12-10_OKC_PHX" in {v["game_id"] for v in games.values()}
    assert len(games) == 3


def test_parse_props(props):
    assert {r[7] for r in props} == set(MARKETS)
    (r,) = _find(props, "Shai Gilgeous-Alexander", "pts", "draftkings")
    assert r[1:3] == ("2026-12-10", "2026-12-10_OKC_PHX")
    assert r[3] is None and r[4] == "4387" and r[6] == "OKC"
    assert r[9:] == (30.5, -109, -117)
    (m,) = _find(props, "Shai Gilgeous-Alexander", "pts", "mgm")
    assert m[9:] == (29.5, -155, None)
    assert not [r for r in props if r[8] == "circasports"]
    keys = [(r[4] or r[5], r[7], r[8], r[9]) for r in props]
    assert len(keys) == len(set(keys))


def test_parse_props_edited_turnovers(props):
    (fd,) = _find(props, "Shai Gilgeous-Alexander", "tov", "fanduel")
    assert fd[9:] == (2.5, -150, 120)
    (mgm,) = _find(props, "Shai Gilgeous-Alexander", "tov", "mgm")
    assert mgm[9] == 3.5 and mgm[10] is None and mgm[11] == -140


def test_parse_props_unknown_game_uses_fallback_day():
    html = ('<script>data: [{"gameID": "999", "playerID": "1", "name": "A B", "team": "BOS", '
            '"opp": "@NYK", "dk_pts": "10.5", "dk_ptsOver": "-110", "dk_ptsUnder": "-110"}]</script>')
    rows = rw.parse_props(html, {}, "2026-12-11", FETCHED)
    assert len(rows) == 1 and rows[0][1:3] == ("2026-12-11", "2026-12-11_BOS_NYK")


def test_parse_game_lines_and_totals(games):
    lines = rw.parse_game_lines(GAMES_ROWS, FETCHED)
    gid = "2026-12-10_NYK_CHA"
    books = {r[1] for r in lines if r[0] == gid}
    assert "circasports" in books and "best" not in books
    (c,) = [r for r in lines if r[0] == gid and r[1] == "circasports"]
    assert c[3] == 4.5 and c[6] == 208.0
    totals = rw.parse_team_totals(GAMES_ROWS, FETCHED)
    (t,) = [r for r in totals if r[0] == gid and r[1] == "NYK" and r[2] == "betr"]
    assert t[4:] == (106.5, -118, -128)
    assert not [r for r in totals if r[2] == "circasports"]
    assert not [r for r in totals if r[2] == "best"]


# ---- keep rule -------------------------------------------------------------------------------

DAY = "2026-12-10"
A, B = DAY + "_AAA_BBB", DAY + "_CCC_DDD"


def _p(gid, fetched, line):
    return (fetched, DAY, gid, None, "1", "X Y", "AAA", "pts", "dk", line, -110, -110)


def _put_game(con, gid, tip):
    con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team) VALUES (?,?,?,?,?)",
                (gid, DAY, tip, "AAA", "BBB"))
    con.commit()


NOW = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
EARLY = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)  # before every tip
PAST, FUTURE = "2026-12-10T22:00:00+00:00", "2026-12-11T00:00:00+00:00"


def _lines(con, gid):
    return sorted(r[0] for r in con.execute("SELECT line FROM props WHERE game_id=?", (gid,)))


def test_store_props_keep_rule(con):
    _put_game(con, A, PAST)
    _put_game(con, B, FUTURE)
    rw.store_props(con, [_p(A, "t1", 1.5), _p(B, "t1", 2.5)], [DAY], now=EARLY)
    n = rw.store_props(con, [_p(A, "t2", 9.5), _p(B, "t2", 8.5)], [DAY], now=NOW)
    assert n == 1
    assert _lines(con, A) == [1.5] and _lines(con, B) == [8.5]


def test_store_props_tipped_game_absent_keeps_rows(con):
    _put_game(con, A, PAST)
    _put_game(con, B, FUTURE)
    rw.store_props(con, [_p(A, "t1", 1.5), _p(B, "t1", 2.5)], [DAY], now=EARLY)
    rw.store_props(con, [_p(B, "t2", 8.5)], [DAY], now=NOW)
    assert _lines(con, A) == [1.5] and _lines(con, B) == [8.5]


def test_store_props_no_tip_absent_means_started(con):
    # no rows in games: A absent from the new data -> kept; B present -> replaced
    rw.store_props(con, [_p(A, "t1", 1.5), _p(B, "t1", 2.5)], [DAY], now=EARLY)
    rw.store_props(con, [_p(B, "t2", 8.5)], [DAY], now=NOW)
    assert _lines(con, A) == [1.5] and _lines(con, B) == [8.5]


def test_store_props_other_day_untouched(con):
    other = ("t0", "2026-12-09", "2026-12-09_AAA_BBB", None, "1", "X Y", "AAA", "pts", "dk", 5.5, -110, -110)
    rw.store_props(con, [other], ["2026-12-09"], now=NOW)
    rw.store_props(con, [_p(A, "t1", 1.5)], [DAY], now=NOW)
    assert con.execute("SELECT COUNT(*) FROM props WHERE game_day='2026-12-09'").fetchone()[0] == 1


def _gl(gid, fetched, total):
    return (gid, "dk", fetched, -1.5, -110, -110, total, -110, -110, -120, 100)


def _tt(gid, fetched, line):
    return (gid, "AAA", "dk", fetched, line, -110, -110)


def test_store_lines_keep_rule(con):
    _put_game(con, A, PAST)
    _put_game(con, B, FUTURE)
    scope = [A, B]
    rw.store_lines(con, [_gl(A, "t1", 200.0), _gl(B, "t1", 210.0)],
                   [_tt(A, "t1", 100.5), _tt(B, "t1", 105.5)], scope, now=EARLY)
    rw.store_lines(con, [_gl(A, "t2", 1.0), _gl(B, "t2", 220.0)],
                   [_tt(A, "t2", 1.0), _tt(B, "t2", 115.5)], scope, now=NOW)
    gl = {r[0]: r[1] for r in con.execute("SELECT game_id, total FROM game_lines")}
    tt = {r[0]: r[1] for r in con.execute("SELECT game_id, line FROM team_totals")}
    assert gl == {A: 200.0, B: 220.0} and tt == {A: 100.5, B: 115.5}


def test_store_lines_absent_rules(con):
    _put_game(con, A, PAST)  # tipped, absent from new data -> kept
    # B has no tip in games, absent from new data -> kept (started)
    rw.store_lines(con, [_gl(A, "t1", 200.0), _gl(B, "t1", 210.0)], [], [A, B], now=EARLY)
    rw.store_lines(con, [], [], [A, B], now=NOW)
    assert con.execute("SELECT COUNT(*) FROM game_lines").fetchone()[0] == 2


# ---- matching --------------------------------------------------------------------------------

def _player(con, pid, name, team):
    from fp.names import search_name
    con.execute("INSERT INTO players (player_id, full_name, search_name, team) VALUES (?,?,?,?)",
                (pid, name, search_name(name), team))


def _prop(con, source_id, name, team, n=1):
    for i in range(n):
        con.execute("INSERT INTO props (fetched_at, game_day, game_id, player_id, source_id, raw_name, team,"
                    " market, book, line, over_price, under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("t", DAY, A, None, source_id, name, team, "pts", "b%d" % i, 10.5, -110, -110))


def test_match_players(con):
    _player(con, "s1", "Jalen Williams", "OKC")
    _player(con, "s2", "Jalen Williams", "PHX")  # same name, different team
    _player(con, "s3", "Luka Doncic", "DAL")
    _player(con, "s4", "Solo Name", "BOS")
    _player(con, "s5", "Pre Linked", "BOS")
    con.execute("INSERT INTO player_aliases (source, source_key, player_id) VALUES ('rotowire', '55', 's5')")
    _prop(con, "11", "Jalen Williams", "PHX")          # team disambiguation -> s2
    _prop(con, "12", "Luka Doncic", "LAL")            # unique name, other team -> s3
    _prop(con, "13", "Solo Name", "BOS", n=2)
    _prop(con, "55", "Totally Different", "BOS")      # via existing alias -> s5
    _prop(con, "14", "Jalen Williams", "NYK")         # ambiguous, no team match -> unmatched
    _prop(con, "15", "Nobody Known", "NYK", n=3)
    con.commit()
    assert rw.match_players(con, DAY) == 5
    got = {r[0]: r[1] for r in con.execute("SELECT source_id, player_id FROM props")}
    assert got == {"11": "s2", "12": "s3", "13": "s4", "55": "s5", "14": None, "15": None}
    assert con.execute("SELECT player_id FROM player_aliases WHERE source='rotowire' AND source_key='11'"
                       ).fetchone()[0] == "s2"
    assert rw.match_players(con, DAY) == 0
    assert rw.unmatched(con, DAY) == [{"name": "Nobody Known", "team": "NYK", "rows": 3},
                                      {"name": "Jalen Williams", "team": "NYK", "rows": 1}]


def test_import_files_and_gz(con, tmp_path):
    pp, gp = tmp_path / "p.html.gz", tmp_path / "g.json"
    pp.write_bytes(gzip.compress(PROPS_HTML.encode()))
    gp.write_text(json.dumps(GAMES_ROWS))
    out = rw.import_files(con, pp, gp, now=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc))
    assert out["props"] > 0 and out["game_lines"] > 0 and out["team_totals"] > 0
    assert con.execute("SELECT COUNT(*) FROM props").fetchone()[0] == out["props"]


# ---- review fixes ----------------------------------------------------------------------------

def test_parse_props_broken_table_raises():
    html = PROPS_HTML + "<script>data: [{\"gameID\": \"1\", \"name\": </script>"
    with pytest.raises(ValueError, match="1 market tables could not be read"):
        rw.parse_props(html, {}, "2026-12-10", FETCHED)


def test_match_players_without_source_id(con):
    _player(con, "s1", "Jalen Williams", "OKC")
    _player(con, "s2", "Jalen Williams", "PHX")
    _player(con, "s3", "Luka Doncic", "DAL")
    _prop(con, None, "Jalen Williams", "PHX")
    _prop(con, "", "Luka Doncic", "LAL")
    _prop(con, None, "Jalen Williams", "NYK")
    con.commit()
    assert rw.match_players(con, DAY) == 2
    got = sorted((r[0], r[1]) for r in con.execute("SELECT raw_name, player_id FROM props WHERE player_id IS NOT NULL"))
    assert got == [("Jalen Williams", "s2"), ("Luka Doncic", "s3")]
    assert con.execute("SELECT COUNT(*) FROM player_aliases").fetchone()[0] == 0


def test_store_lines_counts_after_filtering(con):
    _put_game(con, A, PAST)
    _put_game(con, B, FUTURE)
    out = rw.store_lines(con, [_gl(A, "t", 1.0), _gl(B, "t", 2.0)], [_tt(A, "t", 1.0), _tt(B, "t", 2.0)],
                         [A, B], now=NOW)
    assert out == (1, 1)


def test_import_totals_only_and_counts(con, tmp_path):
    rows = [dict(r) for r in GAMES_ROWS]
    for r in rows:  # strip everything but team totals
        for k in list(r):
            if k.endswith(("_moneyline", "_spread", "_ou")):
                r[k] = None
    gp, pp = tmp_path / "g.json", tmp_path / "p.html"
    gp.write_text(json.dumps(rows))
    pp.write_text(PROPS_HTML)
    out = rw.import_files(con, pp, gp, now=EARLY)
    assert out["game_lines"] == 0 and out["team_totals"] > 0
    assert con.execute("SELECT COUNT(*) FROM team_totals").fetchone()[0] == out["team_totals"]
    assert out["slate_days"] == ["2026-12-10"]


def test_fetch_fallback_day_is_asked_day(con, monkeypatch, tmp_path):
    html = ('<script>data: [{"gameID": "999", "playerID": "1", "name": "A B", "team": "BOS", '
            '"opp": "@NYK", "dk_pts": "10.5", "dk_ptsOver": "-110", "dk_ptsUnder": "-110"}]</script>')
    monkeypatch.setattr(rw, "RAW", tmp_path)
    monkeypatch.setattr(rw, "_get", lambda url: html if url == rw.PROPS_URL else json.dumps(GAMES_ROWS))
    out = rw.fetch(con, game_day="2026-12-12", now=EARLY)
    assert con.execute("SELECT game_id, game_day FROM props").fetchone()[:] == ("2026-12-12_BOS_NYK", "2026-12-12")
    assert out["slate_days"] == ["2026-12-10"]


# ---- pulled props rule (#7) -------------------------------------------------------------------

def _pp(gid, fetched, line, sid, name):
    return (fetched, DAY, gid, None, sid, name, "AAA", "pts", "dk", line, -110, -110)


def _pulled(con, gid):
    return sorted(tuple(r) for r in con.execute(
        "SELECT raw_name, line, pulled_at FROM props WHERE game_id=?", (gid,)))


T2 = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
T3 = datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc)


def test_store_props_pulled_player_keeps_rows_with_pulled_at(con):
    _put_game(con, A, FUTURE)
    rw.store_props(con, [_pp(A, "t1", 1.5, "1", "One"), _pp(A, "t1", 2.5, "2", "Two")], [DAY], now=EARLY)
    rw.store_props(con, [_pp(A, "t2", 9.5, "2", "Two")], [DAY], now=T2)
    assert _pulled(con, A) == [("One", 1.5, T2.isoformat(timespec="seconds")), ("Two", 9.5, None)]


def test_store_props_first_pulled_time_is_kept(con):
    _put_game(con, A, FUTURE)
    rw.store_props(con, [_pp(A, "t1", 1.5, "1", "One"), _pp(A, "t1", 2.5, "2", "Two")], [DAY], now=EARLY)
    rw.store_props(con, [_pp(A, "t2", 9.5, "2", "Two")], [DAY], now=T2)
    rw.store_props(con, [_pp(A, "t3", 9.6, "2", "Two")], [DAY], now=T3)
    assert _pulled(con, A) == [("One", 1.5, T2.isoformat(timespec="seconds")), ("Two", 9.6, None)]


def test_store_props_pulled_player_back_gets_fresh_rows_only(con):
    _put_game(con, A, FUTURE)
    rw.store_props(con, [_pp(A, "t1", 1.5, "1", "One"), _pp(A, "t1", 2.5, "2", "Two")], [DAY], now=EARLY)
    rw.store_props(con, [_pp(A, "t2", 9.5, "2", "Two")], [DAY], now=T2)
    rw.store_props(con, [_pp(A, "t3", 7.5, "1", "One"), _pp(A, "t3", 9.6, "2", "Two")], [DAY], now=T3)
    assert _pulled(con, A) == [("One", 7.5, None), ("Two", 9.6, None)]


def test_store_props_pulled_key_without_source_id_and_tipped_untouched(con):
    _put_game(con, A, PAST)
    _put_game(con, B, FUTURE)
    rw.store_props(con, [_pp(A, "t1", 1.5, "1", "One"), _pp(A, "t1", 2.5, "2", "Two"),
                         _pp(B, "t1", 3.5, None, "Three"), _pp(B, "t1", 4.5, None, "Four")], [DAY], now=EARLY)
    rw.store_props(con, [_pp(A, "t2", 9.5, "2", "Two"), _pp(B, "t2", 8.5, None, "Four")], [DAY], now=NOW)
    assert _pulled(con, A) == [("One", 1.5, None), ("Two", 2.5, None)]  # tipped: no pulled_at, no change
    assert _pulled(con, B) == [("Four", 8.5, None), ("Three", 3.5, NOW.isoformat(timespec="seconds"))]


def test_store_props_game_missing_from_fetch_is_deleted_not_pulled(con):
    _put_game(con, A, FUTURE)
    _put_game(con, B, FUTURE)
    rw.store_props(con, [_pp(A, "t1", 1.5, "1", "One"), _pp(B, "t1", 2.5, "2", "Two")], [DAY], now=EARLY)
    rw.store_props(con, [_pp(B, "t2", 9.5, "2", "Two")], [DAY], now=T2)
    assert _pulled(con, A) == []
    assert _pulled(con, B) == [("Two", 9.5, None)]
