"""Fits how much players of one game move together (fp.model.together, ADR 0029) and tests it on seasons left out.

For every player-game: DK points against what could be expected before the game. Expected = the average of the
player's surrounding games (NFL 4 either side, NBA 5; no old prop lines exist, this stands in for a role the books
know), adjusted by regression for what was known about the game:
  NFL  both teams' implied points from the closing line (nflverse games.csv).
  NBA  no old lines: both teams' season scoring for and against, home court, and how many expected minutes were
       missing from the team (teammates out raise everyone, and the site already knows it).
What is left over is turned into a normal score within position and expected level, so only the moving together is
left. A pair's correlation = the average product of the two scores.

Three versions, each judged on seasons left out by the log chance of the whole game's scores together, against
players moving alone: "one" (one number for teammates, one for opponents), "position" (one per pair of positions) and
"role" (NFL depth: WR1, WR2..; NBA: the team's top 3 expected players apart). A finer one is used only when it beats
the coarser by more than 2 standard errors (games are the unit).

CLI (reads only, unless --write): python -m fp.model.together_fit [--nba-db PATH] [--write] [--json PATH]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
from scipy import special

from fp import nba_db, nba_markets
from fp.model import together
from fp.model.dst_fit import FIT_SEASONS, _load, build_dataset
from fp.model.scoring import DST_WEIGHTS, dst_points_allowed

VERSIONS = ("one", "position", "role")
LEVELS = 10                        # expected-level groups per position when scores are made normal
NFL_MIN = {"QB": 8.0, "RB": 4.0, "WR": 4.0, "TE": 4.0, "DST": -99.0}     # expected DK to be counted
NBA_MIN = 12.0
NBA_TOP = 3


# ---- data: one row per player-game: season, game, team, opp, position, player, dk, expected, x1..xk ------------------

def surrounding(df: pd.DataFrame, value: str, half: int, least: int) -> pd.Series:
    """Average of the player's `half` games either side, same season, this game left out; NaN under `least` games."""
    out = np.full(len(df), np.nan)
    v = df[value].to_numpy(float)
    for idx in df.groupby(["player", "season"], sort=False).indices.values():     # rows are in date order
        c = np.concatenate([[0.0], np.cumsum(v[idx])])
        i = np.arange(len(idx))
        lo, hi = np.maximum(i - half, 0), np.minimum(i + half + 1, len(idx))
        n = hi - lo - 1
        out[idx] = np.where(n >= least, (c[hi] - c[lo] - v[idx]) / np.maximum(n, 1), np.nan)
    return pd.Series(out, index=df.index)


def nfl_games() -> pd.DataFrame:
    from fp.ingest.nflverse import BASE, RAW, PLAYER_COLS as COLS, player_rows
    names = [c.strip() for c in COLS.split(",")]
    dk = names.index("dk_pts")
    frames = []
    for s in FIT_SEASONS:
        name = "stats_player_week_%d.csv" % s
        rows = player_rows(_load(RAW / name, "%s/stats_player/%s" % (BASE, name), name))
        frames.append(pd.DataFrame([(r[0], r[1], r[2], r[5], r[6], r[7], r[dk]) for r in rows],
                                   columns=["season", "week", "player", "position", "team", "opp", "dk"]))
    df = pd.concat(frames)
    df = df[df["position"].isin(["QB", "RB", "WR", "TE"])]
    dst = build_dataset(FIT_SEASONS)
    lines = dst[["season", "week", "team", "implied", "opp_implied"]]
    d = dst.assign(player="DST_" + dst["team"], position="DST",
                   dk=sum(w * dst[k] for k, w in DST_WEIGHTS.items()) + dst_points_allowed(dst["pa"].to_numpy()))
    df = pd.concat([df, d[["season", "week", "player", "position", "team", "dk"]]])
    df = df.merge(lines, on=["season", "week", "team"])
    games = _load(RAW / "nflverse_games.csv", "", "")
    from fp.teams import norm_team
    side = {}
    for g in games[games["season"].isin(FIT_SEASONS)].to_dict("records"):
        for t in ("home_team", "away_team"):
            side[int(g["season"]), int(g["week"]), norm_team(g[t])] = g["game_id"]
    df["game"] = [side.get(k) for k in zip(df["season"], df["week"], df["team"])]
    df = df[df["game"].notna()].sort_values(["season", "week"], kind="stable").reset_index(drop=True)
    df["expected"] = surrounding(df, "dk", 4, 4)
    df["x1"], df["x2"] = df["implied"] - 22.5, df["opp_implied"] - 22.5
    df = df[df["expected"] >= df["position"].map(NFL_MIN)]
    backup = (df["position"] == "QB") & (df.groupby(["game", "team", "position"])["expected"].rank(
        method="first", ascending=False) > 1)          # about 200 games where two QBs shared the job
    return df[~backup].reset_index(drop=True)


def nba_games(con) -> pd.DataFrame:
    df = pd.read_sql(
        "SELECT g.season, g.game_day, b.game_id AS game, b.team, b.espn_player_id AS player, b.espn_position AS pos,"
        " b.minutes, b.pts, b.reb, b.ast, b.fg3m, b.stl, b.blk, b.tov, g.home_team, g.home_score, g.away_score"
        " FROM box_scores b JOIN games g ON g.game_id=b.game_id WHERE b.played=1 AND b.minutes>0"
        " AND g.season_type IN (2,3,5) AND g.home_score IS NOT NULL ORDER BY g.game_day, b.game_id, b.espn_player_id", con)
    df["position"] = [max(together.position_groups(p).items(), key=lambda t: t[1])[0] for p in df["pos"]]
    df["dk"] = [nba_markets.dk_points(r) + nba_markets.dk_bonus(r) for r in df[list(nba_db.STATS)].to_dict("records")]
    df["expected"] = surrounding(df, "dk", 5, 7)
    df["exp_min"] = surrounding(df, "minutes", 5, 3).fillna(0.0)
    df["home"] = (df["team"] == df["home_team"]).astype(float)
    tg = df.groupby(["season", "game", "team"], sort=False).agg(
        home=("home", "first"), hs=("home_score", "first"), aw=("away_score", "first"), known=("exp_min", "sum")).reset_index()
    tg["pf"] = np.where(tg["home"] == 1, tg["hs"], tg["aw"])
    tg["pa"] = np.where(tg["home"] == 1, tg["aw"], tg["hs"])
    by = tg.groupby(["season", "team"])
    n = by["pf"].transform("size")
    for c in ("pf", "pa"):
        tg["avg_" + c] = (by[c].transform("sum") - tg[c]) / np.maximum(n - 1, 1)
    other = tg[["game", "team", "avg_pf", "avg_pa", "known"]].rename(
        columns={"team": "opp", "avg_pf": "opp_pf", "avg_pa": "opp_pa", "known": "opp_known"})
    tg = tg.merge(other, on="game")
    tg = tg[tg["team"] != tg["opp"]]
    league = tg.groupby("season")["pf"].transform("mean")
    tg["x1"], tg["x2"] = (tg["avg_pf"] + tg["opp_pa"]) / 2 - league, (tg["opp_pf"] + tg["avg_pa"]) / 2 - league
    tg["x3"], tg["x4"], tg["x5"] = (240 - tg["known"]) / 48, (240 - tg["opp_known"]) / 48, tg["home"] - 0.5
    df = df.merge(tg[["game", "team", "opp", "x1", "x2", "x3", "x4", "x5"]], on=["game", "team"])
    return df[df["expected"] >= NBA_MIN].reset_index(drop=True)


# ---- normal scores -------------------------------------------------------------------------------------------------

def normal_scores(df: pd.DataFrame, seed: int = 0) -> np.ndarray:
    """What was left over, as a normal score within position and expected level (ties in random order)."""
    rng = np.random.default_rng(seed)
    z = np.empty(len(df))
    xs = [c for c in df.columns if c[0] == "x" and c[1:].isdigit()]
    for idx in df.groupby("position", sort=False).indices.values():
        e, y = df["expected"].to_numpy()[idx], df["dk"].to_numpy()[idx]
        x = df[xs].to_numpy()[idx]
        a = np.column_stack([np.ones(len(e)), e, x, x * e[:, None]])
        fit = a @ np.linalg.lstsq(a, y, rcond=None)[0]
        level = np.minimum((np.argsort(np.argsort(fit, kind="stable")) * LEVELS) // len(fit), LEVELS - 1)
        for k in range(LEVELS):
            m = np.flatnonzero(level == k)
            order = np.lexsort((rng.random(len(m)), (y - fit)[m]))
            u = np.empty(len(m))
            u[order] = (np.arange(len(m)) + 0.5) / len(m)
            z[idx[m]] = special.ndtri(u)
    return z


# ---- fit and judge -------------------------------------------------------------------------------------------------

def role_of(sport: str, df: pd.DataFrame, version: str) -> np.ndarray:
    if version == "one":
        return np.full(len(df), "ANY", dtype=object)
    if version == "position":
        return df["position"].to_numpy(object)
    by = ["game", "team", "position"] if sport == "nfl" else ["game", "team"]
    rank = df.groupby(by, sort=False)["expected"].rank(method="first", ascending=False).to_numpy(int) - 1
    if sport == "nfl":
        return np.array([together.role_name(p, r) for p, r in zip(df["position"], rank)], dtype=object)
    return np.array([p + ("1" if r < NBA_TOP else "2") for p, r in zip(df["position"], rank)], dtype=object)


class Pairs:
    """Every pair of players in the same game, as row numbers."""

    def __init__(self, df: pd.DataFrame):
        a, b = [], []
        self.games: List[np.ndarray] = list(df.groupby("game", sort=False).indices.values())
        for idx in self.games:
            i, j = np.triu_indices(len(idx), 1)
            a.append(idx[i])
            b.append(idx[j])
        self.a, self.b = np.concatenate(a), np.concatenate(b)
        team = df["team"].to_numpy(object)
        self.same = team[self.a] == team[self.b]
        self.season = df["season"].to_numpy()[self.a]

    def keys(self, role: np.ndarray):
        """-> ([("team" or "opp", "A|B"), ...], each pair's place in that list)."""
        names, code = np.unique(role.astype(str), return_inverse=True)
        lo, hi = np.minimum(code[self.a], code[self.b]), np.maximum(code[self.a], code[self.b])
        flat, inv = np.unique(lo * len(names) * 2 + hi * 2 + self.same, return_inverse=True)
        labels = [("team" if f % 2 else "opp", "%s|%s" % (names[f // 2 // len(names)], names[f // 2 % len(names)]))
                  for f in flat]
        return labels, inv


def fit_table(labels, inv, product, rows) -> Dict[str, Dict[str, float]]:
    n = np.bincount(inv[rows], minlength=len(labels))
    s = np.bincount(inv[rows], weights=product[rows], minlength=len(labels))
    out: Dict[str, Dict[str, float]] = {"team": {}, "opp": {}}
    for (side, key), k, t in zip(labels, n, s):
        if k:
            out[side][key] = round(float(t / k), 4)
    return out


def game_gain(z: np.ndarray, r: np.ndarray) -> float:
    """Log chance of one game's scores moving together as r says, minus moving alone."""
    low = np.linalg.cholesky(r)
    w = np.linalg.solve(low, z)
    return float(-0.5 * (w @ w) - np.log(np.diag(low)).sum() + 0.5 * (z @ z))


def judge(sport: str, df: pd.DataFrame) -> Dict[str, Any]:
    z = normal_scores(df)
    pairs = Pairs(df)
    product = z[pairs.a] * z[pairs.b]
    seasons = sorted(set(df["season"]))
    season = np.array([df["season"].iat[g[0]] for g in pairs.games])
    team = df["team"].to_numpy(object)
    gain, tables, counts = {}, {}, {}
    for v in VERSIONS:
        role = role_of(sport, df, v)
        labels, inv = pairs.keys(role)
        g = np.zeros(len(pairs.games))
        for s in seasons:
            t = fit_table(labels, inv, product, pairs.season != s)
            for k in np.flatnonzero(season == s):
                idx = pairs.games[k]
                g[k] = game_gain(z[idx], together.correlation([{role[i]: 1.0} for i in idx], team[idx], t))
        gain[v] = g
        tables[v] = fit_table(labels, inv, product, np.ones(len(inv), bool))
        counts[v] = {"%s %s" % lab: int(n) for lab, n in zip(labels, np.bincount(inv))}
    chosen, best = None, np.zeros(len(pairs.games))
    report: Dict[str, Any] = {"games": len(pairs.games), "player_games": int(len(df)), "versions": {}}
    for v in VERSIONS:
        d = gain[v] - best
        se = float(d.std(ddof=1) / np.sqrt(len(d)))
        used = bool(d.mean() > 2 * se)
        report["versions"][v] = {
            "gain": round(float(gain[v].mean()), 4), "over_coarser": round(float(d.mean()), 4), "se": round(se, 4),
            "better": used, "seasons": {str(s): round(float(gain[v][season == s].mean()), 4) for s in seasons}}
        if used:
            chosen, best = v, gain[v]
    report["chosen"] = chosen
    report["counts"] = counts.get(chosen, {})
    return {"table": tables.get(chosen, {"team": {}, "opp": {}}), "report": report, "tables": tables, "z": z, "pairs": pairs}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--nba-db", default=None)
    ap.add_argument("--sport", choices=("nfl", "nba"), default=None)
    ap.add_argument("--write", action="store_true", help="write fp/model/together.json")
    ap.add_argument("--json", default=None, help="also save the full result here")
    a = ap.parse_args()
    out = {}
    for sport in ([a.sport] if a.sport else ["nfl", "nba"]):
        if sport == "nfl":
            df = nfl_games()
        else:
            df = nba_games(sqlite3.connect("file:%s?mode=ro" % Path(a.nba_db or nba_db.DB_PATH).resolve().as_posix(), uri=True))
        res = judge(sport, df)
        out[sport] = {k: res[k] for k in ("table", "report", "tables")}
        r = res["report"]
        print("%s: %d games, %d player-games; chosen: %s" % (sport, r["games"], r["player_games"], r["chosen"]))
        for v, d in r["versions"].items():
            print("  %-9s gain/game %+.4f  over coarser %+.4f +- %.4f  %s  %s" % (
                v, d["gain"], d["over_coarser"], d["se"], d["better"], d["seasons"]))
        print(json.dumps(res["table"], indent=1))
    if a.write:
        old = json.loads(together.PARAMS_PATH.read_text(encoding="utf-8")) if together.PARAMS_PATH.exists() else {}
        old.update({s: o["table"] for s, o in out.items()})
        together.PARAMS_PATH.write_text(json.dumps(old, indent=1) + "\n", encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
