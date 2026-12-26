"""This season's saved projections, from real betting lines, as games for compare.py: each game's last run before kickoff.

python research/nfl_box_sim/saved_runs.py DB OUT     (DB: a copy of data/fp.db)
"""
from __future__ import annotations

import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fp import db  # noqa: E402
from fp.markets import PROJECTED_STATS  # noqa: E402
from fp.model import dst, nfl_ranges, nfl_scorecard as sc  # noqa: E402

con = db.connect(sys.argv[1])
gsis = dict(con.execute("SELECT gsis_id, player_id FROM players WHERE gsis_id IS NOT NULL").fetchall())
out = []
for season, week in con.execute("SELECT DISTINCT season, week FROM projection_runs ORDER BY 1, 2").fetchall():
    w = sc.Week(season, week)
    games = {g: x for g, x in sc._games(con, w).items() if x["final"]}
    ranges = nfl_ranges.NflRanges(con, season, week, gsis)
    results = sc._results(con, w, gsis)
    past = defaultdict(dict)
    for gid, run in sorted(sc._runs(con, w, games).items()):
        players = sc._projected(con, run, gid)
        sc._add_zeros(con, w, players, results, past)
        made = players[0]["made"]
        score = dict(con.execute("SELECT team, points_for FROM team_week_stats WHERE season=? AND week=?", w).fetchall())
        defense = {r["player_id"]: {} for r in con.execute("SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=? AND scoring='dk' AND position='DST'", (run, gid))}
        for t in defense:
            defense[t] = dict(con.execute("SELECT stat, mean FROM stat_projections WHERE run_id=? AND player_id=?", (run, t)).fetchall())
        teams = []
        for t in (games[gid]["away"], games[gid]["home"]):
            other = games[gid]["home"] if t == games[gid]["away"] else games[gid]["away"]
            if t not in defense or other not in defense or score.get(t) is None:
                break
            saved = con.execute("SELECT inputs FROM sim_inputs WHERE run_id=? AND player_id=?", (made, other)).fetchone()
            implied = json.loads(saved[0])["opp_implied"] if saved else defense[other]["pts_allowed"] - dst.params()["pa"]["offset"]
            rows = []
            for p in players:
                if p["team"] != t or not sc._plays(p):
                    continue
                x = results.get(p["player_id"])
                rows.append({"player_id": p["player_id"], "name": p["name"], "position": p["position"], "means": p["means"],
                             "ranges": ranges.for_player(p["player_id"], p["position"]), "dk": None if x is None else float(x["dk_pts"] if "dk_pts" in x else 0.0),
                             "real": None if x is None else {s: float(x[s]) for s in PROJECTED_STATS}})
            teams.append({"team": t, "implied": implied, "score": score[t], "players": rows, "dst": defense[t], "dst_real": None, "real": None})
        if len(teams) == 2:
            out.append({"game": gid, "season": season, "week": week, "teams": teams})
Path(sys.argv[2]).write_bytes(pickle.dumps(out))
print(len(out), "games", {w: sum(g["week"] == w for g in out) for w in sorted({g["week"] for g in out})})
