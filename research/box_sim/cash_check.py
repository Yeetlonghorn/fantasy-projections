"""Cash % on the uploaded NBA double-ups, every real entry against all the others: three ways of putting a night together."""
from __future__ import annotations
import sys, numpy as np
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path
from fp import db, nba_db, contests
from fp.dfs import contest_ev as ev, ownership, ownership_tuning as ot, cash
from fp.model import nba_backtest as bt, nba_props
from fp.model.simulate import unpack_quantiles
def one(a):
    d, key = a; f, con = db.connect(Path(d+"/fp.db")), nba_db.connect(Path(d+"/nba.db"))
    info = contests.ev_contest(f, key); day = info["date"][:10]
    entries = [dict(r) for r in f.execute("SELECT entry_key, lineup, rank FROM dk_contest_standings WHERE contest_key=? ORDER BY entry_key", (key,))]
    gid = ot.match_slate(con, "nba", info["date"], ot.actual_ownership(f, key)); sl = ownership.slate(con, "nba", gid); run = ev.final_run(con, sl)
    plan = bt._plan(con, day); cons = nba_props.consensus(con, day); Q = {}
    for m in ("alone", "box"):
        ov = {k: nba_db.DEFAULT_SETTINGS[k] for k in ("fill_fit","play_chance","ranges","box_sim")}
        if m == "alone": ov["box_sim"] = None
        Q[m] = {}
        for gs, _e, res in bt.replay(con, day, plan, {}, ov, {}, cons):
            ids = {g[0] for g in gs}; q = dict(res["quantiles"]); b = dict(res["box_inputs"])
            for r in res["fp_rows"]:
                if r[6] in ids and r[0] in q: Q[m][r[0]] = (unpack_quantiles(q[r[0]]), b.get(r[6]))
    out = {}
    for m in ("today", "copula", "box"):
        P = cash.load_players(con, "nba", gid, run); src = Q["alone" if m == "today" else "box"]
        for p in P:
            q, b = src.get(p["player_id"], (None, None)); p["q"], p["box"] = q, (b if m == "box" else None)
        L = ev.field_lineups(entries, "nba", P)
        c = np.zeros(len(L))
        for s in range(3): c += ev.prize_money(cash.slate_draws("nba", P, (gid, run, s), 4000)[0], L, range(len(L)), info["prizes"])["cash"]/3
        out[m] = c
    won = np.array([e["rank"] <= len(info["prizes"]) for e in entries], float)
    return key, day, won, out
if __name__ == "__main__":
    f = db.connect(Path(sys.argv[1]+"/fp.db"))
    keys = [r[0] for r in f.execute("SELECT DISTINCT contest_key FROM dk_contest_standings")]
    keys = [k for k in keys if contests.ev_contest(f, k)["sport"] == "nba"]
    with Pool(8) as p: got = p.map(one, [(sys.argv[1], k) for k in keys])
    tot = defaultdict(list); days = []
    for k, d, w, o in got:
        base = ((w.mean()-w)**2).mean(); days.append(d)
        print(k, d, len(w), "guess %.4f" % base, {m: round(((c-w)**2).mean(), 4) for m, c in o.items()}, "sd of cash%%", {m: round(c.std(), 3) for m, c in o.items()})
        for m, c in o.items(): tot[m].append((base-((c-w)**2).mean())/base)
    for m in tot: print(m, "better than guessing, average of contests: %.1f%%" % (100*np.mean(tot[m])))
    ds = sorted(set(days)); D = np.array([100*np.mean([a-b for a, b, d in zip(tot["box"], tot["today"], days) if d == x]) for x in ds])
    b = np.random.default_rng(0).choice(D, (4000, len(D))).mean(1); print("box minus today, by day", D.round(2), "mean %.2f (%.2f to %.2f)" % (D.mean(), *np.percentile(b, [2.5, 97.5])))
