"""PROTOTYPE, evidence only: where the gain of nba_play_chance.py comes from. Fitted on the other seasons, scored on 2026.

    python prototypes/nba_play_chance_ablation.py REPLAY.pkl
"""
from __future__ import annotations

import pickle
import sys

import numpy as np

import nba_play_chance as pc
from fp.model import nba_fill_fit

TEST = 2026


def main(path):
    z = pickle.load(open(path, "rb"))
    d, m = z["d"], z["fits"][TEST]
    tr, te = pc.subset(d, d["season"] != TEST), pc.subset(d, d["season"] == TEST)
    g, y = te["game"][te["case"]], te["y"]
    ytr = (tr["y"] > 0).astype(float)
    now = {"tr": pc.current(tr, m["current"]), "te": pc.current(te, m["current"])}
    X = {k: pc.design(x, m["chance"]["rate"], now[k], pc.if_plays(x, m["current"])) for k, x in (("tr", tr), ("te", te))}

    def chance(drop):
        keep = [i for i, f in enumerate(pc.FEATURES) if f not in drop]
        b = pc.logit_fit(X["tr"][:, keep], ytr)
        return pc.sig(X["tr"][:, keep], b), pc.sig(X["te"][:, keep], b)

    def run(name, ptr, pte):
        q = pc.fit_split(tr, ptr)
        pc.versus(pc.split_minutes(te, q, pte), now["te"], y, g, name)
    sets = {"full chance model": (), "without box-score listing": ("listed_rate", "listed_last"),
            "without listing and who-is-out": ("listed_rate", "listed_last", "gone_same", "gone_all", "back_same",
                                               "n_avail", "need", "ahead")}
    for name, drop in sets.items():
        a, b = chance(drop)
        pc.chance_report(b, (y > 0).astype(float), g, name)
        run(name, a, b)
    s = m["simple"]
    run("chance from current minutes alone", pc.sig(pc.simple_design(now["tr"], tr["starts"]), s),
        pc.sig(pc.simple_design(now["te"], te["starts"]), s))
    # no split: the current number times chance^a, one extra number
    a, b = chance(())
    grid = [(float(((nba_fill_fit.split(tr, now["tr"] ** p * a ** c, pc._mix(tr, m["current"]), 0.0, 1.0)
                     - tr["y"]) ** 2).mean()), p, c) for p in (.4, .6, .8, 1.) for c in (0., .25, .5, .75, 1.)]
    _, p, c = min(grid)
    pc.versus(nba_fill_fit.split(te, now["te"] ** p * b ** c, pc._mix(te, m["current"]), 0.0, 1.0), now["te"], y, g,
              "current^%.1f x chance^%.2f" % (p, c))


if __name__ == "__main__":
    main(sys.argv[1])
