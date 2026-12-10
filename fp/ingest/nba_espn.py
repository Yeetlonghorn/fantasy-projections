"""ESPN NBA schedule/scores, one ET day per request. CLI: python -m fp.ingest.nba_espn --day 2026-12-10"""
from __future__ import annotations

import argparse
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

from fp import nba_db
from fp.nba_teams import norm_team

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
_STATE = {"pre": "scheduled", "in": "in_progress", "post": "final"}
_NAME = {"STATUS_POSTPONED": "postponed", "STATUS_CANCELED": "canceled", "STATUS_SUSPENDED": "suspended"}
_SETTLED = ("final", "postponed", "canceled")


def _parse_tip(s):
    """ESPN dates are '2026-12-11T03:00Z' or '...T03:00:00Z'; None if unparseable."""
    try:
        s = str(s)
        if s.count(":") == 1:
            s = s.replace("Z", ":00Z")
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def parse_scoreboard(data: dict) -> list[tuple]:
    out = []
    for ev in data.get("events", []):
        comp = ev["competitions"][0]
        t = {c["homeAway"]: c for c in comp["competitors"]}
        away, home = norm_team(t["away"]["team"]["abbreviation"]), norm_team(t["home"]["team"]["abbreviation"])
        if not away or not home:
            continue
        tip = _parse_tip(ev.get("date"))
        if tip is None:
            continue
        day = tip.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        st = ev["status"]["type"]
        status = _NAME.get(st.get("name")) or _STATE.get(st.get("state"), "scheduled")
        sc = (lambda c: int(c["score"]) if status in ("in_progress", "final", "suspended") and c.get("score") not in (None, "") else None)
        out.append(("{}_{}_{}".format(day, away, home), day, tip.strftime("%Y-%m-%dT%H:%M:%SZ"), away, home,
                    str(ev["id"]), status, sc(t["away"]), sc(t["home"])))
    return out


def fetch_day(con, game_day: str) -> int:
    ymd = game_day.replace("-", "")
    r = requests.get(URL, params={"dates": ymd}, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / "nba_espn_scoreboard_{}.json".format(ymd)).write_bytes(r.content)
    rows = [x for x in parse_scoreboard(r.json()) if x[1] == game_day]
    with con:
        con.execute("DELETE FROM games WHERE game_day=?", (game_day,))
        con.executemany("INSERT INTO games(game_id, game_day, tip_utc, away_team, home_team, espn_id, status, "
                        "away_score, home_score) VALUES(?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def fetch_schedule(con, center: str, back: int = 2, ahead: int = 6) -> int:
    c = date.fromisoformat(center)
    total, first = 0, True
    start = (c - timedelta(days=back)).isoformat()
    marks = ",".join("?" * len(_SETTLED))
    stale = [x[0] for x in con.execute(
        "SELECT DISTINCT game_day FROM games WHERE game_day < ? AND COALESCE(status,'') NOT IN ({}) "
        "ORDER BY game_day".format(marks), (start,) + _SETTLED)]
    days = stale + [(c + timedelta(days=i)).isoformat() for i in range(-back, ahead + 1)]
    for day in days:
        if day < center:
            sts = [x[0] for x in con.execute("SELECT status FROM games WHERE game_day=?", (day,))]
            if sts and all(s in _SETTLED for s in sts):
                continue
        if not first:
            time.sleep(0.5)
        first = False
        total += fetch_day(con, day)
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=datetime.now(ZoneInfo("America/New_York")).date().isoformat())
    a = ap.parse_args()
    print("games:", fetch_schedule(nba_db.connect(), a.day))
