"""Implied-minutes stat weights fitted on box-score history (ADR 0018). Sets the default weights
(nba_db.DEFAULT_SETTINGS["implied_weights"]); the props fit (fp.model.nba_implied_weights) is the check.

Why rate error is minutes error: a stat's implied minutes are market mean / our per-minute rate. If the market's
mean is right (true rate x minutes), that guess is minutes x true rate / our rate, so it misses by exactly as much
as our rate misses. The weights should trust the stats whose rates we get right.

For every played player-game of the evaluation seasons:
  * our rate r_s = the live per-minute rate (fp.model.nba_rates, default rate settings) from games before the day;
  * the true rate is stood in for by his rate over his next WINDOW_GAMES played games of the season (this game
    left out), rho_s = window rate / our rate, so the stat's implied minutes = minutes x rho_s;
  * implied minutes = minutes x sum(a_s rho_s), a_s = w_s c_s / sum(w c), c_s = e/(e+1) as live
    (e = r_s x recent minutes), exactly nba_minutes.implied_minutes;
  * loss = (minutes error)^2 minus the part that is only the window's counting noise (a market line has none):
    minutes^2 x [(sum a rho - 1)^2 - sum_st a_s a_t N_st], N = the window rates' Poisson covariance / (r_s r_t)
    (points: 2s, 3s and free throws counted as made shots; points and 3PM share the made 3s). Without this,
    rare stats (blocks, steals) would look worse than they are.
Weights for the stats that get props (PROP_STATS) are fitted together; turnovers (rarely propped) are then fitted
with those held. Seasons are scored leave-one-season-out against the old weights and equal weights.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from typing import Dict, List, Optional

import numpy as np
from scipy import optimize

from fp import nba_db
from fp.model import nba_minutes, nba_rates, nba_tuning

KIND = "implied_weights_box"
STATS = list(nba_db.STATS)
NSTAT = len(STATS)
PROP_STATS = ["pts", "reb", "ast", "fg3m", "stl", "blk"]   # the stats RotoWire posts props for (tov: almost never)
WINDOW_GAMES = 10       # the stand-in true rate: his next this many played games of the season ...
WINDOW_MIN_GAMES = 5    # ... at least this many ...
WINDOW_MIN_MINUTES = 100.0   # ... and this many minutes
CAVEATS = [
    "Assumes the market's stat lines are right and only our rates miss: a line that moves for usage (a star "
    "teammate out) rather than minutes is not seen here. The props fit checks that once it has enough days.",
    "The true rate is stood in for by his next 10 games; their counting noise is taken out of the error.",
    "Every stat is treated as propped (turnovers are fitted after the others, as their props are rare).",
    "Squared minutes error (the noise correction needs it), weighted by minutes played.",
]
_PTS, _FG3 = STATS.index("pts"), STATS.index("fg3m")


def latest(con) -> dict:
    row = con.execute("SELECT tuned_at, params, results FROM backtest_tuning WHERE kind = ? "
                      "ORDER BY tuned_at DESC LIMIT 1", (KIND,)).fetchone()
    if row is None:
        return {"tuned_at": None}
    return {"tuned_at": row[0], "params": json.loads(row[1]), "results": json.loads(row[2])}


def build_rows(con, settings: Optional[dict] = None, eval_seasons=nba_tuning.EVAL_SEASONS) -> dict:
    """Arrays over the evaluation seasons' played player-games with a full window: M [n] minutes, R [n, S] our
    rates, C [n, S] reliability factors, RHO [n, S] window rate / our rate, N [n, S, S] noise covariance of rho,
    season [n], pid [n]."""
    settings = settings or nba_db.get_settings(con)
    params = settings["rate_params"]
    hls, decs, ks = nba_tuning._grids(params)
    # nba_tuning._load's rows plus made 2s, 3s, free throws (points noise), from one query so they line up
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    cols = ", ".join("COALESCE(b.%s, 0)" % s for s in STATS)
    full = con.execute(
        "SELECT g.game_day, g.season, b.player_id, b.minutes, " + cols + ", COALESCE(b.fgm, 0) - COALESCE(b.fg3m, 0), "
        "COALESCE(b.fg3m, 0), COALESCE(b.ftm, 0) FROM box_scores b JOIN games g ON g.game_id = b.game_id "
        "WHERE b.played = 1 AND b.minutes > 0 AND b.player_id IS NOT NULL AND g.season IS NOT NULL "
        "AND g.season_type IN (" + types + ") ORDER BY g.game_day, g.game_id").fetchall()
    rows = [tuple(r[:4 + NSTAT]) for r in full]
    shots = [tuple(r[4 + NSTAT:]) for r in full]
    st = nba_tuning._Walk(con, rows, hls, decs)
    choice = [nba_tuning._index(hls, decs, ks, params[s]) for s in STATS]
    recent_n = int(settings["recent_games"])

    seq: Dict[tuple, List[int]] = {}       # (player, season) -> row indices in game order
    R_all = np.full((len(rows), NSTAT), np.nan)
    rec_all = np.full(len(rows), np.nan)
    last: Dict[tuple, List[float]] = {}
    pos = [0]

    def step(chunk):
        i0 = pos[0]
        season = chunk[0][1]
        pix = np.array([st.pid_ix[r[2]] for r in chunk])
        if season in eval_seasons:
            W, prior, _src = st.day(season, pix)
            for j in range(NSTAT):
                hi, di, ki = choice[j]
                R_all[i0:i0 + len(chunk), j] = nba_tuning._rate(W[:, hi], prior[:, di], st.sw[di], ks[ki])[:, j]
            for k, (r, p) in enumerate(zip(chunk, pix)):
                lst = last.get((int(p), season))
                if lst:
                    tail = lst[-recent_n:]
                    rec_all[i0 + k] = sum(tail) / len(tail)
        for k, (r, p) in enumerate(zip(chunk, pix)):
            last.setdefault((int(p), r[1]), []).append(r[3])
            seq.setdefault((int(p), r[1]), []).append(i0 + k)
        st.add(chunk)
        pos[0] += len(chunk)

    nba_tuning._walk_days(rows, step)

    mins = np.array([r[3] for r in rows], dtype=float)
    stat = np.array([list(r[4:]) for r in rows], dtype=float)
    sh = np.array(shots, dtype=float).reshape(-1, 3)
    out_i, win_m, win_s, win_sh = [], [], [], []
    for (p, season), ix in seq.items():
        if season not in eval_seasons:
            continue
        ix = np.array(ix)
        cm = np.concatenate([[0.0], np.cumsum(mins[ix])])
        cs = np.vstack([np.zeros(NSTAT), np.cumsum(stat[ix], axis=0)])
        ch = np.vstack([np.zeros(3), np.cumsum(sh[ix], axis=0)])
        for k in range(len(ix)):
            hi = min(len(ix), k + 1 + WINDOW_GAMES)
            if hi - (k + 1) < WINDOW_MIN_GAMES:
                break
            wm = cm[hi] - cm[k + 1]
            if wm < WINDOW_MIN_MINUTES:
                continue
            out_i.append(ix[k])
            win_m.append(wm)
            win_s.append(cs[hi] - cs[k + 1])
            win_sh.append(ch[hi] - ch[k + 1])
    out_i = np.array(out_i, dtype=int)
    wm = np.array(win_m, dtype=float)
    ws = np.array(win_s, dtype=float).reshape(-1, NSTAT)
    wh = np.array(win_sh, dtype=float).reshape(-1, 3)
    R = R_all[out_i]
    ok = np.isfinite(R).all(axis=1) & (R > 0).all(axis=1)
    out_i, wm, ws, wh, R = out_i[ok], wm[ok], ws[ok], wh[ok], R[ok]
    M = mins[out_i]
    rec = rec_all[out_i]
    e = R * np.where(np.isnan(rec), nba_minutes.DEFAULT_RECENT, rec)[:, None]
    C = e / (e + 1.0)
    RHO = (ws / wm[:, None]) / R
    # Poisson covariance of the window counts: diagonal = counts; points = 4 x 2s + 9 x 3s + free throws;
    # points-3PM covariance = 3 x 3s.
    cnt_var = ws.copy()
    cnt_var[:, _PTS] = 4.0 * wh[:, 0] + 9.0 * wh[:, 1] + wh[:, 2]
    N = np.zeros((len(M), NSTAT, NSTAT))
    idx = np.arange(NSTAT)
    N[:, idx, idx] = cnt_var
    N[:, _PTS, _FG3] = N[:, _FG3, _PTS] = 3.0 * wh[:, 1]
    N /= (wm[:, None, None] ** 2) * R[:, :, None] * R[:, None, :]
    seasons = np.array([rows[i][1] for i in out_i], dtype=int)
    pids = np.array([st.pid_ix[rows[i][2]] for i in out_i], dtype=int)
    return {"M": M, "R": R, "C": C, "RHO": RHO, "N": N, "season": seasons, "pid": pids}


def row_loss(d: dict, w: np.ndarray) -> np.ndarray:
    """Per-row noise-corrected squared minutes error of weights w [S] (zero weight = stat left out)."""
    a = d["C"] * w[None, :]
    a = a / a.sum(axis=1, keepdims=True)
    err = (a * d["RHO"]).sum(axis=1) - 1.0
    noise = np.einsum("ns,nst,nt->n", a, d["N"], a)
    return d["M"] ** 2 * (err ** 2 - noise)


def _sub(d: dict, m: np.ndarray) -> dict:
    return {k: v[m] for k, v in d.items()}


def fit(d: dict) -> np.ndarray:
    """Weights [S], largest 1: PROP_STATS together, then tov with them held."""
    if len(d["M"]) == 0:
        return np.zeros(NSTAT)
    js = [STATS.index(s) for s in PROP_STATS]
    jt = STATS.index("tov")

    def w_of(theta):
        w = np.zeros(NSTAT)
        w[js] = np.exp(np.clip(theta, -10.0, 10.0))
        return w

    res = optimize.minimize(lambda t: float(row_loss(d, w_of(t)).mean()), np.zeros(len(js)),
                            method="Nelder-Mead", options={"maxiter": 4000, "xatol": 1e-3, "fatol": 1e-6})
    w = w_of(res.x)
    w = w / w.max()
    r2 = optimize.minimize_scalar(lambda t: float(row_loss(d, np.where(np.arange(NSTAT) == jt, np.exp(t), w)).mean()),
                                  bounds=(-10.0, 2.0), method="bounded")
    w[jt] = float(np.exp(r2.x))
    return w / w.max()


def _round_w(w: np.ndarray) -> Dict[str, float]:
    return {s: round(float(v) * 20) / 20 for s, v in zip(STATS, w)}


def evaluate(d: dict) -> dict:
    old = np.array([nba_minutes.BASE_WEIGHT[s] for s in STATS])
    equal = np.ones(NSTAT)
    fitted_all = fit(d)
    seasons = sorted(set(int(s) for s in d["season"]))
    oof = np.full(len(d["M"]), np.nan)
    by_season = []
    if len(seasons) >= 2:
        for s in seasons:
            te = d["season"] == s
            w = fit(_sub(d, ~te))
            oof[te] = row_loss(_sub(d, te), w)
            by_season.append({"season": s, "weights": _round_w(w)})
    base = row_loss(d, old)
    out = []
    for name, loss, w in [("old (1 / .5 / .25)", base, old), ("equal", row_loss(d, equal), equal),
                          ("fitted (scored on other seasons)", oof, fitted_all)]:
        ok = ~np.isnan(loss)
        if not ok.any():
            continue
        diff = loss[ok] - base[ok]
        mu = float(diff.mean())
        pid = d["pid"][ok]
        se = float(np.sqrt(((np.bincount(pid, weights=diff) - np.bincount(pid) * mu) ** 2).sum()) / len(diff))
        out.append({"name": name, "weights": _round_w(w), "rows": int(ok.sum()),
                    "minutes_rmse": float(np.sqrt(max(loss[ok].mean(), 0.0))),
                    "vs_old": None if name.startswith("old") else {"diff_mse": mu, "se": se}})
    per_stat = []
    for j, s in enumerate(STATS):
        one = np.where(np.arange(NSTAT) == j, 1.0, 0.0)
        per_stat.append({"stat": s, "minutes_rmse": float(np.sqrt(max(row_loss(d, one).mean(), 0.0)))})
    return {"fitted": _round_w(fitted_all), "candidates": out, "per_stat": per_stat, "by_season": by_season,
            "rows": int(len(d["M"])), "seasons": seasons, "caveats": list(CAVEATS)}


def tune(con, now: Optional[dt.datetime] = None) -> dict:
    t0 = time.perf_counter()
    now = now or dt.datetime.now(dt.timezone.utc)
    tuned_at = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    settings = nba_db.get_settings(con)
    results = evaluate(build_rows(con, settings))
    results["seconds"] = round(time.perf_counter() - t0, 2)
    params = {"rate_params": settings["rate_params"], "recent_games": settings["recent_games"],
              "window_games": WINDOW_GAMES, "window_min_games": WINDOW_MIN_GAMES,
              "window_min_minutes": WINDOW_MIN_MINUTES, "current": settings.get("implied_weights")}
    con.execute("INSERT OR REPLACE INTO backtest_tuning (kind, tuned_at, params, results) VALUES (?,?,?,?)",
                (KIND, tuned_at, json.dumps(params), json.dumps(results)))
    con.commit()
    return {"tuned_at": tuned_at, "params": params, "results": results}


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Fit the implied-minutes stat weights on NBA box scores.")
    ap.add_argument("--db", default=None, help="NBA database path (default: the app's)")
    args = ap.parse_args(argv)
    con = nba_db.connect(args.db) if args.db else nba_db.connect()
    try:
        out = tune(con)
    finally:
        con.close()
    r = out["results"]
    print("tuned_at %s  rows %d  seasons %s  %.1fs" % (out["tuned_at"], r["rows"], r["seasons"], r["seconds"]))
    for c in r["candidates"]:
        vs = "" if c["vs_old"] is None else "  vs old %+.3f +- %.3f (MSE)" % (c["vs_old"]["diff_mse"], c["vs_old"]["se"])
        print("%-34s rmse %6.3f%s" % (c["name"], c["minutes_rmse"], vs))
        print("    " + " ".join("%s %g" % (s, c["weights"][s]) for s in STATS))
    for b in r["by_season"]:
        print("  fit without %d: %s" % (b["season"], " ".join("%s %g" % (s, b["weights"][s]) for s in STATS)))
    print("  one stat alone (rmse): " + " ".join("%s %.2f" % (p["stat"], p["minutes_rmse"]) for p in r["per_stat"]))
    print("fitted:", r["fitted"])


if __name__ == "__main__":
    main()
