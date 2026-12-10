"""NBA implied minutes, projected minutes and the team 240-minute fill (#6). Pure functions, no database.

Every constant below is PROVISIONAL, pending the Owner (and the backtest, #14).
  * Implied minutes: a propped stat's market mean / the player's per-minute rate, averaged over the propped
    stats, each weighted by BASE[stat] * e / (e + 1), e = expected count of that stat (rate x recent minutes).
  * Projected minutes (players with props): alpha * implied + (1 - alpha) * recent, alpha = ALPHA * min(1, W) *
    H / (H + H0); W = sum of the weights, H = the player's history minutes. These minutes are never rescaled.
  * Team fill (players without a single-stat prop): their team-recent minutes scaled by one factor so the team
    sums to T = 240 + 25 * P_OT (each player capped at min(1.5 x his team-recent minutes, 40)); the scale is
    floored at 0.5. Odd needs are flagged in plain words, never hidden.
  * OUT players (#7, PROVISIONAL): a player whose status is OUT plays 0 minutes; his team-recent minutes m are
    handed to the team's fill players before the fill above: SAME_POSITION_SHARE (0.5) x m to the fill players
    sharing one of his positions (in proportion to their team-recent minutes), the rest to all fill players in
    proportion to team-recent minutes (all of m when nobody shares a position). Players with props keep their
    own minutes; the fill's caps and flags apply to the resulting base minutes.
  * Points: fill players' pts and fg3m move halfway toward the team's implied points, clipped 0.85-1.15.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from fp import nba_markets

# PROVISIONAL (pending the Owner)
BASE_WEIGHT: Dict[str, float] = {"pts": 1.0, "reb": 1.0, "ast": 1.0, "fg3m": 0.5, "stl": 0.25, "blk": 0.25,
                                 "tov": 0.25}
DEFAULT_RECENT = 30.0       # minutes assumed for the weight when a player has no recent minutes
MAX_MINUTES = 48.0
ALPHA = 0.7                 # most weight the props' implied minutes can get against recent minutes
H0 = 150.0                  # history minutes at which a player's history is half-trusted
REGULATION = 240.0
OT_MINUTES = 25.0
P_OT = 0.06                 # chance of overtime
TEAM_MINUTES = REGULATION + OT_MINUTES * P_OT   # 241.5
FILL_CAP_FACTOR = 1.5       # a fill player gets at most this x his team-recent minutes ...
FILL_CAP_MINUTES = 40.0     # ... and never more than this
FILL_SCALE_FLOOR = 0.5
FLAG_SCALE_HIGH = 1.5       # flag a team whose needed scale is outside [FLAG_SCALE_LOW, FLAG_SCALE_HIGH]
FLAG_SCALE_LOW = 0.67
FLAG_SUM_TOLERANCE = 0.5    # flag when the team sum misses the target by more than this many minutes
SAME_POSITION_SHARE = 0.5   # share of an OUT player's minutes that go to fill players at his position (#7)
POINTS_PULL = 0.5           # share of the gap to the implied points closed by the fill players
POINTS_CLIP = (0.85, 1.15)


def implied_minutes(means: Dict[str, float], rates: Optional[Dict[str, float]],
                    recent: Optional[float],
                    base_weight: Optional[Dict[str, float]] = None) -> Tuple[Optional[float], float]:
    """(implied minutes, total weight W) from single-stat market means; (None, 0) when no propped stat has a
    positive rate. base_weight: per-stat weights replacing BASE_WEIGHT (None = BASE_WEIGHT)."""
    bw = BASE_WEIGHT if base_weight is None else base_weight
    if not rates:
        return None, 0.0
    num = den = 0.0
    for stat, mean in means.items():
        r = rates.get(stat)
        if not r or r <= 0:
            continue
        im = min(max(mean / r, 0.0), MAX_MINUTES)
        e = r * (recent if recent is not None else DEFAULT_RECENT)
        w = bw.get(stat, 0.0) * e / (e + 1.0)
        num += w * im
        den += w
    if den <= 0:
        return None, 0.0
    return num / den, den


def combo_minutes(combo_means: Dict[str, float], rates: Optional[Dict[str, float]]) -> Optional[float]:
    """Check only: mean over the posted combos of combo mean / the sum of the rates of its stats."""
    if not rates:
        return None
    vals = []
    for combo, mean in combo_means.items():
        total = sum(rates.get(s) or 0.0 for s in nba_markets.COMBOS[combo])
        if total > 0:
            vals.append(mean / total)
    return sum(vals) / len(vals) if vals else None


def projected_minutes(implied: Optional[float], weight: float, recent: Optional[float],
                      history_minutes: float) -> Optional[float]:
    """Minutes of a player with props: implied blended with recent minutes (see module docstring)."""
    if implied is None:
        return recent
    if recent is None:
        return min(implied, MAX_MINUTES)
    alpha = ALPHA * min(1.0, weight) * history_minutes / (history_minutes + H0)
    return min(alpha * implied + (1.0 - alpha) * recent, MAX_MINUTES)


def team_fill(team_recent: Dict[str, float], prop_minutes: float,
              target: float = TEAM_MINUTES) -> Tuple[Dict[str, float], Optional[float], float, Optional[str]]:
    """Fill the team's minutes: (minutes per fill player, scale used, minutes sum, flag text or None).
    team_recent = pool player -> team-recent minutes (> 0)."""
    need = target - prop_minutes
    total_recent = sum(team_recent.values())
    caps = {p: min(r * FILL_CAP_FACTOR, FILL_CAP_MINUTES) for p, r in team_recent.items()}
    scale: Optional[float] = None
    minutes: Dict[str, float] = {}
    if team_recent:
        if need <= 0:
            scale = FILL_SCALE_FLOOR
        elif sum(caps.values()) <= need:
            scale = max(caps[p] / r for p, r in team_recent.items())
        else:
            lo, hi = 0.0, max(caps[p] / r for p, r in team_recent.items())
            for _ in range(100):
                mid = (lo + hi) / 2.0
                if sum(min(r * mid, caps[p]) for p, r in team_recent.items()) < need:
                    lo = mid
                else:
                    hi = mid
            scale = max(hi, FILL_SCALE_FLOOR)
        minutes = {p: min(r * scale, caps[p]) for p, r in team_recent.items()}
    total = prop_minutes + sum(minutes.values())
    parts: List[str] = []
    if not team_recent:
        if need > FLAG_SUM_TOLERANCE:
            parts.append("no recent players to fill %.1f minutes" % need)
    else:
        needed = need / total_recent
        if needed > FLAG_SCALE_HIGH or needed < FLAG_SCALE_LOW:
            parts.append("needs %.1fx minutes scaling" % max(needed, 0.0))
    if total < target - FLAG_SUM_TOLERANCE:
        parts.append("capped at %.0f of %.1f minutes" % (total, target))
    elif total > target + FLAG_SUM_TOLERANCE:
        parts.append("%.0f of %.1f minutes (scale floored at %.1fx)" % (total, target, FILL_SCALE_FLOOR))
    return minutes, scale, total, ("; ".join(parts) if parts else None)


def redistribute_out(team_recent: Dict[str, float], out_minutes: Dict[str, float],
                     positions: Dict[str, Optional[str]]) -> Dict[str, float]:
    """Base minutes of each fill player = his team-recent minutes + his share of every OUT player's minutes (see
    module docstring). positions = player -> Sleeper position text like 'PG/SG'. {} when there are no fill players."""
    if not team_recent:
        return {}
    base = dict(team_recent)

    def pos(p: str) -> set:
        return {x.strip().upper() for x in (positions.get(p) or "").split("/") if x.strip()}

    def give(players: List[str], amount: float) -> None:
        tot = sum(team_recent[p] for p in players)
        for p in players:
            base[p] += amount * team_recent[p] / tot

    everyone = sorted(team_recent)
    for out_pid in sorted(out_minutes):
        m = out_minutes[out_pid]
        if m <= 0:
            continue
        mine = pos(out_pid)
        same = [p for p in everyone if mine & pos(p)]
        if same:
            give(same, SAME_POSITION_SHARE * m)
            give(everyone, (1.0 - SAME_POSITION_SHARE) * m)
        else:
            give(everyone, m)
    return base


def points_scale(implied_points: Optional[float], prop_points: float,
                 fill_points: float) -> Tuple[Optional[float], Optional[str]]:
    """(factor on fill players' pts and fg3m, flag text when clipped); (None, None) without implied points or
    fill points."""
    if implied_points is None or fill_points <= 0:
        return None, None
    k = (implied_points - prop_points) / fill_points
    raw = 1.0 + POINTS_PULL * (k - 1.0)
    k_eff = min(max(raw, POINTS_CLIP[0]), POINTS_CLIP[1])
    if k_eff != raw:
        return k_eff, "points scale clipped at %.2fx (wanted %.2fx toward %.1f implied points)" % (
            k_eff, raw, implied_points)
    return k_eff, None
