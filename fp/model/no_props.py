"""No prop by kickoff means he does not play (ADR 0047). NFL running backs, receivers and tight ends only.

Close to kickoff the books have a prop on everyone who will play. A player nobody priced by then is projected as not
playing: no volume, 0 points, and the usage split (fp.model.usage) hands what he had to his teammates. It is a
projection rule, not an injury status, and it lasts one run: a price brings him back on the next one.

It only looks at a team whose props are really up: MIN_PRICED of its players priced, by prices fetched within MAX_AGE.
So a failed props download or a slow book changes nothing.

    python -m fp.model.no_props              what is set now
    python -m fp.model.no_props off          turn the rule off (or: on, or a number of hours before kickoff)
"""
from __future__ import annotations

import argparse
import math
import sqlite3
import sys
from datetime import datetime, timedelta
from typing import Collection, Dict, List, Mapping, NamedTuple, Optional, Set

from fp.ids import surname
from fp.teams import norm_team

SETTING = "nfl_no_props_hours"      # app_settings: 'on', 'off', or hours before kickoff. No row = DEFAULT
DEFAULT = "on"                      # the Owner, 2026-12-25, knowing teammates' average miss grew a little (ADR 0047)
HOURS = 12.0                        # 'on': the earliest time that passed in weeks 14 and 15 (fp.model.no_props_check)
MIN_PRICED = 5
MAX_AGE = timedelta(hours=2)        # refreshes are hourly on a game day: one may fail
COUNTED = ("QB", "RB", "WR", "TE")
SKILL = ("RB", "WR", "TE")


class Prices(NamedTuple):
    players: Mapping[str, datetime]             # player_id -> when his newest prop, of any kind, was fetched
    unmatched: Mapping[str, Collection[str]]    # team -> surnames on props we could not match to a player


def not_playing(roster: List[dict], prices: Prices, kickoff: Optional[datetime], now: datetime,
                hours: float = HOURS) -> Set[str]:
    """The player ids of one team's roster ({pid, name, pos, team, avail}) that no book priced. Empty unless the game
    starts within `hours` and the team's props are up. A prop whose name we could not match may be his, so anyone on
    the team with that surname is left alone."""
    if kickoff is None or not timedelta(0) < kickoff - now <= timedelta(hours=hours):
        return set()
    fresh = sum(1 for p in roster if p["pos"] in COUNTED and p["pid"] in prices.players
                and now - prices.players[p["pid"]] <= MAX_AGE)
    if fresh < MIN_PRICED:
        return set()
    return {p["pid"] for p in roster if p["pos"] in SKILL and p["avail"] > 0 and p["pid"] not in prices.players
            and surname(p["name"]) not in prices.unmatched.get(p["team"], ())}


def load_prices(con: sqlite3.Connection, season: int, week: int) -> Prices:
    from fp.model.project import _parse_ts
    players: Dict[str, datetime] = {}
    unmatched: Dict[str, Set[str]] = {}
    for r in con.execute("SELECT player_id, raw_name, team, MAX(fetched_at) AS at FROM props WHERE season=? AND week=?"
                         " GROUP BY player_id, raw_name, team", (season, week)):
        at = _parse_ts(r["at"])
        if r["player_id"] is None:
            unmatched.setdefault(norm_team(r["team"]), set()).add(surname(r["raw_name"]))
        elif at is not None:
            players[r["player_id"]] = max(at, players.get(r["player_id"], at))
    return Prices(players, unmatched)


# --------------------------------------------------------------------------- the switch
def hours_set(con: sqlite3.Connection) -> float:
    """Hours before kickoff from which the rule runs; 0 = off."""
    r = con.execute("SELECT value FROM app_settings WHERE key=?", (SETTING,)).fetchone()
    return _hours(DEFAULT if r is None else r[0])


def _hours(text: str) -> float:
    hours = 0.0 if text == "off" else HOURS if text == "on" else float(text)
    if not math.isfinite(hours) or hours < 0:
        raise ValueError("off, on, or a number of hours, not %r" % text)
    return hours


def main(argv: Optional[List[str]] = None) -> int:
    from fp import db
    ap = argparse.ArgumentParser(description="NFL: no prop by kickoff means he does not play (ADR 0047)")
    ap.add_argument("value", nargs="?", help="off, on, or hours before kickoff")
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    con = db.connect(a.db)
    try:
        if a.value is not None:
            _hours(a.value)         # a typing error must not be saved
            with con:
                con.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)", (SETTING, a.value))
        h = hours_set(con)
        print("no prop, no play: " + ("on from %g hours before kickoff" % h if h > 0 else "off"))
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
