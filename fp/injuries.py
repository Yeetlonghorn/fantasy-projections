"""NFL injury status per player for one week's projections (ADR 0028).

Sleeper leaves a player's Out from last week's game on him when the new week starts. That Out says nothing about
the new game, so for the new week he counts as Questionable and is projected as if he plays, until there is news:
Sleeper changes his status, or posts news about him (`news_updated`) after the week began while still listing him Out.
IR, PUP, suspended, inactive-roster and Doubtful players are never carried.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

WEEK_START_HOUR = 9   # UTC on Tuesday (4-5 am ET): Monday night is over, no new game report is out yet
CARRIED_STATUS = "Questionable"
# players.status (roster status, not injury status) of players who can't simply come back next week
NOT_CARRIED_ROSTER = {"inactive", "practice squad", "injured reserve", "physically unable to perform", "suspended",
                      "non football injury"}


def week_start(con: sqlite3.Connection, season: int, week: int) -> Optional[datetime]:
    """The Tuesday morning before the week's first kickoff; None when the schedule isn't in."""
    r = con.execute("SELECT MIN(kickoff_utc) FROM games WHERE season=? AND week=?", (season, week)).fetchone()
    if not r or not r[0]:
        return None
    ko = datetime.fromisoformat(str(r[0]).replace("Z", "+00:00"))
    ko = ko.replace(tzinfo=timezone.utc) if ko.tzinfo is None else ko.astimezone(timezone.utc)
    t = (ko - timedelta(days=(ko.weekday() - 1) % 7)).replace(hour=WEEK_START_HOUR, minute=0, second=0, microsecond=0)
    return t if t <= ko else t - timedelta(days=7)


def week_statuses(con: sqlite3.Connection, season: int, week: int) -> Dict[str, dict]:
    """player_id -> {status, detail, carried_out} from each player's latest injury row. carried_out: his Out is
    left over from before this week, so status is 'Questionable' and he is projected as if he plays."""
    start = week_start(con, season, week)
    out: Dict[str, dict] = {}
    for r in con.execute(
            """SELECT i.player_id, i.status, i.detail, i.news_updated, p.status AS roster_status
               FROM injuries i LEFT JOIN players p ON p.player_id = i.player_id
               WHERE i.player_id IS NOT NULL ORDER BY i.updated_at"""):
        status, news = r["status"], r["news_updated"]
        carried = bool(
            start and news is not None                       # no news time: can't tell how old the Out is, keep it
            and (status or "").strip().lower() == "out"
            and (r["roster_status"] or "").strip().lower() not in NOT_CARRIED_ROSTER
            and news / 1000 < start.timestamp())
        out[r["player_id"]] = {"status": CARRIED_STATUS if carried else status, "detail": r["detail"],
                               "carried_out": carried}
    return out
