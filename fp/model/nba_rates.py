"""NBA per-minute rates and recent minutes, the inputs to implied minutes (#6).

Rates come from box scores of the counted season types strictly before the game day (no leakage for backtests),
with per-stat settings (`rate_params`, ADR 0016). For stat s, a past game of a player weighs
    season_weights_s[seasons back] x lam_s ** (games he has played since),   lam_s = 0.5 ** (1 / half_life_s)
over this season and the ones before it that season_weights_s covers. His rate is shrunk toward the pooled rate of
his primary position by shrinkage_s minutes:
    rate = (sum w x stat + K x pooled) / (sum w x minutes + K)
The pool sums every player's season-weighted (not recency-weighted) minutes and stats at that position; with no
position or no pooled data for it the league pool is used. A player with no weighted history for a stat gets the
pooled rate. rate_source: 'history' when any stat has his own weighted history, else 'position' / 'league' (the
pool used), None when there is no pooled data at all.

Settings that carry `season_weights` (projection runs stored before ADR 0016, and backtest variants) are rated the
old way: that one list for every stat, no recency, shrinkage LEGACY_SHRINKAGE.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from fp import nba_db

NSEA = 4                  # seasons a season_decay covers: this one and the 3 before
LEGACY_SHRINKAGE = 150.0  # the shrinkage of season_weights settings (before ADR 0016)


def _all_player_ids(con) -> List[str]:
    return [r[0] for r in con.execute("SELECT player_id FROM players")]


def _primary_position(pos: Optional[str]) -> Optional[str]:
    if not pos:
        return None
    p = pos.split("/")[0].strip()
    return p or None


def lam_of(half_life: Optional[float]) -> float:
    """Per-game recency factor of a half-life in games (None or 0 = no recency)."""
    if not half_life or half_life <= 0:
        return 1.0
    return 0.5 ** (1.0 / float(half_life))


def season_weights_of(decay: float, n: int = NSEA) -> List[float]:
    return [1.0] + [float(decay) ** k for k in range(1, n)]


def stat_params(settings: Dict[str, Any]) -> Dict[str, Tuple[List[float], float, float]]:
    """{stat: (season weights, lam, shrinkage)} of NBA settings."""
    if settings.get("season_weights") is not None:
        w = [float(x) for x in settings["season_weights"]]
        return {s: (w, 1.0, LEGACY_SHRINKAGE) for s in nba_db.STATS}
    rp = settings.get("rate_params") or {}
    out = {}
    for s in nba_db.STATS:
        p = rp.get(s) or nba_db.DEFAULT_RATE_PARAMS[s]
        out[s] = (season_weights_of(p["season_decay"]), lam_of(p.get("half_life")), float(p["shrinkage"]))
    return out


def player_rates(con, game_day: str, settings: Dict[str, Any],
                 player_ids: Optional[List[str]] = None) -> Dict[str, dict]:
    """Per-minute rates per player: {"rates": {stat: x}|None, "rate_source": "history"|"position"|"league"|None,
    "history_minutes": raw minutes in the seasons the weights cover}."""
    return RateTables(con, game_day, settings).rates(player_ids if player_ids is not None else _all_player_ids(con))


class RateTables:
    """The box-score sums behind player_rates for everyone before a game day: the slow part, the same for any list of
    players. Kept between runs (fp.model.reuse), so rates() must not change it."""

    def __init__(self, con, game_day: str, settings: Dict[str, Any]):
        self._params = stat_params(settings)
        self._read(con, game_day)
        for a in (self._hist, self._own_m, self._own_x, self._pool_pos, self._pool_lg):
            a.flags.writeable = False

    def _read(self, con, game_day: str) -> None:
        stats, params = list(nba_db.STATS), self._params
        nsea = max(len(params[s][0]) for s in stats)
        season = nba_db.season_of(game_day)
        types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
        cols = ", ".join("COALESCE(b.%s, 0)" % s for s in stats)
        rows = con.execute(
            "SELECT b.player_id, g.season, b.minutes, " + cols + ", ROW_NUMBER() OVER (PARTITION BY b.player_id "
            "ORDER BY g.game_day DESC, g.game_id DESC) FROM box_scores b JOIN games g ON g.game_id = b.game_id "
            "WHERE g.game_day < ? AND g.season_type IN (" + types + ") AND b.played = 1 AND b.minutes > 0 "
            "AND b.player_id IS NOT NULL AND g.season IS NOT NULL AND g.season <= ? AND g.season > ?",
            (game_day, season, season - nsea)).fetchall()

        positions = {r[0]: _primary_position(r[1]) for r in con.execute("SELECT player_id, position FROM players")}
        pids = sorted({r[0] for r in rows})
        pix = {p: i for i, p in enumerate(pids)}
        npl = len(pids)
        if rows:
            p_i = np.array([pix[r[0]] for r in rows])
            k_i = season - np.array([int(r[1]) for r in rows])
            mins = np.array([float(r[2]) for r in rows])
            vals = np.array([r[3:3 + len(stats)] for r in rows], dtype=float)
            since = np.array([int(r[3 + len(stats)]) - 1 for r in rows], dtype=float)   # his games played since
        else:
            p_i = k_i = np.zeros(0, dtype=int)
            mins = since = np.zeros(0)
            vals = np.zeros((0, len(stats)))
        hist = np.bincount(p_i, weights=mins, minlength=npl)

        plist = sorted({positions.get(p) for p in pids if positions.get(p)} |
                       {p for p in positions.values() if p})
        qix = {q: i for i, q in enumerate(plist)}
        pl_pos = np.array([qix.get(positions.get(p), -1) if positions.get(p) else -1 for p in pids], dtype=int)

        own_m = np.zeros((npl, len(stats)))
        own_x = np.zeros((npl, len(stats)))
        pool_pos = np.zeros((len(plist), len(stats), 2))     # [position, stat, (minutes, stat)]
        pool_lg = np.zeros((len(stats), 2))
        for j, s in enumerate(stats):
            sw, lam, _k = params[s]
            swa = np.array(list(sw) + [0.0] * (nsea - len(sw)))
            ws = swa[k_i] if len(k_i) else np.zeros(0)                       # season weight per row
            wr = ws * lam ** since if lam != 1.0 else ws                      # with recency
            own_m[:, j] = np.bincount(p_i, weights=wr * mins, minlength=npl)
            own_x[:, j] = np.bincount(p_i, weights=wr * vals[:, j], minlength=npl)
            pm = np.bincount(p_i, weights=ws * mins, minlength=npl)
            px = np.bincount(p_i, weights=ws * vals[:, j], minlength=npl)
            pool_lg[j] = (pm.sum(), px.sum())
            has = pl_pos >= 0
            if has.any():
                pool_pos[:, j, 0] = np.bincount(pl_pos[has], weights=pm[has], minlength=len(plist))
                pool_pos[:, j, 1] = np.bincount(pl_pos[has], weights=px[has], minlength=len(plist))
        self._hist, self._own_m, self._own_x, self._pool_pos, self._pool_lg = hist, own_m, own_x, pool_pos, pool_lg
        self._pix, self._qix, self._positions = pix, qix, positions

    def rates(self, player_ids: Sequence[str]) -> Dict[str, dict]:
        """player_rates of these players, in new dicts."""
        stats, params = list(nba_db.STATS), self._params
        hist, own_m, own_x, pool_pos, pool_lg = self._hist, self._own_m, self._own_x, self._pool_pos, self._pool_lg
        pix, qix, positions = self._pix, self._qix, self._positions

        def pooled(pos: Optional[str]):
            """Per stat: his position's pool, else the league's; source = position if any stat used it, else league."""
            q = qix.get(pos) if pos else None
            rates: Dict[str, Optional[float]] = {}
            used = set()
            for j, s in enumerate(stats):
                if q is not None and pool_pos[q, j, 0] > 0:
                    rates[s] = float(pool_pos[q, j, 1] / pool_pos[q, j, 0])
                    used.add("position")
                elif pool_lg[j, 0] > 0:
                    rates[s] = float(pool_lg[j, 1] / pool_lg[j, 0])
                    used.add("league")
                else:
                    rates[s] = None
            if not used:
                return None, None
            return rates, ("position" if "position" in used else "league")

        out: Dict[str, dict] = {}
        cache: Dict[Optional[str], tuple] = {}
        for pid in player_ids:
            pos = positions.get(pid)
            if pos not in cache:
                cache[pos] = pooled(pos)
            prior, src = cache[pos]
            i = pix.get(pid)
            hm = float(hist[i]) if i is not None else 0.0
            if i is not None and (own_m[i] > 0).any():
                rates = {}
                for j, s in enumerate(stats):
                    m, x, k = own_m[i, j], own_x[i, j], params[s][2]
                    pr = None if prior is None else prior[s]
                    if pr is None:
                        rates[s] = float(x / m) if m > 0 else None
                    elif m > 0:
                        rates[s] = float((x + k * pr) / (m + k))
                    else:
                        rates[s] = pr
                out[pid] = {"rates": rates, "rate_source": "history", "history_minutes": hm}
                continue
            out[pid] = {"rates": None if prior is None else dict(prior), "rate_source": src, "history_minutes": hm}
        return out


def recent_minutes(con, game_day: str, n: int,
                   player_ids: Optional[List[str]] = None) -> Dict[str, Tuple[Optional[float], int]]:
    """Mean minutes over each player's last n played games before the game day (any season): (mean, count)."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    sql = ("SELECT b.minutes FROM box_scores b JOIN games g ON g.game_id = b.game_id "
           "WHERE b.player_id = ? AND g.game_day < ? AND g.season_type IN (" + types + ") "
           "AND b.played = 1 AND b.minutes > 0 ORDER BY g.game_day DESC, g.game_id DESC LIMIT ?")
    out: Dict[str, Tuple[Optional[float], int]] = {}
    for pid in (player_ids if player_ids is not None else _all_player_ids(con)):
        mins = [r[0] for r in con.execute(sql, (pid, game_day, int(n)))]
        out[pid] = (sum(mins) / len(mins), len(mins)) if mins else (None, 0)
    return out
