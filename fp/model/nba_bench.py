"""NBA: prop players' minutes locked, the bench alone meets the team total (ADR 0039).

Settings `props_locked` (on or off) and `bench_split` (the numbers), used by fp.model.nba_project. It takes the place of
the points fit (nba_minutes.fit_points, ADR 0019), so it needs points_fit on.
  1. Locked: prop players keep the minutes their props imply. The bench (everyone without a single-stat prop) shares
     what they leave, the total the team fill placed.
  2. Steeper (split), only for a team with at least `min_props` prop players: `share` of each bench player's minutes comes from a rule on what he usually plays: usual = chance
     to play x average minutes of his last `games` games played; rule = usual ^ power, power = (sum of usual / bench
     total) ^ `power`, kept inside `power_range`. Few minutes to share = more of them to the men who usually play.
     Nobody passes `limit` (`limit_starter` if he starts tonight); when all are at their limits the limits rise together.
  3. Rates (rate_factor): one factor per team on the bench's points and threes, kept inside `rate_range`, makes the
     team's points equal its team total. Minutes, the other stats and all prop players' numbers stay.
Pure functions, no database. power, share and the two limits were fitted on 14 days of
2026; the other numbers were chosen by hand (ADR 0039).
"""
from __future__ import annotations

from typing import Dict, Mapping, Optional, Sequence, Set, Tuple

from fp.model.nba_minutes import MAX_MINUTES, _water_fill

MIN_USUAL = 0.05        # minutes; a player without a game this season still has a weight
MIN_CHANCE = 0.01
POINTS_SHOWN = 0.05     # a miss under this many points reads as 0.0, so it is not flagged


def split(minutes: Mapping[str, float], chance: Mapping[str, float], average: Mapping[str, Optional[float]],
          starters: Set[str], q: dict) -> Dict[str, float]:
    """The bench players' minutes shared again; same players, same total. chance: missing = 1. average: minutes per game
    played over his last q["games"] games this season (None = none)."""
    total = sum(minutes.values())
    if total <= 0:
        return dict(minutes)
    usual = {p: max(min(max(chance.get(p, 1.0), MIN_CHANCE), 1.0) * (average.get(p) or 0.0), MIN_USUAL) for p in minutes}
    low, high = q["power_range"]
    power = min(max((sum(usual.values()) / total) ** q["power"], low), high)
    hard = {p: MAX_MINUTES for p in minutes}
    rule = _water_fill(total, {p: u ** power for p, u in usual.items()}, hard)
    weight = {p: (1.0 - q["share"]) * m + q["share"] * rule[p] for p, m in minutes.items()}
    limit = {p: float(q["limit_starter"] if p in starters else q["limit"]) for p in minutes}
    if sum(limit.values()) <= total:
        return _water_fill(total, limit, hard)
    return _water_fill(total, {p: max(w, 1e-9) for p, w in weight.items()}, limit)


def rate_factor(team_total: Optional[float], team_points: float, bench_points: float,
                limits: Sequence[float]) -> Tuple[Optional[float], Optional[str]]:
    """(factor on the bench's points and threes, flag text when the team still misses its total). None: no team total,
    or no bench points to move."""
    if team_total is None:
        return None, None
    gap = team_total - team_points
    if bench_points <= 0:
        factor, why = None, "no bench points to scale"
    else:
        factor = min(max(1.0 + gap / bench_points, limits[0]), limits[1])
        gap -= (factor - 1.0) * bench_points
        why = "bench scoring rates at their %gx limit" % factor
    if abs(gap) < POINTS_SHOWN:
        return factor, None
    return factor, "points %s the %.1f team total by %.1f: %s" % ("under" if gap > 0 else "over", team_total, abs(gap), why)
