"""NBA per-minute rates and recent minutes, the inputs to implied minutes (#6).

Rates are season-weighted per-minute box-score rates over the counted season types, using only games
strictly before the game day (no leakage for backtests). The season weights come from nba_db settings
(`nba_db.get_settings(con)["season_weights"]`); the defaults are provisional until tuned by backtest (#14).
A player with no history in the window gets the pooled rate of his primary position (labeled
rate_source "position"); with no position or no pooled data for it, the league pool (rate_source "league");
with no pooled data at all the rates are None (rate_source None).
A player WITH history has his rates pulled toward that same pooled rate by PRIOR_MINUTES (PROVISIONAL): rate =
(his weighted stat + PRIOR_MINUTES x pooled rate) / (his weighted minutes + PRIOR_MINUTES). At 150 weighted
minutes he is halfway; a veteran barely moves. This replaced blending recent minutes into projected minutes as
the guard against thin histories (ADR 0015).
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from fp import nba_db

PRIOR_MINUTES = 150.0   # PROVISIONAL: weighted minutes of pooled rate mixed into every history player's rates


def _all_player_ids(con) -> List[str]:
    return [r[0] for r in con.execute("SELECT player_id FROM players")]


def _primary_position(pos: Optional[str]) -> Optional[str]:
    if not pos:
        return None
    p = pos.split("/")[0].strip()
    return p or None


def player_rates(con, game_day: str, season_weights: List[float],
                 player_ids: Optional[List[str]] = None) -> Dict[str, dict]:
    """Per-minute rates per player: {"rates": {stat: x}|None, "rate_source": "history"|"position"|None,
    "history_minutes": float}."""
    stats = list(nba_db.STATS)
    season = nba_db.season_of(game_day)
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    sums = ", ".join("SUM(COALESCE(b.%s, 0))" % s for s in stats)
    rows = con.execute(
        "SELECT b.player_id, g.season, SUM(b.minutes), " + sums + " FROM box_scores b "
        "JOIN games g ON g.game_id = b.game_id "
        "WHERE g.game_day < ? AND g.season_type IN (" + types + ") AND b.played = 1 AND b.minutes > 0 "
        "AND b.player_id IS NOT NULL GROUP BY b.player_id, g.season", (game_day,)).fetchall()

    wmin: Dict[str, float] = {}
    wstat: Dict[str, List[float]] = {}
    hist: Dict[str, float] = {}
    for row in rows:
        pid, sea, mins = row[0], row[1], row[2] or 0.0
        k = season - int(sea) if sea is not None else -1
        if k < 0 or k >= len(season_weights):
            continue
        w = float(season_weights[k])
        hist[pid] = hist.get(pid, 0.0) + mins
        wmin[pid] = wmin.get(pid, 0.0) + w * mins
        acc = wstat.setdefault(pid, [0.0] * len(stats))
        for i in range(len(stats)):
            acc[i] += w * (row[3 + i] or 0.0)

    positions = {r[0]: _primary_position(r[1]) for r in con.execute("SELECT player_id, position FROM players")}
    pos_min: Dict[str, float] = {}
    pos_stat: Dict[str, List[float]] = {}
    lg_min = 0.0
    lg_stat = [0.0] * len(stats)
    for pid, m in wmin.items():
        if m <= 0:
            continue
        lg_min += m
        for i in range(len(stats)):
            lg_stat[i] += wstat[pid][i]
        p = positions.get(pid)
        if p:
            pos_min[p] = pos_min.get(p, 0.0) + m
            acc = pos_stat.setdefault(p, [0.0] * len(stats))
            for i in range(len(stats)):
                acc[i] += wstat[pid][i]

    def pooled(p: Optional[str]):
        if p and pos_min.get(p, 0.0) > 0:
            return {s: pos_stat[p][i] / pos_min[p] for i, s in enumerate(stats)}, "position"
        if lg_min > 0:
            return {s: lg_stat[i] / lg_min for i, s in enumerate(stats)}, "league"
        return None, None

    out: Dict[str, dict] = {}
    for pid in (player_ids if player_ids is not None else _all_player_ids(con)):
        hm = hist.get(pid, 0.0)
        m = wmin.get(pid, 0.0)
        prior, src = pooled(positions.get(pid))
        if m > 0:
            if prior is None:
                rates = {s: wstat[pid][i] / m for i, s in enumerate(stats)}
            else:
                rates = {s: (wstat[pid][i] + PRIOR_MINUTES * prior[s]) / (m + PRIOR_MINUTES)
                         for i, s in enumerate(stats)}
            out[pid] = {"rates": rates, "rate_source": "history", "history_minutes": hm}
            continue
        out[pid] = {"rates": prior, "rate_source": src, "history_minutes": hm}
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
