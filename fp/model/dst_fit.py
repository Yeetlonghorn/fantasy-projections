"""DST parameters fitted on nflverse history (ADR 0021). Writes fp/model/dst_params.json, which fp.model.dst reads.

Data: every REG+POST team-game of FIT_SEASONS with a closing line (nflverse games.csv: spread_line, total_line ->
implied points per side = total/2 +- spread/2), its defensive stats (nflverse stats_team_week, through the same
`team_rows` the database is filled with) and the history the live model would have seen before it
(`fp.model.team.team_history` on an in-memory copy of team_week_stats: last 6 games, this season and last).

Fitted:
  * sacks / def_int / fum_rec means: Poisson regressions, log mu = const + opp_implied x (opp implied - 22.5)
    + margin x (own implied - opp implied) + own x (own 6-game avg - league) + opp x (opponent's 6-game avg
    allowed - league). Each stat keeps only the terms in FEATURES (chosen on 2015-22 -> 2023-25 deviance).
  * def_td = per_int x INTs + per_fr x fumble recoveries + other (return / blocked-kick TDs): identity-link Poisson
    on realized counts, so the market's INT number moves TDs too.
  * bad_day: per stat k in mean x exp(k x (points allowed - implied)) (offset by the fitted mean), the drop in
    splash plays on days the defense gets scored on.
  * points allowed: the historical (implied, actual) pairs; live, a Gaussian kernel (PA_BANDWIDTH) on implied
    gives the shape (real scores pile on 3/7/10/13/14/17/20/24/27), exponentially tilted so its mean = implied +
    the historical offset (lines sit a little under the mean score).
  * safety, blocked_kick (punt + FG + PAT blocks): league rates.

Evaluation: leave-one-season-out, refitting everything without the season, against the v1 constants (OLD_*):
expected DK points (model INTs on both sides) MSE (a mean's loss) / MAE / bias, Poisson deviance per stat, PA tier log loss.
CLI: python -m fp.model.dst_fit [--write]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from scipy import optimize

from fp.db import SCHEMA
from fp.ingest.nflverse import BASE, GAMES_URL, RAW, SEASON_TYPES, _csv, team_rows
from fp.model.scoring import dst_points_allowed
from fp.model.team import team_history
from fp.teams import norm_team

PARAMS_PATH = Path(__file__).with_name("dst_params.json")
FIT_SEASONS = list(range(2015, 2026))   # 2015: PAT moved back (score shapes change); +1 season before for history
PA_BANDWIDTH = 2.5
MAX_SCORE = 80
BASE_IMPLIED = 22.5
# stat -> (row column, own history key, opponent history key, terms used)
STATS = {
    "sacks": ("sacks", "sacks", "sacks_taken", ["opp_implied", "own", "opp"]),
    "def_int": ("def_int", "def_int", "int_thrown", ["opp_implied", "margin", "own", "opp"]),
    "fum_rec": ("fumbles_rec", "fumbles_rec", "fum_lost", ["opp_implied"]),
}
TERMS = ["opp_implied", "margin", "own", "opp"]
TW_COLS = ("season,week,team,opp,points_for,points_against,pass_att,rush_att,plays,sacks,def_int,fumbles_rec,"
           "def_tds,fg_att,fg_made,xp_att,xp_made,def_tackles")


def _load(path: Optional[Path], url: str, name: str) -> Optional[pd.DataFrame]:
    if path is not None and path.exists():
        return pd.read_csv(path, low_memory=False)
    return _csv(url, name)


def build_dataset(seasons: List[int] = FIT_SEASONS, fetch: bool = True) -> pd.DataFrame:
    """One row per (season, week, defense) with a closing line: outcomes + the live history features."""
    games = _load(RAW / "nflverse_games.csv", GAMES_URL, "nflverse_games.csv")
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    extra = {}
    for s in [seasons[0] - 1] + list(seasons):
        name = f"stats_team_week_{s}.csv"
        df = _load(RAW / name, f"{BASE}/stats_team/{name}", name) if fetch else \
            (pd.read_csv(RAW / name, low_memory=False) if (RAW / name).exists() else None)
        if df is None:
            continue
        con.executemany(f"INSERT INTO team_week_stats ({TW_COLS}) VALUES({','.join('?' * 18)})", team_rows(df, games))
        for r in df[df["season_type"].isin(SEASON_TYPES)].to_dict("records"):
            v = lambda c: 0.0 if pd.isna(r.get(c)) else float(r.get(c))
            extra[(s, int(r["week"]), norm_team(r["team"]))] = (
                v("def_safeties"), v("def_punt_blocks") + v("def_fg_blocks") + v("def_pat_blocks"))
    lines = {}
    for g in games[games["season"].isin(seasons) & games["total_line"].notna() & games["spread_line"].notna()].to_dict("records"):
        h, a = norm_team(g["home_team"]), norm_team(g["away_team"])
        ih, ia = (g["total_line"] + g["spread_line"]) / 2, (g["total_line"] - g["spread_line"]) / 2
        lines[(int(g["season"]), int(g["week"]), h)] = (ih, ia)
        lines[(int(g["season"]), int(g["week"]), a)] = (ia, ih)
    tw = pd.read_sql("SELECT * FROM team_week_stats", con)
    recs = []
    for (s, w), grp in tw[tw["season"].isin(seasons)].groupby(["season", "week"]):
        hist = team_history(con, int(s), int(w))
        for r in grp.to_dict("records"):
            ln = lines.get((int(s), int(w), r["team"]))
            if not ln or r["points_against"] is None or pd.isna(r["points_against"]):
                continue
            h, oh = hist.get(r["team"], {}), hist.get(r["opp"], {})
            rec = {"season": int(s), "week": int(w), "team": r["team"], "implied": ln[0], "opp_implied": ln[1],
                   "pa": float(r["points_against"]), "def_td": r["def_tds"],
                   "safety": extra.get((int(s), int(w), r["team"]), (0.0, 0.0))[0],
                   "blocked_kick": extra.get((int(s), int(w), r["team"]), (0.0, 0.0))[1],
                   "h_def_tds": h.get("def_tds")}
            for stat, (col, own_k, opp_k, _) in STATS.items():
                rec[stat], rec["own_" + stat], rec["opp_" + stat] = r[col], h.get(own_k), oh.get(opp_k)
            recs.append(rec)
    return pd.DataFrame(recs)


# ---- fitting -------------------------------------------------------------------------------------------------

def _design(df: pd.DataFrame, stat: str, league: Dict[str, float], terms: List[str]) -> np.ndarray:
    cols = {"opp_implied": df["opp_implied"] - BASE_IMPLIED, "margin": df["implied"] - df["opp_implied"],
            "own": df["own_" + stat].fillna(league["own_" + stat]) - league["own_" + stat],
            "opp": df["opp_" + stat].fillna(league["opp_" + stat]) - league["opp_" + stat]}
    return np.column_stack([np.ones(len(df))] + [cols[t].to_numpy(float) for t in terms])


def _poisson_log(a: np.ndarray, y: np.ndarray, offset: Optional[np.ndarray] = None) -> np.ndarray:
    off = np.zeros(len(y)) if offset is None else offset
    b0 = np.zeros(a.shape[1])
    b0[0] = np.log(max(y.mean(), 1e-6))
    f = lambda b: float((np.exp(a @ b + off) - y * (a @ b)).sum())
    g = lambda b: a.T @ (np.exp(a @ b + off) - y)
    return optimize.minimize(f, b0, jac=g, method="BFGS").x


def fit(df: pd.DataFrame) -> dict:
    league = {}
    for stat in STATS:
        league["own_" + stat] = float(df["own_" + stat].mean())
        league["opp_" + stat] = float(df["opp_" + stat].mean())
    means, bad_day = {}, {}
    resid = (df["pa"] - df["opp_implied"]).to_numpy(float)
    for stat, (_, _, _, terms) in STATS.items():
        y = df[stat].to_numpy(float)
        b = _poisson_log(_design(df, stat, league, terms), y)
        coef = dict(zip(["const"] + terms, (float(x) for x in b)))
        means[stat] = {t: coef.get(t, 0.0) for t in ["const"] + TERMS}
        mu = np.exp(_design(df, stat, league, terms) @ b)
        k = _poisson_log(np.column_stack([np.ones(len(df)), resid]), y, np.log(mu))
        bad_day[stat] = float(k[1])
    y, i, fr = (df[c].to_numpy(float) for c in ("def_td", "def_int", "fum_rec"))
    nll = lambda p: float((p[0] * i + p[1] * fr + p[2] - y * np.log(p[0] * i + p[1] * fr + p[2])).sum())
    p = optimize.minimize(nll, [0.08, 0.08, 0.04], bounds=[(1e-5, 1.0)] * 3, method="L-BFGS-B").x
    pairs = df.assign(imp=df["opp_implied"].round(2), s=df["pa"].clip(0, MAX_SCORE - 1).astype(int)) \
        .groupby(["imp", "s"]).size().reset_index()
    return {
        "fitted_on": f"{int(df['season'].min())}-{int(df['season'].max())}", "n_games": int(len(df)),
        "base_implied": BASE_IMPLIED, "league": league, "means": means, "bad_day": bad_day,
        "td": {"per_int": float(p[0]), "per_fr": float(p[1]), "other": float(p[2])},
        "safety": float(df["safety"].mean()), "blocked_kick": float(df["blocked_kick"].mean()),
        "pa": {"bandwidth": PA_BANDWIDTH, "offset": float(resid.mean()),
               "pairs": [[float(a), int(b), int(c)] for a, b, c in pairs.to_numpy()]},
    }


# ---- the fitted model (also used live by fp.model.dst) --------------------------------------------------------

def stat_mean(params: dict, stat: str, opp_implied: float, implied: float, own: Optional[float],
              opp: Optional[float]) -> float:
    c, lg = params["means"][stat], params["league"]
    x = {"opp_implied": opp_implied - params["base_implied"], "margin": implied - opp_implied,
         "own": 0.0 if own is None else own - lg["own_" + stat], "opp": 0.0 if opp is None else opp - lg["opp_" + stat]}
    return float(np.exp(c["const"] + sum(c[t] * x[t] for t in TERMS)))


def pa_pmf(params: dict, implied: float) -> np.ndarray:
    """P(points allowed = 0..MAX_SCORE-1): historical scores near this implied total, tilted to its mean."""
    pa = params["pa"]
    arr = np.asarray(pa["pairs"], float)
    k = arr[:, 2] * np.exp(-0.5 * ((arr[:, 0] - implied) / pa["bandwidth"]) ** 2)
    w = np.bincount(arr[:, 1].astype(int), weights=k, minlength=MAX_SCORE)[:MAX_SCORE] + 1e-9
    w = w / w.sum()
    s = np.arange(MAX_SCORE)
    target = min(max(implied + pa["offset"], 1.0), MAX_SCORE - 10.0)

    def gap(th):
        e = w * np.exp(th * (s - target))
        return float(e @ s / e.sum() - target)
    th = optimize.brentq(gap, -3.0, 3.0)
    p = w * np.exp(th * (s - target))
    return p / p.sum()


# ---- evaluation ----------------------------------------------------------------------------------------------

def old_means(r: pd.Series) -> dict:
    """The v1 constants (before ADR 0021), model INTs."""
    d = BASE_IMPLIED - r["opp_implied"]
    bl = lambda prior, h, w: prior if h is None or pd.isna(h) else (1 - w) * prior + w * h
    sp = 2.4 * (1 + 0.025 * d)
    own = sp if pd.isna(r["own_sacks"]) else r["own_sacks"]
    opp = sp if pd.isna(r["opp_sacks"]) else r["opp_sacks"]
    return {"sacks": max(0.5, 0.4 * sp + 0.3 * own + 0.3 * opp),
            "def_int": max(0.2, bl(0.75 * (1 + 0.03 * d), r["own_def_int"], 0.3)),
            "fum_rec": max(0.15, bl(0.55 * (1 + 0.03 * d), r["own_fum_rec"], 0.3)),
            "def_td": max(0.04, bl(0.14 * (1 + 0.04 * d), r["h_def_tds"], 0.2)), "safety": 0.02, "blocked_kick": 0.04}


def _old_pa_pmf(implied: float) -> np.ndarray:
    from scipy import stats
    sd = 4.0 + 0.25 * implied
    edges = np.arange(MAX_SCORE + 1) - 0.5
    c = stats.norm.cdf(edges, implied, sd)
    p = np.diff(c)
    p[0] += c[0]
    p[-1] += 1 - c[-1]
    return p


def new_means(params: dict, r: pd.Series) -> dict:
    m = {st: stat_mean(params, st, r["opp_implied"], r["implied"],
                       None if pd.isna(r["own_" + st]) else r["own_" + st],
                       None if pd.isna(r["opp_" + st]) else r["opp_" + st]) for st in STATS}
    td = params["td"]
    m["def_td"] = td["per_int"] * m["def_int"] + td["per_fr"] * m["fum_rec"] + td["other"]
    m["safety"], m["blocked_kick"] = params["safety"], params["blocked_kick"]
    return m


def _dev(y: np.ndarray, mu: np.ndarray) -> float:
    mu = np.maximum(mu, 1e-9)
    return float(2 * np.sum(np.where(y > 0, y * np.log(np.maximum(y, 1e-12) / mu), 0.0) - (y - mu)))


def evaluate(df: pd.DataFrame) -> dict:
    weights = {"sacks": 1, "def_int": 2, "fum_rec": 2, "def_td": 6, "safety": 2, "blocked_kick": 2}
    tiers = dst_points_allowed(np.arange(MAX_SCORE)).astype(float)
    out = {"old": [], "new": []}
    for s in sorted(df["season"].unique()):
        p = fit(df[df["season"] != s])
        cache: Dict[tuple, np.ndarray] = {}
        for _, r in df[df["season"] == s].iterrows():
            actual_pts = sum(w * r[k] for k, w in weights.items()) + float(dst_points_allowed(r["pa"]))
            pa_i = int(min(max(r["pa"], 0), MAX_SCORE - 1))
            for name, means, pmf in (("old", old_means(r), _old_pa_pmf), ("new", new_means(p, r), lambda x: pa_pmf(p, x))):
                key = (name, round(r["opp_implied"] * 4) / 4)
                if key not in cache:
                    cache[key] = pmf(key[1])
                q = cache[key]
                exp_pts = sum(w * means[k] for k, w in weights.items()) + float(q @ tiers)
                out[name].append({"season": s, "exp": exp_pts, "act": actual_pts,
                                  "tier_ll": float(np.log(max(q[tiers == tiers[pa_i]].sum(), 1e-12))),
                                  **{"m_" + k: means[k] for k in weights}, **{"y_" + k: r[k] for k in weights}})
    rep = {}
    for name, rows in out.items():
        e = pd.DataFrame(rows)
        rep[name] = {"dk_mae": float((e["exp"] - e["act"]).abs().mean()), "dk_bias": float((e["exp"] - e["act"]).mean()),
                     "dk_rmse": float(np.sqrt(((e["exp"] - e["act"]) ** 2).mean())),
                     "tier_logloss": float(-e["tier_ll"].mean()),
                     "deviance": {k: _dev(e["y_" + k].to_numpy(float), e["m_" + k].to_numpy(float)) for k in weights}}
    o, n = pd.DataFrame(out["old"]), pd.DataFrame(out["new"])
    gain = (o["exp"] - o["act"]).abs() - (n["exp"] - n["act"]).abs()
    rep["dk_mae_gain"] = {"mean": float(gain.mean()), "se": float(gain.std() / np.sqrt(len(gain)))}
    sq = (o["exp"] - o["act"]) ** 2 - (n["exp"] - n["act"]) ** 2   # the mean's own loss: squared error
    rep["dk_mse_gain"] = {"mean": float(sq.mean()), "se": float(sq.std() / np.sqrt(len(sq)))}
    ll = n["tier_ll"] - o["tier_ll"]
    rep["tier_ll_gain"] = {"mean": float(ll.mean()), "se": float(ll.std() / np.sqrt(len(ll)))}
    rep["n"] = int(len(n))
    return rep


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="write fp/model/dst_params.json")
    ap.add_argument("--no-eval", action="store_true")
    a = ap.parse_args()
    df = build_dataset()
    print(f"{len(df)} team-games, seasons {df['season'].min()}-{df['season'].max()}")
    params = fit(df)
    show = {k: v for k, v in params.items() if k != "pa"}
    show["pa"] = {k: v for k, v in params["pa"].items() if k != "pairs"}
    print(json.dumps(show, indent=1))
    if not a.no_eval:
        print(json.dumps(evaluate(df), indent=1))
    if a.write:
        PARAMS_PATH.write_text(json.dumps(params, separators=(",", ":")) + "\n")
        print("wrote", PARAMS_PATH)


if __name__ == "__main__":
    main()
