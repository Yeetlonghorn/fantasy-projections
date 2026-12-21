"""NBA player ranges (ADR 0029): how far a player's minutes and stats spread around what is expected of him.

Setting `ranges` (nba_db.DEFAULT_SETTINGS; fitted by fp.model.nba_ranges_fit). Runs whose settings lack it, or have
it empty, keep the old ranges (minutes sd 6 and the fixed sizes of fp.model.nba_props).

  minutes: sd^2 = factor x (c0 + c1 x m + c2 x m^2) at m projected minutes, normal, clipped to 0-48. Two curves:
           'props' (his role is priced) and 'fill' (it is guessed from recent minutes, so it misses by more).
  stats:   given his minutes, variance = factor x (phi x mean + tau x mean^2) (fp.model.ranges). A stat not listed
           keeps its old range.
  factor:  the player's own past misses blended with his position and everyone (fp.model.ranges.blend_factor),
           from his games before the day only: minutes against his recent-minutes average, stats against his
           per-minute rate x the minutes he played.

The price solver (`resolve`) and the simulation (fp.model.nba_simulate) use the same minutes and stat ranges, so
half of the simulated games land over a line the books price 50/50.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
from scipy import special

from fp import nba_db
from fp.model import nba_rates, props, ranges

MAX_MINUTES = 48.0
MIN_SD = 2.0
RECENT_HALF_LIFE = 3.0      # games; the recent-minutes average the minutes misses are measured against
RECENT_SEASON_DECAY = 0.3
MIN_HISTORY = 150.0         # minutes a player needs behind him before a game's misses count
MIN_RECENT_GAMES = 1.5      # weighted games behind that average
MIN_GAME_MINUTES = 8.0      # a stat miss counts only in games of at least this many minutes ...
MIN_MEAN = 0.02             # ... and an expected count above this
NODES = 25
_Z = special.ndtri((np.arange(NODES) + 0.5) / NODES)


def minutes_sd(curve: List[float], minutes, factor=1.0):
    m = np.asarray(minutes, dtype=float)
    return np.maximum(np.sqrt(np.maximum(factor * (curve[0] + curve[1] * m + curve[2] * m * m), 0.0)), MIN_SD)


class History:
    """Every played game before a day, oldest first: the player's expected stats (rate before the game x minutes
    played) and expected minutes (recent average before the game)."""

    def __init__(self, con, before: Optional[str], settings: Dict[str, Any], pool_season: Optional[int] = None):
        types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
        cols = ", ".join("COALESCE(b.%s, 0)" % s for s in nba_db.STATS)
        first = "" if before is None else "AND g.game_day < ? AND g.season > ? "
        args = () if before is None else (before, nba_db.season_of(before) - nba_rates.NSEA)
        rows = con.execute(
            "SELECT b.player_id, g.season, b.minutes, " + cols + ", g.game_day FROM box_scores b "
            "JOIN games g ON g.game_id = b.game_id WHERE b.played = 1 AND b.minutes > 0 AND b.player_id IS NOT NULL "
            "AND g.season IS NOT NULL AND g.season_type IN (" + types + ") " + first +
            "ORDER BY g.game_day, g.game_id", args).fetchall()
        self.pids = sorted({r[0] for r in rows})
        ix = {p: i for i, p in enumerate(self.pids)}
        n_s = len(nba_db.STATS)
        self.player = np.array([ix[r[0]] for r in rows], dtype=int)
        self.season = np.array([r[1] for r in rows], dtype=int)
        self.minutes = np.array([r[2] for r in rows], dtype=float)
        self.stats = np.array([r[3:3 + n_s] for r in rows], dtype=float).reshape(-1, n_s)
        self.day = [r[3 + n_s] for r in rows]
        pos = {r[0]: nba_rates._primary_position(r[1]) for r in con.execute("SELECT player_id, position FROM players")}
        self.position = [pos.get(p) for p in self.pids]
        self._expect(nba_rates.stat_params(settings), pool_season)

    def _expect(self, params, pool_season):
        n_p, n = len(self.pids), len(self.player)
        n_s = len(nba_db.STATS)
        self.rate = np.zeros((n, n_s))
        self.recent, self.recent_w, self.behind = np.zeros(n), np.zeros(n), np.zeros(n)
        if not n:
            return
        use = np.ones(n, dtype=bool) if pool_season is None else self.season == pool_season
        pool = self.stats[use].sum(0) / max(self.minutes[use].sum(), 1e-9)      # league rate; only thin histories feel it
        lam = np.array([params[s][1] for s in nba_db.STATS])
        dec = np.array([params[s][0][1] if len(params[s][0]) > 1 else 0.0 for s in nba_db.STATS])
        shrink = np.array([params[s][2] for s in nba_db.STATS])
        r_lam = 0.5 ** (1.0 / RECENT_HALF_LIFE)
        x, m = np.zeros((n_p, n_s)), np.zeros((n_p, n_s))
        rs, rw, tot, last = np.zeros(n_p), np.zeros(n_p), np.zeros(n_p), np.zeros(n_p, dtype=int)
        for g in ranges.by_game_number(self.player):
            p = self.player[g]
            gap = np.where(last[p] > 0, self.season[g] - last[p], 0)
            d = dec[None, :] ** gap[:, None]
            x[p] *= d
            m[p] *= d
            rs[p] *= RECENT_SEASON_DECAY ** gap
            rw[p] *= RECENT_SEASON_DECAY ** gap
            self.rate[g] = (x[p] + shrink * pool) / np.maximum(m[p] + shrink, 1e-9)
            self.recent[g] = rs[p] / np.maximum(rw[p], 1e-9)
            self.recent_w[g], self.behind[g] = rw[p], tot[p]
            x[p] = x[p] * lam + self.stats[g]
            m[p] = m[p] * lam + self.minutes[g][:, None]
            rs[p] = (rs[p] + self.minutes[g]) * r_lam
            rw[p] = (rw[p] + 1.0) * r_lam
            tot[p] += self.minutes[g]
            last[p] = self.season[g]

    def minutes_misses(self, curve):
        """(uncapped scaled squared miss, does it count) per row, against the given minutes curve."""
        ok = (self.recent_w > MIN_RECENT_GAMES) & (self.behind >= MIN_HISTORY)
        z = (self.minutes - self.recent) ** 2 / minutes_sd(curve, self.recent) ** 2
        return np.where(ok, z, 0.0), ok

    def stat_misses(self, j: int, phi: float, tau: float):
        mu = self.rate[:, j] * self.minutes
        ok = (self.behind >= MIN_HISTORY) & (self.minutes >= MIN_GAME_MINUTES) & (mu > MIN_MEAN)
        z = (self.stats[:, j] - mu) ** 2 / np.maximum(phi * mu + tau * mu * mu, 1e-9)
        return np.where(ok, z, 0.0), ok


def _part_factors(hist: History, z, ok, part: Dict[str, Any], season: int):
    """Factor per player of the history from one part's settings (k, season_decay, miss_mean, position)."""
    pos = part.get("position") or {}
    ref = np.array([float(pos.get(p, 1.0)) for p in hist.position])
    if part.get("k") is None:
        return ref
    v = np.stack([np.minimum(z, ranges.MISS_CAP) / part["miss_mean"] * ok, ok.astype(float)], axis=1)
    _, sums, last = ranges.past_sums(hist.player, hist.season, v, part["season_decay"])
    sums = sums * (float(part["season_decay"]) ** np.maximum(season - last, 0))[:, None]
    return ranges.blend_factor(sums[:, 0], sums[:, 1], part["k"], ref)


class PlayerRanges:
    """The ranges of one game day: factors per player, draws' ingredients and the price solver."""

    def __init__(self, con, game_day: str, settings: Dict[str, Any]):
        self.cfg = settings["ranges"]
        hist = History(con, game_day, settings)
        season = nba_db.season_of(game_day)
        self._ix = {p: i for i, p in enumerate(hist.pids)}
        self._positions = {r[0]: nba_rates._primary_position(r[1])
                           for r in con.execute("SELECT player_id, position FROM players")}
        self._parts = {"minutes": self.cfg["minutes"]}
        self._parts.update(self.cfg["stats"])
        self._factors = {}
        for name, part in self._parts.items():
            if name == "minutes":
                z, ok = hist.minutes_misses(part["fill"])
            else:
                z, ok = hist.stat_misses(nba_db.STATS.index(name), part["phi"], part["tau"])
            self._factors[name] = _part_factors(hist, z, ok, part, season) if len(hist.player) else np.zeros(0)

    def factor(self, player_id: str, part: str) -> float:
        i = self._ix.get(player_id)
        if i is None:
            return float((self._parts[part].get("position") or {}).get(self._positions.get(player_id), 1.0))
        return float(self._factors[part][i])

    def minutes_sd(self, player_id: str, minutes: Optional[float], has_props: bool) -> float:
        curve = self.cfg["minutes"]["props" if has_props else "fill"]
        return float(minutes_sd(curve, minutes or 0.0, self.factor(player_id, "minutes")))

    def for_player(self, player_id: str, minutes: Optional[float], has_props: bool) -> Dict[str, Any]:
        """What fp.model.nba_simulate.simulate_player needs: {"minutes_sd", "stats": {stat: (factor, phi, tau)}}."""
        return {"minutes_sd": self.minutes_sd(player_id, minutes, has_props),
                "stats": {s: (self.factor(player_id, s), c["phi"], c["tau"]) for s, c in self.cfg["stats"].items()}}

    def resolve(self, single: Dict[str, Dict[str, dict]], minutes: Dict[str, Optional[float]]) -> Dict[str, Dict[str, dict]]:
        """Each player's single-stat consensus with every book's mean solved again from the same line and fair
        price under the player's range at the given minutes. Stats that keep the old range are returned as they are."""
        out = {pid: dict(by_stat) for pid, by_stat in single.items()}
        for stat, c in self.cfg["stats"].items():
            keys = [(pid, book) for pid in out if stat in out[pid] for book in out[pid][stat]["quotes"]]
            if not keys:
                continue
            quotes = np.array([out[pid][stat]["quotes"][book] for pid, book in keys], dtype=float)
            sd = {pid: self.minutes_sd(pid, minutes.get(pid), True) for pid, _b in keys}
            scale = np.stack([minutes_scale(minutes.get(pid), sd[pid]) for pid, _b in keys])
            f = np.array([self.factor(pid, stat) for pid, _b in keys])[:, None]
            line = quotes[:, 0]

            def over_under(mean):
                mu = mean[:, None] * scale
                r = ranges.nb_size(mu, f, c["phi"], c["tau"])
                return (1.0 - ranges.nb_cdf(np.floor(line)[:, None], mu, r).mean(1),
                        ranges.nb_cdf(np.ceil(line)[:, None] - 1, mu, r).mean(1))
            means = ranges.solve_means(over_under, line, quotes[:, 1])
            books: Dict[str, Dict[str, float]] = {}
            for (pid, book), m in zip(keys, means):
                books.setdefault(pid, {})[book] = float(m)
            for pid, b in books.items():
                out[pid][stat] = dict(props.combine_books(b), quotes=out[pid][stat]["quotes"])
        return out


def minutes_scale(minutes: Optional[float], sd: float):
    """NODES equally likely minutes / their mean: the simulation's minutes, without the randomness."""
    if minutes is None or minutes <= 0:
        return np.ones(NODES)
    m = np.clip(minutes + sd * _Z, 0.0, MAX_MINUTES)
    return m / m.mean()
