"""FastAPI app: projections, DK slates, optimizer. Run: uvicorn fp.api.app:app"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from fp import db, injuries, nba_db
from fp.markets import IDP_POSITIONS, IDP_STATS, KICKER_STATS

WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"
KEY_STATS = ["pass_yds", "pass_tds", "pass_int", "rush_att", "rush_yds", "rush_tds",
             "rec", "rec_yds", "rec_tds", *KICKER_STATS, *IDP_STATS]
SCORINGS = ("std", "half", "ppr", "dk")
POSITIONS = {"QB": ("QB",), "RB": ("RB",), "WR": ("WR",), "TE": ("TE",),
             "FLEX": ("RB", "WR", "TE"), "DST": ("DST", "DEF"),
             "K": ("K",), "LB": ("LB",), "DB": ("DB",), "IDP": tuple(IDP_POSITIONS)}
# ALL = offense + DST only; kickers and IDP are never mixed in.
ALL_POSITIONS = ("QB", "RB", "WR", "TE", "DST", "DEF")

app = FastAPI(title="Fantasy Projections")


@app.middleware("http")
async def _revalidate_pages(request: Request, call_next):
    """Page files (html/js/css) must be re-checked on every load, or a browser keeps
    showing an old page after the code updates. The ETag makes the check a cheap 304."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _con():
    return db.connect()


def _prefix(season: int, week: int) -> str:
    return f"{season}_{week:02d}_"


# --------------------------------------------------------------------------- weeks
@app.get("/api/weeks")
def weeks():
    con = _con()
    try:
        rows = con.execute(
            """SELECT r.season, r.week, r.run_id, r.created_at FROM projection_runs r
               WHERE r.run_id = (SELECT MAX(run_id) FROM projection_runs
                                 WHERE season=r.season AND week=r.week)
               ORDER BY r.season DESC, r.week DESC"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


# --------------------------------------------------------------------------- slates
# Default slate = the biggest one (the main slate), ties broken by most recent fetch.
def _slates(con, season: int, week: int) -> list[dict]:
    rows = con.execute(
        """SELECT draft_group_id, COUNT(DISTINCT game_id) AS games, MIN(kickoff_utc) AS earliest_kickoff,
                  MAX(kickoff_utc) AS latest_kickoff, COUNT(*) AS players, MAX(fetched_at) AS fetched_at
           FROM dk_salaries WHERE game_id LIKE ? GROUP BY draft_group_id
           ORDER BY COUNT(DISTINCT game_id) DESC, MAX(fetched_at) DESC, draft_group_id DESC""",
        (_prefix(season, week) + "%",),
    ).fetchall()
    out = [dict(r) for r in rows]
    now = datetime.now(timezone.utc)
    for s in out:
        last = _parse_utc(s.get("latest_kickoff"))
        s["finished"] = bool(last and last <= now)  # every game on the slate has kicked off
    return out


def _default_slate(sl: list[dict]) -> Optional[int]:
    """Biggest slate that still has a game to kick off; else the biggest slate."""
    for s in sl:
        if not s["finished"]:
            return s["draft_group_id"]
    return sl[0]["draft_group_id"] if sl else None


def _slate_label(dg: int, games: int) -> str:
    try:
        from fp.ingest.draftkings import slate_label  # added by the Feeds engineer
        lbl = slate_label(dg)
        if lbl:
            return str(lbl)
    except Exception:
        pass
    return f"{games} games"


def _reproject(season: int, week: int):
    """Re-run projections on a background thread so newly imported players get a run (shows in /api/status)."""
    from datetime import datetime, timezone
    from fp import pipeline
    from fp.model import project
    if not pipeline._lock.acquire(blocking=False):
        return False
    pipeline.STATUS.update(running=True, started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           progress=10, step="projections", season=season, week=week)

    def work():
        try:
            con = db.connect()
            try:
                run_id = project.run_projections(con, season, week)
            finally:
                con.close()
            if run_id:
                pipeline.STATUS.update(last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                       last_run_id=run_id, last_error=None)
            else:
                pipeline.STATUS.update(last_error="projections failed, see console")
        except Exception as e:
            pipeline.STATUS.update(last_error=repr(e))
        finally:
            pipeline.STATUS.update(running=False, step=None, progress=100)
            pipeline._lock.release()

    import threading
    threading.Thread(target=work, daemon=True).start()
    return True


@app.post("/api/slates/import")
async def import_slate(request: Request, season: Optional[int] = None, week: Optional[int] = None,
                       label: Optional[str] = None):
    """Body = the raw DKSalaries.csv text (Content-Type text/csv). No multipart dependency needed."""
    raw = await request.body()
    if not raw.strip():
        raise HTTPException(400, "empty CSV")
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        from fp.ingest.draftkings import import_salary_csv
    except ImportError:
        raise HTTPException(501, "CSV import is not available in this build")
    con = _con()
    try:
        try:
            res = import_salary_csv(con, text, label)
        except ValueError as e:
            raise HTTPException(400, str(e))
    finally:
        con.close()
    if season is None or week is None:
        from fp import pipeline
        season, week = pipeline.current_week()
    res = dict(res)
    res["reprojecting"] = _reproject(season, week)
    res["season"], res["week"] = season, week
    return res


@app.get("/api/slates")
def slates(season: int, week: int):
    con = _con()
    try:
        out = _slates(con, season, week)
        dflt = _default_slate(out)
        for s in out:
            s["label"] = _slate_label(s["draft_group_id"], s["games"])
            s["default"] = s["draft_group_id"] == dflt
        return out
    finally:
        con.close()


# --------------------------------------------------------------------------- games / windows
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_utc(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def kickoff_window(ko: datetime) -> str:
    """Label a UTC kickoff by its America/New_York day/time."""
    et = ko.astimezone(ZoneInfo("America/New_York"))
    wd, hm = et.weekday(), et.hour * 60 + et.minute
    if wd == 3:
        return "TNF"
    if wd == 4:
        return "Fri"
    if wd == 5:
        return "Sat"
    if wd == 0:
        return "MNF"
    if wd == 6:
        if hm < 11 * 60:
            return "Sun morning"
        if hm < 15 * 60:
            return "Sun early"
        if hm < 20 * 60:
            return "Sun late"
        return "SNF"
    return et.strftime("%a")  # Tue / Wed: rare, label by weekday


def _games(con, season: int, week: int) -> list[dict]:
    rows = con.execute(
        "SELECT game_id, kickoff_utc, away_team, home_team, status FROM games WHERE season=? AND week=?",
        (season, week)).fetchall()
    if not rows:
        rows = con.execute(
            "SELECT game_id, MIN(kickoff_utc) AS kickoff_utc, NULL AS away_team, NULL AS home_team, NULL AS status "
            "FROM dk_salaries WHERE game_id LIKE ? GROUP BY game_id", (_prefix(season, week) + "%",)).fetchall()
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        away, home, gid = r["away_team"], r["home_team"], r["game_id"]
        if (not away or not home) and gid and len(gid.split("_")) >= 4:
            away, home = gid.split("_")[2:4]
        ko = _parse_utc(r["kickoff_utc"])
        out.append({"game_id": gid, "kickoff_utc": ko.isoformat() if ko else None, "away": away, "home": home,
                    "status": r["status"] or "scheduled", "started": bool(ko and ko <= now),
                    "window": kickoff_window(ko) if ko else None})
    out.sort(key=lambda g: (g["kickoff_utc"] is None, g["kickoff_utc"] or "", g["game_id"] or ""))
    return out


@app.get("/api/games")
def games(season: int, week: int):
    con = _con()
    try:
        return _games(con, season, week)
    finally:
        con.close()


# --------------------------------------------------------------------------- projections
@app.get("/api/projections")
def projections(
    season: int,
    week: int,
    scoring: str = "ppr",
    position: str = "ALL",
    run_id: Optional[int] = None,
    draft_group_id: Optional[int] = None,
    from_kickoff: Optional[str] = None,
    league_id: Optional[str] = None,
):
    """scoring=league needs league_id: the same players under that ESPN league's rules (fp.league.points)."""
    scoring = scoring.lower()
    position = position.upper()
    if scoring not in SCORINGS + ("league",):
        raise HTTPException(400, f"scoring must be one of {SCORINGS}, or league")
    if (scoring == "league") != (league_id is not None):
        raise HTTPException(400, "scoring=league and league_id go together")
    if position != "ALL" and position not in POSITIONS:
        raise HTTPException(400, "bad position")
    con = _con()
    try:
        if run_id is None:
            run_id = db.latest_run_id(con, season, week)
        if run_id is None:
            return {"run_id": None, "draft_group_id": None, "rows": []}
        league_pts = None
        if league_id is not None:
            from fp.league import points, store
            league_pts = points.league_points(con, run_id, store.league_rules(_league(con, league_id)))

        sql = "SELECT * FROM fp_projections WHERE run_id=? AND scoring=?"
        args: list = [run_id, "ppr" if league_pts is not None else scoring]
        ps = ALL_POSITIONS if position == "ALL" else POSITIONS[position]
        sql += f" AND position IN ({','.join('?' * len(ps))})"
        args += ps
        sql += " ORDER BY mean DESC, name"
        base = con.execute(sql, args).fetchall()
        if league_pts is not None:
            base = [{**dict(r), **league_pts[r["player_id"]], "position": r["position"]}
                    for r in base if r["player_id"] in league_pts]
            base.sort(key=lambda r: (-r["mean"], r["name"]))
        if from_kickoff:
            cutoff = _parse_utc(from_kickoff)
            if cutoff is None:
                raise HTTPException(400, "from_kickoff must be an ISO UTC timestamp")
            ko_of = {g["game_id"]: _parse_utc(g["kickoff_utc"]) for g in _games(con, season, week)}
            base = [r for r in base if ko_of.get(r["game_id"]) and ko_of[r["game_id"]] >= cutoff]

        stats: dict[str, dict] = {}
        sources: dict[str, dict] = {}  # player -> stat -> 'market' (props) | 'model' (usage fill-in)
        n_books: dict[str, dict] = {}
        for r in con.execute(
            f"SELECT player_id, stat, mean, source, n_books FROM stat_projections WHERE run_id=? AND stat IN ({','.join('?' * len(KEY_STATS))})",
            [run_id, *KEY_STATS],
        ):
            stats.setdefault(r["player_id"], {})[r["stat"]] = r["mean"]
            sources.setdefault(r["player_id"], {})[r["stat"]] = r["source"]
            n_books.setdefault(r["player_id"], {})[r["stat"]] = r["n_books"]

        inj = injuries.week_statuses(con, season, week)

        if draft_group_id is None:
            sl = _slates(con, season, week)
            draft_group_id = _default_slate(sl)
        sal: dict[str, int] = {}
        if draft_group_id is not None:
            for r in con.execute(
                "SELECT player_id, salary FROM dk_salaries WHERE draft_group_id=? AND player_id IS NOT NULL",
                (draft_group_id,),
            ):
                sal[r["player_id"]] = r["salary"]

        rows = []
        pos_count: dict[str, int] = {}
        for i, r in enumerate(base, 1):
            pid = r["player_id"]
            pos = "DST" if r["position"] in ("DEF", "DST") else r["position"]
            pos_count[pos] = pos_count.get(pos, 0) + 1
            salary = sal.get(pid)
            i_ = inj.get(pid)
            if i_ and (i_["status"] or "").strip().lower() in ("", "active", "healthy"):
                i_ = None
            rows.append({
                "rank": i, "pos_rank": f"{pos}{pos_count[pos]}", "player_id": pid, "name": r["name"], "position": r["position"],
                "team": r["team"], "opp": r["opp"], "game_id": r["game_id"],
                "proj": r["mean"], "sd": r["sd"], "p10": r["p10"], "p50": r["p50"], "p90": r["p90"],
                "market_share": r["market_share"],
                "frozen_run_id": r["frozen_run_id"],
                "stats": stats.get(pid, {}),
                "sources": sources.get(pid, {}),
                "n_books": n_books.get(pid, {}),
                "injury": i_,
                "no_props": bool(r["no_props"]),     # projected as not playing: no book has a prop on him (ADR 0047)
                "salary": salary,
                "value": round(r["mean"] / (salary / 1000), 3) if salary else None,
            })
        return {"run_id": run_id, "draft_group_id": draft_group_id, "rows": rows}
    finally:
        con.close()


# --------------------------------------------------------------------------- the Owner's ESPN leagues (NFL)
def _on_this_computer(request: Request) -> bool:
    """A browser on the computer that runs the site, at http://localhost. Anything that came through a proxy (Tailscale),
    from another device, or from another web page is not. The ESPN sign-in is only ever accepted from here."""
    from urllib.parse import urlsplit
    local = ("localhost", "127.0.0.1", "::1")
    if not request.client or request.client.host not in ("127.0.0.1", "::1"):
        return False
    if any(h == "forwarded" or h.startswith(("x-forwarded-", "tailscale-")) for h in request.headers.keys()):
        return False
    if urlsplit("//" + request.headers.get("host", "")).hostname not in local:
        return False
    origin = request.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == request.headers["host"]


def _only_here(request: Request) -> None:
    if not _on_this_computer(request):
        raise HTTPException(403, "Do this in a browser on the PC that runs the site, at http://localhost")


def _from_tailscale(host: str) -> bool:
    """The address behind a request that came through Tailscale's proxy. The proxy connects from this computer, but
    uvicorn then puts the visitor's Tailscale address in its place (it does so only for connections from here)."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10" if ip.version == 4 else "fd7a:115c:a1e0::/48")


def _may_sign_in(request: Request) -> bool:
    """This PC, or one of the Owner's own devices over Tailscale: its proxy runs here, says who is asking (it drops that
    header when a visitor sends it) and encrypts the way. Not the home network, which reaches the site unencrypted."""
    from urllib.parse import urlsplit
    if _on_this_computer(request):
        return True
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    return bool(request.client and _from_tailscale(request.client.host)
                and request.headers.get("tailscale-user-login")
                and (urlsplit("//" + host).hostname or "").endswith(".ts.net")
                and (origin is None or urlsplit(origin).netloc == host))


def _only_owner_devices(request: Request) -> None:
    if not _may_sign_in(request):
        raise HTTPException(403, "Open this page at the site's Tailscale address (https://....ts.net), or on the PC")


def _league(con, league_id: str) -> dict:
    from fp.league import store
    league = store.get(con, league_id)
    if league is None:
        raise HTTPException(404, "no such league here")
    return league


def _league_season(con) -> int:
    from fp import pipeline
    r = con.execute("SELECT MAX(season) FROM projection_runs").fetchone()
    return r[0] if r[0] else pipeline.STATUS.get("season") or pipeline.current_week()[0]


@app.get("/api/leagues")
def leagues(request: Request):
    """{leagues: [{league_id, name, season, week (of the rosters), my_team_id, teams, positions, synced_at, last_error}],
    can_connect: this browser may connect a league (it runs on the PC itself), can_sign_in: it may use the ESPN
    sign-in page (the PC, or the Owner's devices over Tailscale)}."""
    from fp.league import store
    con = _con()
    try:
        return {"leagues": [store.summary(con, store.get(con, i)) for i in store.league_ids(con)],
                "can_connect": _on_this_computer(request), "can_sign_in": _may_sign_in(request)}
    finally:
        con.close()


@app.post("/api/leagues/connect")
async def connect_league(request: Request):
    """Body {league: link or number, espn_s2, swid} (both empty = the saved sign-in, or none for a public league). The
    sign-in is saved only once a private league has accepted it: a public one answers to a mistyped one too. The body is read by hand: a validation error would echo it."""
    _only_here(request)
    from fp.league import espn
    try:
        body = await request.json()
        text, s2, swid = (body.get(k) or "" for k in ("league", "espn_s2", "swid"))
        if not all(isinstance(v, str) for v in (text, s2, swid)):
            raise ValueError
    except (ValueError, AttributeError):
        raise HTTPException(400, "send the league link and the sign-in as text") from None

    def work() -> str:
        number = espn.league_number(text)
        _connect(number, espn.clean_sign_in(s2, swid))
        return number
    try:
        return {"league_id": await run_in_threadpool(work)}
    except espn.LeagueError as e:
        raise HTTPException(400, str(e)) from None


def _connect(number: str, given) -> None:
    """given = a new sign-in (espn.SignIn), None = the saved one. Raises LeagueError; nothing is saved then."""
    from fp.league import espn, store
    con = _con()
    try:
        season = _league_season(con)
        store.connect_league(con, number, season, given or espn.saved_sign_in())
        if given and not espn.is_public(number, season):
            espn.save_sign_in(given)
    finally:
        con.close()


# The ESPN sign-in from a phone (fp.league.signin). Bodies are read by hand: a validation error would echo them.
async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "send a JSON object")
    return body


def _sign_in_session(request: Request):
    from fp.league import signin
    _only_owner_devices(request)
    session = signin.find(request.headers.get("x-sign-in", ""))
    if session is None:
        raise HTTPException(404, "This sign-in is over. Start again.")
    return session


@app.post("/api/leagues/signin")
async def start_sign_in(request: Request):
    """Body {league: link or number}. Opens ESPN's sign-in page in a browser on this PC -> {token}: send it as the
    X-Sign-In header with the calls below."""
    _only_owner_devices(request)
    from fp.league import espn, signin
    text = (await _body(request)).get("league")
    try:
        number = espn.league_number(text if isinstance(text, str) else "")
    except espn.LeagueError as e:
        raise HTTPException(400, str(e)) from None
    return {"token": signin.begin(number, lambda got: _connect(number, got)).token}


@app.get("/api/leagues/signin")
def see_sign_in(request: Request, response: Response, n: int = 0):
    """{state: starting | open | connecting | done | failed, message, league_id, picture (base64 jpeg, None = picture n
    is still the newest), n, typing: text | password | "" (the kind of field that is selected), width, height}."""
    response.headers["Cache-Control"] = "no-store"
    return _sign_in_session(request).view(n)


@app.post("/api/leagues/signin/input")
async def sign_in_input(request: Request):
    """A tap, text, key or scroll for the browser on the PC (signin.Session.send)."""
    session = _sign_in_session(request)
    try:
        session.send(await _body(request))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.delete("/api/leagues/signin")
def stop_sign_in(request: Request):
    _sign_in_session(request).close()
    return {"ok": True}


@app.post("/api/leagues/{league_id}/sync")
def sync_league(league_id: str):
    """Read the league from ESPN again. A failed try is not an error here: last_error says why, the rosters stay."""
    from fp.league import store
    con = _con()
    try:
        _league(con, league_id)
        store.sync(con, league_id, _league_season(con))
        return store.summary(con, _league(con, league_id))
    finally:
        con.close()


class LeagueTeam(BaseModel):
    team_id: int


@app.put("/api/leagues/{league_id}/team")
def set_league_team(league_id: str, body: LeagueTeam, request: Request):
    """Which fantasy team is the Owner's, for a league read without a sign-in."""
    _only_here(request)
    from fp.league import espn, store
    con = _con()
    try:
        _league(con, league_id)
        store.set_my_team(con, league_id, body.team_id)
        return {"ok": True}
    except espn.LeagueError as e:
        raise HTTPException(400, str(e)) from None
    finally:
        con.close()


@app.delete("/api/leagues/{league_id}")
def remove_league(league_id: str, request: Request):
    _only_here(request)
    from fp.league import store
    con = _con()
    try:
        _league(con, league_id)
        store.remove(con, league_id)
        return {"ok": True}
    finally:
        con.close()


@app.get("/api/leagues/{league_id}/week")
def league_week(league_id: str, season: int, week: int):
    """Who is on which fantasy team and the lineups, for the week the rosters are for only: {current: false} for any
    other. owners = player_id -> {status mine/taken/waivers, team}; a player not in it is a free agent. unscored = the
    league's rules we do not project. run_id = the projection run of the points. lineup = null until the Owner's team is known, and when the run has no league points (league_points: false). matchup = the chance to beat this week's
    opponent (store.week_matchup)."""
    from fp.league import points, store
    con = _con()
    try:
        league = _league(con, league_id)
        rules = store.league_rules(league)
        out = {"current": (season, week) == (league["season"], league["week"]), "unscored": rules.unscored,
               "yards_allowed": rules.yards_allowed}
        if out["current"]:
            run_id = db.latest_run_id(con, season, week)
            out.update(run_id=run_id, owners=store.owners(con, league), unmatched=store.unmatched(con, league),
                       league_points=points.has_games(con, run_id), lineup=store.week_lineups(con, league, run_id))
            out["matchup"] = store.week_matchup(con, league, run_id, out["lineup"])
        return out
    finally:
        con.close()


MAX_PLAYERS = 200       # players of one history request (SQLite takes a limited number of values)


@app.get("/api/leagues/{league_id}/history")
def league_history(league_id: str, season: int, week: int, players: Optional[str] = None, runs: Optional[str] = None):
    """League points at every projection run of the rosters' week, oldest first ({current: false} for another week):
    runs [{run_id, created_at}], points {player_id: [points or null, one per run]}. null = that run had no projection
    for him. without_points = runs of the week from before league scoring, which have no league points and are not in
    runs. players: ids with commas between them, or all; not given = the Owner's roster. runs: only these run ids."""
    from fp.league import points, store
    try:
        only = None if runs is None else {int(x) for x in runs.split(",")}
    except ValueError:
        raise HTTPException(400, "runs must be run ids with commas between them") from None
    con = _con()
    try:
        league = _league(con, league_id)
        if (season, week) != (league["season"], league["week"]):
            return {"current": False}
        week_runs = con.execute("SELECT run_id, created_at FROM projection_runs WHERE season=? AND week=? ORDER BY run_id",
                                (season, week)).fetchall()
        scored = [r for r in week_runs if points.has_games(con, r["run_id"])]
        use = [r for r in scored if only is None or r["run_id"] in only]
        if players is None:
            ids = [r[0] for r in con.execute("SELECT player_id FROM league_players WHERE league_id=? AND team_id=? AND "
                                             "player_id IS NOT NULL", (league_id, league["my_team_id"]))]
        else:
            ids = None if players == "all" else [x for x in players.split(",") if x][:MAX_PLAYERS]
        got = points.run_means(con, [r["run_id"] for r in use], store.league_rules(league), ids)
        if ids is None:
            ids = sorted({p for g in got.values() for p in g})
        return {"current": True, "runs": [dict(r) for r in use], "without_points": len(week_runs) - len(scored),
                "points": {p: [got[r["run_id"]].get(p) for r in use] for p in ids}}
    finally:
        con.close()


# --------------------------------------------------------------------------- NBA (own database, ADR 0014)
@app.get("/api/nba/game_days")
def nba_game_days():
    """Game days that have a schedule or a projection run, newest first, in the default game day's season.
    default = the next game day with a game not yet final (nba_db.default_game_day), else the newest."""
    con = nba_db.connect()
    try:
        rows = con.execute(
            """SELECT d.game_day,
                      (SELECT COUNT(*) FROM games g WHERE g.game_day=d.game_day) AS games,
                      (SELECT MAX(run_id) FROM projection_runs r WHERE r.game_day=d.game_day) AS run_id
               FROM (SELECT game_day FROM games UNION SELECT game_day FROM projection_runs) d
               ORDER BY d.game_day DESC"""
        ).fetchall()
        out = [dict(r) for r in rows]
        dflt = nba_db.default_game_day(con) or (out[0]["game_day"] if out else None)
        if dflt:  # box-score history fills games back 3+ seasons: list the default day's season only
            season = nba_db.season_of(dflt)
            out = [d for d in out if nba_db.season_of(d["game_day"]) == season]
        for d in out:
            d["default"] = d["game_day"] == dflt
        return out
    finally:
        con.close()


def _game_day(s: str) -> str:
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise HTTPException(400, "game_day must be YYYY-MM-DD (ET date)")


@app.get("/api/nba/games")
def nba_games(game_day: str):
    """One game day's games in tip-off order. tip_utc is ISO UTC; status scheduled/in_progress/final/postponed/canceled.
    Lines (consensus of RotoWire books): spread_home (< 0 = home favored), total, away/home_implied points with
    away/home_implied_source 'team_total' (de-vigged team total) or 'spread_total' (total/2 -/+ spread/2); None = no lines."""
    from fp.model import nba_team
    game_day = _game_day(game_day)
    con = nba_db.connect()
    try:
        games = [dict(r) for r in con.execute(
            """SELECT game_id, tip_utc, away_team, home_team, status, away_score, home_score
               FROM games WHERE game_day=? ORDER BY tip_utc, away_team""", (game_day,))]
        implied = nba_team.day_implied(con, game_day)
        for g in games:
            imp = implied.get(g["game_id"]) or {}
            for k in ("spread_home", "total", "away_implied", "home_implied", "away_source", "home_source"):
                g[k.replace("_source", "_implied_source")] = imp.get(k)
        return {"game_day": game_day, "games": games}
    finally:
        con.close()


@app.get("/api/nba/projections")
def nba_projections(game_day: str, run_id: Optional[int] = None):
    """DK points per player for one game day (players with props plus the 240-minute fill players, #4/#6).
    Each row: fp_projections columns (mean = DK points of the minutes-first simulation (#8) INCLUDING the expected DD/TD bonus, bonus = that expected bonus, sd/p10/p50/p90 = simulated DK points spread and Floor/Median/Ceiling (all 0 for OUT rows), frozen_run_id = None live or the pre-tip run a tipped game's rows were copied from (freeze), market_share 0-1 (0 = fill player),
    minutes = projected minutes, implied_minutes (from props, None for fill players), recent_minutes,
    combo_minutes (check), minutes_source 'props'|'props-thin'|'props-position'|'recent'|'fill'|'out' (status OUT: 0 minutes, mean 0, no stats, market_share None; his position's fill players take his minutes); recent_minutes of a prop player = this season only) plus status ('OUT'|'DOUBT'|'QUES'|'PROB'|'GTD'|'DTD'|None, as of the run), status_source ('rotowire'|'sleeper'|None), starter ('expected'|'confirmed'|None = RotoWire starter), props_pulled_at (when his props disappeared, None = still posted; a warning only), minutes_flag (ADR 0023: plain words on his minutes, parts joined by "; ": 'Spot starter: ...' and/or '... (flag above 1.5x)'; None = none; a warning only), play_chance and minutes_if_plays (ADR 0032: a player without props: his chance 0-1 to enter the game if he is active, and his minutes if he does; minutes = the product; None = props, OUT, or a run before it), play_share and optimizer_points (ADR 0046: a Questionable, GTD or DTD player not yet a confirmed starter: the share of his DK points the optimizer counts and the result; mean stays the full number; None = counted in full), tip_utc, injury_status (Sleeper's players.status, not the #7 status), one key per nba_db.STATS stat (mean or None = no number), sources
    {stat: 'market'|'fill'} and n_books {stat: n}. unmatched = prop names not matched to a player:
    [{name, team, rows}], most rows first. teams = the run's team_minutes rows [{team, game_id, target_minutes,
    minutes_sum, market_minutes, fill_scale, points_scale, implied_points, flag, out_minutes (team-recent minutes of the team's OUT players), props_locked}] ([] when no run); fill_scale = fill minutes / the fill
    players' team-recent minutes (a summary); points_scale = fitted / pre-fit fill minutes under the points fit
    (ADR 0019; older runs: the factor on fill pts/3PM); props_locked 1 = prop players kept their implied minutes and
    points_scale is the factor on the pts/3PM of the team's players without props (ADR 0044), else 0 or None; flag = plain words, parts joined by "; ": prop minutes over
    the target, the fill could not reach it, "points fit short by X points: ...", "points under the T team total by X: ..." (props_locked) (older runs: "points scale
    clipped ..."), or "<name> fitted to M min (warning above W)"."""
    game_day = _game_day(game_day)
    con = nba_db.connect()
    try:
        if run_id is None:
            run_id = nba_db.latest_run_id(con, game_day)
        elif con.execute("SELECT 1 FROM projection_runs WHERE run_id=? AND game_day=?",
                         (run_id, game_day)).fetchone() is None:
            raise HTTPException(404, f"no run {run_id} for game day {game_day}")
        run = con.execute("SELECT created_at, notes FROM projection_runs WHERE run_id=?", (run_id,)).fetchone() \
            if run_id is not None else None
        rows = [] if run_id is None else [dict(r) for r in con.execute(
            """SELECT f.*, g.tip_utc, p.status AS injury_status FROM fp_projections f
               LEFT JOIN games g ON g.game_id = f.game_id LEFT JOIN players p ON p.player_id = f.player_id
               WHERE f.run_id=? AND f.scoring='dk' ORDER BY f.mean DESC, f.name""", (run_id,))]
        from fp.optimizer import nba as nbaopt
        share = nbaopt.run_share(con, run_id) if run_id is not None else None
        stats: dict = {}
        if run_id is not None:
            marks = ",".join("?" * len(nba_db.STATS))
            for r in con.execute(f"SELECT player_id, stat, mean, source, n_books FROM stat_projections "
                                 f"WHERE run_id=? AND stat IN ({marks})", (run_id, *nba_db.STATS)):
                stats.setdefault(r["player_id"], []).append(r)
        for r in rows:
            mine = stats.get(r["player_id"], [])
            r.update({s: None for s in nba_db.STATS})
            r.update({x["stat"]: x["mean"] for x in mine})
            r["sources"] = {x["stat"]: x["source"] for x in mine}
            r["n_books"] = {x["stat"]: x["n_books"] for x in mine if x["n_books"] is not None}
            part = nbaopt.play_share(r["status"], r["starter"], share)
            r["play_share"], r["optimizer_points"] = part, None if part is None else (r["mean"] or 0.0) * part
        teams = [] if run_id is None else [dict(r) for r in con.execute(
            """SELECT team, game_id, target_minutes, minutes_sum, market_minutes, fill_scale, points_scale,
               implied_points, flag, out_minutes, props_locked FROM team_minutes WHERE run_id=? ORDER BY team""", (run_id,))]
        unmatched = [{"name": n, "team": t, "rows": k} for n, t, k in con.execute(
            """SELECT raw_name, team, COUNT(*) AS k FROM props WHERE game_day=? AND player_id IS NULL
               GROUP BY raw_name, team ORDER BY k DESC, raw_name""", (game_day,))]
        return {"game_day": game_day, "run_id": run_id, "created_at": run["created_at"] if run else None,
                "notes": run["notes"] if run else None, "rows": rows, "unmatched": unmatched,
                "teams": teams}
    finally:
        con.close()


@app.get("/api/nba/players")
def nba_players(game_day: str):
    """Players on teams playing on the game day: team, opp, tip, injury status, recent minutes (Minutes column)
    and per-minute rates from box-score history before the game day (season weights from NBA settings).
    rate_source 'history' = own box scores, 'position' = position average (rookies), None = no history at all.
    Each row also has status/status_source/starter/injury (fp.nba_status.day_status right now: RotoWire first,
    Sleeper fallback; injury = the source's own word) and props_pulled_at (None = props still posted)."""
    from fp import nba_status
    from fp.model import nba_rates
    game_day = _game_day(game_day)
    con = nba_db.connect()
    try:
        cfg = nba_db.get_settings(con)
        rows = [dict(r) for r in con.execute(
            """SELECT p.player_id, p.full_name AS name, p.position, p.team, p.status AS injury_status,
                      g.game_id, g.tip_utc,
                      CASE WHEN p.team = g.home_team THEN g.away_team ELSE g.home_team END AS opp
               FROM players p JOIN games g ON g.game_day = ? AND p.team IN (g.home_team, g.away_team)
               ORDER BY p.full_name""", (game_day,))]
        ids = [r["player_id"] for r in rows]
        rates = nba_rates.player_rates(con, game_day, cfg, ids)
        recent = nba_rates.recent_minutes(con, game_day, cfg["recent_games"], ids)
        st = nba_status.day_status(con, game_day)
        pulled = nba_status.pulled_props(con, game_day)
        for r in rows:
            r.update(rates[r["player_id"]])
            s_ = st.get(r["player_id"]) or {}
            r.update({"status": s_.get("status"), "status_source": s_.get("source"), "starter": s_.get("starter"),
                      "injury": s_.get("injury"), "props_pulled_at": pulled.get(r["player_id"])})
            r["minutes"], r["minutes_games"] = recent[r["player_id"]]
        rows.sort(key=lambda r: (r["minutes"] is None, -(r["minutes"] or 0), r["name"]))
        return {"game_day": game_day, "season": nba_db.season_of(game_day), "settings": cfg, "rows": rows}
    finally:
        con.close()


class NbaRateParam(BaseModel):
    """One stat's per-minute rate settings (ADR 0016): half_life in games played (None = no recency), season_decay
    per season back, shrinkage in minutes of position average."""
    half_life: Optional[float] = Field(None, gt=0, le=1000)
    season_decay: float = Field(..., ge=0, le=1)
    shrinkage: float = Field(..., ge=0, le=10000)


class NbaSettings(BaseModel):
    """Partial update of NBA settings; omitted keys (and, in rate_params, omitted stats) keep their stored value."""
    rate_params: Optional[Dict[str, NbaRateParam]] = None
    recent_games: Optional[int] = Field(None, ge=1, le=82)
    points_fit: Optional[bool] = None   # ADR 0019: fit fill minutes so team points equal the team total
    props_locked: Optional[bool] = None   # ADR 0044: prop players keep their implied minutes (needs points_fit)
    minutes_warning: Optional[float] = Field(None, ge=0, le=48)   # flag players fitted over this many minutes
    starter_minutes: Optional[float] = Field(None, ge=0, le=48)   # ADR 0023: a fill starter's baseline floor
    fill_flag_factor: Optional[float] = Field(None, gt=1, le=10)  # ADR 0023: flag fill players past this x baseline
    questionable_share: Optional[float] = Field(None, gt=0, le=1)  # ADR 0046: optimizer only; 1 = off


@app.get("/api/nba/settings")
def nba_settings():
    con = nba_db.connect()
    try:
        return nba_db.get_settings(con)
    finally:
        con.close()


@app.get("/api/scorecard")
def scorecard_view(sport: str = "nba"):
    """How close each measure is to its goals (ADR 0033): fp.scorecard.summary, plus running = slates are being scored
    in the background right now. Uploaded contests of both sports count for ownership and Cash %. Read-only."""
    from fp import scorecard, scorecard_job
    sport = _sport(sport)
    con = nba_db.connect() if sport == "nba" else _con()
    try:
        fcon = _con() if sport == "nba" else con      # uploaded contests of both sports are in fp.db
        try:
            return dict(scorecard.summary(con, sport, fcon),
                        running=scorecard_job.running(sport) or scorecard_job.running("contests"))
        finally:
            fcon.close()
    finally:
        con.close()


@app.get("/api/nba/backtest")
def nba_backtest(variant: str = "live", game_day: Optional[str] = None):
    """Daily backtest (#13): scored game days of a variant ('live' = frozen pre-tip projections) vs box scores.
    Read-only (scoring runs in the NBA refresh). With game_day, also that day's per-player rows.
    Shape: fp.model.nba_backtest.summary."""
    from fp.model import nba_backtest
    if variant not in nba_backtest.VARIANTS:
        raise HTTPException(400, "unknown backtest variant: %s" % variant)
    con = nba_db.connect()
    try:
        return nba_backtest.summary(con, variant, game_day)
    finally:
        con.close()


@app.get("/api/nba/backtest/compare")
def nba_backtest_compare():
    """Re-run variants (#14) vs 'live', paired on the same game days and players. Read-only (re-runs happen in
    the NBA refresh). Shape: fp.model.nba_backtest.compare."""
    from fp.model import nba_backtest
    con = nba_db.connect()
    try:
        return nba_backtest.compare(con)
    finally:
        con.close()


@app.get("/api/nba/backtest/tuning")
def nba_backtest_tuning():
    """Latest rates-only season-weight tuning on box-score history (#14), or {"tuned_at": null} before the first.
    Read-only. Shape: fp.model.nba_tuning.latest."""
    from fp.model import nba_tuning
    con = nba_db.connect()
    try:
        return nba_tuning.latest(con)
    finally:
        con.close()


@app.get("/api/nba/backtest/implied-weights")
def nba_backtest_implied_weights():
    """Latest implied-minutes stat-weight fit on past props, or {"tuned_at": null} before the first. Read-only
    (the fit runs in the NBA refresh). Shape: fp.model.nba_implied_weights.latest."""
    from fp.model import nba_implied_weights
    con = nba_db.connect()
    try:
        return nba_implied_weights.latest(con)
    finally:
        con.close()


@app.put("/api/nba/settings")
def nba_save_settings(body: NbaSettings):
    vals = {k: v for k, v in body.model_dump().items() if v is not None}
    rp = vals.get("rate_params")
    if rp is not None:
        bad = sorted(set(rp) - set(nba_db.STATS))
        if bad:
            raise HTTPException(400, "rate_params: unknown stat(s) %s; stats are %s" % (", ".join(bad),
                                                                                     ", ".join(nba_db.STATS)))
    con = nba_db.connect()
    try:
        if rp is not None:
            merged = nba_db.get_settings(con)["rate_params"]
            merged.update(rp)
            vals["rate_params"] = merged
        return nba_db.save_settings(con, vals)
    finally:
        con.close()


@app.get("/api/nba/slates")
def nba_slates(game_day: str):
    """DraftKings slates of one game day, biggest first (games desc, then start). players = salary rows,
    matched = rows with a player id; locked = the slate's first game has tipped, finished = its last game has.
    default = first slate not finished, else the first. blocked = the plain-words reason the last refresh
    could not download salaries from DraftKings (None = no block)."""
    from fp import pipeline
    game_day = _game_day(game_day)
    now = datetime.now(timezone.utc)
    con = nba_db.connect()
    try:
        out = []
        for r in con.execute(
                """SELECT s.draft_group_id, s.label, s.source, s.games, s.start_utc,
                          COUNT(k.dk_player_id) AS players, COUNT(k.player_id) AS matched,
                          MIN(k.tip_utc) AS first_tip, MAX(k.tip_utc) AS last_tip
                   FROM dk_slates s LEFT JOIN dk_salaries k ON k.draft_group_id = s.draft_group_id
                   WHERE s.game_day=? GROUP BY s.draft_group_id
                   ORDER BY s.games DESC, s.start_utc, s.draft_group_id""", (game_day,)):
            d = dict(r)
            first, last = _parse_utc(d.pop("first_tip")), _parse_utc(d.pop("last_tip"))
            d["locked"] = bool(first and first <= now)
            d["finished"] = bool(last and last <= now)
            out.append(d)
        dflt = next((s for s in out if not s["finished"]), out[0] if out else None)
        for s in out:
            s["default"] = s is dflt
        return {"game_day": game_day, "slates": out, "blocked": pipeline.status("nba").get("dk_blocked")}
    finally:
        con.close()


@app.get("/api/nba/salaries")
def nba_salaries(game_day: str, draft_group_id: int):
    """One DK slate's salary rows, highest salary first: player_id (None = not matched), dk_player_id, name, team,
    opp, position (DK listed, 'PG/SG'), roster_positions ('PG/SG/G/UTIL'), salary, dk_status, game_id, tip_utc.
    game_ids = the slate's games; unmatched = DK names with no player id [{name, team}]. 404 = slate not on that day."""
    game_day = _game_day(game_day)
    con = nba_db.connect()
    try:
        sl = con.execute("SELECT label FROM dk_slates WHERE draft_group_id=? AND game_day=?",
                         (draft_group_id, game_day)).fetchone()
        if sl is None:
            raise HTTPException(404, f"no DK slate {draft_group_id} on {game_day}")
        rows = [dict(r) for r in con.execute(
            """SELECT player_id, dk_player_id, name, team, opp, position, roster_positions, salary, dk_status,
                      game_id, tip_utc FROM dk_salaries WHERE draft_group_id=? ORDER BY salary DESC, name""",
            (draft_group_id,))]
        game_ids = sorted({r["game_id"] for r in rows if r["game_id"]})
        unmatched = [{"name": r["name"], "team": r["team"]} for r in rows if r["player_id"] is None]
        return {"game_day": game_day, "draft_group_id": draft_group_id, "label": sl["label"],
                "game_ids": game_ids, "rows": rows,
                "unmatched": unmatched}
    finally:
        con.close()


@app.post("/api/nba/slates/import")
async def nba_import_slate(request: Request, label: Optional[str] = None):
    """Body = a DraftKings NBA salary CSV (DKSalaries.csv, Content-Type text/csv). Returns {draft_group_id,
    game_day, label, rows, games, matched, kept}; kept = the slate had already started, so its earlier salaries stay.
    400 = empty or not a salary CSV. Salaries do not change projections, so nothing is recomputed."""
    raw = await request.body()
    if not raw.strip():
        raise HTTPException(400, "empty CSV")
    text = raw.decode("utf-8-sig", errors="replace")
    from fp.ingest import nba_draftkings

    def work():
        con = nba_db.connect()
        try:
            return nba_draftkings.import_salary_csv(con, text, label)
        finally:
            con.close()
    try:
        return await run_in_threadpool(work)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try the import again in a minute.")


# --------------------------------------------------------------------------- optimizer
class EvContest(BaseModel):
    """The double-up or 50/50 lineups are built for, as chosen in Settings (CashRequest)."""
    entries: int = Field(..., ge=2, le=1000000)
    paid: int = Field(..., ge=1)
    fee: float = Field(..., gt=0)
    prize: float = Field(..., gt=0)
    multi: bool = False


class OptimizeGoal(BaseModel):
    """optimize_for: projection = most projected points; ev = most expected profit in contest (ADR 0049), which it
    needs. Randomness is not used for ev."""
    optimize_for: Literal["projection", "ev"] = "projection"
    contest: Optional[EvContest] = None


def _ev_step(con, sport: str, req, run_id: int, pool: list) -> tuple:
    """(build_lineups' improve step, {contest, field} for the answer), both None when building for projection. 422 with
    a plain reason when EV cannot be worked out."""
    if req.optimize_for != "ev":
        return None, None
    if req.contest is None:
        raise HTTPException(422, "Building for EV needs a contest.")
    from fp.dfs import ev_lineups
    try:
        return ev_lineups.prepare(con, sport, req.draft_group_id, run_id, pool, req.contest.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e))


class OptimizeRequest(OptimizeGoal):
    run_id: int
    draft_group_id: int
    n: int = Field(10, ge=1, le=150)
    locks: List[Union[int, str]] = []          # dk_player_id (player_id / DST team abbr also accepted)
    excludes: List[Union[int, str]] = []
    exposures: dict[str, float] = {}   # dk_player_id -> max exposure 0..1
    max_exposure: float = Field(1.0, gt=0, le=1)
    min_unique: int = Field(1, ge=1, le=9)
    qb_stack: int = Field(0, ge=0, le=4)
    bring_back: int = Field(0, ge=0, le=3)
    no_opp_dst: bool = False
    randomness: float = Field(0.0, ge=0, le=1)
    max_per_team: int = Field(4, ge=1, le=8)
    min_salary: int = Field(0, ge=0)
    swap_utc: Optional[str] = None     # late swap: players kicking off before it are left out unless locked
    slot_locks: Dict[str, str] = {}    # dk_player_id -> slot (own position or FLEX); also locks the player
    seed: Optional[int] = None


def _swap_excludes(pool, swap_utc: Optional[str], locks, time_key: str) -> set:
    """Late swap: dk_player_ids whose game starts (pool[time_key]) before swap_utc, locked players kept.
    422 when swap_utc is not a date and time."""
    if not swap_utc:
        return set()
    swap = _parse_utc(swap_utc)
    if swap is None:
        raise HTTPException(422, f"Swap time {swap_utc!r} is not a date and time.")
    out = set()
    for p in pool:
        t = _parse_utc(p.get(time_key))
        if t is not None and t < swap and p["dk_player_id"] not in locks:
            out.add(p["dk_player_id"])
    return out


def _dk():
    try:
        from fp.optimizer import dk  # lazy: written by another team
    except ImportError as e:
        raise HTTPException(503, f"optimizer not available: {e}")
    return dk


def _run_optimize(req: OptimizeRequest):
    dk = _dk()
    con = _con()
    try:
        pool = dk.load_pool(con, req.run_id, req.draft_group_id)
        if not pool:
            raise HTTPException(404, "empty player pool for that run / draft group")
        improve, ev = _ev_step(con, "nfl", req, req.run_id, pool)
    finally:
        con.close()
    # optimizer keys everything on dk_player_id; accept player_id too
    lookup = {}
    for p in pool:
        lookup[str(p["dk_player_id"])] = p["dk_player_id"]
        if p.get("player_id"):
            lookup.setdefault(str(p["player_id"]), p["dk_player_id"])
    conv = lambda xs: tuple(lookup[str(x)] for x in xs if str(x) in lookup)
    exposures = {lookup[str(k)]: (0.0, max(0.0, min(1.0, float(v))))
                 for k, v in req.exposures.items() if str(k) in lookup}
    slot_locks = {lookup[str(k)]: v for k, v in req.slot_locks.items() if str(k) in lookup}
    locks = tuple(set(conv(req.locks)) | set(slot_locks))
    excludes = tuple(set(conv(req.excludes)) | _swap_excludes(pool, req.swap_utc, locks, "kickoff_utc"))
    try:
        lineups = dk.optimize(
            pool, n=req.n, locks=locks, excludes=excludes,
            max_exposure=req.max_exposure, min_unique=req.min_unique, qb_stack=req.qb_stack,
            bring_back=req.bring_back, no_opp_dst=req.no_opp_dst, max_per_team=req.max_per_team,
            min_salary=req.min_salary, randomness=0.0 if improve else req.randomness, seed=req.seed,
            exposures=exposures or None, slot_locks=slot_locks or None, improve=improve,
        )
    except (ValueError, RuntimeError) as e:
        raise HTTPException(422, f"optimizer failed: {e}")
    if not lineups:
        raise HTTPException(422, "no feasible lineups with those settings")
    return dk, lineups, ev


def _exposure(lineups: list[dict]) -> list[dict]:
    agg: dict = {}
    for lu in lineups:
        for p in lu["players"]:
            key = p["dk_player_id"]
            e = agg.setdefault(key, {"dk_player_id": key, "player_id": p.get("player_id"), "name": p.get("name"), "position": p.get("position"),
                                     "team": p.get("team"), "salary": p.get("salary"), "proj": p.get("proj"), "count": 0})
            e["count"] += 1
    n = len(lineups)
    out = sorted(agg.values(), key=lambda e: (-e["count"], -(e["proj"] or 0)))
    for e in out:
        e["pct"] = round(100 * e["count"] / n, 1)
    return out


# --------------------------------------------------------------------------- NBA optimizer (#11)
class NbaOptimizeRequest(OptimizeGoal):
    """DK NBA Classic build. run_id None = the game day's latest run; the page sends the run it showed so a
    background refresh between loading the pool and pressing Optimize does not change the numbers under it.
    locks / excludes / exposures key on dk_player_id (player_id also accepted). exclude_teams = team
    abbreviations whose players never appear. swap_utc = the swap time (late swap, ISO, Z ok): players whose game
    tips before it are left out unless locked (lock the ones already in your lineup). No strategy settings (ADR 0010)."""
    game_day: str
    draft_group_id: int
    run_id: Optional[int] = None
    n: int = Field(10, ge=1, le=150)
    locks: List[Union[int, str]] = []
    excludes: List[Union[int, str]] = []
    exclude_teams: List[str] = []
    swap_utc: Optional[str] = None
    exposures: Dict[str, float] = {}   # dk_player_id -> max exposure 0..1
    max_exposure: float = Field(1.0, gt=0, le=1)
    min_unique: int = Field(1, ge=1, le=8)
    randomness: float = Field(0.0, ge=0, le=1)
    min_salary: int = Field(0, ge=0, le=50000)
    slot_locks: Dict[str, str] = {}    # dk_player_id -> slot (PG..UTIL, one he is eligible for); also locks him
    seed: Optional[int] = None


def _nba_pool(game_day: str, draft_group_id: int, run_id: Optional[int]):
    """(run_id, pool, left_out) of one slate; 404 when the slate or run is not on that game day."""
    from fp.optimizer import nba as nbaopt
    con = nba_db.connect()
    try:
        if con.execute("SELECT 1 FROM dk_slates WHERE draft_group_id=? AND game_day=?",
                       (draft_group_id, game_day)).fetchone() is None:
            raise HTTPException(404, f"no DK slate {draft_group_id} on {game_day}")
        if run_id is None:
            run_id = nba_db.latest_run_id(con, game_day)
            if run_id is None:
                raise HTTPException(404, f"no projections for {game_day} yet")
        elif con.execute("SELECT 1 FROM projection_runs WHERE run_id=? AND game_day=?",
                         (run_id, game_day)).fetchone() is None:
            raise HTTPException(404, f"no run {run_id} for game day {game_day}")
        pool, left_out = nbaopt.load_pool(con, run_id, draft_group_id)
        return run_id, pool, left_out
    finally:
        con.close()


@app.get("/api/nba/pool")
def nba_pool(game_day: str, draft_group_id: int, run_id: Optional[int] = None):
    """Player pool of one DK NBA slate for the optimizer. rows = salary rows with a projection in the run
    (proj = the points the optimizer counts: fp_projections mean incl. the expected DD/TD bonus (full_proj), times
    play_share for a Questionable player until the news is in (ADR 0046; None = counted in full); sd, p10/p50/p90 = Floor/Median/Ceiling, minutes,
    status, frozen = the game had tipped and the row is the frozen pre-tip one, market_share 0-1) plus dk_player_id, player_id, name,
    position (DK listed), roster_positions (slots 'PG/SG/G/UTIL'), salary, team, opp, game_id, tip_utc, dk_status.
    left_out = salary rows not in the pool [{dk_player_id, player_id, name, team, salary, reason 'OUT'|'no projection',
    position, roster_positions, opp, game_id, tip_utc}]. tips = the slate's distinct tip times, sorted
    [{tip_utc, game_ids}] (the swap time dropdown)."""
    game_day = _game_day(game_day)
    run_id, rows, left_out = _nba_pool(game_day, draft_group_id, run_id)
    tips: dict = {}
    for r in list(rows) + list(left_out):
        if r.get("tip_utc"):
            tips.setdefault(r["tip_utc"], set()).add(r["game_id"])
    return {"game_day": game_day, "draft_group_id": draft_group_id, "run_id": run_id,
            "rows": rows, "left_out": left_out,
            "tips": [{"tip_utc": t, "game_ids": sorted(g for g in tips[t] if g)} for t in sorted(tips)]}


def _nba_run_optimize(req: NbaOptimizeRequest):
    from fp.optimizer import nba as nbaopt
    from fp import nba_teams
    game_day = _game_day(req.game_day)
    run_id, pool, left_out = _nba_pool(game_day, req.draft_group_id, req.run_id)
    if not pool:
        raise HTTPException(404, "empty player pool for that run / slate")
    lookup: dict = {}
    for p in pool:
        lookup[str(p["dk_player_id"])] = p["dk_player_id"]
        if p.get("player_id"):
            lookup.setdefault(str(p["player_id"]), p["dk_player_id"])
    gone: dict = {}
    for x in left_out:
        gone[str(x["dk_player_id"])] = x
        if x.get("player_id"):
            gone.setdefault(str(x["player_id"]), x)
    for x in list(req.locks) + list(req.slot_locks):
        if str(x) in lookup:
            continue
        if str(x) in gone:
            g = gone[str(x)]
            raise HTTPException(422, f"{g['name']} is locked but is not in the player pool "
                                     f"({g['reason']}). Unlock him and build again.")
        raise HTTPException(422, f"Locked player {x} is not on this slate. Unlock him and build again.")
    conv = lambda xs: tuple(lookup[str(x)] for x in xs if str(x) in lookup)
    exposures = {lookup[str(k)]: (0.0, max(0.0, min(1.0, float(v))))
                 for k, v in req.exposures.items() if str(k) in lookup}
    con = nba_db.connect()
    try:
        improve, ev = _ev_step(con, "nba", req, run_id, pool)
    finally:
        con.close()
    teams = tuple(t for t in (nba_teams.norm_team(x) for x in req.exclude_teams) if t)
    slot_locks = {lookup[str(k)]: v for k, v in req.slot_locks.items() if str(k) in lookup}
    locks = tuple(set(conv(req.locks)) | set(slot_locks))
    excludes = set(conv(req.excludes)) | _swap_excludes(pool, req.swap_utc, locks, "tip_utc")
    try:
        lineups = nbaopt.optimize(
            pool, n=req.n, locks=locks, excludes=tuple(excludes), exclude_teams=teams,
            max_exposure=req.max_exposure, min_unique=req.min_unique, min_salary=req.min_salary,
            randomness=0.0 if improve else req.randomness, seed=req.seed, exposures=exposures or None,
            slot_locks=slot_locks or None, improve=improve)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(422, f"optimizer failed: {e}")
    if not lineups:
        raise HTTPException(422, "no feasible lineups with those settings")
    return nbaopt, run_id, lineups, ev


@app.post("/api/nba/optimize")
def nba_optimize(req: NbaOptimizeRequest):
    """Lineups in slot order PG SG SF PF C G F UTIL (each player dict has slot), salary, proj, exposure_sum
    (sum of the lineup's players' exposure %); exposure = per-player counts/pct; exposure_sum = {avg, min, max}
    over the set (the "vs set average" figure); run_id = the run the numbers came from; ev = {contest, field} when
    built for EV (OptimizeGoal), else None."""
    _, run_id, lineups, ev = _nba_run_optimize(req)
    exposure = _exposure(lineups)
    pct = {e["dk_player_id"]: e["pct"] for e in exposure}
    for lu in lineups:
        lu["exposure_sum"] = round(sum(pct[p["dk_player_id"]] for p in lu["players"]), 1)
    sums = [lu["exposure_sum"] for lu in lineups]
    summary = {"avg": round(sum(sums) / len(sums), 1), "min": min(sums), "max": max(sums)}
    return {"n": len(lineups), "requested": req.n, "run_id": run_id, "lineups": lineups, "exposure": exposure,
            "exposure_sum": summary, "ev": ev}


@app.post("/api/nba/optimize/csv")
def nba_optimize_csv(req: NbaOptimizeRequest):
    """DK NBA upload CSV: header PG,SG,SF,PF,C,G,F,UTIL then one row of DK player ids per lineup."""
    nbaopt, _, lineups, _ = _nba_run_optimize(req)
    return Response(
        nbaopt.to_dk_csv(lineups), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="dk_nba_lineups_{req.draft_group_id}.csv"'},
    )


@app.get("/api/pool")
def pool(run_id: int, draft_group_id: int):
    dk = _dk()
    con = _con()
    try:
        return dk.load_pool(con, run_id, draft_group_id)
    finally:
        con.close()


@app.post("/api/optimize")
def optimize(req: OptimizeRequest):
    _, lineups, ev = _run_optimize(req)
    exposure = _exposure(lineups)
    pct = {e["dk_player_id"]: e["pct"] for e in exposure}
    for lu in lineups:
        lu["exposure_sum"] = round(sum(pct[p["dk_player_id"]] for p in lu["players"]), 1)
    sums = [lu["exposure_sum"] for lu in lineups]
    summary = {"avg": round(sum(sums) / len(sums), 1), "min": min(sums), "max": max(sums)} if sums else None
    return {"n": len(lineups), "lineups": lineups, "exposure": exposure, "exposure_sum": summary, "ev": ev}


@app.post("/api/optimize/csv")
def optimize_csv(req: OptimizeRequest):
    dk, lineups, _ = _run_optimize(req)
    return Response(
        dk.to_dk_csv(lineups), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="dk_lineups_{req.draft_group_id}.csv"'},
    )


# --------------------------------------------------------------------------- locked lineups
class LockedPlayer(BaseModel):
    dk_player_id: int
    slot: str
    proj: float


class LockedLineup(BaseModel):
    sport: str
    draft_group_id: int
    players: List[LockedPlayer]


@app.get("/api/locked_lineups")
def locked_lineups(sport: str, draft_group_id: int):
    """The slate's locked lineups, oldest first: [{id, sport, draft_group_id, salary, proj, created_at, players
    [{dk_player_id, slot, name, team, position, salary, start_utc, proj}]}]. proj = when it was locked."""
    from fp import locked_lineups as ll
    sport = _sport(sport)
    con = _con()
    try:
        return ll.list_lineups(con, sport, draft_group_id)
    finally:
        con.close()


@app.post("/api/locked_lineups")
def save_locked_lineup(body: LockedLineup):
    """Save one built lineup. 422 = not a full lineup of that slate; saving it twice keeps one."""
    from fp import locked_lineups as ll
    sport = _sport(body.sport)
    con = _con()
    try:
        sal = nba_db.connect() if sport == "nba" else con
        try:
            return ll.save(con, sal, sport, body.draft_group_id, [p.model_dump() for p in body.players])
        finally:
            if sal is not con:
                sal.close()
    except ValueError as e:
        raise HTTPException(422, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


@app.delete("/api/locked_lineups/{lineup_id}")
def delete_locked_lineup(lineup_id: int):
    """deleted = False when it was already gone (removed in another browser)."""
    from fp import locked_lineups as ll
    con = _con()
    try:
        return {"deleted": ll.delete(con, lineup_id)}
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


# --------------------------------------------------------------------------- saved contests
class SavedContest(BaseModel):
    """A double-up or 50/50 to build lineups for. id = the saved one to change, none = a new one."""
    id: Optional[int] = None
    sport: str
    name: str = ""
    type: str = "double_up"
    entries: int
    paid: int
    fee: float
    prize: float
    multi: bool = False


@app.get("/api/saved_contests")
def saved_contests(sport: str):
    """The sport's saved contests, oldest first: [{id, sport, name, type 'double_up'|'fifty_fifty'|'custom', entries,
    paid (places), fee, prize (per paid place), multi}]."""
    from fp import saved_contests as sc
    sport = _sport(sport)
    con = _con()
    try:
        return sc.list_contests(con, sport)
    finally:
        con.close()


@app.post("/api/saved_contests")
def save_contest(body: SavedContest):
    """Add a contest or change a saved one; answers it as saved. 422 with a plain reason when it is impossible."""
    from fp import saved_contests as sc
    sport = _sport(body.sport)
    con = _con()
    try:
        return sc.save(con, sport, body.model_dump(exclude={"id", "sport"}), body.id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


@app.delete("/api/saved_contests/{contest_id}")
def delete_saved_contest(contest_id: int):
    """deleted = False when it was already gone (deleted in another browser)."""
    from fp import saved_contests as sc
    con = _con()
    try:
        return {"deleted": sc.delete(con, contest_id)}
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


# --------------------------------------------------------------------------- Cash % (ADR 0029)
class CashRequest(BaseModel):
    """Cash % of built lineups in a double-up / 50-50 (fp.dfs.cash). lineups = lists of dk_player_id; run_id = the
    projection run the page showed. entries, paid (places paid), fee and prize (per paid place) describe the contest;
    multi = each user may enter more than once, which picks the field it is played against (ADR 0040)."""
    sport: str
    draft_group_id: int
    run_id: int
    lineups: List[List[int]] = Field(..., min_length=1, max_length=150)
    entries: int = Field(..., ge=2, le=1000000)
    paid: int = Field(..., ge=1)
    fee: float = Field(..., gt=0)
    prize: float = Field(..., gt=0)
    multi: bool = False


@app.post("/api/cash")
def cash_percent(req: CashRequest):
    """{lineups [{cash 0-1, profit, ownership (total projected %), tagged [names], out [names]}], average, break_even, nights {bad, typical, good}
    (how many of the lineups cash, 10th / 50th / 90th percentile), field {contest 'double_up'|'double_up_multi',
    source 'saved'|'simulated', lineups},
    missing [names without simulated numbers], cash_id (for /api/cash/plan)}. 422 with a plain reason when it cannot be worked out
    (after lock, a run without saved simulated numbers, an impossible contest). Saved before lock to be scored."""
    from fp.dfs import cash
    if req.sport not in ("nfl", "nba"):
        raise HTTPException(422, "sport must be nfl or nba")
    con = nba_db.connect() if req.sport == "nba" else _con()
    try:
        return cash.cash_percent(con, req.sport, req.draft_group_id, req.run_id, req.lineups,
                                 req.model_dump(include={"entries", "paid", "fee", "prize", "multi"}))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


class EntryPlanRequest(BaseModel):
    """Entry plan (ADR 0036) for the lineups of one /api/cash answer. way: single | bankroll | choice.
    max_entries: bankroll and choice. stake: cautious | balanced | aggressive. give_up: the slider, 0 = most profit,
    1 = smallest swings."""
    sport: str
    cash_id: int
    way: str
    max_entries: Optional[int] = None
    bankroll: Optional[float] = Field(None, le=1e9)
    stake: str = "balanced"
    give_up: float = 0.0


@app.post("/api/cash/plan")
def cash_plan(req: EntryPlanRequest):
    """{way, counts [entries per lineup], skip None|'break_even'|'bankroll', limit ($ of expected profit the slider
    allows giving up), share (of the contest's entries), left_out [lineups with a player who
    scores 0], plan / best / even {counts, entries, cost, profit, swing, lose, all_miss}}. Does not simulate again.
    409: call /api/cash again first (server restarted, or the OUT players changed). 422 with a plain reason when
    there is no plan. Saved before lock to be scored."""
    from fp.dfs import cash
    if req.sport not in ("nfl", "nba"):
        raise HTTPException(422, "sport must be nfl or nba")
    con = nba_db.connect() if req.sport == "nba" else _con()
    try:
        return cash.plan_entries(con, **req.model_dump())
    except cash.StaleCash as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


# --------------------------------------------------------------------------- projected ownership (ADR 0030, 0035)
class OwnershipRequest(BaseModel):
    sport: str
    draft_group_id: int
    contest: str = "double_up"


def _ownership_view(sport: str, gid: int, contest: str) -> dict:
    from fp.dfs import ownership, ownership_job
    from fp.dfs.settings import CONTESTS
    if contest not in CONTESTS:
        raise HTTPException(422, f"contest must be one of {list(CONTESTS)}")
    con = nba_db.connect() if sport == "nba" else _con()
    try:
        v = ownership.view(con, sport, gid, contest=contest)
        jobs = ownership_job.pending(sport)
        v["running"] = v["can_update"] and (gid in jobs or (None in jobs and gid in ownership.due(con, sport)))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()
    v["problem"] = "The calculation failed." if v["can_update"] and ownership_job.failed(sport, gid) else None
    v["contest"] = contest
    v["contests"] = [{"id": k, "label": t} for k, t in CONTESTS.items()]
    return v


@app.get("/api/ownership")
def projected_ownership(sport: str, draft_group_id: int, contest: str = "double_up"):
    """Projected ownership of one DK Classic slate in one contest type: {contest, contests [{id, label}] (all types),
    guess (this type's field is a guess, not fitted on results), own {dk_player_id: percent}, created_at, can_update
    (newer projections than the numbers, or none yet), running, reason (why there can be none), problem (the last
    calculation asked for failed)}. A player with no projection has no number."""
    return _ownership_view(_sport(sport), draft_group_id, contest)


@app.post("/api/ownership")
def calculate_ownership(req: OwnershipRequest):
    """Calculate one slate's ownership in the background for every contest type, whatever day it locks; same shape as the GET, which the
    page asks until running is false. 422 = this slate can't have any."""
    from fp.dfs import ownership_job
    sport = _sport(req.sport)
    v = _ownership_view(sport, req.draft_group_id, req.contest)
    if v["reason"]:
        raise HTTPException(422, v["reason"])
    if v["can_update"]:
        ownership_job.start(sport, req.draft_group_id)
        v = _ownership_view(sport, req.draft_group_id, req.contest)
    return v


# --------------------------------------------------------------------------- data refresh
def _refresh(odds_only: bool = True, sport: str = "nfl", short: bool = False):
    import os
    from fp import pipeline, scorecard_job
    from fp.dfs import ownership_job
    if sport == "nba":
        if pipeline.run(sport="nba", short=short):
            ownership_job.start("nba")
            if not short:       # only a full refresh brings new box scores
                scorecard_job.start("nba")
        return
    season = int(os.environ["FP_SEASON"]) if os.environ.get("FP_SEASON") else None
    week = int(os.environ["FP_WEEK"]) if os.environ.get("FP_WEEK") else None
    if odds_only:  # the first refresh of an empty database always loads history (as run_week.py does)
        con = _con()
        try:
            odds_only = pipeline.has_history(con)
        finally:
            con.close()
    if pipeline.run(season, week, odds_only=odds_only):
        ownership_job.start("nfl")
        if not odds_only:       # only a full refresh brings new player stats
            scorecard_job.start("nfl")


def _sport(sport: str) -> str:
    from fp import pipeline
    sport = sport.lower()
    if sport not in pipeline.SPORTS:
        raise HTTPException(400, f"sport must be one of {pipeline.SPORTS}")
    return sport


@app.get("/api/status")
def status(sport: str = "nfl"):
    from fp import pipeline
    sport = _sport(sport)
    st = dict(pipeline.status(sport))
    if not st.get("last_ok"):  # site started without a refresh: use the latest saved run
        con = nba_db.connect() if sport == "nba" else _con()
        try:
            r = con.execute("SELECT created_at FROM projection_runs ORDER BY run_id DESC LIMIT 1").fetchone()
            st["last_ok"] = r[0] if r else None
            if sport == "nba" and not st["last_ok"]:  # no NBA projection run yet: last players load
                st["last_ok"] = con.execute("SELECT MAX(updated_at) FROM players").fetchone()[0]
        finally:
            con.close()
    try:
        sched = pipeline.refresh_schedule(sport)
    except Exception:  # a busy database must not turn the status line into "Server offline"
        sched = {"next_refresh": None}
    return {**st, "version": pipeline.VERSION, **sched}


@app.post("/api/refresh")
def refresh(sport: str = "nfl"):
    import threading
    from fp import pipeline
    sport = _sport(sport)
    if pipeline.status(sport)["running"]:
        return {"started": False, "reason": "already running"}
    threading.Thread(target=_refresh, kwargs={"sport": sport}, daemon=True).start()
    return {"started": True}


def _schedule_tick(sport: str) -> bool:
    """Run this sport's refresh if its schedule says it is due (pipeline.refresh_schedule). True when one ran."""
    from fp import pipeline
    now = pipeline.utc_now()
    if not pipeline.refresh_due(sport, now):
        return False
    try:
        _refresh(sport=sport, short=pipeline.short_refresh_due(sport, now))
    except Exception:  # it may have failed before the pipeline started: wait for the next mark, not the next tick
        pipeline.note_refresh_start(sport, now)
        raise
    return True


# --------------------------------------------------------------------------- DK contest history (ADR 0026)
class ContestSettings(BaseModel):
    username: str = Field("", max_length=100)


class ContestIds(BaseModel):
    ids: List[str]


class ContestPayouts(BaseModel):
    text: str = Field("", max_length=20000)


async def _csv_body(request: Request) -> str:
    raw = await request.body()
    if not raw.strip():
        raise HTTPException(400, "empty CSV")
    return raw.decode("utf-8-sig", errors="replace")


@app.get("/api/contests/settings")
def contest_settings():
    from fp import contests
    con = _con()
    try:
        return {"username": contests.get_username(con)}
    finally:
        con.close()


@app.put("/api/contests/settings")
def contest_save_settings(body: ContestSettings):
    from fp import contests
    con = _con()
    try:
        return {"username": contests.set_username(con, body.username)}
    finally:
        con.close()


@app.post("/api/contests/history")
async def contest_import_history(request: Request):
    """Body = DK's entry history CSV (My Contests > History > Download Entry History), Content-Type text/csv."""
    from fp import contests, scorecard_job
    text = await _csv_body(request)
    con = _con()
    try:
        out = contests.import_history(con, text)
        scorecard_job.start("contests")     # it may bring the size and places paid of a results file already here
        return out
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/api/contests/results")
async def contest_import_results(request: Request, file_name: Optional[str] = None,
                                 contest_key: Optional[str] = None, sport: Optional[str] = None):
    """Body = DK's full results CSV of one finished contest (contest-standings-<id>.csv)."""
    from fp import contests, scorecard_job
    text = await _csv_body(request)
    con = _con()
    try:
        out = contests.import_results(con, text, file_name=file_name, contest_key=contest_key, sport_hint=sport)
        scorecard_job.start("contests")
        return out
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/api/contests")
def contest_summary(sport: str = "nfl,nba", game_type: Optional[str] = None, date_from: Optional[str] = None,
                    date_to: Optional[str] = None, search: Optional[str] = None, has_results: Optional[bool] = None):
    """Profit/loss from the entry history, filtered; sport = comma list or "all". Shape: fp.contests.summary."""
    from fp import contests
    con = _con()
    try:
        sports = None if sport.lower() == "all" else [s.strip() for s in sport.lower().split(",") if s.strip()]
        return contests.summary(con, sports, game_type=game_type, date_from=date_from, date_to=date_to,
                                search=search, has_results=has_results)
    finally:
        con.close()


@app.post("/api/contests/delete")
def contest_delete(body: ContestIds):
    """Leave contests out of the record (undo with restore)."""
    from fp import contests
    con = _con()
    try:
        return {"deleted": contests.delete(con, body.ids)}
    finally:
        con.close()


@app.post("/api/contests/restore")
def contest_restore(body: ContestIds):
    from fp import contests
    con = _con()
    try:
        return {"restored": contests.restore(con, body.ids)}
    finally:
        con.close()


@app.get("/api/contests/{contest_key}")
def contest_detail(contest_key: str):
    """One contest: P/L, field, winning and min-cash scores, the Owner's lineups with ownership; fp.contests.contest."""
    from fp import contests
    con = _con()
    try:
        return contests.contest(con, contest_key)
    except KeyError:
        raise HTTPException(404, "no such contest")
    finally:
        con.close()


@app.put("/api/contests/{contest_key}/payouts")
def contest_save_payouts(contest_key: str, body: ContestPayouts):
    """What each place pays, typed in by the Owner; empty text removes it. 422 with a plain reason."""
    from fp import contests
    con = _con()
    try:
        return {"payouts": contests.save_payouts(con, contest_key, body.text)}
    except ValueError as e:
        raise HTTPException(422, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        con.close()


@app.post("/api/contests/{contest_key}/ev")
def contest_actual_ev(contest_key: str):
    """Work out and save the actual EV of the Owner's entries against the contest's real lineups; shape:
    fp.dfs.contest_ev.work_out. 422 with a plain reason when it can't be. Takes seconds."""
    from fp import contests
    from fp.dfs import contest_ev
    fcon = ncon = None
    try:
        fcon = _con()
        info = contests.ev_contest(fcon, contest_key)
        if info["problem"]:
            raise ValueError(info["problem"])
        if info["sport"] == "nba":
            ncon = nba_db.connect()
        return contest_ev.update(fcon, ncon or fcon, contest_key)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except sqlite3.OperationalError:
        raise HTTPException(503, "The database is busy (a refresh is running). Try again in a minute.")
    finally:
        for c in (fcon, ncon):
            if c is not None:
                c.close()


@app.get("/api/snapshot")
def snapshot(request: Request, sport: str = "nfl"):
    """A consistent copy of this server's database, for the Owner's other computer (ADR 0024).
    Home network and this computer only."""
    from starlette.background import BackgroundTask
    from fastapi.responses import FileResponse
    from fp import snapshot as snap
    if not snap.is_local_client(request.client.host if request.client else None):
        raise HTTPException(403, "database downloads are for the home network only")
    if sport not in snap.SPORT_FILES:
        raise HTTPException(400, "sport must be nfl or nba")
    src = Path(nba_db.DB_PATH if sport == "nba" else db.DB_PATH)
    if not src.exists():
        raise HTTPException(404, f"no {src.name} on this server yet")
    path = snap.make_snapshot(src)
    return FileResponse(path, filename=src.name, media_type="application/octet-stream",
                        background=BackgroundTask(path.unlink))


@app.on_event("startup")
def _auto_refresh():
    """One schedule thread per sport, so a long refresh of one sport never delays the other's (#10).
    The times are in fp.pipeline ("refresh schedule"); FP_REFRESH_MIN=0 turns auto-refresh off."""
    import threading
    import time
    from fp import pipeline, scorecard_job
    from fp.dfs import ownership_job
    if not pipeline.auto_refresh_on():
        return

    def loop(sport):
        ownership_job.start(sport)  # run_week.py refreshed just before serving
        for kind in ("nba",) if sport == "nba" else ("nfl", "contests"):
            scorecard_job.start(kind)
        while True:
            time.sleep(30)
            try:
                _schedule_tick(sport)
            except Exception as e:  # a bad tick (e.g. db busy) must not end the schedule
                print(f"[FAIL] {sport} auto-refresh: {e!r}")

    for sp in pipeline.SPORTS:
        threading.Thread(target=loop, args=(sp,), daemon=True, name=f"auto-refresh-{sp}").start()


# --------------------------------------------------------------------------- static (must be last)
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
