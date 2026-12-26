"""Lineups built for EV instead of projected points: the expected profit in one double-up or 50/50 (ADR 0049).

The projection optimizer builds each lineup as always (fp.optimizer.dk.build_lineups: locks, exposure, stacks, min
unique). Before it is kept, players are swapped, one or two at a time, for as long as that raises the lineup's chance
to cash in simulated games like those of Cash % (fp.dfs.cash), under those same rules. The climb starts from that
lineup and from the best simulated field lineups that obey the rules; the best end wins. It is a search, not a proof:
a better lineup may exist.

A flat prize makes EV = prize x chance to cash - fee, so the best EV is the best chance to cash. In each simulated
game the last paid opponent sets the line; above it cashes, a tie at it counts half (Cash % works out the exact share).
The games are drawn apart from the ones Cash % shows, so a lineup is never judged on the luck it was picked for.
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from fp.dfs import cash

N_SIMS = 10000
STARTS = 4              # field lineups each climb also starts from
TRIES = 400             # two-for-two swaps scored in full per step
SINGLES = 60            # players scored in full per spot
NEAR = 15.0             # DK points: how close to the line a game must be to weigh in the quick ranking of swaps
EPS = 1e-6


def cash_lines(field_scores: np.ndarray, entries: int, paid: int, rng: np.random.Generator) -> np.ndarray:
    """[games]: the score of the last paid opponent, with entries - 1 opponents drawn from the field's lineups as in
    cash.payouts."""
    n_field, n = field_scores.shape
    counts = rng.multinomial(entries - 1, np.full(n_field, 1.0 / n_field), size=n).T
    order = np.argsort(-field_scores, axis=0, kind="stable")
    down_to = np.cumsum(np.take_along_axis(counts, order, axis=0), axis=0)
    last = (down_to >= paid).argmax(axis=0)
    return np.take_along_axis(field_scores, order, axis=0)[last, np.arange(n)]


class Climber:
    """The improve step of build_lineups. draws [pool rows, games] DK points, line [games], games = each pool row's
    game, starts = more lineups to climb from; lineups are lists of pool rows."""

    def __init__(self, draws: np.ndarray, line: np.ndarray, games: Sequence, starts: Sequence[Sequence[int]] = ()):
        self.draws = np.asarray(draws, dtype=np.float32)
        self.line = np.asarray(line, dtype=np.float32)
        self.games = np.unique([str(g) for g in games], return_inverse=True)[1]
        value = {s: self.value(s) for s in {tuple(sorted(s)) for s in starts}}
        self.starts = sorted(value, key=lambda s: (-value[s], s))
        self.ends: Dict[tuple, Tuple[List[int], float]] = {}

    def _cashes(self, over: np.ndarray) -> np.ndarray:
        return (over > 1e-3).mean(-1) + 0.5 * (np.abs(over) <= 1e-3).mean(-1)

    def value(self, lineup: Sequence[int]) -> float:
        """Chance to cash."""
        return float(self._cashes(self.draws[list(lineup)].sum(0) - self.line))

    def __call__(self, chosen: List[int], A, lo, hi, lb, ub, fits: Optional[Callable] = None) -> List[int]:
        """fits(lineup) = the players fill the slots, for a sport whose slot rules are not in A."""
        def legal(lu: Sequence[int]) -> bool:
            lu = list(lu)
            x = A[:, lu].sum(1)
            return bool((x >= lo - EPS).all() and (x <= hi + EPS).all() and (ub[lu] > 0).all()
                        and lb[lu].sum() == lb.sum() and len(set(self.games[lu])) > 1 and (fits is None or fits(lu)))

        starts = [tuple(sorted(chosen))]
        for s in self.starts:
            if len(starts) > STARTS:
                break
            if legal(s):
                starts.append(s)
        best = (list(chosen), self.value(chosen))
        for s in starts:
            if s not in self.ends or not legal(self.ends[s][0]):      # the rules only get tighter: an end stays an end
                self.ends[s] = self._climb(list(s), legal, A, lo, hi, lb, ub)
            if self.ends[s][1] > best[1]:
                best = self.ends[s]
        return best[0]

    def _climb(self, lu: List[int], legal, *rules) -> Tuple[List[int], float]:
        value = self.value(lu)
        while True:
            better = self._swap(lu, value, legal, *rules)
            if better is None:
                return lu, value
            lu, value = better

    def _swap(self, lu, value, legal, A, lo, hi, lb, ub) -> Optional[Tuple[List[int], float]]:
        """The best legal swap of one player, else of two; None when none helps."""
        total, x = self.draws[lu].sum(0), A[:, lu].sum(1)
        inside = lambda y: ((y >= lo[:, None] - EPS) & (y <= hi[:, None] + EPS)).all(0)  # noqa: E731
        # quick ranking: a player's points in the games where this lineup ends near the line
        near = np.exp(-0.5 * ((total - self.line) / NEAR) ** 2)
        worth = self.draws @ (near / len(near))
        free = np.flatnonzero((ub > 0) & (worth > 0))
        free = free[~np.isin(free, lu)]
        out = [i for i in lu if lb[i] <= 0]

        found = []
        for i in out:
            can = free[inside((x - A[:, i])[:, None] + A[:, free])]
            can = can[np.argsort(-worth[can], kind="stable")[:SINGLES]]
            if len(can):
                got = self._cashes(self.draws[can] + (total - self.draws[i] - self.line))
                found += [(float(v), (i,), (int(j),)) for v, j in zip(got, can) if v > value + EPS]
        better = self._first_legal(lu, found, legal)
        if better is not None or len(free) < 2:
            return better

        a, b = np.triu_indices(len(free), 1)
        pair_worth, a, b = worth[free][a] + worth[free][b], free[a], free[b]
        slack = 0.02 * worth[lu].mean()          # the ranking is rough: also try pairs that look a little worse
        tries = []
        for k, i in enumerate(out):
            for j in out[k + 1:]:
                gain = pair_worth - worth[i] - worth[j]
                top = np.flatnonzero(gain > -slack)
                top = top[inside((x - A[:, i] - A[:, j])[:, None] + A[:, a[top]] + A[:, b[top]])]
                tries += [(float(gain[t]), i, j, int(a[t]), int(b[t]))
                          for t in top[np.argsort(-gain[top], kind="stable")[:TRIES]]]
        found = []
        for _, i, j, p, q in sorted(tries, reverse=True)[:TRIES]:
            d = self.draws
            v = float(self._cashes(total - d[i] - d[j] + d[p] + d[q] - self.line))
            if v > value + EPS:
                found.append((v, (i, j), (p, q)))
        return self._first_legal(lu, found, legal)

    @staticmethod
    def _first_legal(lu, found, legal) -> Optional[Tuple[List[int], float]]:
        for v, out, into in sorted(found, reverse=True):
            new = [k for k in lu if k not in out] + list(into)
            if legal(new):
                return new, v
        return None


def climber(sport: str, pool: List[dict], players: List[dict], field_lineups: List[List[int]], contest: dict,
            seed: Sequence[int], n: int = N_SIMS) -> Climber:
    """pool = the optimizer's rows, players = cash.load_players of the same slate and run. A Questionable NBA player
    the optimizer counts in part (play_share, ADR 0046) sits out, for 0 points, in the rest of the games."""
    draws, rng = cash.slate_draws(sport, players, tuple(seed) + (1,), n)        # + (1,): not the games of Cash %
    at = {p["dk_player_id"]: i for i, p in enumerate(players)}
    row = lambda d: at.get(d, len(players))  # noqa: E731 - the last row is all 0
    line = cash_lines(cash.lineup_scores(draws, [[row(d) for d in lu] for lu in field_lineups]),
                      contest["entries"], contest["paid"], rng)
    mine = draws[[row(p["dk_player_id"]) for p in pool]]
    for i, p in enumerate(pool):
        if p.get("play_share") is not None:
            mine[i] *= rng.random(n) < p["play_share"]
    in_pool = {p["dk_player_id"]: i for i, p in enumerate(pool)}
    starts = [[in_pool[d] for d in lu] for lu in field_lineups if all(d in in_pool for d in lu)]
    return Climber(mine, line, [p["game_id"] for p in pool], starts)


def prepare(con, sport: str, gid: int, run_id: int, pool: List[dict], contest: dict,
            now: Optional[datetime] = None) -> Tuple[Climber, dict]:
    """(the improve step for this slate, run and contest, {contest, field}). ValueError with a plain reason when EV
    cannot be worked out, the same ones as Cash %."""
    contest, players, field_lineups, source = cash.ready(con, sport, gid, run_id, contest, now)
    return (climber(sport, pool, players, field_lineups, contest, (gid, run_id)),
            {"contest": contest, "field": dict(source, lineups=len(field_lineups))})
