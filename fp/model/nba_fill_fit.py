"""Fits every number of the NBA fill baseline (fp.model.nba_fill, setting `fill_fit`) on box scores (ADR 0031).
Evidence only: prints and stores the result (backtest_tuning, kind 'fill_fit'), never writes settings.

Every team-game since 2023-24 is replayed from the games before it. The box scores have no props, so the saved days
(backtest_rows, variant 'live') supply what is missing, measured, not assumed:
  * who has props: logistic in typical minutes and starting, drawn per player;
  * how far prop-implied minutes are from the truth: each prop player's real minutes plus a drawn real error, both
    without what the final margin and overtime of that very game did to them (margin_effect): props are set before
    the game and cannot know that a starter will sit out the end of a blowout;
  * whether a player who did not play was injured (dropped, he would be OUT) or not used: drawn from P(injured).
The minutes the prop players leave are split as the site splits them (the 48-minute limit and the points fit aside),
and the parameters minimize the squared minutes error of the players without props. Each season is scored with
parameters fitted on the other seasons, against the rule before (last 10 games, at least 5; starters at least 27;
split strictly by position group).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from concurrent.futures import ProcessPoolExecutor
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy import optimize

from fp import nba_db
from fp.model import nba_fill, nba_minutes

KIND = "fill_fit"
SEED = 1
TARGET = nba_minutes.TEAM_MINUTES
# Where the search starts (not what it returns) and each parameter's range: positive, or a share of 0-1.
START = {"memory_games": 3.0, "memory_decay": 2.0, "sim_all": 0.8, "sim_same": 0.4, "prior_games": 0.3,
         "prior_starter": 20.0, "prior_bench": 6.0, "traded_share": 0.3, "power": 0.9, "group_weight": 0.2}
SHARE = ("traded_share", "group_weight")
CAVEATS = [
    "Box scores have no props: who had them, and how far they missed, is drawn from the saved days.",
    "Injured or not used is not recorded in box scores: it is drawn from typical minutes, fitted on saved statuses.",
    "Minutes only, before the points fit. The daily backtest (variant fill_old) scores the whole projection.",
]
_ENTRY, _TEAMGAME = ("m", "z", "age", "diff", "same", "row"), ("mix_case", "mix_age", "mix_diff", "mix_groups")


def _logit(X: np.ndarray, y: np.ndarray, ridge: float = 0.0) -> np.ndarray:
    X = np.column_stack([np.ones(len(y)), X])
    s = 2.0 * y - 1.0
    return optimize.minimize(lambda b: np.logaddexp(0.0, -s * (X @ b)).sum() + ridge * (b @ b) / 2.0, np.zeros(X.shape[1]), method="BFGS").x


def histories(rows: List[tuple]) -> List[Tuple[int, str, nba_fill.TeamHistory]]:
    by: Dict[tuple, Dict[str, tuple]] = {}
    pos = {}
    for s, day, gid, team, p, st, m, po in rows:
        by.setdefault((s, team), {}).setdefault(gid, (day, gid, {}))[2][p] = (st, m)
        pos[p] = po
    return [(s, t, nba_fill.TeamHistory(list(g.values()), pos)) for (s, t), g in by.items()]


def margins(con) -> Dict[Tuple[str, str], Tuple[int, int]]:
    """{(game_id, team): (final margin, + = won; overtime periods)}."""
    return {(r[0], r[1]): (r[2] - r[3], r[4] - 4) for r in con.execute(
        "SELECT a.game_id, a.team, a.pts, b.pts, a.periods FROM team_box_scores a JOIN team_box_scores b "
        "ON b.game_id = a.game_id AND b.team = a.opp")}


def _margin_basis(typ, margin, ot) -> np.ndarray:
    a, t = np.abs(np.asarray(margin, dtype=float)) / 10.0, np.asarray(typ, dtype=float) / 10.0
    f = [a, a ** 2, a ** 3, np.asarray(margin, dtype=float) / 10.0, np.asarray(ot, dtype=float)]
    return np.column_stack([v for g in f for v in (g, g * t)])


def fit_margin(hist, by_game: dict, prop: np.ndarray) -> dict:
    """What a game's final margin and overtime do to the minutes of players with props: least squares of real minus
    typical minutes, every player weighted by his chance of having props. Only used to take the result of the game
    being replayed out of its inputs; the site never sees it."""
    typ, y, w, m, ot = [], [], [], [], []
    for _s, t, h in hist:
        for i in range(5, len(h.days)):     # typical minutes from at least 5 team games
            k = nba_fill.typical(h.M[:i])
            on = (h.M[i] > 0) & (k > 0)
            margin, periods = by_game[(h.game_ids[i], t)]
            typ.append(k[on])
            y.append(h.M[i][on] - k[on])
            w.append(1 / (1 + np.exp(-(prop[0] + prop[1] * k[on] + prop[2] * h.S[i][on]))))
            m.append(np.full(int(on.sum()), margin))
            ot.append(np.full(int(on.sum()), periods))
    typ, y, w = np.concatenate(typ), np.concatenate(y), np.concatenate(w)
    X = _margin_basis(typ, np.concatenate(m), np.concatenate(ot))
    mean = w @ X / w.sum()
    A = np.column_stack([np.ones(len(X)), X - mean]) * np.sqrt(w)[:, None]
    return {"games": by_game, "mean": mean, "beta": np.linalg.lstsq(A, y * np.sqrt(w), rcond=None)[0][1:]}


def margin_effect(fitted: dict, game_id: str, team: str, typ: np.ndarray) -> np.ndarray:
    """Minutes that this game's margin and overtime added to players with these typical minutes, against an average
    game."""
    margin, ot = fitted["games"][(game_id, team)]
    n = len(typ)
    return (_margin_basis(typ, np.full(n, margin), np.full(n, ot)) - fitted["mean"]) @ fitted["beta"]


def saved_day_facts(con, hist) -> dict:
    """injured = P(injured | did not play) logistic; prop = P(has props | typical minutes, starts) logistic;
    margin = fit_margin; prop_error = implied minus real minutes of the prop players, without margin_effect."""
    loc = {(gid, t): (h, i) for _s, t, h in hist for i, gid in enumerate(h.game_ids)}
    inj, prop, err = [], [], []
    for r in con.execute(
            "SELECT b.game_id, b.team, b.player_id, b.minutes_source, b.played, b.act_minutes, f.implied_minutes "
            "FROM backtest_rows b LEFT JOIN fp_projections f ON f.run_id = b.run_id AND f.player_id = b.player_id "
            "AND f.scoring = 'dk' WHERE b.variant = 'live' AND b.minutes_source IS NOT NULL").fetchall():
        h, i = loc.get((r[0], r[1]), (None, 0))
        if h is None or i == 0 or r[2] not in h.ix:
            continue
        j = h.ix[r[2]]
        typ = float(nba_fill.typical(h.M[:i])[j])
        is_prop = r[3].startswith("props")
        if not r[4]:
            inj.append((typ, r[3] == "out"))
        if r[3] != "out":
            prop.append((typ, h.S[i, j], is_prop))
        if is_prop and r[6] is not None:
            err.append((r[6] - r[5], r[0], r[1], typ))
    if len(err) < 100 or len({x[1] for x in inj}) < 2:
        raise ValueError("not enough scored game days with props to fit on")
    a, b = np.array(inj, dtype=float), np.array(prop, dtype=float)
    prop_fit = _logit(b[:, :2], b[:, 2])
    margin = fit_margin(hist, margins(con), prop_fit)
    clean = [e + float(margin_effect(margin, g, t, np.array([k]))[0]) for e, g, t, k in err]
    return {"injured": _logit(a[:, :1], a[:, 1]), "prop": prop_fit, "margin": margin, "prop_error": np.array(clean),
            "rows": len(b)}


def build(hist, facts: dict, seed: int = SEED) -> dict:
    """Flat arrays: one entry per (fill player, earlier game), one row per fill player, one case per team-game."""
    rng = np.random.default_rng(seed)
    app: Dict[tuple, list] = {}
    for s, t, h in hist:
        for i, j in zip(*np.nonzero(h.M)):
            app.setdefault((h.ids[j], s), []).append((h.days[i], t, h.M[i, j]))
    E: Dict[str, list] = {k: [] for k in _ENTRY + _TEAMGAME}
    R: Dict[str, list] = {k: [] for k in ("y", "case", "starts", "elsewhere", "P", "before", "newly_out")}
    C: Dict[str, list] = {k: [] for k in ("season", "left", "prop_groups", "before_mix")}
    row = 0
    for s, t, h in hist:
        n_games = len(h.days)
        last = n_games - 1 - h.L[::-1].argmax(axis=0)
        for i in range(1, n_games):
            M = h.M[:i]
            typ = nba_fill.typical(M)
            here = h.V[i] & (last >= i)
            played = h.M[i] > 0
            hurt = here & ~played & (rng.random(len(typ)) < nba_fill.p_injured(typ, facts["injured"]))
            avail = here & ~hurt
            c = facts["prop"]
            has = avail & played & (rng.random(len(typ)) < 1 / (1 + np.exp(-(c[0] + c[1] * typ + c[2] * h.S[i]))))
            other = np.full(len(typ), np.nan)
            for j in np.nonzero(avail & ~has)[0]:
                v = [m for d, tm, m in app.get((h.ids[j], s), []) if d < h.days[i] and tm != t]
                if v:
                    other[j] = sum(v) / len(v)
            pool = np.nonzero(avail & ~has & ((typ > 0) | h.S[i] | ~np.isnan(other)))[0]
            real = h.M[i][has] - margin_effect(facts["margin"], h.game_ids[i], t, typ[has])
            pm = np.clip(real + rng.choice(facts["prop_error"], int(has.sum())), 0, nba_minutes.MAX_MINUTES)
            left = TARGET - pm.sum()
            if len(pool) < 2 or left <= 0:
                continue
            f = nba_fill.features(M, h.V[:i], h.S[:i], h.P, pool, avail, h.S[i], facts["injured"])
            g, a = np.nonzero(f["z"] > 0)
            for k in ("m", "z", "diff", "same"):
                E[k].append(f[k][g, a])
            E["age"].append(f["age"][g])
            E["row"].append(row + a)
            case = len(C["left"])
            E["mix_case"].append(np.full(i, case))
            E["mix_age"].append(f["age"])
            E["mix_diff"].append(f["team_diff"])
            E["mix_groups"].append(f["groups"])
            w10 = M[-10:][:, pool]
            before = w10.sum(axis=0) / np.maximum((w10 > 0).sum(axis=0), min(5, len(w10)))
            R["before"].append(np.maximum(np.where(h.S[i][pool], np.maximum(before, 27.0), before), 1e-9))
            R["y"].append(h.M[i][pool])
            R["case"].append(np.full(len(pool), case))
            R["starts"].append(h.S[i][pool])
            R["elsewhere"].append(other[pool])
            R["P"].append(h.P[pool])
            R["newly_out"].append(np.full(len(pool), bool((hurt & (M[-1] > 0) & (typ >= 20)).any())))
            C["season"].append(s)
            C["left"].append(left)
            C["prop_groups"].append(pm @ h.P[has])
            C["before_mix"].append((M[-10:] @ h.P).sum(axis=0) / M[-10:].sum())
            row += len(pool)
    d = {k: np.concatenate(v) for k, v in list(E.items()) + list(R.items())}
    d.update({k: np.array(v) for k, v in C.items()})
    return d


def split(d: dict, b: np.ndarray, mix: np.ndarray, group_weight: float, power: float) -> np.ndarray:
    """nba_minutes._place for every case at once, without the 48-minute limit."""
    c, n, left = d["case"], len(d["left"]), d["left"]
    w = b ** power
    even = left[c] * w / np.bincount(c, w, n)[c]
    if group_weight == 0:
        return even
    need = np.maximum(0.0, mix * TARGET - d["prop_groups"])
    need = need / np.maximum(need.sum(axis=1, keepdims=True), 1e-9) * left[:, None]
    wg = w[:, None] * d["P"]
    tot = np.column_stack([np.bincount(c, wg[:, g], n) for g in range(3)])
    spill = np.where(tot > 0, 0.0, need).sum(axis=1)
    per = np.where(tot > 0, need / np.where(tot > 0, tot, 1.0), 0.0)
    return (1 - group_weight) * even + group_weight * ((wg * per[c]).sum(axis=1) + even * (spill / left)[c])


def team_mix(d: dict, q: dict) -> np.ndarray:
    """Every case's share of minutes per position group."""
    g = nba_fill.game_weight(q, d["mix_age"]) * np.exp(-q["sim_all"] * d["mix_diff"])
    mix = np.column_stack([np.bincount(d["mix_case"], g * d["mix_groups"][:, i], len(d["left"])) for i in range(3)])
    return mix / mix.sum(axis=1, keepdims=True)


def predict(d: dict, q: dict) -> np.ndarray:
    """Fill minutes of every row: nba_fill.baselines on the flat arrays, then split."""
    n = len(d["y"])
    w = nba_fill.game_weight(q, d["age"]) * np.exp(-q["sim_all"] * d["diff"] - q["sim_same"] * d["same"]) * d["z"]
    k = q["prior_games"]
    b = (np.bincount(d["row"], w * d["m"], n) + k * nba_fill.prior(q, d["starts"], d["elsewhere"])) \
        / (np.bincount(d["row"], w, n) + k)
    return split(d, np.maximum(b, nba_fill.MIN_BASELINE), team_mix(d, q), q["group_weight"], q["power"])


def predict_before(d: dict) -> np.ndarray:
    return split(d, d["before"], d["before_mix"], 1.0, 1.0)


def subset(d: dict, cases: np.ndarray) -> dict:
    rows = cases[d["case"]]
    ent, tg = rows[d["row"]], cases[d["mix_case"]]
    new_case, new_row = np.cumsum(cases) - 1, np.cumsum(rows) - 1
    out = {}
    for k, v in d.items():
        m = ent if k in _ENTRY else tg if k in _TEAMGAME else \
            cases if k in ("season", "left", "prop_groups", "before_mix") else rows
        out[k] = v[m]
    out["row"], out["case"], out["mix_case"] = new_row[out["row"]], new_case[out["case"]], new_case[out["mix_case"]]
    return out


def _unpack(x: np.ndarray) -> dict:
    x = np.clip(x, -9.0, 9.0)
    return {k: float(1 / (1 + np.exp(-v)) if k in SHARE else np.exp(v)) for k, v in zip(nba_fill.PARAMS, x)}


def fit(d: dict, maxfun: int = 700) -> dict:
    x0 = np.array([np.log(START[k] / (1 - START[k])) if k in SHARE else np.log(START[k]) for k in nba_fill.PARAMS])
    r = optimize.minimize(lambda x: float(((predict(d, _unpack(x)) - d["y"]) ** 2).mean()), x0, method="L-BFGS-B",
                          options={"maxfun": maxfun, "eps": 1e-3, "ftol": 1e-6})
    return _unpack(r.x)


def _job(args):
    return fit(args)


def _err(p, y) -> dict:
    e = p - y
    return {"rows": int(len(y)), "mae": round(float(np.abs(e).mean()), 3),
            "rmse": round(float(np.sqrt((e ** 2).mean())), 3), "bias": round(float(e.mean()), 3)}


def evaluate(d: dict, workers: int = 5) -> dict:
    seasons = sorted(set(int(s) for s in d["season"]))
    sets = [d] + ([subset(d, d["season"] != s) for s in seasons] if len(seasons) > 1 else [])
    if workers > 1:
        with ProcessPoolExecutor(min(workers, len(sets))) as ex:
            fits = list(ex.map(_job, sets))
    else:
        fits = [fit(x) for x in sets]
    out = {"fitted": fits[0], "seasons": [], "caveats": CAVEATS}
    if len(seasons) < 2:
        return out
    rs, old, new = d["season"][d["case"]], predict_before(d), np.zeros(len(d["y"]))
    for s, q in zip(seasons, fits[1:]):
        m = rs == s
        new[m] = predict(d, q)[m]
        out["seasons"].append({"season": s, "params": q, "before": _err(old[m], d["y"][m]),
                               "fitted": _err(new[m], d["y"][m])})
    for name, m in (("all", rs > 0), ("newly_out", d["newly_out"])):
        out[name] = {"before": _err(old[m], d["y"][m]), "fitted": _err(new[m], d["y"][m])}
    x = np.bincount(d["case"], (new - d["y"]) ** 2 - (old - d["y"]) ** 2)
    out["mse_diff"] = {"mean": round(float(x.sum() / len(new)), 2),
                       "se": round(float(x.std() * np.sqrt(len(x)) / len(new)), 2)}   # by team-game
    return out


def tune(con, now: Optional[dt.datetime] = None, workers: int = 5) -> dict:
    t0 = time.perf_counter()
    hist = histories(nba_fill.box_rows(con))
    facts = saved_day_facts(con, hist)
    res = evaluate(build(hist, facts), workers)
    sig = {k: float("%.3g" % v) for k, v in res["fitted"].items()}
    sig["injured"] = [float("%.3g" % v) for v in facts["injured"]]
    res["fitted"] = sig
    res["facts"] = {"rows": facts["rows"], "prop": [round(float(v), 3) for v in facts["prop"]],
                    "prop_error_sd": round(float(facts["prop_error"].std()), 2)}
    res["seconds"] = round(time.perf_counter() - t0, 1)
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    return {"tuned_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "params": {"current": nba_db.get_settings(con).get("fill_fit"), "seed": SEED}, "results": res}


def store(con, out: dict, kind: str = KIND) -> None:
    con.execute("INSERT OR REPLACE INTO backtest_tuning (kind, tuned_at, params, results) VALUES (?,?,?,?)",
                (kind, out["tuned_at"], json.dumps(out["params"]), json.dumps(out["results"])))
    con.commit()


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Fit the NBA fill baseline (setting fill_fit) on box scores.")
    ap.add_argument("--db", default=None, help="NBA database path (default: the app's)")
    ap.add_argument("--dry-run", action="store_true", help="print only, store nothing")
    args = ap.parse_args(argv)
    con = nba_db.connect(args.db) if args.db else nba_db.connect()
    try:
        out = tune(con)
        if not args.dry_run:
            store(con, out)
    finally:
        con.close()
    r = out["results"]
    for name in ("all", "newly_out"):
        if name in r:
            print("%-10s before %s\n%-10s fitted %s" % (name, r[name]["before"], "", r[name]["fitted"]))
    print("squared error change", r.get("mse_diff"))
    for s in r["seasons"]:
        print(s["season"], "before", s["before"], "fitted", s["fitted"], {k: round(v, 2) for k, v in s["params"].items()})
    print("facts", r["facts"], "%.0fs" % r["seconds"])
    print("fill_fit =", json.dumps(r["fitted"]))


if __name__ == "__main__":
    main()
