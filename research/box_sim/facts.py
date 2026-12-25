"""How the numbers of one box score move together: the same table for real games and simulated ones."""
from __future__ import annotations
import numpy as np
ST = ["pts","fg3m","reb","ast","stl","blk","tov"]
def arrays(d):
    """frame -> dict of [game, side, slot] arrays; games with both teams, up to 15 players a side."""
    d = d.copy()
    d["gi"] = d.groupby("game", sort=False).ngroup()
    d["side"] = d.groupby("game")["team"].transform(lambda s: (s != s.iloc[0]).astype(int))
    d["slot"] = d.sort_values("exp_min", ascending=False).groupby(["gi","side"]).cumcount()
    d = d[d.slot < 15]
    shape = (d.gi.max()+1, 2, 15)
    out = {}
    for c in d.columns:
        if d[c].dtype.kind in "if" and c not in ("gi","side","slot"):
            a = np.zeros(shape); a[d.gi, d.side, d.slot] = d[c]; out[c] = a
    return out
def table(res, w):
    """res [game, 2, slot, stat] standardized misses, w mask. -> own, mate, opp correlation tables [7,7]."""
    r = np.where(w[..., None], res, 0.0)
    own = np.einsum("gstk,gstl->kl", r, r)
    team = r.sum(2)
    tt = np.einsum("gsk,gsl->kl", team, team)
    op = np.einsum("gk,gl->kl", team[:, 0], team[:, 1]); op = op + op.T
    n = w.sum(2)
    N, P, O = w.sum(), (n*(n-1)).sum(), 2*(n[:, 0]*n[:, 1]).sum()
    sd = np.sqrt(np.diag(own)/N)
    s = np.outer(sd, sd)
    return own/N/s, (tt-own)/P/s, op/O/s, sd**2
def show(name, t):
    print(name); print("      "+" ".join("%6s"%s for s in ST))
    for s, row in zip(ST, t): print("%5s "%s+" ".join("%6.3f"%x for x in row))
def residuals(x, mu, w):
    r = np.where(w[..., None], (x-mu)/np.sqrt(np.maximum(mu, .05)), 0.0)
    return r - np.where(w[..., None], r.sum((0,1,2))/w.sum(), 0.0)
def stat(a, pre=""):
    if pre: f2, f3, ft, rb = a["r_f2m"], a["r_fg3m"], a["r_ftm"], a["r_oreb"]+a["r_dreb"]
    else: f2, f3, ft, rb = a["f2m"], a["fg3m"], a["ftm"], a["oreb"]+a["dreb"]
    return np.stack([2*f2+3*f3+ft, f3, rb]+[a[("r_" if pre else "")+c] for c in ("ast","stl","blk","tov")], -1)
if __name__ == "__main__":
    from data import load
    d, _ = load(); a = arrays(d)
    np.savez_compressed("research/box_sim/past.npz", **a)
    x, rate, m, e = stat(a), stat(a, "r"), a["minutes"], a["exp_min"]
    w = (m >= 10) & (a["ngames"] >= 15)
    own, mate, opp, v = table(residuals(x, rate*m[..., None], w), w)
    print("GIVEN REAL MINUTES; variance/mean", v.round(3)); show("own", own); show("mate", mate); show("opp", opp)
    w = (e >= 12) & (m > 0) & (a["ngames"] >= 15)
    own, mate, opp, v = table(residuals(x, rate*e[..., None], w), w)
    print("MINUTES UNKNOWN", v.round(3)); show("own", own); show("mate", mate); show("opp", opp)
    # minutes
    reg = (a["tmin"].max(2).max(1) == 240)
    dm = np.where((e > 0) & (m > 0), m-e, 0)
    for nm, lo, hi in (("30+",30,50),("24-30",24,30),("16-24",16,24),("0-16",0,16)):
        k = (e>=lo)&(e<hi)&(m>0)
        mar = np.abs(a["home_score"].max((1,2))-a["away_score"].max((1,2)))
        out=[]
        for l,h in ((0,6),(6,12),(12,20),(20,30),(30,80)):
            g=((mar>=l)&(mar<h)&reg)[:,None,None]&k; out.append("%5.1f"%dm[g].mean())
        ot=(~reg)[:,None,None]&k
        print(nm,"minutes vs expected by final margin",out,"OT %5.1f"%dm[ot].mean(), "sd %.1f"%dm[k].std())
