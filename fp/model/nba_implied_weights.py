"""Implied-minutes stat weights fitted on past game days with stored props. Evidence only: the check on the default
weights (nba_db settings implied_weights, fitted on box scores by fp.model.nba_minutes_weights, ADR 0018); never
changes them (the Owner decides).

For every player-game of a finished game day that had single-stat props and played (box score minutes > 0):
  * each propped stat gives its own minutes estimate x_s = market mean / per-minute rate (clipped 0-48), with
    the same reliability factor c_s = e/(e+1) as live (e = rate x recent minutes);
  * a weight vector w gives implied minutes = sum(w c x) / sum(w c), exactly nba_minutes.implied_minutes;
  * the target is the minutes he actually played (early exits and blowouts included: live faces them too).
Named candidates are scored on every row; the fitted vector (minimum minutes MAE) is scored out of sample by
fitting on the other days (day folds), so its error is comparable with the fixed candidates. Differences vs
current are paired per row with a player-clustered standard error.

Market means come from fp.model.nba_props.consensus (stored pre-tip props, the same as live). A finished day's
means are computed once into prop_means, with today's cut for one-sided prices (setting one_sided_hold, ADR 0039):
days saved with another cut are not used and are computed again, so two cuts never mix. Rates and recent minutes use
today's NBA settings and games strictly before each game day.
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
from fp.model import nba_minutes, nba_props, nba_rates

KIND = "implied_weights"
STATS = list(nba_db.STATS)
MIN_DAYS = 14            # game days before the fit may recommend anything
MAX_FOLDS = 5
NEW_DAYS_PER_RUN = 10    # consensus is slow: at most this many new days are cached per call (the rest next time)
CAVEATS = [
    "Minutes only: the target is the minutes actually played, early exits and blowouts included.",
    "Players with props who did not play are left out (that is the OUT step, not these weights).",
    "Rates and recent minutes use today's settings; positions are today's.",
    "The fitted weights are scored on days they were not fitted on.",
]


def _named(current: Dict[str, float]) -> List[dict]:
    cur = {s: float(current.get(s, 0.0)) for s in STATS}
    out = [
        {"name": "current", "weights": cur, "current": True},
        {"name": "equal", "weights": {s: 1.0 for s in STATS}},
        {"name": "old 1 / .5 / .25", "weights": {s: float(nba_minutes.BASE_WEIGHT.get(s, 0.0)) for s in STATS}},
        {"name": "points half", "weights": dict(cur, pts=cur["pts"] * 0.5)},
        {"name": "no points", "weights": dict(cur, pts=0.0)},
        {"name": "points only", "weights": {s: (1.0 if s == "pts" else 0.0) for s in STATS}},
        {"name": "pts/reb/ast only", "weights": {s: (1.0 if s in ("pts", "reb", "ast") else 0.0) for s in STATS}},
    ]
    for c in out:
        c.setdefault("current", False)
    return out


def latest(con) -> dict:
    row = con.execute("SELECT tuned_at, params, results FROM backtest_tuning WHERE kind = ? "
                      "ORDER BY tuned_at DESC LIMIT 1", (KIND,)).fetchone()
    if row is None:
        return {"tuned_at": None}
    return {"tuned_at": row[0], "params": json.loads(row[1]), "results": json.loads(row[2])}


# ---- data ----

def finished_days(con, today: str) -> List[str]:
    """Game days before today with props, whose every game is final."""
    rows = con.execute(
        "SELECT g.game_day, SUM(CASE WHEN g.status = 'final' THEN 0 ELSE 1 END) FROM games g "
        "WHERE g.game_day < ? AND g.game_day IN (SELECT DISTINCT game_day FROM props) "
        "GROUP BY g.game_day ORDER BY g.game_day", (today,)).fetchall()
    return [r[0] for r in rows if not r[1]]


def _cached_days(con, hold: float) -> set:
    """The days whose means are stored and were made with this one-sided cut."""
    return {r[0] for r in con.execute("SELECT game_day FROM prop_means_days WHERE COALESCE(hold, ?) = ?",
                                      (nba_db.ONE_SIDED_HOLD_BEFORE, hold))}


def cache_means(con, days: List[str], hold: float, now: Optional[dt.datetime] = None,
                limit: int = NEW_DAYS_PER_RUN) -> int:
    """Compute and store the single-stat consensus means of days not cached yet with this one-sided cut (oldest
    first, at most limit). Returns the number of days computed."""
    have = _cached_days(con, hold)
    todo = [d for d in days if d not in have][:limit]
    stamp = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for day in todo:
        cons = nba_props.consensus(con, day, hold)
        rows = [(day, pid, m, float(c["mean"])) for (pid, m), c in cons.items()
                if m in nba_db.STATS and c.get("mean") is not None]
        with con:
            con.execute("DELETE FROM prop_means WHERE game_day = ?", (day,))
            con.executemany("INSERT INTO prop_means (game_day, player_id, market, mean) VALUES (?,?,?,?)", rows)
            con.execute("INSERT OR REPLACE INTO prop_means_days (game_day, computed_at, hold) VALUES (?,?,?)",
                        (day, stamp, hold))
    return len(todo)


def _season_recent(con, game_day: str, n: int, ids: List[str]) -> Dict[str, Optional[float]]:
    from fp.model import nba_project
    return nba_project._season_recent(con, game_day, n, ids)


def build_rows(con, days: List[str], settings: Optional[dict] = None) -> dict:
    """Arrays over the cached days' played prop players: X [n, S] minutes estimates (NaN = no prop or no rate),
    C [n, S] reliability factors, y [n] actual minutes, recent [n] (NaN = none), day [n] (index into days_used),
    pid [n] (player index). Also counts of prop players who did not play."""
    settings = settings or nba_db.get_settings(con)
    cached = _cached_days(con, nba_props.one_sided_hold(settings))
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    X, C, y, rec, dix, pids = [], [], [], [], [], []
    days_used: List[str] = []
    pid_ix: Dict[str, int] = {}
    dnp = 0
    for day in days:
        if day not in cached:
            continue
        means: Dict[str, Dict[str, float]] = {}
        for pid, m, v in con.execute("SELECT player_id, market, mean FROM prop_means WHERE game_day = ?", (day,)):
            means.setdefault(pid, {})[m] = v
        if not means:
            continue
        played: Dict[str, float] = {}
        for pid, mins in con.execute(
                "SELECT b.player_id, b.minutes FROM box_scores b JOIN games g ON g.game_id = b.game_id "
                "WHERE g.game_day = ? AND g.season_type IN (" + types + ") AND b.played = 1 AND b.minutes > 0 "
                "AND b.player_id IS NOT NULL", (day,)):
            played[pid] = played.get(pid, 0.0) + float(mins)
        ids = sorted(p for p in means if p in played)
        dnp += sum(1 for p in means if p not in played)
        if not ids:
            continue
        rates = nba_rates.player_rates(con, day, settings, ids)
        recent = _season_recent(con, day, settings["recent_games"], ids)
        d = len(days_used)
        used = False
        for pid in ids:
            rate = (rates.get(pid) or {}).get("rates") or {}
            r_recent = recent.get(pid)
            xs, cs = [], []
            for s in STATS:
                r, m = rate.get(s), means[pid].get(s)
                if m is None or not r or r <= 0:
                    xs.append(np.nan)
                    cs.append(0.0)
                    continue
                e = r * (r_recent if r_recent is not None else nba_minutes.DEFAULT_RECENT)
                xs.append(min(max(m / r, 0.0), nba_minutes.MAX_MINUTES))
                cs.append(e / (e + 1.0))
            if all(np.isnan(v) for v in xs):
                continue
            X.append(xs)
            C.append(cs)
            y.append(played[pid])
            rec.append(np.nan if r_recent is None else float(r_recent))
            dix.append(d)
            pids.append(pid_ix.setdefault(pid, len(pid_ix)))
            used = True
        if used:
            days_used.append(day)
    S = len(STATS)
    return {"X": np.array(X, dtype=float).reshape(-1, S), "C": np.array(C, dtype=float).reshape(-1, S),
            "y": np.array(y, dtype=float), "recent": np.array(rec, dtype=float),
            "day": np.array(dix, dtype=int), "pid": np.array(pids, dtype=int), "days": days_used, "dnp": dnp}


# ---- math ----

def predict(X: np.ndarray, C: np.ndarray, recent: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Projected minutes per row for weights w [S]: nba_minutes.implied_minutes (capped at 48), else recent
    minutes (NaN when neither)."""
    has = ~np.isnan(X)
    wc = np.where(has, C * w[None, :], 0.0)
    den = wc.sum(axis=1)
    num = (wc * np.nan_to_num(X)).sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        imp = np.minimum(num / den, nba_minutes.MAX_MINUTES)
    return np.where(den > 0, imp, recent)


def _vec(w: Dict[str, float]) -> np.ndarray:
    return np.array([float(w.get(s, 0.0)) for s in STATS])


def fit(X: np.ndarray, C: np.ndarray, y: np.ndarray, recent: np.ndarray,
        start: Optional[np.ndarray] = None) -> np.ndarray:
    """Weights [S] (largest = 1) minimizing the mean absolute minutes error. Stats nobody has a prop for keep 0."""
    S = X.shape[1]
    seen = (~np.isnan(X)).any(axis=0)
    if not seen.any() or len(y) == 0:
        return np.zeros(S)

    def weights(theta):
        w = np.zeros(S)
        w[seen] = np.exp(np.clip(theta, -12.0, 12.0))
        return w

    def loss(theta):
        p = predict(X, C, recent, weights(theta))
        ok = ~np.isnan(p)
        return float(np.abs(p[ok] - y[ok]).mean()) if ok.any() else 0.0

    starts = [np.zeros(int(seen.sum()))]
    if start is not None:
        starts.append(np.log(np.maximum(start[seen], 1e-3)))
    best = None
    for s0 in starts:
        res = optimize.minimize(loss, s0, method="Nelder-Mead",
                                options={"maxiter": 4000, "xatol": 1e-3, "fatol": 1e-5})
        if best is None or res.fun < best.fun:
            best = res
    w = weights(best.x)
    return w / w.max() if w.max() > 0 else w


def _paired(abs_err: np.ndarray, base: np.ndarray, pid: np.ndarray) -> dict:
    n = len(abs_err)
    if n == 0:
        return {"diff": None, "se": None}
    diff = abs_err - base
    mean = float(diff.mean())
    sg = np.bincount(pid, weights=diff)
    ng = np.bincount(pid)
    se = float(np.sqrt(((sg - ng * mean) ** 2).sum()) / n)
    return {"diff": mean, "se": se}


def _round_w(w: np.ndarray) -> Dict[str, float]:
    return {s: round(float(v) * 20) / 20 for s, v in zip(STATS, w)}


def evaluate(data: dict, current: Dict[str, float]) -> dict:
    X, C, y, recent, day, pid = data["X"], data["C"], data["y"], data["recent"], data["day"], data["pid"]
    days = data["days"]
    cands = _named(current)
    cur_vec = _vec(current)
    preds = [predict(X, C, recent, _vec(c["weights"])) for c in cands]
    ndays = len(days)
    fitted_all = fit(X, C, y, recent, cur_vec) if len(y) else np.zeros(len(STATS))
    oof = np.full(len(y), np.nan)
    folds = min(MAX_FOLDS, ndays)
    if folds >= 2:
        fold_of = day % folds
        for f in range(folds):
            tr, te = fold_of != f, fold_of == f
            w = fit(X[tr], C[tr], y[tr], recent[tr], cur_vec)
            oof[te] = predict(X[te], C[te], recent[te], w)
    ok = ~np.isnan(y)
    for p in preds:
        ok &= ~np.isnan(p)
    if folds >= 2:
        ok &= ~np.isnan(oof)
    y_ok, pid_ok = y[ok], pid[ok]
    base_abs = np.abs(preds[0][ok] - y_ok)
    out_c = []

    def block(p, name, weights, current_flag=False, fitted=False):
        err = p[ok] - y_ok
        item = {"name": name, "weights": weights, "current": current_flag, "fitted": fitted, "n": int(ok.sum())}
        if len(err):
            item.update({"minutes_mae": float(np.abs(err).mean()), "minutes_rmse": float(np.sqrt((err ** 2).mean())),
                         "minutes_bias": float(err.mean())})
        else:
            item.update({"minutes_mae": None, "minutes_rmse": None, "minutes_bias": None})
        item["paired"] = {"diff": None, "se": None} if current_flag else _paired(np.abs(err), base_abs, pid_ok)
        return item

    for c, p in zip(cands, preds):
        out_c.append(block(p, c["name"], {s: float(v) for s, v in c["weights"].items()}, c["current"]))
    if folds >= 2:
        out_c.append(block(oof, "fitted (scored on other days)", _round_w(fitted_all), fitted=True))

    per_stat = []
    for j, s in enumerate(STATS):
        m = ok & ~np.isnan(X[:, j])
        per_stat.append({"stat": s, "rows": int(m.sum()),
                         "minutes_mae": float(np.abs(X[m, j] - y[m]).mean()) if m.any() else None,
                         "minutes_bias": float((X[m, j] - y[m]).mean()) if m.any() else None})

    fitted = next((c for c in out_c if c["fitted"]), None)
    if ndays < MIN_DAYS:
        rec = ("Not enough game days yet: %d of %d. Keep the current weights." % (ndays, MIN_DAYS))
    elif fitted and fitted["paired"]["diff"] is not None and fitted["paired"]["diff"] < -2 * fitted["paired"]["se"]:
        w = fitted["weights"]
        rec = ("Evidence favours the fitted weights (%s): minutes error %.2f lower on days they were not fitted on. "
               "The weights do not change on their own; the Owner decides."
               % (" / ".join("%s %g" % (s, w[s]) for s in STATS), -fitted["paired"]["diff"]))
    else:
        rec = "No clear winner: keep the current weights; the Owner decides."
    return {"candidates": out_c, "per_stat": per_stat, "recommendation": rec, "rows": int(ok.sum()),
            "rows_dropped": int((~ok).sum()), "did_not_play": int(data["dnp"]), "days": ndays,
            "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
            "min_days": MIN_DAYS, "folds": folds if folds >= 2 else 0, "stats": STATS, "caveats": list(CAVEATS)}


def tune(con, today: str, now: Optional[dt.datetime] = None, limit: int = NEW_DAYS_PER_RUN) -> dict:
    """Cache new finished days' prop means, fit and score the weights, store one backtest_tuning row, return it."""
    t0 = time.perf_counter()
    now = now or dt.datetime.now(dt.timezone.utc)
    tuned_at = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    days = finished_days(con, today)
    settings = nba_db.get_settings(con)
    hold = nba_props.one_sided_hold(settings)
    new = cache_means(con, days, hold, now, limit)
    data = build_rows(con, days, settings)
    current = dict(settings.get("implied_weights") or nba_minutes.BASE_WEIGHT)
    results = evaluate(data, current)
    results["days_waiting"] = len(set(days) - _cached_days(con, hold))
    results["seconds"] = round(time.perf_counter() - t0, 2)
    params = {"current": current, "rate_params": settings.get("rate_params"),
              "recent_games": settings["recent_games"], "one_sided_hold": hold, "min_days": MIN_DAYS,
              "new_days_cached": new}
    con.execute("INSERT OR REPLACE INTO backtest_tuning (kind, tuned_at, params, results) VALUES (?,?,?,?)",
                (KIND, tuned_at, json.dumps(params), json.dumps(results)))
    con.commit()
    return {"tuned_at": tuned_at, "params": params, "results": results}


def main(argv: Optional[List[str]] = None) -> None:
    from fp.nba_status import today_et
    ap = argparse.ArgumentParser(description="Fit the implied-minutes stat weights on past NBA props (evidence only).")
    ap.add_argument("--db", default=None, help="NBA database path (default: the app's)")
    ap.add_argument("--today", default=None, help="ET date; days before it are used (default: today)")
    ap.add_argument("--limit", type=int, default=1000, help="new days whose prop means are computed (default 1000)")
    args = ap.parse_args(argv)
    con = nba_db.connect(args.db) if args.db else nba_db.connect()
    try:
        out = tune(con, args.today or today_et(), limit=args.limit)
    finally:
        con.close()
    r = out["results"]
    print("tuned_at %s  rows %d  days %d (%s to %s)  %.1fs" % (out["tuned_at"], r["rows"], r["days"],
                                                             r["first_day"], r["last_day"], r["seconds"]))
    print("%-32s %7s %7s %7s  %s" % ("candidate", "MAE", "RMSE", "bias", "vs current"))
    for c in r["candidates"]:
        if c["minutes_mae"] is None:
            continue
        p = c["paired"]
        vs = "" if p["diff"] is None else "%+.3f +- %.3f" % (p["diff"], p["se"])
        print("%-32s %7.3f %7.3f %7.3f  %s" % (c["name"], c["minutes_mae"], c["minutes_rmse"], c["minutes_bias"], vs))
        print("    " + " ".join("%s %g" % (s, c["weights"][s]) for s in STATS))
    print(r["recommendation"])


if __name__ == "__main__":
    main()
