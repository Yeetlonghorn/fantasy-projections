"""PROTOTYPE, evidence only: the split of nba_play_chance.py on the saved real days, and in the simulation.

    python prototypes/nba_play_chance_sim.py days REPLAY.pkl     the 11 finished days, real props / statuses / lineups
    python prototypes/nba_play_chance_sim.py replay REPLAY.pkl   Floor/Median/Ceiling on the replayed box scores
Numbers fitted without the season being scored. Reads the database read-only, writes nothing.
"""
from __future__ import annotations

import bisect
import json
import pickle
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nba_play_chance as pc                                                                    # noqa: E402
from fp import nba_db, nba_markets                                                              # noqa: E402
from fp.model import (nba_backtest, nba_fill, nba_minutes, nba_project, nba_props, nba_ranges,   # noqa: E402
                      nba_simulate)

ARMS = ("today", "chance, site's simulation", "chance, own spread", "chance from minutes alone", "simple split, own spread")


# ---- one player's draws ---------------------------------------------------------------------------------------------
_grab = {}
_summarize = nba_simulate.summarize


def _summ(values, exact_mean=None):
    out = _summarize(values, exact_mean)
    _grab["draws"] = values + (0.0 if exact_mean is None else exact_mean - float(values.mean()))
    return out


def sim_today(means, minutes, seed, n, ranges):
    nba_simulate.summarize = _summ
    s = nba_simulate.simulate_player(means, minutes, seed, n, 1.0, ranges)
    nba_simulate.summarize = _summarize
    return s["mean"], (s["p10"], s["p50"], s["p90"]), _grab["draws"]


def sim_chance(means, minutes, p, seed, n, ranges, curve=None):
    """means / minutes are averages over playing or not; p = chance to play. curve None = the site's minutes draw."""
    m_if = min(minutes / p, 46.0) if minutes > 0 else 0.0
    k = m_if / minutes if minutes > 0 else 1.0
    cond = {s: v * k for s, v in means.items()}
    rng = np.random.default_rng(seed + 1)
    if curve is None or m_if <= 1:
        nba_simulate.summarize = _summ
        nba_simulate.simulate_player(cond, m_if, seed, n, 1.0, ranges)
        nba_simulate.summarize = _summarize
        d = _grab["draws"]
    else:
        var = max(curve[0] + curve[1] * m_if + curve[2] * m_if ** 2, 4.0)
        mu = m_if / 48.0
        nu = max(mu * (1 - mu) / (var / 48.0 ** 2) - 1, 0.5)
        m = 48.0 * rng.beta(mu * nu, (1 - mu) * nu, n)
        scale = m / m_if
        dr = {s: nba_simulate._draw_range(rng, v, scale, *ranges["stats"][s]) if s in ranges["stats"]
              else nba_simulate._draw(rng, s, v, scale) for s, v in cond.items() if s in nba_markets.DK_SCORING}
        d = sum(nba_markets.DK_SCORING[s] * x for s, x in dr.items())
        dd = sum((dr[s] >= 10).astype(int) for s in nba_markets.DK_DD_STATS if s in dr)
        d = d + 1.5 * (dd >= 2) + 3.0 * (dd >= 3)
    d = np.where(rng.random(n) < p, d, 0.0)
    return float(d.mean()), tuple(np.percentile(d, [10, 50, 90])), d


def judge(q, d, y, u):
    lo, mid, hi = q
    pin = sum(max(t * (y - x), (t - 1) * (y - x)) for t, x in ((.1, lo), (.5, mid), (.9, hi)))
    s = np.sort(d)
    n = len(s)
    crps = np.abs(s - y).mean() - (s * (2 * np.arange(1, n + 1) - n - 1)).sum() / n ** 2
    near = 0.05      # |points| under this = 0: the draws are shifted by a hair to the exact mean
    dz = np.where(np.abs(d) < near, 0.0, d)
    pit = (dz < y - 1e-9).mean() + u * (np.abs(dz - y) <= 1e-9).mean()
    return (lo <= y <= hi, lo - near <= y <= hi + near, y < lo - near, y > hi + near, y < mid - near, abs(mid - y), pin,
            crps, pit < .1, pit > .9, ((d >= lo - near) & (d <= hi + near)).mean(), lo, mid, hi)


JUDGED = ("raw", "in", "below", "above", "under_mid", "mid_mae", "pin", "crps", "pit_lo", "pit_hi", "own", "lo", "mid",
          "hi")


def table(J, mask, g, title):
    print("  %s: n %d" % (title, mask.sum()))
    for a, name in enumerate(ARMS[:len(J)]):
        if np.isnan(J[a][mask]).all():
            continue
        x = {k: J[a][mask][:, i] for i, k in enumerate(JUDGED)}
        z = {k: J[0][mask][:, i] for i, k in enumerate(JUDGED)}
        print("    %-27s in range %.1f%% (own model expects %.1f; as stored %.1f)  below Floor %.1f  above Ceiling %.1f"
              "  under Median %.1f | true 10%%/90%% tails %.1f/%.1f | Median error %.3f (%+.3f +- %.3f)  "
              "range score %.3f (%+.3f +- %.3f)  CRPS %.3f (%+.3f +- %.3f) | avg F/M/C %.1f/%.1f/%.1f" % (
                  (name, 100 * x["in"].mean(), 100 * x["own"].mean(), 100 * x["raw"].mean(), 100 * x["below"].mean(),
                   100 * x["above"].mean(), 100 * x["under_mid"].mean(), 100 * x["pit_lo"].mean(),
                   100 * x["pit_hi"].mean(), x["mid_mae"].mean())
                  + pc.cse(x["mid_mae"] - z["mid_mae"], g[mask]) + (x["pin"].mean(),)
                  + pc.cse(x["pin"] - z["pin"], g[mask]) + (x["crps"].mean(),)
                  + pc.cse(x["crps"] - z["crps"], g[mask]) + (x["lo"].mean(), x["mid"].mean(), x["hi"].mean())))


def tables(J, on, g, chance, extra=()):
    for title, m in (("everyone", on >= 0), ("entered", on > 0), ("did not enter", on == 0),
                     ("chance under 50%", chance < .5), ("chance 50-90%", (chance >= .5) & (chance < .9)),
                     ("chance 90%+", chance >= .9)) + tuple(extra):
        if m.sum():
            table(J, m, g, title)


# ---- replayed box scores --------------------------------------------------------------------------------------------
def _sim_rows(args):
    out = []
    for means, now, split, p, ps, sdc, sds, rg, y, seed in args:
        u = np.random.default_rng(seed + 7).random()
        r = []
        for mean, q, d in (sim_today(means, now, seed, 1000, rg), sim_chance(means, now, p, seed, 1000, rg),
                           sim_chance(means, now, p, seed, 1000, rg, sdc),
                           sim_chance(means, now, ps, seed, 1000, rg, sds)):
            r.append(judge(q, d, y, u))
        out.append(r)
    return np.array(out, dtype=float)


def replay(path):
    z = pickle.load(open(path, "rb"))
    d, o, fits = z["d"], z["o"], z["fits"]
    con = pc.ro()
    s = nba_db.DEFAULT_SETTINGS
    hist = nba_ranges.History(con, None, s, pool_season=2024)
    at = {}
    for i, (p, day) in enumerate(zip(hist.player, hist.day)):
        at.setdefault(hist.pids[p], []).append((day, i))
    days = {r[0]: (r[1], r[2]) for r in con.execute("SELECT game_id, game_day, season FROM games")}
    act = {}
    for b in con.execute("SELECT game_id, player_id, played, " + ", ".join(nba_db.STATS) + " FROM box_scores "
                         "WHERE player_id IS NOT NULL"):
        act[(b["game_id"], b["player_id"])] = nba_backtest._actual_dk(b)
    curve = s["ranges"]["minutes"]["fill"]
    stats = {k: (1.0, c["phi"], c["tau"]) for k, c in s["ranges"]["stats"].items()}
    rows, keep = [], []
    rs = d["season"][d["case"]]
    for i, (gid, pid) in enumerate(d["key"]):
        L = at.get(pid)
        if not L:
            continue
        day, season = days[gid]
        k = bisect.bisect_left(L, (day, -1))
        j = L[k][1] if k < len(L) and hist.season[L[k][1]] == season else L[k - 1][1] if k else None
        if j is None:
            continue
        now = float(o["now"][i])
        means = {st: float(hist.rate[j, a] * now) for a, st in enumerate(nba_db.STATS)}
        f = fits[int(rs[i])]
        rows.append((means, now, float(o["split"][i]), float(np.clip(o["p"][i], .005, .998)),
                     float(np.clip(o["p_simple"][i], .005, .998)), f["sd_now"], f["sd_simple"],
                     {"minutes_sd": float(nba_ranges.minutes_sd(curve, now)), "stats": stats},
                     act.get((gid, pid), 0.0), zlib.crc32(("%s|%s" % (gid, pid)).encode())))
        keep.append(i)
    keep = np.array(keep)
    with ProcessPoolExecutor(10) as ex:
        J = np.concatenate(list(ex.map(_sim_rows, [rows[i:i + 300] for i in range(0, len(rows), 300)])))
    J = J.transpose(1, 0, 2)
    print("REPLAY simulation, rows with rates %d of %d" % (len(keep), len(d["y"])))
    tables(J, (d["y"][keep] > 0).astype(float), d["game"][d["case"]][keep], o["p"][keep],
           (("20+ min teammate newly out", d["newly_out"][keep]),))


# ---- saved real days ------------------------------------------------------------------------------------------------
class Patched:
    """compute_run with the fill swapped: records each team's inputs, optionally replaces its weights."""

    def __init__(self, new=None):
        self.new, self.teams, self.sims, self.base = new, {}, {}, []

    def __enter__(self):
        self.old = (nba_fill.team_baselines, nba_minutes.team_fill, nba_simulate.simulate_player)

        def tb(rows, team, pool, available, starters, q, positions):
            key = frozenset(pool)
            self.teams[key] = dict(rows=rows, team=team, pool=sorted(pool), available=set(available),
                                   starters=starters, positions=dict(positions))
            b, mix, new = self.old[0](rows, team, pool, available, starters, q, positions)
            if self.new and key in self.new and b:
                w, mix = self.new[key]
                b = {p: x ** (1.0 / q["power"]) for p, x in w.items()}
            return b, mix, new

        def tf(weight, positions, prop_minutes, prop_groups, *a, **k):
            out = self.old[1](weight, positions, prop_minutes, prop_groups, *a, **k)
            t = self.teams.get(frozenset(weight))
            if t is not None:
                t.update(left=nba_minutes.TEAM_MINUTES - prop_minutes, now=dict(out[0]),
                         prop_groups=[prop_groups[g] for g in nba_minutes.GROUPS])
            return out

        def sp(means, minutes, seed, n=nba_simulate.N_SIMS, play_chance=1.0, ranges=None):
            self.sims[seed] = (dict(means), minutes, play_chance, ranges)
            return self.old[2](means, minutes, seed, n, play_chance, ranges)
        nba_fill.team_baselines, nba_minutes.team_fill, nba_simulate.simulate_player = tb, tf, sp
        return self

    def __exit__(self, *a):
        nba_fill.team_baselines, nba_minutes.team_fill, nba_simulate.simulate_player = self.old


def day_arrays(teams, day, injured):
    """The replay's flat arrays for one real day's teams."""
    E = {k: [] for k in pc.ENTRY}
    R, T = {}, {k: [] for k in pc.TEAMGAME}
    left, groups, row, keys = [], [], 0, []
    for key, t in teams.items():
        if "left" not in t or t["left"] <= 0 or not t["pool"]:
            continue
        games, pos = {}, dict(t["positions"])
        for _s, dd, gid, tm, p, st, m, po in t["rows"]:
            if tm == t["team"]:
                games.setdefault(gid, (dd, gid, {}))[2][p] = (st, m)
                pos.setdefault(p, po)
        if not games:
            continue
        h = nba_fill.TeamHistory(list(games.values()), pos, extra=t["pool"])
        present = np.array([p in t["available"] for p in h.ids])
        if t["starters"] is None:
            on = h.M > 0
            last = len(h.M) - 1 - on[::-1].argmax(axis=0)
            starts = on.any(axis=0) & h.S[last, np.arange(len(h.ids))]
        else:
            starts = np.array([p in t["starters"] for p in h.ids])
        ix = np.array([h.ix[p] for p in t["pool"]])
        other = nba_fill.elsewhere_minutes(t["rows"], t["team"], t["pool"])
        x = pc.case_arrays(h, len(h.days), ix, present, starts,
                           np.array([other.get(p, np.nan) for p in t["pool"]]), t["left"], day, injured)
        c = len(left)
        for k, v in x["e"].items():
            E[k].append(v + row if k == "e_row" else v)
        T["mix_case"].append(np.full(len(h.days), c))
        for k, v in x["t"].items():
            T[k].append(v)
        typ = nba_fill.typical(h.M)
        newly = bool(((~present) & (h.M[-1] > 0) & (typ >= 20)).any())
        for k, v in dict(x["r"], newly_out=np.full(len(ix), newly), case=np.full(len(ix), c)).items():
            R.setdefault(k, []).append(v)
        left.append(t["left"])
        groups.append(t["prop_groups"])
        keys.append((key, t["pool"]))
        row += len(ix)
    d = {k: np.concatenate(v) for k, v in list(E.items()) + list(T.items()) + list(R.items())}
    d.update(left=np.array(left), prop_groups=np.array(groups))
    return d, keys


def real_days(path):
    m = pickle.load(open(path, "rb"))["fits"][2027]
    con = pc.ro()
    extra = pickle.load(open(path + ".simple", "rb"))["fits"][2027]
    injured = nba_db.DEFAULT_SETTINGS["fill_fit"]["injured"]
    res, check = [], []
    act = {(r["game_day"], r["player_id"]): r for r in con.execute(
        "SELECT * FROM backtest_rows WHERE variant='fill_fit' AND minutes_source='fill'")}
    props_act = {(r["game_day"], r["player_id"]): r for r in con.execute(
        "SELECT * FROM backtest_rows WHERE variant='fill_fit' AND minutes_source LIKE 'props%'")}
    prop_rows = []
    days = [r[0] for r in con.execute("SELECT DISTINCT game_day FROM backtest_rows WHERE variant='fill_fit' ORDER BY 1")]
    for day in days:
        plan = nba_backtest._plan(con, day)
        bad = nba_backtest._not_reproducible(con, day, plan)
        by = {}
        for g in plan["games"]:
            if g[0] not in bad:
                by.setdefault(g[2], []).append(g)
        cons = nba_props.consensus(con, day)
        for rid, games in sorted(by.items()):
            eff = nba_backtest._effective_settings(con, games[0][3], nba_backtest.VARIANTS["fill_fit"]["settings"])
            gids = {g[0] for g in games}
            stored = eff
            eff = dict(eff, ranges=nba_db.DEFAULT_SETTINGS["ranges"])    # today's ranges for every arm
            snap = nba_backtest._snapshot(con, rid)

            def run(settings, new=None):
                with Patched(new) as px:
                    out = nba_project.compute_run(con, day, games[0][4], settings=settings, snapshot=snap, cons=cons,
                                                  freeze=False)
                return px, {r[0]: r for r in out["fp_rows"] if r[6] in gids}
            _, live = run(stored)
            for pid, r in live.items():
                if (day, pid) in act and r[11] == "fill":
                    check.append(r[7] - act[(day, pid)]["proj_minutes"])
            cur = dict(m["current"], injured=injured)
            a, A = run(dict(eff, fill_fit=cur))
            d, keys = day_arrays(a.teams, day, injured)
            now = np.concatenate([[a.teams[k]["now"][p] for p in pool] for k, pool in keys])
            mif = pc.if_plays(d, m["current"])
            p = pc.sig(pc.design(d, m["chance"]["rate"], now, mif), m["chance"]["coef"])
            ps = pc.sig(pc.simple_design(now, d["starts"]), m["simple"])
            sp = m["split"]
            w = np.maximum(p, 1e-4) ** sp["chance_power"] * pc.if_plays(d, sp) ** sp["power"]
            mix, new, chance, i = pc._mix(d, sp), {}, {}, 0
            for c, (k, pool) in enumerate(keys):
                new[k] = ({q: float(w[i + j]) for j, q in enumerate(pool)}, dict(zip(nba_minutes.GROUPS, mix[c])))
                for j, q in enumerate(pool):
                    chance[q] = (float(p[i + j]), float(ps[i + j]))
                i += len(pool)
            # group_weight is the only number compute_run takes from the setting itself
            ss = extra["split"]
            ws = np.maximum(ps, 1e-4) ** ss["chance_power"] * pc.if_plays(d, ss) ** ss["power"]
            mixs, news, i = pc._mix(d, ss), {}, 0
            for c, (k, pool) in enumerate(keys):
                news[k] = ({q: float(ws[i + j]) for j, q in enumerate(pool)}, dict(zip(nba_minutes.GROUPS, mixs[c])))
                i += len(pool)
            c_, Cx = run(dict(eff, fill_fit=dict(cur, group_weight=ss["group_weight"])), news)
            out_now = dict(zip([q for _k, pool in keys for q in pool], d["newly_out"]))
            b, B = run(dict(eff, fill_fit=dict(cur, group_weight=sp["group_weight"])), new)
            for pid, r in A.items():
                if r[11] == "fill" and (day, pid) in act and pid in chance:
                    x = act[(day, pid)]
                    seed = nba_simulate.seed_for(day, pid)
                    res.append(dict(day=day, pid=pid, game=x["game_id"], y=x["act_minutes"], dk=x["act_dk"],
                                    on=float(x["played"]), live=live[pid][7], now=r[7], split=B[pid][7], simple=Cx[pid][7], dk_simple=Cx[pid][12], simc=c_.sims[seed],
                                    newly=out_now[pid],
                                    dk_live=live[pid][12], dk_now=r[12], dk_split=B[pid][12], p=chance[pid][0],
                                    ps=chance[pid][1], sim=a.sims[seed], simb=b.sims[seed], seed=seed, starter=r[21]))
                elif r[11].startswith("props") and (day, pid) in props_act:
                    x = props_act[(day, pid)]
                    prop_rows.append((r[7], B[pid][7], x["act_minutes"], r[12], B[pid][12], x["act_dk"], x["game_id"]))
    print("REAL DAYS %s to %s: %d no-prop player-games, %d games. Check, re-run of the stored fitted fill: largest "
          "difference %.4f min (%d rows)" % (days[0], days[-1], len(res), len({r["game"] for r in res}),
                                             np.abs(check).max(), len(check)))
    v = {k: np.array([r[k] for r in res]) for k in res[0] if k not in ("sim", "simb", "simc")}
    on, g = v["on"], v["game"]
    pc.chance_report(np.full(len(on), on.mean()) + 1e-9 * np.arange(len(on)), on, g, "everyone the same")
    pc.chance_report(v["ps"], on, g, "from current minutes alone")
    pc.chance_report(v["p"], on, g, "full model")
    print("  gain in log loss, full - simple: %+.4f +- %.4f" % pc.cse(pc.logloss(v["p"], on) - pc.logloss(v["ps"], on), g))
    pc.reliability(v["p"], on, g, (0, .2, .4, .6, .8, .9, 1.0001))
    for name, k in (("all", on >= 0), ("entered", on > 0), ("did not enter", on == 0),
                    ("20+ newly out", v["newly"]), ("20+ newly out, entered", v["newly"] & (on > 0))):
        pc.versus(v["now"][k], v["live"][k], v["y"][k], g[k], "MIN %s: live numbers -> held-out" % name)
        pc.versus(v["split"][k], v["now"][k], v["y"][k], g[k], "MIN %s: now -> split" % name)
        pc.versus(v["dk_split"][k], v["dk_now"][k], v["dk"][k], g[k], "DK  %s: now -> split" % name)
        pc.versus(v["simple"][k], v["now"][k], v["y"][k], g[k], "MIN %s: now -> simple split" % name)
        pc.versus(v["dk_simple"][k], v["dk_now"][k], v["dk"][k], g[k], "DK  %s: now -> simple split" % name)
    k = on > 0
    pc.versus(np.minimum(v["now"] / v["p"], 48)[k], v["now"][k], v["y"][k], g[k], "MIN entered: now -> if he plays")
    pc.versus((v["dk_now"] / v["p"])[k], v["dk_now"][k], v["dk"][k], g[k], "DK  entered: now -> if he plays")
    pc.versus(np.minimum(v["simple"] / v["ps"], 48)[k], v["now"][k], v["y"][k], g[k], "MIN entered: now -> simple if plays")
    pc.versus((v["dk_simple"] / v["ps"])[k], v["dk_now"][k], v["dk"][k], g[k], "DK  entered: now -> simple if plays")
    pc.reliability(v["ps"], on, g, (0, .2, .4, .6, .8, .9, 1.0001))
    q = np.array([r[:6] for r in prop_rows], dtype=float)
    gp = np.array([r[6] for r in prop_rows])
    pc.versus(q[:, 1], q[:, 0], q[:, 2], gp, "MIN prop players: now -> split")
    pc.versus(q[:, 4], q[:, 3], q[:, 5], gp, "DK  prop players: now -> split")
    by_day = [np.abs(v["split"] - v["y"])[v["day"] == x].mean() - np.abs(v["now"] - v["y"])[v["day"] == x].mean()
              for x in days]
    print("  minutes MAE by day, split - now:", np.round(by_day, 2))
    J = []
    for r in res:
        means, mn, pl, rg = r["sim"]
        u = np.random.default_rng(r["seed"] + 7).random()
        p, ps = np.clip([r["p"], r["ps"]], .005, .998)
        J.append([judge(q, d, r["dk"], u) for _m, q, d in (
            sim_today(means, mn, r["seed"], 5000, rg), sim_chance(means, mn, p, r["seed"], 5000, rg),
            sim_chance(means, mn, p, r["seed"], 5000, rg, m["sd_now"]),
            sim_chance(means, mn, ps, r["seed"], 5000, rg, m["sd_simple"]),
            sim_chance(r["simc"][0], r["simc"][1], ps, r["seed"], 5000, rg, extra["sd"]))])
    J = np.array(J, dtype=float).transpose(1, 0, 2)
    print("REAL DAYS simulation")
    tables(J, on, g, v["ps"])
    ex = sorted((r for r in res if r["day"] == days[-1]), key=lambda r: -r["now"])[::9][:12]
    for r in ex:
        print("   example %s now %.1f chance %.0f%% if plays %.1f actual %.0f" % (
            r["pid"], r["now"], 100 * r["p"], r["now"] / r["p"], r["y"]))


if __name__ == "__main__":
    {"days": real_days, "replay": replay}[sys.argv[1]](sys.argv[2])
