"""Fits the numbers behind fp.model.nfl_box_sim on past games (data.py builds them).

python research/nfl_box_sim/fit.py --write          every season 2015-2025 -> fp/model/nfl_box_sim.json
python research/nfl_box_sim/fit.py --left-out FILE  one set per season, each fitted without it (for compare.py)
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from data import loglinear  # noqa: E402
from fp.ingest.nflverse import RAW  # noqa: E402
from fp.model import nfl_box_sim  # noqa: E402
from fp.teams import norm_team  # noqa: E402

SEASONS = list(range(2015, 2026))
SCRIPT = ["own", "their", "pass_td", "rush_td"]


def kicks() -> pd.DataFrame:
    """Field goals, extra points and 2 point tries per team-game."""
    out = []
    for s in SEASONS + [2026]:
        d = pd.read_csv(RAW / ("stats_team_week_%d.csv" % s), low_memory=False)
        out.append(pd.DataFrame({"season": d["season"], "week": d["week"], "team": d["team"].map(norm_team), "fg": d["fg_made"], "xp": d["pat_made"],
                                 "two": d["passing_2pt_conversions"] + d["rushing_2pt_conversions"]}))
    return pd.concat(out)


def tables() -> tuple:
    """(one row per team-game, one per player-game)."""
    teams, players = [], []
    for g in pickle.loads((HERE / "past.pkl").read_bytes()):
        for k in (0, 1):
            a, b = g["teams"][k], g["teams"][1 - k]
            r, e = a["real"], {s: sum(p["means"][s] for p in a["players"]) for s in a["real"]}
            row = {"game": g["game"], "season": g["season"], "week": g["week"], "side": k, "team": a["team"], "pts": a["score"],
                   "own": (a["score"] - b["dst"]["pts_allowed"]) / 10, "their": (b["score"] - a["dst"]["pts_allowed"]) / 10,
                   "pass_td": r["pass_tds"] - e["pass_tds"], "rush_td": r["rush_tds"] - e["rush_tds"], "returns": a["dst_real"]["def_td"],
                   "safety": a["dst_real"]["safety"], "sacks": b["dst_real"]["sacks"], "e_sacks": b["dst"]["sacks"]}
            row.update(r)
            row.update({"e_" + s: v for s, v in e.items()})
            teams.append(row)
            for p in a["players"]:
                m, x = p["means"], p["real"]
                players.append({"game": g["game"], "side": k, "season": g["season"], "rec": x["rec"], "rec_yds": x["rec_yds"], "rec_tds": x["rec_tds"],
                                "rush_att": x["rush_att"], "rush_yds": x["rush_yds"], "rush_tds": x["rush_tds"], "e_rec": m["rec"], "e_rush_att": m["rush_att"],
                                "per_rec": m["rec_yds"] / max(m["rec"], 1e-9), "per_rush": m["rush_yds"] / max(m["rush_att"], 1e-9)})
    t = pd.DataFrame(teams).merge(kicks(), on=["season", "week", "team"], how="left")
    return t, pd.DataFrame(players)


def fit(t: pd.DataFrame, p: pd.DataFrame) -> Dict:
    t = t.sort_values(["game", "side"]).reset_index(drop=True)
    td = t["pass_tds"] + t["rush_tds"]
    pair = lambda x: np.asarray(x, float).reshape(-1, 2)  # noqa: E731
    out: Dict = {"scores": float(np.corrcoef(pair(t["own"]).T)[0, 1])}
    every = float((td + t["returns"]).sum())
    out["ways"] = [float(td.mean()), float(t["returns"].mean()), float(t["fg"].mean()), float(t["safety"].mean()),
                   float(t["xp"].sum() / every), float(t["two"].sum() / every)]
    share = t["e_pass_tds"] / (t["e_pass_tds"] + t["e_rush_tds"])
    luck = td * share * (1 - share)
    out["pass_share"] = float((((t["pass_tds"] - td * share) ** 2).sum() - luck.sum()) / (luck * (td - 1).clip(lower=0)).sum())
    effect, left = {}, {}
    volume = {"pass_cmp": "pass_att", "rec_yds": "pass_cmp", "rush_yds": "rush_att"}
    real = {"rec_yds": "pass_yds"}
    for name in ("pass_att", "rush_att", "pass_cmp", "rec_yds", "rush_yds", "pass_int", "sacks"):
        col = real.get(name, name)
        y = np.maximum(t[col].to_numpy(float), 0.0)
        base, x = t["e_" + col].to_numpy(float), t[SCRIPT].copy()
        if name == "sacks":
            x = x[["own", "their"]]
        if name == "pass_int":
            base = base * t["pass_att"] / t["e_pass_att"]
        if name in volume:
            many = np.maximum(t[volume[name]] / t["e_" + volume[name]], nfl_box_sim.LEAST_VOLUME)
            base = base * t[volume[name]] / t["e_" + volume[name]]
            x["volume"] = np.log(many)
        base = np.asarray(base, float)
        ok = base > 0
        b = loglinear(y[ok], base[ok], x[ok].to_numpy(float).T)
        effect[name] = [round(float(v), 4) for v in b[1:]] + [0.0] * (5 - (len(b) - 1))
        mu = base * np.exp(b[0] + x.to_numpy(float) @ b[1:])
        left[name] = (y - mu, mu)
    out["effect"] = effect
    # what is left of attempts and carries: how far, and how the four of a game go together
    r = {s: left[s][0] / left[s][1] for s in ("pass_att", "rush_att")}
    extra = {s: float((left[s][0] ** 2 - left[s][1]).sum() / (left[s][1] ** 2).sum()) for s in r}
    out["rush_cv2"] = extra["rush_att"]
    four = np.hstack([np.stack([pair(r["pass_att"])[:, k], pair(r["rush_att"])[:, k]], 1) for k in (0, 1)])
    sd = np.sqrt([extra["pass_att"], extra["rush_att"]] * 2)
    c = (four.T @ four / len(four)) / np.outer(sd, sd)
    c = (c + c[[2, 3, 0, 1]][:, [2, 3, 0, 1]]) / 2      # the two teams are alike
    np.fill_diagonal(c, 1.0)
    out["luck"] = [[round(float(v), 4) for v in row] for row in c]
    # yards of a player who scored, beyond his team's night
    out["td_yards"] = {}
    went = t.set_index(["game", "side"])[SCRIPT + ["pass_cmp", "e_pass_cmp", "rush_att", "e_rush_att"]].add_prefix("t_")
    q = p.join(went, on=["game", "side"])
    for name, n, least in (("rec", "rec", 1.0), ("rush", "rush_att", 2.0)):
        d = q[(q[n] > 0) & (q["e_" + n] > least)]
        vol = "t_pass_cmp", "t_e_pass_cmp"
        if name == "rush":
            vol = "t_rush_att", "t_e_rush_att"
        xs = [d["t_" + s] for s in SCRIPT] + [np.log(np.maximum(d[vol[0]] / d[vol[1]], nfl_box_sim.LEAST_VOLUME)), d[name + "_tds"]]
        b = loglinear(np.maximum(d[name + "_yds"], 0), d[n] * d["per_" + name], xs)
        out["td_yards"][name] = float(b[-1])
        effect[name + "_yds"] = [round(float(v), 4) for v in b[1:-1]]       # the team's part, once the scorer has his
    return json.loads(json.dumps(out), parse_float=lambda s: round(float(s), 4))


def check(sets: Dict[str, Dict]) -> None:
    """Leaving one season out must not change the numbers much."""
    for name in next(iter(sets.values()))["effect"]:
        x = np.array([v["effect"][name] for v in sets.values()])
        print("  %-9s" % name, x.mean(0).round(3), "+-", x.std(0).round(3))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--left-out")
    a = ap.parse_args()
    t, p = tables()
    pick = lambda s: fit(t[t["season"].isin(s)], p[p["season"].isin(s)])  # noqa: E731
    print(json.dumps(pick(SEASONS)))
    if a.write:
        nfl_box_sim.PARAMS_PATH.write_text(json.dumps(pick(SEASONS), indent=1) + "\n", encoding="utf-8")
    if a.left_out:
        years: List[int] = sorted(set(t["season"]))
        sets = {str(y): pick([s for s in SEASONS if s != y]) for y in years}
        check(sets)
        Path(a.left_out).write_text(json.dumps(sets), encoding="utf-8")


if __name__ == "__main__":
    main()
