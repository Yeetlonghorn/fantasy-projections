"""DraftKings NBA Classic lineup optimizer (8 players: PG SG SF PF C G F UTIL, $50,000 cap).

Same MILP loop as the NFL optimizer (fp.optimizer.dk.build_lineups); this module only adds the NBA model:
player vars y_i, slot vars z[i, s] for eligible pairs, game vars (at least 2 distinct games)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from fp.optimizer.dk import add_game_rows, build_lineups

SLOTS = ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]
CAP = 50000


def load_pool(con, run_id: int, draft_group_id: int) -> Tuple[List[dict], List[dict]]:
    """(pool, left_out). pool = salary rows with a projection; left_out = {dk_player_id, player_id, name, team, salary,
    reason 'OUT' | 'no projection'}. Both sorted salary desc, then name."""
    rows = con.execute(
        """SELECT s.dk_player_id, s.player_id, s.name, s.position, s.roster_positions, s.salary, s.team, s.opp,
                  s.game_id, s.tip_utc, s.dk_status,
                  p.player_id AS fp_pid, p.mean, p.sd, p.p10, p.p50, p.p90, p.minutes, p.minutes_source,
                  p.status, p.starter, p.frozen_run_id
           FROM dk_salaries s
           LEFT JOIN fp_projections p
             ON p.player_id = s.player_id AND p.run_id = ? AND p.scoring = 'dk'
           WHERE s.draft_group_id = ?""",
        (run_id, draft_group_id),
    ).fetchall()
    pool, left_out = [], []
    for r in rows:
        reason = None
        if r["player_id"] is None or r["fp_pid"] is None:
            reason = "no projection"
        elif r["status"] == "OUT" or r["minutes_source"] == "out":
            reason = "OUT"
        if reason:
            left_out.append({"dk_player_id": r["dk_player_id"], "player_id": r["player_id"], "name": r["name"], "team": r["team"],
                             "salary": r["salary"], "reason": reason,
                             "position": r["position"], "roster_positions": r["roster_positions"], "opp": r["opp"],
                             "game_id": r["game_id"], "tip_utc": r["tip_utc"]})
            continue
        pool.append({
            "dk_player_id": r["dk_player_id"], "player_id": r["player_id"], "name": r["name"],
            "position": r["position"], "roster_positions": r["roster_positions"], "salary": r["salary"],
            "team": r["team"], "opp": r["opp"], "game_id": r["game_id"], "tip_utc": r["tip_utc"],
            "dk_status": r["dk_status"], "proj": float(r["mean"] or 0.0), "sd": r["sd"], "p10": r["p10"],
            "p50": r["p50"], "p90": r["p90"], "minutes": r["minutes"], "status": r["status"], "starter": r["starter"],
            "frozen": r["frozen_run_id"] is not None,
        })
    key = lambda d: (-d["salary"], d["name"])
    pool.sort(key=key)
    left_out.sort(key=key)
    return pool, left_out


def _eligible(p: dict) -> List[str]:
    have = set((p.get("roster_positions") or "").split("/"))
    return [s for s in SLOTS if s in have]


def optimize(pool, n=1, *, locks=(), excludes=(), exclude_teams=(), max_exposure=1.0, min_unique=1,
             min_salary=0, randomness=0.0, seed=None, exposures: Optional[Dict] = None,
             fixed: Optional[Dict[int, str]] = None):
    N = len(pool)
    fixed = dict(fixed or {})
    locks = tuple(locks) + tuple(fixed)
    teams = {t.upper() for t in exclude_teams}
    excludes = set(excludes)
    elig = [_eligible(p) for p in pool]
    for i, p in enumerate(pool):
        if p["team"] in teams:
            excludes.add(p["dk_player_id"])
        if not elig[i]:
            excludes.add(p["dk_player_id"])
    for p in pool:
        if p["dk_player_id"] in set(locks):
            if p["team"] in teams:
                raise ValueError(f"{p['name']} is locked but his team ({p['team']}) is excluded.")
            if p["dk_player_id"] in excludes:
                raise ValueError(f"{p['name']} is locked but also excluded (or fits no lineup slot).")
    # slot vars: columns N.. in (player, slot) order
    zcol: Dict[Tuple[int, str], int] = {}
    for i in range(N):
        for s in elig[i]:
            zcol[(i, s)] = N + len(zcol)
    nz = N + len(zcol)

    def model(lb, ub):
        rows, lo, hi = [], [], []

        def add(c, l, h):
            rows.append(c)
            lo.append(l)
            hi.append(h)

        for s in SLOTS:
            add({c: 1.0 for (i, ss), c in zcol.items() if ss == s}, 1, 1)
        for i in range(N):
            c = {zcol[(i, s)]: 1.0 for s in elig[i]}
            c[i] = -1.0
            add(c, 0, 0)
        for i, p in enumerate(pool):
            if p["dk_player_id"] in fixed:
                if (i, fixed[p["dk_player_id"]]) not in zcol:
                    raise ValueError(f"{p['name']} cannot fill the {fixed[p['dk_player_id']]} slot.")
                add({zcol[(i, fixed[p["dk_player_id"]])]: 1.0}, 1, 1)
        add({i: float(p["salary"]) for i, p in enumerate(pool)}, min_salary, CAP)
        nv = add_game_rows(pool, nz, add)
        return rows, lo, hi, nv

    def assemble(x, chosen):
        slot_of = {}
        for (i, s), c in zcol.items():
            if x[c] > 0.5:
                slot_of[s] = i
        return {"players": [{"slot": s, **pool[slot_of[s]]} for s in SLOTS],
                "salary": int(sum(pool[i]["salary"] for i in chosen)),
                "proj": float(sum(pool[i]["proj"] for i in chosen))}

    return build_lineups(pool, n, 8, model, assemble, locks=locks, excludes=excludes, max_exposure=max_exposure,
                         min_unique=min_unique, randomness=randomness, seed=seed, exposures=exposures)


def to_dk_csv(lineups):
    lines = [",".join(SLOTS)]
    for lu in lineups:
        lines.append(",".join(str(p["dk_player_id"]) for p in lu["players"]))
    return "\n".join(lines) + "\n"


def _parse(t) -> Optional[datetime]:
    if not t:
        return None
    d = datetime.fromisoformat(str(t).strip().replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def late_swap(pool, left_out, lineup, swap_utc, now, *, locks=(), excludes=(), exclude_teams=()):
    """Best re-fill of a held lineup at a swap time: players whose game tips before swap_utc stay in their slots,
    the rest are re-optimised from games tipping at or after it. See docs/nba-plan.md "Late swap"."""
    by_id = {}
    for p in pool:
        by_id[p["dk_player_id"]] = dict(p, reason=None)
    for x in left_out:
        d = dict(x)
        d.setdefault("proj", 0.0)
        d["proj"] = 0.0
        by_id[x["dk_player_id"]] = d
    if sorted(lineup) != sorted(SLOTS):
        raise ValueError("A lineup needs exactly the 8 slots: " + " ".join(SLOTS) + ".")
    ids = [lineup[s] for s in SLOTS]
    if len(set(ids)) != 8:
        raise ValueError("The same player is in two slots of the lineup.")
    for s in SLOTS:
        p = by_id.get(lineup[s])
        if p is None:
            raise ValueError(f"Player {lineup[s]} (slot {s}) is not on this slate.")
        if s not in (p.get("roster_positions") or "").split("/"):
            raise ValueError(f"{p['name']} cannot play the {s} slot.")
    sal_before = sum(by_id[i]["salary"] for i in ids)
    if sal_before > CAP:
        raise ValueError(f"The lineup costs {sal_before:,} and the cap is 50,000.")
    swap = _parse(swap_utc)
    tips = {i: _parse(p.get("tip_utc")) for i, p in by_id.items()}
    tipped = lambda i: tips[i] is not None and tips[i] < swap
    kept = {i: s for s, i in lineup.items() if tipped(i)}
    teams = {t.upper() for t in exclude_teams}
    excludes = set(excludes)
    for x in locks:
        if x in kept:
            continue
        q = by_id.get(x)
        if q is None:
            raise ValueError(f"Locked player {x} is not on this slate.")
        if x in excludes:
            raise ValueError(f"{q['name']} is locked but also excluded.")
        if q.get("reason"):
            raise ValueError(f"{q['name']} is locked but is not in the player pool ({q['reason']}).")
        if tipped(x):
            raise ValueError(f"{q['name']} is locked but his game tips before the swap time and he is not in your lineup.")
        if q["team"] in teams:
            raise ValueError(f"{q['name']} is locked but his team ({q['team']}) is excluded.")
    solve = []
    for i, p in by_id.items():
        if i in kept:
            solve.append(dict(p, proj=0.0 if p.get("reason") else p["proj"]))
        elif not p.get("reason") and not tipped(i) and p["team"] not in teams and i not in excludes:
            solve.append(p)
    if len(solve) < 8:
        raise ValueError("No legal lineup with those locks and excludes.")
    res = optimize(solve, n=1, locks=tuple(locks), fixed=kept, randomness=0.0)
    if not res:
        raise ValueError("No legal lineup with those locks and excludes.")
    chosen = res[0]["players"]
    slot_of = {p["dk_player_id"]: p["slot"] for p in chosen}
    orig = {i: s for s, i in lineup.items()}
    open_slots = [s for s in SLOTS if s not in kept.values()]
    movers = [p for p in chosen if p["dk_player_id"] not in kept]
    cost = np.zeros((len(movers), len(open_slots)))
    for a, p in enumerate(movers):
        el = _eligible(p)
        for b, s in enumerate(open_slots):
            cost[a, b] = 1e6 if s not in el else (-1.0 if orig.get(p["dk_player_id"]) == s else 0.0)
    ra, cb = linear_sum_assignment(cost)
    for a, b in zip(ra, cb):
        slot_of[movers[a]["dk_player_id"]] = open_slots[b]
    solved = {p["dk_player_id"]: p for p in chosen}
    after_id = {slot_of[i]: i for i in slot_of}

    def row(i, s, is_kept):
        d = dict(by_id[i] if i in by_id else solved[i])
        d["proj"] = 0.0 if d.get("reason") else d["proj"]
        d.update(slot=s, kept=is_kept)
        return d
    after = [row(after_id[s], s, after_id[s] in kept) for s in SLOTS]
    before = [row(lineup[s], s, lineup[s] in kept) for s in SLOTS]
    swaps = []
    new_slot = {p["dk_player_id"]: p["slot"] for p in after}
    old_slot = {p["dk_player_id"]: p["slot"] for p in before}
    for b, a in zip(before, after):
        if b["dk_player_id"] != a["dk_player_id"]:
            swaps.append({
                "slot": a["slot"],
                "out": {"dk_player_id": b["dk_player_id"], "name": b["name"], "team": b["team"], "salary": b["salary"],
                        "proj": b["proj"], "reason": b.get("reason"),
                        "moved_to": new_slot.get(b["dk_player_id"])},
                "in": {"dk_player_id": a["dk_player_id"], "name": a["name"], "team": a["team"], "salary": a["salary"],
                       "proj": a["proj"], "moved_from": old_slot.get(a["dk_player_id"])},
                "gain": a["proj"] - b["proj"]})
    pb = float(sum(p["proj"] for p in before))
    pa = float(sum(p["proj"] for p in after))
    started = sorted({(tips[i], p["game_id"]) for i, p in by_id.items()
                      if p.get("game_id") and tips[i] is not None and swap <= tips[i] <= now})
    tip_str = {}
    for p in by_id.values():
        if p.get("tip_utc") and p.get("game_id"):
            tip_str[p["game_id"]] = p["tip_utc"]
    return {"lineup": after, "before": before, "swaps": swaps, "proj_before": pb, "proj_after": pa, "gain": pa - pb,
            "salary_before": int(sal_before), "salary_after": int(sum(p["salary"] for p in after)),
            "clock_ahead": now > swap,
            "started": [{"game_id": g, "tip_utc": tip_str[g]} for _, g in started]}
