"""DraftKings NFL classic lineup optimizer (scipy.optimize.milp / HiGHS)."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint
from scipy.sparse import lil_matrix

from fp.solver import milp

CAP = 50000
SLOTS = ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST"]
OFF = ("QB", "RB", "WR", "TE")
SKILL = ("RB", "WR", "TE")
SLOT_CAP = {"QB": 1, "RB": 2, "WR": 3, "TE": 1, "FLEX": 1, "DST": 1}
BASE_MIN = {"RB": 2, "WR": 3, "TE": 1}


def check_slot_locks(pool, slot_locks) -> dict:
    """slot_locks {dk_player_id: slot} -> the same dict, slots upper-cased. A player can be locked in his own
    position's slot or (RB/WR/TE) in FLEX. ValueError when a slot is not his or a slot gets too many players."""
    by = {p["dk_player_id"]: p for p in pool}
    out, used = {}, defaultdict(list)
    for pid, slot in (slot_locks or {}).items():
        p = by.get(pid)
        if p is None:
            continue
        s = str(slot).upper()
        ok = s == p["position"] or (s == "FLEX" and p["position"] in SKILL)
        if not ok or s not in SLOT_CAP:
            raise ValueError(f"{p['name']} ({p['position']}) cannot play {s}.")
        out[pid] = s
        used[s].append(p["name"])
    for s, names in used.items():
        if len(names) > SLOT_CAP[s]:
            raise ValueError(f"Too many players locked in {s} ({', '.join(names)}): it has {SLOT_CAP[s]} spot"
                             f"{'' if SLOT_CAP[s] == 1 else 's'}.")
    return out


def load_pool(con, run_id: int, draft_group_id: int) -> list[dict]:
    rows = con.execute(
        """SELECT s.dk_player_id, s.player_id, s.name, s.position, s.roster_positions, s.salary,
                  s.team, s.opp, s.game_id, s.kickoff_utc,
                  COALESCE(p.mean, 0) AS proj, p.sd AS sd, p.p10 AS p10, p.p90 AS p90,
                  p.market_share AS market_share, p.no_props AS no_props
           FROM dk_salaries s
           LEFT JOIN fp_projections p
             ON p.player_id = s.player_id AND p.run_id = ? AND p.scoring = 'dk'
           WHERE s.draft_group_id = ?""",
        (run_id, draft_group_id),
    ).fetchall()
    keys = ["dk_player_id", "player_id", "name", "position", "roster_positions", "salary",
            "team", "opp", "game_id", "kickoff_utc", "proj", "sd", "p10", "p90", "market_share"]
    out = []
    for r in rows:
        d = {k: r[k] for k in keys}
        d["proj"] = float(d["proj"] or 0.0)
        d["no_props"] = bool(r["no_props"])
        out.append(d)
    return out


def add_game_rows(pool, first_var, add):
    """At least 2 distinct games: one 0/1 var per game (<= sum of its players) from column first_var on.
    Returns the new variable count (first_var when the pool has under 2 games)."""
    games = defaultdict(list)
    for i, p in enumerate(pool):
        games[p.get("game_id") or f"{p['team']}@{p.get('opp')}"].append(i)
    if len(games) < 2:
        return first_var
    glist = list(games)
    for gi, g in enumerate(glist):
        c = {j: -1.0 for j in games[g]}
        c[first_var + gi] = 1.0
        add(c, -np.inf, 0)  # g <= sum x
    add({first_var + gi: 1.0 for gi in range(len(glist))}, 2, np.inf)
    return first_var + len(glist)


def build_lineups(pool, n, roster, model, assemble, *, locks=(), excludes=(), max_exposure=1.0,
                  min_unique=1, randomness=0.0, seed=None, exposures=None, improve=None):
    """Shared outer loop of the DK optimizers. One MILP per lineup: maximise the (perturbed) projection of
    the y vars (one per pool row) under the exposure / lock / exclude bounds and the min-unique rows.
    model(lb, ub) -> (rows, lo, hi, nv): the sport's constraint rows (list of {col: coef}) over nv columns,
    the first len(pool) being y; extra columns are 0/1 integers. assemble(x, chosen) -> lineup dict.
    Stops at the first infeasible lineup.
    improve(chosen, A, lo, hi, lb, ub) -> chosen: may trade each lineup for another legal one (fp.dfs.ev_lineups). A, lo,
    hi = the rows above that only count players, min unique included: lo <= A @ y <= hi; lb and ub bound each y."""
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
        rows, lo, hi, nv = model(lb, ub)
        rows, lo, hi = list(rows), list(lo), list(hi)
        for L in prev:
            rows.append({i: 1.0 for i in L})
            lo.append(0)
            hi.append(roster - min_unique)
        A = lil_matrix((len(rows), nv))
        for r, c in enumerate(rows):
            for j, v in c.items():
                A[r, j] = v
        c = np.zeros(nv)
        c[:N] = -score
        bl = np.concatenate([lb, np.zeros(nv - N)])
        bu = np.concatenate([ub, np.ones(nv - N)])
        try:
            res = milp(c, constraints=LinearConstraint(A.tocsr(), lo, hi), integrality=np.ones(nv),
                       bounds=Bounds(bl, bu), options={"mip_rel_gap": 1e-6, "time_limit": 20})
        except Exception:
            break
        if res.x is None or res.status not in (0, 1):
            break
        chosen = [i for i in range(N) if res.x[i] > 0.5]
        if len(chosen) != roster:
            break
        if improve is not None:
            own = [r for r, coefs in enumerate(rows) if max(coefs, default=0) < N]
            chosen = sorted(improve(chosen, A.tocsr()[own][:, :N].toarray(), np.array(lo, float)[own],
                                    np.array(hi, float)[own], lb, ub))
        prev.append(chosen)
        counts[chosen] += 1
        results.append(assemble(res.x, chosen))
    return results


def _solve(pool, *, qb_stack, bring_back, no_opp_dst, max_per_team, min_salary, slot_locks=None):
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
    # a player locked in FLEX needs his position's own slots filled by others: RB in FLEX -> 3 RBs
    flex_pos = [p["position"] for p in pool if (slot_locks or {}).get(p["dk_player_id"]) == "FLEX"]
    for pos in flex_pos:
        add(one(idx[pos]), BASE_MIN[pos] + 1, np.inf)

    by_team = defaultdict(list)       # offensive players (incl QB) by team
    for i, p in enumerate(pool):
        if p["position"] in OFF:
            by_team[p["team"]].append(i)
    if max_per_team and max_per_team < 9:
        for t, ids in by_team.items():
            if len(ids) > max_per_team:
                add(one(ids), 0, max_per_team)

    nv = add_game_rows(pool, n, add)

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

    return rows, lo, hi, nv


def optimize(pool, n=1, *, locks=(), excludes=(), max_exposure=1.0, min_unique=1, qb_stack=1,
             bring_back=0, no_opp_dst=True, max_per_team=4, min_salary=0, randomness=0.0,
             seed=None, exposures=None, slot_locks=None, improve=None):
    """slot_locks {dk_player_id: slot}: lock a player in one slot (his position's, or FLEX for RB/WR/TE);
    he is also locked into every lineup. A player projected as not playing because no book has a prop on him (ADR 0047)
    is left out unless he is locked."""
    slot_locks = check_slot_locks(pool, slot_locks)
    locks = set(locks) | set(slot_locks)
    excludes = set(excludes) | {p["dk_player_id"] for p in pool if p.get("no_props") and p["dk_player_id"] not in locks}

    def model(lb, ub):
        return _solve(pool, qb_stack=qb_stack, bring_back=bring_back, no_opp_dst=no_opp_dst,
                      max_per_team=max_per_team, min_salary=min_salary, slot_locks=slot_locks)

    return build_lineups(pool, n, 9, model, lambda x, chosen: _build(pool, chosen, slot_locks), locks=locks,
                         excludes=excludes, max_exposure=max_exposure, min_unique=min_unique,
                         randomness=randomness, seed=seed, exposures=exposures, improve=improve)


def _build(pool, chosen, slot_locks=None):
    slot_locks = slot_locks or {}
    by = defaultdict(list)
    for i in chosen:
        by[pool[i]["position"]].append(i)
    nrb, nwr, nte = len(by["RB"]), len(by["WR"]), len(by["TE"])
    extra = "RB" if nrb == 3 else "WR" if nwr == 4 else "TE"
    # flex: latest kickoff among players of the extra position (ISO strings sort correctly)
    # a player locked in FLEX takes it; one locked in his position slot never does
    pinned = [i for i in chosen if slot_locks.get(pool[i]["dk_player_id"]) == "FLEX"]
    cand = [i for i in by[extra] if slot_locks.get(pool[i]["dk_player_id"]) != extra] or by[extra]
    cand = sorted(cand, key=lambda i: (pool[i].get("kickoff_utc") or "", -pool[i]["proj"]))
    flex = pinned[0] if pinned else cand[-1]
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
