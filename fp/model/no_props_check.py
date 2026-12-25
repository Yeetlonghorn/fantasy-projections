"""Evidence for "no prop by kickoff means he does not play" (ADR 0041), from the runs and prices the site saved. Changes
nothing it reads. Weeks with every game final, or the ones asked for.

    python -m fp.model.no_props_check [week ...] [--season 2026] [--db copy.db]

1. When: at each time before kickoff, how many RB, WR and TE we projected had no prop, and how many of them played. From
   the last saved run at that time: a stat's source says whether a price was behind it. A team counts only when the rule
   would run (fp.model.no_props: enough of its players priced, a run not older than MAX_AGE).
2. What it changes: each game's teams projected twice from the prices of the last run before kickoff, today's method and
   with the rule, against what happened. Misses are per player; the range is 95%, team games drawn again.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, NamedTuple, Optional

import numpy as np

from fp.model import nfl_ranges, no_props, usage
from fp.model import nfl_scorecard as sc
from fp.model.project import _parse_ts
from fp.model.simulate import fantasy_distribution
from fp.model.team import build_team_contexts
from fp.teams import norm_team

TIMES = (24, 12, 6, 3, 2, 1, 0)     # hours before kickoff
NEEDED = 0.95                       # share that must not have played, every week, from the cutoff on


class Count(NamedTuple):
    teams: int          # whose props were up
    all_teams: int
    none: int           # players we projected without any prop
    played: List[tuple]  # (name, team, our DK points, his) of those who played


def _run_times(con, w: sc.Week) -> List[tuple]:
    rows = con.execute("SELECT created_at, run_id FROM projection_runs WHERE season=? AND week=?", w).fetchall()
    return sorted((_parse_ts(r[0]), r[1]) for r in rows)


def _run_at(runs: List[tuple], kickoff: datetime, hours: float) -> Optional[int]:
    """The last run then, when it is fresh enough for the rule. 0 hours: the last one before kickoff."""
    then = kickoff - timedelta(hours=hours)
    before = [r for r in runs if (r[0] <= then if hours else r[0] < then)]
    return before[-1][1] if before and then - before[-1][0] <= no_props.MAX_AGE else None


def count(con, w: sc.Week, hours: float) -> Count:
    gsis = dict(con.execute("SELECT gsis_id, player_id FROM players WHERE gsis_id IS NOT NULL").fetchall())
    results, runs = sc._results(con, w, gsis), _run_times(con, w)
    up = teams = none = 0
    played = []
    for gid, g in sorted(sc._games(con, w).items()):
        teams += 2
        run = _run_at(runs, _parse_ts(g["kickoff"]), hours)
        if run is None or not g["final"]:
            continue
        players = sc._projected(con, run, gid)
        sc._add_zeros(con, w, players, results, defaultdict(dict))
        priced = {r[0] for r in con.execute(
            "SELECT DISTINCT player_id FROM stat_projections WHERE run_id=? AND source='market'", (run,))}
        for team in (g["away"], g["home"]):
            mine = [p for p in players if norm_team(p["team"]) == team]
            if sum(p["player_id"] in priced for p in mine) < no_props.MIN_PRICED:
                continue
            up += 1
            for p in mine:
                if p["position"] not in no_props.SKILL or p["player_id"] in priced or not (sc._plays(p) or p["no_props"]):
                    continue
                none += 1
                if p["player_id"] in results:
                    played.append((p["search_name"], team, p["mean"], results[p["player_id"]]["dk_pts"]))
    return Count(up, teams, none, played)


def passes(c: Count) -> bool:
    return c.none > 0 and 1 - len(c.played) / c.none >= NEEDED


def cutoff(counts: Dict[float, List[Count]]) -> Optional[float]:
    """The earliest time from which every week passes, there and at every later time."""
    best = None
    for h in sorted(counts):
        if not all(passes(c) for c in counts[h]):
            break
        best = h
    return best


# --------------------------------------------------------------------------- before and after
def replay(con, w: sc.Week) -> List[dict]:
    """One row per projected player at kickoff: group ('left out' / 'priced' / 'other'), did he play, and today's
    method (old), the rule (new) and the result (real) for DK points, carries and targets."""
    games = sc._games(con, w)
    runs = sc._runs(con, w, games)
    gsis = dict(con.execute("SELECT gsis_id, player_id FROM players WHERE gsis_id IS NOT NULL").fetchall())
    ranges = nfl_ranges.NflRanges(con, w.season, w.week, gsis)
    hist, results, market = usage.load_history(con, w.season, w.week, gsis), sc._results(con, w, gsis), sc._market(con, w, ranges)
    prices = no_props.load_prices(con, w.season, w.week)
    ctx = build_team_contexts(con, w.season, w.week, {g: games[g] for g in runs})
    made = dict(con.execute("SELECT run_id, created_at FROM projection_runs WHERE season=? AND week=?", w).fetchall())
    out = []
    for gid, run in sorted(runs.items()):
        if sc._changed_after(con, gid, run):
            continue
        players = sc._projected(con, run, gid)
        sc._add_zeros(con, w, players, results, defaultdict(dict))
        names = {p["player_id"]: p["name"] for p in players}
        for team in (games[gid]["away"], games[gid]["home"]):
            roster = [dict(p, name=names[p["pid"]]) for p in sc._roster(con, team, players, hist, games[gid]["kickoff"])]
            gone = no_props.not_playing(roster, prices, _parse_ts(games[gid]["kickoff"]), _parse_ts(made[run]))
            old, _ = usage.allocate_team(ctx[team], [dict(p) for p in roster], market)
            new, _ = usage.allocate_team(ctx[team], [dict(p, avail=0.0 if p["pid"] in gone else p["avail"]) for p in roster],
                                         market)
            for p in roster:
                pid, x = p["pid"], results.get(p["pid"])
                if not any(v["mean"] > 0 for v in old[pid].values()):
                    continue
                row = {"week": w.week, "team": team, "name": p["name"], "position": p["pos"], "played": x is not None,
                       "group": "left out" if pid in gone else "priced" if pid in prices.players else "other"}
                for k, alloc in (("old", old), ("new", new)):
                    means = {s: v["mean"] for s, v in alloc[pid].items()}
                    dk = fantasy_distribution(means, seed="%d-%d-%s" % (w.season, w.week, pid),
                                              ranges=ranges.for_player(pid, p["pos"]))[0]["dk"]["mean"]
                    row[k] = {"dk": dk, "carries": means["rush_att"], "targets": means["targets"]}
                row["real"] = {"dk": x["dk_pts"], "carries": x["rush_att"], "targets": x["targets"]} if x is not None \
                    else {"dk": 0.0, "carries": 0.0, "targets": 0.0}
                out.append(row)
    return out


def compare(rows: List[dict], stat: str) -> dict:
    """Misses of both methods over some players, and new - old with its 95% range (team games drawn again)."""
    old, new, real = (np.array([r[k][stat] for r in rows], dtype=float) for k in ("old", "new", "real"))
    out = {"n": len(rows), "old": old.sum(), "new": new.sum(), "real": real.sum()}
    keys = [(r["week"], r["team"]) for r in rows]
    at = {k: i for i, k in enumerate(sorted(set(keys)))}
    who = np.array([at[k] for k in keys])
    pick = np.random.default_rng(1).integers(0, len(at), (4000, len(at)))
    size = np.bincount(who, minlength=len(at))[pick].sum(axis=1)
    for name, a, b in (("miss", abs(old - real), abs(new - real)), ("squared", (old - real) ** 2, (new - real) ** 2)):
        d = np.bincount(who, weights=b - a, minlength=len(at))[pick].sum(axis=1) / size
        out[name] = (a.mean(), b.mean(), (b - a).mean(), *np.percentile(d, [2.5, 97.5]))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    from fp import db
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("weeks", type=int, nargs="*")
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--db", default=str(db.DB_PATH))
    a = ap.parse_args(argv)
    con = db.connect(a.db)
    weeks = [sc.Week(a.season, w) for w in a.weeks]
    if not weeks:
        have = [sc.Week(*r) for r in con.execute("SELECT DISTINCT season, week FROM projection_runs WHERE season=?"
                                                 " ORDER BY week", (a.season,))]
        weeks = [w for w in have if w >= sc.FIRST_WEEK and all(g["final"] for g in sc._games(con, w).values())]
    counts = {h: [count(con, w, h) for w in weeks] for h in TIMES}
    print("Hours before kickoff: RB, WR and TE without a prop, how many of them played, share that did not")
    for h in TIMES:
        print("%5g  " % h + "   ".join("week %d: %3d none, %2d played, %5.1f%% did not (%d of %d teams up)" % (
            w.week, c.none, len(c.played), 100 * (1 - len(c.played) / c.none) if c.none else 0, c.teams, c.all_teams)
            for w, c in zip(weeks, counts[h])))
    print("earliest time from which %g%% did not play in every week: %s hours" % (100 * NEEDED, cutoff(counts)))
    rows = [r for w in weeks for r in replay(con, w)]
    print("\nLeft out by the rule at kickoff, but played (our DK points before, his):")
    for r in rows:
        if r["group"] == "left out" and r["played"]:
            print("  week %d %s %s: %.1f, %.1f" % (r["week"], r["name"], r["team"], r["old"]["dk"], r["real"]["dk"]))
    groups = (("left out by the rule", [r for r in rows if r["group"] == "left out"]),
              ("everyone else who played", [r for r in rows if r["group"] != "left out" and r["played"]]),
              ("  QB", [r for r in rows if r["position"] == "QB" and r["played"]]),
              ("  RB, WR, TE with a price", [r for r in rows if r["group"] == "priced" and r["position"] != "QB" and r["played"]]),
              ("everyone who played", [r for r in rows if r["played"]]),
              ("everyone we projected", rows))
    for stat in ("dk", "carries", "targets"):
        print("\n%s: total before, after, real; miss and squared miss before, after, change (95%% range)" % stat)
        for name, rs in groups:
            if rs:
                c = compare(rs, stat)
                print("  %-28s n %4d  %7.0f %7.0f %7.0f" % (name, c["n"], c["old"], c["new"], c["real"])
                      + "".join("  | %6.3f %6.3f  %+.3f (%+.3f to %+.3f)" % c[k] for k in ("miss", "squared")))
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
