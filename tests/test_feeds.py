from __future__ import annotations

import pytest

from fp.db import connect
from fp.ingest.draftkings import parse_game_info, pick_main
from fp.ingest.nflverse import dk_points


def test_dk_game_info():
    opp, away, home, ko = parse_game_info("DET@ATL 12/06/2026 01:00PM ET", "DET")
    assert (opp, away, home, ko) == ("ATL", "DET", "ATL", "2026-12-06T18:00:00+00:00")
    assert parse_game_info("DET@ATL 12/06/2026 01:00PM ET", "ATL")[0] == "DET"


def test_pick_main():
    g = [
        {"DraftGroupId": 1, "StartDateEst": "2026-12-06T13:00:00", "DraftGroupTag": "Featured", "ContestStartTimeSuffix": " ", "GameCount": 11},
        {"DraftGroupId": 2, "StartDateEst": "2026-12-06T13:00:00", "DraftGroupTag": "", "ContestStartTimeSuffix": " (Sun-Mon)", "GameCount": 13},
        {"DraftGroupId": 3, "StartDateEst": "2026-12-06T16:05:00", "DraftGroupTag": "Featured", "ContestStartTimeSuffix": " (Afternoon Only)", "GameCount": 4},
    ]
    assert pick_main(g) == 1


def test_dk_points_bonus():
    # 300 pass yds, 2 TD, 1 INT, 100 rush yds: 12 + 8 - 1 + 10 + 3 + 3
    pts = dk_points({"pass_yds": 300, "pass_tds": 2, "pass_int": 1, "rush_yds": 100})
    assert pts == 12 + 8 - 1 + 10 + 3 + 3


import pandas as pd

from fp.ingest.nflverse import POS_MAP, player_rows, team_rows, team_tackles
from fp.ingest.sleeper import load_players, map_position


def test_sleeper_position_mapping():
    m = lambda pos, fps=None: map_position({"position": pos, "fantasy_positions": fps})
    for p in ("LB", "ILB", "OLB", "MLB"):
        assert m(p) == "LB"
    for p in ("CB", "S", "FS", "SS", "DB"):
        assert m(p) == "DB"
    for p in ("DL", "DE", "DT"):
        assert m(p) == "DL"
    assert m("QB") == "QB" and m("K") == "K" and m("DEF") == "DEF"
    assert m("FB", ["RB"]) == "RB"
    assert m("DB", ["WR", "DB"]) == "WR"      # two-way player stays offensive
    assert m("OT") is None and m("P") is None
    assert m(None, ["OLB"]) == "LB"


def test_sleeper_loads_idp_and_injuries(tmp_path):
    c = connect(tmp_path / "s.db")
    data = {
        "1": {"player_id": "1", "full_name": "Fred Warner", "position": "LB", "fantasy_positions": ["LB"], "team": "SF",
              "gsis_id": "00-1", "injury_status": "Questionable", "status": "Active"},
        "2": {"player_id": "2", "full_name": "Derwin James", "position": "S", "team": "LAC", "status": "Active"},
        "3": {"player_id": "3", "full_name": "Retired Guy", "position": "LB", "team": None},
        "4": {"player_id": "4", "full_name": "Big Lineman", "position": "OT", "team": "SF"},
    }
    assert load_players(c, data) == 2
    assert dict(c.execute("SELECT full_name, position FROM players").fetchall()) == {"Fred Warner": "LB", "Derwin James": "DB"}
    assert c.execute("SELECT status FROM injuries WHERE raw_name='Fred Warner'").fetchone()[0] == "Questionable"


def _pdf(rows):
    base = {"season": 2025, "week": 1, "season_type": "REG", "team": "HOU", "opponent_team": "KC"}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_kicking_columns():
    df = _pdf([{"player_id": "00-K", "player_display_name": "Kick Er", "position": "K",
                "fg_att": 7, "fg_made": 6, "fg_missed": 1, "fg_made_0_19": 1, "fg_made_20_29": 1, "fg_made_30_39": 1,
                "fg_made_40_49": 1, "fg_made_50_59": 1, "fg_made_60_": 1, "pat_att": 3, "pat_made": 2, "pat_missed": 1}])
    r = player_rows(df)[0]
    from fp.ingest.nflverse import KICK_COLS, PLAYER_COLS
    d = dict(zip(PLAYER_COLS.split(","), r))
    assert [d[k] for k in KICK_COLS] == [7, 6, 3, 1, 2, 1, 3, 2, 1]
    assert d["fg_made_0_39"] + d["fg_made_40_49"] + d["fg_made_50p"] == d["fg_made"]


def test_non_kicker_has_no_kicking_and_defender_position_mapped():
    df = _pdf([{"player_id": "00-L", "player_display_name": "Line Backer", "position": "OLB",
                "def_tackles_solo": 5, "def_tackles_with_assist": 2, "def_tackle_assists": 4}])
    from fp.ingest.nflverse import PLAYER_COLS
    d = dict(zip(PLAYER_COLS.split(","), player_rows(df)[0]))
    assert d["position"] == "LB" and d["fg_att"] is None


def test_combined_tackles_is_solo_plus_assists_not_with_assist():
    df = _pdf([{"player_id": "00-L", "player_display_name": "Line Backer", "position": "LB",
                "def_tackles_solo": 5, "def_tackles_with_assist": 2, "def_tackle_assists": 4}])
    from fp.ingest.nflverse import PLAYER_COLS
    d = dict(zip(PLAYER_COLS.split(","), player_rows(df)[0]))
    assert (d["tackles_solo"], d["tackle_assists"], d["tackles"]) == (5, 4, 9)


def test_team_columns_and_tackle_sum():
    p = _pdf([
        {"player_id": "a", "position": "LB", "def_tackles_solo": 5, "def_tackle_assists": 4},
        {"player_id": "b", "position": "DB", "def_tackles_solo": 3, "def_tackle_assists": 1},
        {"player_id": "c", "position": "QB"},
    ])
    tt = team_tackles(p)
    assert tt == {(2025, 1, "HOU"): 13.0}
    t = _pdf([{"fg_att": 3, "fg_made": 2, "pat_att": 4, "pat_made": 4}]).drop(columns=["opponent_team"]).assign(opponent_team="KC")
    row = team_rows(t, None, tt)[0]
    assert row[-5:] == (3.0, 2.0, 4.0, 4.0, 13.0)
    assert len(row) == 18


def test_team_def_tds_counts_fumble_and_return_tds():
    t = _pdf([{"def_tds": 1, "fumble_recovery_tds": 1, "special_teams_tds": 1}]).drop(columns=["opponent_team"]).assign(opponent_team="KC")
    assert team_rows(t, None)[0][12] == 3.0


def test_team_tackles_in_db(tmp_path):
    c = connect(tmp_path / "t.db")
    c.execute("INSERT INTO team_week_stats(season,week,team,fg_att,fg_made,xp_att,xp_made,def_tackles) VALUES(2025,1,'HOU',3,2,4,4,13)")
    assert c.execute("SELECT def_tackles FROM team_week_stats").fetchone()[0] == 13


# --- DraftKings week slates ---
import json

from fp.ingest import draftkings as dk

CSV_HDR = "Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame,Status\n"


def _csv(*games):
    lines, i = [], 1
    for info, team in games:
        lines.append(f"QB,P{i} ({i}),P{i},{i},QB,6000,{info},{team},10.0,\n")
        i += 1
    return CSV_HDR + "".join(lines)


LOBBY = {"DraftGroups": [
    {"DraftGroupId": 1, "ContestTypeId": 21, "StartDateEst": "2026-12-06T13:00:00", "DraftGroupTag": "Featured",
     "ContestStartTimeSuffix": None, "GameCount": 11},
    {"DraftGroupId": 2, "ContestTypeId": 21, "StartDateEst": "2026-12-06T20:20:00", "DraftGroupTag": "",
     "ContestStartTimeSuffix": " (Primetime)", "GameCount": 2},
    {"DraftGroupId": 3, "ContestTypeId": 21, "StartDateEst": "2026-12-07T20:15:00", "DraftGroupTag": "",
     "ContestStartTimeSuffix": " (Mon-Thu)", "GameCount": 2},
    {"DraftGroupId": 4, "ContestTypeId": 21, "StartDateEst": "2027-01-03T12:00:00", "DraftGroupTag": "Featured",
     "ContestStartTimeSuffix": None, "GameCount": 13},
    {"DraftGroupId": 5, "ContestTypeId": 21, "StartDateEst": "2026-12-06T13:00:00", "DraftGroupTag": "",
     "ContestStartTimeSuffix": " (Early Only)", "GameCount": 7},
    {"DraftGroupId": 6, "ContestTypeId": 99, "StartDateEst": "2026-12-06T13:00:00", "GameCount": 3},
]}
CSVS = {
    1: _csv(("DET@ATL 12/06/2026 01:00PM ET", "DET")),
    2: _csv(("HOU@PIT 12/06/2026 08:20PM ET", "PIT"), ("DAL@SEA 12/07/2026 08:15PM ET", "SEA")),
    3: _csv(("DAL@SEA 12/07/2026 08:15PM ET", "SEA"), ("KC@LAC 12/10/2026 08:15PM ET", "LAC")),
    4: CSV_HDR,
    5: CSV_HDR,  # empty -> skipped
}


def _patch(monkeypatch, tmp_path):
    class R:
        def __init__(s, c): s.content = c.encode() if isinstance(c, str) else c
        def json(s): return LOBBY
    monkeypatch.setattr(dk, "RAW", tmp_path)

    def fake_get(url, name, **params):
        if "getcontests" in url:
            return R(json.dumps(LOBBY))
        return R(CSVS[params["draftGroupId"]])
    monkeypatch.setattr(dk, "_get", fake_get)


def test_fetch_week_slates_filters_week(tmp_path, monkeypatch):
    _patch(monkeypatch, tmp_path)
    con = connect(tmp_path / "w.db")
    # a past slate no longer in the lobby must survive
    con.execute("INSERT INTO dk_salaries (draft_group_id,dk_player_id,name,position,roster_positions,salary,team,fetched_at)"
                " VALUES (999,1,'Old','QB','QB',5000,'KC','t')")
    con.commit()
    res = dk.fetch_week_slates(con, 2026, 13)
    assert res == {1: 1, 2: 2, 3: 1}  # 4 other week, 5 empty, 6 not classic; group 3 keeps only the in-week game
    assert con.execute("SELECT COUNT(*) FROM dk_salaries WHERE draft_group_id=999").fetchone()[0] == 1
    gids = {r[0] for r in con.execute("SELECT game_id FROM dk_salaries WHERE draft_group_id=2")}
    assert gids == {"2026_13_HOU_PIT", "2026_13_DAL_SEA"}
    dk.fetch_week_slates(con, 2026, 13)  # idempotent
    assert con.execute("SELECT COUNT(*) FROM dk_salaries WHERE draft_group_id=2").fetchone()[0] == 2
    assert dk.fetch_week_slates(con, 2026, 14) == {}  # lobby has no week-14 slates yet


def test_labels(tmp_path, monkeypatch):
    _patch(monkeypatch, tmp_path)
    labels = {s["draft_group_id"]: s["label"] for s in dk.list_slates()}
    assert labels[1] == "Main (11 games)"
    assert labels[2] == "Primetime (SNF–MNF, 2 games)"
    assert labels[3] == "Mon–Thu (2 games)"
    assert labels[5] == "Early Only (7 games)"
    assert 6 not in labels
    assert dk.slate_label(2) == labels[2]  # served from cache
    con = connect(tmp_path / "l.db")
    dk.fetch_week_slates(con, 2026, 13)
    monkeypatch.setattr(dk, "RAW", tmp_path / "empty")  # lobby cache gone -> fall back to DB
    assert dk.slate_label(2, con) == "2 games, starts Sun Dec 06 08:20PM ET"
    assert dk.slate_label(77, con) == "draft group 77"


# ---- DraftKings salary CSV import / blocked download ----
import json

import requests

from fp.ingest import draftkings as dk

_HDR = "Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame"
_PLAYERS = [
    "QB,Jared Goff (1001),Jared Goff,1001,QB/UTIL,6000,DET@ATL 12/06/2026 01:00PM ET,DET,18.5",
    "WR,Drake London (1002),Drake London,1002,WR/FLEX/UTIL,7000,DET@ATL 12/06/2026 01:00PM ET,ATL,15.2",
    "RB,Some Back (1003),Some Back,1003,RB/FLEX/UTIL,5000,KC@LV 12/06/2026 04:25PM ET,KC,10.0",
]
PLAIN = _HDR + "\n" + "\n".join(_PLAYERS) + "\n"
TEMPLATE = ("Entry ID,Contest Name,Contest ID,Entry Fee,QB,RB,,Instructions\n"
            "1,,,,,,,Fill in IDs\n"
            ",,,,,,,\n"
            ",,,,,,," + _HDR + "\n" +
            "\n".join(",,,,,,," + p for p in _PLAYERS) + "\n")


def _con(tmp_path, monkeypatch):
    monkeypatch.setattr(dk, "RAW", tmp_path)
    monkeypatch.setattr("fp.ids.resolve_all", lambda con: {})
    return connect(tmp_path / "t.db")


def test_import_plain(tmp_path, monkeypatch):
    con = _con(tmp_path, monkeypatch)
    res = dk.import_salary_csv(con, PLAIN)
    assert res["rows"] == 3 and res["games"] == 2 and res["draft_group_id"] < 0
    assert res["label"].startswith("Imported: 2 games, starts Sun Dec 06 01:00PM ET")
    assert dk.slate_label(res["draft_group_id"]) == res["label"]
    r = con.execute("SELECT opp, game_id FROM dk_salaries WHERE dk_player_id=1001 AND draft_group_id=?",
                    (res["draft_group_id"],)).fetchone()
    assert r[0] == "ATL" and r[1].endswith("_DET_ATL")


def test_import_template_bom_and_stable_id(tmp_path, monkeypatch):
    con = _con(tmp_path, monkeypatch)
    a = dk.import_salary_csv(con, PLAIN)
    b = dk.import_salary_csv(con, "﻿" + TEMPLATE, label="My slate")
    assert b["rows"] == 3 and b["draft_group_id"] == a["draft_group_id"]
    assert dk.slate_label(b["draft_group_id"]) == "My slate"
    n = con.execute("SELECT COUNT(*) FROM dk_salaries WHERE draft_group_id=?", (a["draft_group_id"],)).fetchone()[0]
    assert n == 3
    other = dk.import_salary_csv(con, PLAIN.replace("1003", "1004"))
    assert other["draft_group_id"] != a["draft_group_id"]


def test_fetch_week_slates_403_does_not_raise(monkeypatch, capsys):
    def boom(*a, **k):
        resp = requests.Response()
        resp.status_code = 403
        raise requests.HTTPError("403 Forbidden", response=resp)
    monkeypatch.setattr(dk.requests, "get", boom)
    assert dk.fetch_week_slates(None, 2026, 13) == {}
    assert "DraftKings blocked the automatic salary download" in capsys.readouterr().out
