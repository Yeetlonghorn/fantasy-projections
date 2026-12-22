"""ESPN schedule/scores. CLI: python -m fp.ingest.espn --season 2026 --week 13"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
from pathlib import Path

import requests

from fp.db import connect
from fp.ingest.sites import ONE_REQUEST
from fp.teams import norm_team

URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
REGULAR_WEEKS = 18
_STATUS = {"pre": "scheduled", "in": "in_progress", "post": "final"}
_NAME = {"STATUS_POSTPONED": "postponed", "STATUS_CANCELED": "canceled"}  # ESPN gives these state "post"


def parse_events(data: dict, season: int, week: int) -> list[tuple]:
    out = []
    for ev in data.get("events", []):
        comp = ev["competitions"][0]
        t = {c["homeAway"]: c for c in comp["competitors"]}
        away, home = norm_team(t["away"]["team"]["abbreviation"]), norm_team(t["home"]["team"]["abbreviation"])
        if not away or not home:
            continue
        typ = ev["status"]["type"]
        status = _NAME.get(typ.get("name")) or _STATUS.get(typ.get("state"), "scheduled")
        ko = datetime.strptime(ev["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
        sc = (lambda c: int(c["score"]) if status in ("in_progress", "final") and c.get("score") not in (None, "") else None)
        out.append((f"{season}_{week:02d}_{away}_{home}", season, week, ko, away, home, ev["id"], status,
                    sc(t["away"]), sc(t["home"])))
    return out


def _espn_weeks(week: int) -> list[tuple[int, int]]:
    """(seasontype, week) to ask ESPN for, in order, until one has games. Our playoff weeks go on from the regular
    season (19 = wild card ... 22 = Super Bowl, as Sleeper and nflverse count); ESPN starts again at 1. It lists the Super
    Bowl under 5 when the Pro Bowl is its week 4 (2024, 2025), and under 4 otherwise (2026 as of December)."""
    if week <= REGULAR_WEEKS:
        return [(2, week)]
    n = week - REGULAR_WEEKS
    return [(3, 4), (3, 5)] if n == 4 else [(3, n)]


def download_schedule(season: int, week: int) -> list[tuple]:
    """The week's games. Games whose teams are not known yet, and the Pro Bowl, are left out."""
    rows = []
    for kind, number in _espn_weeks(week):
        with ONE_REQUEST["espn"]:
            r = requests.get(URL, params={"seasontype": kind, "week": number, "dates": season},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        RAW.mkdir(parents=True, exist_ok=True)
        (RAW / f"espn_scoreboard_{season}_{week}.json").write_bytes(r.content)
        rows = parse_events(r.json(), season, week)
        if rows:
            break
    return rows


def save_schedule(con, rows: list, season: int, week: int) -> int:
    with con:
        con.execute("DELETE FROM games WHERE season=? AND week=?", (season, week))
        con.executemany("INSERT OR REPLACE INTO games(game_id,season,week,kickoff_utc,away_team,home_team,espn_id,status,away_score,home_score) VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def fetch_schedule(con, season: int, week: int) -> int:
    return save_schedule(con, download_schedule(season, week), season, week)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--week", type=int, required=True)
    a = ap.parse_args()
    print("games:", fetch_schedule(connect(), a.season, a.week))
