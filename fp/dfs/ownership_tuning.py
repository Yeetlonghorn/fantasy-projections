"""Fit and score double-up ownership on the Owner's uploaded contest results (ADR 0026, 0030). Evidence only: it
prints the settings and accuracy; fp/dfs/settings.py is changed by hand.

python -m fp.dfs.ownership_tuning [--n 150] [--workers 6]

Every slate is replayed with what the site knew: the last projections before lock, then the last ones before each
later start. Score = average miss: the mean gap between projected and actual ownership, in points, over everyone who
had a projection at lock or was drafted (a drafted player we had no projection for counts in full). That set does not
depend on the settings. Each slate is judged with settings fitted on the other slates.
"""
from __future__ import annotations

import argparse
import itertools
import json
import multiprocessing as mp
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from fp import db, nba_db
from fp.dfs import field, ownership
from fp.names import search_name

GRID = [dict(noise=n, fill_trust=t) for n, t in
        itertools.product((0.1, 0.2, 0.35, 0.55, 0.8), (1.0, 0.85, 0.7, 0.55, 0.4))]
UNTUNED = GRID.index({"noise": 0.2, "fill_trust": 1.0})   # our projections taken at face value, shown for scale
SWAPS = (0.25, 0.0, 0.5, 1.0)   # a tie keeps the first: no evidence either way
STEEP = (0.1, 0.2, 0.3, 0.45, 0.6, 0.8, 1.1, 1.5, 2.0, 3.0, 4.5)
# Small / big settings start from the sport's shared fit: it counts as this many slates of the group's own.
PRIOR_SLATES = 5


# --------------------------------------------------------------------------- actuals
def actual_ownership(fcon, contest_key: str) -> Dict[str, float]:
    """{search name: percent of the field}. DraftKings lists a player once per slot he was used in; added up."""
    out: Dict[str, float] = defaultdict(float)
    for r in fcon.execute("SELECT name, pct_drafted FROM dk_contest_players WHERE contest_key=?", (contest_key,)):
        out[search_name(r["name"])] += r["pct_drafted"] or 0.0
    return dict(out)


def match_slate(con, sport: str, contest_date: Optional[str], names) -> Optional[int]:
    """The saved salary slate a contest was played on: it starts in the contest's hour (Eastern) and has every
    drafted name. Several = the one with the fewest extra players."""
    if not contest_date or not names:
        return None
    start = datetime.fromisoformat(contest_date).replace(tzinfo=ownership.ET)
    col = ownership.START[sport]
    best = None
    for gid, first in con.execute(f"SELECT draft_group_id, MIN({col}) FROM dk_salaries GROUP BY draft_group_id"):
        if not first or ownership.utc(first).astimezone(ownership.ET).strftime("%Y%m%d%H") != start.strftime("%Y%m%d%H"):
            continue
        have = {search_name(r[0]) for r in con.execute("SELECT name FROM dk_salaries WHERE draft_group_id=?", (gid,))}
        if set(names) <= have and (best is None or len(have) < best[0]):
            best = (len(have), gid)
    return best[1] if best else None


NO_SLATE = "no saved salary slate matches"


def contest(fcon, ncon, key: str) -> Tuple[Optional[dict], Optional[str]]:
    """(an uploaded Classic double-up with its saved slate, None) or (None, the plain reason it is left out)."""
    r = fcon.execute("SELECT r.sport, r.n_entries, MIN(e.contest_name) AS name, MIN(e.contest_date) AS date,"
                     " MIN(e.game_type) AS type FROM dk_contest_results r LEFT JOIN dk_entries e"
                     " ON e.contest_key=r.contest_key WHERE r.contest_key=? GROUP BY r.contest_key", (key,)).fetchone()
    if r["name"] is None:
        return None, "not in the uploaded entry history"
    if "double up" not in r["name"].lower() or r["sport"] not in ownership.START or (r["type"] or "Classic") != "Classic":
        return None, "not a Classic double-up"
    actual = actual_ownership(fcon, key)
    gid = match_slate(ncon if r["sport"] == "nba" else fcon, r["sport"], r["date"], actual)
    if gid is None:
        return None, NO_SLATE
    return {"contest_key": key, "sport": r["sport"], "entries": r["n_entries"], "name": r["name"], "date": r["date"],
            "gid": gid, "actual": actual}, None


def contests(fcon, ncon) -> Tuple[List[dict], List[str]]:
    """(double-up contests with full results and a saved slate, plain reasons for the ones left out)."""
    out, skipped = [], []
    for r in fcon.execute("SELECT r.contest_key, MIN(e.contest_name) AS name, MIN(e.contest_date) AS date"
                          " FROM dk_contest_results r LEFT JOIN dk_entries e ON e.contest_key=r.contest_key"
                          " GROUP BY r.contest_key ORDER BY date").fetchall():
        c, why = contest(fcon, ncon, r["contest_key"])
        if c is None:
            skipped.append(f"{r['name'] or r['contest_key']} {r['date'] or ''}: {why}")
        else:
            out.append(c)
    return out, skipped


def replay_steps(con, c: dict) -> Optional[dict]:
    """The slate's saved history: [(time, players as projected then)], first at lock, then before each later start.
    None = no projections before lock."""
    sl = ownership.slate(con, c["sport"], c["gid"])
    if sl is None:
        return None
    steps = []
    for t in sl["starts"]:
        when = t - timedelta(seconds=1)
        run = ownership.run_at(con, sl, when)
        if run is None:
            return None
        steps.append((when, run, ownership.load_players(con, c["sport"], c["gid"], run)))
    return {"slate": sl, "steps": steps}


def scored_players(players: List[dict], actual: Dict[str, float]) -> List[Tuple[int, float]]:
    """[(dk_player_id, actual percent)] of the fixed set the average miss is taken over."""
    out = []
    for p in players:
        a = actual.get(search_name(p["name"]), 0.0)
        if a > 0 or ownership.has_projection(p):
            out.append((p["dk_player_id"], a))
    return out


def average_miss(pred: Dict[int, float], target: List[Tuple[int, float]], at_least: float = 0.0) -> float:
    gaps = [abs(pred.get(d, 0.0) - a) for d, a in target if a >= at_least]
    return float(np.mean(gaps)) if gaps else float("nan")


def sampling_miss(target: List[Tuple[int, float]], entries: int) -> float:
    """The average miss a perfect prediction would still have, from the luck of who entered (field of that size)."""
    p = np.array([a for _, a in target]) / 100
    return float(np.mean(100 * np.sqrt(2 / np.pi) * np.sqrt(p * (1 - p) / entries)))


# --------------------------------------------------------------------------- fitting
def pick(losses: Dict[int, Dict[int, float]], group: List[int], sport: List[int]) -> int:
    """The setting (index) for a group: its slates' average misses plus PRIOR_SLATES times the sport's mean miss.
    losses {slate: {setting: miss}}. Only the slates listed are used."""
    options = next(iter(losses.values()))
    shared = {o: np.mean([losses[s][o] for s in sport]) for o in options}
    return min(options, key=lambda o: (sum(losses[s][o] for s in group) + PRIOR_SLATES * shared[o], o))


def _apart(a: int, b: int) -> bool:
    return False


def _rest(s: int, slates, shares: Callable[[int, int], bool]) -> List[int]:
    """The slates that may help fit slate s: not itself, nor one with some of the same games."""
    return [x for x in slates if x != s and not shares(s, x)]


def leave_one_out(losses: Dict[int, Dict[int, float]], group_of: Callable[[int], str],
                  shares: Callable[[int, int], bool] = _apart) -> Dict[int, int]:
    """{slate: the setting fitted without that slate}. shares(a, b) = two slates have games in common."""
    out = {}
    for s in losses:
        rest = _rest(s, losses, shares)
        if rest:
            out[s] = pick(losses, [x for x in rest if group_of(x) == group_of(s)], rest)
    return out


def held_out_swaps(chosen: Dict[int, int], misses: Dict[Tuple[int, int], Dict[int, float]],
                   group_of: Callable[[int], str], shares: Callable[[int, int], bool]) -> Dict[int, int]:
    """{slate: swap share fitted without it}. chosen = each slate's held-out field setting; misses {(slate, field
    setting): {share: final miss}}. The other slates are replayed under the judged slate's own held-out setting: their
    own were fitted with it in the data."""
    out = {}
    for s, g in chosen.items():
        rest = _rest(s, chosen, shares)
        out[s] = pick({x: misses[(x, g)] for x in rest}, [x for x in rest if group_of(x) == group_of(s)], rest)
    return out


_DATA: List[dict] = []


def _init(data):
    global _DATA
    _DATA = data


def _lock_job(job):
    i, g, n = job
    d = _DATA[i]
    lineups = field.simulate(d["sport"], d["steps"][0][2], GRID[g], n, seed=d["gid"])
    return i, g, average_miss(field.ownership(lineups), d["target"])


def _full_job(job):
    """Every update of one slate, once per swap share (they share the lineups at lock)
    -> [{'lock', 'final', 'base_lock', 'base_final'}] in SWAPS order."""
    i, g, steep, n = job
    d, settings = _DATA[i], GRID[g]
    when, _, players = d["steps"][0]
    first = ownership.predict(d["slate"], players, when, settings, steep, n)
    out = []
    for share in SWAPS:
        last = first
        for when, _, players in d["steps"][1:]:
            last = ownership.predict(d["slate"], players, when, dict(settings, swap_share=share), steep, n, last)
        out.append({"lock": first["own"], "final": last["own"], "base_lock": first["base"], "base_final": last["base"]})
    return i, g, out


def load(fcon, ncon) -> Tuple[List[dict], List[str]]:
    cs, skipped = contests(fcon, ncon)
    data = []
    for c in cs:
        h = replay_steps(ncon if c["sport"] == "nba" else fcon, c)
        if h is None:
            skipped.append(f"{c['name']} {c['date']}: no projections saved before lock")
            continue
        c.update(h, group=ownership.group_of(h["slate"]["games"]))
        c["target"] = scored_players(h["steps"][0][2], c["actual"])
        data.append(c)
    return data, skipped


def _corr(pred, target) -> float:
    a = np.array([[pred.get(d, 0.0), x] for d, x in target])
    return float(np.corrcoef(a.T)[0, 1])


def tune(data: List[dict], n: int, workers: int) -> dict:
    """{'fitted', 'steepness': settings from every slate; 'slates': each slate's held-out scores; 'lock_losses'}."""
    grp = lambda i: data[i]["group"]
    games = [{p["game_id"] for p in d["steps"][0][2]} for d in data]
    shares = lambda a, b: bool(games[a] & games[b])
    of: Dict[str, List[int]] = defaultdict(list)
    for i, d in enumerate(data):
        of[d["sport"]].append(i)
    lock: Dict[int, Dict[int, float]] = defaultdict(dict)
    out: dict = {"slates": [], "fitted": {}, "steepness": {}}
    with mp.Pool(workers, _init, (data,)) as pool:
        for i, g, miss in pool.imap_unordered(_lock_job, [(i, g, n) for i in range(len(data)) for g in range(len(GRID))]):
            lock[i][g] = miss
        out["lock_losses"] = {i: dict(v) for i, v in lock.items()}
        chosen: Dict[str, Dict[int, int]] = {}
        final: Dict[str, Dict[str, int]] = {}
        steep: Dict[int, float] = {}
        jobs = set()
        for s, ids in of.items():
            loss = {i: lock[i] for i in ids}
            chosen[s] = leave_one_out(loss, grp, shares)
            base = {i: {k: average_miss(field.baseline(s, data[i]["steps"][0][2], x), data[i]["target"])
                        for k, x in enumerate(STEEP)} for i in ids}
            steep.update({i: STEEP[k] for i, k in leave_one_out(base, lambda i: "all", shares).items()})
            out["steepness"][s] = STEEP[pick(base, [], ids)]
            final[s] = {g: pick(loss, [i for i in ids if grp(i) == g], ids) for g in ("small", "big")}
            jobs |= {(i, g, steep[i], n) for g in set(chosen[s].values()) | set(final[s].values()) for i in ids}
        full = {(i, g): got for i, g, got in pool.imap_unordered(_full_job, sorted(jobs))}
    misses = {(i, g): {k: average_miss(r["final"], data[i]["target"]) for k, r in enumerate(got)}
              for (i, g), got in full.items()}
    for s, ids in of.items():
        swap = held_out_swaps(chosen[s], misses, grp, shares)
        out["fitted"][s] = {
            g: dict(GRID[final[s][g]], swap_share=SWAPS[pick({i: misses[(i, final[s][g])] for i in ids},
                                                             [i for i in ids if grp(i) == g], ids)])
            for g in ("small", "big")}
        for i in ids:
            d, r, t = data[i], full[(i, chosen[s][i])][swap[i]], data[i]["target"]
            out["slates"].append({
                "sport": s, "group": d["group"], "date": d["date"][:10], "games": d["slate"]["games"],
                "entries": d["entries"], "players": len(t),
                "settings": dict(GRID[chosen[s][i]], swap_share=SWAPS[swap[i]]), "steepness": steep[i],
                "miss": {k: average_miss(v, t) for k, v in r.items()},
                "miss_top": {k: average_miss(v, t, 10.0) for k, v in r.items()},
                "corr": {k: _corr(v, t) for k, v in r.items()}, "luck": sampling_miss(t, d["entries"]),
                "untuned": lock[i][UNTUNED], "names": _biggest(d, r)})
    return out


def _biggest(d: dict, r: dict, k: int = 6) -> List[tuple]:
    name = {p["dk_player_id"]: p["name"] for p in d["steps"][0][2]}
    rows = [(name[i], round(r["final"].get(i, 0.0)), round(r["base_final"].get(i, 0.0)), round(a)) for i, a in d["target"]]
    return sorted(rows, key=lambda x: -abs(x[1] - x[3]))[:k]


def report(res: dict, log=print) -> None:
    log("average miss (points), each slate with settings fitted on the others; 'top' = players 10%+ owned")
    log("sport group date       games entries |  final  base | at-lock base | top: final base | corr  base | luck")
    for s in res["slates"]:
        m, t, c = s["miss"], s["miss_top"], s["corr"]
        log(f"{s['sport']:5} {s['group']:5} {s['date']} {s['games']:5} {s['entries']:7} | {m['final']:6.2f} {m['base_final']:5.2f} |"
            f" {m['lock']:7.2f} {m['base_lock']:4.2f} | {t['final']:10.1f} {t['base_final']:4.1f} |"
            f" {c['final']:.2f} {c['base_final']:.2f} | {s['luck']:.2f}  {s['settings']} {s['steepness']}")
        log("        biggest misses (name, ours, baseline, actual): " + str(s["names"]))
    for sport in sorted({s["sport"] for s in res["slates"]}):
        rows = [s for s in res["slates"] if s["sport"] == sport]

        def span(f):
            v = [f(s) for s in rows]
            return f"{np.mean(v):.1f} ({min(v):.1f} to {max(v):.1f})"
        log(f"{sport}, {len(rows)} slates, mean (lowest to highest slate): final miss {span(lambda s: s['miss']['final'])},"
            f" baseline {span(lambda s: s['miss']['base_final'])}, at lock {span(lambda s: s['miss']['lock'])}, untuned at lock"
            f" {span(lambda s: s['untuned'])}; players 10%+ owned {span(lambda s: s['miss_top']['final'])},"
            f" baseline {span(lambda s: s['miss_top']['base_final'])}; correlation {span(lambda s: 10 * s['corr']['final'])} / 10")
    log("fitted on every slate: " + json.dumps(res["fitted"]) + " steepness " + json.dumps(res["steepness"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=150)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out")
    a = ap.parse_args()
    fcon, ncon = db.connect(), nba_db.connect()
    data, skipped = load(fcon, ncon)
    fcon.close()
    ncon.close()
    for s in skipped:
        print("[skip]", s)
    res = tune(data, a.n, a.workers)
    report(res)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f)


if __name__ == "__main__":
    main()
