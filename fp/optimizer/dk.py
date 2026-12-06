"""DraftKings NFL classic lineup optimizer (scipy.optimize.milp / HiGHS)."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

CAP = 50000
SLOTS = ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST"]
OFF = ("QB", "RB", "WR", "TE")
SKILL = ("RB", "WR", "TE")


def load_pool(con, run_id: int, draft_group_id: int) -> list[dict]:
    rows = con.execute(
        """SELECT s.dk_player_id, s.player_id, s.name, s.position, s.roster_positions, s.salary,
                  s.team, s.opp, s.game_id, s.kickoff_utc,
                  COALESCE(p.mean, 0) AS proj, p.sd AS sd, p.p90 AS p90
           FROM dk_salaries s
           LEFT JOIN fp_projections p
             ON p.player_id = s.player_id AND p.run_id = ? AND p.scoring = 'dk'
           WHERE s.draft_group_id = ?""",
        (run_id, draft_group_id),
    ).fetchall()
    keys = ["dk_player_id", "player_id", "name", "position", "roster_positions", "salary",
            "team", "opp", "game_id", "kickoff_utc", "proj", "sd", "p90"]
    out = []
    for r in rows:
        d = {k: r[k] for k in keys}
        d["proj"] = float(d["proj"] or 0.0)
        out.append(d)
    return out


def _solve(pool, score, lb, ub, prev, *, qb_stack, bring_back, no_opp_dst, max_per_team, min_salary):
    n = len(pool)
    rows, lo, hi = [], [], []  # each row: (dict col->coef)

    def add(coefs, l, h):
        rows.append(coefs)
        lo.append(l)
        hi.append(h)

    idx = defaultdict(list)
    for i, p in enumerate(pool):
        idx[p["position"]].append(i)
    one = lambda ids: {i: 1.0 for i in ids}

    add(one(idx["QB"]), 1, 1)
    add(one(idx["DST"]), 1, 1)
    add(one(idx["RB"]), 2, 3)
    add(one(idx["WR"]), 3, 4)
    add(one(idx["TE"]), 1, 2)
    add(one(idx["RB"] + idx["WR"] + idx["TE"]), 7, 7)
    add({i: float(p["salary"]) for i, p in enumerate(pool)}, min_salary, CAP)

    by_team = defaultdict(list)       # offensive players (incl QB) by team
    for i, p in enumerate(pool):
        if p["position"] in OFF:
            by_team[p["team"]].append(i)
    if max_per_team and max_per_team < 9:
        for t, ids in by_team.items():
            if len(ids) > max_per_team:
                add(one(ids), 0, max_per_team)

    # games: at least 2 distinct
    games = defaultdict(list)
    for i, p in enumerate(pool):
        games[p.get("game_id") or f"{p['team']}@{p.get('opp')}"].append(i)
    if len(games) >= 2:
        glist = list(games)
        nv = n + len(glist)
        for gi, g in enumerate(glist):
            c = {j: -1.0 for j in games[g]}
            c[n + gi] = 1.0
            add(c, -np.inf, 0)  # g <= sum x
        add({n + gi: 1.0 for gi in range(len(glist))}, 2, np.inf)
    else:
        nv = n

    teams_qb = defaultdict(list)
    for i in idx["QB"]:
        teams_qb[pool[i]["team"]].append(i)
    for t, qbs in teams_qb.items():
        opp = {pool[i]["opp"] for i in qbs}
        if qb_stack > 0:
            mates = [i for i in by_team[t] if pool[i]["position"] in ("WR", "TE")]
            c = {i: 1.0 for i in mates}
            for q in qbs:
                c[q] = -float(qb_stack)
            add(c, 0, np.inf)
        if bring_back > 0:
            ot = next(iter(opp)) if opp else None
            others = [i for i in by_team.get(ot, []) if pool[i]["position"] in SKILL]
            c = {i: 1.0 for i in others}
            for q in qbs:
                c[q] = -float(bring_back)
            add(c, 0, np.inf)
    if no_opp_dst:
        for d in idx["DST"]:
            ot = pool[d]["opp"]
            ids = by_team.get(ot, [])
            if ids:
                c = {i: 1.0 for i in ids}
                c[d] = 9.0
                add(c, -np.inf, 9)

    A = lil_matrix((len(rows) + len(prev), nv))
    lo2, hi2 = list(lo), list(hi)
    for r, c in enumerate(rows):
        for j, v in c.items():
            A[r, j] = v
    return A, lo2, hi2, nv


def optimize(pool, n=1, *, locks=(), excludes=(), max_exposure=1.0, min_unique=1, qb_stack=1,
             bring_back=0, no_opp_dst=True, max_per_team=4, min_salary=0, randomness=0.0,
             seed=None, exposures=None):
    rng = np.random.default_rng(seed)
    locks, excludes = set(locks), set(excludes)
    exposures = exposures or {}
    N = len(pool)
    if N == 0:
        return []
    base = np.array([p["proj"] for p in pool], float)
    sds = np.array([(p.get("sd") if p.get("sd") is not None else np.nan) for p in pool], float)
    counts = np.zeros(N, int)
    prev: list[list[int]] = []
    results = []

    max_cnt = np.full(N, max(1, math.floor(max_exposure * n + 1e-9)), int)
    min_cnt = np.zeros(N, int)
    for i, p in enumerate(pool):
        e = exposures.get(p["dk_player_id"])
        if e is not None:
            min_cnt[i] = math.ceil(e[0] * n - 1e-9)
            max_cnt[i] = math.floor(e[1] * n + 1e-9)

    for k in range(n):
        if randomness > 0:
            z = rng.standard_normal(N)
            pert = np.where(np.isnan(sds), base * (1 + randomness * z), base + randomness * np.nan_to_num(sds) * z)
            score = np.clip(pert, 0, None)
        else:
            score = base
        remaining = n - k
        lb = np.zeros(N)
        ub = np.ones(N)
        for i, p in enumerate(pool):
            pid = p["dk_player_id"]
            if pid in excludes or counts[i] >= max_cnt[i]:
                ub[i] = 0
            if pid in locks:
                lb[i] = 1
            if min_cnt[i] - counts[i] >= remaining:
                lb[i] = 1
        if (lb > ub).any():
            break
        A, lo, hi, nv = _solve(pool, score, lb, ub, prev, qb_stack=qb_stack, bring_back=bring_back,
                               no_opp_dst=no_opp_dst, max_per_team=max_per_team, min_salary=min_salary)
        r0 = len(lo)
        for j, L in enumerate(prev):
            for i in L:
                A[r0 + j, i] = 1.0
            lo.append(0)
            hi.append(9 - min_unique)
        c = np.zeros(nv)
        c[:N] = -score
        integ = np.ones(nv)
        bl = np.concatenate([lb, np.zeros(nv - N)])
        bu = np.concatenate([ub, np.ones(nv - N)])
        try:
            res = milp(c, constraints=LinearConstraint(A.tocsr(), lo, hi), integrality=integ,
                       bounds=Bounds(bl, bu), options={"mip_rel_gap": 1e-6, "time_limit": 20})
        except Exception:
            break
        if res.x is None or res.status not in (0, 1):
            break
        chosen = [i for i in range(N) if res.x[i] > 0.5]
        if len(chosen) != 9:
            break
        prev.append(chosen)
        counts[chosen] += 1
        results.append(_build(pool, chosen))
    return results


def _build(pool, chosen):
    by = defaultdict(list)
    for i in chosen:
        by[pool[i]["position"]].append(i)
    nrb, nwr, nte = len(by["RB"]), len(by["WR"]), len(by["TE"])
    extra = "RB" if nrb == 3 else "WR" if nwr == 4 else "TE"
    # flex: latest kickoff among players of the extra position (ISO strings sort correctly)
    cand = sorted(by[extra], key=lambda i: (pool[i].get("kickoff_utc") or "", -pool[i]["proj"]))
    flex = cand[-1]
    ordered = []
    for pos, slot in (("QB", "QB"), ("RB", "RB"), ("WR", "WR"), ("TE", "TE")):
        ids = [i for i in by[pos] if i != flex]
        ids.sort(key=lambda i: -pool[i]["proj"])
        ordered += [(slot, i) for i in ids]
    # slot order: QB RB RB WR WR WR TE FLEX DST
    ordered.append(("FLEX", flex))
    ordered.append(("DST", by["DST"][0]))
    players = [{"slot": s, **pool[i]} for s, i in ordered]
    return {"players": players, "salary": int(sum(pool[i]["salary"] for i in chosen)),
            "proj": float(sum(pool[i]["proj"] for i in chosen))}


def to_dk_csv(lineups):
    lines = [",".join(SLOTS)]
    for lu in lineups:
        lines.append(",".join(str(p["dk_player_id"]) for p in lu["players"]))
    return "\n".join(lines) + "\n"
