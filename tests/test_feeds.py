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
