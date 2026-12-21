"""Projected double-up ownership for saved DraftKings slates (ADR 0028): run the field simulation on a slate, save
every prediction with its time, and keep updating it after lock. Shown nowhere yet (Owner sees the accuracy first).

python -m fp.dfs.ownership nba        update every slate of that sport that needs it now
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Set
from zoneinfo import ZoneInfo

from fp.dfs import field
from fp.dfs.settings import FITTED, SMALL_GAMES, STEEPNESS

ET = ZoneInfo("America/New_York")
_DAY = timedelta(days=1)
N_LINEUPS = 500
START = {"nfl": "kickoff_utc", "nba": "tip_utc"}


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def group_of(games: int) -> str:
    return "small" if games <= SMALL_GAMES else "big"


def settings_for(sport: str, games: int) -> dict:
    return dict(FITTED[sport][group_of(games)])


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
    if started and not prev:
        return None
    lineups = field.simulate(sl["sport"], players, settings, n, seed=sl["gid"],
                             lineups=prev["lineups"] if started else None, started=started)
    if not lineups:
        return None
    sim = field.ownership(lineups)
    base = field.baseline(sl["sport"], players, steepness)
    own = {p["dk_player_id"]: sim.get(p["dk_player_id"], 0.0) for p in players if has_projection(p)}
    if started:
        for new, old in ((own, prev["own"]), (base, prev["base"])):
            for d in started:
                new.pop(d, None)
                if d in old:
                    new[d] = old[d]
    return {"own": own, "base": base, "lineups": lineups}


# --------------------------------------------------------------------------- saved predictions
def latest(con, gid: int) -> Optional[dict]:
    """The slate's newest saved update with its lineups, as predict() returns it."""
    r = con.execute("SELECT o.own, o.base, l.lineups FROM ownership_lineups l JOIN ownership_runs o"
                    " ON o.own_id=l.own_id WHERE l.draft_group_id=?", (gid,)).fetchone()
    if not r:
        return None
    ints = lambda s: {int(k): v for k, v in json.loads(s).items()}
    return {"own": ints(r["own"]), "base": ints(r["base"]), "lineups": json.loads(r["lineups"])}


def save(con, sl: dict, run_id: int, now: datetime, settings: dict, steepness: float, got: dict) -> int:
    r1 = lambda d: json.dumps({str(k): round(v, 1) for k, v in d.items()}, separators=(",", ":"))
    with con:
        cur = con.execute(
            "INSERT INTO ownership_runs (draft_group_id, run_id, created_at, lock_utc, n_lineups, settings, own, base)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (sl["gid"], run_id, _iso(now), _iso(sl["lock"]), len(got["lineups"]),
             json.dumps(dict(settings, steepness=steepness)), r1(got["own"]), r1(got["base"])))
        con.execute("INSERT OR REPLACE INTO ownership_lineups (draft_group_id, own_id, lineups) VALUES (?,?,?)",
                    (sl["gid"], cur.lastrowid, json.dumps(got["lineups"], separators=(",", ":"))))
    return cur.lastrowid


def update_slate(con, sport: str, gid: int, now: Optional[datetime] = None, n: int = N_LINEUPS) -> Optional[int]:
    """Simulate the slate from the newest projections and save the result. None = nothing to do: no projections yet,
    every game has started, the run was already used, or the slate locked before its first simulation.
    now is taken before the projections are read, so a saved time never claims later news than it had."""
    now = now or datetime.now(timezone.utc)
    sl = slate(con, sport, gid)
    if not sl or now >= sl["starts"][-1]:
        return None
    run_id = run_at(con, sl, now)
    if run_id is None:
        return None
    last = con.execute("SELECT run_id FROM ownership_runs WHERE draft_group_id=? ORDER BY own_id DESC LIMIT 1",
                       (gid,)).fetchone()
    if last and last[0] == run_id:
        return None
    settings, steep = settings_for(sport, sl["games"]), STEEPNESS[sport]
    prev = latest(con, gid) if now >= sl["lock"] else None
    got = predict(sl, load_players(con, sport, gid, run_id), now, settings, steep, n, prev)
    return save(con, sl, run_id, now, settings, steep, got) if got else None


def due(con, sport: str, now: Optional[datetime] = None) -> List[int]:
    """Slates locking today (US Eastern) with a game still to start, soonest lock first. One-game slates (Showdown)
    are left out."""
    now = now or datetime.now(timezone.utc)
    col = START[sport]
    today = now.astimezone(ET).date()
    since, until = _iso(now.replace(hour=0, minute=0) - _DAY), _iso(now + 2 * _DAY)
    out = []
    for gid, first, last in con.execute(
            f"SELECT draft_group_id, MIN({col}), MAX({col}) FROM dk_salaries WHERE {col} BETWEEN ? AND ?"
            " GROUP BY draft_group_id HAVING COUNT(DISTINCT game_id) > 1", (since, until)):
        if utc(first).astimezone(ET).date() == today and utc(last) > now:
            out.append((first, gid))
    return [g for _, g in sorted(out)]


def update_due(con, sport: str, log=print) -> int:
    done = 0
    for gid in due(con, sport):
        try:
            own_id = update_slate(con, sport, gid)
        except Exception as e:  # one odd slate must not stop the others
            log(f"[FAIL] {sport} ownership, draft group {gid}: {e!r}")
            continue
        done += own_id is not None
    return done


# --------------------------------------------------------------------------- what a finished slate predicted
def at_lock_and_final(con, gid: int) -> Optional[dict]:
    """The saved numbers to score: {'lock': {...}, 'final': {...}}, each {'own', 'base'}. lock = the last update from
    before the slate's lock; final = the last update from before each player's own game (started players keep their
    number, so that is the newest update). None = nothing saved before lock."""
    rows = con.execute("SELECT own, base, created_at, lock_utc FROM ownership_runs WHERE draft_group_id=? ORDER BY own_id",
                       (gid,)).fetchall()
    before = [r for r in rows if utc(r["created_at"]) < utc(r["lock_utc"])]
    if not before:
        return None
    load = lambda r: {k: {int(d): v for d, v in json.loads(r[k]).items()} for k in ("own", "base")}
    return {"lock": load(before[-1]), "final": load(rows[-1])}


def _connect(sport: str):
    from fp import db, nba_db
    return nba_db.connect() if sport == "nba" else db.connect()


def main(argv: List[str]) -> None:
    sport = argv[0] if argv else ""
    if sport not in START:
        raise SystemExit("usage: python -m fp.dfs.ownership nfl|nba")
    con = _connect(sport)
    try:
        n = update_due(con, sport)
    finally:
        con.close()
    print(f"[ok]   {sport} ownership: {n} slate(s) updated")


if __name__ == "__main__":
    main(sys.argv[1:])
