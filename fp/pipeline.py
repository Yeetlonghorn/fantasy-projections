"""Pipeline: ingest -> match IDs -> project. Shared by scripts/run_week.py and the web app.

One pipeline per sport, each with its own lock and status (NFL by week, NBA by game day).
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

from fp import db, ids, nba_db
from fp.ingest import draftkings, espn, nflverse, rotowire, sleeper

VERSION = 10  # bump when the API changes; the page warns if the server is older than the page

SPORTS = ("nfl", "nba")
_LOCKS = {sp: threading.Lock() for sp in SPORTS}
_STATUS = {sp: {"sport": sp, "running": False, "last_ok": None, "last_error": None, "last_run_id": None,
                "started": None, "step": None, "progress": 0} for sp in SPORTS}
_STATUS["nfl"].update(season=None, week=None)
_STATUS["nba"].update(game_day=None, dk_blocked=None)
# NFL names kept for existing callers.
_lock = _LOCKS["nfl"]
STATUS: dict = _STATUS["nfl"]


def lock(sport: str) -> threading.Lock:
    return _LOCKS[sport]


def status(sport: str) -> dict:
    return _STATUS[sport]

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


def today_et() -> str:
    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def run(season: int | None = None, week: int | None = None, *, sport: str = "nfl", game_day: str | None = None,
        odds_only: bool = False, draft_group: int | None = None, log=print) -> int | None:
    """Run one sport's pipeline. Returns the new projection run_id. One run at a time per sport."""
    if sport == "nba":
        return run_nba(game_day, log=log)
    if sport != "nfl":
        raise ValueError(f"sport must be one of {SPORTS}")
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


# Rough share of NBA refresh time per step (progress percentage).
_NBA_WEIGHTS = {"sleeper nba players": 3, "espn nba schedule": 7, "espn nba box scores": 10,
                "dk nba salaries": 4, "rotowire nba odds": 6, "rotowire nba lineups": 2,
                "nba projections": 4}

# Daily box-score ingest looks this many days back for final games without a box score; older history
# comes from the backfill (python -m fp.ingest.nba_backfill).
NBA_BOX_DAYS_BACK = 14


def _nba_box_scores(con, game_day: str) -> int:
    from fp.ingest import nba_espn
    since = (date.fromisoformat(game_day) - timedelta(days=NBA_BOX_DAYS_BACK)).isoformat()
    try:
        return nba_espn.fetch_box_scores(con, since)
    finally:
        nba_espn.match_espn_players(con)  # players loaded this refresh may match older unmatched rows


def run_nba(game_day: str | None = None, *, log=print) -> int | None:
    """NBA pipeline: Sleeper players, ESPN schedule around the game day, box scores of recent final games,
    RotoWire props/lines/team totals, then a market-only projection run (#4) for the game day.
    game_day None = today's ET date for the schedule window, then the default game day once the schedule is in.
    Returns the new run_id, or None when nothing could be projected."""
    from fp.ingest.nba_draftkings import DraftKingsBlocked
    from fp.ingest import nba_draftkings, nba_espn, nba_lineups, nba_rotowire, nba_sleeper
    from fp.model import nba_project
    lk, st = _LOCKS["nba"], _STATUS["nba"]
    if not lk.acquire(blocking=False):
        log("[skip] an NBA refresh is already running")
        return None
    st.update(running=True, started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
              progress=0, step="starting", last_error=None, dk_blocked=None)
    done: list[str] = []
    failed: list[str] = []
    blocked: list[str] = []

    def step(name, fn, *a):
        st["step"] = name
        t = time.time()
        try:
            out = fn(*a)
            log(f"[ok]   {name}: {out} ({time.time() - t:.1f}s)")
            return out
        except Exception as e:  # one broken source shouldn't kill the run
            if isinstance(e, DraftKingsBlocked):
                blocked.append(str(e))
                log(f"[FAIL] {name}: {e}")
            else:
                failed.append(name)
                log(f"[FAIL] {name}: {e!r}")
            return None
        finally:
            done.append(name)
            st["progress"] = min(99, round(100 * sum(_NBA_WEIGHTS[n] for n in done) / sum(_NBA_WEIGHTS.values())))

    try:
        asked = date.fromisoformat(game_day).isoformat() if game_day else None
        con = nba_db.connect()
        try:
            step("sleeper nba players", nba_sleeper.fetch_players, con)
            step("espn nba schedule", nba_espn.fetch_schedule, con, asked or today_et())
            step("espn nba box scores", _nba_box_scores, con, today_et())
            game_day = asked or nba_db.default_game_day(con) or today_et()
            st.update(game_day=game_day)
            step("dk nba salaries", nba_draftkings.fetch, con, game_day)
            odds = step("rotowire nba odds", nba_rotowire.fetch, con, game_day)
            slate = (odds or {}).get("slate_days") or []
            if slate and game_day not in slate:  # RotoWire serves one slate; it may still be the previous day's
                log(f"[note] RotoWire's odds are for {', '.join(slate)}, not game day {game_day}")
            step("rotowire nba lineups", nba_lineups.fetch, con, game_day)
            run_id = step("nba projections", nba_project.build_market_run, con, game_day)
        finally:
            con.close()
        log(f"NBA game day {game_day}: " + (f"run {run_id}" if run_id else "no players with props yet"))
        st["dk_blocked"] = blocked[0] if blocked else None
        if blocked or failed:
            msg = [blocked[0]] if blocked else []
            if failed:
                msg.append("failed: " + ", ".join(failed) + " (see console)")
            st.update(last_error="; ".join(msg))
        if not failed:  # a DK block is the expected state (ADR 0006), not a failed refresh
            st.update(last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        return run_id
    except Exception as e:
        st.update(last_error=repr(e))
        log(f"[FAIL] NBA pipeline: {e!r}")
        return None
    finally:
        st.update(running=False, step=None, progress=100)
        lk.release()


def has_history(con) -> bool:
    return con.execute("SELECT COUNT(*) FROM player_week_stats").fetchone()[0] > 0
