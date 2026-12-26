"""Building for EV against building for projection (ADR 0048) on the Owner's uploaded double-ups.

Each contest gets N lineups each way, no randomness, two or more players apart, from what the site had before lock
(fp.dfs.contest_score). Two numbers: Cash % on 40,000 simulated games neither build saw, and what really happened: the
lineups' real DK points against the contest's real cash line. The results file only has points for players somebody
drafted; a lineup with anyone else is left out of the real part and counted.

Evidence only, writes nothing: python -m fp.dfs.ev_eval [--fp-db PATH] [--nba-db PATH] [--lineups N]
"""
from __future__ import annotations

import argparse
from datetime import timedelta

import numpy as np

from fp import db, nba_db
from fp.dfs import cash, contest_score, ev_lineups, ownership
from fp.dfs import ownership_tuning as tuning
from fp.dfs.cash_eval import _ro
from fp.names import search_name
from fp.optimizer import dk, nba


def replay(fcon, ncon, c: dict, n: int) -> dict:
    con, sport = (ncon if c["sport"] == "nba" else fcon), c["sport"]
    e = fcon.execute("SELECT contest_entries, places_paid, entry_fee, prize_pool FROM dk_entries WHERE contest_key=?"
                     " LIMIT 1", (c["contest_key"],)).fetchone()
    contest = {"entries": e["contest_entries"], "paid": e["places_paid"], "fee": e["entry_fee"],
               "prize": e["prize_pool"] / e["places_paid"]}
    sl = ownership.slate(con, sport, c["gid"])
    run_id = ownership.run_at(con, sl, sl["lock"] - timedelta(seconds=1))
    make = contest_score._rebuilt if c["contest_key"] in contest_score.TUNED else contest_score._saved
    had = make(con, c, sl, run_id)
    if sport == "nfl":          # today's injury list is not what was known before that lock
        for p in had["players"]:
            p["out"] = False
    players = had["simulated"]
    pool = dk.load_pool(con, run_id, c["gid"]) if sport == "nfl" else nba.load_pool(con, run_id, c["gid"])[0]
    build = dk.optimize if sport == "nfl" else nba.optimize
    rules = {"qb_stack": 0, "no_opp_dst": False} if sport == "nfl" else {}
    climb = ev_lineups.climber(sport, pool, players, had["field"], contest, had["seed"])
    points = {search_name(r["name"]): r["fpts"] for r in fcon.execute(
        "SELECT name, fpts FROM dk_contest_players WHERE contest_key=? AND fpts IS NOT NULL", (c["contest_key"],))}
    line = fcon.execute("SELECT MIN(points) FROM dk_contest_standings WHERE contest_key=? AND rank<=?",
                        (c["contest_key"], contest["paid"])).fetchone()[0]
    out = {"name": "%s %s %s" % (sport, c["date"][:10], c["name"]), "slate": (sport, sl["lock"])}
    for way, improve in (("projection", None), ("ev", climb)):
        lus = [lu["players"] for lu in build(pool, n, min_unique=min(2, n), improve=improve, **rules)]
        ids = [[p["dk_player_id"] for p in lu] for lu in lus]
        sim = cash.play(sport, players, ids, had["field"], contest, tuple(had["seed"]) + (2,), 40000).mean(1)
        real = [sum(points[search_name(p["name"])] for p in lu) for lu in lus
                if all(search_name(p["name"]) in points for p in lu)]
        out[way] = {"sim": float(sim.mean()), "real": real, "over": [r - line for r in real], "proj": np.mean([sum(p["proj"] for p in lu) for lu in lus]),
                    "sets": [frozenset(i) for i in ids]}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fp-db", default=str(db.DB_PATH))
    ap.add_argument("--nba-db", default=str(nba_db.DB_PATH))
    ap.add_argument("--lineups", type=int, default=5)
    a = ap.parse_args()
    fcon, ncon = _ro(a.fp_db), _ro(a.nba_db)
    rows = [replay(fcon, ncon, c, a.lineups) for c in tuning.contests(fcon, ncon)[0]]
    cashed = lambda w: "%d of %d" % (sum(x >= 0 for x in w["over"]), len(w["over"]))  # noqa: E731
    for r in rows:
        p, v = r["projection"], r["ev"]
        print("%-62s same %d/%d | Cash %% %.1f -> %.1f | projected %.1f -> %.1f | real points %.1f -> %.1f | cashed %s -> %s" % (
            r["name"][:62], len(set(p["sets"]) & set(v["sets"])), len(v["sets"]), 100 * p["sim"], 100 * v["sim"],
            p["proj"], v["proj"], np.mean(p["real"] or [np.nan]), np.mean(v["real"] or [np.nan]), cashed(p), cashed(v)))
    for sport in ("nfl", "nba"):
        g = [r for r in rows if r["slate"][0] == sport]
        sim = [100 * (r["ev"]["sim"] - r["projection"]["sim"]) for r in g]
        real = [np.mean(r["ev"]["real"]) - np.mean(r["projection"]["real"]) for r in g if r["ev"]["real"] and r["projection"]["real"]]
        print("%s: %d contests, %d slates | Cash %% change %+.2f (%+.2f to %+.2f) | real points change %+.2f (%+.2f to %+.2f) | cashed %s -> %s" % (
            sport, len(g), len({r["slate"] for r in g}), np.mean(sim), min(sim), max(sim), np.mean(real), min(real), max(real),
            *("%d of %d" % (sum(x >= 0 for r in g for x in r[w]["over"]), sum(len(r[w]["over"]) for r in g)) for w in ("projection", "ev"))))


if __name__ == "__main__":
    main()
