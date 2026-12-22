"""PROTOTYPE, evidence only: the split with the chance taken from the current fill's minutes and starting alone.

    python prototypes/nba_play_chance_simple.py REPLAY.pkl      (writes REPLAY.pkl.simple)
"""
from __future__ import annotations

import pickle
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

import nba_play_chance as pc


def job(a):
    d, m = a
    p = pc.sig(pc.simple_design(pc.current(d, m["current"]), d["starts"]), m["simple"])
    q = pc.fit_split(d, p)
    on = d["y"] > 0
    mu = np.clip(pc.split_minutes(d, q, p) / p, .5, 44)[on]
    return {"split": q, "sd": np.linalg.lstsq(np.column_stack([np.ones_like(mu), mu, mu ** 2]),
                                             (d["y"][on] - mu) ** 2, rcond=None)[0]}


def main(path):
    z = pickle.load(open(path, "rb"))
    d, o, fits = z["d"], z["o"], z["fits"]
    seasons = [s for s in fits if s != "all"]
    with ProcessPoolExecutor(4) as ex:
        out = dict(zip(seasons, ex.map(job, [(pc.subset(d, d["season"] != s), fits[s]) for s in seasons])))
    rs, new = d["season"][d["case"]], np.zeros(len(d["y"]))
    for s in seasons:
        new[rs == s] = pc.split_minutes(d, out[s]["split"], o["p_simple"])[rs == s]
    y, g, on, no = d["y"], d["game"][d["case"]], d["y"] > 0, d["newly_out"]
    for name, k in (("all", on | True), ("entered", on), ("newly out", no), ("newly out, entered", no & on)) + tuple(
            ("season %d" % s, rs == s) for s in seasons):
        pc.versus(new[k], o["now"][k], y[k], g[k], "simple split, " + name)
    c = np.minimum(new / o["p_simple"], 48)
    pc.versus(c[on], o["now"][on], y[on], g[on], "if he plays, entered")
    pc.versus(new, o["split"], y, g, "full split -> simple split")
    pc.reliability(o["p_simple"], on.astype(float), g)
    for s in seasons:
        print(s, {k: round(v, 2) for k, v in out[s]["split"].items()})
    pickle.dump({"fits": out, "simple": new}, open(path + ".simple", "wb"))


if __name__ == "__main__":
    main(sys.argv[1])
