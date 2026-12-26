"""Team numbers of real games against simulated ones: how far each lands from what was expected and how they move together.

python research/nfl_box_sim/realism.py FIRST_YEAR LAST_YEAR
"""
from __future__ import annotations

import pickle
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from fp.model import nfl_box_sim as B  # noqa: E402

NAMES = ["pts", "tds", "pass_tds", "rush_tds", "pass_att", "pass_cmp", "pass_yds", "pass_int", "rush_att", "rush_yds", "top_rec", "top_yds",
         "2nd_rec", "2nd_yds", "rb_rush", "rb_yds", "rb_rec", "qb_rush"]


def one(g):
    """(real - expected [36], simulated - expected [36, n]) of both teams."""
    res = B.simulate_game([{"team": t["team"], "implied": t["implied"], "players": t["players"], "dst": t["dst"]} for t in g["teams"]], 400, g["season"] * 100 + g["week"])
    real, sim = [], []
    for k, t in enumerate(g["teams"]):
        P, D, R, side = t["players"], res["players"][k], t["real"], res["teams"][k]
        s = lambda c: sum(d[c] for d in D)  # noqa: E731
        catch = sorted((i for i, p in enumerate(P) if p["position"] in ("WR", "TE")), key=lambda i: -P[i]["means"]["rec_yds"])[:2]
        rb = sorted((i for i, p in enumerate(P) if p["position"] == "RB"), key=lambda i: -P[i]["means"]["rush_att"])[:1]
        qb = [i for i, p in enumerate(P) if p["position"] == "QB"]
        if len(catch) < 2 or not rb:
            return None
        r = [t["score"], R["pass_tds"] + R["rush_tds"], R["pass_tds"], R["rush_tds"], R["pass_att"], R["pass_cmp"], R["pass_yds"], R["pass_int"], R["rush_att"], R["rush_yds"]]
        x = [side["pts"], side["tds"], side["pass_tds"], s("rush_tds"), side["pass_att"], side["pass_cmp"], side["pass_yds"], side["pass_int"], s("rush_att"), s("rush_yds")]
        for i, stats in ((catch[0], ("rec", "rec_yds")), (catch[1], ("rec", "rec_yds")), (rb[0], ("rush_att", "rush_yds", "rec")), (qb[0], ("rush_att",))):
            r += [P[i]["real"][c] for c in stats]
            x += [D[i][c] for c in stats]
        x = np.array(x)
        real.append(np.array(r) - x.mean(1))
        sim.append(x - x.mean(1, keepdims=True))
    return np.concatenate(real), np.concatenate(sim)


if __name__ == "__main__":
    games = [g for g in pickle.loads((HERE / "past.pkl").read_bytes()) if int(sys.argv[1]) <= g["season"] <= int(sys.argv[2])]
    with Pool(11) as p:
        got = [x for x in p.map(one, games, chunksize=8) if x]
    real, sim = np.array([a for a, _ in got]), np.array([b for _, b in got])
    m = len(NAMES)
    real, sim = real - real.mean(0), sim.transpose(0, 2, 1).reshape(-1, 2 * m)
    both = lambda x: np.concatenate([x, np.hstack([x[:, m:], x[:, :m]])])  # noqa: E731 - either team first
    real, sim = both(real), both(sim)
    print(len(got), "games. Spread real / simulated:", {n: "%.2f/%.2f" % (a, b) for n, a, b in zip(NAMES, real.std(0)[:m], sim.std(0)[:m])})
    a, b = np.corrcoef(real.T), np.corrcoef(sim.T)
    for name, off in (("same team", 0), ("opponents", m)):
        print("\n%s: correlation real/simulated x100 (standard error of the real ones about %.0f)" % (name, 100 / np.sqrt(len(real))))
        print(" " * 9 + "".join(n.rjust(9) for n in NAMES))
        for i in range(m):
            print(NAMES[i].ljust(9) + "".join(("%3.0f/%3.0f" % (100 * a[i, off + j], 100 * b[i, off + j])).rjust(9) if off or j <= i else "" for j in range(m)))
