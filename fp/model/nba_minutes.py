"""NBA implied minutes, projected minutes and the team fill to 240 + expected overtime (#6). Pure functions, no
database.

Every constant below (stat weights aside) is PROVISIONAL, pending the Owner (and the backtest, #14).
  * Implied minutes: a propped stat's market mean / the player's per-minute rate, averaged over the propped
    stats, each weighted by w[stat] * e / (e + 1), e = expected count of that stat (rate x recent minutes);
    w = the settings' implied_weights, fitted on box scores (ADR 0018).
  * Projected minutes (players with props) = implied minutes, capped at 48. Recent minutes are NOT blended in
    (injury exits, blowouts and foul trouble bend them); a thin box-score history is handled in the rates
    instead (fp.model.nba_rates pulls them toward the position average). Recent minutes are used only when no
    prop implies minutes. These minutes are never rescaled.
  * Team fill, in order (ADR 0015):
      1. Prop players' minutes are fixed. Left = T - prop minutes, T = 240 + 25 * P_OT.
      2. Prop minutes over T: the fill players get 0 and the team is flagged. This is the only way a team
         projects over T.
      3. Otherwise, by position group (G = PG/SG, F = SF/PF, C; a listed position counts an equal share, so a
         'SG/SF' is half G, half F): need[g] = mix[g] x T - prop minutes at g, floored at 0, then scaled so the
         needs sum to Left. mix = the team's share of minutes per group over its recent games, everyone counted
         (so an OUT player's group minutes become need at his group without a separate handoff).
      4. Each group's need goes to its fill players in proportion to their recent minutes x their share of the
         group; each fill player capped at min(1.5 x his recent minutes, 40). Minutes a group cannot place
         (no fill player there, or caps) spill to every fill player with room, in proportion to recent minutes.
         Minutes that still cannot be placed are flagged, never hidden.
  * Points: fill players' pts and fg3m move halfway toward the team's implied points, clipped 0.85-1.15.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from fp import nba_markets

# The first, hand-set stat weights. Used only by runs whose settings have no implied_weights (before ADR 0018);
# the default now lives in nba_db.DEFAULT_SETTINGS["implied_weights"], fitted by fp.model.nba_minutes_weights.
BASE_WEIGHT: Dict[str, float] = {"pts": 1.0, "reb": 1.0, "ast": 1.0, "fg3m": 0.5, "stl": 0.25, "blk": 0.25,
                                 "tov": 0.25}
DEFAULT_RECENT = 30.0       # minutes assumed for the weight when a player has no recent minutes
MAX_MINUTES = 48.0
THIN_HISTORY = 150.0        # history minutes under which a prop player's minutes are labeled 'props-thin'
REGULATION = 240.0
OT_MINUTES = 25.0
P_OT = 0.06                 # chance of overtime
TEAM_MINUTES = REGULATION + OT_MINUTES * P_OT   # 241.5
FILL_CAP_FACTOR = 1.5       # a fill player gets at most this x his recent minutes ...
FILL_CAP_MINUTES = 40.0     # ... and never more than this
FLAG_SUM_TOLERANCE = 0.5    # flag when the team sum misses the target by more than this many minutes
GROUPS = ("G", "F", "C")
_GROUP_OF = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}
DEFAULT_MIX = {"G": 0.4, "F": 0.4, "C": 0.2}   # a team with no recent minutes to measure its mix from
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


def projected_minutes(implied: Optional[float], recent: Optional[float]) -> Optional[float]:
    """Minutes of a player with props: his implied minutes (capped at 48); recent minutes only without them."""
    if implied is None:
        return recent
    return min(implied, MAX_MINUTES)


def position_groups(position: Optional[str]) -> Dict[str, float]:
    """{group: share} from a position text like 'SG/SF' (-> G 0.5, F 0.5) or ESPN's 'G'. Unknown: an equal third
    each."""
    parts = [_GROUP_OF.get(x.strip().upper()) for x in (position or "").replace("-", "/").split("/") if x.strip()]
    parts = [g for g in parts if g]
    if not parts:
        return {g: 1.0 / len(GROUPS) for g in GROUPS}
    out: Dict[str, float] = {}
    for g in parts:
        out[g] = out.get(g, 0.0) + 1.0 / len(parts)
    return out


def group_minutes(minutes: Dict[str, float], positions: Dict[str, Optional[str]]) -> Dict[str, float]:
    """{group: minutes} of the given players, each player's minutes split over his groups."""
    out = {g: 0.0 for g in GROUPS}
    for p, m in minutes.items():
        for g, f in position_groups(positions.get(p)).items():
            out[g] += f * (m or 0.0)
    return out


def mix_of(group_mins: Dict[str, float]) -> Dict[str, float]:
    """Shares of minutes per group; DEFAULT_MIX when there are none."""
    tot = sum(group_mins.values())
    if tot <= 0:
        return dict(DEFAULT_MIX)
    return {g: group_mins.get(g, 0.0) / tot for g in GROUPS}


def _water_fill(amount: float, weights: Dict[str, float], room: Dict[str, float]) -> Dict[str, float]:
    """Split amount in proportion to weights, no one past his room; -> {player: given}. Gives less than amount
    only when everyone with weight is full."""
    live = {p: w for p, w in weights.items() if w > 0 and room.get(p, 0.0) > 1e-9}
    if amount <= 0 or not live:
        return {}
    if sum(room[p] for p in live) <= amount:
        return {p: room[p] for p in live}
    lo, hi = 0.0, max(room[p] / w for p, w in live.items())
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if sum(min(w * mid, room[p]) for p, w in live.items()) < amount:
            lo = mid
        else:
            hi = mid
    return {p: min(w * hi, room[p]) for p, w in live.items()}


def team_fill(fill_recent: Dict[str, float], positions: Dict[str, Optional[str]], prop_minutes: float,
              prop_groups: Dict[str, float], mix: Dict[str, float], target: float = TEAM_MINUTES
              ) -> Tuple[Dict[str, float], float, Optional[str]]:
    """Fill the team's minutes left after the prop players (see module docstring): (minutes per fill player,
    minutes moved off their position group, flag text or None). fill_recent = fill player -> recent minutes
    (> 0); positions = player -> position text; prop_groups = the prop players' minutes per group."""
    left = target - prop_minutes
    minutes = {p: 0.0 for p in fill_recent}
    if prop_minutes > target + FLAG_SUM_TOLERANCE:
        return minutes, 0.0, "prop minutes %.1f are over the %.1f-minute target" % (prop_minutes, target)
    if left <= 0 or not fill_recent:
        if left > FLAG_SUM_TOLERANCE:
            return minutes, 0.0, "no players without props to fill %.1f minutes" % left
        return minutes, 0.0, None
    need = {g: max(0.0, mix.get(g, 0.0) * target - prop_groups.get(g, 0.0)) for g in GROUPS}
    tot = sum(need.values())
    need = {g: (left * n / tot if tot > 0 else left * mix.get(g, 0.0)) for g, n in need.items()}
    caps = {p: min(r * FILL_CAP_FACTOR, FILL_CAP_MINUTES) for p, r in fill_recent.items()}
    share = {p: position_groups(positions.get(p)) for p in fill_recent}
    spill = 0.0
    for g in GROUPS:   # each group's need by recent minutes x share of the group; caps applied after
        w = {p: r * share[p].get(g, 0.0) for p, r in fill_recent.items()}
        wt = sum(w.values())
        if wt <= 0:
            spill += need[g]
            continue
        for p, x in w.items():
            minutes[p] += need[g] * x / wt
    for p in minutes:
        if minutes[p] > caps[p]:
            spill += minutes[p] - caps[p]
            minutes[p] = caps[p]
    moved = _water_fill(spill, fill_recent, {p: caps[p] - minutes[p] for p in minutes})
    for p, x in moved.items():
        minutes[p] += x
    total = prop_minutes + sum(minutes.values())
    flag = None
    if total < target - FLAG_SUM_TOLERANCE:
        flag = "capped at %.0f of %.1f minutes" % (total, target)
    return minutes, sum(moved.values()), flag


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
