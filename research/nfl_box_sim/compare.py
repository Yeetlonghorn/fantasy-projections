"""Past games simulated both ways, today's (each player alone, then fp.model.together) and whole games, against what
really happened. Today's correlations and the whole game's numbers are both fitted without the season being judged.

python research/nfl_box_sim/compare.py YEAR [YEAR ...] [--n 4000] [--out FILE]   -> saves one row per player-game, stack and
total to FILE (a pickle), read by report.py.
"""
from __future__ import annotations

import argparse
import pickle
import sys
import zlib
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from scipy.special import ndtri

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from fp.model import dst, nfl_box_sim, simulate, together  # noqa: E402
from fp.model.scoring import dst_points, points_draws  # noqa: E402

GRID = (np.arange(200) + .5) / 200


def place(x: np.ndarray, real: float, rng) -> float:
    """Where the real number falls in the simulated ones, 0 to 1; ties in random order."""
    lo, hi = (x < real).mean(), (x <= real).mean()
    return float(lo + (hi - lo) * rng.random())


def crps(x: np.ndarray, real: float) -> float:
    x = np.sort(x)
    n = len(x)
    return float(np.abs(x - real).mean() - (x * (2 * np.arange(1, n + 1) - n - 1)).sum() / n ** 2)


def one(job):
    g, n, fitted, par = job
    rng = np.random.default_rng(zlib.crc32(g["game"].encode()))
    seed = int(rng.integers(2 ** 31))
    meta, alone = [], []
    for k, t in enumerate(g["teams"]):
        for p in t["players"]:
            dk = points_draws(simulate.simulate_stats(p["means"], n, int(rng.integers(2 ** 31)), p["ranges"]), "dk")
            meta.append({"game_id": "g", "team": t["team"], "side": k, "position": p["position"], "proj": float(dk.mean()), "real": p["dk"],
                         "id": p["player_id"]})
            alone.append(dk)
        pts, _ = dst.dst_draws(t["dst"], g["teams"][1 - k]["implied"], t["team"] + g["game"], n)
        meta.append({"game_id": "g", "team": t["team"], "side": k, "position": "DST", "proj": float(pts.mean()), "real": dst_points(t["dst_real"]) if t["dst_real"] else None,
                     "id": t["team"]})
        alone.append(pts)
    old = together.move_together("nfl", meta, np.array(alone), seed=seed, fitted=fitted)
    teams = [{"team": t["team"], "implied": t["implied"], "players": t["players"], "dst": t["dst"]} for t in g["teams"]]
    res = nfl_box_sim.simulate_game(teams, n, seed, par)
    new = []
    for k, t in enumerate(g["teams"]):
        new += [points_draws(d, "dk") for d in res["players"][k]]
        i = len(new)
        new.append(nfl_box_sim.in_order_of(alone[i], res["teams"][k]["dst"], rng))      # a DST keeps its own numbers
    new = np.array(new)
    played = [m["real"] is not None for m in meta]          # only in saved runs: someone projected who then sat
    real = np.array([m["real"] if on else 0.0 for m, on in zip(meta, played)])
    rank = lambda x: (np.argsort(np.argsort(x + 1e-6 * rng.random(x.shape), axis=1), axis=1) + .5) / n  # noqa: E731
    U = {"old": rank(old), "new": rank(new)}
    out = {"game": g["game"], "season": g["season"], "players": [], "sums": [], "stacks": []}
    names = together.roles("nfl", meta)
    for i, m in enumerate(meta):
        m["role"] = next(iter(names[i]), None)
        if not played[i]:
            continue
        r = {"position": m["position"], "role": m["role"], "side": m["side"], "proj": m["proj"], "real": m["real"], "i": i}
        for v, x in (("old", old[i]), ("new", new[i])):
            r.update({"u_" + v: place(x, m["real"], rng), "crps_" + v: crps(x, m["real"]), "mean_" + v: float(x.mean()), "sd_" + v: float(x.std()),
                      "hi_" + v: float(np.percentile(x, 99))})
        out["players"].append(r)
    at = {(m["side"], m["role"]): i for i, m in enumerate(meta) if m["role"] and not (m["position"] == "WR" and m["role"] == "WR4")}

    def total(kind, idx):
        r = {"kind": kind, "real": float(real[idx].sum())}
        for v, x in (("old", old), ("new", new)):
            s = x[idx].sum(0)
            r.update({"u_" + v: place(s, r["real"], rng), "crps_" + v: crps(s, r["real"]), "sd_" + v: float(s.std()), "mean_" + v: float(s.mean())})
        out["sums"].append(r)
    off = [i for i, m in enumerate(meta) if m["position"] != "DST" and played[i]]
    total("game", off)
    for k in (0, 1):
        total("team", [i for i in off if meta[i]["side"] == k])
        catch = lambda s: sorted((i for i in off if meta[i]["side"] == s and meta[i]["position"] in ("WR", "TE")), key=lambda i: -meta[i]["proj"])  # noqa: E731
        qb, mine, theirs = at.get((k, "QB")), catch(k), catch(1 - k)
        if qb is None or not played[qb] or len(mine) < 2 or not theirs:
            continue
        idx = [qb, mine[0], mine[1], theirs[0]]
        total("stack", idx)
        total("double", idx[:3])
        r = {"idx": idx}
        for v in U:                                 # how often all of them are at or above each level together
            u = U[v][idx]
            r[v] = [[float((u[:c] > q).all(0).mean()) for q in (.7, .8, .9)] for c in (2, 3, 4)] + \
                   [[float((u[[0, 3]] > q).all(0).mean()) for q in (.7, .8, .9)]]
            r["r_" + v] = np.corrcoef(ndtri(u))
        out["stacks"].append(r)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("years", type=int, nargs="+")
    ap.add_argument("--games", default=str(HERE / "past.pkl"))
    ap.add_argument("--n", type=int, default=4000)
    ap.add_argument("--out", default=str(HERE / "compare.pkl"))
    ap.add_argument("--params", default=None, help="a json of whole-game numbers, or of {season left out: numbers}")
    a = ap.parse_args()
    import json
    par = json.loads(Path(a.params).read_text()) if a.params else nfl_box_sim.params()
    tables = pickle.loads((HERE / "together_left_out.pkl").read_bytes())
    games = [g for g in pickle.loads(Path(a.games).read_bytes()) if g["season"] in a.years]
    jobs = [(g, a.n, tables.get(g["season"], tables["all"]), par.get(str(g["season"]), par) if "effect" not in par else par) for g in games]
    with Pool(11) as p:
        res = p.map(one, jobs, chunksize=8)
    Path(a.out).write_bytes(pickle.dumps(res))
    print(len(res), "games ->", a.out)


if __name__ == "__main__":
    main()
