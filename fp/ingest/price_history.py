"""Every RotoWire props and odds response, kept for good (ADR 0033).

A refresh replaces a game's stored prices until the game starts, so a slate with several start times loses the prices
it had at its lock. Each response is therefore also saved compressed and time-stamped, never overwritten:

    data/raw/rotowire/history/2026_16/props_20261227T175504.123456Z.html.gz          (NFL: season_week)
    data/raw/rotowire_nba/history/2026-12-27/games_20261227T175503.000120Z.json.gz    (NBA: game day)

NBA pages imported by hand (ADR 0006) are kept the same way. replay_nba / replay_nfl put the saved responses of a day
or week through the normal ingest again, in order, up to a moment. The result is an in-memory database with the props,
game lines and team totals the site had stored then. Limits: prices from before the first copy are missing, and start
times are today's, so a game whose start moved may keep or drop its last prices differently. A copy that cannot be read
is reported and skipped, as the refresh skipped it.
"""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, NamedTuple, Optional, Tuple

KINDS = {"props": "html", "games": "json"}
_STAMP = "%Y%m%dT%H%M%S.%fZ"


class Copy(NamedTuple):
    at: datetime
    kind: str       # 'props' | 'games'
    path: Path

    def text(self) -> str:
        return gzip.decompress(self.path.read_bytes()).decode("utf-8")


def keep(raw: Path, period: str, kind: str, text: str, at: Optional[datetime] = None) -> Optional[Path]:
    """Save one response. A failure is printed, not raised: a full disk must not cost a refresh its prices."""
    at = (at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    path = Path(raw) / "history" / period / ("%s_%s.%s.gz" % (kind, at.strftime(_STAMP), KINDS[kind]))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")      # a full disk leaves this one, never half a copy
        part.write_bytes(gzip.compress(text.encode("utf-8")))
        os.replace(part, path)
    except OSError as e:
        print("[FAIL] price history, %s: %r" % (path.name, e))
        return None
    return path


def copies(raw: Path, period: str, upto: Optional[datetime] = None) -> List[Copy]:
    """The saved responses of one NBA game day or NFL season_week, oldest first."""
    out = []
    for kind, ext in KINDS.items():
        for p in (Path(raw) / "history" / period).glob("%s_*.%s.gz" % (kind, ext)):
            stamp = p.name[len(kind) + 1:-len(".%s.gz" % ext)]
            at = datetime.strptime(stamp, _STAMP).replace(tzinfo=timezone.utc)
            if upto is None or at <= upto:
                out.append(Copy(at, kind, p))
    return sorted(out, key=lambda c: (c.at, c.kind))


def _bad(c: Copy, e: Exception) -> None:
    print("[skip] price history, %s cannot be replayed: %r" % (c.path.name, e))


def _memory(con, schema: str, migrate, tables: Tuple[str, ...]) -> sqlite3.Connection:
    """An empty in-memory database with the given tables copied from con."""
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    mem.executescript(schema)
    migrate(mem)
    for t in tables:
        cols = ", ".join(r[1] for r in con.execute("PRAGMA table_info(%s)" % t))
        rows = [tuple(r) for r in con.execute("SELECT %s FROM %s" % (cols, t))]
        with mem:
            mem.executemany("INSERT INTO %s (%s) VALUES (%s)" % (t, cols, ",".join("?" * (cols.count(",") + 1))), rows)
    return mem


def replay_nba(con, game_day: str, upto: Optional[datetime] = None) -> sqlite3.Connection:
    """The NBA props, game lines and team totals as stored at that moment. Close it when done."""
    from fp import nba_db
    from fp.ingest import nba_rotowire
    mem = _memory(con, nba_db.SCHEMA, nba_db._migrate, ("players", "player_aliases", "games"))
    games = None
    for c in copies(nba_rotowire.RAW, game_day, upto):
        try:
            if c.kind == "games":
                games = None        # an unreadable odds page also cost the refresh its props
                games = json.loads(c.text())
            elif games is not None:     # the refresh stores both together, once the props page is in
                nba_rotowire.save(mem, (c.text(), games, game_day), now=c.at)
        except (ValueError, OSError, EOFError) as e:
            _bad(c, e)
    return mem


def replay_nfl(con, season: int, week: int, upto: Optional[datetime] = None) -> sqlite3.Connection:
    """The NFL props, game lines and team totals as stored at that moment. Close it when done."""
    from fp import db, ids
    from fp.ingest import rotowire
    mem = _memory(con, db.SCHEMA, db._migrate, ("players", "player_aliases", "games"))
    for c in copies(rotowire.RAW, rotowire.period(season, week), upto):
        stamp = c.at.isoformat(timespec="seconds")
        try:
            if c.kind == "props":
                rotowire.save_props(mem, rotowire.parse_props(c.text(), season, week, stamp), season, week, now=c.at)
            else:
                got = rotowire.parse_games_page(json.loads(c.text()), season, week, stamp)
                rotowire.save_game_lines(mem, got, season, week, now=c.at)
        except (ValueError, OSError, EOFError) as e:
            _bad(c, e)
    ids.resolve_all(mem)
    return mem
