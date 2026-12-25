"""The site's real game days projected again from the prices before the tip: players simulated alone against whole box scores."""
from __future__ import annotations
import pickle, sys, time
from multiprocessing import Pool
from pathlib import Path
import numpy as np
from fp import nba_db, scorecard
from fp.model import nba_backtest as bt, nba_props, nba_scorecard as sc, nba_simulate, nba_box_sim, together
from fp.dfs import cash
STATS = ["pts","reb","ast","fg3m","stl","blk","tov"]
def day(args):
    db, d = args
    con = nba_db.connect(Path(db)); plan = bt._plan(con, d); left = bt._not_reproducible(con, d, plan); cons = nba_props.consensus(con, d)
    names = {r[0]: r[1] for r in con.execute("SELECT player_id, search_name FROM players")}
    rows, games, secs = [], [], {}
    for name in ("alone", "box"):
        ov = {k: nba_db.DEFAULT_SETTINGS[k] for k in ("fill_fit","play_chance","ranges","box_sim")}
        if name == "alone": ov["box_sim"] = None
        P = {}
        t = time.time()
        for gs, eff, res in bt.replay(con, d, plan, left, ov, {"keep_draws": lambda pid, m, s: P.__setitem__(pid, (m, s))}, cons):
            secs[name] = secs.get(name, 0)+time.time()-t
            q = dict(res["quantiles"])
            for g in gs:
                pr = bt.projected_rows(res, g[0], names)
                found, lft = bt.match_boxes(con.execute("SELECT * FROM box_scores WHERE game_id=?", (g[0],)).fetchall(), pr)
                bad = {b["team"] for b in lft}
                full = {r[0]: r for r in res["fp_rows"]}
                tot, real, team = [], [], []
                copula = []
                for p in pr:
                    pid = p["player_id"]
                    if pid not in P or p["minutes_source"] == "out": continue
                    m, s = P[pid]; n = len(next(iter(s.values()))); dk = nba_simulate.dk_draws(s, n)[0]
                    x = found.get(pid, (None,))[0]; played = x is not None and bool(x["played"])
                    src = "props" if p["minutes_source"].startswith("props") else "fill"
                    known = not (pid not in found and p["team"] in bad) and not (src == "props" and not played)
                    act = bt._actual_dk(x) if played else 0.0
                    from fp.model.simulate import unpack_quantiles
                    qq = unpack_quantiles(q[pid])
                    copula.append({"q": qq, "game_id": g[0], "team": p["team"], "position": full[pid][3], "proj": p["mean"], "k": known})
                    tot.append(dk); real.append(act); team.append(p["team"])
                    if not known: continue
                    at = scorecard.place(qq, act)
                    r = {"sim": name, "day": d, "game": g[0], "pid": pid, "src": src, "act": act, "mean": p["mean"], "at": at, "crps": scorecard.spread_score(qq, act),
                         "wid": float(np.percentile(qq,90)-np.percentile(qq,10)), "dd": float((nba_simulate.dk_draws(s, n)[1] > 0).mean()), "add": sum((x[c] or 0) >= 10 for c in ("pts","reb","ast","stl","blk")) >= 2 if played else False}
                    for c in STATS+["minutes"]:
                        dr = s.get(c) if c != "minutes" else m
                        if dr is None: continue
                        r["c_"+c] = scorecard.part_inside(scorecard.place(dr, (x[c] or 0) if played else 0), .1, .9)
                        r["s_"+c] = scorecard.spread_score(dr[:800], (x[c] or 0) if played else 0)
                        lst = cons.get((pid, c))
                        if lst and c in STATS:
                            r["o_"+c] = [(float((dr > l).mean()/max(((dr > l)|(dr < l)).mean(),1e-9)), pp) for l, pp in lst["quotes"].values()]
                    rows.append(r)
                k = [i for i, c in enumerate(copula) if c["k"]]
                if name == "alone":
                    dr = cash.player_draws(np.array([c["q"] for c in copula]), 5000, np.random.default_rng(1)); dr = together.move_together("nba", copula, dr, seed=1)
                else: dr = np.array(tot)
                A = np.array(real); T = np.array(team)
                e = {"sim": name, "day": d, "gid": g[0]}
                for nm, idx in [("game", k)]+[("t"+str(i), [j for j in k if T[j] == t]) for i, t in enumerate(sorted(set(T)))]:
                    ds = dr[idx].sum(0); e[nm] = (scorecard.place(ds, A[idx].sum()), scorecard.spread_score(ds[:1500], A[idx].sum()), float(ds.std()))
                games.append(e)
            P.clear(); t = time.time()
    return rows, games, secs
if __name__ == "__main__":
    db, out = sys.argv[1:3]
    con = nba_db.connect(Path(db)); days = [r[0] for r in con.execute("SELECT game_day FROM backtest_days WHERE variant='live' ORDER BY 1")]
    with Pool(8) as p: got = p.map(day, [(db, d) for d in days], chunksize=1)
    pickle.dump(got, open(out, "wb")); print({d: {k: round(v, 1) for k, v in g[2].items()} for d, g in zip(days, got)})
