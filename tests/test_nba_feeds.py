"""NBA feeds: Sleeper players and ESPN schedule parsers, loaders and fetchers (no network)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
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


# Days 2+ ahead are requested once a day. DAYS = the default window around Thu 2026-12-10.
DAYS = ["202612{:02d}".format(d) for d in range(8, 17)]


@pytest.fixture
def clock(monkeypatch):
    """A clock the test moves: clock["now"] is UTC. Starts 2026-12-10 noon ET."""
    c = {"now": datetime(2026, 12, 10, 17, tzinfo=timezone.utc)}
    monkeypatch.setattr(nba_espn, "_utcnow", lambda: c["now"])
    return c


def _asked(con, calls, center="2026-12-10", **kw):
    calls.clear()
    nba_espn.fetch_schedule(con, center, **kw)
    return [c[1]["dates"] for c in calls]


def test_far_schedule_days_are_requested_again_only_after_20_hours(con, fake_get, clock):
    assert _asked(con, fake_get) == DAYS  # new database: the whole window
    clock["now"] += timedelta(minutes=30)
    # 12-08 is settled; 12-09 has no games in the fixtures, so it is not known to be settled
    assert _asked(con, fake_get) == ["20261209", "20261210", "20261211"]
    clock["now"] = datetime(2026, 12, 11, 12, 59, tzinfo=timezone.utc)  # 19h59 later, 7:59 ET on the 11th
    assert _asked(con, fake_get, "2026-12-11") == ["20261209", "20261210", "20261211", "20261212", "20261217"]
    clock["now"] += timedelta(minutes=1)
    # 20 h after the first check: 12-13..12-16 again; 12-17 was checked a minute ago
    assert _asked(con, fake_get, "2026-12-11") == [
        "20261209", "20261210", "20261211", "20261212", "20261213", "20261214", "20261215", "20261216"]


def test_far_schedule_days_follow_the_real_eastern_date_not_the_requested_day(con, fake_get, clock):
    clock["now"] = datetime(2026, 12, 11, 4, 30, tzinfo=timezone.utc)  # still 12-10 in New York
    _asked(con, fake_get)
    assert _asked(con, fake_get, "2026-12-14", back=2, ahead=2) == ["20261210", "20261214"]
    clock["now"] += timedelta(hours=1)  # 12-11 in New York: 12-12 is now tomorrow
    assert _asked(con, fake_get, "2026-12-14", back=2, ahead=2) == ["20261210", "20261212", "20261214"]


def test_settled_days_after_a_requested_past_day_are_not_requested(con, fake_get, clock):
    _asked(con, fake_get)
    assert _asked(con, fake_get, "2026-12-07", back=0, ahead=3) == ["20261207", "20261209", "20261210"]
    assert _asked(con, fake_get, "2026-12-08", back=0, ahead=0) == ["20261208"]  # requested itself: always


def test_a_failed_or_malformed_answer_is_not_a_schedule_check(con, fake_get, clock, monkeypatch):
    good = nba_espn.requests.get

    def bad(url, params=None, **kw):
        if params["dates"] == "20261213":
            r = _Resp(b"{}")
        elif params["dates"] == "20261214":
            r = _Resp(b"")
            r.status_code = 403
        else:
            return good(url, params=params, **kw)
        fake_get.append((url, params, None, None))
        return r

    monkeypatch.setattr(nba_espn.requests, "get", bad)
    with pytest.raises(nba_espn.Blocked):
        nba_espn.fetch_schedule(con, "2026-12-10")
    monkeypatch.setattr(nba_espn.requests, "get", good)
    assert _asked(con, fake_get) == ["20261209", "20261210", "20261211", "20261213", "20261214", "20261215", "20261216"]


def test_skipped_far_days_keep_the_default_game_day_through_a_break(con, fake_get, clock, monkeypatch):
    clock["now"] = datetime(2026, 12, 6, 17, tzinfo=timezone.utc)  # a break: the next games are on 12-10
    board = _load("espn_scoreboard_20261210.json")
    monkeypatch.setattr(nba_espn.requests, "get", lambda url, params=None, **kw: fake_get.append((url, params)) or _Resp(
        json.dumps(board if params["dates"] == "20261210" else {"events": []}).encode()))
    _asked(con, fake_get, "2026-12-06")
    assert nba_db.default_game_day(con) == "2026-12-10"
    assert "20261210" not in _asked(con, fake_get, "2026-12-06")
    assert nba_db.default_game_day(con) == "2026-12-10"
    assert con.execute("SELECT COUNT(*) FROM games WHERE game_day='2026-12-10' AND tip_utc IS NOT NULL").fetchone()[0] == 13


def test_schedule_pause_only_between_requests_made(con, fake_get, clock, monkeypatch):
    _asked(con, fake_get)
    naps = []
    monkeypatch.setattr(nba_espn.time, "sleep", naps.append)
    assert len(_asked(con, fake_get)) == 3 and naps == [0.5, 0.5]


def test_old_database_without_schedule_checks_loads_the_window(tmp_path, fake_get, clock):
    p = tmp_path / "old.db"
    c = nba_db.connect(p)
    c.execute("DROP TABLE schedule_checks")
    c.commit()
    c.close()
    nba_db._ready.discard(str(p.resolve()))
    c = nba_db.connect(p)
    assert _asked(c, fake_get) == DAYS
    c.close()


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


# ---- #5 scoreboard season fields, box scores, backfill
def test_scoreboard_carries_season_and_type():
    rows = nba_espn.parse_scoreboard(_load("espn_scoreboard_20261208.json"))
    assert {(r[9], r[10]) for r in rows} == {(2027, 2)}
    d = _load("espn_scoreboard_20261208.json")
    d["events"] = d["events"][:1]
    del d["events"][0]["season"]
    r = nba_espn.parse_scoreboard(d)[0]
    assert (r[9], r[10]) == (None, None)


def _players_json(name):
    return _load(name)["boxscore"]["players"]


def _raw_line(name, espn_id):
    for t in _players_json(name):
        st = t["statistics"][0]
        for a in st["athletes"]:
            if a["athlete"]["id"] == espn_id:
                return dict(zip(st["keys"], a["stats"]))
    raise KeyError(espn_id)


def test_parse_box_score_regulation():
    data = _load("espn_summary_401937079.json")
    teams, players = nba_espn.parse_box_score(data, "2026-12-08_BOS_ATL")
    assert {t["team"] for t in teams} == {"BOS", "ATL"}
    bos = next(t for t in teams if t["team"] == "BOS")
    assert bos["opp"] == "ATL" and bos["periods"] == 4 and bos["minutes"] == 240
    assert bos["pts"] == 111 and next(t for t in teams if t["team"] == "ATL")["pts"] == 97
    assert all("plus_minus" not in t and "fetched_at" not in t for t in teams)
    assert {p["team"] for p in players} == {"BOS", "ATL"}
    assert all(p["game_id"] == "2026-12-08_BOS_ATL" and isinstance(p["espn_player_id"], str) for p in players)
    # every played line equals the JSON line
    for t in data["boxscore"]["players"]:
        st = t["statistics"][0]
        for a in st["athletes"]:
            row = next(p for p in players if p["espn_player_id"] == a["athlete"]["id"])
            if not a["stats"]:
                assert row["played"] == 0 and row["minutes"] is None and row["pts"] is None
                continue
            line = dict(zip(st["keys"], a["stats"]))
            assert row["minutes"] == float(line["minutes"]) and row["played"] == 1
            assert row["pts"] == int(line["points"]) and row["reb"] == int(line["rebounds"])
            fgm, fga = line["fieldGoalsMade-fieldGoalsAttempted"].split("-")
            assert (row["fgm"], row["fga"]) == (int(fgm), int(fga))
            assert row["plus_minus"] == int(line["plusMinus"].replace("+", ""))
            assert row["starter"] == (1 if a["starter"] else 0)
    assert sum(p["starter"] for p in players) == 10
    for team in ("BOS", "ATL"):
        mine = [p for p in players if p["team"] == team and p["played"]]
        t = next(x for x in teams if x["team"] == team)
        for k in ("pts", "reb", "ast", "tov", "fgm", "fga"):
            assert sum(p[k] for p in mine) == t[k]


def test_parse_box_score_full_line_and_dnp():
    data = _load("espn_summary_401910042.json")
    teams, players = nba_espn.parse_box_score(data, "2026-11-23_PHX_NO")
    brooks = next(p for p in players if p["espn_player_id"] == "3155526")
    assert brooks["name"] == "Dillon Brooks" and brooks["team"] == "PHX" and brooks["espn_position"] == "F"
    assert (brooks["starter"], brooks["played"], brooks["minutes"]) == (1, 1, 34.0)
    assert (brooks["pts"], brooks["fgm"], brooks["fga"], brooks["fg3m"], brooks["fg3a"], brooks["ftm"], brooks["fta"]) == (16, 5, 13, 2, 4, 4, 6)
    assert (brooks["reb"], brooks["ast"], brooks["tov"], brooks["stl"], brooks["blk"]) == (5, 7, 2, 1, 0)
    assert (brooks["oreb"], brooks["dreb"], brooks["pf"], brooks["plus_minus"]) == (3, 2, 4, 21)
    zion = next(p for p in players if p["espn_player_id"] == "4395628")
    assert (zion["minutes"], zion["pts"], zion["plus_minus"], zion["tov"]) == (40.0, 25, -16, 6)
    peat = next(p for p in players if p["espn_player_id"] == "5041953")
    assert (peat["played"], peat["starter"], peat["minutes"], peat["pts"], peat["plus_minus"]) == (0, 0, None, None, None)


def test_parse_box_score_overtime_periods():
    data = _load("espn_summary_401910042.json")
    teams, _ = nba_espn.parse_box_score(data, "2026-11-23_PHX_NO")
    assert all(t["periods"] == 5 and t["minutes"] == 265 for t in teams)
    phx = next(t for t in teams if t["team"] == "PHX")
    assert (phx["pts"], phx["fgm"], phx["fga"], phx["fg3m"], phx["fg3a"], phx["ftm"], phx["fta"]) == (123, 44, 91, 15, 39, 20, 27)
    assert (phx["reb"], phx["ast"], phx["tov"], phx["stl"], phx["blk"], phx["oreb"], phx["dreb"], phx["pf"]) == (42, 28, 17, 13, 5, 9, 33, 22)
    assert phx["opp"] == "NO" or phx["opp"] == "NOP"


def test_parse_box_score_zero_minutes_is_not_played():
    data = _load("espn_summary_401937079.json")
    st = data["boxscore"]["players"][0]["statistics"][0]
    st["athletes"][-1]["stats"] = ["0"] + st["athletes"][-1]["stats"][1:] if st["athletes"][-1]["stats"] else ["0"] * 14
    pid = st["athletes"][-1]["athlete"]["id"]
    _, players = nba_espn.parse_box_score(data, "g")
    assert next(p for p in players if p["espn_player_id"] == pid)["played"] == 0


def test_parse_box_score_rejects_unfinished_and_bad_team():
    data = _load("espn_summary_401937079.json")
    data["header"]["competitions"][0]["status"]["type"]["name"] = "STATUS_IN_PROGRESS"
    with pytest.raises(ValueError):
        nba_espn.parse_box_score(data, "g")
    data = _load("espn_summary_401937079.json")
    data["boxscore"]["players"][0]["team"]["abbreviation"] = "ZZZ"
    with pytest.raises(ValueError):
        nba_espn.parse_box_score(data, "g")


def _count(con, table):
    return con.execute("SELECT COUNT(*) FROM {}".format(table)).fetchone()[0]


def test_store_box_score_idempotent(con):
    teams, players = nba_espn.parse_box_score(_load("espn_summary_401937079.json"), "2026-12-08_BOS_ATL")
    assert nba_espn.store_box_score(con, teams, players) == len(players)
    n1 = (_count(con, "box_scores"), _count(con, "team_box_scores"))
    nba_espn.store_box_score(con, teams, players)
    assert (_count(con, "box_scores"), _count(con, "team_box_scores")) == n1 == (len(players), 2)
    assert con.execute("SELECT fetched_at FROM team_box_scores LIMIT 1").fetchone()[0].endswith(("Z", "+00:00"))


def _player(con, pid, name, team):
    from fp.names import search_name
    con.execute("INSERT INTO players(player_id, full_name, search_name, team) VALUES(?,?,?,?)",
                (pid, name, search_name(name), team))


def _box(con, game, eid, name, team):
    con.execute("INSERT INTO box_scores(game_id, espn_player_id, name, team, starter, played) VALUES(?,?,?,?,0,0)",
                (game, eid, name, team))


def _pid(con, game, eid):
    return con.execute("SELECT player_id FROM box_scores WHERE game_id=? AND espn_player_id=?", (game, eid)).fetchone()[0]


def test_match_espn_players(con):
    _player(con, "S1", "Dillon Brooks", "PHX")
    _player(con, "S2", "Jalen Williams", "OKC")       # unique name, box team differs (traded)
    _player(con, "S3", "Jaylin Williams", "OKC")
    _player(con, "S4", "Mike Smith", "LAL")           # ambiguous name, different teams
    _player(con, "S5", "Mike Smith", "BOS")
    _player(con, "S6", "Cam Thomas", "BKN")
    for g, eid, name, team in [("g1", "E1", "Dillon Brooks", "PHX"), ("g1", "E2", "Jalen Williams", "DEN"),
                               ("g1", "E3", "Mike Smith", "LAL"), ("g1", "E4", "Mike Smith", "MIA"),
                               ("g1", "E5", "Nobody Here", "MIA"), ("g1", "E6", "Mike Smith", "BOS")]:
        _box(con, g, eid, name, team)
    con.commit()
    assert nba_espn.match_espn_players(con) == 4
    assert _pid(con, "g1", "E1") == "S1" and _pid(con, "g1", "E2") == "S2"
    assert _pid(con, "g1", "E3") == "S4" and _pid(con, "g1", "E6") == "S5"  # name + team
    assert _pid(con, "g1", "E4") is None and _pid(con, "g1", "E5") is None   # ambiguous / unknown
    al = dict(con.execute("SELECT source_key, player_id FROM player_aliases WHERE source='espn'").fetchall())
    assert al == {"E1": "S1", "E2": "S2", "E3": "S4", "E6": "S5"}
    # alias reused on a later game, even when the name now differs and the team is unknown to players
    _box(con, "g2", "E2", "J. Williams", "MIA")
    con.commit()
    assert nba_espn.match_espn_players(con) == 1
    assert _pid(con, "g2", "E2") == "S2"
    assert nba_espn.match_espn_players(con) == 0


def test_match_ignores_players_espn_id(con):
    _player(con, "S1", "Dillon Brooks", "PHX")
    con.execute("UPDATE players SET espn_id='999' WHERE player_id='S1'")
    _box(con, "g1", "999", "Someone Else", "PHX")
    con.commit()
    assert nba_espn.match_espn_players(con) == 0


class _GzResp:
    def __init__(self, content, status=200):
        self.content, self.status_code = content, status

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return json.loads(self.content)


def _summary_bytes(name):
    return (FIX / name).read_bytes()


@pytest.fixture
def net(monkeypatch, tmp_path):
    """Fake ESPN: summaries by event id from fixtures, scoreboards from fixtures; counts requests."""
    from fp.ingest import nba_backfill
    monkeypatch.setattr(nba_espn, "RAW", tmp_path / "raw")
    monkeypatch.setattr(nba_espn.time, "sleep", lambda s: None)
    monkeypatch.setattr(nba_backfill.time, "sleep", lambda s: None)
    state = {"calls": [], "status": 200}
    summaries = {"401937079": "espn_summary_401937079.json", "401937080": "espn_summary_401937079.json", "401910042": "espn_summary_401910042.json"}

    def get(url, params=None, headers=None, timeout=None):
        state["calls"].append((url, params))
        assert timeout == 30 and headers["User-Agent"] == "Mozilla/5.0"
        if state["status"] != 200:
            return _GzResp(b"", state["status"])
        if "summary" in url:
            return _GzResp(_summary_bytes(summaries[params["event"]]))
        f = FIX / "espn_scoreboard_{}.json".format(params["dates"])
        return _GzResp(f.read_bytes() if f.exists() else b'{"events": []}')

    monkeypatch.setattr(nba_espn.requests, "get", get)
    return state


def _game(con, gid, day, espn, status="final", stype=2):
    con.execute("INSERT INTO games(game_id, game_day, away_team, home_team, espn_id, status, season, season_type) "
                "VALUES(?,?,?,?,?,?,?,?)", (gid, day, "BOS", "ATL", espn, status, 2027, stype))
    con.commit()


def test_fetch_box_score_caches_gz_and_reads_cache(con, net, tmp_path, monkeypatch):
    import gzip
    n = nba_espn.fetch_box_score(con, "2026-12-08_BOS_ATL", "401937079")
    assert n > 20 and len(net["calls"]) == 1
    cache = tmp_path / "raw" / "nba_espn_box" / "401937079.json.gz"
    assert gzip.decompress(cache.read_bytes()) == _summary_bytes("espn_summary_401937079.json")
    con.execute("DELETE FROM box_scores"); con.execute("DELETE FROM team_box_scores"); con.commit()

    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(nba_espn.requests, "get", boom)
    assert nba_espn.fetch_box_score(con, "2026-12-08_BOS_ATL", "401937079") == n
    assert _count(con, "team_box_scores") == 2
    # cache_only with nothing cached stores nothing and does not call the network
    assert nba_espn.fetch_box_score(con, "x", "000", cache_only=True) == 0


def test_fetch_box_scores_skips_stored_and_preseason(con, net):
    _game(con, "2026-12-08_BOS_ATL", "2026-12-08", "401937079")
    _game(con, "2026-11-23_PHX_NO", "2026-11-23", "401910042", stype=1)       # preseason
    _game(con, "2026-12-07_AAA_BBB", "2026-12-07", "401910042", status="scheduled")
    _game(con, "2026-11-22_PHX_NO", "2026-11-22", None)                          # no espn id
    assert nba_espn.fetch_box_scores(con, "2026-11-01") == 1
    assert [c[1]["event"] for c in net["calls"]] == ["401937079"]
    assert nba_espn.fetch_box_scores(con, "2026-11-01") == 0
    assert len(net["calls"]) == 1


def test_fetch_box_scores_partial_failure_returns_count(con, net, capsys):
    _game(con, "2026-12-08_BOS_ATL", "2026-12-08", "401937079")
    _game(con, "2026-11-23_PHX_NO", "2026-11-23", "000")  # unknown event id -> KeyError in the fake
    assert nba_espn.fetch_box_scores(con, "2026-11-01") == 1
    assert "2026-11-23_PHX_NO" in capsys.readouterr().out
    assert _count(con, "team_box_scores") == 2


def test_fetch_box_scores_all_failed_raises(con, net):
    _game(con, "2026-11-23_PHX_NO", "2026-11-23", "000")
    with pytest.raises(RuntimeError) as e:
        nba_espn.fetch_box_scores(con, "2026-11-01")
    assert "2026-11-23_PHX_NO" in str(e.value)


def test_fetch_box_scores_fills_null_season_type(con, net):
    _game(con, "2026-12-08_BOS_ATL", "2026-12-08", "401937079", stype=None)
    assert nba_espn.fetch_box_scores(con, "2026-12-01") == 2  # both games of the day, once typed by the scoreboard
    assert [c[1].get("dates") for c in net["calls"] if "scoreboard" in c[0]] == ["20261208"]
    assert {r[0] for r in con.execute("SELECT season_type FROM games")} == {2}


def test_fetch_box_score_does_not_cache_bad_summary(con, net, tmp_path, monkeypatch):
    bad = json.loads(_summary_bytes("espn_summary_401937079.json"))
    bad["header"]["competitions"][0]["status"]["type"]["name"] = "STATUS_IN_PROGRESS"
    monkeypatch.setattr(nba_espn.requests, "get", lambda *a, **k: _GzResp(json.dumps(bad).encode()))
    with pytest.raises(ValueError):
        nba_espn.fetch_box_score(con, "2026-12-08_BOS_ATL", "401937079")
    assert not (tmp_path / "raw" / "nba_espn_box" / "401937079.json.gz").exists()


def test_fetch_box_score_refetches_corrupt_cache_once(con, net, tmp_path):
    cache = tmp_path / "raw" / "nba_espn_box" / "401937079.json.gz"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"not gzip")
    assert nba_espn.fetch_box_score(con, "2026-12-08_BOS_ATL", "401937079") > 20
    assert len(net["calls"]) == 1
    cache.write_bytes(b"not gzip")
    with pytest.raises(Exception):
        nba_espn.fetch_box_score(con, "2026-12-08_BOS_ATL", "401937079", cache_only=True)
    assert len(net["calls"]) == 1


def test_backfill_refetches_cached_day_with_unsettled_games(net, tmp_path, monkeypatch):
    from fp.ingest import nba_backfill
    monkeypatch.setattr(nba_backfill, "today_et", lambda: "2026-12-20")
    c = nba_db.connect(tmp_path / "bf4.db")
    kw = dict(seasons=0, until="2026-12-10", start="2026-12-10", pace=0, out=lambda s: None)
    nba_backfill.run(c, **kw)
    assert len(net["calls"]) == 1
    nba_backfill.run(c, **kw)  # cached board still lists scheduled games: not trusted
    assert len(net["calls"]) == 2


def test_fetch_schedule_stale_lookback_is_30_days(con, fake_get):
    con.execute("INSERT INTO games(game_id, game_day, away_team, home_team, status) VALUES('g','2026-10-01','BOS','ATL','scheduled')")
    con.commit()
    nba_espn.fetch_schedule(con, "2026-12-14", back=0, ahead=0)
    assert [c[1]["dates"] for c in fake_get] == ["20261214"]


def test_backfill_second_run_makes_no_requests(net, tmp_path, monkeypatch):
    from fp.ingest import nba_backfill
    monkeypatch.setattr(nba_backfill, "today_et", lambda: "2026-12-10")
    c = nba_db.connect(tmp_path / "bf.db")
    nba_backfill.run(c, seasons=0, until="2026-12-09", start="2026-12-07", pace=0, out=lambda s: None)
    summ = [x for x in net["calls"] if "summary" in x[0]]
    boards = [x for x in net["calls"] if "scoreboard" in x[0]]
    assert len(boards) == 3 and len(summ) == 2  # 12-07 (empty), 12-08 (2 games), 12-09 (empty)
    assert _count(c, "team_box_scores") == 4
    assert {r[0] for r in c.execute("SELECT season FROM games")} == {2027}
    before = len(net["calls"])
    nba_backfill.run(c, seasons=0, until="2026-12-09", start="2026-12-07", pace=0, out=lambda s: None)
    assert len(net["calls"]) - before == 1  # only yesterday (12-09) is never read from disk
    before = len(net["calls"])
    nba_backfill.run(c, seasons=0, until="2026-12-08", start="2026-12-07", pace=0, out=lambda s: None)
    assert len(net["calls"]) == before


def test_backfill_403_stops(net, tmp_path, monkeypatch):
    from fp.ingest import nba_backfill
    monkeypatch.setattr(nba_backfill, "today_et", lambda: "2026-12-10")
    net["status"] = 403
    c = nba_db.connect(tmp_path / "bf2.db")
    with pytest.raises(nba_espn.Blocked):
        nba_backfill.run(c, seasons=0, until="2026-12-09", start="2026-12-07", pace=0, out=lambda s: None)
    assert len(net["calls"]) == 1


def test_backfill_retries_then_succeeds(net, tmp_path, monkeypatch):
    from fp.ingest import nba_backfill
    monkeypatch.setattr(nba_backfill, "today_et", lambda: "2026-12-10")
    sleeps = []
    monkeypatch.setattr(nba_espn.time, "sleep", lambda s: sleeps.append(s))
    real = nba_espn.requests.get
    seq = {"n": 0}

    def flaky(url, params=None, headers=None, timeout=None):
        seq["n"] += 1
        if seq["n"] == 1:
            return _GzResp(b"", 503)
        return real(url, params=params, headers=headers, timeout=timeout)
    monkeypatch.setattr(nba_espn.requests, "get", flaky)
    c = nba_db.connect(tmp_path / "bf3.db")
    nba_backfill.run(c, seasons=0, until="2026-12-08", start="2026-12-08", pace=0, out=lambda s: None)
    assert 5 in sleeps and _count(c, "games") == 2


def test_sleeper_injury_status_stored_and_updated(con):
    p = {"player_id": "9", "full_name": "A B", "team": "BOS", "position": "PG", "fantasy_positions": ["PG"],
         "status": "ACT", "injury_status": "Out"}
    q = {"player_id": "8", "full_name": "C D", "team": "BOS", "position": "C", "fantasy_positions": ["C"],
         "status": "ACT", "injury_status": None}
    nba_sleeper.load_players(con, {"9": p, "8": q})
    got = lambda: dict(con.execute("SELECT player_id, injury_status FROM players").fetchall())  # noqa: E731
    assert got() == {"9": "Out", "8": None}
    nba_sleeper.load_players(con, {"9": dict(p, injury_status=None), "8": dict(q, injury_status="GTD")})
    assert got() == {"9": None, "8": "GTD"}
