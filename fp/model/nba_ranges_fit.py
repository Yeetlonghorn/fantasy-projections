"""Fits the NBA player ranges (fp.model.nba_ranges, ADR 0029) on box scores and tests them on seasons left out.

Every played game since 2023-24, walked forward: a player's expected minutes are his recent average before the game,
his expected stats are his per-minute rate before the game x minutes. Each evaluation season is scored by
ranges fitted on the other seasons only (leave-one-season-out).

Fitted per part (minutes and each stat): the shape for everyone, then how much a player's own past misses count
(k games' worth of everyone, or not at all), how fast old seasons fade, and whether his position gets its own factor,
each chosen by log likelihood. The 'props' minutes curve is fitted against the average of the player's
surrounding games (5 either side): box scores hold no prop lines, and this stands in for a role the books know.

Judged before the game, as the site projects it: the log likelihood of what happened, minutes unknown, new range
against the old one at the same expected value. A stat is adopted only when the gain is more than 2 standard errors
(clustered by player); otherwise it keeps the old range.

CLI (reads the live database, writes nothing): python -m fp.model.nba_ranges_fit [--db PATH] [--json PATH]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
from scipy import optimize, special

from fp import nba_db
from fp.model import nba_props, nba_ranges, nba_rates, ranges

EVAL_SEASONS = (2025, 2026, 2027)
KS = (5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 320.0, 640.0, None)
DECAYS = (1.0, 0.5)
MIN_PROJECTED = 10.0       # judged on players expected to play at least this much
CENTRED = 5
OLD_MINUTES_SD = 6.0
STATS = list(nba_db.STATS)


def clustered_se(diff, player) -> float:
    n = len(diff)
    s = np.bincount(player, diff)
    k = np.bincount(player, minlength=len(s))
    return float(np.sqrt(((s - diff.mean() * k) ** 2).sum()) / n)


def centred_minutes(hist, h: int = CENTRED):
    """Mean minutes of the player's h games either side this season (NaN with fewer than 2h - 3 of them)."""
    so = np.argsort(hist.player, kind="stable")
    p, s, x = hist.player[so], hist.season[so], hist.minutes[so]
    n = len(p)
    num, den = np.zeros(n), np.zeros(n)
    for k in [d for d in range(-h, h + 1) if d]:
        j = np.arange(n) + k
        jj = np.clip(j, 0, n - 1)
        ok = (j >= 0) & (j < n) & (p[jj] == p) & (s[jj] == s)
        num += np.where(ok, x[jj], 0.0)
        den += ok
    out = np.full(n, np.nan)
    out[so] = np.where(den >= 2 * h - 3, num / np.maximum(den, 1), np.nan)
    return out


def minutes_loglik(actual, expected, sd):
    """Log chance of the (whole) minutes played under a normal clipped to 0-48."""
    lo = np.where(actual <= 0.5, -np.inf, (actual - 0.5 - expected) / sd)
    hi = np.where(actual >= 47.5, np.inf, (actual + 0.5 - expected) / sd)
    return np.log(np.maximum(special.ndtr(hi) - special.ndtr(lo), 1e-12))


def _curve(expected, sq):
    x = np.stack([np.ones_like(expected), expected, expected ** 2], axis=1)
    return [float(v) for v in np.linalg.lstsq(x, sq, rcond=None)[0]]


def _choose(hist, z, ok, train, loglik) -> Dict[str, Any]:
    """The k / season_decay / position factors with the best log likelihood on the training rows."""
    cap = np.minimum(z, ranges.MISS_CAP)
    mean = float(cap[train].mean())
    v = np.stack([cap / mean * ok, ok.astype(float)], axis=1)
    where = np.array([p or "" for p in hist.position])[hist.player]
    position = {}
    for q in sorted(set(where) - {""}):
        m = train & (where == q)
        if m.sum() >= 300:
            position[q] = round(float(z[m].mean()), 3)
    pos_ref = np.array([position.get(q, 1.0) for q in where])
    best = None
    for dec in DECAYS:
        before, _, _ = ranges.past_sums(hist.player, hist.season, v, dec)
        for use_pos in (False, True):
            for k in KS:
                if k is None and dec != DECAYS[0]:
                    continue
                f = ranges.blend_factor(before[:, 0], before[:, 1], k, pos_ref if use_pos else np.ones(len(z)))
                ll = float(loglik(f, train).mean())
                if best is None or ll > best[0] + 1e-9:
                    best = (ll, {"k": k, "season_decay": dec, "miss_mean": round(mean, 4),
                                 "position": position if use_pos else {}}, f)
    return best[1], best[2]


def fit_minutes(hist, train_season):
    ok = (hist.recent_w > nba_ranges.MIN_RECENT_GAMES) & (hist.behind >= nba_ranges.MIN_HISTORY)
    tr = ok & train_season
    fill = _curve(hist.recent[tr], (hist.minutes[tr] - hist.recent[tr]) ** 2)
    c = centred_minutes(hist)
    trc = tr & np.isfinite(c)
    centred = _curve(c[trc], (hist.minutes[trc] - c[trc]) ** 2)
    z, ok = hist.minutes_misses(fill)

    def ll(f, m):
        return minutes_loglik(hist.minutes[m], hist.recent[m], nba_ranges.minutes_sd(fill, hist.recent[m], f[m]))
    part, factor = _choose(hist, z, ok, tr, ll)
    return dict(part, fill=[round(x, 5) for x in fill], props=[round(x, 5) for x in centred]), factor


def fit_stat(hist, j, train_season):
    mu = hist.rate[:, j] * hist.minutes
    y = hist.stats[:, j]
    _z, ok = hist.stat_misses(j, 1.0, 0.0)
    tr = ok & train_season

    def neg(t):
        r = ranges.nb_size(mu[tr], 1.0, 1.0 + np.exp(t[0]), np.exp(t[1]))
        return -float(ranges.nb_logpmf(y[tr], mu[tr], r).mean())
    o = optimize.minimize(neg, [-1.0, -4.0], method="Nelder-Mead", options={"xatol": 0.02, "fatol": 1e-6})
    phi, tau = round(float(1.0 + np.exp(o.x[0])), 4), round(float(np.exp(o.x[1])), 5)
    z, ok = hist.stat_misses(j, phi, tau)

    def ll(f, m):
        return ranges.nb_logpmf(y[m], mu[m], ranges.nb_size(mu[m], f[m], phi, tau))
    part, factor = _choose(hist, z, ok, tr, ll)
    return dict(part, phi=phi, tau=tau), factor


def _scales(expected, sd):
    m = np.clip(expected[:, None] + np.asarray(sd).reshape(-1, 1) * nba_ranges._Z[None, :], 0.0, nba_ranges.MAX_MINUTES)
    return m / m.mean(1, keepdims=True)


def _mix(ll):
    top = ll.max(1, keepdims=True)
    return top[:, 0] + np.log(np.exp(ll - top).mean(1))


def old_stat_loglik(stat, y, mean, expected):
    """The old simulation's distribution before the game: minutes sd 6, total spread matched to the old size."""
    sc = _scales(expected, np.full(len(y), OLD_MINUTES_SD))
    cv2 = sc.var(1, keepdims=True)
    if stat in nba_props.POISSON:
        r = np.full((len(y), 1), 1e6)
    else:
        gap = 1.0 / nba_props.NB_SIZE[stat] - cv2
        r = np.where(gap > 1e-9, (1.0 + cv2) / np.maximum(gap, 1e-9), 1e6)
    return _mix(ranges.nb_logpmf(y[:, None], mean[:, None] * sc, np.minimum(r, 1e6)))


def new_stat_loglik(y, mean, expected, sd, factor, phi, tau):
    mu = mean[:, None] * _scales(expected, sd)
    return _mix(ranges.nb_logpmf(y[:, None], mu, ranges.nb_size(mu, factor[:, None], phi, tau)))


def fit(con, settings: Optional[Dict[str, Any]] = None, before: Optional[str] = None) -> Dict[str, Any]:
    """-> {"ranges": the setting fitted on all seasons, "report": {part: held-out gain, se, n, ...}}."""
    settings = settings or nba_db.DEFAULT_SETTINGS
    hist = nba_ranges.History(con, before, settings, pool_season=EVAL_SEASONS[0] - 1)
    ev = np.isin(hist.season, EVAL_SEASONS)
    judged = ev & (hist.recent_w > nba_ranges.MIN_RECENT_GAMES) & (hist.behind >= 2 * nba_ranges.MIN_HISTORY) \
        & (hist.recent >= MIN_PROJECTED)
    parts = ["minutes"] + STATS
    gain = {p: np.full(len(ev), np.nan) for p in parts}
    folds: Dict[str, Dict[int, dict]] = {p: {} for p in parts}
    for s in EVAL_SEASONS:
        train = ev & (hist.season != s)
        te = judged & (hist.season == s)
        part, mf = fit_minutes(hist, train)
        folds["minutes"][s] = part
        sd = nba_ranges.minutes_sd(part["fill"], hist.recent[te], mf[te])
        gain["minutes"][te] = (minutes_loglik(hist.minutes[te], hist.recent[te], sd)
                               - minutes_loglik(hist.minutes[te], hist.recent[te], OLD_MINUTES_SD))
        for j, stat in enumerate(STATS):
            part, f = fit_stat(hist, j, train)
            folds[stat][s] = part
            y, mean = hist.stats[te, j], np.maximum(hist.rate[te, j] * hist.recent[te], 1e-4)
            gain[stat][te] = (new_stat_loglik(y, mean, hist.recent[te], sd, f[te], part["phi"], part["tau"])
                              - old_stat_loglik(stat, y, mean, hist.recent[te]))
    report = {}
    for p in parts:
        g, who = gain[p][judged], hist.player[judged]
        se = clustered_se(g, who)
        report[p] = {"n": int(judged.sum()), "players": int(len(set(who))), "gain": round(float(g.mean()), 5),
                     "se": round(se, 5), "adopted": bool(g.mean() > 2 * se),
                     "seasons": {str(s): round(float(gain[p][judged & (hist.season == s)].mean()), 5)
                                 for s in EVAL_SEASONS}, "folds": {str(s): f for s, f in folds[p].items()}}
    minutes, _ = fit_minutes(hist, ev)
    stats = {}
    for j, stat in enumerate(STATS):
        if report[stat]["adopted"]:
            stats[stat], _ = fit_stat(hist, j, ev)
    return {"ranges": {"minutes": minutes, "stats": stats}, "report": report}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    ap.add_argument("--json", default=None, help="also save the full result here")
    a = ap.parse_args()
    con = sqlite3.connect("file:%s?mode=ro" % Path(a.db or nba_db.DB_PATH).resolve().as_posix(), uri=True)
    res = fit(con)
    print("%-8s %7s %10s %8s  %s" % ("part", "games", "gain", "se", "adopted / by season"))
    for p, r in res["report"].items():
        print("%-8s %7d %+10.4f %8.4f  %s %s" % (p, r["n"], r["gain"], r["se"], r["adopted"], r["seasons"]))
    print(json.dumps(res["ranges"], indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
