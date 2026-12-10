"""NBA ESPN backfill: scoreboards + box scores for the current season and the previous N.

CLI: python -m fp.ingest.nba_backfill [--seasons 3] [--pace 1.0] [--until YYYY-MM-DD]

Resumable and Ctrl-C safe: raw responses are cached under data/raw/ (gzip), finished days and games are skipped,
and every game/day is its own short transaction (the live app reads the same database). HTTP 403 stops it (ADR 0006).
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from fp import nba_db
from fp.ingest import nba_espn
from fp.ingest.nba_espn import Blocked, ZoneInfo

_SETTLED = nba_db.DONE_STATUSES


def today_et() -> str:
    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def _board_cache(ymd: str) -> Path:
    return nba_espn.RAW / "nba_espn_scoreboard" / "{}.json.gz".format(ymd)


class _Pacer:
    """Sleep `pace` seconds between network requests only."""

    def __init__(self, pace: float):
        self.pace, self.used = pace, False

    def before_request(self) -> None:
        if self.used and self.pace:
            time.sleep(self.pace)
        self.used = True


def _day_rows(con, day: str, yesterday: str, pacer: _Pacer) -> Optional[list]:
    """Scoreboard rows for the day, or None when the stored games are already settled (nothing to fetch)."""
    ymd = day.replace("-", "")
    have = con.execute("SELECT status, season_type FROM games WHERE game_day=?", (day,)).fetchall()
    if have and all(r[0] in _SETTLED and r[1] is not None for r in have):
        return None
    cache = _board_cache(ymd)
    rows = None
    if cache.exists() and day < yesterday:
        try:
            rows = nba_espn.parse_scoreboard(json.loads(gzip.decompress(cache.read_bytes())))
        except Exception:
            rows = None
        if rows is not None and not all(r[6] in _SETTLED for r in rows):
            rows = None  # cached before the games were played: refetch
    if rows is not None:
        return rows
    pacer.before_request()
    raw = nba_espn.http_get(nba_espn.URL, {"dates": ymd}).content
    rows = nba_espn.parse_scoreboard(json.loads(raw))
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(cache.name + ".part")
    tmp.write_bytes(gzip.compress(raw))
    os.replace(str(tmp), str(cache))
    return rows


def run(con, seasons: int = 3, until: Optional[str] = None, start: Optional[str] = None, pace: float = 1.0,
        out: Callable[[str], None] = print) -> int:
    """Backfill; returns box scores stored. `start` (optional) clips the first day (used by tests)."""
    today = today_et()
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    last = until or yesterday
    cur = nba_db.season_of(today)
    pacer = _Pacer(pace)
    total_new = 0
    for season in range(cur - seasons, cur + 1):
        d = date(season - 1, 10, 1)
        if start and start > d.isoformat():
            d = date.fromisoformat(start)
        end = min(date(season, 6, 30).isoformat(), last)
        while d.isoformat() <= end:
            day = d.isoformat()
            d += timedelta(days=1)
            new = 0
            try:
                rows = _day_rows(con, day, yesterday, pacer)
                if rows is not None:
                    nba_espn.store_games(con, day, rows)
                marks = ",".join("?" * len(nba_db.COUNTED_SEASON_TYPES))
                games = con.execute(
                    "SELECT game_id, espn_id FROM games g WHERE game_day=? AND status='final' AND espn_id IS NOT NULL "
                    "AND season_type IN ({}) AND NOT EXISTS (SELECT 1 FROM team_box_scores t WHERE t.game_id=g.game_id) "
                    "ORDER BY game_id".format(marks), (day,) + tuple(nba_db.COUNTED_SEASON_TYPES)).fetchall()
                n_games = con.execute("SELECT COUNT(*) FROM games WHERE game_day=?", (day,)).fetchone()[0]
            except Blocked:
                raise
            except Exception as e:
                out("{}: scoreboard failed: {}".format(day, e))
                sys.stdout.flush()
                continue
            for g in games:
                try:
                    if not nba_espn.box_cache_path(g["espn_id"]).exists():
                        pacer.before_request()
                    nba_espn.fetch_box_score(con, g["game_id"], g["espn_id"])
                    new += 1
                except Blocked:
                    raise
                except Exception as e:
                    out("{}: box score {} failed: {}".format(day, g["game_id"], e))
            total_new += new
            total = con.execute("SELECT COUNT(*) FROM team_box_scores").fetchone()[0] // 2
            out("{}: {} games, {} box scores new, total {}".format(day, n_games, new, total))
            sys.stdout.flush()
    return total_new


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seasons", type=int, default=3, help="previous seasons besides the current one (default 3)")
    ap.add_argument("--pace", type=float, default=1.0, help="seconds between network requests (default 1.0)")
    ap.add_argument("--until", help="last day, YYYY-MM-DD (default yesterday ET)")
    a = ap.parse_args(argv)
    con = nba_db.connect()
    try:
        n = run(con, seasons=a.seasons, until=a.until, pace=a.pace)
    except Blocked as e:
        print("STOPPED: {}\nESPN blocked the request; not retrying. Rerun later or import files by hand (ADR 0006).".format(e))
        return 2
    except KeyboardInterrupt:
        print("interrupted; rerun to resume")
        return 130
    print("done: {} box scores new".format(n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
