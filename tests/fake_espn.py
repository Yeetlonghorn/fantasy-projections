"""A made-up ESPN league in the form ESPN sends it (checked against a real public league and ESPN's public default
settings, 2026-12-23), over the teams of tests/fixtures_quant.py."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from fp.names import search_name

DEFAULTS = json.loads((Path(__file__).parent / "fixtures" / "espn" / "ppr_defaults.json").read_text(encoding="utf-8"))
SWID = "{12345678-ABCD-4321-ABCD-1234567890AB}"
S2 = "AEBsecretsecretsecretsecret%2Fsecret%3D"
PRO = {"BUF": 2, "KC": 12, "NYG": 19, "PHI": 21, "CHI": 3, None: 0}
KIND = {"QB": (1, [0, 7, 20, 21]), "RB": (2, [2, 3, 23, 7, 20, 21]), "WR": (3, [3, 4, 5, 23, 7, 20, 21]),
        "TE": (4, [5, 6, 23, 7, 20, 21]), "K": (5, [17, 20, 21]), "DST": (16, [16, 20, 21]),
        "LB": (11, [10, 15, 20, 21]), "DL": (10, [9, 11, 15, 20, 21]), "DB": (13, [13, 14, 15, 20, 21])}


def spell(name):
    """The fixture's 'Kc WR2' as a name that can be matched: digits are dropped from names (fp.names)."""
    for digit, word in (("1", "one"), ("2", "two"), ("3", "three"), ("4", "four")):
        name = name.replace(digit, word)
    return name


def name_players(con):
    """Names that can be matched, and the DSTs Sleeper lists as players."""
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) VALUES (?,?,?,'DEF',?,'Active')",
                    [(t, f"{t} Defense", search_name(f"{t} Defense"), t) for t in ("BUF", "KC", "NYG", "PHI")])
    for r in con.execute("SELECT player_id, full_name FROM players").fetchall():
        n = spell(r["full_name"])
        con.execute("UPDATE players SET full_name=?, search_name=? WHERE player_id=?", (n, search_name(n), r["player_id"]))
    con.commit()


def player(espn_id, name, position, team):
    kind, eligible = KIND[position]
    return {"id": espn_id, "fullName": spell(name), "defaultPositionId": kind, "proTeamId": PRO[team], "eligibleSlots": eligible}


def entry(espn_id, name, position, team, slot, locked=False):
    return {"lineupSlotId": slot, "playerId": espn_id, "playerPoolEntry": {
        "id": espn_id, "lineupLocked": locked, "status": "ONTEAM", "player": player(espn_id, name, position, team)}}


# The Owner's team: RB2 is on the bench although he is projected above the FLEX, WR2 of PHI is Out in the fixture.
MINE = [entry(1, "Kc QB1", "QB", "KC", 0), entry(2, "Kc RB1", "RB", "KC", 2), entry(3, "Nyg RB2", "RB", "NYG", 2),
        entry(4, "Phi RB1", "RB", "PHI", 20), entry(5, "Kc WR1", "WR", "KC", 4), entry(6, "Phi WR2", "WR", "PHI", 4),
        entry(7, "Buf WR2", "WR", "BUF", 20), entry(8, "Phi TE1", "TE", "PHI", 6), entry(9, "Buf WR3", "WR", "BUF", 23),
        entry(10, "Buf K1", "K", "BUF", 17), entry(-16021, "Eagles D/ST", "DST", "PHI", 16),
        entry(11, "Buf WR1", "WR", "BUF", 21), entry(12, "Nobody Known", "WR", "BUF", 20)]
OTHERS = [entry(21, "Buf QB1", "QB", "BUF", 0), entry(22, "Phi WR1", "WR", "PHI", 4), entry(23, "Total Stranger", "RB", "KC", 2)]
WAIVERS = [player(31, "Nyg WR1", "WR", "NYG"), player(32, "Kc TE1", "TE", "KC")]


def played(e, points, week=13, season=2026):
    """The same roster entry with the points ESPN gave him this week, next to its own projection and last week's."""
    e = copy.deepcopy(e)
    e["playerPoolEntry"]["player"]["stats"] = [
        {"seasonId": season, "scoringPeriodId": w, "statSourceId": source, "statSplitTypeId": 1, "appliedTotal": v}
        for w, source, v in ((week, 0, points), (week, 1, 99.0), (week - 1, 0, 88.0))]
    return e


def versus(home=1, away=2, weeks=(13,), week=13, home_before=(), away_before=(), adjustment=0.0):
    """ESPN's schedule entry (mMatchupScore) and the weeks its matchup lasts."""
    def side(team, before):
        return {"teamId": team, "adjustment": adjustment, "totalPoints": 0.0,
                "pointsByScoringPeriod": {**{str(w): p for w, p in zip(weeks, before)}, str(week): 7.0}}
    m = {"id": 5, "matchupPeriodId": 9, "playoffTierType": "NONE", "winner": "UNDECIDED", "home": side(home, home_before)}
    if away is not None:
        m["away"] = side(away, away_before)
    old = {"id": 4, "matchupPeriodId": 8, "home": side(1, ()), "away": side(3, ())}
    return {"schedule": [old, m], "periods": {"8": [min(weeks) - 1], "9": list(weeks)}}


def answer(mine=None, others=None, waivers=None, week=13, season=2026, name="Made-up League", scoring=None, slots=None,
           owner=SWID, matchup=None):
    settings = copy.deepcopy(DEFAULTS["settings"])
    settings["name"] = name
    if scoring is not None:
        settings["scoringSettings"]["scoringItems"] = scoring
    for k, v in (slots or {}).items():
        settings["rosterSettings"]["lineupSlotCounts"][str(k)] = v
    matchup = matchup or versus(weeks=(week,), week=week)
    settings["scheduleSettings"] = {"matchupPeriods": matchup["periods"]}
    teams = [{"id": 1, "name": "My Team", "owners": [owner], "primaryOwner": owner,
              "roster": {"entries": MINE if mine is None else mine}},
             {"id": 2, "location": "The", "nickname": "Rivals", "owners": ["{99999999-0000-0000-0000-000000000000}"],
              "roster": {"entries": OTHERS if others is None else others}}]
    return {"league": {"id": 777, "seasonId": season, "scoringPeriodId": week, "settings": settings, "teams": teams,
                       "schedule": matchup["schedule"],
                       "members": [{"id": owner, "firstName": "Real", "lastName": "Name"}]},
            "waivers": {"players": [{"player": p} for p in (WAIVERS if waivers is None else waivers)]}}


class Response:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


class Site:
    """Stands in for requests.get in fp.league.espn. A league is private: it answers only to the right cookies."""

    def __init__(self, raw=None, private=True):
        self.raw, self.private, self.down, self.calls = raw or answer(), private, None, []

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=None):
        assert timeout == 30 and allow_redirects is False and headers["User-Agent"] == "Mozilla/5.0"
        self.calls.append(url)
        if self.down:
            raise self.down
        if self.private and headers.get("Cookie") != f"espn_s2={S2}; SWID={SWID}":
            return Response({"messages": ["You are not authorized to view this League."]}, 401)
        return Response(self.raw["waivers"] if "X-Fantasy-Filter" in headers else self.raw["league"])
