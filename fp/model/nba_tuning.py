"""NBA #14 part B: per-stat per-minute rate settings fitted on box-score history (ADR 0016). Evidence only: never
writes settings.

Every played player-game of the evaluation seasons is predicted as rate x his ACTUAL minutes, rates built exactly
as fp.model.nba_rates builds them (per stat: recency half-life, season decay, shrinkage toward the position pool)
from games strictly before the day. One walk over the game days keeps, per recency factor, decayed sums per
(player, season); every grid point then costs only array arithmetic.

Fitting is leave-one-season-out: each evaluation season is predicted by settings picked (lowest Poisson deviance,
per stat) on the other seasons, so every scored row is out of sample. Setups compared: the site's settings, the
pre-ADR-0016 settings, one shared setting with and without recency, and per-stat settings with and without recency.
'fitted' is the per-stat + recency pick on all seasons: the suggested settings.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from fp import nba_db, nba_markets
from fp.model import nba_rates

KIND = "rate_params"
EVAL_SEASONS = (2025, 2026, 2027)
RECENT_N = (3, 5, 7, 10, 15)
NSEA = nba_rates.NSEA
STATS = list(nba_db.STATS)
NSTAT = len(STATS)
HALF_LIVES: List[Optional[float]] = [None, 7.0, 10.0, 14.0, 17.0, 20.0, 25.0, 34.0, 46.0, 69.0, 138.0]
DECAYS = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
SHRINKAGES = [0.0, 25.0, 50.0, 75.0, 100.0, 150.0, 250.0, 400.0, 600.0, 1000.0, 1500.0]
PREVIOUS = {"half_life": None, "season_decay": 0.5, "shrinkage": nba_rates.LEGACY_SHRINKAGE}  # before ADR 0016
BOOTSTRAP = 500
SETUPS = [
    ("current", "The site's settings"),
    ("previous", "Before Dec 11, 2026: seasons 1/.5/.25/.125, no recency, shrinkage 150, every stat"),
    ("shared", "One setting for every stat, no recency"),
    ("shared_recency", "One setting for every stat, with recency"),
    ("per_stat", "Per stat, no recency"),
    ("per_stat_recency", "Per stat, with recency"),
]
RECENT_LABEL = ("recent minutes as shown for players with props (no longer blended into their minutes); the no-props "
                "fill uses each player's minutes in the team's last 10 games / the games he played (at least 5)")
CAVEATS = [
    "Rates only, using actual minutes: not the whole projection (minutes implied by props also use these rates).",
    "Each season is scored by settings fitted on the other seasons, later ones included: the settings are fitted, "
    "but every prediction uses only games before its day.",
    "The site's settings since Dec 11, 2026 were fitted on these same seasons, so its row is in sample: judge the "
    "method by the per-stat + recency row, which is out of sample.",
    "Only players on current rosters are matched (about a third of 2023-24 rows are not), so pools and "
    "evaluation lean to players who stayed in the league.",
    "Positions are today's.",
    "No DD/TD bonus: not comparable with the daily backtest's DK numbers.",
]
_DK = np.array([nba_markets.DK_SCORING[s] for s in STATS])
_SOURCES = ("history", "position", "league")


def latest(con) -> dict:
    row = con.execute("SELECT tuned_at, params, results FROM backtest_tuning WHERE kind = ? "
                      "ORDER BY tuned_at DESC LIMIT 1", (KIND,)).fetchone()
    if row is None:
        return {"tuned_at": None}
    return {"tuned_at": row[0], "params": json.loads(row[1]), "results": json.loads(row[2])}


def _load(con, before: Optional[str] = None):
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    cols = ", ".join("COALESCE(b.%s, 0)" % s for s in STATS)
    sql = ("SELECT g.game_day, g.season, b.player_id, b.minutes, " + cols + " FROM box_scores b "
           "JOIN games g ON g.game_id = b.game_id WHERE b.played = 1 AND b.minutes > 0 "
           "AND b.player_id IS NOT NULL AND g.season IS NOT NULL AND g.season_type IN (" + types + ")")
    args: tuple = ()
    if before is not None:
        sql += " AND g.game_day < ?"
        args = (before,)
    sql += " ORDER BY g.game_day, g.game_id"
    return con.execute(sql, args).fetchall()


def _uniq(xs):
    out = []
    for x in xs:
        if not any((x is None and y is None) or (x is not None and y is not None and abs(x - y) < 1e-9)
                   for y in out):
            out.append(x)
    return out


class _Walk:
    """Decayed cumulative minutes + stats per (recency factor, player, season) over the days added so far."""

    def __init__(self, con, rows, half_lives, decays, extra_seasons=()):
        positions = {r[0]: nba_rates._primary_position(r[1])
                     for r in con.execute("SELECT player_id, position FROM players")}
        self.pids = sorted(set(positions) | {r[2] for r in rows})
        self.pid_ix = {p: i for i, p in enumerate(self.pids)}
        self.half_lives = list(half_lives)
        self.lam = np.array([nba_rates.lam_of(h) for h in self.half_lives])
        self.decays = list(decays)
        self.sw = np.array([nba_rates.season_weights_of(d) for d in self.decays])   # [D, NSEA]
        seasons = [r[1] for r in rows] + list(extra_seasons) + list(EVAL_SEASONS)
        self.lo = min(seasons) - NSEA
        n = max(seasons) + NSEA - self.lo + 1
        self.one = [i for i, h in enumerate(self.half_lives) if nba_rates.lam_of(h) == 1.0][0]
        self.S = np.zeros((len(self.lam), len(self.pids), n, 1 + NSTAT))
        self.games = np.zeros((len(self.pids), n), dtype=np.int64)
        plist = sorted({p for p in positions.values() if p})
        self.posix = np.array([plist.index(positions[p]) if positions.get(p) else -1 for p in self.pids],
                              dtype=int)
        self.onehot = np.zeros((len(self.pids), max(1, len(plist))))
        has = self.posix >= 0
        self.onehot[np.where(has)[0], self.posix[has]] = 1.0

    def add(self, rows) -> None:
        if not rows:
            return
        p = np.array([self.pid_ix[r[2]] for r in rows])
        s = np.array([r[1] for r in rows]) - self.lo
        v = np.array([[r[3]] + list(r[4:]) for r in rows], dtype=float)
        self.S[:, p] *= self.lam[:, None, None, None]          # one game more for every player who played
        for li in range(len(self.lam)):
            np.add.at(self.S[li], (p, s), v)
        np.add.at(self.games, (p, s), 1)

    def day(self, season: int, pix: np.ndarray):
        """For players pix on a day of `season`: W [n, L, NSEA, 1+NSTAT] own decayed sums by season back, and
        PRIOR [n, D, NSTAT] pooled rate per decay (position, else league; NaN none) with SRC [n, D] (1 position,
        2 league, -1 none), the same rules as nba_rates.player_rates."""
        idx = season - self.lo - np.arange(NSEA)
        W = self.S[:, pix][:, :, idx, :].transpose(1, 0, 2, 3)
        A = self.S[self.one][:, idx, :]                                  # season sums, no recency [P, NSEA, 1+S]
        w = np.einsum("pkj,dk->dpj", A, self.sw)                        # [D, P, 1+S]
        pool = np.einsum("pq,dpj->dqj", self.onehot, w)                  # [D, Q, 1+S]
        lg = w.sum(axis=1)                                               # [D, 1+S]
        q = self.posix[pix]
        with np.errstate(divide="ignore", invalid="ignore"):
            pos_rate = pool[:, np.maximum(q, 0), 1:] / pool[:, np.maximum(q, 0), :1]   # [D, n, S]
            lg_rate = lg[:, 1:] / lg[:, :1]                                             # [D, S]
        use_pos = (q >= 0)[None, :] & (pool[:, np.maximum(q, 0), 0] > 0)                 # [D, n]
        use_lg = lg[:, 0] > 0                                                            # [D]
        prior = np.where(use_pos[:, :, None], pos_rate,
                         np.where(use_lg[:, None, None], lg_rate[:, None, :], np.nan))
        src = np.where(use_pos, 1, np.where(use_lg[:, None], 2, -1))
        return W, prior.transpose(1, 0, 2), src.T


def _rate(W, prior, sw, k):
    """Rates [n, NSTAT] of one (recency already chosen in W [n, NSEA, 1+S]) season-weight vector and shrinkage."""
    w = np.einsum("nkj,k->nj", W, sw)
    with np.errstate(divide="ignore", invalid="ignore"):
        shrunk = (w[:, 1:] + k * prior) / (w[:, :1] + k)
    return np.where(w[:, :1] > 0, shrunk, prior)


def _grids(params: Dict[str, Dict[str, Any]]):
    hls = _uniq(HALF_LIVES + [p.get("half_life") for p in params.values()] + [PREVIOUS["half_life"]])
    decs = _uniq(DECAYS + [float(p["season_decay"]) for p in params.values()] + [PREVIOUS["season_decay"]])
    ks = _uniq(SHRINKAGES + [float(p["shrinkage"]) for p in params.values()] + [PREVIOUS["shrinkage"]])
    return hls, decs, ks


def _index(hls, decs, ks, p) -> Tuple[int, int, int]:
    hi = [i for i, h in enumerate(hls) if nba_rates.lam_of(h) == nba_rates.lam_of(p.get("half_life"))][0]
    di = [i for i, d in enumerate(decs) if abs(d - float(p["season_decay"])) < 1e-9][0]
    ki = [i for i, k in enumerate(ks) if abs(k - float(p["shrinkage"])) < 1e-9][0]
    return hi, di, ki


def rates_on(con, day: str, settings: Dict[str, Any]) -> Dict[str, dict]:
    """Rates per player on a game day from the tuning walk (for checking it against nba_rates.player_rates):
    {pid: {"rates": {stat: x}|None, "rate_source"}}. rate_params settings only."""
    params = settings["rate_params"]
    hls, decs, ks = _grids(params)
    rows = _load(con, before=day)
    season = nba_db.season_of(day)
    st = _Walk(con, rows, hls, decs, extra_seasons=(season,))
    _walk_days(rows, lambda chunk: st.add(chunk))
    pix = np.arange(len(st.pids))
    W, prior, src = st.day(season, pix)
    rate = np.zeros((len(pix), NSTAT))
    own = np.zeros((len(pix), NSTAT), dtype=bool)
    psrc = np.zeros((len(pix), NSTAT), dtype=int)
    for j, s in enumerate(STATS):
        hi, di, ki = _index(hls, decs, ks, params[s])
        rate[:, j] = _rate(W[:, hi], prior[:, di], st.sw[di], ks[ki])[:, j]
        own[:, j] = np.einsum("nk,k->n", W[:, hi, :, 0], st.sw[di]) > 0
        psrc[:, j] = src[:, di]
    out: Dict[str, dict] = {}
    for pid, i in st.pid_ix.items():
        if own[i].any():
            code = 0
        elif (psrc[i] == 1).any():
            code = 1
        elif (psrc[i] == 2).any():
            code = 2
        else:
            code = -1
        if code < 0:
            out[pid] = {"rates": None, "rate_source": None}
        else:
            out[pid] = {"rates": {s: (None if np.isnan(rate[i, j]) else float(rate[i, j]))
                                  for j, s in enumerate(STATS)}, "rate_source": _SOURCES[code]}
    return out


def _walk_days(rows, fn) -> None:
    i, n = 0, len(rows)
    while i < n:
        j = i
        while j < n and rows[j][0] == rows[i][0]:
            j += 1
        fn(rows[i:j])
        i = j


def _poisson_dev(y, mu):
    mu = np.maximum(mu, 1e-9)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(y > 0, y * np.log(np.where(y > 0, y, 1.0) / mu), 0.0) - (y - mu)
    return 2.0 * t


def _paired(abs_a, abs_b, pid):
    """Mean of abs_a - abs_b and its player-clustered standard error."""
    d = abs_a - abs_b
    if len(d) == 0:
        return {"diff": None, "se": None}
    mu = float(d.mean())
    se = float(np.sqrt(((np.bincount(pid, weights=d) - np.bincount(pid) * mu) ** 2).sum()) / len(d))
    return {"diff": mu, "se": se}


def _as_params(hls, decs, ks, choice) -> Dict[str, Any]:
    hi, di, ki = choice
    return {"half_life": hls[hi], "season_decay": decs[di], "shrinkage": ks[ki]}


def tune(con, now: Optional[dt.datetime] = None) -> dict:
    """Fit per-stat rate settings on box-score history (leave one season out), store one backtest_tuning row,
    return it."""
    t0 = time.perf_counter()
    now = now or dt.datetime.now(dt.timezone.utc)
    tuned_at = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    current = nba_db.get_settings(con)["rate_params"]
    hls, decs, ks = _grids(current)
    rows = _load(con)
    st = _Walk(con, rows, hls, decs)

    Ws, Ps, mins_l, act_l, sea_l, pid_l, day_l, games_l = [], [], [], [], [], [], [], []
    recent: Dict[Tuple[int, int], List[float]] = {}
    rec_abs: Dict[int, List[float]] = {n: [] for n in RECENT_N}
    day_no = [0]

    def step(chunk):
        season = chunk[0][1]
        pix = np.array([st.pid_ix[r[2]] for r in chunk])
        if season in EVAL_SEASONS:
            W, prior, _src = st.day(season, pix)
            Ws.append(W.astype(np.float32))
            Ps.append(prior)
            mins_l.append(np.array([r[3] for r in chunk], dtype=float))
            act_l.append(np.array([list(r[4:]) for r in chunk], dtype=float))
            sea_l.append(np.full(len(chunk), season))
            pid_l.append(pix)
            day_l.append(np.full(len(chunk), day_no[0]))
            games_l.append(st.games[pix, season - st.lo].copy())
            for r, p in zip(chunk, pix):
                lst = recent.get((int(p), season))
                if lst:
                    for n in RECENT_N:
                        last = lst[-n:]
                        rec_abs[n].append(abs(sum(last) / len(last) - r[3]))
            day_no[0] += 1
        for r, p in zip(chunk, pix):
            recent.setdefault((int(p), r[1]), []).append(r[3])
        st.add(chunk)

    _walk_days(rows, step)
    recent_n = [{"n": n, "minutes_mae": (sum(rec_abs[n]) / len(rec_abs[n])) if rec_abs[n] else None,
                 "rows": len(rec_abs[n])} for n in RECENT_N]
    base = {"tuned_at": tuned_at, "params": {"current": current, "half_lives": hls, "season_decays": decs,
                                             "shrinkages": ks, "eval_seasons": list(EVAL_SEASONS),
                                             "recent_n": list(RECENT_N)}}
    results: Dict[str, Any] = {"recent_n": recent_n, "recent_label": RECENT_LABEL, "caveats": list(CAVEATS),
                               "current": current, "stats": STATS}
    if not Ws:
        results.update({"rows": 0, "rows_unpriced": 0, "days": 0, "seasons": [], "setups": [], "per_stat": [],
                        "fitted": None, "recommendation": "No box scores to fit on yet.",
                        "seconds": round(time.perf_counter() - t0, 2)})
        return _store(con, base, results)

    W = np.concatenate(Ws)
    prior = np.concatenate(Ps)
    mins = np.concatenate(mins_l)
    act = np.concatenate(act_l)
    sea = np.concatenate(sea_l)
    pid = np.concatenate(pid_l)
    days = np.concatenate(day_l)
    ok = ~np.isnan(prior).any(axis=(1, 2))      # rows every grid point can price: the same rows for all
    W, prior, mins, act, sea, pid, days = W[ok], prior[ok], mins[ok], act[ok], sea[ok], pid[ok], days[ok]
    seasons = sorted(set(int(s) for s in sea))

    # deviance sums per season over the grid [H, D, K, S]
    dev = {s: np.zeros((len(hls), len(decs), len(ks), NSTAT)) for s in seasons}
    smask = {s: sea == s for s in seasons}
    for hi in range(len(hls)):
        Wh = W[:, hi].astype(float)
        for di in range(len(decs)):
            for ki, k in enumerate(ks):
                d = _poisson_dev(act, _rate(Wh, prior[:, di], st.sw[di], k) * mins[:, None])
                for s in seasons:
                    dev[s][hi, di, ki] = d[smask[s]].sum(axis=0)
    cnt = {s: int(smask[s].sum()) for s in seasons}
    no_rec = [i for i, h in enumerate(hls) if nba_rates.lam_of(h) == 1.0][0]
    cur_ch = [_index(hls, decs, ks, current[s]) for s in STATS]
    prev_ch = [_index(hls, decs, ks, PREVIOUS)] * NSTAT

    def pick(g) -> Dict[str, List[Tuple[int, int, int]]]:
        """Setups' choices per stat from mean deviance g [H, D, K, S]."""
        gw = (g * np.abs(_DK)).sum(axis=-1)
        sh = tuple(np.unravel_index(np.argmin(gw[no_rec]), gw[no_rec].shape))
        shr = tuple(int(x) for x in np.unravel_index(np.argmin(gw), gw.shape))
        ps = [(no_rec,) + tuple(int(x) for x in np.unravel_index(np.argmin(g[no_rec, :, :, j]),
                                                                  g[no_rec, :, :, j].shape)) for j in range(NSTAT)]
        psr = [tuple(int(x) for x in np.unravel_index(np.argmin(g[..., j]), g[..., j].shape)) for j in range(NSTAT)]
        return {"current": cur_ch, "previous": prev_ch, "shared": [(no_rec, int(sh[0]), int(sh[1]))] * NSTAT,
                "shared_recency": [shr] * NSTAT, "per_stat": ps, "per_stat_recency": psr}

    def predict(choice, rows_ix):
        out = np.zeros((len(rows_ix), NSTAT))
        for j, (hi, di, ki) in enumerate(choice):
            out[:, j] = _rate(W[rows_ix, hi].astype(float), prior[rows_ix, di], st.sw[di], ks[ki])[:, j]
        return out * mins[rows_ix, None]

    oos = {name: np.zeros((len(mins), NSTAT)) for name, _ in SETUPS}
    folds: Dict[str, Dict[str, Any]] = {name: {} for name, _ in SETUPS}
    for s in seasons:
        others = [x for x in seasons if x != s] or [s]          # one season only: in sample
        g = sum(dev[x] for x in others) / sum(cnt[x] for x in others)
        rix = np.where(smask[s])[0]
        for name, ch in pick(g).items():
            oos[name][rix] = predict(ch, rix)
            folds[name][str(s)] = {STATS[j]: _as_params(hls, decs, ks, c) for j, c in enumerate(ch)}
    g_all = sum(dev.values()) / sum(cnt.values())
    fitted_ch = pick(g_all)["per_stat_recency"]
    fitted = {STATS[j]: _as_params(hls, decs, ks, c) for j, c in enumerate(fitted_ch)}

    act_dk = act @ _DK
    err = {name: oos[name] @ _DK - act_dk for name in oos}
    ae = {name: np.abs(e) for name, e in err.items()}
    up = np.unique(pid)
    remap = np.searchsorted(up, pid)
    n_p = np.bincount(remap)
    sums = {name: np.bincount(remap, weights=ae[name]) for name in ae}
    rng = np.random.default_rng(0)
    wins = {name: 0 for name in ae}
    for _ in range(BOOTSTRAP):
        w = np.bincount(rng.integers(0, len(up), len(up)), minlength=len(up))
        m = {name: (sums[name] * w).sum() / (n_p * w).sum() for name in ae}
        wins[min(m, key=m.get)] += 1
    setups = []
    for name, label in SETUPS:
        by = {}
        for s in seasons:
            mk = smask[s]
            by[str(s)] = {"n": int(mk.sum()), "dk_mae": float(ae[name][mk].mean()),
                          **_paired(ae[name][mk], ae["current"][mk], remap[mk])}
        setups.append({"name": name, "label": label, "dk_mae": float(ae[name].mean()),
                       "dk_rmse": float(np.sqrt((err[name] ** 2).mean())), "dk_bias": float(err[name].mean()),
                       "paired": _paired(ae[name], ae["current"], remap), "by_season": by,
                       "bootstrap_best": wins[name] / BOOTSTRAP, "folds": folds[name]})

    per_stat = []
    for j, s in enumerate(STATS):
        dc = _poisson_dev(act[:, j], oos["current"][:, j])
        df = _poisson_dev(act[:, j], oos["per_stat_recency"][:, j])
        p = _paired(df, dc, remap)
        per_stat.append({"stat": s, "current": current[s], "fitted": fitted[s],
                         "deviance_current": float(dc.mean()), "deviance_fitted": float(df.mean()),
                         "diff": p["diff"], "se": p["se"]})

    same = all(_index(hls, decs, ks, fitted[s]) == cur_ch[j] for j, s in enumerate(STATS))
    best = [x for x in setups if x["name"] == "per_stat_recency"][0]
    pb = best["paired"]
    cur_mae = [x for x in setups if x["name"] == "current"][0]["dk_mae"]
    if same:
        recommendation = "The site's settings are the fitted ones."
    elif pb["diff"] is not None and pb["se"] is not None and pb["diff"] < -2 * pb["se"]:
        recommendation = ("Evidence favours the fitted per-stat settings over the site's: DK error %.3f lower "
                          "(%.1f%%) out of sample. The settings do not change; the Owner decides."
                          % (-pb["diff"], 100.0 * -pb["diff"] / cur_mae))
    else:
        recommendation = "No clear winner over the site's settings: keep them; the Owner decides."
    results.update({"rows": int(len(mins)), "rows_unpriced": int(len(ok) - ok.sum()),
                    "days": int(len(set(int(d) for d in days))), "seasons": seasons, "setups": setups,
                    "per_stat": per_stat, "fitted": fitted, "fitted_is_current": bool(same),
                    "recommendation": recommendation, "bootstrap": BOOTSTRAP,
                    "seconds": round(time.perf_counter() - t0, 2)})
    return _store(con, base, results)


def _store(con, base, results) -> dict:
    con.execute("INSERT OR REPLACE INTO backtest_tuning (kind, tuned_at, params, results) VALUES (?,?,?,?)",
                (KIND, base["tuned_at"], json.dumps(base["params"]), json.dumps(results)))
    con.commit()
    return {"tuned_at": base["tuned_at"], "params": base["params"], "results": results}


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Fit per-stat NBA per-minute rate settings on box-score history.")
    ap.add_argument("--db", default=None, help="NBA database path (default: the app's)")
    args = ap.parse_args(argv)
    con = nba_db.connect(args.db) if args.db else nba_db.connect()
    try:
        out = tune(con)
    finally:
        con.close()
    r = out["results"]
    print("tuned_at %s  rows %d  days %d  seasons %s  %.1fs" % (out["tuned_at"], r["rows"], r["days"],
                                                              r["seasons"], r["seconds"]))
    for x in r["setups"]:
        p = x["paired"]
        print("%-18s DK MAE %.4f  vs current %+.4f +- %.4f  best in %3.0f%% of resamples" % (
            x["name"], x["dk_mae"], p["diff"], p["se"], 100 * x["bootstrap_best"]))
    for x in r["per_stat"]:
        f = x["fitted"]
        print("%-5s fitted half-life %-5s decay %.2f shrinkage %-6g  deviance %+.4f +- %.4f" % (
            x["stat"], f["half_life"], f["season_decay"], f["shrinkage"], x["diff"], x["se"]))
    print(r["recommendation"])


if __name__ == "__main__":
    main()
