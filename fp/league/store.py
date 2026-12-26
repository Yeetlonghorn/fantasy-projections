"""The Owner's leagues in the database: syncing them, who is on which team, and the lineups for the week.

A sync reads one league from ESPN and replaces what is stored for it; a failed one keeps the last good rosters and only
notes the error. After a good one, both lineups (ESPN's and the optimal one) are saved for every kickoff still to come,
so the row of a kickoff that has passed is how things stood at the last good sync before it.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from fp import db, ids, injuries
from fp.league import espn, lineup, matchup, points, rules
from fp.league.espn import LeagueError
from fp.model.project import OUT_PLAYER_STATUS
from fp.model.usage import OUT_STATUSES
from fp.names import search_name

NO_GAME = ("postponed", "canceled")
# the fantasy positions each lineup slot takes, of those we project
SLOT_POSITIONS = {0: ("QB",), 2: ("RB",), 3: ("RB", "WR"), 4: ("WR",), 5: ("WR", "TE"), 6: ("TE",), 7: rules.OFFENSE,
                  10: ("LB",), 12: ("DB",), 13: ("DB",), 14: ("DB",), 15: ("LB", "DB"), 16: ("DST",), 17: ("K",),
                  23: ("RB", "WR", "TE")}
_write = threading.Lock()       # one league is stored at a time (a scheduled refresh and the button can overlap)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def _utc(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


# --------------------------------------------------------------------------- matching
def _group(position: Optional[str]) -> Optional[str]:
    if position in rules.OFFENSE or position == "FB":
        return "offense"
    if position in ("LB", "DB", "DL"):
        return "defender"
    return {"DEF": "DST", "DST": "DST", "K": "K"}.get(position or "")


def _last_name(name: str) -> str:
    """The last name: 'Michael Pittman Jr.' -> 'Pittman'."""
    words = [w for w in name.replace("-", " ").split() if search_name(w)]
    return words[-1] if words else ""


def match(con: sqlite3.Connection, players: List[Dict[str, Any]]) -> None:
    """Set player_id on each ESPN player: by ESPN id, then name and team (fp.ids). None when unsure: a man of another
    kind of position with the same name, or somebody already matched, is not taken."""
    ours = {r["player_id"]: r for r in con.execute("SELECT player_id, full_name, position, espn_id FROM players")}
    by_id: Dict[str, List[Any]] = {}
    for r in ours.values():
        if r["espn_id"]:
            by_id.setdefault(r["espn_id"], []).append(r)

    def sure(p: Dict[str, Any]) -> bool:
        """Sleeper has this ESPN id on a player who shares a name with him (a few of its ids are on the wrong man)."""
        rows = by_id.get(str(p["espn_id"]), [])

        def words(name: str) -> set:
            return {search_name(w) for w in (name.split()[:1] + [_last_name(name)])}
        return len(rows) == 1 and bool(words(p["name"]) & words(rows[0]["full_name"]))
    used = set()
    for by_espn_id, p in sorted(((sure(p), p) for p in players), key=lambda x: not x[0]):
        pid = None
        if by_espn_id:
            pid = by_id[str(p["espn_id"])][0]["player_id"]
        elif _group(p["position"]):
            pid = ids.resolve(con, "espn", p["name"], p["nfl_team"], p["position"])
        if pid in used or pid and _group(ours[pid]["position"]) != _group(p["position"]):
            pid = None
        p["player_id"] = pid
        if pid:
            used.add(pid)


# --------------------------------------------------------------------------- sync
def _save(con: sqlite3.Connection, league_id: str, league: Dict[str, Any], at: datetime, new: bool) -> None:
    match(con, league["players"])
    with _write, con:
        old = con.execute("SELECT my_team_id, synced_at, season, week FROM leagues WHERE league_id=?", (league_id,)).fetchone()
        if old is None and not new:
            return      # removed while it was being read
        if old is not None and old["synced_at"] > _iso(at):
            return      # a refresh reads ESPN minutes before it stores; the button was pressed in between
        teams = {t["team_id"] for t in league["teams"]}
        mine = league["my_team_id"]
        if mine is None and old is not None and old["my_team_id"] in teams:
            mine = old["my_team_id"]        # a public league read without a sign-in: the team the Owner picked
        # ESPN's points count only when his game was already over: before that they still move
        final = {t for g in con.execute("SELECT away_team, home_team FROM games WHERE season=? AND week=? AND status='final'",
                                        (league["season"], league["week"])) for t in g}
        team_of = {r[0]: r[1] for r in con.execute("SELECT player_id, team FROM players")}
        # when his points were first there; stored before that was kept: at the latest at the sync that stored them
        since = {} if old is None or (old["season"], old["week"]) != (league["season"], league["week"]) else {
            r["espn_id"]: r["points_at"] or old["synced_at"] for r in con.execute(
                "SELECT espn_id, points_at FROM league_players WHERE league_id=? AND points IS NOT NULL", (league_id,))}

        def ended(p: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
            team = team_of.get(p["player_id"]) if p["player_id"] else p["nfl_team"]
            if team not in final or p["points"] is None:
                return None, None
            return p["points"], since.get(p["espn_id"], _iso(at))
        for t in ("leagues", "league_teams", "league_players"):
            con.execute(f"DELETE FROM {t} WHERE league_id=?", (league_id,))
        con.execute("""INSERT INTO leagues (league_id, season, week, name, my_team_id, slots, scoring, synced_at, matchups)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (league_id, league["season"], league["week"], league["name"], mine, json.dumps(league["slots"]),
                     json.dumps(league["scoring"]), _iso(at), json.dumps(league["matchups"])))
        con.executemany("INSERT INTO league_teams (league_id, team_id, name) VALUES (?,?,?)",
                        [(league_id, t["team_id"], t["name"]) for t in league["teams"]])
        con.executemany("""INSERT OR REPLACE INTO league_players
                           (league_id, espn_id, team_id, player_id, name, position, nfl_team, slot, eligible, locked,
                            points, points_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        [(league_id, p["espn_id"], p["team_id"], p["player_id"], p["name"], p["position"], p["nfl_team"],
                          p["slot"], json.dumps(p["eligible"]), int(p["locked"]), *ended(p))
                         for p in league["players"]])


def _read(league_id: str, season: int, sign_in: Optional[espn.SignIn]) -> Dict[str, Any]:
    return espn.parse(espn.download(league_id, season, sign_in), sign_in.swid if sign_in else None)


def connect_league(con: sqlite3.Connection, league_id: str, season: int, sign_in: Optional[espn.SignIn],
                   now: Optional[datetime] = None) -> None:
    """Read a league for the first time (or again with a new sign-in). Raises LeagueError; nothing is stored then."""
    league = _read(league_id, season, sign_in)
    at = now or datetime.now(timezone.utc)
    _save(con, league_id, league, at, new=True)
    save_lineups(con, league_id, at)


def league_ids(con: sqlite3.Connection, season: Optional[int] = None) -> List[str]:
    """season: only those a refresh of that season may sync. An old season never replaces this year's rosters."""
    return [r[0] for r in con.execute("SELECT league_id FROM leagues WHERE ? IS NULL OR season<=? "
                                      "ORDER BY name COLLATE NOCASE, league_id", (season, season))]


def download_all(league_numbers: List[str], season: int) -> Dict[str, Tuple[Optional[dict], Optional[str]]]:
    """league_id -> (the parsed league, None) or (None, what went wrong). Network only."""
    out: Dict[str, Tuple[Optional[dict], Optional[str]]] = {}
    try:
        sign_in = espn.saved_sign_in()
    except LeagueError as e:
        return {i: (None, str(e)) for i in league_numbers}
    for i in league_numbers:
        try:
            out[i] = (_read(i, season, sign_in), None)
        except LeagueError as e:
            out[i] = (None, str(e))
        except Exception as e:  # noqa: BLE001 - one league must not stop the others; the text could hold anything
            out[i] = (None, f"unexpected problem ({type(e).__name__})")
    return out


def save_all(con: sqlite3.Connection, got: Dict[str, Tuple[Optional[dict], Optional[str]]], at: datetime,
             now: Optional[datetime] = None) -> str:
    """Store what download_all returned. at = when it was downloaded. Returns a line for the log."""
    failed = []
    for league_id, (league, error) in got.items():
        if league is not None:
            try:
                _save(con, league_id, league, at, new=False)
                save_lineups(con, league_id, now)
            except Exception as e:  # noqa: BLE001 - said on the page, and the other leagues still get theirs
                error = f"it was read but could not be stored ({type(e).__name__})."
        if error:
            failed.append(f"{league_id}: {error}")
            with _write, con:
                con.execute("UPDATE leagues SET last_error=? WHERE league_id=? AND synced_at<=?",
                            (error, league_id, _iso(at)))
    return f"{len(got) - len(failed)} of {len(got)} leagues" + ("; " + "; ".join(failed) if failed else "")


def sync(con: sqlite3.Connection, league_id: str, season: int) -> None:
    got = download_all([league_id], season)
    save_all(con, got, datetime.now(timezone.utc))


def remove(con: sqlite3.Connection, league_id: str) -> None:
    """Forget a league. Its saved lineups stay, for scoring."""
    with _write, con:
        for t in ("leagues", "league_teams", "league_players"):
            con.execute(f"DELETE FROM {t} WHERE league_id=?", (league_id,))


def set_my_team(con: sqlite3.Connection, league_id: str, team_id: int) -> None:
    if con.execute("SELECT 1 FROM league_teams WHERE league_id=? AND team_id=?", (league_id, team_id)).fetchone() is None:
        raise LeagueError("That team is not in this league.")
    with _write, con:
        con.execute("UPDATE leagues SET my_team_id=? WHERE league_id=?", (team_id, league_id))
    save_lineups(con, league_id)


# --------------------------------------------------------------------------- reading
def get(con: sqlite3.Connection, league_id: str) -> Optional[Dict[str, Any]]:
    r = con.execute("SELECT * FROM leagues WHERE league_id=?", (league_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["slots"] = {int(k): v for k, v in json.loads(d["slots"]).items()}
    d["scoring"] = json.loads(d["scoring"])
    d["matchups"] = json.loads(d["matchups"]) if d["matchups"] else None
    return d


def positions(league: Dict[str, Any]) -> Tuple[str, ...]:
    """The positions this league starts, of those we project."""
    have = {p for s, n in league["slots"].items() if n for p in SLOT_POSITIONS.get(s, ())}
    return tuple(p for p in rules.POSITIONS if p in have)


def league_rules(league: Dict[str, Any]) -> rules.LeagueRules:
    return rules.parse(league["scoring"], positions(league))


def summary(con: sqlite3.Connection, league: Dict[str, Any]) -> Dict[str, Any]:
    """What the page needs to know about a league whatever the week."""
    return {"league_id": league["league_id"], "name": league["name"], "season": league["season"], "week": league["week"],
            "my_team_id": league["my_team_id"], "synced_at": league["synced_at"], "last_error": league["last_error"],
            "positions": list(positions(league)),
            "teams": [dict(r) for r in con.execute("SELECT team_id, name FROM league_teams WHERE league_id=? "
                                                   "ORDER BY name COLLATE NOCASE", (league["league_id"],))]}


def owners(con: sqlite3.Connection, league: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """player_id -> {status: 'mine' | 'taken' | 'waivers', team}. Anyone not in it is a free agent."""
    out = {}
    for r in con.execute("""SELECT p.player_id, p.team_id, t.name FROM league_players p LEFT JOIN league_teams t
                            ON t.league_id=p.league_id AND t.team_id=p.team_id
                            WHERE p.league_id=? AND p.player_id IS NOT NULL""", (league["league_id"],)):
        status = "waivers" if r["team_id"] is None else "mine" if r["team_id"] == league["my_team_id"] else "taken"
        out[r["player_id"]] = {"status": status, "team": r["name"]}
    return out


def unmatched(con: sqlite3.Connection, league: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Players on a fantasy team, at a position we project, whom we could not find in our own list."""
    return [dict(r) for r in con.execute(
        """SELECT p.name, p.position, p.nfl_team, t.name AS team FROM league_players p
           JOIN league_teams t ON t.league_id=p.league_id AND t.team_id=p.team_id
           WHERE p.league_id=? AND p.player_id IS NULL AND p.position IN ('QB','RB','WR','TE','K','DST','LB','DB')
           ORDER BY t.name, p.name""", (league["league_id"],))]


# --------------------------------------------------------------------------- the week's lineups
def _is_out(status: Optional[str], roster_status: Optional[str]) -> bool:
    return (status or "").strip().lower() in OUT_STATUSES or (roster_status or "").strip().lower() in OUT_PLAYER_STATUS


def roster(con: sqlite3.Connection, league: Dict[str, Any], run_id: Optional[int], now: datetime,
           team_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """A fantasy team's players (not given: the Owner's) with what decides the lineup: points (None = no projection), why
    they are 0 or missing, whether their game has started; final = ESPN's points once his game was over at the sync, final_at = the first sync that had them; game =
    {opp, home, score}, None = no game, score = [his team's, the opponent's] once it is over."""
    season, week = league["season"], league["week"]
    proj = points.league_points(con, run_id, league_rules(league)) if run_id is not None else {}
    kickoff, game, any_games = {}, {}, False
    for g in con.execute("SELECT away_team, home_team, kickoff_utc, status, away_score, home_score FROM games"
                         " WHERE season=? AND week=?", (season, week)):
        any_games = True
        if (g["status"] or "") not in NO_GAME:
            kickoff[g["away_team"]] = kickoff[g["home_team"]] = _utc(g["kickoff_utc"])
            for us, them in (("home", "away"), ("away", "home")):
                score = [g[us + "_score"], g[them + "_score"]]
                game[g[us + "_team"]] = {"opp": g[them + "_team"], "home": us == "home",
                                         "score": score if g["status"] == "final" and None not in score else None}
    injury = injuries.week_statuses(con, season, week)
    no_props = {r[0] for r in con.execute("SELECT player_id FROM fp_projections WHERE run_id=? AND scoring='ppr'"
                                          " AND no_props=1", (run_id,))}
    out = []
    for r in con.execute("""SELECT l.*, p.full_name, p.team AS our_team, p.status AS roster_status FROM league_players l
                            LEFT JOIN players p ON p.player_id=l.player_id WHERE l.league_id=? AND l.team_id=?
                            ORDER BY l.name""", (league["league_id"], league["my_team_id"] if team_id is None else team_id)):
        pid = r["player_id"]
        team = r["our_team"] if pid else r["nfl_team"]
        tag = (injury.get(pid) or {}).get("status")
        ko = kickoff.get(team)
        started = bool(r["locked"]) or bool(ko and ko <= now)
        pts, why = (proj[pid]["mean"], None) if pid in proj else (None, "no_projection")
        if pid and any_games and team not in kickoff:
            pts, why = 0.0, "bye"
        elif pid and (not started or pts is None) and _is_out(tag, r["roster_status"]):
            # once his game started his number stays the one from before kickoff, whatever happens to him in it
            pts, why = 0.0, "out"
        elif pid in proj and pid in no_props:      # ADR 0047
            why = "no_props"
        out.append({"key": r["espn_id"], "player_id": pid, "name": r["full_name"] or r["name"],
                    "position": r["position"], "team": team, "slot": r["slot"], "eligible": json.loads(r["eligible"]),
                    "points": pts, "why": why, "plays": why is None, "started": started, "final": r["points"],
                    "final_at": (r["points_at"] or league["synced_at"]) if r["points"] is not None else None,
                    "injury": tag or (r["roster_status"] if why == "out" else None),
                    "kickoff_utc": _iso(ko) if ko else None, "game": game.get(team)})
    return out


def week_lineups(con: sqlite3.Connection, league: Dict[str, Any], run_id: Optional[int],
                 now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Both lineups for the week the rosters are for. None when the Owner's team is not known or has no players,
    or the run has no league points (then every total would be a made-up 0)."""
    if league["my_team_id"] is None or not points.has_games(con, run_id):
        return None
    players = roster(con, league, run_id, now or datetime.now(timezone.utc))
    if not players:
        return None
    best = lineup.optimize(players, league["slots"])
    current = {p["key"]: p["slot"] for p in players}
    for p in players:
        p["optimal_slot"] = best.get(p["key"], p["slot"])
    totals = [lineup.total(players, s) for s in (current, best)]
    order = lineup.slot_order(league["slots"])
    order += sorted({p["slot"] for p in players} - set(order) - set(lineup.NOT_STARTING))

    def rows() -> List[Dict[str, Any]]:
        """One line per lineup place: who ESPN has there and who the optimal lineup has. A player in both keeps one line."""
        out_rows = []
        for s in order:
            a = [p["key"] for p in players if p["slot"] == s]
            b = [p["key"] for p in players if p["optimal_slot"] == s]
            stay = [k for k in a if k in b]
            a, b = stay + [k for k in a if k not in stay], stay + [k for k in b if k not in stay]
            for i in range(max(len(a), len(b), league["slots"].get(s, 0))):
                out_rows.append({"slot": lineup.SLOT_NAMES.get(s, f"slot {s}"), "current": a[i] if i < len(a) else None,
                                 "optimal": b[i] if i < len(b) else None})
        return out_rows

    def starts(p: Dict[str, Any], k: str) -> bool:
        return p[k] not in lineup.NOT_STARTING
    return {"players": players, "rows": rows(), "current_points": totals[0], "optimal_points": totals[1],
            "gain": totals[1] - totals[0],
            "start": [p["key"] for p in players if starts(p, "optimal_slot") and not starts(p, "slot")],
            "sit": [p["key"] for p in players if starts(p, "slot") and not starts(p, "optimal_slot")]}


def week_matchup(con: sqlite3.Connection, league: Dict[str, Any], run_id: Optional[int], mine: Optional[Dict[str, Any]],
                 now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The Owner's chance to win this week's matchup, both teams as set on ESPN at the last sync. mine: week_lineups.
    {why: 'no_matchup' (not in what was synced) | 'no_opponent'} when there is none, None without lineups, else
    {opponent {team_id, name}, week, through (the matchup's last week; later than week = the chance is to be ahead after
    this week), win, win_optimal (with the optimal lineup; None = the same lineup), over (every starter has played),
    mine / theirs {total, before (points brought into the week), scored, left}, players (the opponent's), rows}.
    A finished player counts his ESPN points; one whose game is on, his projection from before kickoff; one without a
    projection, 0."""
    if mine is None or run_id is None:
        return None
    me, got = league["my_team_id"], league["matchups"] or {}
    pair = next((p for p in got.get("pairs", []) if me in (p["home"], p["away"])), None)
    if pair is None:
        return {"why": "no_matchup"}
    if pair["away"] is None:
        return {"why": "no_opponent"}
    my_side, their_side = ("home", "away") if pair["home"] == me else ("away", "home")
    foe = pair[their_side]
    theirs = roster(con, league, run_id, now or datetime.now(timezone.utc), foe)
    both = mine["players"] + theirs

    def to_play(p: Dict[str, Any]) -> bool:
        return p["final"] is None and p["why"] is None
    sims = matchup.draws(con, run_id, league_rules(league),
                         {p["player_id"] for p in both if to_play(p) and p["slot"] != lineup.IR})

    def starters(players: List[Dict[str, Any]], slot: str) -> List[Dict[str, Any]]:
        return [p for p in players if p[slot] not in lineup.NOT_STARTING]

    def scores(starting: List[Dict[str, Any]], before: float) -> np.ndarray:
        out = np.full(matchup.N_SIMS, float(before))
        for p in starting:
            out += p["final"] if p["final"] is not None else sims.get(p["player_id"], 0.0) if to_play(p) else 0.0
        return out

    def side(starting: List[Dict[str, Any]], before: float) -> Dict[str, Any]:
        scored = sum(p["final"] for p in starting if p["final"] is not None)
        left = [p for p in starting if to_play(p)]
        return {"total": before + scored + sum(p["points"] for p in left), "before": before, "scored": scored,
                "left": len(left)}
    a, b = starters(mine["players"], "slot"), starters(theirs, "slot")
    best = starters(mine["players"], "optimal_slot")
    before, foe_before = pair[my_side + "_points"], pair[their_side + "_points"]
    foe_scores = scores(b, foe_before)
    order = lineup.slot_order(league["slots"])
    order += sorted({p["slot"] for p in a + b} - set(order))
    rows = []
    for s in order:
        x, y = [p["key"] for p in a if p["slot"] == s], [p["key"] for p in b if p["slot"] == s]
        for i in range(max(len(x), len(y), league["slots"].get(s, 0))):
            rows.append({"slot": lineup.SLOT_NAMES.get(s, f"slot {s}"), "mine": x[i] if i < len(x) else None,
                         "theirs": y[i] if i < len(y) else None})
    name = con.execute("SELECT name FROM league_teams WHERE league_id=? AND team_id=?", (league["league_id"], foe)).fetchone()
    return {"why": None, "opponent": {"team_id": foe, "name": name[0] if name else f"Team {foe}"},
            "week": league["week"], "through": max(got["weeks"]),
            "win": matchup.win_chance(scores(a, before), foe_scores),
            "win_optimal": matchup.win_chance(scores(best, before), foe_scores)
            if {p["key"] for p in best} != {p["key"] for p in a} else None,
            "over": not any(to_play(p) for p in a + b),
            "mine": side(a, before), "theirs": side(b, foe_before), "players": theirs, "rows": rows}


def save_lineups(con: sqlite3.Connection, league_id: str, now: Optional[datetime] = None) -> int:
    """Save both lineups for every kickoff of the week still to come; a passed kickoff's row is never touched."""
    now = now or datetime.now(timezone.utc)
    league = get(con, league_id)
    if league is None:
        return 0
    run_id = db.latest_run_id(con, league["season"], league["week"])
    got = week_lineups(con, league, run_id, now) if run_id is not None else None
    if not got:
        return 0
    coming = {_iso(t) for r in con.execute(
        "SELECT kickoff_utc, status FROM games WHERE season=? AND week=?", (league["season"], league["week"]))
        if (r["status"] or "") not in NO_GAME for t in [_utc(r["kickoff_utc"])] if t and t > now}
    body = json.dumps([{"espn_id": p["key"], "player_id": p["player_id"], "name": p["name"], "slot": p["slot"],
                        "optimal_slot": p["optimal_slot"], "points": p["points"], "why": p["why"], "started": p["started"]}
                       for p in got["players"]])
    versus = json.dumps(week_matchup(con, league, run_id, got, now))
    with _write, con:
        con.executemany(
            """INSERT OR REPLACE INTO league_lineups
               (league_id, season, week, kickoff_utc, saved_at, run_id, current_points, optimal_points, players, matchup)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [(league_id, league["season"], league["week"], ko, _iso(now), run_id, got["current_points"],
              got["optimal_points"], body, versus) for ko in sorted(coming)])
    return len(coming)
