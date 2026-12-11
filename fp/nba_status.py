"""Who's playing (#7): one status per player per NBA game day (shared contract, CEO-owned).

Source order (nba-plan "Who's OUT"): the player's row on RotoWire's lineups page for the game day (lineups table);
when he has no row there (not listed, or the page could not be read), his Sleeper injury status (players table).
Sleeper only knows today's status, so it is used only for today's and later game days; a past game day (old days,
backtests) uses its kept lineups rows alone.

Status codes: 'OUT' (0 minutes, his minutes go to teammates), 'DOUBT' (treated as OUT too, setting out_statuses),
'QUES', 'PROB', 'GTD', 'DTD' (minutes unchanged; a chance he sits widens Floor/Median/Ceiling, setting sit_chance),
None (no injury news). An unknown tag is kept upper-cased and never means OUT.
starter = the team card's lineup status ('expected' | 'confirmed') when the player is one of RotoWire's five.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Dict, Iterable, Optional

OUT = "OUT"

# RotoWire lineup tags (lineup__inj) -> status. OFS = out for season.
ROTOWIRE = {"out": OUT, "ofs": OUT, "susp": OUT, "doubt": "DOUBT", "ques": "QUES", "prob": "PROB"}
# Sleeper injury_status -> status.
SLEEPER = {"out": OUT, "ir": OUT, "sus": OUT, "suspended": OUT, "doubtful": "DOUBT", "questionable": "QUES",
           "probable": "PROB", "gtd": "GTD", "dtd": "DTD"}


def _code(tag: Optional[str], table: Dict[str, str]) -> Optional[str]:
    t = (tag or "").strip()
    if not t:
        return None
    return table.get(t.lower(), t.upper())


def resolve(lineup_row: Optional[dict], sleeper_injury: Optional[str]) -> dict:
    """{status, source, starter, injury}: the RotoWire row wins whenever it exists; else Sleeper; else no news.
    injury = the source's own word (e.g. 'Ques', 'GTD')."""
    if lineup_row is not None:
        starter = (lineup_row.get("lineup") or "expected") if lineup_row.get("starter") else None
        return {"status": _code(lineup_row.get("injury"), ROTOWIRE), "source": "rotowire", "starter": starter,
                "injury": lineup_row.get("injury")}
    st = _code(sleeper_injury, SLEEPER)
    return {"status": st, "source": "sleeper" if st else None, "starter": None, "injury": sleeper_injury or None}


def today_et() -> str:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def is_out(st: Optional[dict], out_statuses: Iterable[str] = (OUT,)) -> bool:
    """True when the status takes the player's minutes away. out_statuses: the NBA setting of that name
    (default ['OUT', 'DOUBT'] since 2026-12-11; OUT only for older runs)."""
    return bool(st) and st.get("status") in set(out_statuses)


def day_status(con: sqlite3.Connection, game_day: str,
               player_ids: Optional[Iterable[str]] = None, today: Optional[str] = None) -> Dict[str, dict]:
    """resolve() for every player on a team playing on the game day (or only player_ids). A player with several
    lineups rows that day (should not happen) uses his starter row first, then the newest. today = ET date
    (default now); before it, the Sleeper fallback is off."""
    use_sleeper = game_day >= (today or today_et())
    rows: Dict[str, dict] = {}
    for r in con.execute(
            "SELECT player_id, starter, lineup, injury, fetched_at FROM lineups WHERE game_day=? AND player_id IS NOT "
            "NULL ORDER BY starter ASC, fetched_at ASC", (game_day,)):
        rows[r[0]] = {"starter": r[1], "lineup": r[2], "injury": r[3]}  # later rows (starter, newer) win
    teams = set()
    for g in con.execute("SELECT home_team, away_team FROM games WHERE game_day=?", (game_day,)):
        teams.update(g)
    want = None if player_ids is None else set(player_ids)
    out: Dict[str, dict] = {}
    for pid, team, inj in con.execute("SELECT player_id, team, injury_status FROM players"):
        if (want is None and team in teams) or (want is not None and pid in want):
            out[pid] = resolve(rows.get(pid), inj if use_sleeper else None)
    return out


def pulled_props(con: sqlite3.Connection, game_day: str) -> Dict[str, str]:
    """player_id -> when his props disappeared (props.pulled_at), for players whose kept rows are marked pulled."""
    return {r[0]: r[1] for r in con.execute(
        "SELECT player_id, MAX(pulled_at) FROM props WHERE game_day=? AND pulled_at IS NOT NULL AND player_id IS NOT "
        "NULL GROUP BY player_id", (game_day,))}
