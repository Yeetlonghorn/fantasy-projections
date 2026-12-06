"""Projection engine entry point.

    run_projections(con, season, week) -> run_id
    python -m fp.model.project --season 2026 --week 13

Pipeline: week games -> team contexts (team totals / lines) -> prop consensus -> per-team usage
allocation (markets first, usage model fills gaps, team adds up) -> Monte Carlo fantasy distributions
-> DSTs -> write projection_runs / stat_projections / fp_projections. Missing data degrades to model
defaults; any per-team/per-player failure is logged in projection_runs.notes, never raised.
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
import traceback
from datetime import datetime, timezone

from fp import db
from fp.markets import SCORING, SCORING_SYSTEMS
from fp.model import dst as dst_mod
from fp.model.props import market_consensus
from fp.model.simulate import fantasy_distribution
from fp.model.team import build_team_contexts, week_games
from fp.model.usage import allocate_team, availability, load_history
from fp.teams import norm_team

log = logging.getLogger("fp.model")
POSITIONS = ("QB", "RB", "WR", "TE")
SKIP_PLAYER_STATUS = {"inactive", "practice squad"}
OUT_PLAYER_STATUS = {"injured reserve", "physically unable to perform", "suspended", "non football injury"}


def _q(con, sql, args=()):
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.Error as e:
        log.warning("query failed: %s (%s)", e, sql[:60])
        return []


def build_rosters(con, teams: set[str], market: dict, notes: list) -> dict[str, list[dict]]:
    players = {}
    for r in _q(con, f"SELECT * FROM players WHERE position IN ({','.join('?' * len(POSITIONS))})", POSITIONS):
        players[r["player_id"]] = dict(r)
    # DK salaries (current team/position are authoritative); skip showdown captain rows
    dk = {}
    for r in _q(con, """SELECT player_id, name, position, team, MAX(salary) AS salary FROM dk_salaries
                        WHERE player_id IS NOT NULL AND roster_positions NOT LIKE 'CPT%'
                        GROUP BY player_id"""):
        t = norm_team(r["team"])
        if t in teams and r["position"] in POSITIONS:
            dk[r["player_id"]] = {"team": t, "pos": r["position"], "salary": r["salary"], "name": r["name"]}
    unmatched = _q(con, "SELECT COUNT(*) FROM dk_salaries WHERE player_id IS NULL AND position != 'DST'")
    if unmatched and unmatched[0][0]:
        notes.append(f"{unmatched[0][0]} DK salary rows without player_id skipped")
    # latest injury status per player
    inj = {}
    for r in _q(con, "SELECT player_id, status, updated_at FROM injuries WHERE player_id IS NOT NULL ORDER BY updated_at"):
        inj[r["player_id"]] = r["status"]
    market_pids = {pid for pid, _ in market}

    rosters: dict[str, list[dict]] = {t: [] for t in teams}
    seen = set()
    for pid in set(players) | set(dk):
        p = players.get(pid, {})
        d = dk.get(pid)
        team = d["team"] if d else norm_team(p.get("team"))
        pos = d["pos"] if d else p.get("position")
        if team not in teams or pos not in POSITIONS or pid in seen:
            continue
        pstat = (p.get("status") or "").lower()
        if pstat in SKIP_PLAYER_STATUS and not d and pid not in market_pids:
            continue
        avail = availability(inj.get(pid))
        if pstat in OUT_PLAYER_STATUS:
            avail = 0.0
        seen.add(pid)
        rosters[team].append({"pid": pid, "name": p.get("full_name") or (d or {}).get("name") or pid, "pos": pos,
                              "team": team, "avail": avail, "status": inj.get(pid) or p.get("status"),
                              "on_dk": d is not None, "salary": d["salary"] if d else None})
    orphan = market_pids - seen
    if orphan:
        notes.append(f"{len(orphan)} players with props not on a slate roster (ignored)")
    return rosters


def _market_share(stats: dict, scoring: str) -> float:
    w = SCORING[scoring]
    tot = sum(abs(w.get(k, 0) * v["mean"]) for k, v in stats.items())
    mk = sum(abs(w.get(k, 0) * v["mean"]) for k, v in stats.items() if v["source"] == "market")
    return mk / tot if tot > 0 else 0.0


def run_projections(con: sqlite3.Connection, season: int, week: int, notes_extra: str = "") -> int:
    notes: list[str] = []
    games = week_games(con, season, week)
    if not games:
        notes.append("no games found for this week")
    ctx = build_team_contexts(con, season, week, games, notes)
    try:
        market = market_consensus(con, season, week)
    except Exception as e:  # noqa: BLE001
        market, _ = {}, notes.append(f"props consensus failed: {e}")
    by_player: dict[str, dict] = {}
    for (pid, mkt), v in market.items():
        by_player.setdefault(pid, {})[mkt] = (v["mean"], v["n_books"])
    gsis_map = {r["gsis_id"]: r["player_id"] for r in _q(con, "SELECT gsis_id, player_id FROM players WHERE gsis_id IS NOT NULL")}
    hist = load_history(con, season, week, gsis_map)
    rosters = build_rosters(con, set(ctx), market, notes)

    created = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    stat_rows, fp_rows = [], []
    n_players = 0
    for team, roster in sorted(rosters.items()):
        c = ctx[team]
        for p in roster:
            p["hist"] = hist.get(p["pid"])
        try:
            alloc, T = allocate_team(c, roster, by_player)
        except Exception:  # noqa: BLE001
            notes.append(f"{team}: allocation failed: {traceback.format_exc(limit=1).strip().splitlines()[-1]}")
            continue
        for p in roster:
            stats = alloc.get(p["pid"])
            if stats is None:
                continue
            try:
                means = {k: v["mean"] for k, v in stats.items()}
                dist, sds = fantasy_distribution(means, seed=f"{season}-{week}-{p['pid']}")
            except Exception:  # noqa: BLE001
                notes.append(f"{p['pid']}: simulation failed")
                continue
            n_players += 1
            for k, v in stats.items():
                stat_rows.append((p["pid"], k, v["mean"], sds.get(k), v["source"], v["n_books"]))
            for sc in SCORING_SYSTEMS:
                d = dist[sc]
                fp_rows.append((p["pid"], sc, p["name"], p["pos"], team, c["opp"], c["game_id"], d["mean"], d["sd"],
                                d["p10"], d["p50"], d["p90"], _market_share(stats, sc)))
        # DST
        try:
            m, sds, d = dst_mod.project_dst(c)
            for k, v in m.items():
                stat_rows.append((team, k, v, sds.get(k), "model", 0))
            for sc in SCORING_SYSTEMS:  # DK DST rules used for every scoring system
                fp_rows.append((team, sc, f"{team} DST", "DST", team, c["opp"], c["game_id"], d["mean"], d["sd"],
                                d["p10"], d["p50"], d["p90"], 0.0))
        except Exception:  # noqa: BLE001
            notes.append(f"{team}: DST failed")

    n_tt = sum(1 for c in ctx.values() if c.get("has_team_totals"))
    head = (f"games={len(games)} teams={len(ctx)} teams_with_team_totals={n_tt} players={n_players} "
            f"market_player_stats={len(market)} hist_players={len(hist)}")
    note = "; ".join([head] + ([notes_extra] if notes_extra else []) + notes[:40])
    with con:
        cur = con.execute("INSERT INTO projection_runs(season, week, created_at, notes) VALUES (?,?,?,?)",
                          (season, week, created, note))
        run_id = cur.lastrowid
        con.executemany("INSERT OR REPLACE INTO stat_projections VALUES (?,?,?,?,?,?,?)",
                        [(run_id, *r) for r in stat_rows])
        con.executemany("INSERT OR REPLACE INTO fp_projections VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [(run_id, *r) for r in fp_rows])
    log.info("run %s: %s", run_id, head)
    return run_id


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--db", default=None, help="SQLite path (default FP_DB / data/fp.db)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    con = db.connect(a.db)
    run_id = run_projections(con, a.season, a.week)
    print(f"run_id={run_id}")
    for r in con.execute("""SELECT name, position, team, mean, sd, p90, market_share FROM fp_projections
                            WHERE run_id=? AND scoring='dk' ORDER BY mean DESC LIMIT 15""", (run_id,)):
        print(f"  {r['name']:<24} {r['position']:<3} {r['team']:<4} {r['mean']:6.2f} sd {r['sd']:5.2f} "
              f"p90 {r['p90']:6.2f} mkt {r['market_share']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
