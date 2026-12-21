"""Fits the NFL player ranges (fp.model.nfl_ranges, ADR 0029) on nflverse box scores and tests them on seasons left out.

Data: every REG + POST player-game of 2015-2025 (nflverse stats_player_week, the source the database is filled from).
Each season is scored by ranges fitted on the other seasons only (leave-one-season-out).

Fitted:
  volume  the count's spread for everyone, around the average of the player's surrounding games (4 either side, this
          season): there are no historical prop lines, and this stands in for a role the books know. Then how much his
          own past misses count, how fast last season fades, and whether his position gets its own factor. His misses
          are measured against his average BEFORE each game, so the game being judged never leaks into his factor.
  yards   the spread of yards given his actual carries / catches / completions, blended the same way.
Each choice is the best log likelihood on the training seasons.

Judged as the site projects it (count unknown): the log likelihood of the count and of the yards, new range against
the old simulation's, and the yards also against the gamma the old price solver used. A part is adopted only when it beats the
old simulation by more than 2 standard errors (clustered by player). `before` = the same with the player's average
before the game as the expected value.

CLI: python -m fp.model.nfl_ranges_fit [--raw DIR] [--write] [--json PATH]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
from scipy import optimize, special

from fp.ingest.nflverse import BASE, RAW, SEASON_TYPES
from fp.model import nfl_ranges as R
from fp.model import props, ranges
from fp.model.nba_ranges_fit import DECAYS, KS, clustered_se

FIT_SEASONS = list(range(2015, 2026))
POSITIONS = {"pass": ("QB",), "rush": ("RB", "QB", "WR"), "rec": ("WR", "TE", "RB")}
COLUMNS = {"attempts": "pass_att", "completions": "pass_cmp", "passing_yards": "pass_yds", "carries": "rush_att",
           "rushing_yards": "rush_yds", "targets": "targets", "receptions": "rec", "receiving_yards": "rec_yds"}
CENTRED = 4


def load(raw: Path = RAW, seasons: List[int] = FIT_SEASONS) -> pd.DataFrame:
    from fp.model.dst_fit import _load
    frames = []
    for s in seasons:
        name = "stats_player_week_%d.csv" % s
        df = _load(raw / name, "%s/stats_player/%s" % (BASE, name), name)
        df = df[df["season_type"].isin(SEASON_TYPES) & df["position"].isin(["QB", "RB", "FB", "HB", "WR", "TE"])]
        frames.append(df[["player_id", "position", "season", "week"] + list(COLUMNS)].rename(columns=COLUMNS))
    df = pd.concat(frames).fillna(0).sort_values(["player_id", "season", "week"], kind="stable").reset_index(drop=True)
    df["position"] = df["position"].replace({"FB": "RB", "HB": "RB"})
    return df


def per_touch(df: pd.DataFrame) -> Dict[str, Dict[str, float]]:
    out = {}
    for grp, (_c, _t, yards) in R.GROUPS.items():
        touch = R.TOUCH_STAT[grp]
        sub = df[df["position"].isin(POSITIONS[grp])]
        out[grp] = {"all": round(float(sub[yards].sum() / sub[touch].sum()), 3)}
        for p in POSITIONS[grp]:
            q = sub[sub["position"] == p]
            out[grp][p] = round(float(q[yards].sum() / q[touch].sum()), 3)
    return out


def centred(walk: R.Walk, stat: str, h: int = CENTRED):
    """Average of the h games either side this season (NaN with fewer than 2h - 2). Rows are sorted by player."""
    x, p, s = walk.stats[stat], walk.player, walk.season
    n = len(x)
    num, den = np.zeros(n), np.zeros(n)
    for k in [d for d in range(-h, h + 1) if d]:
        j = np.arange(n) + k
        jj = np.clip(j, 0, n - 1)
        ok = (j >= 0) & (j < n) & (p[jj] == p) & (s[jj] == s)
        num += np.where(ok, x[jj], 0.0)
        den += ok
    return np.where(den >= 2 * h - 2, num / np.maximum(den, 1), np.nan)


def _choose(walk, z, ok, train, positions, loglik):
    cap = np.minimum(z, ranges.MISS_CAP)
    usable = train & ok
    mean = float(cap[usable].mean())
    v = np.stack([cap / mean * ok, ok.astype(float)], axis=1)
    position = {q: round(float(z[usable & (walk.position == q)].mean() / z[usable].mean()), 3) for q in positions
                if (usable & (walk.position == q)).sum() >= 300}
    ref = np.array([position.get(q, 1.0) for q in walk.position])
    best = None
    for dec in DECAYS:
        before, _, _ = ranges.past_sums(walk.player, walk.season, v, dec)
        for use_pos in ((False, True) if len(position) > 1 else (False,)):
            for k in KS:
                if k is None and dec != DECAYS[0]:
                    continue
                f = ranges.blend_factor(before[:, 0], before[:, 1], k, ref if use_pos else np.ones(len(z)))
                ll = float(loglik(f, train).mean())
                if best is None or ll > best[0] + 1e-9:
                    best = (ll, {"k": k, "season_decay": dec, "miss_mean": round(mean, 4),
                                 "position": position if use_pos else {}}, f)
    return best[1], best[2]


def fit_volume(walk, grp, mu, rows):
    y = walk.stats[R.VOLUME_STAT[grp]]

    def neg(t):
        r = ranges.nb_size(mu[rows], 1.0, 1.0 + np.exp(t[0]), np.exp(t[1]))
        return -float(ranges.nb_logpmf(y[rows], mu[rows], r).mean())
    o = optimize.minimize(neg, [-0.5, -4.0], method="Nelder-Mead", options={"xatol": 0.02, "fatol": 1e-6})
    phi, tau = round(float(1.0 + np.exp(o.x[0])), 4), round(float(np.exp(o.x[1])), 5)
    z, ok = walk.volume_misses(grp, phi, tau)
    part, f = _choose(walk, z, ok, rows, POSITIONS[grp], lambda f, m: ranges.nb_logpmf(
        y[m], mu[m], ranges.nb_size(mu[m], f[m], phi, tau)))
    return dict(part, phi=phi, tau=tau), f


def _gamma_ll(y, shape, scale):
    """Log chance of yards within half a yard of y (losses count as 0) under a gamma."""
    lo = np.where(y <= 0, 0.0, special.gammainc(shape, np.maximum(y - 0.5, 0.0) / scale))
    return np.log(np.maximum(special.gammainc(shape, (np.maximum(y, 0.0) + 0.5) / scale) - lo, 1e-9))


def fit_yards(walk, grp, rows):
    y, n, e = walk.stats[R.GROUPS[grp][2]], walk.stats[R.TOUCH_STAT[grp]], walk.per_touch[grp]
    _z, ok = walk.yards_misses(grp, 1.0)
    rows = rows & ok

    def ll(shape, m):
        return _gamma_ll(y[m], n[m] * shape, e[m] / shape)
    shape = round(float(optimize.minimize_scalar(lambda k: -ll(k, rows).mean(), bounds=(0.2, 4.0),
                                                 method="bounded").x), 3)
    z, ok = walk.yards_misses(grp, shape)
    part, f = _choose(walk, z, ok, rows, POSITIONS[grp], lambda f, m: ll(shape / f[m], m))
    return dict(part, shape=shape), f


def yards_ll(y, touches, size, per, shape):
    """Before the game: touches negative binomial, yards gamma given touches."""
    n_max = R.MAX_TOUCHES if touches.max() > 14 else 40
    n = np.arange(1, n_max + 1)[None, :]
    pmf = np.exp(ranges.nb_logpmf(n, touches[:, None], np.broadcast_to(size, touches.shape)[:, None]))
    s = n * np.broadcast_to(shape, touches.shape)[:, None]
    sc = (per / shape)[:, None]
    hi = (pmf * special.gammainc(s, (np.maximum(y, 0.0) + 0.5)[:, None] / sc)).sum(1)
    lo = (pmf * special.gammainc(s, np.maximum(y - 0.5, 0.0)[:, None] / sc)).sum(1)
    none = np.exp(ranges.nb_logpmf(0, touches, size))
    return np.log(np.maximum(np.where(y <= 0, hi + none, hi - lo), 1e-9))


def fit(df: pd.DataFrame, seasons: List[int] = FIT_SEASONS) -> Dict[str, Any]:
    pt = per_touch(df)
    pid = df["player_id"].astype("category").cat.codes.to_numpy()
    walk = R.Walk(pid, df["season"].to_numpy(), df["position"].to_numpy(), {c: df[c].to_numpy() for c in COLUMNS.values()}, pt)
    judged_seasons = seasons[1:]          # the first one only builds histories
    out: Dict[str, Any] = {"per_touch": pt, "volume": {}, "yards": {}}
    report: Dict[str, Any] = {}
    for grp in R.GROUPS:
        yards = R.GROUPS[grp][2]
        vol, touch = R.VOLUME_STAT[grp], R.TOUCH_STAT[grp]
        inside = np.isin(walk.position, POSITIONS[grp]) & np.isin(walk.season, judged_seasons) & (walk.weight > R.MIN_GAMES)
        c = centred(walk, vol)
        rows = inside & np.isfinite(c) & (np.nan_to_num(c) >= R.MIN_EXPECTED[grp])
        mu = np.where(np.isfinite(c), np.maximum(c, 1e-6), 1e-6)
        before = inside & (walk.expected[vol] >= R.MIN_EXPECTED[grp])
        gains = {k: np.full(len(mu), np.nan) for k in ("volume", "volume_before", "yards", "yards_solver", "yards_before")}
        folds: Dict[str, dict] = {}
        for s in judged_seasons:
            v, vf = fit_volume(walk, grp, mu, rows & (walk.season != s))
            yd, yf = fit_yards(walk, grp, before & (walk.season != s))
            folds[str(s)] = {"volume": v, "yards": yd}
            for key, mean, sel in (("", mu, rows), ("_before", walk.expected[vol], before)):
                te = sel & (walk.season == s)
                m = mean[te]
                size = ranges.nb_size(m, vf[te], v["phi"], v["tau"])
                y = walk.stats[vol][te]
                gains["volume" + key][te] = (ranges.nb_logpmf(y, m, size)
                                             - ranges.nb_logpmf(y, m, R.OLD_SIZE[grp]))
                t = m if touch == vol else m * walk.total[touch][te] / np.maximum(walk.total[vol][te], 1e-9)
                per, yy = walk.per_touch[grp][te], walk.stats[yards][te]
                new = yards_ll(yy, t, size, per, yd["shape"] / yf[te])
                gains["yards" + key][te] = new - yards_ll(yy, t, R.OLD_SIZE[grp], per, R.OLD_SHAPE[grp])
                if not key:
                    cv = np.array([props.yards_cv(yards, x) for x in t * per])
                    gains["yards_solver"][te] = new - _gamma_ll(yy, 1 / cv ** 2, t * per * cv ** 2)
        report[grp] = {"folds": folds}
        for k, g in gains.items():
            m = np.isfinite(g)
            se = clustered_se(g[m], walk.player[m])
            report[grp][k] = {"n": int(m.sum()), "gain": round(float(g[m].mean()), 5), "se": round(se, 5),
                              "seasons_better": int(sum(g[m & (walk.season == s)].mean() > 0 for s in judged_seasons)),
                              "seasons": len(judged_seasons)}
        ok = {k: report[grp][k]["gain"] > 2 * report[grp][k]["se"] for k in ("volume", "yards")}
        report[grp]["adopted"] = ok
        if ok["volume"]:
            out["volume"][grp] = fit_volume(walk, grp, mu, rows)[0]
        if ok["yards"]:
            out["yards"][grp] = fit_yards(walk, grp, before)[0]
    return {"ranges": out, "report": report}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", default=None, help="folder with the nflverse files (default data/raw; missing ones are downloaded)")
    ap.add_argument("--write", action="store_true", help="write fp/model/nfl_ranges.json")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    res = fit(load(Path(a.raw) if a.raw else RAW))
    for grp, r in res["report"].items():
        print(grp, "adopted", r["adopted"])
        for k, g in r.items():
            if k not in ("folds", "adopted"):
                print("  %-14s n %6d gain %+.4f +- %.4f (1 se), better in %d of %d seasons" % (
                    k, g["n"], g["gain"], g["se"], g["seasons_better"], g["seasons"]))
    print(json.dumps(res["ranges"], indent=1))
    if a.write:
        R.PARAMS_PATH.write_text(json.dumps(res["ranges"], indent=1) + "\n", encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
