"""Prints what compare.py saved: today's method against whole games, 95% ranges by drawing the games again.

python research/nfl_box_sim/report.py [FILE]
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtri

DRAWS = 2000


def ranges(per_game: np.ndarray, weight: np.ndarray, rng) -> tuple:
    """Average of sums/weights by game with its 95% range."""
    n = len(weight)
    pick = rng.integers(n, size=(DRAWS, n))
    b = per_game[pick].sum(1) / weight[pick].sum(1)
    return per_game.sum() / weight.sum(), *np.percentile(b, [2.5, 97.5])


def closer(d: pd.DataFrame, rng) -> str:
    """How much further from the real share whole games are than today, in percentage points (above 0 = whole games worse)."""
    g = d.groupby("game")[["real", "old", "new"]].sum().to_numpy(float)
    n = d.groupby("game").size().to_numpy(float)
    pick = rng.integers(len(n), size=(DRAWS, len(n)))
    of = lambda x, w: 100 * (np.abs(x[..., 2] - x[..., 0]) - np.abs(x[..., 1] - x[..., 0])) / w  # noqa: E731
    return "%+.2f (%+.2f to %+.2f)" % (of(g.sum(0), n.sum()), *np.percentile(of(g[pick].sum(1), n[pick].sum(1)), [2.5, 97.5]))


def show(name, d: pd.DataFrame, col, rng, scale=100.0):
    g = d.groupby("game")[col].agg(["sum", "size"])
    m, lo, hi = ranges(g["sum"].to_numpy(float), g["size"].to_numpy(float), rng)
    return "%s %.2f (%.2f to %.2f)" % (name, m * scale, lo * scale, hi * scale)


def main(path) -> None:
    res = pickle.loads(Path(path).read_bytes())
    rng = np.random.default_rng(0)
    P = pd.DataFrame([dict(p, game=g["game"], season=g["season"]) for g in res for p in g["players"]])
    S = pd.DataFrame([dict(p, game=g["game"], season=g["season"]) for g in res for p in g["sums"]])
    print("%d games, %d player-games" % (len(res), len(P)))
    # 1. do big games come together? Each real result is placed among results of the same position and size first, so
    # that only the coming together is judged, not anybody's own range
    level = P.groupby("position")["proj"].transform(lambda x: pd.qcut(x.rank(method="first"), 5, labels=False))
    P["v"] = P.groupby(["position", level])["u_old"].rank(method="first")
    P["v"] = (P["v"] - .5) / P.groupby(["position", level])["v"].transform("size")
    v = {(a, b): c for a, b, c in zip(P["game"], P["i"], P["v"])}
    rows = []
    zs = []
    for g in res:
        for s in g["stacks"]:
            u = np.array([v[g["game"], i] for i in s["idx"]])
            zs.append(ndtri(u))
            sets = ([0, 1], [0, 1, 2], [0, 1, 2, 3], [0, 3])
            for c, who in enumerate(sets):
                for k, q in enumerate((.7, .8, .9)):
                    rows.append({"game": g["game"], "c": c, "q": q, "real": float((u[who] > q).all()), "old": s["old"][c][k], "new": s["new"][c][k]})
    T = pd.DataFrame(rows)
    names = ["QB + his top receiver", "QB + 2 receivers", "QB + 2 receivers + opposing receiver", "QB + opposing receiver"]
    print("\nHow often ALL of them are in their own top 30 / 20 / 10%% of games, in %% of %d stacks" % len(zs))
    for (c, q), d in T.groupby(["c", "q"]):
        print("  %-38s top %2.0f%%: %s | today %.2f | whole %.2f | alone %.2f | whole further off than today by %s" % (
            names[c], 100 * (1 - q), show("real", d, "real", rng), 100 * d["old"].mean(), 100 * d["new"].mean(), 100 * (1 - q) ** [2, 3, 4, 2][c], closer(d, np.random.default_rng(1))))
    print("  average correlation QB, WR a, WR b, opp WR: real"); print(np.corrcoef(np.array(zs).T).round(3))
    for m in ("old", "new"):
        print("  ", m); print(np.mean([s["r_" + m] for g in res for s in g["stacks"]], 0).round(3))
    # 2. added-up scores
    print("\nReal totals on the simulated totals")
    for kind, d in S.groupby("kind"):
        print(" ", kind, len(d), "average real %.1f, simulated %.1f / %.1f; spread %.1f / %.1f; miss sd %.1f" % (
            d.real.mean(), d.mean_old.mean(), d.mean_new.mean(), np.sqrt((d.sd_old ** 2).mean()), np.sqrt((d.sd_new ** 2).mean()), (d.real - d.mean_old).std()))
        for m in ("old", "new"):
            u = d["u_" + m]
            print("    %-4s" % m, show("middle 80%:", d.assign(x=(u > .1) & (u < .9)), "x", rng), "|", show("over 90%:", d.assign(x=u > .9), "x", rng),
                  "|", show("over 95%:", d.assign(x=u > .95), "x", rng), "|", show("over 99%:", d.assign(x=u > .99), "x", rng))
        d = d.assign(x=d.crps_old - d.crps_new)
        print("    whole games better by", show("", d, "x", rng, 100 / d.crps_old.mean()), "% of the score")
    # 3. single players
    print("\nSingle players")
    for pos, d in list(P[P.proj >= 3].groupby("position")) + [("all 3+", P[(P.proj >= 3) & (P.position != "DST")]), ("all 10+", P[(P.proj >= 10) & (P.position != "DST")])]:
        d = d.assign(x=d.crps_old - d.crps_new, a=(d.u_old > .1) & (d.u_old < .9), b=(d.u_new > .1) & (d.u_new < .9), c=d.u_old > .9, e=d.u_new > .9,
                     f=d.u_old > .99, h=d.u_new > .99, md=d.u_old < .5, me=d.u_new < .5)
        print("  %-7s n %5d  in Floor to Ceiling %.1f -> %.1f  over Ceiling %.1f -> %.1f  over top 1%% %.2f -> %.2f  under Median %.1f -> %.1f  sd %.2f -> %.2f  mean moves %+.3f (most %.2f)  better by %s %%" % (
            (pos, len(d)) + tuple(100 * d[c].mean() for c in "ab") + tuple(100 * d[c].mean() for c in "ce") + tuple(100 * d[c].mean() for c in "fh") +
            tuple(100 * d[c].mean() for c in ("md", "me")) + (d.sd_old.mean(), d.sd_new.mean(), (d.mean_new - d.mean_old).mean(), (d.mean_new - d.mean_old).abs().max(),
                                                               show("", d, "x", rng, 100 / d.crps_old.mean()))))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("compare.pkl"))
