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
(clustered by player); otherwise it keeps the old range. Points built from shots (fp.model.nba_shots, ADR 0038) are
judged the same way against the one points curve fitted on the same seasons, and replace it when they win.

CLI (reads the live database, writes nothing): python -m fp.model.nba_ranges_fit [--db PATH] [--json PATH]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict

import numpy as np
from scipy import optimize, special

from fp import nba_db
from fp.model import nba_props, nba_ranges, nba_shots, ranges
from fp.model.nba_simulate import MINUTES_SD as OLD_MINUTES_SD
from fp.model.ranges_fit import DECAYS, clustered_se, fit_blend, fit_count_shape, surrounding_average

EVAL_SEASONS = (2025, 2026, 2027)
MIN_PROJECTED = 10.0       # judged on players expected to play at least this much
CENTRED = 5
MIX_PRIORS = (10.0, 25.0, 50.0, 100.0, 200.0)      # points everyone's mix of threes, twos and free throws counts for
STATS = list(nba_db.STATS)


def around(hist):
    """Average minutes of the player's surrounding games: the stand-in for a role the books know."""
    return surrounding_average(hist.player, hist.season, hist.minutes, CENTRED, 2 * CENTRED - 3)


def minutes_loglik(actual, expected, sd):
    """Log chance of the (whole) minutes played under a normal clipped to 0-48."""
    lo = np.where(actual <= 0.5, -np.inf, (actual - 0.5 - expected) / sd)
    hi = np.where(actual >= 47.5, np.inf, (actual + 0.5 - expected) / sd)
    return np.log(np.maximum(special.ndtr(hi) - special.ndtr(lo), 1e-12))


def _curve(expected, sq):
    x = np.stack([np.ones_like(expected), expected, expected ** 2], axis=1)
    return [float(v) for v in np.linalg.lstsq(x, sq, rcond=None)[0]]


def _blend(hist, miss, counts, train, loglik):
    where = np.array([p or "" for p in hist.position], dtype=object)[hist.player]
    return fit_blend(hist.player, hist.season, where, miss, counts, train, loglik,
                     sorted(set(where) - {""}), relative=False)


def fit_minutes(hist, train_season):
    ok = (hist.recent_w > nba_ranges.MIN_RECENT_GAMES) & (hist.behind >= nba_ranges.MIN_HISTORY)
    tr = ok & train_season
    fill = _curve(hist.recent[tr], (hist.minutes[tr] - hist.recent[tr]) ** 2)
    c = around(hist)
    trc = tr & np.isfinite(c)
    centred = _curve(c[trc], (hist.minutes[trc] - c[trc]) ** 2)
    z, ok = hist.minutes_misses(fill)

    def ll(f, m):
        return minutes_loglik(hist.minutes[m], hist.recent[m], nba_ranges.minutes_sd(fill, hist.recent[m], f[m]))
    part, factor = _blend(hist, z, ok, tr, ll)
    return dict(part, fill=[round(x, 5) for x in fill], props=[round(x, 5) for x in centred]), factor


def fit_stat(hist, j, train_season):
    mu = hist.rate[:, j] * hist.minutes
    y = hist.stats[:, j]
    _z, ok = hist.stat_misses(j, 1.0, 0.0)
    tr = ok & train_season
    phi, tau = fit_count_shape(y[tr], mu[tr])
    z, ok = hist.stat_misses(j, phi, tau)

    def ll(f, m):
        return ranges.nb_logpmf(y[m], mu[m], ranges.nb_size(mu[m], f[m], phi, tau))
    part, factor = _blend(hist, z, ok, tr, ll)
    return dict(part, phi=phi, tau=tau), factor


def shot_mix(hist, shots):
    """[games, 2]: every player's mix of points before each game."""
    before = ranges.past_sums(hist.player, hist.season, hist.point_sources(), shots["season_decay"])[0]
    return nba_shots.player_mix(before, shots)


def fit_shots(hist, train_season):
    """How threes, twos and free throws spread given his minutes and his rate and mix before the game."""
    source = hist.point_sources()
    mu = hist.rate[:, STATS.index("pts")] * hist.minutes
    _z, ok = hist.stat_misses(STATS.index("pts"), 1.0, 0.0)
    tr = ok & train_season
    total = source[train_season].sum(0)
    league = [round(float(x), 3) for x in total[1:] / total[0]]
    counts = [source[:, 1] / 3.0, (source[:, 0] - source[:, 1] - source[:, 2]) / 2.0, source[:, 2]]
    best = None
    for decay in DECAYS:
        for prior in MIX_PRIORS:
            part = {"mix": league, "prior": prior, "season_decay": decay}
            mix = shot_mix(hist, part)
            shares = (mix[:, 0] / 3.0, (1.0 - mix.sum(1)) / 2.0, mix[:, 1])
            loss, spread = 0.0, []
            for y, share in zip(counts, shares):
                m, k = np.maximum((mu * share)[tr], 1e-6), y[tr]
                o = optimize.minimize_scalar(lambda s: -float(ranges.nb_logpmf(k, m, m / s).mean()), bounds=(0.002, 4.0),
                                             method="bounded", options={"xatol": 1e-4})
                loss, spread = loss + o.fun, spread + [round(1.0 + float(o.x), 3)]
            if best is None or loss < best[0] - 1e-9:
                best = (loss, dict(part, spread=spread))
    return best[1]


def shots_loglik(y, mean, expected, sd, mix, spread):
    mu = mean[:, None] * _scales(expected, sd)
    p = nba_shots.Curves(y, mix, spread)(mu) - nba_shots.Curves(y - 1, mix, spread)(mu)
    return np.log(np.maximum(p.mean(1), 1e-12))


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


def fit(con) -> Dict[str, Any]:
    """-> {"ranges": the setting fitted on all seasons, "report": {part: held-out gain, se, n, ...}}."""
    hist = nba_ranges.History(con, None, nba_db.DEFAULT_SETTINGS, pool_season=EVAL_SEASONS[0] - 1)
    ev = np.isin(hist.season, EVAL_SEASONS)
    judged = ev & (hist.recent_w > nba_ranges.MIN_RECENT_GAMES) & (hist.behind >= 2 * nba_ranges.MIN_HISTORY) \
        & (hist.recent >= MIN_PROJECTED)
    centre = around(hist)
    known = judged & np.isfinite(centre)      # the 'props' curve is judged around the surrounding games' average
    parts = ["minutes", "minutes_props"] + STATS + ["pts_shots"]      # pts_shots: against the fitted points curve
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
        tk = known & (hist.season == s)
        folds["minutes_props"][s] = part
        gain["minutes_props"][tk] = (
            minutes_loglik(hist.minutes[tk], centre[tk], nba_ranges.minutes_sd(part["props"], centre[tk], mf[tk]))
            - minutes_loglik(hist.minutes[tk], centre[tk], OLD_MINUTES_SD))
        for j, stat in enumerate(STATS):
            part, f = fit_stat(hist, j, train)
            folds[stat][s] = part
            y, mean = hist.stats[te, j], np.maximum(hist.rate[te, j] * hist.recent[te], 1e-4)
            gain[stat][te] = (new_stat_loglik(y, mean, hist.recent[te], sd, f[te], part["phi"], part["tau"])
                              - old_stat_loglik(stat, y, mean, hist.recent[te]))
            if stat == "pts":
                one_curve = new_stat_loglik(y, mean, hist.recent[te], sd, f[te], part["phi"], part["tau"])
                shots = folds["pts_shots"][s] = fit_shots(hist, train)
                gain["pts_shots"][te] = shots_loglik(y, mean, hist.recent[te], sd, shot_mix(hist, shots)[te],
                                                     shots["spread"]) - one_curve
    report = {}
    for p in parts:
        rows = np.isfinite(gain[p])
        g, who = gain[p][rows], hist.player[rows]
        se = clustered_se(g, who)
        report[p] = {"n": int(rows.sum()), "players": int(len(set(who))), "gain": round(float(g.mean()), 5),
                     "se": round(se, 5), "adopted": bool(g.mean() > 2 * se),
                     "seasons": {str(s): round(float(gain[p][rows & (hist.season == s)].mean()), 5)
                                 for s in EVAL_SEASONS}, "folds": {str(s): f for s, f in folds[p].items()}}
    if not (report["minutes"]["adopted"] and report["minutes_props"]["adopted"]):
        raise RuntimeError("the minutes range did not beat the old one: nothing to adopt")     # stats build on it
    minutes, _ = fit_minutes(hist, ev)
    stats = {}
    for j, stat in enumerate(STATS):
        if report[stat]["adopted"]:
            stats[stat], _ = fit_stat(hist, j, ev)
    if report["pts"]["adopted"] and report["pts_shots"]["adopted"]:
        stats["pts"] = {"shots": fit_shots(hist, ev)}
    return {"ranges": {"minutes": minutes, "stats": stats}, "report": report}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    ap.add_argument("--json", default=None, help="also save the full result here")
    a = ap.parse_args()
    con = sqlite3.connect("file:%s?mode=ro" % Path(a.db or nba_db.DB_PATH).resolve().as_posix(), uri=True)
    res = fit(con)
    print("%-13s %7s %10s %8s  %s" % ("part", "games", "gain", "se", "adopted / by season"))
    for p, r in res["report"].items():
        print("%-13s %7d %+10.4f %8.4f  %s %s" % (p, r["n"], r["gain"], r["se"], r["adopted"], r["seasons"]))
    print(json.dumps(res["ranges"], indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
