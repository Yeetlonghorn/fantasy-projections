from __future__ import annotations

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


def test_team_tackles_in_db(tmp_path):
    c = connect(tmp_path / "t.db")
    c.execute("INSERT INTO team_week_stats(season,week,team,fg_att,fg_made,xp_att,xp_made,def_tackles) VALUES(2025,1,'HOU',3,2,4,4,13)")
    assert c.execute("SELECT def_tackles FROM team_week_stats").fetchone()[0] == 13
