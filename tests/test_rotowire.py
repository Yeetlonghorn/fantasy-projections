from __future__ import annotations

import json
from pathlib import Path

from fp.ingest.rotowire import parse_game_lines, parse_props

FX = Path(__file__).parent / "fixtures" / "rotowire"


def test_parse_props():
    rows = parse_props((FX / "props_snippet.html").read_text(), 2026, 13, "t")
    assert rows
    assert len({(r[5], r[6], r[7], r[8], r[9]) for r in rows}) == len(rows)  # no dupes
    markets = {r[7] for r in rows}
    assert markets <= {"anytime_td", "rec_yds"}  # firsttd ignored
    for r in rows:
        assert r[4] is None and r[3].startswith("2026_13_") and isinstance(r[10] if r[10] is not None else 0, int)
        if r[7] == "anytime_td":
            assert r[9] == 0.5 and r[11] is None


def test_game_id_away_home():
    rows = parse_props((FX / "props_snippet.html").read_text(), 2026, 13, "t")
    assert all(len(r[3].split("_")) == 4 for r in rows)


def test_parse_game_lines():
    data = json.loads((FX / "games_snippet.json").read_text())
    rows = parse_game_lines(data, 2026, 13, "t")
    assert rows and {r[0] for r in rows} == {"2026_13_DET_ATL"}
    assert len({r[1] for r in rows}) == len(rows) and "best" not in {r[1] for r in rows}
    assert not any(r[1].endswith("_has") for r in rows)
    dk = next(r for r in rows if r[1] == "draftkings")
    assert dk[3] == 6.5 and dk[9] == 254 and dk[10] == -314 and dk[6] == 53.5


def test_parse_kicker_idp_props():
    rows = parse_props((FX / "idp_kick_snippet.html").read_text(), 2026, 13, "t")
    by = {}
    for r in rows:
        by.setdefault(r[7], []).append(r)
    assert set(by) == {"tackles", "kicking_pts", "fg_made", "xp_made", "tackles_solo", "tackle_assists"}
    assert all(r[4] is None and r[3].startswith("2026_13_") for r in rows)
    kp = {r[8]: r for r in by["kicking_pts"] if r[5] == "Daniel Carlson"}
    assert kp["draftkings"][9] == 3.5 and kp["draftkings"][10] == -136 and kp["draftkings"][11] == 107
    assert kp["draftkings"][3] == "2026_13_MIA_DEN"  # '@DEN' -> MIA away
    assert kp["hardrock"][10] == -135 and kp["hardrock"][11] is None  # missing under kept
    assert {r[8] for r in by["tackles"]} >= {"draftkings", "hardrock", "fanatics"}
    assert {r[5] for r in by["tackles"]} and all(isinstance(r[10], int) for r in by["tackles"] if r[10] is not None)
    fg = by["fg_made"]
    assert {r[8] for r in fg} == {"draftkings", "fanduel"} and fg[0][9] == 1.5


# --- freeze rule: started games keep their rows ---
import sqlite3
from datetime import datetime, timezone

from fp.db import SCHEMA
from fp.ingest.rotowire import store_game_lines, store_props

NOW = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)


def _con():
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA)
    for gid, ko, a, h in (("2026_13_DET_ATL", "2026-12-06T18:00:00+00:00", "DET", "ATL"),
                          ("2026_13_SF_NYG", "2026-12-07T01:20:00+00:00", "SF", "NYG")):
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team)"
                    " VALUES (?,?,?,?,?,?)", (gid, 2026, 13, ko, a, h))
    return con


def _prop(gid, t, price):
    return (t, 2026, 13, gid, None, "P " + gid, "X", "rec_yds", "dk", 50.5, price, -110)


def _counts(con, table="props"):
    return dict(con.execute(f"SELECT game_id, COUNT(*) FROM {table} GROUP BY game_id"))


def test_store_props_freezes_started_game():
    con = _con()
    store_props(con, [_prop("2026_13_DET_ATL", "old", -100), _prop("2026_13_DET_ATL", "old", -101),
                      _prop("2026_13_SF_NYG", "old", -100)], 2026, 13, now=datetime(2026, 12, 6, 12, tzinfo=timezone.utc))
    new = [_prop("2026_13_DET_ATL", "new", 999), _prop("2026_13_SF_NYG", "new", 111),
           _prop("2026_13_SF_NYG", "new", 112)]
    assert store_props(con, new, 2026, 13, now=NOW) == 2  # started game's new rows ignored
    assert _counts(con) == {"2026_13_DET_ATL": 2, "2026_13_SF_NYG": 2}
    assert {r[0] for r in con.execute("SELECT fetched_at FROM props WHERE game_id='2026_13_DET_ATL'")} == {"old"}
    assert {r[0] for r in con.execute("SELECT fetched_at FROM props WHERE game_id='2026_13_SF_NYG'")} == {"new"}


def test_store_props_absent_game_not_in_games_is_started():
    con = _con()
    store_props(con, [_prop("2026_13_AAA_BBB", "old", -100), _prop("2026_13_SF_NYG", "old", -100)],
                2026, 13, now=datetime(2026, 12, 6, 12, tzinfo=timezone.utc))
    store_props(con, [_prop("2026_13_SF_NYG", "new", 1)], 2026, 13, now=NOW)
    assert _counts(con) == {"2026_13_AAA_BBB": 1, "2026_13_SF_NYG": 1}


def test_store_game_lines_and_totals_freeze():
    con = _con()
    def gl(gid, t):
        return (gid, "dk", t, -3.0, -110, -110, 45.0, -110, -110, -150, 130)
    def tt(gid, t):
        return (gid, "ATL", "dk", t, 21.5, -110, -110)
    ids = ("2026_13_DET_ATL", "2026_13_SF_NYG")
    early = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
    store_game_lines(con, [gl(g, "old") for g in ids], [tt(g, "old") for g in ids], 2026, 13, early)
    store_game_lines(con, [gl(g, "new") for g in ids], [tt(g, "new") for g in ids], 2026, 13, NOW)
    for table in ("game_lines", "team_totals"):
        assert _counts(con, table) == {g: 1 for g in ids}
        got = dict(con.execute(f"SELECT game_id, fetched_at FROM {table}"))
        assert got == {"2026_13_DET_ATL": "old", "2026_13_SF_NYG": "new"}


def test_parse_sack_props_yes_only_line():
    """'sack' -> def_sacks; FanDuel/DK yes-only bets come as line 0.25 with no under: stored as a 0.5 line."""
    row = {"gameID": "1", "name": "Adetomiwa Adebawore", "team": "IND", "opp": "@PHI",
           "fanduel_sack": "0.25", "fanduel_sackUnder": "", "fanduel_sackOver": "154",
           "hardrock_sack": "0.5", "hardrock_sackUnder": "-250", "hardrock_sackOver": "180",
           "mgm_sack": None, "mgm_sackUnder": None, "mgm_sackOver": None}
    html = "settings = { data: " + json.dumps([row]) + ", columns: [] };"
    rows = {r[8]: r for r in parse_props(html, 2026, 14, "t")}
    assert set(rows) == {"fanduel", "hardrock"} and all(r[7] == "def_sacks" for r in rows.values())
    assert rows["fanduel"][9] == 0.5 and rows["fanduel"][10] == 154 and rows["fanduel"][11] is None
    assert rows["hardrock"][9] == 0.5 and rows["hardrock"][11] == -250
    assert rows["hardrock"][3] == "2026_14_IND_PHI"
