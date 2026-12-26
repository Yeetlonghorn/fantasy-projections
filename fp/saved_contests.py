"""Saved contests: the double-ups and 50/50s the Owner builds lineups for, entered once on the optimizer page.

Kept in fp.db (like locked lineups) so every browser that opens the site sees the same ones. "Optimize for EV",
Cash % and the entry plan all use the contest chosen there.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timezone
from typing import List, Optional

TYPES = ("double_up", "fifty_fifty", "custom")


def _row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "sport": r["sport"], "name": r["name"], "type": r["type"], "entries": r["entries"],
            "paid": r["paid"], "fee": r["fee"], "prize": r["prize"], "multi": bool(r["multi"])}


def list_contests(con: sqlite3.Connection, sport: str) -> List[dict]:
    """The sport's saved contests, oldest first."""
    return [_row(r) for r in con.execute("SELECT * FROM saved_contests WHERE sport=? ORDER BY id", (sport,))]


def save(con: sqlite3.Connection, sport: str, c: dict, contest_id: Optional[int] = None) -> dict:
    """Add a contest, or change the saved one with contest_id. c = {name, type, entries, paid, fee, prize, multi}.
    ValueError = a plain reason it cannot be saved."""
    if c["type"] not in TYPES:
        raise ValueError("Contest must be a double-up, a 50/50 or custom.")
    if not 2 <= c["entries"] <= 1000000:
        raise ValueError("Entries must be from 2 to 1,000,000.")
    if not 1 <= c["paid"] < c["entries"]:
        raise ValueError("Places paid must be at least 1 and fewer than the entries.")
    for key, label in (("fee", "Entry fee"), ("prize", "Prize per paid place")):
        if not (math.isfinite(c[key]) and c[key] > 0):
            raise ValueError(f"{label} must be more than $0.")
    vals = (c["name"].strip()[:60], c["type"], c["entries"], c["paid"], c["fee"], c["prize"], int(c["multi"]))
    if contest_id is None:
        contest_id = con.execute(
            "INSERT INTO saved_contests (name, type, entries, paid, fee, prize, multi, sport, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)", vals + (sport, datetime.now(timezone.utc).isoformat())).lastrowid
    elif not con.execute("UPDATE saved_contests SET name=?, type=?, entries=?, paid=?, fee=?, prize=?, multi=?"
                         " WHERE id=? AND sport=?", vals + (contest_id, sport)).rowcount:
        raise ValueError("This contest was deleted. Add it again.")
    con.commit()
    return _row(con.execute("SELECT * FROM saved_contests WHERE id=?", (contest_id,)).fetchone())


def delete(con: sqlite3.Connection, contest_id: int) -> bool:
    n = con.execute("DELETE FROM saved_contests WHERE id=?", (contest_id,)).rowcount
    con.commit()
    return n > 0
