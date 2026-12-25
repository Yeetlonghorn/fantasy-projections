"""Simulate past games from season-average projections and compare how everything moves together with what really happened."""
import sys, json, time
import numpy as np
from facts import *
from fp.model import nba_box_sim as B
from fp.model.nba_ranges import minutes_sd
from fp import nba_db
def games(a, pick):
    curve = nba_db.DEFAULT_RANGES["minutes"]["props"]
    for g in pick:
        teams, slots = [], []
        for s in (0, 1):
            on = np.flatnonzero((a["exp_min"][g, s] > 0) & (a["minutes"][g, s] > 0))
            e = a["exp_min"][g, s][on]; e = e*241.5/e.sum()
            e = np.minimum(e, 42)
            r = {c: a["r_"+c][g, s][on] for c in ("f2m","fg3m","ftm","oreb","dreb","ast","stl","blk","tov")}
            P = []
            for j in range(len(on)):
                x = {c: r[c][j]*e[j] for c in r}; pts = 2*x["f2m"]+3*x["fg3m"]+x["ftm"]
                P.append({"means": {"pts": pts, "fg3m": x["fg3m"], "reb": x["oreb"]+x["dreb"], "ast": x["ast"], "stl": x["stl"], "blk": x["blk"], "tov": x["tov"]},
                    "minutes": e[j], "minutes_sd": float(minutes_sd(curve, e[j])), "position": None, "three_share": 3*x["fg3m"]/pts, "free_share": x["ftm"]/pts})
            teams.append(P); slots.append(on)
        yield g, teams, slots
def run(a, pick, n, params):
    G = len(pick); X = np.zeros((G, n, 2, 15, 7)); MU = np.zeros((G, 2, 15, 7)); M = np.zeros((G, n, 2, 15)); E = np.zeros((G, 2, 15)); T = np.zeros((G, n, 2)); OT = np.zeros((G, n))
    for i, (g, teams, slots) in enumerate(games(a, pick)):
        r = B.simulate_game(teams, n, int(g), params); OT[i] = r["overtimes"]
        for s in (0, 1):
            T[i, :, s] = r["teams"][s]["pts"]
            for j, sl in enumerate(slots[s]):
                p = r["players"][s][j]; M[i, :, s, sl] = p["minutes"]; E[i, s, sl] = teams[s][j]["minutes"]
                for q, st in enumerate(ST): X[i, :, s, sl, q] = p[st]; MU[i, s, sl, q] = teams[s][j]["means"][st]
    return X, MU, M, E, T, OT

def real(a, pick, MU, E):
    X = stat(a)[pick]; return X, a["minutes"][pick], a["pts"][pick].sum(3-1), a["tmin"][pick].max(2).max(1) > 240
def summary(x, rate, m, e, T, ot):
    out = {}
    for nm, w, base in (("given", (m >= 10) & (e > 0), m), ("unknown", (e >= 12) & (m > 0), e)):
        r = np.where(w[..., None], (x-rate*base[..., None])/np.sqrt(np.maximum(rate*base[..., None], .05)), 0)
        out[nm] = table(r, w)
    mar = np.abs(T[:, 0]-T[:, 1]); dm = m-e
    out["blow"] = np.array([[dm[(((mar>=l)&(mar<h)&~ot)[:, None, None]) & (e>=lo)&(e<hi)&(m>0)].mean() for l,h in ((0,6),(6,12),(12,20),(20,30),(30,90))]+[dm[ot[:, None, None]&(e>=lo)&(e<hi)&(m>0)].mean()] for lo,hi in ((30,50),(24,30),(16,24),(.1,16))])
    return out
if __name__ == "__main__":
    a = dict(np.load("research/box_sim/past.npz")); season = a["season"].max((1, 2))
    rng = np.random.default_rng(1); held = "held" in sys.argv
    ok = np.flatnonzero((season == 2027) if held else (season < 2027)); pick = np.sort(rng.choice(ok, min(len(ok), 1500 if not held else 454), replace=False)); n = 40
    par = json.loads(json.dumps(B.PARAMS))
    for kv in sys.argv[1:]:
        if "=" in kv:
            k, v = kv.split("="); (par["form"] if k in par["form"] else par)[k] = float(v)
    X, MU, M, E, T, OT = run(a, pick, n, par)
    rate = MU/np.maximum(E[..., None], 1e-9)
    rx, rm, rT, rot = real(a, pick, MU, E)
    R = summary(rx, rate, rm, E, rT, rot)
    S = summary(X.reshape(-1, 2, 15, 7), np.repeat(rate, n, 0), M.reshape(-1, 2, 15), np.repeat(E, n, 0), T.reshape(-1, 2), OT.reshape(-1) > 0)
    np.set_printoptions(precision=3, suppress=True, linewidth=150)
    for nm in ("given", "unknown"):
        print("==", nm, "var/mean real", R[nm][3], "sim", S[nm][3])
        for q, part in enumerate(("own", "mate", "opp")):
            print(part, "real | sim"); print(np.hstack([R[nm][q], np.full((7, 1), np.nan), S[nm][q]]))
    print("minutes by margin (rows 30+,24-30,16-24,<16; last col OT) real | sim"); print(np.hstack([R["blow"], np.full((4, 1), np.nan), S["blow"]]).round(1))
    L = T - T.mean(1, keepdims=True); reg = OT == 0; exp = T.mean(1); rl = (rT-exp); 
    print("team pts sd sim %.2f real %.2f | margin %.2f %.2f | total %.2f %.2f | corr %.3f %.3f | OT %.3f %.3f" % (L.std(), rl.std(), (L[...,0]-L[...,1]).std(), (rl[:,0]-rl[:,1]).std(), L.sum(2).std(), rl.sum(1).std(), np.corrcoef(L[...,0].ravel(), L[...,1].ravel())[0,1], np.corrcoef(rl.T)[0,1], (OT>0).mean(), rot.mean()))
    print("within 3 pts sim %.3f real %.3f; 20+ %.3f %.3f" % ((np.abs(T[...,0]-T[...,1])<=3).mean(), (np.abs(rT[:,0]-rT[:,1])<=3).mean(), (np.abs(T[...,0]-T[...,1])>=20).mean(), (np.abs(rT[:,0]-rT[:,1])>=20).mean()))
