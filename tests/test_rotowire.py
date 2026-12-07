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
