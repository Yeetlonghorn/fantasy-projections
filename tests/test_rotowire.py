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
