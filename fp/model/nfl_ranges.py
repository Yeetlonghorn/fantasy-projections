"""NFL player ranges (ADR 0029): how far a player's volume and yards spread around what is expected of him.

Fitted by fp.model.nfl_ranges_fit on 2015-2025 box scores and kept in fp/model/nfl_ranges.json. Three groups, each a
count and yards built from it, the way fp.model.simulate draws them:

  group    count (thinned to)      yards
  pass     pass_att (pass_cmp)     per completion
  rush     rush_att                per carry
  rec      targets (rec)           per catch

  volume:  variance = factor x (phi x mean + tau x mean^2) (fp.model.ranges). Completions and catches are a share of
           attempts and targets, so they inherit the same extra spread.
  yards:   given n completions / carries / catches, gamma with mean n x yards per touch and shape n x shape / factor.
  factor:  the player's own past misses blended with his position and everyone (fp.model.ranges.blend_factor), from
           his games before the week only: this season and last.

A part missing from the file did not beat its old range on the seasons left out; it keeps the old one. Yards per
completion is such a part: passing yards still move a little, because they are built from completions, whose range
did change (that mix ties the old simulation on seasons left out and beats the old price solver).
The price solver (`resolve_market`) and the simulation use the same ranges. Touchdowns, interceptions, kickers,
IDP and DST are unchanged.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from scipy import special

from fp.model import props, ranges
from fp.model.simulate import FIXED_SHAPE as OLD_SHAPE, FIXED_SIZE as OLD_SIZE    # the ranges before ADR 0029

PARAMS_PATH = Path(__file__).with_name("nfl_ranges.json")
# group -> (count the simulation draws, thinned count or None, yards)
GROUPS = {"pass": ("pass_att", "pass_cmp", "pass_yds"), "rush": ("rush_att", None, "rush_yds"),
          "rec": ("targets", "rec", "rec_yds")}
VOLUME_STAT = {"pass": "pass_att", "rush": "rush_att", "rec": "rec"}    # the count each group's volume is fitted on
TOUCH_STAT = {"pass": "pass_cmp", "rush": "rush_att", "rec": "rec"}     # the count yards are built from
WALK_DECAY = 0.92           # per game: the running average a game's miss is measured against
WALK_SEASON_DECAY = 0.6
MIN_GAMES = 3.0             # weighted games behind that average
MIN_EXPECTED = {"pass": 22.0, "rush": 3.0, "rec": 1.5}    # expected count for a game's volume miss to count
YARDS_PRIOR = {"pass": 60.0, "rush": 60.0, "rec": 25.0}   # touches at the position's average in yards per touch
MAX_TOUCHES = 80
COMPLETION_RATE = 0.65       # attempts behind a completions price when he has no attempts price

_params: Optional[Dict[str, Any]] = None


def params() -> Dict[str, Any]:
    """The fitted file, {} when there is none (every stat keeps its old range)."""
    global _params
    if _params is None:
        _params = json.loads(PARAMS_PATH.read_text(encoding="utf-8")) if PARAMS_PATH.exists() else {}
    return _params


class Walk:
    """Player-games oldest first, each with what was expected before it: the running average of his counts and his
    yards per touch (pulled toward his position's)."""

    def __init__(self, player, season, position, stats: Dict[str, Any], per_touch: Dict[str, Dict[str, float]]):
        self.player, self.season = np.asarray(player, dtype=int), np.asarray(season, dtype=int)
        self.position = np.asarray(position, dtype=object)
        self.stats = {k: np.asarray(v, dtype=float) for k, v in stats.items()}
        keys = sorted(self.stats)
        x = np.stack([self.stats[k] for k in keys], axis=1) if len(self.player) else np.zeros((0, len(keys)))
        n_p = int(self.player.max()) + 1 if len(self.player) else 0
        s, w, last = np.zeros((n_p, len(keys))), np.zeros(n_p), np.zeros(n_p, dtype=int)
        total, self.weight = np.zeros_like(x), np.zeros(len(x))
        for g in ranges.by_game_number(self.player):
            p = self.player[g]
            d = WALK_SEASON_DECAY ** np.where(last[p] > 0, self.season[g] - last[p], 0)
            s[p] *= d[:, None]
            w[p] *= d
            total[g], self.weight[g] = s[p], w[p]
            s[p] = s[p] * WALK_DECAY + x[g]
            w[p] = w[p] * WALK_DECAY + 1.0
            last[p] = self.season[g]
        self.total = {k: total[:, i] for i, k in enumerate(keys)}
        self.expected = {k: total[:, i] / np.maximum(self.weight, 1e-9) for i, k in enumerate(keys)}
        self.per_touch = {}
        for grp, (_c, _t, yards) in GROUPS.items():
            touch = TOUCH_STAT[grp]
            prior = np.array([per_touch[grp].get(p, per_touch[grp]["all"]) for p in self.position], dtype=float)
            k = YARDS_PRIOR[grp]
            self.per_touch[grp] = np.maximum(self.total[yards] + k * prior, 1e-6) / (self.total[touch] + k)

    def volume_misses(self, grp: str, phi: float, tau: float):
        mu = self.expected[VOLUME_STAT[grp]]
        ok = (self.weight > MIN_GAMES) & (mu >= MIN_EXPECTED[grp])
        z = (self.stats[VOLUME_STAT[grp]] - mu) ** 2 / np.maximum(phi * mu + tau * mu * mu, 1e-9)
        return np.where(ok, z, 0.0), ok

    def yards_misses(self, grp: str, shape: float):
        n = self.stats[TOUCH_STAT[grp]]
        e = self.per_touch[grp]
        ok = (self.weight > MIN_GAMES) & (n >= 1) & (self.expected[VOLUME_STAT[grp]] >= MIN_EXPECTED[grp])
        z = (self.stats[GROUPS[grp][2]] - n * e) ** 2 / np.maximum(n * e * e / shape, 1e-9)
        return np.where(ok, z, 0.0), ok


class NflRanges:
    """Factors and yards per touch of every player for one week, from player_week_stats before it. Kept between runs
    (fp.model.reuse): built once, never changed after."""

    def __init__(self, con, season: int, week: int, gsis_map: Dict[str, str], cfg: Optional[Dict[str, Any]] = None):
        self.cfg = params() if cfg is None else cfg
        self._f: Dict[str, Dict[str, Dict[str, float]]] = {}
        self._per_touch: Dict[str, Dict[str, float]] = {g: {} for g in GROUPS}
        self._position: Dict[str, Optional[str]] = {}
        if not self.cfg:
            return
        cols = sorted({s for g in GROUPS.values() for s in g if s})
        rows = con.execute(
            "SELECT player_id, gsis_id, position, season, " + ", ".join("COALESCE(%s, 0)" % c for c in cols) +
            " FROM player_week_stats WHERE ((season=? AND week<?) OR season=?) AND position IN "
            "('QB','RB','FB','HB','WR','TE') ORDER BY season, week", (season, week, season - 1)).fetchall()
        keep = [(r[0] or gsis_map.get(r[1]), r) for r in rows]
        keep = [(p, r) for p, r in keep if p]
        ids = sorted({p for p, _r in keep})
        ix = {p: i for i, p in enumerate(ids)}
        for p, r in keep:
            self._position[p] = "RB" if r[2] in ("FB", "HB") else r[2]
        walk = Walk([ix[p] for p, _r in keep], [r[3] for _p, r in keep],
                    [self._position[p] for p, _r in keep],
                    {c: [r[4 + i] for _p, r in keep] for i, c in enumerate(cols)}, self.cfg["per_touch"])
        pos = [self._position[p] for p in ids]
        for grp in GROUPS:
            for kind in ("volume", "yards"):
                part = self.cfg[kind].get(grp)
                if part is None:
                    continue
                z, ok = (walk.volume_misses(grp, part["phi"], part["tau"]) if kind == "volume"
                         else walk.yards_misses(grp, part["shape"]))
                f = ranges.player_factors(walk.player, walk.season, z, ok, part, pos, season)
                self._f.setdefault(kind, {})[grp] = dict(zip(ids, (float(x) for x in f)))
        # yards per touch for the price solver: this season and last, pulled toward his position's
        sums: Dict[str, Dict[str, List[float]]] = {g: defaultdict(lambda: [0.0, 0.0]) for g in GROUPS}
        for p, r in keep:
            for grp, (_c, _t, yards) in GROUPS.items():
                acc = sums[grp][p]
                acc[0] += r[4 + cols.index(yards)]
                acc[1] += r[4 + cols.index(TOUCH_STAT[grp])]
        for grp in GROUPS:
            for p, (y, n) in sums[grp].items():
                prior = self._prior(grp, self._position[p])
                self._per_touch[grp][p] = max(y + YARDS_PRIOR[grp] * prior, 1e-6) / (n + YARDS_PRIOR[grp])

    def _prior(self, grp: str, position: Optional[str]) -> float:
        t = self.cfg["per_touch"][grp]
        return float(t.get(position, t["all"]))

    def _factor(self, kind: str, grp: str, pid: str, position: Optional[str]) -> float:
        got = self._f.get(kind, {}).get(grp, {}).get(pid)
        return float((self.cfg[kind][grp].get("position") or {}).get(position, 1.0)) if got is None else got

    def for_player(self, pid: str, position: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """{group: {"volume": (factor, phi, tau) or None, "shape": x or None}}, what fp.model.simulate and the solver draw with."""
        position = self._position.get(pid, position)
        out: Dict[str, Dict[str, Any]] = {}
        for grp in GROUPS if self.cfg else ():
            v, y = self.cfg["volume"].get(grp), self.cfg["yards"].get(grp)
            out[grp] = {
                "volume": None if v is None else (self._factor("volume", grp, pid, position), v["phi"], v["tau"]),
                "shape": None if y is None else y["shape"] / self._factor("yards", grp, pid, position)}
        return out

    def yards_per_touch(self, grp: str, pid: str, position: Optional[str]) -> float:
        return self._per_touch[grp].get(pid) or self._prior(grp, self._position.get(pid, position))


solved_prices = ranges.SolvedPrices(props.SOLVED_PRICES_KEPT)      # shared by every run of this process


def resolve_market(market: Dict[tuple, dict], player_ranges: NflRanges, positions: Dict[str, Optional[str]]) -> Dict[tuple, dict]:
    """The prop consensus {(player_id, market): {...}} with every volume and yards price solved again under the
    player's range: counts first, because a yards price needs the count it is built from (his own count prop's mean
    when he has one, else yards / his yards per touch). Other markets, combined ones (rush + rec yards) included, are
    returned as they are."""
    out = dict(market)
    if not player_ranges.cfg:
        return out
    group_of = {s: g for g, names in GROUPS.items() for s in names if s}
    drawn = {pid: player_ranges.for_player(pid, positions.get(pid)) for pid, mkt in market if mkt in group_of}
    for mkt in ("pass_att", "pass_cmp", "rush_att", "targets", "rec", "pass_yds", "rush_yds", "rec_yds"):
        grp = group_of[mkt]
        is_yards = mkt == GROUPS[grp][2]
        if player_ranges.cfg["volume"].get(grp) is None and not (is_yards and player_ranges.cfg["yards"].get(grp)):
            continue                                                     # the old range, so the old mean stays
        keys = [(pid, book) for pid, m in market if m == mkt for book in market[(pid, m)]["quotes"]]
        if not keys:
            continue
        quotes = np.array([market[(pid, mkt)]["quotes"][book] for pid, book in keys], dtype=float)
        volume = [drawn[pid][grp]["volume"] for pid, _b in keys]
        # inputs: per quote, everything its answer depends on besides the market (the key it is kept under)
        inputs = [quotes[:, 0].tolist(), quotes[:, 1].tolist(), volume]
        if volume[0] is not None:
            factor, phi, tau = np.array([v[0] for v in volume]), volume[0][1], volume[0][2]
            # completions are a share of attempts, so they keep the size of their attempts
            touch = TOUCH_STAT[grp] if is_yards else mkt
            share = np.array([_completion_rate(out, pid) if (grp, touch) == ("pass", "pass_cmp") else 1.0
                              for pid, _b in keys])
            inputs.append(share.tolist())
        if is_yards:
            shape = np.array([drawn[pid][grp]["shape"] or OLD_SHAPE[grp] for pid, _b in keys])
            touches = np.array([(out.get((pid, TOUCH_STAT[grp])) or {}).get("mean") or np.nan for pid, _b in keys])
            per = np.array([player_ranges.yards_per_touch(grp, pid, positions.get(pid)) for pid, _b in keys])
            inputs += [shape.tolist(), [t if t == t else None for t in touches.tolist()], per.tolist()]

        def solve(rows):
            def size(mean):
                if volume[0] is None:
                    return np.full(np.shape(mean), OLD_SIZE[grp])
                return ranges.nb_size(mean / share[rows], factor[rows], phi, tau)
            line, p_over = quotes[rows, 0], quotes[rows, 1]
            if is_yards:
                return solve_yards(line, p_over, size, shape[rows], touches[rows], per[rows])
            return solve_count(line, p_over, size)
        means = solved_prices.means([(mkt,) + row for row in zip(*inputs)], solve)
        books: Dict[str, Dict[str, float]] = defaultdict(dict)
        for (pid, book), m in zip(keys, means):
            books[pid][book] = float(m)
        for pid, b in books.items():
            out[(pid, mkt)] = dict(props.combine_books(b), quotes=market[(pid, mkt)]["quotes"])
    return out


def _completion_rate(market: Dict[tuple, dict], pid: str) -> float:
    att, cmp_ = market.get((pid, "pass_att")), market.get((pid, "pass_cmp"))
    return min(max(cmp_["mean"] / att["mean"], 0.4), 0.9) if att and cmp_ else COMPLETION_RATE


def solve_count(line, p_over, size):
    """The mean counts at which P(over) matches (arrays). size(means) -> negative binomial sizes."""
    def over_under(mean):
        r = size(mean)
        return 1.0 - ranges.nb_cdf(np.floor(line), mean, r), ranges.nb_cdf(np.ceil(line) - 1, mean, r)
    return ranges.solve_means(over_under, line, p_over)


def yards_over(line, touches, per_touch, size, shape):
    """P(yards > line), arrays: touches ~ negative binomial(touches, size), yards ~ gamma(n x shape), mean n x per_touch."""
    line, touches, per_touch, size, shape = (np.atleast_1d(np.asarray(x, dtype=float))[:, None]
                                             for x in (line, touches, per_touch, size, shape))
    n = np.arange(1, MAX_TOUCHES + 1)[None, :]
    pmf = np.exp(ranges.nb_logpmf(n, touches, size))
    more = 1.0 - ranges.nb_cdf(MAX_TOUCHES, touches, size)[:, 0]     # past the sum: over the line (keeps P(over) rising)
    return (pmf * special.gammaincc(n * shape, np.maximum(line, 0.0) * shape / per_touch)).sum(1) + more


def solve_yards(line, p_over, size, shape, touches, per_touch):
    """The mean yards at which P(over) matches (arrays). Where `touches` is known (his own count prop) yards per touch
    moves; where it is NaN the number of touches moves at his usual yards per touch."""
    known = np.isfinite(touches) & (np.nan_to_num(touches) > 0)

    def over_under(mean):
        n = np.where(known, touches, mean / per_touch)
        over = yards_over(line, n, mean / n, size(n), shape)
        return over, 1.0 - over
    return ranges.solve_means(over_under, line, p_over)
