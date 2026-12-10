"""RotoWire NBA lineups ingest (#7): parsing saved pages, keep-pre-tip storage, matching, fetch. No network."""
from __future__ import annotations

import gzip
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fp import nba_db
from fp.ingest import nba_lineups as nl

FIX = Path(__file__).parent / "fixtures" / "nba"
HTML = (FIX / "rotowire_lineups_20261210.html").read_text()
SUBS = (FIX / "rotowire_lineups_subscribers_20261211.html").read_text()
DAY = "2026-12-10"


@pytest.fixture
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    yield c
    c.close()


@pytest.fixture(scope="module")
def parsed():
    return nl.parse_lineups(HTML)


def _row(rows, team, name):
    got = [r for r in rows if r["team"] == team and r["raw_name"] == name]
    assert len(got) == 1, (team, name, len(got))
    return got[0]


def test_parse_fixture_shape(parsed):
    day, rows = parsed
    assert day == DAY
    assert len({(r["team"], r["opp"]) for r in rows}) == 26
    assert len({r["team"] for r in rows}) == 26
    assert len({(r["team"], r["source_id"]) for r in rows}) == len(rows)  # one row per team and player
    assert all(r["lineup"] == "expected" for r in rows)
    assert sum(r["starter"] for r in rows) == 130  # 26 teams x 5


def test_parse_chi_orl(parsed):
    _, rows = parsed
    chi = [r for r in rows if r["team"] == "CHI"]
    assert [r["raw_name"] for r in chi if r["starter"]] == [
        "Josh Giddey", "Norman Powell", "Isaac Okoro", "Matas Buzelis", "Jalen Smith"]
    g = _row(rows, "CHI", "Josh Giddey")
    assert (g["position"], g["injury"], g["play_pct"], g["starter"], g["opp"], g["home"]) == (
        "PG", "Prob", 75, 1, "ORL", False)
    cw = _row(rows, "CHI", "Caleb Wilson")
    assert (cw["source_id"], cw["injury"], cw["starter"]) == ("6926", "Out", 0)
    b = _row(rows, "ORL", "Paolo Banchero")
    assert (b["source_id"], b["injury"], b["home"], b["opp"]) == ("5700", "Out", True, "CHI")


def test_parse_ofs_and_tag_counts(parsed):
    _, rows = parsed
    names = {r["raw_name"]: r for r in rows}
    assert names["Ariel Hukporti"]["injury"] == "OFS" and names["Ben Simmons"]["injury"] == "OFS"
    # 205 list items -> 197 rows: 8 starters tagged Ques/Prob are also in the may-not-play list
    assert len(rows) == 197
    assert Counter(r["injury"] for r in rows) == {None: 122, "Out": 55, "Ques": 13, "Prob": 4, "OFS": 2, "Doubt": 1}


def test_subscriber_page_and_garbage():
    assert nl.parse_lineups(SUBS) == ("2026-12-11", [])
    with pytest.raises(ValueError, match="layout not recognized"):
        nl.parse_lineups("<html><body>nothing here</body></html>")


# ---- storage (keep rule) ---------------------------------------------------------------------

A, B = "2026-12-10_AAA_BBB", "2026-12-10_CCC_DDD"
EARLY = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
PAST, FUTURE = "2026-12-10T22:00:00+00:00", "2026-12-11T00:00:00+00:00"


def _r(away, home, name, sid="1", injury=None, home_side=False):
    return {"team": home if home_side else away, "opp": away if home_side else home, "home": home_side,
            "raw_name": name, "source_id": sid, "position": "PG", "starter": 1, "lineup": "expected",
            "injury": injury, "play_pct": 100}


def _put_game(con, gid, tip):
    away, home = gid.split("_")[1:]
    con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team) VALUES (?,?,?,?,?)",
                (gid, DAY, tip, away, home))
    con.commit()


def _names(con, gid):
    return sorted(r[0] for r in con.execute("SELECT raw_name FROM lineups WHERE game_id=?", (gid,)))


def test_store_keep_rule(con):
    _put_game(con, A, PAST)
    _put_game(con, B, FUTURE)
    assert nl.store_lineups(con, DAY, [_r("AAA", "BBB", "old a"), _r("CCC", "DDD", "old b")], EARLY) == 2
    n = nl.store_lineups(con, DAY, [_r("AAA", "BBB", "new a"), _r("CCC", "DDD", "new b")], NOW)
    assert n == 1
    assert _names(con, A) == ["old a"] and _names(con, B) == ["new b"]
    assert con.execute("SELECT game_id, team FROM lineups WHERE raw_name='new b'").fetchone()[:] == (B, "CCC")


def test_store_first_fetch_after_tip_stores_nothing(con):
    _put_game(con, A, PAST)
    assert nl.store_lineups(con, DAY, [_r("AAA", "BBB", "late")], NOW) == 0
    assert _names(con, A) == []


def test_store_home_team_game_id(con):
    nl.store_lineups(con, DAY, [_r("AAA", "BBB", "h", home_side=True)], EARLY)
    assert con.execute("SELECT game_id, team FROM lineups").fetchone()[:] == (A, "BBB")


# ---- matching --------------------------------------------------------------------------------

def _player(con, pid, name, team):
    from fp.names import search_name
    con.execute("INSERT INTO players (player_id, full_name, search_name, team) VALUES (?,?,?,?)",
                (pid, name, search_name(name), team))


def test_match_players(con):
    _player(con, "s1", "Jalen Williams", "OKC")
    _player(con, "s2", "Jalen Williams", "PHX")
    _player(con, "s3", "Luka Doncic", "DAL")
    _player(con, "s5", "Pre Linked", "BOS")
    con.execute("INSERT INTO player_aliases (source, source_key, player_id) VALUES ('rotowire', '55', 's5')")
    nl.store_lineups(con, DAY, [
        _r("PHX", "BBB", "Jalen Williams", "11"),            # name + team -> s2
        _r("LAL", "BBB", "Luka Doncic", "12"),               # unique name, other team -> s3
        _r("BOS", "BBB", "Totally Different", "55"),         # alias -> s5
        _r("NYK", "BBB", "Jalen Williams", "14"),            # ambiguous -> unmatched
        _r("NYK", "BBB", "Nobody Known", "15", injury="Out"),
    ], EARLY)
    assert nl.match_players(con, DAY) == 3
    got = {r[0]: r[1] for r in con.execute("SELECT source_id, player_id FROM lineups")}
    assert got == {"11": "s2", "12": "s3", "55": "s5", "14": None, "15": None}
    assert con.execute("SELECT player_id FROM player_aliases WHERE source='rotowire' AND source_key='11'"
                       ).fetchone()[0] == "s2"
    assert nl.match_players(con, DAY) == 0
    assert nl.unmatched(con, DAY) == [{"name": "Jalen Williams", "team": "NYK", "rows": 1},
                                      {"name": "Nobody Known", "team": "NYK", "rows": 1}]


# ---- fetch / import -------------------------------------------------------------------------

class _Resp:
    def __init__(self, text="", code=200):
        self.text, self.status_code = text, code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %d" % self.status_code)


def test_fetch_blocked_raises_with_import_hint(con, monkeypatch):
    monkeypatch.setattr(nl.requests, "get", lambda *a, **k: _Resp(code=403))
    with pytest.raises(RuntimeError, match="nba_lineups --file FILE"):
        nl.fetch(con)


def test_fetch_stores_saves_raw_and_notes_day(con, monkeypatch, tmp_path):
    seen = {}

    def get(url, headers=None, timeout=None):
        seen.update(url=url, headers=headers, timeout=timeout)
        return _Resp(HTML)

    from fp.ingest import nba_rotowire as rw
    monkeypatch.setattr(nl.requests, "get", get)
    monkeypatch.setattr(rw, "RAW", tmp_path)
    out = nl.fetch(con, game_day="2026-12-12", now=EARLY)
    assert seen == {"url": nl.URL, "headers": {"User-Agent": "Mozilla/5.0"}, "timeout": 30}
    assert out["day"] == DAY and out["rows"] == 197 and "note" in out
    assert out["out"] == 57  # 55 Out + 2 OFS
    assert len(nl.out_players(con, DAY)) == 57
    assert (tmp_path / "lineups_2026-12-10.html.gz").exists()
    assert con.execute("SELECT COUNT(*) FROM lineups WHERE game_day=?", (DAY,)).fetchone()[0] == 197


def test_import_file_plain_and_gz(con, tmp_path):
    p = tmp_path / "l.html.gz"
    p.write_bytes(gzip.compress(HTML.encode("utf-8")))
    out = nl.import_file(con, p, now=EARLY)
    assert out["day"] == DAY and out["rows"] == 197 and "note" not in out
    out2 = nl.import_file(con, FIX / "rotowire_lineups_20261210.html", now=EARLY)
    assert out2["rows"] == 197
    assert con.execute("SELECT COUNT(*) FROM lineups").fetchone()[0] == 197
    assert nl.import_file(con, FIX / "rotowire_lineups_subscribers_20261211.html", now=EARLY)["rows"] == 0


def test_unreadable_page_day_stores_nothing(con, monkeypatch, tmp_path):
    from fp.ingest import nba_rotowire as rw
    page = HTML.replace("Starting lineups for December 10, 2026", "Starting lineups")
    monkeypatch.setattr(nl.requests, "get", lambda *a, **k: _Resp(page))
    monkeypatch.setattr(rw, "RAW", tmp_path)
    monkeypatch.setattr(nl, "today_et", lambda: "2026-12-10")
    out = nl.fetch(con, game_day="2026-12-10", now=EARLY)
    assert out["rows"] == 0 and "could not be read" in out["note"]
    assert con.execute("SELECT COUNT(*) FROM lineups").fetchone()[0] == 0
    assert (tmp_path / "lineups_2026-12-10.html.gz").exists()
