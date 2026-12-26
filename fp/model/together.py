"""Players in the same game move together (ADR 0029), for the Cash % simulation only.

For runs saved before games were simulated whole (NBA ADR 0043, NFL ADR 0048), and for players a whole game leaves out.

Each player's own simulated DK points stay exactly as they are; only WHICH simulated game each number belongs to is
rearranged, so that players of one game rise and fall together as much as they did in past box scores. No player's
mean, Floor, Median or Ceiling can change.

How: one correlated normal draw per player per simulated game (a Gaussian copula). A player's highest DK numbers go to
the games where his draw is highest. The correlations sit in together.json, fitted by fp.model.together_fit:
{sport: {"team": {"A|B": r}, "opp": {"A|B": r}}}, A and B being roles in alphabetical order.

Roles. NFL: QB, DST, and RB / WR / TE numbered by projected DK points within the team (RB1..RB3, WR1..WR4, TE1, TE2;
anyone deeper counts as the last one; a backup QB, kicker or defender has no role and moves alone). NBA: guard,
forward, center, with the team's top 3 by projected DK points apart (G1 = a guard among them, G2 = any other); a
player listed at two positions is part each, an unrecognized position a third of each. Players of different games are
not linked. Limitation: a normal draw links ordinary and extreme games equally strongly.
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
NFL_DEPTH = {"QB": 1, "RB": 3, "WR": 4, "TE": 2, "DST": 1}
NBA_TOP = 3
MIN_EIGENVALUE = 1e-4


@lru_cache(maxsize=1)
def params() -> dict:
    return json.loads(PARAMS_PATH.read_text(encoding="utf-8"))


def pair_key(a: str, b: str) -> str:
    return "|".join(sorted((a, b)))


def role_name(position: str, rank: int) -> Optional[str]:
    """rank: 0 = the team's best projected player at the position. None = no role: a QB behind the starter plays when
    the starter does not, so he must not rise with the starter's receivers."""
    if position == "QB" and rank:
        return None
    depth = NFL_DEPTH[position]
    return position if depth == 1 else "%s%d" % (position, min(rank + 1, depth))


def nba_role(group: str, rank: int) -> str:
    """rank: 0 = the team's best projected player."""
    return group + ("1" if rank < NBA_TOP else "2")


def _by_projection(players: Sequence[dict], idx: List[int]) -> List[int]:
    return sorted(idx, key=lambda i: -(players[i].get("proj") or 0.0))


def _nfl_roles(players: Sequence[dict]) -> List[Dict[str, float]]:
    out: List[Dict[str, float]] = [{} for _ in players]
    groups = defaultdict(list)
    for i, p in enumerate(players):
        if p.get("position") in NFL_DEPTH:
            groups[p.get("game_id"), p["team"], p["position"]].append(i)
    for (_g, _t, pos), idx in groups.items():
        for rank, i in enumerate(_by_projection(players, idx)):
            name = role_name(pos, rank)
            out[i] = {name: 1.0} if name else {}
    return out


def _nba_roles(players: Sequence[dict]) -> List[Dict[str, float]]:
    out: List[Dict[str, float]] = [{} for _ in players]
    teams = defaultdict(list)
    for i, p in enumerate(players):
        teams[p.get("game_id"), p["team"]].append(i)
    for idx in teams.values():
        for rank, i in enumerate(_by_projection(players, idx)):
            if players[i].get("position"):
                out[i] = {nba_role(g, rank): share for g, share in position_groups(players[i]["position"]).items()}
    return out


def roles(sport: str, players: Sequence[dict]) -> List[Dict[str, float]]:
    """{role: share} per player."""
    return {"nfl": _nfl_roles, "nba": _nba_roles}[sport](players)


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
            r[i, j] = r[j, i] = sum(a * b * table.get(pair_key(x, y), 0.0)
                                    for x, a in shares[i].items() for y, b in shares[j].items())
    return nearest_valid(r)


def move_together(sport: str, players: Sequence[dict], draws: np.ndarray, seed: int = 0,
                  fitted: Optional[dict] = None) -> np.ndarray:
    """draws [players, simulated games] -> the same numbers per player, rearranged so players of a game move together.

    players: {"game_id", "team", "position", "proj" (DK points, for the roles)}. Pass every projected player of a
    team, not just the lineup's, or the roles come out wrong. A player without a game_id moves alone."""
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
    out = np.empty_like(draws)
    np.put_along_axis(out, np.argsort(z, axis=1), np.sort(draws, axis=1), axis=1)
    return out
