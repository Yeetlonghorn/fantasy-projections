"""Fits the setting `play_chance` (fp.model.nba_play_chance, ADR 0032) on box scores. Evidence only: prints and stores
the result (backtest_tuning, kind 'play_chance'), never writes settings.

The replay is fp.model.nba_fill_fit's, same draws: who had props, how far those miss and who was injured rather than
benched come from the saved days. In order, each step on the one before:
  1. the fitted fill's minutes. All seasons: the current `fill_fit` numbers. A season being scored: refitted without it.
  2. the chance to play: logistic on those minutes and starting.
  3. the numbers behind minutes if he plays, minimizing the squared error of the EXPECTED minutes (benched = 0).
  4. the variance of real minutes around minutes if he plays, over the players who entered.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from concurrent.futures import ProcessPoolExecutor
from typing import List, Optional

import numpy as np
from scipy import optimize

from fp import nba_db
from fp.model import nba_fill, nba_fill_fit, nba_play_chance

KIND = "play_chance"
RIDGE = 1.0     # every starter in a box score played, so without it the starter number grows without end
CAVEATS = nba_fill_fit.CAVEATS[:2] + [
    "Minutes only, before the points fit. The daily backtest (variants play_chance, fill_fit) scores the whole thing."]


def predict(d: dict, q: dict, p: np.ndarray) -> np.ndarray:
    """Expected minutes of every row of nba_fill_fit.build's arrays: nba_play_chance.team_split, then the split."""
    m, n = q["minutes"], len(d["y"])
    w = nba_fill.game_weight(m, d["age"]) * np.exp(-m["sim_all"] * d["diff"] - m["sim_same"] * d["same"]) * d["z"] \
        * (d["m"] > 0)
    k = m["prior_games"]
    b = (np.bincount(d["row"], w * d["m"], n) + k * nba_fill.prior(m, d["starts"], d["elsewhere"])) \
        / (np.bincount(d["row"], w, n) + k)
    return nba_fill_fit.split(d, nba_play_chance.weight(m, p, np.maximum(b, nba_fill.MIN_BASELINE)),
                              nba_fill_fit.team_mix(d, m), m["group_weight"], 1.0)


def if_plays(expected: np.ndarray, p: np.ndarray) -> np.ndarray:
    return expected / np.maximum(p, np.minimum(expected / nba_play_chance.MAX_IF_PLAYS, 1.0))


def _unpack(x: np.ndarray) -> dict:
    return dict(nba_fill_fit._unpack(x[:-1]), chance_power=float(np.exp(np.clip(x[-1], -5.0, 5.0))))


def fit(d: dict, fill_fit: Optional[dict] = None, maxfun: int = 700) -> dict:
    """fill_fit None = fit it on d first."""
    fill = fill_fit or nba_fill_fit.fit(d, maxfun)
    now, on = nba_fill_fit.predict(d, fill), d["y"] > 0
    coef = nba_fill_fit._logit(nba_play_chance.design(now, d["starts"]), on.astype(float), RIDGE)
    p = nba_play_chance.chance(coef, now, d["starts"])
    share = nba_fill_fit.SHARE
    x0 = np.array([np.log(fill[k] / (1 - fill[k])) if k in share else np.log(fill[k]) for k in nba_fill.PARAMS] + [0.0])
    r = optimize.minimize(lambda x: float(((predict(d, {"minutes": _unpack(x)}, p) - d["y"]) ** 2).mean()), x0,
                          method="L-BFGS-B", options={"maxfun": maxfun, "eps": 1e-3, "ftol": 1e-6})
    q = {"chance": [float(v) for v in coef], "minutes": _unpack(r.x)}
    mu = np.clip(if_plays(predict(d, q, p), p), 0.5, 44.0)[on]     # a handful past 44 would bend the curve
    q["spread"] = [float(v) for v in np.linalg.lstsq(np.column_stack([np.ones_like(mu), mu, mu ** 2]),
                                                     (d["y"][on] - mu) ** 2, rcond=None)[0]]
    return {"fill_fit": fill, "play_chance": q}


def _job(args):
    return fit(*args)


def _apply(d: dict, f: dict):
    now = nba_fill_fit.predict(d, f["fill_fit"])
    p = nba_play_chance.chance(f["play_chance"]["chance"], now, d["starts"])
    return now, p, predict(d, f["play_chance"], p)


def evaluate(d: dict, fill_fit: dict, workers: int = 5) -> dict:
    seasons = sorted(set(int(s) for s in d["season"]))
    jobs = [(d, fill_fit)] + ([(nba_fill_fit.subset(d, d["season"] != s),) for s in seasons] if len(seasons) > 1 else [])
    if workers > 1:
        with ProcessPoolExecutor(min(workers, len(jobs))) as ex:
            fits = list(ex.map(_job, jobs))
    else:
        fits = [fit(*x) for x in jobs]
    out = {"fitted": fits[0]["play_chance"], "seasons": [], "caveats": CAVEATS}
    if len(seasons) < 2:
        return out
    y, rs, err = d["y"], d["season"][d["case"]], nba_fill_fit._err
    now, p, new = np.zeros(len(y)), np.zeros(len(y)), np.zeros(len(y))
    for s, f in zip(seasons, fits[1:]):
        m = rs == s
        now[m], p[m], new[m] = (v[m] for v in _apply(d, f))
        out["seasons"].append(dict(f, season=s, before=err(now[m], y[m]), fitted=err(new[m], y[m])))
    on, cond = y > 0, if_plays(new, p)
    for name, m in (("all", rs > 0), ("entered", on), ("newly_out", d["newly_out"])):
        out[name] = {"before": err(now[m], y[m]), "fitted": err(new[m], y[m])}
    out["if_plays_entered"] = err(cond[on], y[on])
    out["chance"] = [{"from": lo, "to": hi, "rows": int(m.sum()), "said": round(float(p[m].mean()), 3),
                      "entered": round(float(on[m].mean()), 3)}
                     for lo, hi in ((0, .2), (.2, .4), (.4, .6), (.6, .8), (.8, .9), (.9, 1.01))
                     for m in [(p >= lo) & (p < hi)] if m.any()]
    out["chance_raised"] = int((new / p > nba_play_chance.MAX_IF_PLAYS).sum())
    x = np.bincount(d["case"], (new - y) ** 2 - (now - y) ** 2)
    out["mse_diff"] = {"mean": round(float(x.sum() / len(y)), 2),
                       "se": round(float(x.std() * np.sqrt(len(x)) / len(y)), 2)}   # by team-game
    return out


def _short(q: dict) -> dict:
    return {"chance": [float("%.4g" % v) for v in q["chance"]],
            "minutes": {k: float("%.3g" % v) for k, v in q["minutes"].items()},
            "spread": [float("%.4g" % v) for v in q["spread"]]}


def tune(con, now: Optional[dt.datetime] = None, workers: int = 5) -> dict:
    t0 = time.perf_counter()
    fill = nba_db.get_settings(con).get("fill_fit") or nba_db.DEFAULT_SETTINGS["fill_fit"]
    hist = nba_fill_fit.histories(nba_fill.box_rows(con))
    d = nba_fill_fit.build(hist, nba_fill_fit.saved_day_facts(con, hist))
    res = evaluate(d, fill, workers)
    res["fitted"] = _short(res["fitted"])
    res["seconds"] = round(time.perf_counter() - t0, 1)
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    return {"tuned_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "params": {"fill_fit": fill, "seed": nba_fill_fit.SEED},
            "results": res}


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Fit the NBA chance to play (setting play_chance) on box scores.")
    ap.add_argument("--db", default=None, help="NBA database path (default: the app's)")
    ap.add_argument("--dry-run", action="store_true", help="print only, store nothing")
    args = ap.parse_args(argv)
    con = nba_db.connect(args.db) if args.db else nba_db.connect()
    try:
        out = tune(con)
        if not args.dry_run:
            nba_fill_fit.store(con, out, KIND)
    finally:
        con.close()
    r = out["results"]
    for name in ("all", "entered", "newly_out"):
        if name in r:
            print("%-10s before %s\n%-10s split  %s" % (name, r[name]["before"], "", r[name]["fitted"]))
    print("minutes if he plays, players who entered", r.get("if_plays_entered"))
    for c in r.get("chance", []):
        print("  said %(from).1f-%(to).1f: %(rows)d rows, average said %(said).3f, entered %(entered).3f" % c)
    print("squared error change", r.get("mse_diff"), "chance raised on", r.get("chance_raised"), "rows")
    for s in r["seasons"]:
        print(s["season"], "before", s["before"], "split", s["fitted"], json.dumps(_short(s["play_chance"])))
    print("play_chance =", json.dumps(r["fitted"]), "%.0fs" % r["seconds"])


if __name__ == "__main__":
    main()
