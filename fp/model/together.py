"""Players in the same game move together (ADR 0029), for the Cash % simulation only.

Each player's own simulated DK points stay exactly as they are; only WHICH simulated game each number belongs to is
rearranged, so that players of one game rise and fall together as much as they did in past box scores. No player's
mean, Floor, Median or Ceiling can change.

How: one correlated normal draw per player per simulated game (a Gaussian copula). A player's highest DK numbers go to
the games where his draw is highest. The correlations sit in together.json, fitted by fp.model.together_fit:
{sport: {"team": {"A|B": r}, "opp": {"A|B": r}}}, A and B being roles in alphabetical order.

Roles. NFL: QB, DST, and RB / WR / TE numbered by projected DK points within the team (RB1, RB2, WR1..WR3, TE1; anyone
deeper counts as the last one; a backup QB has no role). NBA: guard, forward, center; a player listed at two is part each. Unknown role or
another game: no correlation. Limitation: a normal draw links ordinary and extreme games equally strongly.
"""
from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np

from fp.model.nba_minutes import position_groups

PARAMS_PATH = Path(__file__).with_name("together.json")
NFL_DEPTH = {"QB": 1, "RB": 2, "WR": 3, "TE": 1, "DST": 1}
MIN_EIGENVALUE = 1e-4


@lru_cache(maxsize=1)
def params() -> dict:
    return json.loads(PARAMS_PATH.read_text(encoding="utf-8"))


def role_name(position: str, rank: int) -> Optional[str]:
    """rank: 0 = the team's best projected player at the position. None = no role: a QB behind the starter plays when
    the starter does not, so he must not rise with the starter's receivers."""
    if position == "QB" and rank:
        return None
    depth = NFL_DEPTH[position]
    return position if depth == 1 else "%s%d" % (position, min(rank + 1, depth))


def _nfl_roles(players: Sequence[dict]) -> List[Dict[str, float]]:
    out: List[Dict[str, float]] = [{} for _ in players]
    groups = defaultdict(list)
    for i, p in enumerate(players):
        if p.get("position") in NFL_DEPTH:
            groups[p["game_id"], p["team"], p["position"]].append(i)
    for (_g, _t, pos), idx in groups.items():
        for rank, i in enumerate(sorted(idx, key=lambda i: -(players[i].get("proj") or 0.0))):
            name = role_name(pos, rank)
            out[i] = {name: 1.0} if name else {}
    return out


def roles(sport: str, players: Sequence[dict]) -> List[Dict[str, float]]:
    """{role: share} per player."""
    if sport == "nfl":
        return _nfl_roles(players)
    return [position_groups(p["position"]) if p.get("position") else {} for p in players]


def nearest_valid(r: np.ndarray) -> np.ndarray:
    """The same matrix when it is a possible correlation matrix; otherwise its negative directions are cut off."""
    w, v = np.linalg.eigh(r)
    if w.min() >= MIN_EIGENVALUE:
        return r
    fixed = (v * np.maximum(w, MIN_EIGENVALUE)) @ v.T
    d = np.sqrt(np.diag(fixed))
    return fixed / np.outer(d, d)


def correlation(shares: Sequence[Dict[str, float]], teams: Sequence[str], fitted: dict) -> np.ndarray:
    """Correlation matrix of the players of one game."""
    n = len(shares)
    r = np.eye(n)
    for i in range(n):
        for j in range(i):
            table = fitted["team" if teams[i] == teams[j] else "opp"]
            r[i, j] = r[j, i] = sum(a * b * table.get("|".join(sorted((x, y))), 0.0)
                                    for x, a in shares[i].items() for y, b in shares[j].items())
    return nearest_valid(r)


def move_together(sport: str, players: Sequence[dict], draws: np.ndarray, seed: int = 0,
                  fitted: Optional[dict] = None) -> np.ndarray:
    """draws [players, simulated games] -> the same numbers per player, rearranged so players of a game move together.

    players: {"game_id", "team", "position", "proj" (NFL: DK points, for the roles)}. Pass every projected player of a
    team, not just the lineup's, or the NFL roles come out wrong. A player without a game_id moves alone."""
    fitted = params()[sport] if fitted is None else fitted
    draws = np.asarray(draws, dtype=float)
    rng = np.random.default_rng(seed)
    z = rng.standard_normal(draws.shape)
    games = defaultdict(list)
    for i, p in enumerate(players):
        if p.get("game_id"):
            games[p["game_id"]].append(i)
    share = roles(sport, players)
    for idx in games.values():
        r = correlation([share[i] for i in idx], [players[i]["team"] for i in idx], fitted)
        z[idx] = np.linalg.cholesky(r) @ z[idx]
    # equal numbers (zeros, mostly) are ordered at random, not by where they stood
    order = np.lexsort((rng.random(draws.shape), draws), axis=1)
    out = np.empty_like(draws)
    np.put_along_axis(out, np.argsort(z, axis=1), np.take_along_axis(draws, order, axis=1), axis=1)
    return out
