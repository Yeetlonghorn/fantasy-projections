"""DraftKings NBA Classic lineup optimizer (8 players: PG SG SF PF C G F UTIL, $50,000 cap).

Same MILP loop as the NFL optimizer (fp.optimizer.dk.build_lineups); this module only adds the NBA model:
player vars y_i, slot vars z[i, s] for eligible pairs, game vars (at least 2 distinct games)."""
from __future__ import annotations

import json
from functools import partial
from typing import Dict, List, Optional, Tuple

from fp.optimizer.dk import add_game_rows, build_lineups

SLOTS = ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]
CAP = 50000
QUESTIONABLE = ("QUES", "GTD", "DTD")      # DOUBT is OUT already (ADR 0017); PROB counts in full


def play_share(status: Optional[str], starter: Optional[str], share: Optional[float]) -> Optional[float]:
    """The part of a player's DK points the optimizer counts (ADR 0046), or None = all of them. share: the run's
    setting questionable_share (None or 1 = off). A confirmed starter plays; an expected one is still in doubt."""
    if share is None or share >= 1 or status not in QUESTIONABLE or starter == "confirmed":
        return None
    return float(share)


def run_share(con, run_id: int) -> Optional[float]:
    """questionable_share as stored with the projection run; None for a run from before the setting."""
    r = con.execute("SELECT settings FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()
    return json.loads(r[0]).get("questionable_share") if r and r[0] else None


def load_pool(con, run_id: int, draft_group_id: int) -> Tuple[List[dict], List[dict]]:
    """(pool, left_out). pool = salary rows with a projection; left_out = {dk_player_id, player_id, name, team, salary,
    reason 'OUT' | 'no projection'}. Both sorted salary desc, then name.
    proj = the points the optimizer counts: full_proj (his DK points) x play_share, or full_proj when that is None.
    sd, p10, p50 and p90 are the run's own: they already hold a tagged player's chance to sit (ADR 0017)."""
    share = run_share(con, run_id)
    rows = con.execute(
        """SELECT s.dk_player_id, s.player_id, s.name, s.position, s.roster_positions, s.salary, s.team, s.opp,
                  s.game_id, s.tip_utc, s.dk_status,
                  p.player_id AS fp_pid, p.mean, p.sd, p.p10, p.p50, p.p90, p.minutes, p.minutes_source,
                  p.status, p.starter, p.frozen_run_id, p.market_share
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
        full, part = float(r["mean"] or 0.0), play_share(r["status"], r["starter"], share)
        pool.append({
            "dk_player_id": r["dk_player_id"], "player_id": r["player_id"], "name": r["name"],
            "position": r["position"], "roster_positions": r["roster_positions"], "salary": r["salary"],
            "team": r["team"], "opp": r["opp"], "game_id": r["game_id"], "tip_utc": r["tip_utc"],
            "dk_status": r["dk_status"], "proj": full if part is None else full * part,
            "full_proj": full, "play_share": part, "sd": r["sd"], "p10": r["p10"],
            "p50": r["p50"], "p90": r["p90"], "minutes": r["minutes"], "status": r["status"], "starter": r["starter"],
            "frozen": r["frozen_run_id"] is not None, "market_share": r["market_share"],
        })
    key = lambda d: (-d["salary"], d["name"])
    pool.sort(key=key)
    left_out.sort(key=key)
    return pool, left_out


def _eligible(p: dict) -> List[str]:
    have = set((p.get("roster_positions") or "").split("/"))
    return [s for s in SLOTS if s in have]


def _seated(can: List[List[str]]) -> bool:
    """True when every player gets a slot of his own; can = the slots each may fill."""
    who: Dict[str, int] = {}

    def seat(i: int, tried: set) -> bool:
        for s in can[i]:
            if s not in tried:
                tried.add(s)
                if s not in who or seat(who[s], tried):
                    who[s] = i
                    return True
        return False

    return all(seat(i, set()) for i in range(len(can)))


def assign_slots(players: List[dict], fixed: Optional[Dict[int, str]] = None) -> Dict[str, int]:
    """Late-swap slot order for 8 chosen players: {slot: index into players}. Later tip-offs go to the flexible
    slots (UTIL first, then G/F), earlier ones to PG SG SF PF C, so a late player can still be swapped out
    after the early games lock. Same tip-off: the higher projection takes the position slot (PG over G).
    Picks, over every legal assignment, the one with the latest player in UTIL, then the latest pair in G/F.
    fixed = {index into players: slot} for players the Owner locked in a slot; they always get it."""
    fixed = fixed or {}
    owner = {s: i for i, s in fixed.items()}
    order = sorted(range(len(players)), key=lambda i: (players[i].get("tip_utc") or "", -players[i]["proj"],
                                                      players[i]["name"]))
    rank = {i: r for r, i in enumerate(order)}  # 0 = earliest (ties: higher projection first)
    elig = [_eligible(p) for p in players]
    best, best_key = None, None
    cur: Dict[str, int] = {}

    def walk(k: int, used: set):
        nonlocal best, best_key
        if k == len(SLOTS):
            key = (rank[cur["UTIL"]], sorted((rank[cur["G"]], rank[cur["F"]]), reverse=True),
                   [-rank[cur[s]] for s in SLOTS[:5]])
            if best_key is None or key > best_key:
                best, best_key = dict(cur), key
            return
        s = SLOTS[k]
        for i in range(len(players)):
            if i not in used and s in elig[i] and fixed.get(i, s) == s and owner.get(s, i) == i:
                cur[s] = i
                used.add(i)
                walk(k + 1, used)
                used.discard(i)
        cur.pop(s, None)

    walk(0, set())
    if best is None:
        raise ValueError("These players fit no legal DraftKings lineup.")
    return best


def optimize(pool, n=1, *, locks=(), excludes=(), exclude_teams=(), max_exposure=1.0, min_unique=1,
             min_salary=0, randomness=0.0, seed=None, exposures: Optional[Dict] = None,
             slot_locks: Optional[Dict] = None, improve=None):
    """slot_locks {dk_player_id: slot}: lock a player in one slot he is eligible for (he is also locked).
    improve: see build_lineups; it also gets fits(chosen) -> the players fill the eight slots."""
    N = len(pool)
    teams = {t.upper() for t in exclude_teams}
    excludes = set(excludes)
    elig = [_eligible(p) for p in pool]
    for i, p in enumerate(pool):
        if p["team"] in teams:
            excludes.add(p["dk_player_id"])
        if not elig[i]:
            excludes.add(p["dk_player_id"])
    slot_locks = {k: str(v).upper() for k, v in (slot_locks or {}).items()}
    pidx = {p["dk_player_id"]: i for i, p in enumerate(pool)}
    slot_locks = {k: v for k, v in slot_locks.items() if k in pidx}
    taken: Dict[str, str] = {}
    for pid, s in slot_locks.items():
        p = pool[pidx[pid]]
        if s not in elig[pidx[pid]]:
            raise ValueError(f"{p['name']} cannot play {s} (DraftKings lists him at {p.get('roster_positions')}).")
        if s in taken:
            raise ValueError(f"{taken[s]} and {p['name']} are both locked in {s}.")
        taken[s] = p["name"]
    locks = set(locks) | set(slot_locks)
    for p in pool:
        if p["dk_player_id"] in locks:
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
        add({i: float(p["salary"]) for i, p in enumerate(pool)}, min_salary, CAP)
        for pid, s in slot_locks.items():
            add({zcol[(pidx[pid], s)]: 1.0}, 1, 1)
        nv = add_game_rows(pool, nz, add)
        return rows, lo, hi, nv

    def assemble(x, chosen):
        fixed = {k: slot_locks[pool[i]["dk_player_id"]] for k, i in enumerate(chosen)
                 if pool[i]["dk_player_id"] in slot_locks}
        slot_of = assign_slots([pool[i] for i in chosen], fixed)
        return {"players": [{"slot": s, **pool[chosen[slot_of[s]]]} for s in SLOTS],
                "salary": int(sum(pool[i]["salary"] for i in chosen)),
                "proj": float(sum(pool[i]["proj"] for i in chosen))}

    if improve is not None:
        improve = partial(improve, fits=lambda chosen: _seated([[slot_locks[pool[i]["dk_player_id"]]]
                          if pool[i]["dk_player_id"] in slot_locks else elig[i] for i in chosen]))
    return build_lineups(pool, n, 8, model, assemble, locks=locks, excludes=excludes, max_exposure=max_exposure,
                         min_unique=min_unique, randomness=randomness, seed=seed, exposures=exposures, improve=improve)


def to_dk_csv(lineups):
    lines = [",".join(SLOTS)]
    for lu in lineups:
        lines.append(",".join(str(p["dk_player_id"]) for p in lu["players"]))
    return "\n".join(lines) + "\n"
