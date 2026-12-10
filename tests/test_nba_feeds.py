"""NBA feeds: Sleeper players and ESPN schedule parsers, loaders and fetchers (no network)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from fp import nba_db
from fp.ingest import nba_espn, nba_sleeper

FIX = Path(__file__).parent / "fixtures" / "nba"


def _load(name):
    return json.loads((FIX / name).read_text())


@pytest.fixture
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    yield c
    c.close()


# ---- Sleeper
def test_sleeper_parse_keeps_rostered_non_def():
    rows = nba_sleeper.parse_players(_load("sleeper_players.json"))
    by = {r[0]: r for r in rows}
    assert set(by) == {"1590", "2091", "4907", "1907", next(k for k in by if k not in {"1590", "2091", "4907", "1907"})}
    assert all(isinstance(r[0], str) for r in rows)
    assert "2561" not in by and "BKN" not in by  # free agent, DEF entry
    assert by["2091"][3] == "SG/SF/PF"
    assert by["1590"][3] == "C"
    assert by["4907"][5] == "TWO-WAY"
    assert by["2091"][2] and by["2091"][2] == by["2091"][2].lower()
    assert any(r[4] == "LAL" for r in rows)


def test_sleeper_gsw_canonical():
    data = {"1": {"player_id": "1", "full_name": "A B", "team": "GS", "position": "PG", "fantasy_positions": ["PG"], "status": "ACT"}}
    assert nba_sleeper.parse_players(data)[0][4] == "GSW"


def test_sleeper_load_idempotent_and_releases(con):
    data = _load("sleeper_players.json")
    n = nba_sleeper.load_players(con, data)
    assert nba_sleeper.load_players(con, data) == n
    assert con.execute("SELECT COUNT(*) FROM players").fetchone()[0] == n
    smaller = {k: v for k, v in data.items() if k != "2091"}
    nba_sleeper.load_players(con, smaller)
    assert con.execute("SELECT team FROM players WHERE player_id='2091'").fetchone()[0] is None
    assert con.execute("SELECT COUNT(*) FROM players").fetchone()[0] == n


# ---- ESPN
def test_espn_final_day():
    rows = nba_espn.parse_scoreboard(_load("espn_scoreboard_20261208.json"))
    assert len(rows) == 2
    assert {r[1] for r in rows} == {"2026-12-08"}
    assert {r[6] for r in rows} == {"final"}
    bos = next(r for r in rows if (r[3], r[4]) == ("BOS", "ATL"))
    assert (bos[7], bos[8]) == (111, 97)
    assert any("SAS" in (r[3], r[4]) for r in rows)


def test_espn_scheduled_day():
    rows = nba_espn.parse_scoreboard(_load("espn_scoreboard_20261210.json"))
    assert len(rows) == 13
    assert {r[1] for r in rows} == {"2026-12-10"}
    assert {r[6] for r in rows} == {"scheduled"}
    assert all(r[7] is None and r[8] is None for r in rows)
    by = {r[0]: r for r in rows}
    assert by["2026-12-10_DEN_GSW"][2] == "2026-12-11T03:00:00Z"
    assert by["2026-12-10_HOU_LAC"][2] == "2026-12-11T03:30:00Z"
    teams = {t for r in rows for t in (r[3], r[4])}
    assert {"NYK", "UTA", "WAS", "NOP"} & teams
    assert not ({"NY", "UTAH", "WSH", "NO", "GS", "SA"} & teams)


def test_espn_postponed_and_canceled():
    d = _load("espn_scoreboard_20261210.json")
    d["events"] = d["events"][:2]
    d["events"][0]["status"]["type"]["name"] = "STATUS_POSTPONED"
    d["events"][1]["status"]["type"]["name"] = "STATUS_CANCELED"
    rows = nba_espn.parse_scoreboard(d)
    assert [r[6] for r in rows] == ["postponed", "canceled"]


class _Resp:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.content)


@pytest.fixture
def fake_get(monkeypatch, tmp_path):
    monkeypatch.setattr(nba_espn, "RAW", tmp_path / "raw")
    monkeypatch.setattr(nba_espn.time, "sleep", lambda s: None)
    calls = []

    def get(url, params=None, headers=None, timeout=None):
        calls.append((url, params, headers, timeout))
        day = params["dates"]
        f = FIX / "espn_scoreboard_{}.json".format(day)
        return _Resp(f.read_bytes() if f.exists() else b'{"events": []}')

    monkeypatch.setattr(nba_espn.requests, "get", get)
    return calls


def test_fetch_day_idempotent(con, fake_get, tmp_path):
    assert nba_espn.fetch_day(con, "2026-12-10") == 13
    assert nba_espn.fetch_day(con, "2026-12-10") == 13
    assert con.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 13
    assert (tmp_path / "raw" / "nba_espn_scoreboard_20261210.json").exists()
    _, params, headers, timeout = fake_get[0]
    assert params == {"dates": "20261210"} and timeout == 30 and headers["User-Agent"] == "Mozilla/5.0"


def test_fetch_schedule_skips_settled_past_day(con, fake_get):
    nba_espn.fetch_day(con, "2026-12-08")
    fake_get.clear()
    n = nba_espn.fetch_schedule(con, "2026-12-10", back=2, ahead=1)
    days = [c[1]["dates"] for c in fake_get]
    assert "20261208" not in days
    assert days == ["20261209", "20261210", "20261211"]
    assert n == 13


def test_fetch_schedule_refetches_stale_day_before_window(con, fake_get):
    nba_espn.fetch_day(con, "2026-12-10")  # 13 scheduled games
    fake_get.clear()
    nba_espn.fetch_schedule(con, "2026-12-14", back=1, ahead=0)
    days = [c[1]["dates"] for c in fake_get]
    assert days == ["20261210", "20261213", "20261214"]


def test_sleeper_empty_payload_raises(con):
    nba_sleeper.load_players(con, _load("sleeper_players.json"))
    before = con.execute("SELECT COUNT(*) FROM players WHERE team IS NOT NULL").fetchone()[0]
    with pytest.raises(ValueError):
        nba_sleeper.load_players(con, {"x": {"player_id": "x", "full_name": "No Team", "team": None, "position": "PG"}})
    assert con.execute("SELECT COUNT(*) FROM players WHERE team IS NOT NULL").fetchone()[0] == before


def test_sleeper_short_payload_does_not_wipe_rosters(con):
    data = _load("sleeper_players.json")
    n = nba_sleeper.load_players(con, data)
    keep = {"1590": data["1590"]}  # 1 of n rostered, under half
    assert nba_sleeper.load_players(con, keep) == 1
    assert con.execute("SELECT COUNT(*) FROM players WHERE team IS NOT NULL").fetchone()[0] == n


def test_espn_suspended_status_keeps_scores():
    d = _load("espn_scoreboard_20261208.json")
    d["events"] = d["events"][:1]
    d["events"][0]["status"]["type"]["name"] = "STATUS_SUSPENDED"
    d["events"][0]["status"]["type"]["state"] = "post"
    r = nba_espn.parse_scoreboard(d)[0]
    assert r[6] == "suspended" and r[7] is not None and r[8] is not None


def test_espn_date_formats_and_bad_date():
    d = _load("espn_scoreboard_20261210.json")
    d["events"] = d["events"][:3]
    d["events"][0]["date"] = "2026-12-11T03:00:00Z"
    d["events"][1]["date"] = "garbage"
    d["events"][2]["date"] = "2026-12-11T03:00Z"
    rows = nba_espn.parse_scoreboard(d)
    assert len(rows) == 2
    assert all(r[2] == "2026-12-11T03:00:00Z" and r[1] == "2026-12-10" for r in rows)
