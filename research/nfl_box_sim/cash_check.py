"""Cash % on the uploaded NFL double-ups, every real entry against all the others: today's method against whole games.

python research/nfl_box_sim/cash_check.py DB SAVED     (DB: a copy of data/fp.db; SAVED: from saved_runs.py)
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fp import contests, db  # noqa: E402
from fp.dfs import cash, contest_ev as ev, ownership, ownership_tuning as ot  # noqa: E402
from fp.model import nfl_box_sim  # noqa: E402
from fp.model.simulate import N_SIMS, describe, unpack_quantiles  # noqa: E402

SEEDS = 5
con = db.connect(sys.argv[1])
games = {g["game"]: g for g in pickle.loads(Path(sys.argv[2]).read_bytes())}
rng = np.random.default_rng(0)
diffs = []
for (key,) in con.execute("SELECT DISTINCT contest_key FROM dk_contest_standings").fetchall():
    info = contests.ev_contest(con, key)
    if info["sport"] != "nfl":
        continue
    entries = [dict(r) for r in con.execute("SELECT entry_key, lineup, rank FROM dk_contest_standings WHERE contest_key=? ORDER BY entry_key", (key,))]
    gid = ot.match_slate(con, "nfl", info["date"], ot.actual_ownership(con, key))
    sl = ownership.slate(con, "nfl", gid)
    run = ev.final_run(con, sl)
    players, rebuilt = ev.load_players(con, sl, run)
    whole = [dict(p) for p in players]
    missing = set()
    for g in {p["game_id"] for p in players}:
        if g not in games:
            missing.add(g)
            continue
        box = nfl_box_sim.pack([{k: t[k] for k in ("team", "implied", "dst", "players")} for t in games[g]["teams"]], 7)
        means = {p["player_id"]: p["means"] for t in games[g]["teams"] for p in t["players"]}
        drawn = nfl_box_sim.player_games(box, N_SIMS)[0]
        for p in whole:
            if p["game_id"] == g and p["q"] is not None:
                p["box"] = box
                if p["player_id"] in drawn:
                    p["q"] = unpack_quantiles(describe(means[p["player_id"]], drawn[p["player_id"]])[0]["dk"]["q"])
    lineups = ev.field_lineups(entries, "nfl", players)
    won = np.array([e["rank"] <= len(info["prizes"]) for e in entries], float)
    out = {}
    for name, who in (("today", players), ("whole", whole)):
        got = [ev.prize_money(cash.slate_draws("nfl", who, (gid, run, s), 4000)[0], lineups, range(len(lineups)), info["prizes"])["cash"] for s in range(SEEDS)]
        out[name] = np.mean(got, 0)
    guess = ((won.mean() - won) ** 2).mean()
    miss = {m: ((c - won) ** 2).mean() for m, c in out.items()}
    diffs.append(100 * (miss["today"] - miss["whole"]) / guess)
    print("%s %s: %d entries, %d games%s%s. Error: guessing %.4f, today %.4f, whole %.4f. Lead over guessing %.2f%% -> %.2f%%. Spread of Cash %% %.3f -> %.3f"
          % (key, info["date"][:10], len(entries), sl["games"], ", simulated again from saved means" if rebuilt else "", (", without %s" % sorted(missing)) if missing else "",
             guess, miss["today"], miss["whole"], 100 * (1 - miss["today"] / guess), 100 * (1 - miss["whole"] / guess), out["today"].std(), out["whole"].std()))
print("whole games minus today, per contest: %s, average %+.2f points" % (np.round(diffs, 2), np.mean(diffs)))
