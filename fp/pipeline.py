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

VERSION = 41  # bump when the API changes; the page warns if the server is older than the page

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
            "id matching": 8, "projections": 48, "espn leagues": 3}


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
        odds_only: bool = False, draft_group: int | None = None, short: bool = False, log=print) -> int | None:
    """Run one sport's pipeline. Returns the new projection run_id. One run at a time per sport.
    short: NBA only, see run_nba.

    Downloads from different sites run at the same time (one thread per site); everything is stored on this thread,
    one source after another in a fixed order, so the started-games checks see this refresh's kickoff times."""
    if sport == "nba":
        return run_nba(game_day, short=short, log=log)
    if sport != "nfl":
        raise ValueError(f"sport must be one of {SPORTS}")
    if not _lock.acquire(blocking=False):
        log("[skip] a refresh is already running")
        return None
    note_refresh_start("nfl")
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
            from fp.league import store as leagues
            mine = leagues.league_ids(con, season)
            espn_leagues = Download(leagues.download_all, mine, season)
            if not mine:
                _plan.remove("espn leagues")
            threads += [in_background(players), in_background(sched, *([espn_leagues] if mine else [])),
                        in_background(dk), in_background(props, lines)]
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
            if mine:  # after the projections, so the saved lineups use them
                _step(log, "espn leagues", lambda: leagues.save_all(con, espn_leagues.get(), espn_leagues.at),
                      dl=espn_leagues)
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
# A short refresh (just before a tip-off) runs only what can change that late.
_NBA_SHORT_STEPS = ("sleeper nba players", "rotowire nba odds", "rotowire nba lineups", "nba projections")
_nba_failed: list[str] = []  # steps whose latest try failed: a short refresh keeps reporting those it skips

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


def run_nba(game_day: str | None = None, *, short: bool = False, log=print) -> int | None:
    """NBA pipeline: Sleeper players, ESPN schedule around the game day, box scores of recent final games,
    RotoWire props/lines/team totals, then a market-only projection run (#4) for the game day.
    short = only _NBA_SHORT_STEPS; the projections are made the same way, from what is stored for the other steps.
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
    note_refresh_start("nba", full=not short)
    plan = _NBA_SHORT_STEPS if short else tuple(_NBA_WEIGHTS)
    done: list[str] = []
    failed: list[str] = [n for n in _nba_failed if n not in plan]
    blocked: list[str] = [st["dk_blocked"]] if short and st["dk_blocked"] else []
    st.update(running=True, started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
              progress=0, step="starting", last_error=None, dk_blocked=blocked[0] if blocked else None)

    def step(name, fn, *a, dl=None):
        if name not in plan:
            return None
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
            st["progress"] = min(99, round(100 * sum(_NBA_WEIGHTS[n] for n in done) / sum(_NBA_WEIGHTS[n] for n in plan)))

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
            dk = None if short else _nba_dk_download(con, game_day, dk_now)  # a short refresh never asks DraftKings
            prices, lineups = Download(nba_rotowire.download, game_day), Download(nba_lineups.download)
            threads += [in_background(prices, lineups)] + ([in_background(dk)] if dk else [])
            step("espn nba box scores", _nba_box_scores, con, today_et())
            step("nba backtest", nba_backtest.score_recent, con, today_et())
            settled = asked or nba_db.default_game_day(con) or today_et()
            if settled != game_day:  # the box score step can refetch a day's games, which can move the default day
                game_day = settled
                st.update(game_day=game_day)
                if dk:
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
        log(f"NBA {'short refresh, ' if short else ''}game day {game_day}: " + (f"run {run_id}" if run_id else "no players with props yet"))
        st["dk_blocked"] = blocked[0] if blocked else None
        _nba_failed[:] = failed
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
# The Owner's schedule (2026-12-22). Hours are on the hour, on this computer's clock.
# NFL: a day without a game = one refresh at 6:00 AM. A game day = every hour from 6:00 AM, then every NFL_NEAR_EVERY
#      minutes from NFL_NEAR minutes before the day's first kickoff until its last kickoff, plus one refresh
#      5 minutes before every kickoff.
# NBA: a day without a game = none. A game day = every hour from noon until the last tip-off, plus 15, 10 and 5
#      minutes before every tip-off. An early day (first tip before 3:00 PM, e.g. Christmas or a weekend matinee) starts
#      its hourly ones at 6:00 AM instead (Owner, 2026-12-25). No game stored for that day or later = one at noon, to
#      find new games.
# Each planned time is a "mark": done once a refresh started at or after it, dropped once it is too late to be useful.
FIRST_HOUR = {"nfl": 6, "nba": 12}  # the first hourly refresh of a game day, the only one of a day without a game
NBA_EARLY_TIP = 15  # a first tip before this hour makes an early day
NBA_EARLY_FIRST_HOUR = 6
BEFORE_START = {"nfl": (5,), "nba": (15, 10, 5)}  # minutes before every kickoff / tip-off
NFL_NEAR = 90
NFL_NEAR_EVERY = 30
FULL_MAX_AGE = timedelta(hours=2)  # no short NBA refresh when the last full one started longer ago than this
LAST_START_GRACE = timedelta(minutes=2)  # the mark at a day's last kickoff/tip still gets its 30-second tick

_started_at: dict = {sp: None for sp in SPORTS}  # when this process last started (or tried to start) a refresh
_full_started_at: dict = {"nba": None}  # the same, full NBA refreshes only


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


def auto_refresh_on() -> bool:
    """FP_REFRESH_MIN: 0 = auto-refresh off, any positive number = the schedule above."""
    import os
    try:
        return int(os.environ.get("FP_REFRESH_MIN", "0") or 0) > 0
    except ValueError:
        return False


def note_refresh_start(sport: str, at: datetime | None = None, *, full: bool = False) -> None:
    """Marks up to this moment are done, whether or not the refresh works out (so a failing one isn't retried
    on every tick)."""
    _started_at[sport] = at or utc_now()
    if full and sport in _full_started_at:
        _full_started_at[sport] = _started_at[sport]


def _at_hour(day: date, hour: int, tz) -> datetime:
    """That hour of the day on the local clock, in UTC. tz None = this computer's time zone."""
    t = datetime(day.year, day.month, day.day, hour)
    return (t.replace(tzinfo=tz) if tz else t).astimezone(timezone.utc)


def _every(start: datetime, end: datetime, minutes: int) -> list[datetime]:
    """start, start + minutes, ... up to and including end. In UTC, so clock changes neither skip nor repeat one."""
    out = []
    while start <= end:
        out.append(start)
        start += timedelta(minutes=minutes)
    return out


def refresh_marks(sport: str, games: dict[date, list[datetime]], day: date, tz=None) -> list[tuple[datetime, datetime]]:
    """[(mark, too late from), ...] in time order for one day. games: game day -> start times (UTC)."""
    starts = sorted(games.get(day) or [])
    if not starts:
        if sport == "nba" and any(d > day for d in games):
            return []
        return [(_at_hour(day, FIRST_HOUR[sport], tz), _at_hour(day + timedelta(days=1), 0, tz))]
    last = starts[-1]
    early = sport == "nba" and starts[0] < _at_hour(day, NBA_EARLY_TIP, tz)
    regular = _every(_at_hour(day, NBA_EARLY_FIRST_HOUR if early else FIRST_HOUR[sport], tz), last, 60)
    if sport == "nfl":
        near = starts[0] - timedelta(minutes=NFL_NEAR)
        regular = [t for t in regular if t < near] + _every(near, last, NFL_NEAR_EVERY)
    return sorted([(t, last if t < last else last + LAST_START_GRACE) for t in regular] +
                  [(s - timedelta(minutes=m), s) for s in set(starts) for m in BEFORE_START[sport]])


def next_mark(sport: str, games: dict[date, list[datetime]], last: datetime | None, now: datetime,
              tz=None) -> datetime | None:
    """When the next refresh is due; at or before now = due now (one catch-up, however many marks were missed).
    last = start of the last refresh."""
    today = now.astimezone(tz).date()
    days = {today + timedelta(days=n) for n in (-1, 0, 1)} | set(games)  # -1: tips after local midnight
    marks = [m for d in days for m in refresh_marks(sport, games, d, tz)]
    missed = [t for t, late in marks if t <= now < late and (last is None or last < t)]
    if missed:
        return max(missed)
    if sport == "nfl" and (last is None or last.astimezone(tz).date() < today - timedelta(days=1)):
        return now  # a whole day passed without a refresh
    return min((t for t, _ in marks if t > now), default=None)


def _read(sport: str, sql: str, args: tuple = ()) -> list:
    """Plain read-only query (no schema setup on every tick); [] when there is no database or table yet. Any other
    error (busy) is raised: taking it for "no games" would change the schedule."""
    import os
    import sqlite3
    path = nba_db.DB_PATH if sport == "nba" else db.DB_PATH
    if not os.path.exists(path):
        return []
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return []
        raise
    finally:
        con.close()


def _game_starts(sport: str, now: datetime, tz=None) -> dict[date, list[datetime]]:
    """Game day -> start times, from two days ago on; postponed and canceled games don't count. NBA days are
    games.game_day (Eastern); an NFL game belongs to the local date of its kickoff."""
    since = (now - timedelta(days=2)).date().isoformat()
    col, day_col = ("tip_utc", "game_day") if sport == "nba" else ("kickoff_utc", "NULL")
    out: dict = {}
    for start, day in _read(sport, f"""SELECT {col}, {day_col} FROM games WHERE {col} >= ?
                                       AND COALESCE(status, '') NOT IN ('postponed', 'canceled')""", (since,)):
        t = _utc(start)
        if t:
            out.setdefault(date.fromisoformat(day) if day else t.astimezone(tz).date(), []).append(t)
    return out


def _last_refresh(sport: str) -> datetime | None:
    """Start of this process's last refresh, else (after a restart) the newest saved projection run."""
    if _started_at[sport]:
        return _started_at[sport]
    r = _read(sport, "SELECT created_at FROM projection_runs ORDER BY run_id DESC LIMIT 1")
    return _utc(r[0][0]) if r else None


def refresh_schedule(sport: str, now: datetime | None = None, tz=None) -> dict:
    """{next_refresh: UTC ISO time the next auto-refresh is due, None when auto-refresh is off}."""
    now = now or utc_now()
    nxt = next_mark(sport, _game_starts(sport, now, tz), _last_refresh(sport), now, tz) if auto_refresh_on() else None
    return {"next_refresh": _iso(nxt) if nxt else None}


def refresh_due(sport: str, now: datetime | None = None, tz=None) -> bool:
    now = now or utc_now()
    if _STATUS[sport]["running"]:
        return False
    nxt = _utc(refresh_schedule(sport, now, tz)["next_refresh"])
    return bool(nxt) and nxt <= now


def short_refresh_due(sport: str, now: datetime | None = None, tz=None) -> bool:
    """Whether the refresh that is due now can be a short one: NBA, due 15, 10 or 5 minutes before a tip-off that has
    not happened yet (also when an hourly one is due at the same time), and a full one started in the last 2 hours."""
    now = now or utc_now()
    full = _full_started_at.get(sport)
    if full is None or now - full > FULL_MAX_AGE:
        return False
    games = _game_starts(sport, now, tz)
    due = next_mark(sport, games, _last_refresh(sport), now, tz)
    before = {timedelta(minutes=m) for m in BEFORE_START[sport]}
    return due is not None and due <= now and any(s > now and s - due in before for g in games.values() for s in g)


def has_history(con) -> bool:
    return con.execute("SELECT COUNT(*) FROM player_week_stats").fetchone()[0] > 0
