import pickle, sys, numpy as np, pandas as pd
from fp import scorecard as sc
got = pickle.load(open(sys.argv[1], "rb")); R = pd.DataFrame([r for g in got for r in g[0]]); G = pd.DataFrame([r for g in got for r in g[1]])
rng = np.random.default_rng(0); days = sorted(R.day.unique()); W = rng.multinomial(len(days), [1/len(days)]*len(days), 2000)
def est(v, d, base=None):
    num = pd.Series(np.asarray(v, float)).groupby(np.asarray(d)).sum().reindex(days).fillna(0).to_numpy(); den = (pd.Series(np.ones(len(v)) if base is None else np.asarray(base, float)).groupby(np.asarray(d)).sum().reindex(days).fillna(0)).to_numpy()
    b = (W@num)/(W@den); return "%6.1f (%.1f to %.1f)" % (100*num.sum()/den.sum(), *(100*np.percentile(b, [2.5, 97.5])))
for src in ("props", "fill"):
    a, b = [R[(R.sim == s) & (R.src == src)].set_index(["day", "pid"]).sort_index() for s in ("alone", "box")]
    print("==", src, len(a), len(b))
    for nm, lo, hi in (("floor-ceil", .1, .9), ("under floor", 0, .1), ("over ceil", .9, 1), ("under med", 0, .5), ("mid half", .25, .75), ("low 2%", 0, .02), ("top 2%", .98, 1)):
        print("%-12s alone %s | box %s" % (nm, *(est([sc.part_inside(t, lo, hi) for t in x["at"]], x.index.get_level_values(0)) for x in (a, b))))
    d = a.index.get_level_values(0)
    print("score gain of box", est(a.crps-b.crps, d, a.crps), "| width %.1f %.1f | mean %.2f %.2f | dd sim %.3f %.3f real %.3f" % (a.wid.mean(), b.wid.mean(), a["mean"].mean(), b["mean"].mean(), a.dd.mean(), b.dd.mean(), a["add"].mean()))
    for c in ["minutes", "pts", "reb", "ast", "fg3m", "stl", "blk", "tov"]:
        k = a["c_"+c].notna() & b["c_"+c].notna()
        print("  %-8s middle80 alone %s | box %s | score gain %s" % (c, est(a["c_"+c][k], d[k]), est(b["c_"+c][k], d[k]), est((a["s_"+c]-b["s_"+c])[k], d[k], a["s_"+c][k])))
    if src == "props":
        for c in ["pts", "reb", "ast", "fg3m", "stl", "blk"]:
            v = [np.mean([o-p for x in y["o_"+c].dropna() for o, p in x])*100 for y in (a, b)]; print("   over chance minus price, points: %s alone %.2f box %.2f" % (c, *v))
for nm in ("game", "team"):
    out = []
    for s in ("alone", "box"):
        g = G[G.sim == s]; L = [(x, d) for x, d in zip(g.game if False else g["game"], g.day)] if False else None
        v = [(x, d) for col in (["t0", "t1"] if nm == "team" else ["game_"]) for x, d in zip(g[col] if col in g else g["game"], g.day)]
        out.append(v)
    print(nm, "totals middle80", *(est([sc.part_inside(x[0], .1, .9) for x, _ in v], [d for _, d in v]) for v in out), "score gain", est([x[1]-y[1] for (x, _), (y, _) in zip(*out)], [d for _, d in out[0]], [x[1] for x, _ in out[0]]), "sd", [round(np.mean([x[2] for x, _ in v]), 1) for v in out])
