"""Past NFL games with a stand-in projection for every player (no old prop lines exist).

Expected = the average of the player's 4 games either side, moved for this game's closing line against the lines of
those games, then made to add up to the team as the live projections do (receivers = quarterback, touchdowns = the
team's implied points). It looks at later games too, so it says nothing about how good projections are: it only gives
both simulations the same fair starting point. A player needs 4 such games; the rest of a team is left unnamed.

python research/nfl_box_sim/data.py  ->  research/nfl_box_sim/past.pkl (not kept in git)
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fp.ingest.nflverse import PLAYER_COLS, RAW, player_rows  # noqa: E402
from fp.model import dst, dst_fit, nfl_ranges  # noqa: E402
from fp.model.scoring import game_points  # noqa: E402
from fp.model.together_fit import surrounding  # noqa: E402
from fp.model.usage import CATCH, FUM_PER_TOUCH, REC_TD, RUSH_TD, YPC, YPT  # noqa: E402
from fp.teams import norm_team  # noqa: E402

OUT = Path(__file__).with_name("past.pkl")
SEASONS = list(range(2015, 2027))
STATS = ["pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int", "rush_att", "rush_yds", "rush_tds", "targets", "rec",
         "rec_yds", "rec_tds", "fumbles_lost", "two_pt"]
POS = ("QB", "RB", "WR", "TE")


def players() -> pd.DataFrame:
    cols = [c.strip() for c in PLAYER_COLS.split(",")]
    frames = [pd.DataFrame(player_rows(pd.read_csv(RAW / ("stats_player_week_%d.csv" % s), low_memory=False)), columns=cols)
              for s in SEASONS]
    d = pd.concat(frames)
    d = d.rename(columns={"gsis_id": "player"}).drop(columns="player_id")
    return d[["season", "week", "player", "name", "position", "team", "opp", "dk_pts"] + STATS]


def loglinear(y, base, xs) -> np.ndarray:
    """b of y ~ Poisson(base x exp(b0 + b x)), by Newton steps; an answer that has not settled is an error. (The BFGS of
    fp.model.dst_fit overflows on some of these fits and then stops far from the answer.)"""
    y, base = np.asarray(y, float), np.maximum(np.asarray(base, float), 1e-9)
    a = np.column_stack([np.ones(len(y))] + [np.asarray(x, float) for x in xs])
    b = np.zeros(a.shape[1])
    b[0] = np.log(y.sum() / base.sum())
    for _ in range(50):
        mu = base * np.exp(a @ b)
        step = np.linalg.solve(a.T @ (a * mu[:, None]), a.T @ (y - mu))
        b += np.clip(step, -0.5, 0.5)
        if np.abs(step).max() < 1e-9:
            return b
    raise RuntimeError("the fit did not settle")


def build() -> list:
    d = players()
    dd = dst_fit.build_dataset(SEASONS)
    dd["score"] = 0.0
    d = d.merge(dd[["season", "week", "team", "implied", "opp_implied"]], on=["season", "week", "team"])
    d = d.sort_values(["season", "week"], kind="stable").reset_index(drop=True)
    team = d.groupby(["season", "week", "team"])[STATS].sum().reset_index()
    team = team.merge(dd, on=["season", "week", "team"])
    for s in STATS + ["implied", "opp_implied"]:
        d["e_" + s] = surrounding(d, s, 4, 4)
    d = d[d["position"].isin(POS)]
    d["n"] = 6.0
    ok = d["e_pass_att"].notna()
    # rates pulled toward the position, as in fp.model.usage
    p = d["position"]
    g = lambda t: p.map(t).fillna(0.0)  # noqa: E731
    k, n = 30.0, 7.0
    d["e_rec"] = np.maximum(d["e_targets"], 1e-9) * (n * d["e_rec"] + k / 3 * g(CATCH)) / (n * d["e_targets"] + k / 3)
    d["e_rec_yds"] = d["e_targets"] * (n * d["e_rec_yds"] + k / 3 * g(YPT)) / (n * d["e_targets"] + k / 3)
    d["e_rec_tds"] = d["e_targets"] * (n * d["e_rec_tds"] + 2 * k * g(REC_TD)) / (n * d["e_targets"] + 2 * k)
    d["e_rush_yds"] = d["e_rush_att"] * (n * d["e_rush_yds"] + k / 3 * g(YPC)) / (n * d["e_rush_att"] + k / 3)
    d["e_rush_tds"] = d["e_rush_att"] * (n * d["e_rush_tds"] + 2 * k * g(RUSH_TD)) / (n * d["e_rush_att"] + 2 * k)
    qb = ok & (p == "QB") & (d["e_pass_att"] >= 15)
    d["rank"] = d[qb].groupby(["season", "week", "team"])["e_pass_att"].rank(method="first", ascending=False)
    d["starter"] = d["rank"] == 1
    # the line's effect on the starter's passing, on everyone's rushing and on the team's touchdowns
    x1, x2 = d["implied"] - d["e_implied"], d["opp_implied"] - d["e_opp_implied"]
    q = d["starter"]
    b = {}
    for s in ("pass_att", "pass_cmp", "pass_yds"):
        b[s] = loglinear(d.loc[q, s], d.loc[q, "e_" + s], [x1[q], x2[q]])
    r = ok & (p != "QB") & (d["e_rush_att"] >= 5)
    for s in ("rush_att", "rush_yds"):
        b[s] = loglinear(np.maximum(d.loc[r, s], 0), d.loc[r, "e_" + s], [x1[r], x2[r]])
    team["off_td"] = team["pass_tds"] + team["rush_tds"]
    btd = np.polyfit(team["implied"], team["off_td"], 1)
    # share of the team's receiving and rushing that the named players really had, by what they usually have
    lift = lambda s: np.exp(b[s][0] + b[s][1] * x1 + b[s][2] * x2)  # noqa: E731
    for s in ("pass_att", "pass_cmp", "pass_yds"):
        d["m_" + s] = np.where(q, d["e_" + s] * lift(s), 0.0)
    d["m_pass_int"] = np.where(q, d["m_pass_att"] * .0235, 0.0)
    for s, by in (("rush_att", "rush_att"), ("rush_yds", "rush_yds"), ("rush_tds", "rush_att"), ("targets", "pass_att"),
                  ("rec", "pass_cmp"), ("rec_yds", "pass_yds"), ("rec_tds", "pass_yds")):
        lf = np.where((p == "QB") & (by[:4] == "rush"), 1.0, lift(by))
        d["m_" + s] = np.maximum(d["e_" + s], 0.0) * lf
    keep = d[ok & ((p != "QB") | q)].copy()
    tm = keep.groupby(["season", "week", "team"])
    has_qb = tm["starter"].transform("any")
    keep = keep[has_qb].copy()
    tm = keep.groupby(["season", "week", "team"])
    sums = {}
    for s, whole in (("rec", "pass_cmp"), ("rec_yds", "pass_yds"), ("targets", "pass_att")):
        t = tm["m_" + whole].transform("sum") * (.955 if s == "targets" else 1.0)
        mine = tm["m_" + s].transform("sum")
        real, all_ = tm[s].transform("sum"), tm[whole].transform("sum")
        ratio = np.minimum(mine / t, 1.15)
        first = ~keep.duplicated(["season", "week", "team"])
        fit = np.polyfit(ratio[first], (real / np.maximum(all_, 1))[first].clip(0, 1.2), 1)
        want = np.clip(np.polyval(fit, ratio), .3, 1.0)
        keep["m_" + s] *= want * t / np.maximum(mine, 1e-9)
        sums[s] = fit.round(3)
    # touchdowns: the team's, by the line; passing and rushing as its players usually split them
    tot = tm["m_rec_tds"].transform("sum") + tm["m_rush_tds"].transform("sum")
    cover = np.clip(tm["m_rec"].transform("sum") / tm["m_pass_cmp"].transform("sum"), .3, 1.0)
    want = np.polyval(btd, keep["implied"])
    f = want * (.5 + .5 * cover) / tot
    keep["m_rec_tds"] *= f
    keep["m_rush_tds"] *= f
    keep["m_pass_tds"] = np.where(keep["starter"], tm["m_rec_tds"].transform("sum") / cover, 0.0)
    touches = keep["m_rush_att"] + keep["m_rec"] + keep["m_pass_att"]
    keep["m_fumbles_lost"] = touches * keep["position"].map(FUM_PER_TOUCH)
    keep["m_two_pt"] = np.where(keep["starter"], .04, 0) + .07 * (keep["m_rec_tds"] + keep["m_rush_tds"]) / want
    print("line effects", {k_: v.round(4).tolist() for k_, v in b.items()}, "td", btd.round(3), "named share", sums)
    cfg = nfl_ranges.params()
    info = {(r_["season"], r_["week"], r_["team"]): r_ for r_ in team.to_dict("records")}
    games = pd.read_csv(RAW / "nflverse_games.csv", low_memory=False)
    ppl = {key: t for key, t in keep.groupby(["season", "week", "team"])}
    out = []
    for gm in games[games["season"].isin(SEASONS) & games["home_score"].notna()].to_dict("records"):
        sides = []
        for t, pts in ((norm_team(gm["away_team"]), gm["away_score"]), (norm_team(gm["home_team"]), gm["home_score"])):
            key = (int(gm["season"]), int(gm["week"]), t)
            if key not in ppl or key not in info:
                break
            i = info[key]
            rows = []
            for x in ppl[key].to_dict("records"):
                means = {s: float(x["m_" + s]) for s in STATS}
                real = {s: float(x[s]) for s in STATS}
                rows.append({"player_id": x["player"], "name": x["name"], "position": x["position"], "means": means,
                             "ranges": {grp: {
                                 "volume": None if grp not in cfg["volume"] else
                                 (cfg["volume"][grp]["position"].get(x["position"], 1.0), cfg["volume"][grp]["phi"], cfg["volume"][grp]["tau"]),
                                 "shape": None if grp not in cfg["yards"] else
                                 cfg["yards"][grp]["shape"] / cfg["yards"][grp]["position"].get(x["position"], 1.0)}
                                 for grp in nfl_ranges.GROUPS}, "real": real, "dk": game_points(real, "dk")})
            ctx = {"implied": i["implied"], "opp_implied": i["opp_implied"]}
            dm = dst.dst_means(ctx)
            dreal = {"sacks": i["sacks"], "def_int": i["def_int"], "fum_rec": i["fum_rec"], "def_td": i["def_td"],
                     "safety": i["safety"], "blocked_kick": i["blocked_kick"], "pts_allowed": i["pa"]}
            sides.append({"team": t, "implied": i["implied"], "score": float(pts), "players": rows,
                          "real": {s: float(i[s]) for s in STATS}, "dst": dm, "dst_real": dreal})
        if len(sides) == 2:
            out.append({"game": gm["game_id"], "season": int(gm["season"]), "week": int(gm["week"]), "teams": sides})
    return out


if __name__ == "__main__":
    res = build()
    OUT.write_bytes(pickle.dumps(res))
    print(len(res), "games", pd.Series([g["season"] for g in res]).value_counts().sort_index().to_dict())
    rows = [(p["position"], *[p["means"][s] for s in STATS], *[p["real"][s] for s in STATS]) for g in res for t in g["teams"] for p in t["players"]]
    f = pd.DataFrame(rows, columns=["pos"] + STATS + ["r_" + s for s in STATS])
    pd.set_option("display.width", 200)
    print(f.groupby("pos").mean().T.round(3))
