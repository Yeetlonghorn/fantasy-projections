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
from fp.ingest.sites import ONE_REQUEST, Download, in_background

VERSION = 31  # bump when the API changes; the page warns if the server is older than the page

SPORTS = ("nfl", "nba")
_LOCKS = {sp: threading.Lock() for sp in SPORTS}
_STATUS = {sp: {"sport": sp, "running": False, "last_ok": None, "last_error": None, "last_run_id": None,
                "started": None, "finished": None, "step": None, "progress": 0} for sp in SPORTS}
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
    with ONE_REQUEST["sleeper"], urllib.request.urlopen(req, timeout=30) as r:
        s = json.load(r)
    week = int(s.get("week") or s.get("display_week") or 1)
    if s.get("season_type") == "post":
        week += 18
    return int(s["season"]), max(week, 1)


def _step_start(dl: Download | None) -> float:
    """When a step began, for its log line: its own download and storing, not the time spent on other sources."""
    if dl is None:
        return time.time()
    dl.wait()
    return time.time() - dl.seconds


def _step(log, name, fn, *a, dl: Download | None = None):
    """Run one step; dl = the background download it stores."""
    STATUS["step"] = name
    t = _step_start(dl)
    try:
        out = fn(*a)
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
    """Run one sport's pipeline. Returns the new projection run_id. One run at a time per sport.

    Downloads from different sites run at the same time (one thread per site); everything is stored on this thread,
    one source after another in a fixed order, so the started-games checks see this refresh's kickoff times."""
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
        threads = []
        try:
            players = Download(sleeper.download_players)
            sched = Download(espn.download_schedule, season, week)
            if draft_group:
                dk, save_dk = Download(draftkings.download_salaries, draft_group), draftkings.save_salaries
            else:
                dk, save_dk = Download(draftkings.download_week_slates, season, week), draftkings.save_week_slates
            props = Download(rotowire.download_props, season, week)
            lines = Download(rotowire.download_game_lines, season, week)
            threads += [in_background(players), in_background(sched), in_background(dk), in_background(props, lines)]
            _step(log, "sleeper players/injuries", lambda: sleeper.load_players(con, players.get()), dl=players)
            if not odds_only:
                _step(log, "nflverse history", nflverse.fetch_weekly, con, [season - 1, season])
            _step(log, "espn schedule", lambda: espn.save_schedule(con, sched.get(), season, week), dl=sched)
            _step(log, "draftkings salaries", lambda: save_dk(con, dk.get(), now=dk.at), dl=dk)
            _step(log, "rotowire props",
                  lambda: rotowire.save_props(con, props.get(), season, week, now=props.at), dl=props)
            _step(log, "rotowire game lines",
                  lambda: rotowire.save_game_lines(con, lines.get(), season, week, now=lines.at), dl=lines)
            res = _step(log, "id matching", ids.resolve_all, con)
            for t, r in (res or {}).items():
                log(f"       {t}: {r.get('matched')}/{r.get('total')}")
            from fp.model import project
            run_id = _step(log, "projections", project.run_projections, con, season, week)
        finally:
            for th in threads:
                th.join()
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
        STATUS.update(running=False, step=None, progress=100,
                      finished=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        _lock.release()


# Rough share of NBA refresh time per step (progress percentage).
_NBA_WEIGHTS = {"sleeper nba players": 3, "espn nba schedule": 7, "espn nba box scores": 10,
                "dk nba salaries": 4, "rotowire nba odds": 6, "rotowire nba lineups": 2,
                "nba projections": 4, "nba backtest": 2, "nba re-runs": 3, "nba tuning": 2,
                "nba minutes weights": 3}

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


NBA_TUNING_EVERY_H = 20  # per-stat rate settings fitted on box-score history (#14, ADR 0016): at most once a day


def _nba_tuning(con) -> str:
    """Re-run the per-minute rate fit when the latest is older than NBA_TUNING_EVERY_H hours (evidence only)."""
    from fp.model import nba_tuning
    last = nba_tuning.latest(con).get("tuned_at")
    if last:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))
        if age < timedelta(hours=NBA_TUNING_EVERY_H):
            return "fresh (" + last + ")"
    nba_tuning.tune(con)
    return "tuned"


def _nba_minutes_weights(con, today: str) -> str:
    """Fit the implied-minutes stat weights on past props when the latest fit is older than NBA_TUNING_EVERY_H
    hours (evidence only; caches at most 10 new days' prop means a run)."""
    from fp.model import nba_implied_weights
    last = nba_implied_weights.latest(con).get("tuned_at")
    if last:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))
        if age < timedelta(hours=NBA_TUNING_EVERY_H):
            return "fresh (" + last + ")"
    r = nba_implied_weights.tune(con, today)["results"]
    return "fitted on %d days, %d rows" % (r["days"], r["rows"])


def _nba_dk_download(con, game_day: str, now: datetime) -> Download:
    """The DraftKings download of a game day, not started. A failure to read the stored slates is raised by its
    get(), so it counts as a failed DraftKings step and the other sources go on."""
    from fp.ingest import nba_draftkings
    try:
        locked = nba_draftkings.locked_slates(con, now)
    except Exception as e:
        err = e

        def failed():
            raise err
        return Download(failed)
    return Download(nba_draftkings.download, game_day, locked)


def run_nba(game_day: str | None = None, *, log=print) -> int | None:
    """NBA pipeline: Sleeper players, ESPN schedule around the game day, box scores of recent final games,
    RotoWire props/lines/team totals, then a market-only projection run (#4) for the game day.
    game_day None = today's ET date for the schedule window, then the default game day once the schedule is in.
    From then on DraftKings and RotoWire download in the background (one thread per site) while this thread gets
    the box scores from ESPN; everything is stored on this thread, one source after another in a fixed order.
    Returns the new run_id, or None when nothing could be projected."""
    from fp.ingest.nba_draftkings import DraftKingsBlocked
    from fp.ingest import nba_draftkings, nba_espn, nba_lineups, nba_rotowire, nba_sleeper
    from fp.model import nba_backtest, nba_project
    lk, st = _LOCKS["nba"], _STATUS["nba"]
    if not lk.acquire(blocking=False):
        log("[skip] an NBA refresh is already running")
        return None
    st.update(running=True, started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
              progress=0, step="starting", last_error=None, dk_blocked=None)
    done: list[str] = []
    failed: list[str] = []
    blocked: list[str] = []

    def step(name, fn, *a, dl=None):
        st["step"] = name
        t = _step_start(dl)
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
        threads = []
        try:
            step("sleeper nba players", nba_sleeper.fetch_players, con)
            step("espn nba schedule", nba_espn.fetch_schedule, con, asked or today_et())
            game_day = asked or nba_db.default_game_day(con) or today_et()
            st.update(game_day=game_day)
            dk_now = datetime.now(timezone.utc)  # decides which slates have locked, for the download and the storing
            dk = _nba_dk_download(con, game_day, dk_now)
            prices, lineups = Download(nba_rotowire.download, game_day), Download(nba_lineups.download)
            threads += [in_background(dk), in_background(prices, lineups)]
            step("espn nba box scores", _nba_box_scores, con, today_et())
            step("nba backtest", nba_backtest.score_recent, con, today_et())
            settled = asked or nba_db.default_game_day(con) or today_et()
            if settled != game_day:  # the box score step can refetch a day's games, which can move the default day
                game_day = settled
                st.update(game_day=game_day)
                dk.wait()
                dk = _nba_dk_download(con, game_day, dk_now)
                threads.append(in_background(dk))
            step("dk nba salaries", lambda: nba_draftkings.save(con, dk.get(), game_day, dk_now), dl=dk)
            odds = step("rotowire nba odds",
                        lambda: nba_rotowire.save(con, prices.get(), game_day, prices.at), dl=prices)
            slate = (odds or {}).get("slate_days") or []
            if slate and game_day not in slate:  # RotoWire serves one slate; it may still be the previous day's
                log(f"[note] RotoWire's odds are for {', '.join(slate)}, not game day {game_day}")
            step("rotowire nba lineups",
                 lambda: nba_lineups.save(con, lineups.get(), game_day, lineups.at), dl=lineups)
            run_id = step("nba projections", nba_project.build_market_run, con, game_day)
            # after the live run so it never waits: re-runs of newly scored days (~30 s a day, once)
            step("nba re-runs", nba_backtest.rerun_recent, con, today_et())
            step("nba tuning", _nba_tuning, con)
            step("nba minutes weights", _nba_minutes_weights, con, today_et())
        finally:
            for th in threads:
                th.join()
            con.close()
        log(f"NBA game day {game_day}: " + (f"run {run_id}" if run_id else "no players with props yet"))
        st["dk_blocked"] = blocked[0] if blocked else None
        if blocked or failed:
            msg = [blocked[0]] if blocked else []
            if failed:
                msg.append("failed: " + ", ".join(failed) + " (see console)")
            st.update(last_error="; ".join(msg))
        if run_id:
            st.update(last_run_id=run_id)
        # A finished run counts as an update when the market odds and the projection step worked (even with no
        # props posted yet); other failed sources stay in last_error (shown next to the time); a DK block is the
        # expected state (ADR 0006).
        if not {"rotowire nba odds", "nba projections"} & set(failed):
            st.update(last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        return run_id
    except Exception as e:
        st.update(last_error=repr(e))
        log(f"[FAIL] NBA pipeline: {e!r}")
        return None
    finally:
        st.update(running=False, step=None, progress=100,
                  finished=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        lk.release()


# --------------------------------------------------------------------------- refresh schedule (#10)
# Auto-refresh: every FP_REFRESH_MIN minutes (the normal schedule, 0 = off) for both sports; NBA also refreshes
# every PRE_TIP_EVERY minutes in the PRE_TIP_WINDOW minutes before each tip-off (every game, not only a day's first),
# plus one last refresh PRE_TIP_FINAL minutes before each tip-off so a game's frozen pre-tip record is as fresh as it
# can be (lineups often turn confirmed in the last half hour).
PRE_TIP_WINDOW = 90
PRE_TIP_EVERY = 10
PRE_TIP_FINAL = 5  # minutes: a refresh takes about a minute, so this leaves room for a slow one


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(v) -> datetime | None:
    if not v:
        return None
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normal_refresh_minutes() -> int:
    import os
    try:
        return max(0, int(os.environ.get("FP_REFRESH_MIN", "0") or 0))
    except ValueError:
        return 0


def nba_next_tip(con, now: datetime) -> datetime | None:
    """The next tip-off after now, of any game (postponed/canceled games don't count)."""
    r = con.execute("""SELECT MIN(tip_utc) FROM games
                       WHERE COALESCE(status, '') NOT IN ('postponed', 'canceled') AND tip_utc IS NOT NULL
                       AND tip_utc > ?""", (_iso(now),)).fetchone()
    return _utc(r[0]) if r else None


def _last_refresh(sport: str) -> datetime | None:
    """When this sport's schedule clock last reset: the end of this process's last refresh (else its start, while
    one runs), else the newest saved projection run. Measuring from the end keeps a slow run from being
    followed straight away by the next one."""
    st = _STATUS[sport]
    t = _utc(st.get("finished")) or _utc(st.get("started"))
    if t:
        return t
    import sqlite3
    path = nba_db.DB_PATH if sport == "nba" else db.DB_PATH
    try:  # plain read with a busy timeout: no schema setup on every tick
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            r = con.execute("SELECT created_at FROM projection_runs ORDER BY run_id DESC LIMIT 1").fetchone()
        finally:
            con.close()
    except sqlite3.Error:  # no database (or table) yet
        return None
    return _utc(r[0]) if r else None


def refresh_schedule(sport: str, now: datetime | None = None) -> dict:
    """{refresh_minutes: the interval in force now (0 = auto-refresh off), next_refresh: UTC ISO time the next
    auto-refresh is due (None when off), pre_tip: inside NBA's pre-tip window}. NBA: every PRE_TIP_EVERY minutes in
    the PRE_TIP_WINDOW minutes before the next tip-off, and one last refresh PRE_TIP_FINAL minutes before it unless
    a refresh already ended after that mark."""
    now = now or utc_now()
    normal = normal_refresh_minutes()
    if normal <= 0:
        return {"refresh_minutes": 0, "next_refresh": None, "pre_tip": False}
    tip = None
    if sport == "nba":
        con = nba_db.connect()
        try:
            tip = nba_next_tip(con, now)
        finally:
            con.close()
    start = tip - timedelta(minutes=PRE_TIP_WINDOW) if tip else None
    pre_tip = bool(start and start <= now < tip)
    last = _last_refresh(sport)
    if last is None:
        nxt = now
    else:
        # due at the first moment t with t - last >= the interval in force at t
        nxt = last + timedelta(minutes=normal)
        if start:
            fast = max(last + timedelta(minutes=PRE_TIP_EVERY), start)
            if fast < tip:
                nxt = min(nxt, fast)
            final = tip - timedelta(minutes=PRE_TIP_FINAL)
            if last < final:
                nxt = min(nxt, final)
        nxt = max(nxt, now)
    return {"refresh_minutes": PRE_TIP_EVERY if pre_tip and PRE_TIP_EVERY < normal else normal,
            "next_refresh": _iso(nxt), "pre_tip": pre_tip}


def refresh_due(sport: str, now: datetime | None = None) -> bool:
    now = now or utc_now()
    sched = refresh_schedule(sport, now)
    return bool(sched["next_refresh"]) and not _STATUS[sport]["running"] and _utc(sched["next_refresh"]) <= now


def has_history(con) -> bool:
    return con.execute("SELECT COUNT(*) FROM player_week_stats").fetchone()[0] > 0
