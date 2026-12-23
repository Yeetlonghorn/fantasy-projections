"""Field simulation (GLOSSARY): many lineups built the way the field builds them; the share of lineups
holding a player is his projected ownership (ADR 0011, 0030; settings per contest type: ADR 0035). Pure functions, no database.

Every simulated lineup is one entrant: he believes our projection where betting markets back it and less of it where
they don't, adds his own noise, and builds the best legal lineup he can. His noise is drawn from (slate, entrant number), so a
later update changes a lineup only because the projections changed, never because of new luck.

After lock (late swap): players whose games have started stay in their slots; only open slots can change.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from fp.optimizer import dk, nba
from fp.solver import linprog

CAP = dk.CAP     # the same $50,000 for both sports
SLOTS = {"nfl": tuple(dk.SLOTS), "nba": tuple(nba.SLOTS)}
_NFL_SLOTS = {"QB": ("QB",), "RB": ("RB", "FLEX"), "WR": ("WR", "FLEX"), "TE": ("TE", "FLEX"), "DST": ("DST",)}

# noise: size of each entrant's own opinion, in multiples of the player's projected standard deviation. Some
#   entrants are sharp and some casual: each one's size is this x his own draw (exponential, mean 1).
# fill_trust: how much of the part of a projection that no betting market backs (our minutes and stat fill) the field
#   believes; 1 = all of it. The field does not see our fill, and it rarely follows it on cheap players.
# swap_share: share of entrants who re-optimize their open slots after lock even with nobody ruled out.
DEFAULTS = {"noise": 0.3, "fill_trust": 1.0, "swap_share": 0.25}


def slots_for(sport: str, p: dict) -> frozenset:
    """The lineup slots a pool player may fill."""
    if sport == "nfl":
        return frozenset(_NFL_SLOTS.get(p["position"], ()))
    have = set((p.get("roster_positions") or "").split("/"))
    return frozenset(s for s in SLOTS["nba"] if s in have)


def _prune(score: np.ndarray, sal: np.ndarray, elig: List[frozenset], ok: np.ndarray, n_open: int,
           limit: Dict[frozenset, int]) -> np.ndarray:
    """Players who can be in a best lineup: one is dropped when enough others are at least as good, no dearer and
    at least as flexible that one of them is always free to take his place."""
    ids = np.flatnonzero(ok)
    ids = ids[np.lexsort((sal[ids], -score[ids]))]     # best first; ties: cheaper first
    cheaper = sal[ids][None, :] <= sal[ids][:, None]   # [i, j]: j no dearer than i
    earlier = np.tri(len(ids), k=-1, dtype=bool)       # j ranked before i
    cls = sorted({elig[i] for i in ids}, key=sorted)
    code = np.array([cls.index(elig[i]) for i in ids])
    covers = np.array([[b >= a for b in cls] for a in cls])
    dom = (cheaper & earlier & covers[code][:, code]).sum(1)
    lim = np.array([min(n_open, limit.get(c, n_open)) for c in cls])
    return ids[dom < lim[code]]


_NFL_LIMIT = {frozenset(_NFL_SLOTS["QB"]): 1, frozenset(_NFL_SLOTS["DST"]): 1, frozenset(_NFL_SLOTS["RB"]): 3,
              frozenset(_NFL_SLOTS["WR"]): 4, frozenset(_NFL_SLOTS["TE"]): 2}


def best_lineup(sport: str, score: np.ndarray, sal: np.ndarray, elig: List[frozenset], games: Sequence,
                ok: np.ndarray, open_slots: Sequence[str], cap: float, kept_games: Set) -> Optional[List[int]]:
    """Indexes of the players filling open_slots with the highest total score within cap; None = impossible.
    ok = players who may be picked. kept_games = games of the players already in the lineup (DraftKings needs
    players from at least two games)."""
    need: Dict[str, int] = {}
    for s in open_slots:
        need[s] = need.get(s, 0) + 1
    ok = ok & np.array([not e.isdisjoint(need) for e in elig])
    if not ok.any() or cap < 0:
        return None
    limit = _NFL_LIMIT if sport == "nfl" else {}
    got = _solve(score, sal, elig, _prune(score, sal, elig, ok, len(open_slots), limit), need, cap)
    if got is None or len(kept_games | {games[i] for i in got}) > 1:
        return got
    # All from one game: he must swap one of them for a player of another game. Try each of those in turn.
    only = games[got[0]]
    best = None
    for i in np.flatnonzero(ok & np.array([g != only for g in games])):
        for s in elig[i] & set(need):
            rest = {k: v - (k == s) for k, v in need.items() if v - (k == s)}
            who = ok.copy()
            who[i] = False
            more = _solve(score, sal, elig, _prune(score, sal, elig, who, len(open_slots), {}), rest, cap - sal[i])
            if more is not None and (best is None or score[more].sum() + score[i] > best[0]):
                best = (score[more].sum() + score[i], more + [int(i)])
    return best[1] if best else None


CORE = 32   # players the exact step starts with


def _solve(score, sal, elig, ids, need: Dict[str, int], cap: float) -> Optional[List[int]]:
    """The exact best lineup. First a quick relaxed problem (players may be split into fractions): each unused
    player's price there bounds how good any lineup with him can be. Then an exact table over the most useful players,
    widened until nobody left out could be in a better lineup."""
    if not need:
        return []
    n = len(ids)
    if n < sum(need.values()):
        return None
    if n <= CORE:
        return _table(score, sal, elig, ids, need, cap)
    relaxed = _relaxed(score, sal, elig, ids, need, cap)
    if relaxed is None:
        return None
    top, cost = relaxed
    order = np.argsort(cost, kind="stable")
    k = CORE
    while True:
        got = _table(score, sal, elig, ids[order[:k]], need, cap)
        if k >= n:
            return got
        useful = n if got is None else int((top - cost[order] > score[got].sum() + 1e-6).sum())
        if useful <= k:
            return got
        k = min(n, useful if got is not None else 2 * k)


def _relaxed(score, sal, elig, ids, need, cap) -> Optional[Tuple[float, np.ndarray]]:
    """(best total when players can be split, what each player costs that total by being used)."""
    n = len(ids)
    classes: Dict[frozenset, List[int]] = defaultdict(list)
    for k, i in enumerate(ids):
        classes[elig[i]].append(k)
    pairs = [(c, s) for c in range(len(classes)) for s in need if s in list(classes)[c]]
    names = list(need)
    eq = np.zeros((len(classes) + len(need), n + len(pairs)))   # class members used = slots they fill; slots full
    for c, members in enumerate(classes.values()):
        eq[c, members] = 1.0
    for j, (c, s) in enumerate(pairs):
        eq[c, n + j] = -1.0
        eq[len(classes) + names.index(s), n + j] = 1.0
    room = np.zeros((1, n + len(pairs)))
    room[0, :n] = sal[ids] / 100.0
    obj = np.zeros(n + len(pairs))
    obj[:n] = -score[ids]
    ub = np.full(n + len(pairs), float(n))
    ub[:n] = 1.0
    lp = linprog(obj, A_ub=room, b_ub=[cap / 100.0], A_eq=eq, b_eq=[0.0] * len(classes) + [float(v) for v in need.values()],
                 bounds=np.column_stack([np.zeros(len(ub)), ub]), method="highs")
    if lp.x is None or lp.status != 0:
        return None
    return -lp.fun, np.where(lp.x[:n] > 1e-9, 0.0, np.maximum(lp.lower.marginals[:n], 0.0))


def _table(score, sal, elig, ids, need: Dict[str, int], cap: float) -> Optional[List[int]]:
    """Exact: best[slots filled so far][salary spent] over the players in turn (salaries come in $100 steps)."""
    names = list(need)
    dims = [need[s] + 1 for s in names]
    width = int(cap // 100) + 1
    states = int(np.prod(dims))
    best = np.full((states, width), -np.inf, dtype=np.float32)
    best[0, 0] = 0.0
    took = np.full((len(ids), states, width), -1, dtype=np.int8)
    step = [int(np.prod(dims[k + 1:])) for k in range(len(dims))]
    for p, i in enumerate(ids):
        w = int(np.ceil(sal[i] / 100.0))
        if w >= width:
            continue
        old = best.copy()
        for k, s in enumerate(names):
            if s not in elig[i]:
                continue
            shape = (-1, dims[k], step[k], width)
            cand = old.reshape(shape)[:, :-1, :, :width - w] + np.float32(score[i])
            dst = best.reshape(shape)[:, 1:, :, w:]
            better = cand > dst
            np.copyto(dst, cand, where=better)
            took[p].reshape(shape)[:, 1:, :, w:][better] = k
    if not np.isfinite(best[-1].max()):
        return None
    st, w, out = states - 1, int(best[-1].argmax()), []
    for p in range(len(ids) - 1, -1, -1):
        k = int(took[p, st, w])
        if k >= 0:
            out.append(int(ids[p]))
            st -= step[k]
            w -= int(np.ceil(sal[ids[p]] / 100.0))
    return out


def seat(players: List[int], elig: List[frozenset], start: Sequence[str], open_slots: Sequence[str]) -> List[int]:
    """Order players into open_slots (players[k] fills open_slots[k]): flexible slots get the latest starts, as an
    entrant who may late-swap would do it."""
    flex = {"UTIL": 0, "G": 1, "F": 1, "FLEX": 0}
    left = list(players)
    out: List[Optional[int]] = [None] * len(open_slots)
    order = sorted(range(len(open_slots)), key=lambda k: (flex.get(open_slots[k], 9), k))

    def fill(pos: int) -> bool:
        if pos == len(order):
            return True
        k = order[pos]
        for i in sorted(left, key=lambda i: (start[i], i), reverse=True):
            if open_slots[k] in elig[i]:
                left.remove(i)
                out[k] = i
                if fill(pos + 1):
                    return True
                left.append(i)
        out[k] = None
        return False

    if not fill(0):
        raise ValueError("these players fit no legal lineup")
    return out  # type: ignore[return-value]


def _entrant(seed: int, k: int, n: int) -> Tuple[float, float, np.ndarray]:
    """(swap draw 0..1, sharpness draw with mean 1, one opinion per player) of entrant k on this slate."""
    rng = np.random.default_rng([abs(int(seed)), k])
    return float(rng.random()), float(rng.exponential()), rng.standard_normal(n)


def simulate(sport: str, players: List[dict], settings: Optional[dict] = None, n: int = 500, seed: int = 0,
             lineups: Optional[List[List[int]]] = None, started: Optional[Set[int]] = None) -> List[List[int]]:
    """n lineups as lists of dk_player_id in SLOTS[sport] order.

    players = every salary row of the slate: {dk_player_id, position, roster_positions, salary, game_id, start,
    proj, sd, market_share, out}. proj None or <= 0, or out, = nobody picks him.
    lineups = the ones from the previous update; started = dk ids whose game has started. Given both, each lineup
    keeps its started players in their slots; it is re-optimized only when an unstarted player of it is now out, or
    when its entrant is one of the swap_share who swap anyway. Without started players everything is rebuilt."""
    st = dict(DEFAULTS, **(settings or {}))
    started = started or set()
    players = sorted(players, key=lambda p: p["dk_player_id"])
    idx = {p["dk_player_id"]: i for i, p in enumerate(players)}
    proj = np.array([0.0 if p.get("out") else float(p.get("proj") or 0.0) for p in players])
    market = np.array([float(p["market_share"]) if p.get("market_share") is not None else 0.0 for p in players])
    sd = np.array([float(p["sd"]) if p.get("sd") is not None else float(p.get("proj") or 0.0) for p in players])
    base = proj * (1 - (1 - st["fill_trust"]) * (1 - np.clip(market, 0, 1)))
    sal = np.array([float(p["salary"]) for p in players])
    elig = [slots_for(sport, p) for p in players]
    games = [p.get("game_id") for p in players]
    start = [p.get("start") or "" for p in players]
    playable = (proj > 0) & np.array([bool(e) for e in elig])
    can = playable & np.array([p["dk_player_id"] not in started for p in players])
    slots = SLOTS[sport]
    before = lineups if started and lineups is not None else []
    late = bool(before)
    out: List[List[int]] = []
    for k in range(len(before) if late else n):
        u, sharp, z = _entrant(seed, k, len(players))
        score = np.clip(base + st["noise"] * sharp * sd * z, 0, None)
        kept: Dict[int, int] = {}
        if late:
            old = before[k]
            kept = {s: d for s, d in enumerate(old) if d in started}
            ruled_out = any(d not in started and (d not in idx or not playable[idx[d]]) for d in old)
            if len(kept) == len(slots) or not (ruled_out or u < st["swap_share"]):
                out.append(list(old))
                continue
        open_ix = [s for s in range(len(slots)) if s not in kept]
        open_slots = [slots[s] for s in open_ix]
        have = [idx[d] for d in kept.values() if d in idx]
        got = best_lineup(sport, score, sal, elig, games, can, open_slots, CAP - sal[have].sum(),
                          {games[i] for i in have})
        if got is None:
            if late:
                out.append(list(old))   # nothing legal fits: he is stuck with what he has
            continue
        lu = [kept.get(s) for s in range(len(slots))]
        for s, i in zip(open_ix, seat(got, elig, start, open_slots)):
            lu[s] = players[i]["dk_player_id"]
        out.append(lu)  # type: ignore[arg-type]
    return out


def ownership(lineups: List[List[int]]) -> Dict[int, float]:
    """{dk_player_id: percent of lineups holding him}."""
    n: Dict[int, int] = defaultdict(int)
    for lu in lineups:
        for d in lu:
            n[d] += 1
    return {d: 100.0 * c / len(lineups) for d, c in n.items()} if lineups else {}


# --- the comparison: a simple baseline from salaries and projections alone
# DraftKings NFL: the FLEX spot split evenly over RB, WR and TE.
_NFL_TOTALS = {"QB": 100.0, "RB": 200 + 100 / 3, "WR": 300 + 100 / 3, "TE": 100 + 100 / 3, "DST": 100.0}


def baseline(sport: str, players: List[dict], steepness: float, kept: Optional[Dict[int, float]] = None) -> Dict[int, float]:
    """Projected points above what the slate's players at that salary usually project for (a straight line), turned
    into ownership: every extra point multiplies it by e^steepness, nobody passes 100%, and the totals are full
    lineups (NBA 8 x 100%; NFL per position). kept = the numbers of players whose game has started: they stay, and
    the others share what is left."""
    kept = kept or {}
    position = {p["dk_player_id"]: p["position"] for p in players}
    pool = [p for p in players if (p.get("proj") or 0) > 0 and not p.get("out")]
    if len(pool) < 3:
        return dict(kept)
    sal = np.array([p["salary"] / 1000.0 for p in pool])
    pr = np.array([float(p["proj"]) for p in pool])
    out: Dict[int, float] = dict(kept)
    groups = {"all": 800.0} if sport == "nba" else _NFL_TOTALS
    for g, total in groups.items():
        m = np.array([sport == "nba" or p["position"] == g for p in pool])
        if not m.any():
            continue
        x, y = sal[m], pr[m]
        fit = np.polyval(np.polyfit(x, y, 1), x) if len(set(x)) > 1 else np.full(len(x), y.mean())
        above = y - fit
        group = [p for p, k in zip(pool, m) if k]
        is_open = np.array([p["dk_player_id"] not in kept for p in group])
        if not is_open.any():
            continue
        used = sum(o for d, o in kept.items() if sport == "nba" or position.get(d) == g)
        w = np.exp(steepness * (above[is_open] - above[is_open].max()))
        for p, o in zip([p for p, k in zip(group, is_open) if k], _share_out(w, max(0.0, total - used))):
            out[p["dk_player_id"]] = float(o)
    return out


def _share_out(w: np.ndarray, total: float) -> np.ndarray:
    """Shares proportional to w adding up to total, none over 100."""
    own = np.zeros(len(w))
    free = np.ones(len(w), bool)
    total = min(total, 100.0 * len(w))
    while free.any() and total > 1e-9:
        t = w[free] / w[free].sum() * total
        if (t <= 100).all():
            own[free] = t
            break
        ix = np.flatnonzero(free)[t > 100]
        own[ix] = 100.0
        free[ix] = False
        total -= 100.0 * len(ix)
    return own
