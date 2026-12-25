"""Projected ownership for saved DraftKings slates, one set of numbers per contest type (ADR 0030, 0035; the types are
fp.dfs.settings.CONTESTS): run the field simulation on a slate, save every prediction with its time, and keep updating
it after lock. Shown on the optimizer pages (view).

python -m fp.dfs.ownership nba            update every slate of that sport that needs it now
python -m fp.dfs.ownership nba 123456     update that one slate (draft group), whatever day it locks
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set
from zoneinfo import ZoneInfo

from fp.dfs import field
from fp.dfs.settings import CONTESTS, DOUBLE_UP, SMALL_GAMES, field_settings, is_guess, steepness

ET = ZoneInfo("America/New_York")
N_LINEUPS = 500
START = {"nfl": "kickoff_utc", "nba": "tip_utc"}


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def group_of(games: int) -> str:
    return "small" if games <= SMALL_GAMES else "big"


def settings_for(sport: str, games: int, contest: str = DOUBLE_UP) -> dict:
    return field_settings(contest, sport, group_of(games))


# --------------------------------------------------------------------------- slates and runs
def slate(con, sport: str, gid: int) -> Optional[dict]:
    """{sport, gid, lock, starts, games, key}; None when it has no start times. key = what projection runs of this
    slate are filed under: NBA game day, NFL (season, week)."""
    col = START[sport]
    rows = con.execute(f"SELECT game_id, {col} AS t FROM dk_salaries WHERE draft_group_id=? AND {col} IS NOT NULL"
                       " GROUP BY game_id, t", (gid,)).fetchall()
    starts = sorted({utc(r["t"]) for r in rows})
    if not starts:
        return None
    if sport == "nba":
        key = con.execute("SELECT game_day FROM dk_slates WHERE draft_group_id=?", (gid,)).fetchone()
        key = (key[0],) if key else (starts[0].astimezone(ET).date().isoformat(),)
    else:
        s, w = next(r["game_id"] for r in rows if r["game_id"]).split("_")[:2]
        key = (int(s), int(w))
    return {"sport": sport, "gid": gid, "lock": starts[0], "starts": starts,
            "games": len({r["game_id"] for r in rows}), "key": key}


def run_at(con, sl: dict, when: datetime) -> Optional[int]:
    """The last projection run of the slate's week / game day saved at or before a time."""
    where = "game_day=?" if sl["sport"] == "nba" else "season=? AND week=?"
    best = None
    for rid, created in con.execute(f"SELECT run_id, created_at FROM projection_runs WHERE {where} ORDER BY run_id",
                                    sl["key"]):
        if utc(created) <= when:
            best = rid
    return best


def load_players(con, sport: str, gid: int, run_id: int) -> List[dict]:
    """Every salary row of the slate as the simulation wants it. A player without a projection has proj None; an NBA
    player who is OUT has out True."""
    extra = "p.status, p.minutes_source" if sport == "nba" else "NULL AS status, NULL AS minutes_source"
    rows = con.execute(
        f"""SELECT s.dk_player_id, s.name, s.team, s.position, s.roster_positions, s.salary, s.game_id,
                   s.{START[sport]} AS start, p.mean AS proj, p.sd, p.market_share, {extra}
            FROM dk_salaries s LEFT JOIN fp_projections p
              ON p.player_id=s.player_id AND p.run_id=? AND p.scoring='dk'
            WHERE s.draft_group_id=? ORDER BY s.dk_player_id""", (run_id, gid)).fetchall()
    out = []
    for r in rows:
        d = {k: r[k] for k in ("dk_player_id", "name", "team", "position", "roster_positions", "salary", "game_id",
                               "start", "proj", "sd", "market_share")}
        d["out"] = r["status"] == "OUT" or r["minutes_source"] == "out"
        out.append(d)
    return out


def has_projection(p: dict) -> bool:
    return bool(p["proj"] and p["proj"] > 0 and not p["out"])


def started_ids(players: List[dict], now: datetime) -> Set[int]:
    return {p["dk_player_id"] for p in players if p["start"] and utc(p["start"]) <= now}


def predict(sl: dict, players: List[dict], now: datetime, settings: dict, steepness: float, n: int = N_LINEUPS,
            prev: Optional[dict] = None) -> Optional[dict]:
    """One update: {'own', 'base' ({dk_player_id: percent}), 'lineups'}. prev = the update before it; needed once the
    slate has locked (None then = we were too late to simulate this field). A player whose game has started keeps his
    number, simulated and baseline alike."""
    started = started_ids(players, now)
    if started and prev is None:
        return None
    lineups = field.simulate(sl["sport"], players, settings, n, seed=sl["gid"],
                             lineups=prev["lineups"] if started and prev else None, started=started)
    if not lineups:
        return None
    sim = field.ownership(lineups)
    own = {p["dk_player_id"]: sim.get(p["dk_player_id"], 0.0) for p in players if has_projection(p)}
    kept_base = {}
    if started and prev:
        own = {d: v for d, v in own.items() if d not in started}
        own.update({d: v for d, v in prev["own"].items() if d in started})
        kept_base = {d: prev["base"].get(d, 0.0) for d in started}
    base = field.baseline(sl["sport"], players, steepness, kept_base)
    if started and prev:
        base = {d: v for d, v in base.items() if d not in started or d in prev["base"]}   # no number stays no number
    return {"own": own, "base": base, "lineups": lineups}


# --------------------------------------------------------------------------- saved predictions
def _by_id(s: str) -> Dict[int, float]:
    return {int(k): v for k, v in json.loads(s).items()}


def latest(con, gid: int, contest: str = DOUBLE_UP) -> Optional[dict]:
    """The slate's newest saved update for a contest type with its lineups, as predict() returns it."""
    r = con.execute("SELECT o.own, o.base, l.lineups FROM ownership_lineups l JOIN ownership_runs o"
                    " ON o.own_id=l.own_id WHERE l.draft_group_id=? AND l.contest=?", (gid, contest)).fetchone()
    if not r:
        return None
    return {"own": _by_id(r["own"]), "base": _by_id(r["base"]), "lineups": json.loads(r["lineups"])}


def save(con, sl: dict, run_id: int, now: datetime, settings: dict, steep: float, got: dict,
         contest: str = DOUBLE_UP) -> int:
    r1 = lambda d: json.dumps({str(k): round(v, 1) for k, v in d.items()}, separators=(",", ":"))
    with con:
        cur = con.execute(
            "INSERT INTO ownership_runs (draft_group_id, contest, run_id, created_at, lock_utc, n_lineups, settings, own,"
            " base) VALUES (?,?,?,?,?,?,?,?,?)",
            (sl["gid"], contest, run_id, _iso(now), _iso(sl["lock"]), len(got["lineups"]),
             json.dumps(dict(settings, steepness=steep)), r1(got["own"]), r1(got["base"])))
        for table in ["ownership_lineups"] + ["ownership_lock_lineups"] * (now < sl["lock"]):
            con.execute(f"INSERT OR REPLACE INTO {table} (draft_group_id, contest, own_id, lineups) VALUES (?,?,?,?)",
                        (sl["gid"], contest, cur.lastrowid, json.dumps(got["lineups"], separators=(",", ":"))))
    return cur.lastrowid


def update_slate(con, sport: str, gid: int, now: Optional[datetime] = None, n: int = N_LINEUPS,
                 contest: str = DOUBLE_UP) -> Optional[int]:
    """Simulate the slate's field for a contest type from the newest projections and save the result. None = nothing to do: no projections yet,
    every game has started, the run was already used, or the slate locked before its first simulation.
    now is taken before the projections are read, so a saved time never claims later news than it had."""
    now = now or datetime.now(timezone.utc)
    sl = slate(con, sport, gid)
    if not sl or now >= sl["starts"][-1]:
        return None
    run_id = run_at(con, sl, now)
    if run_id is None:
        return None
    last = con.execute("SELECT run_id FROM ownership_runs WHERE draft_group_id=? AND contest=?"
                       " ORDER BY own_id DESC LIMIT 1", (gid, contest)).fetchone()
    if last and last[0] == run_id:
        return None
    settings, steep = settings_for(sport, sl["games"], contest), steepness(contest, sport)
    prev = latest(con, gid, contest) if now >= sl["lock"] else None
    got = predict(sl, load_players(con, sport, gid, run_id), now, settings, steep, n, prev)
    return save(con, sl, run_id, now, settings, steep, got, contest) if got else None


def due(con, sport: str, now: Optional[datetime] = None) -> List[int]:
    """Slates with a game still to start that lock today (US Eastern), or have locked and were simulated before that
    (an NFL slate can run Thursday to Monday); soonest lock first. One-game slates (Showdown) are left out."""
    now = now or datetime.now(timezone.utc)
    col = START[sport]
    today = now.astimezone(ET).date()
    simulated = {r[0] for r in con.execute("SELECT draft_group_id FROM ownership_lineups")}
    out = []
    for gid, first, last in con.execute(
            f"SELECT draft_group_id, MIN({col}), MAX({col}) FROM dk_salaries WHERE {col} IS NOT NULL"
            " GROUP BY draft_group_id HAVING COUNT(DISTINCT game_id) > 1"):
        lock = utc(first)
        if utc(last) > now and (lock.astimezone(ET).date() == today or (lock <= now and gid in simulated)):
            out.append((first, gid))
    return [g for _, g in sorted(out)]


def update_due(con, sport: str, log=print) -> int:
    """Every due slate for every contest type; all double-ups first, so the GPPs never hold those up."""
    done = 0
    for contest in CONTESTS:
        for gid in due(con, sport):
            try:
                own_id = update_slate(con, sport, gid, contest=contest)
            except Exception as e:  # one odd slate must not stop the others
                log(f"[FAIL] {sport} {contest} ownership, draft group {gid}: {e!r}")
                continue
            done += own_id is not None
    return done


def view(con, sport: str, gid: int, now: Optional[datetime] = None, contest: str = DOUBLE_UP) -> dict:
    """What the optimizer page shows for a contest type: {guess (its field settings are a guess, not fitted), own {dk_player_id: percent}, created_at, can_update (update_slate would have
    something new to work from), reason (why there are no numbers and there can't be; None otherwise)}."""
    now = now or datetime.now(timezone.utc)
    last = con.execute("SELECT run_id, created_at, own FROM ownership_runs WHERE draft_group_id=? AND contest=?"
                       " ORDER BY own_id DESC LIMIT 1", (gid, contest)).fetchone()
    out = {"own": _by_id(last["own"]) if last else {}, "created_at": last["created_at"] if last else None,
           "can_update": False, "reason": None, "guess": is_guess(contest, sport)}
    sl = slate(con, sport, gid)
    run_id = run_at(con, sl, now) if sl else None
    if last:
        out["can_update"] = bool(sl and now < sl["starts"][-1] and run_id not in (None, last["run_id"]))
    elif not sl:
        out["reason"] = "This slate has no start times."
    elif sl["games"] < 2:
        out["reason"] = "Only for Classic slates of two or more games."
    elif now >= sl["lock"]:
        out["reason"] = "This slate started before its ownership was calculated."
    elif run_id is None:
        out["reason"] = "No projections for this slate yet."
    else:
        out["can_update"] = True
    return out


# --------------------------------------------------------------------------- what a finished slate predicted
def at_lock_and_final(con, gid: int, contest: str = DOUBLE_UP) -> Optional[dict]:
    """The saved numbers to score: {'lock': {...}, 'final': {...}}, each {'own', 'base'}. lock = the last update from
    before the slate's lock; final = the last update from before each player's own game (started players keep their
    number, so that is the newest update). None = nothing saved before lock."""
    rows = con.execute("SELECT own, base, created_at, lock_utc FROM ownership_runs WHERE draft_group_id=? AND contest=?"
                       " ORDER BY own_id", (gid, contest)).fetchall()
    before = [r for r in rows if utc(r["created_at"]) < utc(r["lock_utc"])]
    if not before:
        return None
    load = lambda r: {"own": _by_id(r["own"]), "base": _by_id(r["base"])}
    return {"lock": load(before[-1]), "final": load(rows[-1])}


def at_lock(con, sport: str, gid: int, contest: str = DOUBLE_UP) -> Optional[dict]:
    """A contest type's last update from before lock with its lineups, as predict() returns it, plus the run and
    settings it was made with; None = none. Lineups from before
    they were kept are simulated again (same run, settings and draws); None when that no longer gives the saved
    numbers."""
    r = None
    for x in con.execute("SELECT own_id, run_id, created_at, lock_utc, n_lineups, settings, own, base FROM ownership_runs"
                         " WHERE draft_group_id=? AND contest=? ORDER BY own_id", (gid, contest)):
        if utc(x["created_at"]) < utc(x["lock_utc"]):
            r = x
    if r is None:
        return None
    out = {"own": _by_id(r["own"]), "base": _by_id(r["base"]), "run_id": r["run_id"], "settings": json.loads(r["settings"])}
    kept = con.execute("SELECT own_id, lineups FROM ownership_lock_lineups WHERE draft_group_id=? AND contest=?",
                       (gid, contest)).fetchone()
    if kept and kept["own_id"] == r["own_id"]:
        return dict(out, lineups=json.loads(kept["lineups"]))
    lineups = field.simulate(sport, load_players(con, sport, gid, r["run_id"]), out["settings"], r["n_lineups"], seed=gid)
    sim = field.ownership(lineups)
    if any(abs(sim.get(d, 0.0) - v) > 0.051 for d, v in out["own"].items()):
        lineups = None
    return dict(out, lineups=lineups)


def _connect(sport: str):
    from fp import db, nba_db
    return nba_db.connect() if sport == "nba" else db.connect()


def main(argv: List[str]) -> None:
    sport = argv[0] if argv else ""
    if sport not in START:
        raise SystemExit("usage: python -m fp.dfs.ownership nfl|nba [draft group]")
    con = _connect(sport)
    try:
        if len(argv) > 1:
            gid = int(argv[1])
            n, failed = 0, []
            for contest in CONTESTS:
                done = update_slate(con, sport, gid, contest=contest) is not None
                n += done
                if not done and view(con, sport, gid, contest=contest)["can_update"]:
                    failed.append(contest)
            if failed:
                raise SystemExit(f"[FAIL] {sport} ownership, draft group {gid}: no legal lineups ({', '.join(failed)})")
        else:
            n = update_due(con, sport)
    finally:
        con.close()
    print(f"[ok]   {sport} ownership: {n} update(s), one per slate and contest type")


if __name__ == "__main__":
    main(sys.argv[1:])
