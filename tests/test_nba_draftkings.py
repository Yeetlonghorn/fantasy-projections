"""DK NBA salaries and slates (#9): parser, lobby slates, keep rule, CSV import, fetch. Real fixtures saved
2026-12-10 from draftkings.com (lobby trimmed to DraftGroups + GameTypes; salary CSVs of draft groups
158098 'Night' and 158096 'Turbo')."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fp import nba_db
from fp.ingest import nba_draftkings as dk

FIX = Path(__file__).parent / "fixtures" / "nba"
NIGHT = (FIX / "dk_nba_salaries_158098.csv").read_text(encoding="utf-8")   # starts with a BOM
TURBO = (FIX / "dk_nba_salaries_158096.csv").read_text(encoding="utf-8")
LOBBY = json.loads((FIX / "dk_nba_lobby_snippet.json").read_text())
DAY = "2026-12-10"
BEFORE = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)   # 3pm ET, before every tip
AFTER = datetime(2026, 12, 11, 3, 5, tzinfo=timezone.utc)     # 10:05pm ET, Night slate has tipped


@pytest.fixture()
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(dk, "RAW", tmp_path / "raw")
    c = nba_db.connect(tmp_path / "nba.db")
    yield c
    c.close()


def _player(con, pid, name, team):
    from fp.names import search_name
    con.execute("INSERT INTO players (player_id, full_name, search_name, team) VALUES (?,?,?,?)",
                (pid, name, search_name(name), team))


def test_parse_saved_dk_nba_salary_csv():
    rows = dk.parse_csv(NIGHT)
    assert len(rows) == 141
    luka = next(r for r in rows if r["name"] == "Luka Doncic")
    assert luka == {
        "dk_player_id": 45266199, "name": "Luka Doncic", "position": "PG", "roster_positions": "PG/G/UTIL",
        "salary": 11700, "team": "LAL", "opp": "UTA", "game_id": "2026-12-10_UTA_LAL", "game_day": DAY,
        "tip_utc": "2026-12-11T03:00:00Z", "dk_avg_pts": 61.5, "dk_status": "OUT"}
    sengun = next(r for r in rows if r["name"] == "Alperen Sengun")
    assert sengun["roster_positions"] == "PF/C/F/UTIL" and sengun["game_id"] == "2026-12-10_HOU_LAC"
    assert sengun["tip_utc"] == "2026-12-11T03:30:00Z" and sengun["dk_status"] == ""
    assert {r["game_id"] for r in rows} == {"2026-12-10_UTA_LAL", "2026-12-10_DEN_GSW",
                                            "2026-12-10_MIN_SAC", "2026-12-10_HOU_LAC"}


def test_parse_lineup_template_layout():
    """DK's lineup-upload template puts the player table to the right of empty lineup columns."""
    lines = NIGHT.lstrip("﻿").splitlines()
    tmpl = "\n".join([",,,,,,,,,," + lines[0]] + [",,,,,,,,,," + ln for ln in lines[1:]])
    rows = dk.parse_csv(tmpl)
    assert len(rows) == 141 and rows[0]["name"] == "Luka Doncic" and rows[0]["salary"] == 11700


def test_parse_rejects_a_file_that_is_not_a_dk_salary_csv():
    with pytest.raises(ValueError):
        dk.parse_csv("a,b,c\n1,2,3\n")


def test_classic_slates_of_the_game_day_from_the_lobby():
    got = dk.classic_groups(LOBBY, DAY)
    assert [(g["draft_group_id"], g["label"], g["games"], g["start_utc"]) for g in got] == [
        (158092, "Main", 8, "2026-12-11T00:00:00Z"),
        (158096, "Turbo", 2, "2026-12-11T00:30:00Z"),
        (158097, "Turbo", 2, "2026-12-11T01:00:00Z"),
        (158098, "Night", 4, "2026-12-11T03:00:00Z"),
    ]
    assert dk.classic_groups(LOBBY, "2026-12-11") == []  # only a Showdown on the 11th


def _slate_rows(con, gid):
    return con.execute("SELECT COUNT(*), MAX(salary), MAX(fetched_at) FROM dk_salaries WHERE draft_group_id=?",
                       (gid,)).fetchone()


def test_store_replaces_before_the_first_tip_and_keeps_rows_after_it(con):
    rows = dk.parse_csv(NIGHT)
    assert dk.store_slate(con, 158098, "Night", "lobby", rows, now=BEFORE) == 141
    assert dk.store_slate(con, 158098, "Night", "lobby", rows[:10], now=BEFORE) == 10  # pre-tip: replaced
    s = con.execute("SELECT game_day, label, source, games, start_utc FROM dk_slates WHERE draft_group_id=158098"
                    ).fetchone()
    assert tuple(s) == (DAY, "Night", "lobby", 4, "2026-12-11T03:00:00Z")
    before = tuple(_slate_rows(con, 158098))
    assert dk.store_slate(con, 158098, "Night", "lobby", rows, now=AFTER) == 0     # tipped: kept for good
    assert tuple(_slate_rows(con, 158098)) == before


def test_first_store_after_the_tip_still_saves_the_slate(con):
    """Salaries of a draft group do not change after lock, so a first fetch after the tip is still kept."""
    assert dk.store_slate(con, 158098, "Night", "lobby", dk.parse_csv(NIGHT), now=AFTER) == 141


def test_match_players_by_name_and_team(con):
    _player(con, "s1", "Nikola Jokic", "DEN")
    _player(con, "s2", "Luka Doncic", "DAL")        # unique name, other team -> still matched
    _player(con, "s3", "Kevin Porter", "LAL")       # same name twice, neither team plays: stays unmatched
    _player(con, "s4", "Kevin Porter", "MIL")
    _player(con, "s5", "Pre Linked", "BOS")
    from fp.names import search_name
    con.execute("INSERT INTO player_aliases (source, source_key, player_id) VALUES ('dk', ?, 's5')",
                (search_name("Alperen Sengun") + "|HOU",))
    con.commit()
    dk.store_slate(con, 158098, "Night", "lobby", dk.parse_csv(NIGHT), now=BEFORE)
    assert dk.match_players(con, DAY) == 3
    got = {r[0]: r[1] for r in con.execute(
        "SELECT name, player_id FROM dk_salaries WHERE name IN ('Nikola Jokic','Luka Doncic','Alperen Sengun')")}
    assert got == {"Nikola Jokic": "s1", "Luka Doncic": "s2", "Alperen Sengun": "s5"}
    assert dk.match_players(con, DAY) == 0
    um = dk.unmatched(con, DAY)
    assert len(um) == 138 and {"name": "Anthony Edwards", "team": "MIN"} in um


def _dk_row(con, gid, dkid, name, team, day=DAY):
    con.execute("INSERT INTO dk_salaries (draft_group_id, dk_player_id, name, position, roster_positions, salary,"
                " team, game_day, fetched_at) VALUES (?,?,?,'PG','PG/G/UTIL',5000,?,?,'x')", (gid, dkid, name, team, day))


def test_known_dk_names_that_differ_from_sleeper_match_and_nothing_is_guessed(con):
    for pid, name, team in (("sarr", "Alex Sarr", "WAS"), ("ej", "Elijah Harkless", "DET"), ("gg", "GG Jackson", "MEM"),
                            ("ty", "Tyler Jones", "WAS"), ("jal", "Jalen Williams", "OKC")):
        _player(con, pid, name, team)
    rows = [("Alexandre Sarr", "WAS"), ("EJ Harkless", "DET"), ("Gregory Jackson II", "MEM"),
            ("Gabriel Jackson", "MEM"), ("Terrance Jones", "WAS"),   # same last name and initial: somebody else
            ("Jaylin Williams", "OKC")]
    for i, (name, team) in enumerate(rows):
        _dk_row(con, 1, i, name, team)
    con.commit()
    assert dk.match_players(con, DAY) == 3
    got = dict(con.execute("SELECT name, player_id FROM dk_salaries").fetchall())
    assert got == {"Alexandre Sarr": "sarr", "EJ Harkless": "ej", "Gregory Jackson II": "gg", "Gabriel Jackson": None,
                   "Terrance Jones": None, "Jaylin Williams": None}


def test_a_player_with_dks_own_spelling_wins_over_the_known_other_name(con):
    _player(con, "gg", "GG Jackson", "MEM")
    _player(con, "greg", "Gregory Jackson", "MEM")
    _dk_row(con, 1, 1, "Gregory Jackson", "MEM")
    con.commit()
    dk.match_players(con, DAY)
    assert con.execute("SELECT player_id FROM dk_salaries").fetchone()[0] == "greg"


def test_matching_every_day_fills_in_past_slates(con):
    _player(con, "sarr", "Alex Sarr", "WAS")
    _dk_row(con, 1, 1, "Alexandre Sarr", "WAS", "2026-12-08")
    _dk_row(con, 2, 2, "Alexandre Sarr", "WAS")
    con.commit()
    assert dk.match_players(con, DAY) == 1
    assert dk.match_players(con) == 1


def test_import_csv_stores_a_synthetic_slate_and_reimport_replaces_it(con):
    a = dk.import_salary_csv(con, NIGHT, label="DKSalaries", now=BEFORE)
    assert a["draft_group_id"] < 0 and a["game_day"] == DAY and a["rows"] == 141 and a["games"] == 4
    assert a["label"] == "DKSalaries"
    b = dk.import_salary_csv(con, NIGHT, now=BEFORE)
    assert b["draft_group_id"] == a["draft_group_id"]
    assert con.execute("SELECT COUNT(*) FROM dk_salaries").fetchone()[0] == 141
    src = con.execute("SELECT source FROM dk_slates WHERE draft_group_id=?", (a["draft_group_id"],)).fetchone()[0]
    assert src == "import"
    other = dk.import_salary_csv(con, TURBO, now=BEFORE)
    assert other["draft_group_id"] not in (a["draft_group_id"], 158098) and other["games"] == 2


def test_import_of_a_slate_already_fetched_reuses_its_draft_group(con):
    dk.store_slate(con, 158098, "Night", "lobby", dk.parse_csv(NIGHT), now=BEFORE)
    res = dk.import_salary_csv(con, NIGHT, now=BEFORE)
    assert res["draft_group_id"] == 158098
    assert con.execute("SELECT COUNT(*) FROM dk_slates").fetchone()[0] == 1
    assert tuple(con.execute("SELECT label, source FROM dk_slates").fetchone()) == ("Night", "lobby")


class _Resp:
    def __init__(self, status, body=b""):
        self.status_code, self.content = status, body
        self.text = body.decode("utf-8-sig") if isinstance(body, bytes) else body

    def json(self):
        return json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}", response=self)


def test_fetch_stores_every_classic_slate_of_the_day(con, monkeypatch):
    csvs = {158092: NIGHT, 158096: TURBO, 158097: TURBO, 158098: NIGHT}  # stand-ins for the two not saved
    calls = []

    def fake_get(url, params=None, **kw):
        calls.append((url, dict(params or {})))
        assert kw.get("timeout") == 30 and kw["headers"]["User-Agent"] == "Mozilla/5.0"
        if "getcontests" in url:
            return _Resp(200, json.dumps(LOBBY).encode())
        return _Resp(200, ("﻿" + csvs[int(params["draftGroupId"])].lstrip("﻿")).encode("utf-8"))

    monkeypatch.setattr(dk.requests, "get", fake_get)
    monkeypatch.setattr(dk.time, "sleep", lambda s: None)
    res = dk.fetch(con, DAY, now=BEFORE)
    assert res["slates"] == 4
    assert {r[0] for r in con.execute("SELECT draft_group_id FROM dk_slates")} == {158092, 158096, 158097, 158098}
    assert all(p.get("contestTypeId") == 70 for u, p in calls if "getavailableplayerscsv" in u)
    assert list((dk.RAW / "dk_nba").glob("*")), "raw responses saved under data/raw/dk_nba/"
    calls.clear()
    dk.fetch(con, DAY, now=AFTER)  # 10:05pm ET: every slate (Night tips 10:00pm) has locked
    assert not [u for u, p in calls if "getavailableplayerscsv" in u], "locked slates are not re-downloaded"


def test_a_403_is_reported_plainly_and_stores_nothing(con, monkeypatch):
    monkeypatch.setattr(dk.requests, "get", lambda url, params=None, **kw: _Resp(403, b"Forbidden"))
    with pytest.raises(dk.DraftKingsBlocked) as e:
        dk.fetch(con, DAY, now=BEFORE)
    msg = str(e.value)
    assert "403" in msg and "Import DK salaries" in msg
    assert con.execute("SELECT COUNT(*) FROM dk_slates").fetchone()[0] == 0


# --- #9 review fixes (Owner allowed these test edits 2026-12-11)
def _lobby_get(csv_for):
    """requests.get stand-in: the lobby, then csv_for(draft group id) -> _Resp for each salary CSV."""
    def fake_get(url, params=None, **kw):
        if "getcontests" in url:
            return _Resp(200, json.dumps(LOBBY).encode())
        return csv_for(int(params["draftGroupId"]))
    return fake_get


def test_fetch_skips_a_salary_download_that_is_not_a_csv(con, monkeypatch):
    html = _Resp(200, b"<html><body>Please sign in</body></html>")
    monkeypatch.setattr(dk.requests, "get", _lobby_get(lambda g: html if g == 158096 else _Resp(200, NIGHT.encode())))
    monkeypatch.setattr(dk.time, "sleep", lambda s: None)
    res = dk.fetch(con, DAY, now=BEFORE)
    assert 158096 in res["skipped"]
    assert not con.execute("SELECT 1 FROM dk_slates WHERE draft_group_id=158096").fetchone()
    assert con.execute("SELECT 1 FROM dk_slates WHERE draft_group_id=158098").fetchone()


def test_a_block_midway_still_matches_the_slates_stored_before_it(con, monkeypatch):
    _player(con, "p-luka", "Luka Doncic", "LAL")
    order = []

    def csv_for(g):
        order.append(g)
        return _Resp(200, NIGHT.encode()) if len(order) == 1 else _Resp(403, b"Forbidden")
    monkeypatch.setattr(dk.requests, "get", _lobby_get(csv_for))
    monkeypatch.setattr(dk.time, "sleep", lambda s: None)
    with pytest.raises(dk.DraftKingsBlocked):
        dk.fetch(con, DAY, now=BEFORE)
    assert con.execute("SELECT COUNT(*) FROM dk_slates").fetchone()[0] == 1
    assert con.execute("SELECT player_id FROM dk_salaries WHERE name='Luka Doncic'").fetchone()[0] == "p-luka"


def test_an_imported_slate_gives_way_to_the_same_lobby_slate_before_lock_but_stays_after(con, monkeypatch):
    monkeypatch.setattr(dk.requests, "get", _lobby_get(lambda g: _Resp(200, NIGHT.encode()) if g == 158098
                                                         else _Resp(200, TURBO.encode())))
    monkeypatch.setattr(dk.time, "sleep", lambda s: None)
    imp = dk.import_salary_csv(con, NIGHT, now=BEFORE)["draft_group_id"]
    dk.fetch(con, DAY, now=BEFORE)
    ids = {r[0] for r in con.execute("SELECT draft_group_id FROM dk_slates")}
    assert imp not in ids and 158098 in ids           # before lock: the lobby slate replaces the import

    con.execute("DELETE FROM dk_salaries")
    con.execute("DELETE FROM dk_slates")
    con.commit()
    imp = dk.import_salary_csv(con, NIGHT, now=BEFORE)["draft_group_id"]
    dk.fetch(con, DAY, now=AFTER)                    # Night has tipped: the import stays, its twin is not stored
    ids = {r[0] for r in con.execute("SELECT draft_group_id FROM dk_slates")}
    assert imp in ids and 158098 not in ids


def test_an_import_without_game_dates_is_refused(con):
    lines = NIGHT.lstrip("﻿").splitlines()
    head = lines[0].split(",")
    i = head.index("Game Info")
    blank = [",".join(c if j != i else "" for j, c in enumerate(l.split(","))) for l in lines]
    with pytest.raises(ValueError, match="Game Info"):
        dk.import_salary_csv(con, "\n".join(blank) + "\n", now=BEFORE)


def test_an_unknown_team_abbreviation_keeps_its_letters_in_the_game_id():
    text = NIGHT.replace("UTA@LAL", "XYZ@LAL")
    row = next(r for r in dk.parse_csv(text) if r["name"] == "Luka Doncic")
    assert row["game_id"] == "2026-12-10_XYZ_LAL" and "None" not in row["game_id"]
