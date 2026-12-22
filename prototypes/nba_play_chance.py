"""PROTOTYPE, evidence only (nothing here is used by the site): does splitting "does he enter the game" from "how many
minutes if he does" improve NBA players without props? Compared with the fitted fill of ADR 0031.

    python prototypes/nba_play_chance.py replay  [--scenario site|listed|benched] [--seed 1] [--out FILE]
Reads the database read-only (FP_NBA_DB or data/nba.db) and writes only the --out pickle.

The replay is fp.model.nba_fill_fit.build's (same draws, same rows for scenario 'site') plus what the split needs.
Every season is scored with numbers fitted on the other seasons.
Scenarios = how "injured or not used" is drawn for a player who did not play:
  site     the current fit: P(injured) from typical minutes only
  listed   P(injured) from typical minutes and whether ESPN's box score lists him that day (fitted on saved statuses)
  benched  extreme: everyone who did not play and is listed was available, everyone not listed was out
"""
from __future__ import annotations

import argparse
import datetime as dt
import pickle
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
from scipy import optimize

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fp import nba_db                                       # noqa: E402
from fp.model import nba_fill, nba_fill_fit, nba_minutes    # noqa: E402

CUR = nba_db.DEFAULT_SETTINGS["fill_fit"]
TARGET = nba_minutes.TEAM_MINUTES
ENTRY = ("e_m", "e_on", "e_pj", "e_role", "e_list", "e_age", "e_diff", "e_same", "e_row")
TEAMGAME = ("mix_case", "mix_age", "mix_diff", "mix_groups")
CASE = ("season", "left", "prop_groups", "game", "case_key")
# play-rate memory: like the minutes baseline but with its own numbers; role = weight of a game in the other role
RATE0 = {"memory_games": 3.0, "memory_decay": 1.5, "sim_all": 0.9, "sim_same": 0.4, "role": 0.5}


def ro(path: Optional[str] = None) -> sqlite3.Connection:
    con = sqlite3.connect("file:%s?mode=ro" % Path(path or nba_db.DB_PATH).resolve().as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    return con


def case_arrays(h, i: int, pool, present, starts, elsewhere, left: float, day: str, injured) -> dict:
    """What the split needs for one team today from its first i games. pool = player indices."""
    M, V, S, L = h.M[:i], h.V[:i], h.S[:i], h.L[:i]
    f = nba_fill.features(M, V, S, h.P, pool, present, starts, injured)
    typ = nba_fill.typical(M)
    pj = nba_fill.p_injured(typ, injured)
    g, a = np.nonzero(V[:, pool])
    e = {"e_m": M[g, pool[a]], "e_on": (M[g, pool[a]] > 0), "e_pj": pj[pool[a]],
         "e_role": S[g, pool[a]] == starts[pool[a]], "e_list": L[g, pool[a]], "e_age": f["age"][g],
         "e_diff": f["diff"][g, a], "e_same": f["same"][g, a], "e_row": a}
    on = M > 0
    seen = on.any(axis=0)
    since = np.where(seen, on[::-1].argmax(axis=0), i)
    recent = M[-5:].sum(axis=0) / np.maximum((M[-5:] > 0).sum(axis=0), 1)       # minutes a now-missing teammate leaves
    gone = np.where(~present, recent, 0.0)
    back = np.where(present & (M[-1] == 0) & (typ > 0), typ * pj, 0.0)
    rest = (dt.date.fromisoformat(day) - dt.date.fromisoformat(h.days[i - 1])).days
    same = h.P @ h.P[pool].T
    r = {"starts": starts[pool], "elsewhere": elsewhere, "P": h.P[pool], "typ": typ[pool], "since": since[pool],
         "played_last": on[-1][pool], "listed_last": L[-1][pool], "season_rate": on[:, pool].sum(0) / np.maximum(
             V[:, pool].sum(0), 1), "n_with": V[:, pool].sum(0), "gone_same": gone @ same - gone[pool] * 0,
         "gone_all": np.full(len(pool), gone.sum()), "back_same": back @ same, "b2b": np.full(len(pool), rest <= 1),
         "n_avail": np.full(len(pool), int((present & (typ > 0)).sum())), "n_team": np.full(len(pool), i)}
    t = {"mix_age": f["age"], "mix_diff": f["team_diff"], "mix_groups": f["groups"]}
    return {"e": e, "r": r, "t": t}


def listed_logit(con, hist):
    """P(injured | did not play, typical minutes, listed in the box score) on the saved days."""
    loc = {(gid, t): (h, i) for _s, t, h in hist for i, gid in enumerate(h.game_ids)}
    X, y = [], []
    for r in con.execute("SELECT game_id, team, player_id, minutes_source FROM backtest_rows WHERE variant='live' "
                         "AND minutes_source IS NOT NULL AND played=0"):
        h, i = loc.get((r[0], r[1]), (None, 0))
        if h is None or i == 0 or r[2] not in h.ix:
            continue
        j = h.ix[r[2]]
        X.append((float(nba_fill.typical(h.M[:i])[j]), h.L[i, j]))
        y.append(r[3] == "out")
    return nba_fill_fit._logit(np.array(X, dtype=float), np.array(y, dtype=float)), len(y)


def build(con, scenario: str = "site", seed: int = 1) -> dict:
    """nba_fill_fit.build with the extras. Same random draws in the same order for scenario 'site'."""
    hist = nba_fill_fit.histories(nba_fill.box_rows(con))
    facts = nba_fill_fit.saved_day_facts(con, hist)
    lc, _n = listed_logit(con, hist)
    rng = np.random.default_rng(seed)
    app: Dict[tuple, list] = {}
    for s, t, h in hist:
        for i, j in zip(*np.nonzero(h.M)):
            app.setdefault((h.ids[j], s), []).append((h.days[i], t, h.M[i, j]))
    E: Dict[str, list] = {k: [] for k in ENTRY}
    T: Dict[str, list] = {k: [] for k in TEAMGAME}
    R: Dict[str, list] = {k: [] for k in ("y", "case", "newly_out", "key")}
    C: Dict[str, list] = {k: [] for k in CASE}
    row = 0
    for s, t, h in hist:
        n = len(h.days)
        last = n - 1 - h.L[::-1].argmax(axis=0)
        for i in range(1, n):
            M = h.M[:i]
            typ = nba_fill.typical(M)
            here = h.V[i] & (last >= i)
            played = h.M[i] > 0
            u = rng.random(len(typ))
            if scenario == "site":
                pi = nba_fill.p_injured(typ, facts["injured"])
            elif scenario == "listed":
                pi = 1 / (1 + np.exp(-(lc[0] + lc[1] * typ + lc[2] * h.L[i])))
            else:
                pi = np.where(h.L[i], 0.0, 1.0)
            hurt = here & ~played & (u < pi)
            avail = here & ~hurt
            c = facts["prop"]
            has = avail & played & (rng.random(len(typ)) < 1 / (1 + np.exp(-(c[0] + c[1] * typ + c[2] * h.S[i]))))
            other = np.full(len(typ), np.nan)
            for j in np.nonzero(avail & ~has)[0]:
                v = [m for d, tm, m in app.get((h.ids[j], s), []) if d < h.days[i] and tm != t]
                if v:
                    other[j] = sum(v) / len(v)
            pool = np.nonzero(avail & ~has & ((typ > 0) | h.S[i] | ~np.isnan(other)))[0]
            pm = np.clip(h.M[i][has] + rng.choice(facts["prop_error"], int(has.sum())), 0, nba_minutes.MAX_MINUTES)
            left = TARGET - pm.sum()
            if len(pool) < 2 or left <= 0:
                continue
            x = case_arrays(h, i, pool, avail, h.S[i], other[pool], left, h.days[i], facts["injured"])
            case = len(C["left"])
            for k, v in x["e"].items():
                E[k].append(v + row if k == "e_row" else v)
            T["mix_case"].append(np.full(i, case))
            for k, v in x["t"].items():
                T[k].append(v)
            for k, v in x["r"].items():
                R.setdefault(k, []).append(v)
            R["y"].append(h.M[i][pool])
            R["case"].append(np.full(len(pool), case))
            R["newly_out"].append(np.full(len(pool), bool((hurt & (M[-1] > 0) & (typ >= 20)).any())))
            R["key"].append(np.array([(h.game_ids[i], h.ids[j]) for j in pool], dtype=object))
            for k, v in (("season", s), ("left", left), ("prop_groups", pm @ h.P[has]), ("game", h.game_ids[i]),
                         ("case_key", (s, t, i))):
                C[k].append(v)
            row += len(pool)
    d = {k: np.concatenate(v) for k, v in list(E.items()) + list(T.items()) + list(R.items())}
    d.update({k: np.array(v) for k, v in C.items()})
    d["injured"] = np.array(facts["injured"])
    d["listed_logit"] = lc
    return d


def subset(d: dict, cases: np.ndarray) -> dict:
    rows = cases[d["case"]]
    ent, tg = rows[d["e_row"]], cases[d["mix_case"]]
    nc, nr = np.cumsum(cases) - 1, np.cumsum(rows) - 1
    out = {}
    for k, v in d.items():
        if k in ("injured", "listed_logit"):
            out[k] = v
            continue
        out[k] = v[ent if k in ENTRY else tg if k in TEAMGAME else cases if k in CASE else rows]
    out["e_row"], out["case"], out["mix_case"] = nr[out["e_row"]], nc[out["case"]], nc[out["mix_case"]]
    return out


def _mix(d, q):
    g = nba_fill.game_weight(q, d["mix_age"]) * np.exp(-q["sim_all"] * d["mix_diff"])
    m = np.column_stack([np.bincount(d["mix_case"], g * d["mix_groups"][:, i], len(d["left"])) for i in range(3)])
    return m / m.sum(axis=1, keepdims=True)


def current(d: dict, q: dict) -> np.ndarray:
    """The current fitted fill (nba_fill_fit.predict) from these arrays."""
    n = len(d["starts"])
    z = np.where(d["e_on"], 1.0, 1.0 - d["e_pj"]) * d["e_role"]
    w = nba_fill.game_weight(q, d["e_age"]) * np.exp(-q["sim_all"] * d["e_diff"] - q["sim_same"] * d["e_same"]) * z
    k = q["prior_games"]
    b = (np.bincount(d["e_row"], w * d["e_m"], n) + k * nba_fill.prior(q, d["starts"], d["elsewhere"])) \
        / (np.bincount(d["e_row"], w, n) + k)
    return nba_fill_fit.split(d, np.maximum(b, nba_fill.MIN_BASELINE), _mix(d, q), q["group_weight"], q["power"])


def if_plays(d: dict, q: dict) -> np.ndarray:
    """Baseline minutes in the games he entered (same weights, benched games left out)."""
    n = len(d["starts"])
    w = nba_fill.game_weight(q, d["e_age"]) * np.exp(-q["sim_all"] * d["e_diff"] - q["sim_same"] * d["e_same"]) \
        * d["e_on"] * d["e_role"]
    k = q["prior_games"]
    return np.maximum((np.bincount(d["e_row"], w * d["e_m"], n) + k * nba_fill.prior(q, d["starts"], d["elsewhere"]))
                      / (np.bincount(d["e_row"], w, n) + k), nba_fill.MIN_BASELINE)


# ---- chance to enter the game -------------------------------------------------------------------------------------
def _lg(p):
    p = np.clip(p, 0.01, 0.99)
    return np.log(p / (1 - p))


def rates(d: dict, r: dict):
    n = len(d["starts"])
    w = nba_fill.game_weight(r, d["e_age"]) * np.exp(-r["sim_all"] * d["e_diff"] - r["sim_same"] * d["e_same"]) \
        * np.where(d["e_role"], 1.0, r["role"])
    z = w * np.where(d["e_on"], 1.0, 1.0 - d["e_pj"])
    play = (np.bincount(d["e_row"], z * d["e_on"], n) + 0.15) / (np.bincount(d["e_row"], z, n) + 0.3)
    lst = (np.bincount(d["e_row"], w * d["e_list"], n) + 0.15) / (np.bincount(d["e_row"], w, n) + 0.3)
    return play, lst


FEATURES = ("one", "play_rate", "listed_rate", "log_now", "log_if", "starts", "need", "ahead", "played_last",
            "listed_last", "since", "season_rate", "newcomer", "gone_same", "gone_all", "back_same", "b2b", "n_avail",
            "n_team", "play_rate2", "log_now2")


def design(d: dict, r: dict, now: np.ndarray, mif: np.ndarray) -> np.ndarray:
    """now = the current fill's minutes, mif = baseline minutes if he plays."""
    play, lst = rates(d, r)
    c, n = d["case"], len(d["left"])
    x = play * mif
    need = np.log(d["left"][c] / np.maximum(np.bincount(c, x, n)[c], 1.0))
    order = np.lexsort((-x, c))
    first = np.r_[0, np.cumsum(np.bincount(c, minlength=n))[:-1]]
    rank = np.empty(len(c))
    rank[order] = np.arange(len(c)) - first[c[order]]
    ln = np.log(np.maximum(now, 0.05))
    return np.column_stack([
        np.ones(len(c)), _lg(play), _lg(lst), ln, np.log(mif), d["starts"], np.clip(need, -2, 2), rank / 5,
        d["played_last"], d["listed_last"], np.log1p(d["since"]), _lg(d["season_rate"]), np.log(1.0 / d["n_with"]
        .clip(1)), d["gone_same"] / 48, d["gone_all"] / 48, d["back_same"] / 48, d["b2b"], d["n_avail"] / 10.0,
        np.log(d["n_team"]), _lg(play) ** 2 / 4, ln ** 2]).astype(float)


def logit_fit(X, y, ridge: float = 1.0):
    b = np.zeros(X.shape[1])
    for _ in range(40):
        p = 1 / (1 + np.exp(-(X @ b)))
        W = np.maximum(p * (1 - p), 1e-9)
        step = np.linalg.solve((X * W[:, None]).T @ X + ridge * np.eye(len(b)), X.T @ (y - p) - ridge * b)
        b = b + step
        if np.abs(step).max() < 1e-7:
            break
    return b


def sig(X, b):
    return 1 / (1 + np.exp(-(X @ b)))


def logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def fit_chance(d: dict, now, mif) -> dict:
    y = (d["y"] > 0).astype(float)

    def un(x):
        return dict({k: float(np.exp(np.clip(v, -6, 6))) for k, v in zip(list(RATE0)[:4], x)},
                    role=float(1 / (1 + np.exp(-x[4]))))

    def loss(x):
        X = design(d, un(x), now, mif)
        return float(logloss(sig(X, logit_fit(X, y)), y).mean())
    x0 = np.r_[[np.log(v) for v in list(RATE0.values())[:4]], 0.0]
    r = un(optimize.minimize(loss, x0, method="L-BFGS-B", options={"maxfun": 150, "eps": 1e-2, "ftol": 1e-6}).x)
    X = design(d, r, now, mif)
    return {"rate": r, "coef": logit_fit(X, y)}


# ---- chance x minutes if he plays ---------------------------------------------------------------------------------
SPLIT = nba_fill.PARAMS + ("chance_power",)


def _un_split(x):
    q = nba_fill_fit._unpack(x[:len(nba_fill.PARAMS)])
    q["chance_power"] = float(np.exp(np.clip(x[-1], -5, 5)))
    return q


def split_minutes(d: dict, q: dict, p: np.ndarray) -> np.ndarray:
    """Expected minutes: the minutes left, split by chance^a x (minutes if he plays)^power."""
    w = np.maximum(p, 1e-4) ** q["chance_power"] * if_plays(d, q) ** q["power"]
    return nba_fill_fit.split(d, w, _mix(d, q), q["group_weight"], 1.0)


def fit_split(d: dict, p: np.ndarray) -> dict:
    x0 = np.array([np.log(CUR[k] / (1 - CUR[k])) if k in nba_fill_fit.SHARE else np.log(CUR[k])
                   for k in nba_fill.PARAMS] + [0.0])
    r = optimize.minimize(lambda x: float(((split_minutes(d, _un_split(x), p) - d["y"]) ** 2).mean()), x0,
                          method="L-BFGS-B", options={"maxfun": 500, "eps": 1e-3, "ftol": 1e-6})
    return _un_split(r.x)


def fit_current(d: dict) -> dict:
    x0 = np.array([np.log(CUR[k] / (1 - CUR[k])) if k in nba_fill_fit.SHARE else np.log(CUR[k])
                   for k in nba_fill.PARAMS])
    r = optimize.minimize(lambda x: float(((current(d, nba_fill_fit._unpack(x)) - d["y"]) ** 2).mean()), x0,
                          method="L-BFGS-B", options={"maxfun": 500, "eps": 1e-3, "ftol": 1e-6})
    return nba_fill_fit._unpack(r.x)


def simple_design(now, starts):
    ln = np.log(np.maximum(now, 0.05))
    return np.column_stack([np.ones(len(ln)), ln, ln ** 2, starts])


def fit_all(d: dict) -> dict:
    """Everything fitted on d: current fill, chance model (full and from the current minutes alone), split."""
    q = fit_current(d)
    now, mif = current(d, q), if_plays(d, q)
    ch = fit_chance(d, now, mif)
    p = sig(design(d, ch["rate"], now, mif), ch["coef"])
    sp = fit_split(d, p)
    y = (d["y"] > 0).astype(float)
    m = {"current": q, "chance": ch, "split": sp, "simple": logit_fit(simple_design(now, d["starts"]), y)}
    # spread of minutes if he plays, around expected / chance: variance = a + b m + c m^2
    out = apply(d, m)
    on = d["y"] > 0
    for name, e, pp in (("sd_now", out["now"], out["p"]), ("sd_simple", out["now"], out["p_simple"]),
                        ("sd_split", out["split"], out["p"])):
        mu = np.clip(e / pp, 0.5, 44)[on]
        X = np.column_stack([np.ones_like(mu), mu, mu ** 2])
        m[name] = np.linalg.lstsq(X, (d["y"][on] - mu) ** 2, rcond=None)[0]
    return m


def apply(d: dict, m: dict) -> dict:
    now, mif = current(d, m["current"]), if_plays(d, m["current"])
    p = sig(design(d, m["chance"]["rate"], now, mif), m["chance"]["coef"])
    return {"now": now, "p": p, "split": split_minutes(d, m["split"], p),
            "p_simple": sig(simple_design(now, d["starts"]), m["simple"])}


# ---- scoring ------------------------------------------------------------------------------------------------------
def cse(x, g):
    """Mean and standard error of x clustered by g."""
    _, ix = np.unique(np.asarray(g).astype(str), return_inverse=True)
    mu = x.mean()
    s = np.bincount(ix, x - mu)
    k = len(s)
    return float(mu), float(np.sqrt((s ** 2).sum() * k / max(k - 1, 1)) / len(x))


def score(p, y, g):
    e = p - y
    return {"n": len(y), "mae": np.abs(e).mean(), "rmse": np.sqrt((e ** 2).mean()), "bias": e.mean()}


def versus(new, old, y, g, name=""):
    a, b = score(old, y, g), score(new, y, g)
    da, db = cse(np.abs(new - y) - np.abs(old - y), g), cse((new - y) ** 2 - (old - y) ** 2, g)
    print("  %-34s n %6d  MAE %.3f -> %.3f (%+.3f +- %.3f)  RMSE %.3f -> %.3f (MSE %+.2f +- %.2f)  bias %+.2f -> %+.2f"
          % (name, a["n"], a["mae"], b["mae"], da[0], da[1], a["rmse"], b["rmse"], db[0], db[1], a["bias"], b["bias"]))


def auc(p, y):
    from scipy.stats import rankdata
    r, n1 = rankdata(p), y.sum()
    return (r[y > 0].sum() - n1 * (n1 + 1) / 2) / (n1 * (len(y) - n1))


def chance_report(p, y, g, name=""):
    X = np.column_stack([np.ones(len(p)), _lg(p)])
    b = logit_fit(X, y, 0.0)
    print("  %-34s n %6d  log loss %.4f  Brier %.4f  AUC %.3f  right side of 50%%: %.1f%%  mean %.3f vs %.3f  "
          "slope %.2f" % (name, len(y), logloss(p, y).mean(), ((p - y) ** 2).mean(), auc(p, y),
                          100 * ((p > .5) == (y > 0)).mean(), p.mean(), y.mean(), b[1]))


def reliability(p, y, g, edges=(0, .1, .2, .3, .4, .5, .6, .7, .8, .9, .95, 1.0001)):
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            mu, se = cse(y[m], g[m])
            print("    said %3.0f-%3.0f%%  n %6d  average said %5.1f%%  played %5.1f%% +- %.1f"
                  % (100 * lo, 100 * min(hi, 1), m.sum(), 100 * p[m].mean(), 100 * mu, 100 * se))


def replay(con, scenario, seed, workers=5):
    d = build(con, scenario, seed)
    seasons = sorted(set(int(s) for s in d["season"]))
    with ProcessPoolExecutor(workers) as ex:
        fits = list(ex.map(fit_all, [d] + [subset(d, d["season"] != s) for s in seasons]))
    out = {k: np.zeros(len(d["y"])) for k in ("now", "p", "split", "p_simple")}
    rs = d["season"][d["case"]]
    for s, m in zip(seasons, fits[1:]):
        for k, v in apply(d, m).items():
            out[k][rs == s] = v[rs == s]
    return d, out, dict(zip(["all"] + seasons, fits))


def report(d, o, fits):
    y, on = d["y"], (d["y"] > 0).astype(float)
    g, rs = d["game"][d["case"]], d["season"][d["case"]]
    print("rows %d, team-games %d, games %d, entered %.1f%%, not listed %s" % (
        len(y), len(d["left"]), len(set(g)), 100 * on.mean(), np.round(d["listed_logit"], 2)))
    print("CHANCE TO ENTER (held-out seasons)")
    base = np.array([on[rs != s].mean() for s in rs]) if False else np.full(len(y), on.mean())
    chance_report(np.clip(base, 1e-3, .999) + 1e-9 * np.arange(len(y)), on, g, "everyone the same")
    chance_report(np.clip(np.where(d["played_last"], .8, .2), 0, 1) + 1e-9 * np.arange(len(y)), on, g, "played last game?")
    chance_report(np.clip(d["season_rate"], .02, .98), on, g, "season play rate")
    chance_report(o["p_simple"], on, g, "from current minutes alone")
    chance_report(o["p"], on, g, "full model")
    for s in sorted(set(rs)):
        chance_report(o["p"][rs == s], on[rs == s], g[rs == s], "  full, %d" % s)
    chance_report(o["p"][d["newly_out"]], on[d["newly_out"]], g[d["newly_out"]], "  full, 20+ min newly out")
    print("  gain in log loss, full - simple: %+.4f +- %.4f" % cse(logloss(o["p"], on) - logloss(o["p_simple"], on), g))
    reliability(o["p"], on, g)
    print("EXPECTED MINUTES current -> chance x minutes if he plays")
    no = d["newly_out"]
    for name, m in (("all", on >= 0), ("entered", on > 0), ("did not enter", on == 0), ("20+ min teammate newly out", no),
                    ("  ... entered", no & (on > 0))):
        versus(o["split"][m], o["now"][m], y[m], g[m], name)
    for s in sorted(set(rs)):
        versus(o["split"][rs == s], o["now"][rs == s], y[rs == s], g[rs == s], "season %d" % s)
    print("MINUTES IF HE PLAYS (players who entered): current number -> divided by the chance")
    m = on > 0
    for name, e, p in (("current / chance", o["now"], o["p"]), ("split / chance", o["split"], o["p"])):
        versus(np.minimum(e / p, 48)[m], o["now"][m], y[m], g[m], name)
        versus(np.minimum(e / p, 48)[m & no], o["now"][m & no], y[m & no], g[m & no], name + ", newly out")
    print("  if-plays number over 44 min: %d rows" % ((o["split"] / o["p"] > 44).sum()))
    for lo, hi in ((0, 5), (5, 10), (10, 15), (15, 20), (20, 25), (25, 30), (30, 60)):
        c = o["split"] / o["p"]
        k = m & (c >= lo) & (c < hi)
        if k.sum():
            print("    if plays %2d-%2d: n %5d said %.1f played %.1f" % (lo, hi, k.sum(), c[k].mean(), y[k].mean()))
    f = fits["all"]
    print("chance model", {k: round(v, 3) for k, v in f["chance"]["rate"].items()})
    print("  ", dict(zip(FEATURES, np.round(f["chance"]["coef"], 2))))
    print("split", {k: round(v, 3) for k, v in f["split"].items()})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["replay"])
    ap.add_argument("--scenario", default="site", choices=["site", "listed", "benched"])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--db", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    d, o, fits = replay(ro(a.db), a.scenario, a.seed)
    print("SCENARIO", a.scenario, "seed", a.seed)
    report(d, o, fits)
    if a.out:
        with open(a.out, "wb") as fh:
            pickle.dump({"d": d, "o": o, "fits": fits}, fh)


if __name__ == "__main__":
    main()
