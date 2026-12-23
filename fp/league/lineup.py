"""The optimal lineup: the legal lineup from the Owner's own roster with the most projected league points.

Who can move: a player with a number whose game has not started. Started players and players without a projection stay in
their ESPN slot; the IR slot is never used. A bye, Out or Doubtful counts as 0. No slot is left empty while someone who
plays fits in it. Equal lineups: the one with the fewest changes from ESPN's.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
from scipy.optimize import linear_sum_assignment

BENCH, IR = 20, 21
NOT_STARTING = (BENCH, IR)
SLOT_NAMES = {0: "QB", 1: "TQB", 2: "RB", 3: "RB/WR", 4: "WR", 5: "WR/TE", 6: "TE", 7: "OP", 8: "DT", 9: "DE", 10: "LB",
              11: "DL", 12: "CB", 13: "S", 14: "DB", 15: "DP", 16: "D/ST", 17: "K", 18: "P", 19: "HC", 20: "Bench",
              21: "IR", 23: "FLEX", 24: "ER"}
# The order ESPN's page lists them in
SLOT_ORDER = [0, 1, 2, 4, 6, 3, 5, 23, 7, 8, 9, 11, 24, 10, 12, 13, 14, 15, 16, 17, 18, 19]
FILL = 1000.0       # worth more than any player's points: fill every slot somebody can play in first
STAY = 1e-4         # worth less than any difference shown: equal lineups keep ESPN's


def slot_order(slots: Dict[int, int]) -> List[int]:
    return sorted((s for s, n in slots.items() if n > 0 and s not in NOT_STARTING),
                  key=lambda s: (SLOT_ORDER.index(s) if s in SLOT_ORDER else 99, s))


def optimize(players: List[Dict[str, Any]], slots: Dict[int, int]) -> Dict[Any, int]:
    """players: [{key, slot, eligible, points (None = no projection), plays (False = counted as 0: bye, Out, Doubtful),
    started}]. slots: ESPN slot id -> how many. -> {key: slot} for everyone not in the IR slot."""
    out, free = {}, []
    room = {s: n for s, n in slots.items() if s not in NOT_STARTING}
    for p in players:
        if p["slot"] == IR:
            continue
        out[p["key"]] = p["slot"]
        if p["started"] or p["points"] is None:
            if p["slot"] in room:
                room[p["slot"]] -= 1
        else:
            free.append(p)
    places = [s for s, n in room.items() for _ in range(max(n, 0))]
    if not free or not places:
        return out
    # one row per player, one column per open place, then a bench column for everyone
    worth = np.full((len(free), len(places) + len(free)), -1e9)
    worth[:, len(places):] = 0.0
    for i, p in enumerate(free):
        for j, s in enumerate(places):
            if s in p["eligible"] or s == p["slot"]:    # where ESPN has him is legal by definition
                worth[i, j] = (FILL + p["points"] if p["plays"] else 0.0) + (STAY if s == p["slot"] else 0.0)
        if p["slot"] == BENCH:
            worth[i, len(places):] = STAY
    for i, j in zip(*linear_sum_assignment(worth, maximize=True)):
        out[free[i]["key"]] = places[j] if j < len(places) else BENCH
    return out


def total(players: List[Dict[str, Any]], slot_of: Dict[Any, Optional[int]]) -> float:
    """Projected points of a lineup's starters; players without a projection are not counted."""
    return float(sum(p["points"] for p in players
                     if p["points"] is not None and slot_of.get(p["key"], IR) not in NOT_STARTING))
