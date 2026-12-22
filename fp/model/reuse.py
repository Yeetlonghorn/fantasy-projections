"""Keeps the calculations that depend only on past games, so the next run in the same server process can reuse them.

Between two refreshes only prices, lines, injuries and lineups change; the player history is the same. A run opens the
store for its slate (NBA: game day, NFL: season and week) with the SQL that reads every stored value the history is
built from. The answer is hashed. The same hash as last time means the same history, whoever wrote to the database
since (backfill, tuning, a stat correction, a player matched later), so nothing here trusts a "data changed" flag.

    with STORE.open(con, slate, checks) as saved:
        rates = saved.get("rates", settings_used, lambda: rate_tables(con, ...))

* A value is reused only for the same database file, slate, stored data and settings_used.
* Everything inside the `with` reads one moment of the database: nothing can be saved under the wrong hash.
* Only history belongs here: never prices, minutes from prices, injuries or lineups.
* Saved values are shared between runs. Save things nobody changes: tuples, read-only arrays and mappings.
* Memory only. At most KEEP slates per sport; the earliest slate goes first, so backtests of past days cannot push out
  today's.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

KEEP = 3

Check = Tuple[str, Sequence[Any]]      # SQL giving one row, and its arguments


def text(name: str) -> str:
    """SQL for all values of a text column as one string, in row order. Control characters keep values apart."""
    return "group_concat(ifnull(%s, char(30)), char(31))" % name


def whole(name: str) -> str:
    """The same for a whole-number column (the default separator is faster, and numbers have no commas)."""
    return "group_concat(ifnull(%s, '-'))" % name


def real(name: str) -> str:
    """The same for a REAL column, exact. Most values are 0 or whole; writing those as integers is much faster."""
    return ("group_concat(CASE WHEN {0} = 0 THEN 0 WHEN {0} = CAST({0} AS INTEGER) THEN CAST({0} AS INTEGER) "
            "ELSE quote({0}) END)").format(name)


def fingerprint(con: sqlite3.Connection, checks: Sequence[Check]) -> bytes:
    h = hashlib.sha256()
    for sql, args in checks:
        for joined in con.execute(sql, tuple(args)).fetchone():
            data = b"" if joined is None else str(joined).encode("utf-8", "surrogatepass")
            h.update(b"%d:" % len(data))
            h.update(data)
    return h.digest()


class Slate:
    """The saved values of one slate and one state of the stored data."""

    def __init__(self, stamp: Optional[bytes]):
        self.stamp = stamp                                  # None: never kept
        self._parts: Dict[str, Tuple[str, Any]] = {}

    def get(self, part: str, settings_used: Any, calculate: Callable[[], Any]) -> Any:
        # key order is part of the key on purpose: a few results follow the order of the settings
        key = json.dumps(settings_used)
        had = self._parts.get(part)
        if had is not None and had[0] == key:
            return had[1]
        value = calculate()                                 # an error passes through and nothing is saved
        self._parts[part] = (key, value)
        return value


class Store:
    def __init__(self, keep: int = KEEP):
        self.keep = keep
        self._lock = threading.Lock()
        self._slates: Dict[Tuple[Any, str], Slate] = {}     # (slate, database file) -> Slate, least recent first

    def clear(self) -> None:
        with self._lock:
            self._slates.clear()

    def slates(self) -> List[Any]:
        with self._lock:
            return sorted(k[0] for k in self._slates)

    @contextmanager
    def open(self, con: sqlite3.Connection, slate: Any, checks: Sequence[Check]) -> Iterator[Slate]:
        began = not con.in_transaction
        if began:
            con.execute("BEGIN")
        try:
            yield self._find(con, slate, checks)
        finally:
            if began and con.in_transaction:
                con.execute("COMMIT")                       # nothing was written; ends the single-moment read

    def _find(self, con: sqlite3.Connection, slate: Any, checks: Sequence[Check]) -> Slate:
        path = next((r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main"), "")
        if not path:
            return Slate(None)                              # in memory: no name to tell two databases apart
        try:
            stamp = fingerprint(con, checks)
        except sqlite3.Error:
            return Slate(None)                              # an old or partial database: calculate as if never saved
        with self._lock:
            found = self._slates.pop((slate, path), None)
            if found is None or found.stamp != stamp:
                found = Slate(stamp)
            self._slates[(slate, path)] = found
            while len(self._slates) > self.keep:
                del self._slates[min(self._slates, key=lambda k: k[0])]     # earliest slate, then least recent
        return found


NBA = Store()
NFL = Store()
