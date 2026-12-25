"""Reading one ESPN fantasy football league (read only) and the ESPN sign-in it needs.

    raw = download(league_id, season)      # network only, never touches a database
    league = parse(raw, my_swid)

A private league needs the Owner's two ESPN cookies, espn_s2 and SWID. They let anyone act as the Owner on ESPN, so they
stay in one git-ignored file on this computer: never in the database (it is copied to other computers), an API answer,
an error message or a log.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional

import requests

from fp import db
from fp.ingest.sites import ONE_REQUEST
from fp.teams import norm_team

URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/segments/0/leagues/{league_id}"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "espn_league"
# Only players on waivers: everyone else who is on no fantasy team is a free agent.
WAIVERS_FILTER = {"players": {"filterStatus": {"value": ["WAIVERS"]}, "limit": 3000,
                              "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}
POSITION = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 7: "P", 9: "DL", 10: "DL", 11: "LB", 12: "DB", 13: "DB",
            14: "HC", 15: "TQB", 16: "DST"}
PRO_TEAM = {1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN",
            11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG", 20: "NYJ",
            21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WAS", 29: "CAR", 30: "JAX",
            33: "BAL", 34: "HOU"}


class LeagueError(RuntimeError):
    """A sync that did not work, in words for the page. Never contains the sign-in."""


# --------------------------------------------------------------------------- the sign-in
class SignIn(NamedTuple):
    espn_s2: str
    swid: str

    def __repr__(self) -> str:      # so a traceback or a print can't show it
        return "SignIn(hidden)"

    __str__ = __repr__


def sign_in_path() -> Path:
    """Next to the database this site uses, in a file git ignores."""
    return Path(db.DB_PATH).with_name("espn_cookies.json")


def saved_sign_in() -> Optional[SignIn]:
    try:
        d = json.loads(sign_in_path().read_text(encoding="utf-8"))
        return SignIn(d["espn_s2"], d["swid"])
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        raise LeagueError("The saved ESPN sign-in can't be read. Connect the league again on the PC.") from None


def save_sign_in(s: SignIn) -> None:
    path = sign_in_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".new")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"espn_s2": s.espn_s2, "swid": s.swid}, f)
    os.replace(str(tmp), str(path))


def clean_sign_in(espn_s2: str, swid: str) -> Optional[SignIn]:
    """What the Owner pasted, tidied; None when both boxes are empty."""
    def tidy(v: str, name: str) -> str:
        v = v.strip().strip("\"'").strip()
        return v[len(name) + 1:] if v.lower().startswith(name.lower() + "=") else v
    s2, sw = tidy(espn_s2, "espn_s2"), tidy(swid, "SWID")
    if not s2 and not sw:
        return None
    if not s2 or not sw:
        raise LeagueError("Fill in both espn_s2 and SWID, or neither.")
    sw = "{" + sw.strip("{}").upper() + "}"
    if not re.fullmatch(r"\{[0-9A-F-]{36}\}", sw):
        raise LeagueError("That SWID does not look right: it is a code like {XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}.")
    if not re.fullmatch(r"[A-Za-z0-9%+/=_.*~-]{20,}", s2):
        raise LeagueError("That espn_s2 does not look right: copy the whole value, without spaces.")
    return SignIn(s2, sw)


def league_number(text: str) -> str:
    """The league's number from its link (…leagueId=123…) or the number itself."""
    text = text.strip()
    m = re.search(r"leagueId=(\d+)", text, re.I) or re.fullmatch(r"(\d+)", text)
    if not m or len(m.group(1)) > 20:
        raise LeagueError("Paste the league's link from ESPN (it has leagueId= in it) or its number.")
    return m.group(1)


# --------------------------------------------------------------------------- download
def _get(url: str, params: Any, sign_in: Optional[SignIn], headers: Optional[Dict[str, str]] = None) -> dict:
    headers = {"User-Agent": "Mozilla/5.0", **(headers or {})}
    if sign_in:
        headers["Cookie"] = f"espn_s2={sign_in.espn_s2}; SWID={sign_in.swid}"
    try:
        with ONE_REQUEST["espn"]:       # no redirects: the sign-in goes to this address only
            r = requests.get(url, params=params, headers=headers, timeout=30, allow_redirects=False)
    except requests.RequestException as e:
        raise LeagueError(f"ESPN could not be reached ({type(e).__name__}).") from None
    if r.status_code in (401, 403):
        raise LeagueError("ESPN refused the saved sign-in for this league: it may have expired. Connect the league "
                          "again on the PC." if sign_in else
                          "ESPN says this league is private. Connect it on the PC with your ESPN sign-in.")
    if r.status_code == 404:
        raise LeagueError("ESPN has no football league with this number this season.")
    if r.status_code != 200:
        raise LeagueError(f"ESPN answered with error {r.status_code}.")
    try:
        d = r.json()
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise LeagueError("ESPN's answer could not be read.")
    return d


def download(league_id: str, season: int, sign_in: Optional[SignIn] = None) -> dict:
    """{"league": rosters, teams, settings and matchups, "waivers": players on waivers}, as ESPN sends them."""
    url = URL.format(season=season, league_id=league_id)
    league = _get(url, [("view", v) for v in ("mTeam", "mRoster", "mSettings", "mMatchupScore")], sign_in)
    waivers = _get(url, {"view": "players_wl"}, sign_in, {"X-Fantasy-Filter": json.dumps(WAIVERS_FILTER)})
    raw = {"league": league, "waivers": waivers}
    _keep_raw(league_id, season, raw)
    return raw


def is_public(league_id: str, season: int) -> bool:
    """ESPN shows this league to anyone, so reading it says nothing about a sign-in."""
    try:
        _get(URL.format(season=season, league_id=league_id), {"view": "mSettings"}, None)
        return True
    except LeagueError:
        return False


def _keep_raw(league_id: str, season: int, raw: dict) -> None:
    """The latest raw answer, without the league members' names and ids (the Owner's id is half of the sign-in)."""
    league = {k: v for k, v in raw["league"].items() if k != "members"}
    league["teams"] = [{k: v for k, v in t.items() if k not in ("owners", "primaryOwner")}
                       for t in league.get("teams") or []]
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / f"{season}_{league_id}.json").write_text(json.dumps({**raw, "league": league}), encoding="utf-8")


# --------------------------------------------------------------------------- parse
def _player(p: dict) -> Dict[str, Any]:
    return {"espn_id": int(p["id"]), "name": p.get("fullName") or f"ESPN player {p['id']}",
            "position": POSITION.get(p.get("defaultPositionId")), "nfl_team": norm_team(PRO_TEAM.get(p.get("proTeamId"))),
            "eligible": [int(s) for s in p.get("eligibleSlots") or []]}


def _matchups(d: dict) -> Optional[Dict[str, Any]]:
    """This week's matchups: {weeks: the NFL weeks they last, pairs: [{home, away, home_points, away_points}]}. away
    None = no opponent (a playoff bye). The points are those brought into this week: earlier weeks of the same matchup,
    ESPN's adjustment and the league's home bonus. None = ESPN's answer does not have them (it is never a sync error)."""
    try:
        week, sched, rules = int(d["scoringPeriodId"]), d["settings"]["scheduleSettings"], d["settings"]["scoringSettings"]
        period, weeks = next((int(k), sorted(int(w) for w in v)) for k, v in sched["matchupPeriods"].items()
                             if week in [int(w) for w in v])

        def before(side: dict) -> float:
            by_week = side.get("pointsByScoringPeriod") or {}
            return float(side.get("adjustment") or 0.0) + sum(float(by_week[str(w)]) for w in weeks if w < week)
        pairs = []
        for m in d["schedule"]:
            if int(m["matchupPeriodId"]) != period or not (m.get("home") or m.get("away")):
                continue
            home, away = m.get("home") or m["away"], m.get("away") if m.get("home") else None
            playoff = (m.get("playoffTierType") or "NONE") != "NONE"
            bonus = float(rules.get("playoffHomeTeamBonus" if playoff else "homeTeamBonus") or 0.0)
            pairs.append({"home": int(home["teamId"]), "away": int(away["teamId"]) if away else None,
                          "home_points": round(before(home) + bonus, 2),
                          "away_points": round(before(away), 2) if away else None})
        return {"weeks": weeks, "pairs": pairs}
    except (KeyError, TypeError, ValueError, AttributeError, StopIteration):
        return None


def _week_points(player: dict, season: int, week: int) -> Optional[float]:
    """The league points ESPN gives a player this week so far: 0 without any, None when ESPN sent no stats of his."""
    if "stats" not in player:
        return None
    return round(sum(float(x.get("appliedTotal") or 0.0) for x in player["stats"]     # source 0 = real, split 1 = one week
                     if (x.get("statSourceId"), x.get("statSplitTypeId"), x.get("seasonId"), x.get("scoringPeriodId"))
                     == (0, 1, season, week)), 2)


def parse(raw: dict, my_swid: Optional[str] = None) -> Dict[str, Any]:
    """{season, week, name, my_team_id (from my_swid, None = no team of his), slots {id: count}, scoring [items],
    teams [{team_id, name}], players [{espn_id, team_id, name, position, nfl_team, slot, eligible, locked,
    points (ESPN's, this week so far; None = not sent)}], matchups (see _matchups)}. team_id None = on waivers."""
    d = raw["league"]
    try:
        settings = d["settings"]
        kind = str(settings["scoringSettings"].get("scoringType") or "")
        slots = {int(k): int(v) for k, v in settings["rosterSettings"]["lineupSlotCounts"].items() if v}
        scoring = [{"statId": int(i["statId"]), "points": float(i.get("points") or 0.0),
                    "pointsOverrides": {str(k): float(v) for k, v in (i.get("pointsOverrides") or {}).items()}}
                   for i in settings["scoringSettings"]["scoringItems"]]
        teams, players, mine = [], [], []
        season, week = int(d["seasonId"]), int(d["scoringPeriodId"])
        for t in d["teams"]:
            tid = int(t["id"])
            name = t.get("name") or f"{t.get('location') or ''} {t.get('nickname') or ''}".strip() or f"Team {tid}"
            teams.append({"team_id": tid, "name": name})
            if my_swid and my_swid.upper() in [str(o).upper() for o in t.get("owners") or []]:
                mine.append(tid)
            for e in t["roster"]["entries"]:
                pool = e["playerPoolEntry"]
                players.append({**_player(pool["player"]), "team_id": tid, "slot": int(e["lineupSlotId"]),
                                "locked": bool(pool.get("lineupLocked")),
                                "points": _week_points(pool["player"], season, week)})
        taken = {p["espn_id"] for p in players}
        players += [{**_player(w["player"]), "team_id": None, "slot": None, "locked": False, "points": None}
                    for w in raw["waivers"]["players"] if int(w["player"]["id"]) not in taken]
        out = {"season": season, "week": week,
               "name": settings.get("name") or f"League {d['id']}"}
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise LeagueError(f"ESPN's answer is not in the expected form ({type(e).__name__}: {e}).") from None
    if "CATEG" in kind or "ROTO" in kind:
        raise LeagueError("This league is scored by categories, not points, so it has no league points.")
    if not teams or not slots:
        raise LeagueError("ESPN's answer has no teams or lineup slots.")
    return {**out, "my_team_id": mine[0] if mine else None, "slots": slots, "scoring": scoring, "teams": teams,
            "players": players, "matchups": _matchups(d)}
