"""Locked lineups: finished lineups the Owner saved from the optimizer, both sports, to late swap from later.

Kept in fp.db (like the contest history) so every browser that opens the site sees the same ones. A saved lineup
holds the players and slots as they were built and is never changed; a swap makes a new lineup.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Dict, List

from fp.optimizer import dk, nba

SLOTS = {"nfl": dk.SLOTS, "nba": nba.SLOTS}
_START = {"nfl": "kickoff_utc", "nba": "tip_utc"}


def _row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "sport": r["sport"], "draft_group_id": r["draft_group_id"], "salary": r["salary"],
            "proj": r["proj"], "created_at": r["created_at"], "players": json.loads(r["players"])}


def list_lineups(con: sqlite3.Connection, sport: str, draft_group_id: int) -> List[dict]:
    """The slate's locked lineups, oldest first."""
    return [_row(r) for r in con.execute(
        "SELECT * FROM locked_lineups WHERE sport=? AND draft_group_id=? ORDER BY id", (sport, draft_group_id))]


def save(con: sqlite3.Connection, salaries: sqlite3.Connection, sport: str, draft_group_id: int,
         players: List[Dict]) -> dict:
    """Save one lineup; players = [{dk_player_id, slot, proj}] as the optimizer built it. Names, teams, salaries
    and start times come from the slate's salary rows (salaries = that sport's database). Saving the same players
    in the same slots again returns the one already saved. ValueError = not a full lineup of this slate."""
    slots = SLOTS[sport]
    if sorted(p["slot"] for p in players) != sorted(slots):
        raise ValueError("A locked lineup needs exactly these slots: " + ", ".join(slots))
    if len({p["dk_player_id"] for p in players}) != len(players):
        raise ValueError("The same player is in the lineup twice.")
    out = []
    for p in sorted(players, key=lambda p: slots.index(p["slot"])):
        r = salaries.execute(
            f"SELECT name, team, position, salary, {_START[sport]} AS start_utc FROM dk_salaries "
            "WHERE draft_group_id=? AND dk_player_id=?", (draft_group_id, p["dk_player_id"])).fetchone()
        if r is None:
            raise ValueError(f"Player {p['dk_player_id']} is not on this slate.")
        out.append({"dk_player_id": p["dk_player_id"], "slot": p["slot"], "name": r["name"], "team": r["team"],
                    "position": r["position"], "salary": r["salary"], "start_utc": r["start_utc"],
                    "proj": p["proj"]})
    key = ",".join(sorted(f"{p['slot']}:{p['dk_player_id']}" for p in out))
    con.execute(
        "INSERT OR IGNORE INTO locked_lineups (sport, draft_group_id, lineup_key, salary, proj, players, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (sport, draft_group_id, key, sum(p["salary"] for p in out), round(sum(p["proj"] for p in out), 2),
         json.dumps(out), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    con.commit()
    return _row(con.execute("SELECT * FROM locked_lineups WHERE sport=? AND draft_group_id=? AND lineup_key=?",
                            (sport, draft_group_id, key)).fetchone())


def delete(con: sqlite3.Connection, lineup_id: int) -> bool:
    """True when it existed."""
    n = con.execute("DELETE FROM locked_lineups WHERE id=?", (lineup_id,)).rowcount
    con.commit()
    return n > 0
