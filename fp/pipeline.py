"""Weekly pipeline: ingest -> match IDs -> project. Shared by scripts/run_week.py and the web app."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import datetime, timezone

from fp import db, ids
from fp.ingest import draftkings, espn, nflverse, rotowire, sleeper

_lock = threading.Lock()
VERSION = 3  # bump when the API changes; the page warns if the server is older than the page

STATUS: dict = {"running": False, "last_ok": None, "last_error": None, "last_run_id": None,
                "season": None, "week": None, "started": None, "step": None, "progress": 0}

# Rough share of total refresh time per step, used for the progress percentage.
_WEIGHTS = {"sleeper players/injuries": 4, "nflverse history": 18, "espn schedule": 2,
            "draftkings salaries": 8, "rotowire props": 8, "rotowire game lines": 4,
            "id matching": 8, "projections": 48}


def current_week() -> tuple[int, int]:
    """(season, week) from Sleeper's NFL state; postseason weeks continue the count (19+)."""
    req = urllib.request.Request("https://api.sleeper.app/v1/state/nfl", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        s = json.load(r)
    week = int(s.get("week") or s.get("display_week") or 1)
    if s.get("season_type") == "post":
        week += 18
    return int(s["season"]), max(week, 1)


def _step(log, name, fn, *a, **k):
    STATUS["step"] = name
    t = time.time()
    try:
        out = fn(*a, **k)
        log(f"[ok]   {name}: {out if not isinstance(out, dict) or name == 'draftkings salaries' else ''} ({time.time() - t:.1f}s)")
        return out
    except Exception as e:  # one broken source shouldn't kill the run
        log(f"[FAIL] {name}: {e!r}")
        return None
    finally:
        _done.append(name)
        total = sum(_WEIGHTS.get(n, 5) for n in _plan) or 1
        STATUS["progress"] = min(99, round(100 * sum(_WEIGHTS.get(n, 5) for n in _done) / total))


_plan: list[str] = []
_done: list[str] = []


def run(season: int | None = None, week: int | None = None, *, odds_only: bool = False,
        draft_group: int | None = None, log=print) -> int | None:
    """Run the pipeline. Returns the new projection run_id. Only one run at a time."""
    if not _lock.acquire(blocking=False):
        log("[skip] a refresh is already running")
        return None
    STATUS.update(running=True, started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  progress=0, step="starting")
    _plan[:] = [n for n in _WEIGHTS if not (odds_only and n == "nflverse history")]
    _done.clear()
    try:
        if season is None or week is None:
            s, w = current_week()
            season, week = season or s, week or w
        STATUS.update(season=season, week=week)
        log(f"season {season} week {week}{' (odds only)' if odds_only else ''}")
        con = db.connect()
        try:
            _step(log, "sleeper players/injuries", sleeper.fetch_players, con)
            if not odds_only:
                _step(log, "nflverse history", nflverse.fetch_weekly, con, [season - 1, season])
            _step(log, "espn schedule", espn.fetch_schedule, con, season, week)
            if draft_group:
                _step(log, "draftkings salaries", draftkings.fetch_salaries, con, draft_group)
            else:
                _step(log, "draftkings salaries", draftkings.fetch_week_slates, con, season, week)
            _step(log, "rotowire props", rotowire.fetch_props, con, season, week)
            _step(log, "rotowire game lines", rotowire.fetch_game_lines, con, season, week)
            res = _step(log, "id matching", ids.resolve_all, con)
            for t, r in (res or {}).items():
                log(f"       {t}: {r.get('matched')}/{r.get('total')}")
            from fp.model import project
            run_id = _step(log, "projections", project.run_projections, con, season, week)
        finally:
            con.close()
        if run_id:
            STATUS.update(last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          last_run_id=run_id, last_error=None)
        else:
            STATUS.update(last_error="projections failed, see console")
        log(f"run_id={run_id}")
        return run_id
    except Exception as e:
        STATUS.update(last_error=repr(e))
        log(f"[FAIL] pipeline: {e!r}")
        return None
    finally:
        STATUS.update(running=False, step=None, progress=100)
        _lock.release()


def has_history(con) -> bool:
    return con.execute("SELECT COUNT(*) FROM player_week_stats").fetchone()[0] > 0
