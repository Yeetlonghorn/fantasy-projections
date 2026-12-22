"""ESPN NBA schedule/scores, one ET day per request. CLI: python -m fp.ingest.nba_espn --day 2026-12-10"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

from fp import nba_db
from fp.ingest.sites import ONE_REQUEST
from fp.names import search_name
from fp.nba_teams import norm_team

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
_STATE = {"pre": "scheduled", "in": "in_progress", "post": "final"}
_NAME = {"STATUS_POSTPONED": "postponed", "STATUS_CANCELED": "canceled", "STATUS_SUSPENDED": "suspended"}
_SETTLED = ("final", "postponed", "canceled")
FAR_DAYS_EVERY_H = 20  # schedule days after tomorrow are requested at most once a day


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_tip(s):
    """ESPN dates are '2026-12-11T03:00Z' or '...T03:00:00Z'; None if unparseable."""
    try:
        s = str(s)
        if s.count(":") == 1:
            s = s.replace("Z", ":00Z")
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


class Blocked(RuntimeError):
    """ESPN answered HTTP 403: stop and respect the block (ADR 0006)."""


_BACKOFF = (5, 30)  # seconds before the 1st and 2nd retry


def http_get(url: str, params: Optional[dict] = None):
    """GET with the project's timeout/User-Agent; retries 429/5xx/timeouts twice (5s, 30s); 403 raises Blocked."""
    for attempt in range(len(_BACKOFF) + 1):
        try:
            with ONE_REQUEST["espn"]:
                r = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            code = getattr(r, "status_code", 200)
            if code == 403:
                raise Blocked("HTTP 403 from {} (blocked: stopping, see ADR 0006)".format(url))
            if code != 429 and code < 500:
                r.raise_for_status()
                return r
            err = requests.HTTPError("HTTP {} from {}".format(code, url))  # type: Exception
        except (requests.Timeout, requests.ConnectionError) as e:
            err = e
        if attempt >= len(_BACKOFF):
            raise err
        time.sleep(_BACKOFF[attempt])
    raise RuntimeError("unreachable")  # pragma: no cover


def parse_scoreboard(data: dict) -> list[tuple]:
    out = []
    for ev in data.get("events", []):
        comp = ev["competitions"][0]
        t = {c["homeAway"]: c for c in comp["competitors"]}
        away, home = norm_team(t["away"]["team"]["abbreviation"]), norm_team(t["home"]["team"]["abbreviation"])
        if not away or not home:
            continue
        tip = _parse_tip(ev.get("date"))
        if tip is None:
            continue
        day = tip.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        st = ev["status"]["type"]
        status = _NAME.get(st.get("name")) or _STATE.get(st.get("state"), "scheduled")
        sc = (lambda c: int(c["score"]) if status in ("in_progress", "final", "suspended") and c.get("score") not in (None, "") else None)
        se = ev.get("season") or {}
        out.append(("{}_{}_{}".format(day, away, home), day, tip.strftime("%Y-%m-%dT%H:%M:%SZ"), away, home,
                    str(ev["id"]), status, sc(t["away"]), sc(t["home"]), se.get("year"), se.get("type")))
    return out


def store_games(con, game_day: str, rows: list) -> int:
    """Replace one ET day's games with parse_scoreboard rows (one short transaction)."""
    rows = [x for x in rows if x[1] == game_day]
    with con:
        con.execute("DELETE FROM games WHERE game_day=?", (game_day,))
        con.executemany("INSERT INTO games(game_id, game_day, tip_utc, away_team, home_team, espn_id, status, "
                        "away_score, home_score, season, season_type) VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def fetch_day(con, game_day: str) -> int:
    ymd = game_day.replace("-", "")
    r = http_get(URL, {"dates": ymd})
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / "nba_espn_scoreboard_{}.json".format(ymd)).write_bytes(r.content)
    data = r.json()
    n = store_games(con, game_day, parse_scoreboard(data))
    if isinstance(data.get("events"), list):  # an answer without the list is not a check: ask again next refresh
        with con:
            con.execute("INSERT OR REPLACE INTO schedule_checks(game_day, checked_at) VALUES(?,?)",
                        (game_day, _utcnow().isoformat(timespec="seconds")))
    return n


def fetch_schedule(con, center: str, back: int = 2, ahead: int = 6) -> int:
    """Fetch the days around `center` (the requested game day) plus older unsettled ones. `center` is always
    requested. Of the others, past days are skipped once settled, and days after tomorrow (real ET date) are
    skipped when their last successful check is under FAR_DAYS_EVERY_H hours old."""
    c = date.fromisoformat(center)
    now = _utcnow()
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    fresh = {x[0] for x in con.execute("SELECT game_day, checked_at FROM schedule_checks WHERE game_day > ?", (tomorrow,))
             if now - datetime.fromisoformat(x[1]) < timedelta(hours=FAR_DAYS_EVERY_H)}
    total, first = 0, True
    start = (c - timedelta(days=back)).isoformat()
    marks = ",".join("?" * len(_SETTLED))
    stale = [x[0] for x in con.execute(
        "SELECT DISTINCT game_day FROM games WHERE game_day < ? AND game_day >= ? "
        "AND COALESCE(status,'') NOT IN ({}) ORDER BY game_day".format(marks),
        (start, (c - timedelta(days=30)).isoformat()) + _SETTLED)]
    days = stale + [(c + timedelta(days=i)).isoformat() for i in range(-back, ahead + 1)]
    for day in days:
        if day != center and day in fresh:
            continue
        if day != center and day < today.isoformat():
            sts = [x[0] for x in con.execute("SELECT status FROM games WHERE game_day=?", (day,))]
            if sts and all(s in _SETTLED for s in sts):
                continue
        if not first:
            time.sleep(0.5)
        first = False
        total += fetch_day(con, day)
    return total


# ---- box scores (#5)
_FINAL = "STATUS_FINAL"
_PLAIN = [("points", "pts"), ("rebounds", "reb"), ("assists", "ast"), ("turnovers", "tov"), ("steals", "stl"),
          ("blocks", "blk"), ("offensiveRebounds", "oreb"), ("defensiveRebounds", "dreb"), ("fouls", "pf")]
_PAIRS = [("fieldGoalsMade-fieldGoalsAttempted", "fgm", "fga"),
          ("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "fg3m", "fg3a"),
          ("freeThrowsMade-freeThrowsAttempted", "ftm", "fta")]
STAT_COLS = [c for _, c in _PLAIN] + [c for _, a, b in _PAIRS for c in (a, b)]


def _int(v) -> Optional[int]:
    try:
        return int(str(v).strip().replace("+", ""))
    except ValueError:
        return None


def _stat_line(keys: list, vals: list) -> dict:
    """ESPN stat strings (mapped by `keys`) -> our stat columns; unparseable -> None."""
    line = dict(zip(keys, vals))
    out = {c: _int(line.get(k)) for k, c in _PLAIN}
    for k, made, att in _PAIRS:
        m, _, a = str(line.get(k, "")).partition("-")
        out[made], out[att] = _int(m), _int(a)
    out["plus_minus"] = _int(line.get("plusMinus"))
    return out


def parse_box_score(data: dict, game_id: str) -> Tuple[List[dict], List[dict]]:
    """ESPN summary JSON -> (team_rows, player_rows) for team_box_scores / box_scores. Final games only."""
    comp = data["header"]["competitions"][0]
    if comp["status"]["type"].get("name") != _FINAL:
        raise ValueError("{}: game is not final ({})".format(game_id, comp["status"]["type"].get("name")))
    periods = max(len(c.get("linescores") or []) for c in comp["competitors"])
    if periods < 4:
        raise ValueError("{}: only {} periods".format(game_id, periods))
    teams, players = [], []
    for t in data["boxscore"]["players"]:
        abbr = t["team"]["abbreviation"]
        team = norm_team(abbr)
        if not team:
            raise ValueError("{}: unknown team {!r}".format(game_id, abbr))
        teams.append(team)
    if len(teams) != 2 or teams[0] == teams[1]:
        raise ValueError("{}: expected two teams, got {}".format(game_id, teams))
    team_rows = []
    for i, t in enumerate(data["boxscore"]["players"]):
        st = t["statistics"][0]
        keys = st["keys"]
        for a in st["athletes"]:
            ath = a["athlete"]
            row = {"game_id": game_id, "espn_player_id": str(ath["id"]), "name": ath.get("displayName") or "",
                   "team": teams[i], "espn_position": (ath.get("position") or {}).get("abbreviation"),
                   "starter": 1 if a.get("starter") else 0}
            vals = a.get("stats") or []
            line = _stat_line(keys, vals) if vals else {}
            try:
                mins = float(dict(zip(keys, vals)).get("minutes") or 0)
            except ValueError:
                mins = 0.0
            if vals and mins > 0:
                row.update(played=1, minutes=mins, **line)
            else:  # did not play (or listed with no minutes): minutes and stats stay NULL
                row.update(played=0, minutes=None, **{c: None for c in STAT_COLS + ["plus_minus"]})
            players.append(row)
        tot = _stat_line(keys, st["totals"])
        tot.pop("plus_minus")
        team_rows.append(dict(game_id=game_id, team=teams[i], opp=teams[1 - i], periods=periods,
                              minutes=240 + 25 * (periods - 4), **tot))
    return team_rows, players


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_BOX_COLS = ["game_id", "espn_player_id", "name", "team", "espn_position", "starter", "played", "minutes",
             "pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "fgm", "fga", "fg3a", "ftm", "fta", "oreb", "dreb",
             "pf", "plus_minus"]
_TEAM_COLS = ["game_id", "team", "opp", "periods", "minutes", "pts", "reb", "ast", "fg3m", "stl", "blk", "tov",
              "fgm", "fga", "fg3a", "ftm", "fta", "oreb", "dreb", "pf"]


def store_box_score(con, team_rows: List[dict], player_rows: List[dict]) -> int:
    """Replace one game's box score rows (idempotent), then match the players. Returns player rows stored."""
    game_id = team_rows[0]["game_id"]
    now = _now()
    with con:
        con.execute("DELETE FROM box_scores WHERE game_id=?", (game_id,))
        con.execute("DELETE FROM team_box_scores WHERE game_id=?", (game_id,))
        con.executemany("INSERT INTO box_scores({}) VALUES({})".format(",".join(_BOX_COLS), ",".join("?" * len(_BOX_COLS))),
                        [tuple(r[c] for c in _BOX_COLS) for r in player_rows])
        con.executemany("INSERT INTO team_box_scores({}, fetched_at) VALUES({}, ?)".format(
            ",".join(_TEAM_COLS), ",".join("?" * len(_TEAM_COLS))), [tuple(r[c] for c in _TEAM_COLS) + (now,) for r in team_rows])
    match_espn_players(con, game_id)
    return len(player_rows)


def match_espn_players(con, game_id: Optional[str] = None) -> int:
    """Fill box_scores.player_id for unmatched rows (optionally one game). Returns rows matched.

    Order: (a) alias source 'espn' by ESPN player id; (b) the one players row with the same search_name and
    team; (c) the one players row with that search_name; else left NULL. (b)/(c) save the alias.
    Never uses players.espn_id (Sleeper leaves it empty for the NBA).
    """
    where = "player_id IS NULL" + (" AND game_id=?" if game_id else "")
    args = (game_id,) if game_id else ()
    before = con.execute("SELECT COUNT(*) FROM box_scores WHERE " + where, args).fetchone()[0]
    if not before:
        return 0
    by_name = {}  # type: Dict[str, List[Tuple[str, Optional[str]]]]
    for pid, sn, team in con.execute("SELECT player_id, search_name, team FROM players"):
        by_name.setdefault(sn, []).append((pid, team))
    aliases = {k: v for k, v in con.execute("SELECT source_key, player_id FROM player_aliases WHERE source='espn'")}
    new = []
    seen = set()
    for eid, name, team in con.execute(
            "SELECT espn_player_id, name, team FROM box_scores WHERE " + where + " ORDER BY game_id DESC", args).fetchall():
        if eid in aliases or eid in seen:
            continue
        seen.add(eid)
        cands = by_name.get(search_name(name), [])
        same_team = [p for p, t in cands if t == team]
        pick = same_team[0] if len(same_team) == 1 else (cands[0][0] if len(cands) == 1 else None)
        if pick:
            new.append(("espn", eid, pick))
            aliases[eid] = pick
    with con:
        con.executemany("INSERT OR IGNORE INTO player_aliases(source, source_key, player_id) VALUES(?,?,?)", new)
        con.execute("UPDATE box_scores SET player_id=(SELECT player_id FROM player_aliases "
                    "WHERE source='espn' AND source_key=box_scores.espn_player_id) WHERE " + where +
                    " AND EXISTS (SELECT 1 FROM player_aliases WHERE source='espn' AND source_key=box_scores.espn_player_id)", args)
    return before - con.execute("SELECT COUNT(*) FROM box_scores WHERE " + where, args).fetchone()[0]


def box_cache_path(espn_id: str) -> Path:
    return RAW / "nba_espn_box" / "{}.json.gz".format(espn_id)


def fetch_box_score(con, game_id: str, espn_id: str, cache_only: bool = False) -> int:
    """Store one game's box score from the gz cache, else from ESPN. Returns player rows.

    The cache is written only after the response parses as a final game; an unreadable cache file is
    deleted and refetched once (not with cache_only, which raises instead).
    """
    cache = box_cache_path(espn_id)
    if cache.exists():
        try:
            parsed = parse_box_score(json.loads(gzip.decompress(cache.read_bytes())), game_id)
            return store_box_score(con, parsed[0], parsed[1])
        except Exception:
            if cache_only:
                raise
            cache.unlink()
    elif cache_only:
        return 0
    raw = http_get(SUMMARY_URL, {"event": espn_id}).content
    team_rows, player_rows = parse_box_score(json.loads(raw), game_id)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(cache.name + ".part")
    tmp.write_bytes(gzip.compress(raw))
    os.replace(str(tmp), str(cache))
    return store_box_score(con, team_rows, player_rows)


def fetch_box_scores(con, since: str, pace: float = 0.5) -> int:
    """Box scores for final, counted games from `since` that are not stored yet. Returns games stored.

    Days with games of unknown season type are refetched first (scoreboard) so the type gets filled.
    A failing game is printed and skipped; RuntimeError only if every attempted game failed.
    """
    state = {"net": False}

    def wait():  # pace between network requests only
        if state["net"] and pace:
            time.sleep(pace)
        state["net"] = True

    for (day,) in con.execute("SELECT DISTINCT game_day FROM games WHERE game_day >= ? AND season_type IS NULL "
                              "ORDER BY game_day", (since,)).fetchall():
        wait()
        fetch_day(con, day)
    marks = ",".join("?" * len(nba_db.COUNTED_SEASON_TYPES))
    games = con.execute(
        "SELECT game_id, espn_id FROM games g WHERE game_day >= ? AND status='final' AND espn_id IS NOT NULL "
        "AND season_type IN ({}) "
        "AND NOT EXISTS (SELECT 1 FROM team_box_scores t WHERE t.game_id=g.game_id) ORDER BY game_day, game_id".format(marks),
        (since,) + tuple(nba_db.COUNTED_SEASON_TYPES)).fetchall()
    done, errors = 0, []
    for g in games:
        if not box_cache_path(g["espn_id"]).exists():
            wait()
        try:
            fetch_box_score(con, g["game_id"], g["espn_id"])
            done += 1
        except Blocked:
            raise
        except Exception as e:  # one bad game must not stop the rest
            errors.append("{}: {}".format(g["game_id"], e))
            print("box score failed: {}".format(errors[-1]))
    if errors and not done:
        raise RuntimeError("all {} box score(s) failed: {}".format(len(errors), "; ".join(errors)))
    return done


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=datetime.now(ZoneInfo("America/New_York")).date().isoformat())
    a = ap.parse_args()
    print("games:", fetch_schedule(nba_db.connect(), a.day))
