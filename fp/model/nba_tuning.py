"""NBA #14 part B: rates-only season-weight tuning on box-score history. Evidence only: never writes settings.

Rates are the same season-weighted per-minute rates as fp/model/nba_rates.py (player, else primary-position pool,
else league pool), evaluated for every played player-game of the evaluation seasons with the ACTUAL minutes, using
only games strictly before the game day. One walk over the game days keeps cumulative per-player-season sums;
every candidate weight vector then costs only array arithmetic.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from typing import Dict, List, Optional, Tuple

import numpy as np

from fp import nba_db, nba_markets
from fp.model import nba_rates

KIND = "season_weights"
EVAL_SEASONS = (2025, 2026, 2027)
RECENT_N = (3, 5, 7, 10, 15)
NSEA = 4
NSTAT = len(nba_db.STATS)
SOURCES = ("history", "position", "league")
GAMES_BUCKETS = (("0-9", 0, 9), ("10-29", 10, 29), ("30+", 30, 10 ** 9))
MINUTES_BUCKETS = (("<15", 0.0, 15.0), ("15-30", 15.0, 30.0), ("30+", 30.0, 1e9))
RECENT_LABEL = ("recent minutes as shown for players with props (no longer blended into their minutes); the no-props "
                "fill uses each player's minutes in the team's last 10 games / the games he played (at least 5)")
CAVEATS = [
    "Rates only, using actual minutes: not the whole projection.",
    "Only players on current rosters are matched (about a third of 2023-24 rows are not), so pools and "
    "evaluation lean to players who stayed in the league.",
    "Positions are today's.",
    "2024-25 has one prior season only: weights 3 and 4 do not matter there.",
    "No DD/TD bonus: not comparable with the daily backtest's DK numbers.",
]
_DK = np.array([nba_markets.DK_SCORING[s] for s in nba_db.STATS])


def latest(con) -> dict:
    row = con.execute("SELECT tuned_at, params, results FROM backtest_tuning WHERE kind = ? "
                      "ORDER BY tuned_at DESC LIMIT 1", (KIND,)).fetchone()
    if row is None:
        return {"tuned_at": None}
    return {"tuned_at": row[0], "params": json.loads(row[1]), "results": json.loads(row[2])}


def _primary_position(pos: Optional[str]) -> Optional[str]:
    if not pos:
        return None
    return pos.split("/")[0].strip() or None


def _load(con, before: Optional[str] = None):
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    cols = ", ".join("COALESCE(b.%s, 0)" % s for s in nba_db.STATS)
    sql = ("SELECT g.game_day, g.season, b.player_id, b.minutes, " + cols + " FROM box_scores b "
           "JOIN games g ON g.game_id = b.game_id WHERE b.played = 1 AND b.minutes > 0 "
           "AND b.player_id IS NOT NULL AND g.season IS NOT NULL AND g.season_type IN (" + types + ")")
    args: tuple = ()
    if before is not None:
        sql += " AND g.game_day < ?"
        args = (before,)
    sql += " ORDER BY g.game_day, g.game_id"
    return con.execute(sql, args).fetchall()


class _State:
    """Cumulative minutes + stats per (player, season) over the days added so far."""

    def __init__(self, con, rows, extra_seasons=()):
        positions = {r[0]: _primary_position(r[1]) for r in con.execute("SELECT player_id, position FROM players")}
        pids = sorted(set(positions) | {r[2] for r in rows})
        self.pid_ix = {p: i for i, p in enumerate(pids)}
        self.pids = pids
        seasons = [r[1] for r in rows] + list(extra_seasons) + list(EVAL_SEASONS)
        self.lo = min(seasons) - NSEA
        self.hi = max(seasons) + NSEA
        n = self.hi - self.lo + 1
        self.cum = np.zeros((len(pids), n, 1 + NSTAT))
        self.games = np.zeros((len(pids), n), dtype=np.int64)
        plist = sorted({p for p in positions.values() if p})
        self.onehot = np.zeros((len(pids), max(1, len(plist))))
        for pid, pos in positions.items():
            if pos:
                self.onehot[self.pid_ix[pid], plist.index(pos)] = 1.0

    def add(self, rows) -> None:
        if not rows:
            return
        p = np.array([self.pid_ix[r[2]] for r in rows])
        s = np.array([r[1] for r in rows]) - self.lo
        v = np.array([[r[3]] + list(r[4:]) for r in rows], dtype=float)
        np.add.at(self.cum, (p, s), v)
        np.add.at(self.games, (p, s), 1)

    def window(self, season: int):
        """[players, NSEA, 1+NSTAT]: cumulative sums by season offset k = 0..3."""
        idx = season - self.lo - np.arange(NSEA)
        return self.cum[:, idx, :]

    def rates(self, season: int, weights: np.ndarray):
        """weights [C, NSEA] -> rates [C, players, NSTAT] (NaN when none) and source codes [C, players]
        (0 history, 1 position, 2 league, -1 none), the same rules as nba_rates.player_rates."""
        a = self.window(season)
        w = np.einsum("pkj,ck->cpj", a, weights)                       # weighted [C, P, 1+NSTAT]
        has = w[:, :, 0] > 0
        pool_pos = np.einsum("cp,pq,cpj->cqj", has.astype(float), self.onehot, w)
        pool_lg = np.einsum("cp,cpj->cj", has.astype(float), w)
        with np.errstate(divide="ignore", invalid="ignore"):
            own = w[:, :, 1:] / w[:, :, :1]
            pos_rate = pool_pos[:, :, 1:] / pool_pos[:, :, :1]
            lg_rate = pool_lg[:, 1:] / pool_lg[:, :1]
        posix = self.onehot.argmax(axis=1)
        has_pos = self.onehot.sum(axis=1) > 0
        pos_min = pool_pos[:, :, 0][:, posix]                           # [C, P]
        use_pos = has_pos[None, :] & (pos_min > 0)
        use_lg = pool_lg[:, 0] > 0                                      # [C]
        prior = np.where(use_pos[:, :, None], pos_rate[:, posix, :],
                         np.where(use_lg[:, None, None], lg_rate[:, None, :], np.nan))   # pooled rate [C, P, S]
        k = nba_rates.PRIOR_MINUTES
        with np.errstate(divide="ignore", invalid="ignore"):
            shrunk = np.where(np.isnan(prior), own, (w[:, :, 1:] + k * np.nan_to_num(prior)) / (w[:, :, :1] + k))
        rate = np.where(has[:, :, None], shrunk, prior)
        src = np.where(has, 0, np.where(use_pos, 1, np.where(use_lg[:, None], 2, -1)))
        return rate, src


def rates_on(con, day: str, weights: List[float]) -> Dict[str, dict]:
    """Rates per player on a game day from the tuning walk: {pid: {"rates": {stat: x}|None, "rate_source"}}."""
    rows = _load(con, before=day)
    st = _State(con, rows, extra_seasons=(nba_db.season_of(day),))
    st.add(rows)
    rate, src = st.rates(nba_db.season_of(day), np.array([weights], dtype=float))
    out: Dict[str, dict] = {}
    for pid, i in st.pid_ix.items():
        code = int(src[0, i])
        if code < 0:
            out[pid] = {"rates": None, "rate_source": None}
        else:
            out[pid] = {"rates": {s: float(rate[0, i, j]) for j, s in enumerate(nba_db.STATS)},
                        "rate_source": SOURCES[code]}
    return out


def _candidates(current: List[float]) -> List[dict]:
    out = []
    for i in range(21):
        d = round(i * 0.05, 2)
        out.append({"name": "decay %.2f" % d, "decay": d, "weights": [float(d ** k) for k in range(NSEA)]})
    out.append({"name": "check 1/.75/.5/.25", "decay": None, "weights": [1.0, 0.75, 0.5, 0.25]})
    out.append({"name": "check 1/.5/0/0", "decay": None, "weights": [1.0, 0.5, 0.0, 0.0]})
    cur = [float(w) for w in current]
    hit = [c for c in out if np.allclose(c["weights"], cur, rtol=0, atol=1e-9)]
    if hit:
        hit[0]["current"] = True
    else:
        out.append({"name": "current", "decay": None, "weights": cur, "current": True})
    for c in out:
        c.setdefault("current", False)
    return out


def _poisson_dev(y, mu):
    mu = np.maximum(mu, 1e-9)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(y > 0, y * np.log(np.where(y > 0, y, 1.0) / mu), 0.0) - (y - mu)
    return 2.0 * t


def _evaluate(con, rows, current: List[float]) -> dict:
    st = _State(con, rows)
    cands = _candidates(current)
    weights = np.array([c["weights"] for c in cands], dtype=float)
    ncand = len(cands)
    # per eval row collections
    meta: List[tuple] = []                       # (day_ix, season, pid_ix, games_before, minutes)
    errs, devs, srcs = [], [], []
    recent: Dict[Tuple[int, int], List[float]] = {}
    rec_abs = {n: [] for n in RECENT_N}          # absolute minutes errors, rows with >= 1 game this season
    day_no = 0
    i = 0
    total = len(rows)
    while i < total:
        j = i
        day = rows[i][0]
        while j < total and rows[j][0] == day:
            j += 1
        chunk = rows[i:j]
        season = chunk[0][1]
        if season in EVAL_SEASONS:
            rate, src = st.rates(season, weights)
            pix = np.array([st.pid_ix[r[2]] for r in chunk])
            mins = np.array([r[3] for r in chunk], dtype=float)
            act = np.array([list(r[4:]) for r in chunk], dtype=float)
            pred = rate[:, pix, :] * mins[None, :, None]               # [C, n, NSTAT]
            errs.append(pred @ _DK - (act @ _DK)[None, :])
            devs.append(np.stack([_poisson_dev(act[None, :, k], pred[:, :, k]) for k in range(3)], axis=2))
            srcs.append(src[:, pix])
            gb = st.games[pix, season - st.lo]
            for r, p, g in zip(chunk, pix, gb):
                meta.append((day_no, season, int(p), int(g), r[3]))
                lst = recent.get((int(p), season))
                if lst:
                    for n in RECENT_N:
                        last = lst[-n:]
                        rec_abs[n].append(abs(sum(last) / len(last) - r[3]))
            day_no += 1
        for r in chunk:
            recent.setdefault((st.pid_ix[r[2]], r[1]), []).append(r[3])
        st.add(chunk)
        i = j
    return {"st": st, "cands": cands, "meta": meta, "errs": errs, "devs": devs, "srcs": srcs, "rec_abs": rec_abs}


def _block(err, mins, dev=None):
    """Metrics of err [C, n] (pred - act DK points)."""
    if err.shape[1] == 0:
        return None
    out = {"n": int(err.shape[1]), "dk_mae": np.abs(err).mean(axis=1), "dk_rmse": np.sqrt((err ** 2).mean(axis=1)),
           "dk_bias": err.mean(axis=1)}
    if dev is not None:
        out["dev"] = (dev * mins[None, :, None]).sum(axis=1) / mins.sum()      # [C, 3]
    return out


def _paired(abs_err, pid, cur):
    """Per candidate: mean abs-error difference vs current and its player-clustered standard error."""
    out = []
    n = abs_err.shape[1]
    for c in range(abs_err.shape[0]):
        if n == 0:
            out.append({"diff": None, "se": None})
            continue
        diff = abs_err[c] - abs_err[cur]
        mean = diff.mean()
        sg = np.bincount(pid, weights=diff)
        ng = np.bincount(pid)
        se = float(np.sqrt(((sg - ng * mean) ** 2).sum()) / n)
        out.append({"diff": float(mean), "se": se})
    return out


def tune(con, now: Optional[dt.datetime] = None) -> dict:
    """Score every candidate season-weight vector on box-score history, store one backtest_tuning row, return it."""
    t0 = time.perf_counter()
    now = now or dt.datetime.now(dt.timezone.utc)
    tuned_at = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = _load(con)
    ev = _evaluate(con, rows, nba_db.get_settings(con)["season_weights"])
    cands = ev["cands"]
    ncand = len(cands)
    cur = [i for i, c in enumerate(cands) if c["current"]][0]
    if ev["meta"]:
        meta = np.array([m[:4] for m in ev["meta"]])
        mins = np.array([m[4] for m in ev["meta"]], dtype=float)
        err = np.concatenate(ev["errs"], axis=1)
        dev = np.concatenate(ev["devs"], axis=1)
        src = np.concatenate(ev["srcs"], axis=1)
    else:
        meta = np.zeros((0, 4), dtype=int)
        mins = np.zeros(0)
        err = np.zeros((ncand, 0))
        dev = np.zeros((ncand, 0, 3))
        src = np.zeros((ncand, 0), dtype=int)
    ok = (src >= 0).all(axis=0)                  # rows every candidate can price: the same rows for all
    meta, mins, err, dev, src = meta[ok], mins[ok], err[:, ok], dev[:, ok, :], src[:, ok]
    day_ix, season, pid, games = meta[:, 0], meta[:, 1], meta[:, 2], meta[:, 3]
    abs_err = np.abs(err)
    overall = _block(err, mins, dev)
    seasons = sorted(set(int(s) for s in season))

    def split(mask):
        b = _block(err[:, mask], mins[mask])
        return b

    def pack(b, c):
        if b is None:
            return None
        return {"n": b["n"], "dk_mae": float(b["dk_mae"][c]), "dk_rmse": float(b["dk_rmse"][c]),
                "dk_bias": float(b["dk_bias"][c])}

    season_masks = {str(s): season == s for s in seasons}
    games_masks = {n: (games >= lo) & (games <= hi) for n, lo, hi in GAMES_BUCKETS}
    minutes_masks = {n: (mins >= lo) & (mins < hi) for n, lo, hi in MINUTES_BUCKETS}
    split_b = {}
    for key, masks in (("by_season", season_masks), ("by_games", games_masks), ("by_minutes", minutes_masks)):
        split_b[key] = {k: split(m) for k, m in masks.items()}
    paired = _paired(abs_err, pid, cur)
    paired_season = {k: _paired(abs_err[:, m], pid[m], cur) for k, m in season_masks.items()}

    out_c = []
    for c, cd in enumerate(cands):
        item = {"name": cd["name"], "weights": cd["weights"], "current": cd["current"], "decay": cd["decay"]}
        if overall is not None:
            item.update({"dk_mae": float(overall["dk_mae"][c]), "dk_rmse": float(overall["dk_rmse"][c]),
                         "dk_bias": float(overall["dk_bias"][c]),
                         "deviance": {s: float(overall["dev"][c, k]) for k, s in enumerate(("pts", "reb", "ast"))}})
        else:
            item.update({"dk_mae": None, "dk_rmse": None, "dk_bias": None, "deviance": None})
        item["paired"] = paired[c]
        item["paired_by_season"] = {k: v[c] for k, v in paired_season.items()}
        item["sources"] = {s: int((src[c] == k).sum()) for k, s in enumerate(SOURCES)}
        for key in ("by_season", "by_games", "by_minutes"):
            item[key] = {k: pack(b, c) for k, b in split_b[key].items()}
        out_c.append(item)

    best_mae = best_dev = None
    agree = False
    recommendation = "No clear winner: keep the current weights; Owner decides."
    if overall is not None:
        bm = int(np.argmin(overall["dk_mae"]))
        bd = int(np.argmin(overall["dev"].sum(axis=1)))
        best_mae, best_dev = cands[bm]["name"], cands[bd]["name"]
        dm, dd = cands[bm]["decay"], cands[bd]["decay"]
        agree = bm == bd or (dm is not None and dd is not None and abs(dm - dd) <= 0.1 + 1e-9)
        p = paired[bm]
        if agree and bm != cur and p["diff"] is not None and p["diff"] < -2 * p["se"]:
            cur_mae = float(overall["dk_mae"][cur])
            recommendation = ("Evidence favours %s over current on history (rates only): DK error %.3f lower (%.1f%%). "
                              "The settings do not change; the Owner decides." % (best_mae, -p["diff"],
                                                                                 100.0 * -p["diff"] / cur_mae))

    recent_n = []
    for n in RECENT_N:
        a = ev["rec_abs"][n]
        recent_n.append({"n": n, "minutes_mae": (sum(a) / len(a)) if a else None, "rows": len(a)})

    results = {
        "candidates": out_c, "best_mae": best_mae, "best_deviance": best_dev, "agree": bool(agree),
        "recommendation": recommendation, "recent_n": recent_n, "recent_label": RECENT_LABEL,
        "caveats": list(CAVEATS), "rows": int(len(mins)), "rows_unpriced": int(len(ok) - ok.sum()),
        "days": int(len(set(int(d) for d in day_ix))), "seasons": seasons,
        "seconds": round(time.perf_counter() - t0, 2),
    }
    params = {"candidates": [c["weights"] for c in cands], "current": cands[cur]["weights"],
              "eval_seasons": list(EVAL_SEASONS), "recent_n": list(RECENT_N)}
    con.execute("INSERT OR REPLACE INTO backtest_tuning (kind, tuned_at, params, results) VALUES (?,?,?,?)",
                (KIND, tuned_at, json.dumps(params), json.dumps(results)))
    con.commit()
    return {"tuned_at": tuned_at, "params": params, "results": results}


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Rates-only season-weight tuning on NBA box-score history.")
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
    print("%-20s %7s %7s %7s %8s %8s %8s  %s" % ("candidate", "MAE", "RMSE", "bias", "dev_pts", "dev_reb",
                                                 "dev_ast", "paired vs current"))
    for c in r["candidates"]:
        if c["dk_mae"] is None:
            continue
        d = c["deviance"]
        print("%-20s %7.3f %7.3f %7.3f %8.4f %8.4f %8.4f  %+.4f +- %.4f%s" % (
            c["name"], c["dk_mae"], c["dk_rmse"], c["dk_bias"], d["pts"], d["reb"], d["ast"],
            c["paired"]["diff"], c["paired"]["se"], "  (current)" if c["current"] else ""))
    print("best MAE: %s   best deviance: %s   agree: %s" % (r["best_mae"], r["best_deviance"], r["agree"]))
    print(r["recommendation"])
    print("recent minutes MAE: " + "  ".join("N=%d %.3f (%d rows)" % (x["n"], x["minutes_mae"] or 0, x["rows"])
                                           for x in r["recent_n"]))


if __name__ == "__main__":
    main()
