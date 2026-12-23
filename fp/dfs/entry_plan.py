"""Entry plan (ADR 0033): how many times to play each built lineup in a double-up or 50/50.

It works on the simulated nights behind Cash % (fp.dfs.cash): won[lineup, night] = the share of a prize that lineup
wins that night, so lineups that win and miss together are counted from the real lineups. For counts c:
profit of a night = prize x sum(c x won) - fee x entries. Ways to decide:

- single: the lineup with the highest expected profit, once; nothing when it does not beat break-even.
- bankroll: up to max_entries, whatever makes expected profit - variance / (2 x stake x bankroll) highest (long-run
  growth, the Kelly approach). stake = a quarter, half (default) or all of the bankroll. Never costs more than the
  bankroll.
- choice: all max_entries, the smallest swing (standard deviation of profit) that gives up no more expected profit
  than the slider allows. give_up 0 = the most profitable plan, 1 = the smallest swing there is, but never
  expected to earn less than an even split (a lineup that nearly always misses swings little too).

It only chooses among built lineups. Your own entries do not compete with each other in the simulated nights.
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple

import numpy as np

WAYS = ("single", "bankroll", "choice")
STAKES = {"cautious": 0.25, "balanced": 0.5, "aggressive": 1.0}
MAX_ENTRIES = 500
EPS = 1e-9
PAIRS = 1500                 # single moves tried in pairs, the best ones first (keeps 150 lineups quick)


def moments(won: np.ndarray, fee: float, prize: float) -> Tuple[np.ndarray, np.ndarray]:
    """(expected profit per entry of each lineup, covariance of those profits between lineups)."""
    mean = won.mean(axis=1)
    dev = won - mean[:, None]
    return prize * mean - fee, prize ** 2 * (dev @ dev.T) / won.shape[1]


def growth_value(counts: np.ndarray, profit: np.ndarray, cov: np.ndarray, bankroll: float) -> float:
    return float(profit @ counts - counts @ cov @ counts / (2.0 * bankroll))


def _climb(gain: np.ndarray, risk: np.ndarray, total: int, start: np.ndarray, exact: bool,
           floor: Optional[Tuple[np.ndarray, float]] = None) -> np.ndarray:
    """Raise gain.c - c.risk.c one entry at a time (add, drop, or move one between lineups) until no step helps.
    exact: always `total` entries, so only moves once there. floor = (profit, least): moves keep profit.c >= least."""
    c = start.astype(int).copy()
    diag, eps = np.diag(risk), EPS * (1.0 + float(np.abs(gain).max()) + float(np.abs(risk).max()))
    rc = risk @ c
    pair = 2 * risk - diag[:, None] - diag[None, :]
    if floor is not None:
        step = floor[0][None, :] - floor[0][:, None]                      # profit change of moving one from i to j
    while True:
        up, down = gain - 2 * rc - diag, -gain + 2 * rc - diag            # change from one more / one fewer
        i = int(np.argmax(up))
        if c.sum() < total and (exact or up[i] > eps):
            c[i] += 1
            rc = rc + risk[i]
            continue
        used = np.flatnonzero(c)
        if not len(used):
            return c
        move = (gain[None, :] - 2 * rc[None, :]) - (gain[used] - 2 * rc[used])[:, None] + pair[used]
        if floor is not None:
            move = np.where(floor[0] @ c + step[used] >= floor[1] - EPS, move, -np.inf)
        a, j = np.unravel_index(int(np.argmax(move)), move.shape)
        d = int(used[np.argmax(down[used])])
        if not exact and down[d] > eps and down[d] >= move[a, j]:
            c[d] -= 1
            rc = rc - risk[d]
        elif move[a, j] > eps:
            c[used[a]] -= 1
            c[j] += 1
            rc = rc - risk[used[a]] + risk[j]
        else:
            return c


def _climb_two(profit: np.ndarray, cov: np.ndarray, c: np.ndarray, least: float) -> np.ndarray:
    """The smallest swing reachable by moving one or two entries at a time while profit.c >= least. Two at once finds
    trades one move cannot: one that costs too much profit with one that wins it back."""
    zero = np.zeros(len(profit))
    for _ in range(10):
        c = _climb(zero, cov, int(c.sum()), c, exact=True, floor=(profit, least))
        rc, diag = cov @ c, np.diag(cov)
        a, j = [x.ravel() for x in np.meshgrid(np.flatnonzero(c), np.arange(len(c)), indexing="ij")]
        g = 2 * (rc[j] - rc[a]) + diag[a] + diag[j] - 2 * cov[a, j]           # variance change of each single move
        keep = np.argsort(g, kind="stable")[:PAIRS]
        a, j, g = a[keep], j[keep], g[keep]
        slack, dp = float(profit @ c) - least + EPS, profit[j] - profit[a]
        change, pick = -EPS * (1.0 + float(np.abs(cov).max())), None
        for k in range(len(g)):
            both = g[k] + g + 2 * (cov[j[k], j] - cov[j[k], a] - cov[a[k], j] + cov[a[k], a])
            both = np.where((slack + dp[k] + dp >= 0) & ((a != a[k]) | (c[a[k]] > 1)), both, np.inf)
            m = int(np.argmin(both))
            if both[m] < change:
                change, pick = float(both[m]), (k, m)
        if pick is None:
            return c
        for m in pick:
            c[a[m]] -= 1
            c[j[m]] += 1
    return c


def best_for_bankroll(profit: np.ndarray, cov: np.ndarray, max_entries: int, bankroll: float) -> np.ndarray:
    """Counts with the highest growth value, at most max_entries in all. bankroll = after the stake setting."""
    # From nothing, and from an even split: two lineups that only pay together are not found one entry at a time.
    starts = (np.zeros(len(profit), dtype=int), even_split(profit, max_entries))
    plans = [_climb(profit, cov / (2.0 * bankroll), max_entries, s, exact=False) for s in starts]
    return max(plans, key=lambda c: growth_value(c, profit, cov, bankroll))


def smallest_swing(profit: np.ndarray, cov: np.ndarray, entries: int, give_up: float) -> Tuple[np.ndarray, float]:
    """(counts, limit in $): the smallest swing with exactly `entries` entries that gives up at most `limit` of the
    best lineup's expected profit; limit = give_up x what the smallest swing of all gives up, or what an even split
    gives up when that is less."""
    best = np.zeros(len(profit), dtype=int)
    best[int(np.argmax(profit))] = entries
    calm = _climb(np.zeros(len(profit)), cov, entries, np.zeros(len(profit), dtype=int), exact=True)
    even = even_split(profit, entries)
    most = max(0.0, min(float(profit @ (best - calm)), float(profit @ (best - even))))
    limit = give_up * most
    if give_up >= 1 and profit @ (best - calm) <= most + EPS:
        return calm, limit
    least = float(profit @ best) - limit
    var = lambda c: float(c @ cov @ c)  # noqa: E731
    tries = [best] + ([even] if profit @ even >= least - EPS else [])
    # Weigh profit against variance: the heavier profit counts, the closer to the best lineup. Halve in on the limit.
    lo, hi, c = 0.0, 1.0, calm
    while hi < 1e9:
        c = _climb(hi * profit, cov, entries, c, exact=True)
        if profit @ c >= least - EPS:
            break
        lo, hi = hi, hi * 8
    for _ in range(24):
        mid = (lo + hi) / 2
        c = _climb(mid * profit, cov, entries, c, exact=True)
        if profit @ c >= least - EPS:
            hi = mid
            tries.append(c)
        else:
            lo = mid
    flat = np.zeros(len(profit))
    done = {tuple(c): c for c in (_climb(flat, cov, entries, t, exact=True, floor=(profit, least)) for t in tries)}
    return min((_climb_two(profit, cov, c, least) for c in sorted(done.values(), key=var)[:4]), key=var), limit


def even_split(profit: np.ndarray, entries: int) -> np.ndarray:
    """The entries spread over all the lineups; what does not divide goes to the most profitable ones."""
    c = np.full(len(profit), entries // len(profit))
    c[np.argsort(-profit, kind="stable")[:entries % len(profit)]] += 1
    return c


def row(counts: np.ndarray, won: np.ndarray, fee: float, prize: float) -> dict:
    """One line of the comparison table, counted over the simulated nights. swing = standard deviation of profit;
    lose = share of nights that end below $0; all_miss = share of nights without any prize."""
    n = int(counts.sum())
    prizes = counts @ won
    profit = prize * prizes - fee * n
    return {"counts": [int(x) for x in counts], "entries": n, "cost": float(fee * n), "profit": float(profit.mean()),
            "swing": float(profit.std()), "lose": float((profit < -1e-6).mean()),
            "all_miss": float((prizes < EPS).mean()) if n else 0.0}


def check(way: str, max_entries: Optional[int], bankroll: Optional[float], stake: str, give_up: float) -> None:
    if way not in WAYS:
        raise ValueError("Pick single entry, my bankroll or my own choice.")
    if way != "single" and not 1 <= (max_entries or 0) <= MAX_ENTRIES:
        raise ValueError("The most entries must be between 1 and %d." % MAX_ENTRIES)
    if way == "bankroll" and not (bankroll or 0) > 0:
        raise ValueError("Enter your bankroll.")
    if stake not in STAKES:
        raise ValueError("The stake must be cautious, balanced or aggressive.")
    if not 0 <= give_up <= 1:
        raise ValueError("The slider goes from 0 to 1.")


def plan(won: np.ndarray, fee: float, prize: float, way: str, max_entries: Optional[int] = None,
         bankroll: Optional[float] = None, stake: str = "balanced", give_up: float = 0.0,
         usable: Optional[Sequence[bool]] = None) -> dict:
    """{way, counts, skip, limit, plan, best, even}: plan / best (the best lineup only) / even (an even split) are
    table rows with the same number of entries; when the plan is no entries, best and even show the entries skipped.
    skip = why there is no entry: 'break_even' (no lineup beats it) or 'bankroll' (too small for one entry), or None.
    limit = expected profit the slider allows giving up ($, choice only). usable = False for a lineup the plan may not
    enter (it has a player who scores 0 in the simulated nights: OUT, or without simulated numbers. It nearly always
    misses, so it would look like a way to shrink the swings)."""
    check(way, max_entries, bankroll, stake, give_up)
    ok = np.flatnonzero(np.ones(len(won), dtype=bool) if usable is None else np.asarray(usable, dtype=bool))
    if not len(ok):
        raise ValueError("Every lineup has a player who is OUT or has no simulated numbers. Build new lineups.")
    profit, cov = moments(won, fee, prize)
    p, v = profit[ok], cov[np.ix_(ok, ok)]
    limit = None
    if way == "single":
        max_entries, part = 1, np.zeros(len(ok), dtype=int)
        part[int(np.argmax(p))] = int(p.max() > EPS)
    elif way == "bankroll":
        part = best_for_bankroll(p, v, min(int(max_entries), int(bankroll / fee + EPS)), bankroll * STAKES[stake])
    else:
        part, limit = smallest_swing(p, v, int(max_entries), give_up)

    def full(c: np.ndarray) -> np.ndarray:
        out = np.zeros(len(won), dtype=int)
        out[ok] = c
        return out

    counts = full(part)
    n = int(counts.sum()) or int(max_entries)
    best = np.zeros(len(ok), dtype=int)
    best[int(np.argmax(p))] = n
    skip = None if counts.sum() else "bankroll" if p.max() > EPS else "break_even"
    return {"way": way, "counts": [int(x) for x in counts], "skip": skip, "limit": limit, "plan": row(counts, won, fee, prize),
            "best": row(full(best), won, fee, prize), "even": row(full(even_split(p, n)), won, fee, prize)}
