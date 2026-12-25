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
      4. Each group's need goes to its fill players in proportion to their baseline minutes x their share of the
         group. Baseline = team-recent minutes, raised to at least the setting starter_minutes (27) for a
         RotoWire starter (ADR 0023: spot starters averaged ~27 minutes whatever their recent minutes). Each fill
         player is held under 48; a team is flagged when one goes past fill_flag_factor (1.5) x his baseline.
         Runs whose settings lack fill_flag_factor (before ADR 0023) cap instead at min(1.5 x baseline, 40).
         Minutes a group cannot place (no fill player there, or caps) spill to every fill player with room, in
         proportion to baseline. Minutes that still cannot be placed are flagged, never hidden.
         ADR 0031 (setting fill_fit): the baseline is fp.model.nba_fill's, fitted on box scores, in place of
         team-recent minutes and starter_minutes; only group_weight of Left goes through the groups, the rest is
         split over the whole team (_place, group_weight).
  * Points fit (ADR 0019, setting points_fit; fit_points): fill players' total minutes are bisected so the team's
    points (prop players' pts props + pts rate x minutes for everyone else) equal its implied points. Each group's
    change in fill minutes goes the other way to that group's prop players (by minutes x share of the group, 48 hard,
    spill to all). Flags: a player over the setting minutes_warning (default 40), and a total the limits cannot
    reach (48-minute limit, fill caps, prop players alone over), with the gap in points.
    Since ADR 0044 only with the setting props_locked off, and for older runs: fp.model.nba_bench takes its place.
  * cap_factor (team_fill, fit_points): the old fill cap factor (1.5, with 40 the most); None = no cap but 48.
  * Older runs (settings without points_fit): fill players' pts and fg3m move halfway toward the team's implied
    points, clipped 0.85-1.15 (points_scale).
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
FILL_CAP_FACTOR = 1.5       # old runs (no fill_flag_factor): a fill player gets at most this x his baseline ...
FILL_CAP_MINUTES = 40.0     # ... and never more than this
DEFAULT_STARTER_MINUTES = 27.0    # ADR 0023: a fill starter's baseline is at least this (setting starter_minutes)
DEFAULT_FILL_FLAG_FACTOR = 1.5    # ADR 0023: flag a fill player past this x his baseline (setting fill_flag_factor)
FLAG_SUM_TOLERANCE = 0.5    # flag when the team sum misses the target by more than this many minutes
GROUPS = ("G", "F", "C")
_GROUP_OF = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}
DEFAULT_MIX = {"G": 0.4, "F": 0.4, "C": 0.2}   # a team with no recent minutes to measure its mix from
POINTS_PULL = 0.5           # share of the gap to the implied points closed by the fill players
POINTS_CLIP = (0.85, 1.15)
POINTS_TOLERANCE = 0.5      # points fit: flag when the team's points miss its team total by more than this
DEFAULT_MINUTES_WARNING = 40.0   # points fit: flag any player fitted over this (setting minutes_warning)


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


def _place(left: float, fill_recent: Dict[str, float], positions: Dict[str, Optional[str]],
           prop_groups: Dict[str, float], mix: Dict[str, float], target: float,
           cap_factor: Optional[float] = FILL_CAP_FACTOR,
           group_weight: float = 1.0) -> Tuple[Dict[str, float], float]:
    """Steps 3-4 of the team fill for `left` minutes: (minutes per fill player, minutes moved off their group).
    Places less than left only when every fill player is at his cap. group_weight: the share of `left` that goes
    through the position groups; the rest is split over the whole team in proportion to fill_recent (ADR 0031)."""
    minutes = {p: 0.0 for p in fill_recent}
    if left <= 0 or not fill_recent:
        return minutes, 0.0
    need = {g: max(0.0, mix.get(g, 0.0) * target - prop_groups.get(g, 0.0)) for g in GROUPS}
    tot = sum(need.values())
    need = {g: (left * n / tot if tot > 0 else left * mix.get(g, 0.0)) for g, n in need.items()}
    caps = fill_caps(fill_recent, cap_factor)
    share = {p: position_groups(positions.get(p)) for p in fill_recent}
    spill = 0.0
    if group_weight < 1.0:
        tot_w = sum(fill_recent.values())
        for p, r in fill_recent.items():
            minutes[p] = (1.0 - group_weight) * left * r / tot_w
        need = {g: n * group_weight for g, n in need.items()}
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
    return minutes, sum(moved.values())


def fill_caps(fill_recent: Dict[str, float], cap_factor: Optional[float] = FILL_CAP_FACTOR) -> Dict[str, float]:
    """Each fill player's most minutes: min(cap_factor x his baseline, 40); cap_factor None = 48 (ADR 0023)."""
    if cap_factor is None:
        return {p: MAX_MINUTES for p in fill_recent}
    return {p: min(r * cap_factor, FILL_CAP_MINUTES) for p, r in fill_recent.items()}


def over_baseline_flags(fill: Dict[str, float], baseline: Dict[str, float], factor: Optional[float],
                        starters: Optional[set] = None) -> Dict[str, str]:
    """ADR 0023: {fill player: flag text} for each fill player whose minutes are past factor x his baseline."""
    if not factor:
        return {}
    out = {}
    for p, m in fill.items():
        b = baseline.get(p) or 0.0
        if b > 0 and m > factor * b + 0.05:
            out[p] = "%.1f min is %.1fx his %.1f-min %sbaseline (flag above %gx)" % (
                m, m / b, b, "starter " if starters and p in starters else "", factor)
    return out


def team_fill(fill_recent: Dict[str, float], positions: Dict[str, Optional[str]], prop_minutes: float,
              prop_groups: Dict[str, float], mix: Dict[str, float], target: float = TEAM_MINUTES,
              cap_factor: Optional[float] = FILL_CAP_FACTOR,
              group_weight: float = 1.0) -> Tuple[Dict[str, float], float, Optional[str]]:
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
    minutes, moved = _place(left, fill_recent, positions, prop_groups, mix, target, cap_factor, group_weight)
    total = prop_minutes + sum(minutes.values())
    flag = None
    if total < target - FLAG_SUM_TOLERANCE:
        flag = "capped at %.0f of %.1f minutes" % (total, target)
    return minutes, moved, flag


def _shift_props(prop_min: Dict[str, float], positions: Dict[str, Optional[str]],
                 change: Dict[str, float]) -> Tuple[Dict[str, float], float]:
    """Move change[g] minutes onto (positive) or off (negative) the prop players of each group, spread by minutes x
    share of the group, never past 48 or under 0; what a group cannot take spills to every prop player with room, by
    minutes. -> (new minutes, signed minutes that could not be placed)."""
    new = dict(prop_min)
    share = {p: position_groups(positions.get(p)) for p in new}
    rest = 0.0

    def move(amount, weights):
        if amount > 0:
            got = _water_fill(amount, weights, {p: MAX_MINUTES - new[p] for p in new})
            for p, x in got.items():
                new[p] += x
            return amount - sum(got.values())
        got = _water_fill(-amount, weights, {p: new[p] for p in new})
        for p, x in got.items():
            new[p] -= x
        return amount + sum(got.values())
    for g in GROUPS:
        c = change.get(g, 0.0)
        if abs(c) > 1e-12:
            rest += move(c, {p: new[p] * share[p].get(g, 0.0) for p in new})
    if abs(rest) > 1e-9:
        rest = move(rest, {p: max(new[p], 1e-6) for p in new})
    return new, rest


def fit_points(implied_points: Optional[float], fill_recent: Dict[str, float], positions: Dict[str, Optional[str]],
               mix: Dict[str, float], prop: Dict[str, dict], fill_pts_rate: Dict[str, Optional[float]],
               target: float = TEAM_MINUTES, warn: Optional[float] = None,
               names: Optional[Dict[str, str]] = None, fixed_points: float = 0.0,
               cap_factor: Optional[float] = FILL_CAP_FACTOR, group_weight: float = 1.0) -> dict:
    """Points fit (ADR 0019): the fill players' total minutes F that make the team's projected points equal its
    team total (implied_points). prop = prop player -> {minutes, pts (market mean, None without a pts prop),
    pts_rate}; fill_pts_rate = fill player -> pts per minute; fixed_points = other points that count but do not move
    (pts props of prop players without minutes). For each F the fill is placed as in team_fill (left = F); each
    group's change in fill minutes goes the other way to that group's prop players (by minutes x share of the group,
    never past 48). Team points = pts props (fixed) + pts rate x minutes of everyone else. F is searched by bisection
    between the most the prop players can give and take; points need not rise with F (a prop player without a pts
    prop may score faster than the fill players), so the search follows the sign, not a direction.
    -> {prop: {pid: minutes}, fill: {pid: minutes}, points, baseline_fill, fill_total, flags: [text]}.
    implied_points None: today's fill, no fit, no flags."""
    prop_min = {p: float(d.get("minutes") or 0.0) for p, d in prop.items()}
    prop_groups = group_minutes(prop_min, positions)
    pmin = sum(prop_min.values())
    base, _ = _place(max(0.0, target - pmin), fill_recent, positions, prop_groups, mix, target, cap_factor,
                      group_weight) \
        if pmin <= target + FLAG_SUM_TOLERANCE else ({p: 0.0 for p in fill_recent}, 0.0)
    base_groups = group_minutes(base, positions)
    f0 = sum(base.values())
    fixed = fixed_points + sum(d["pts"] for d in prop.values() if d.get("pts") is not None)

    def at(f):
        fill = _place(f, fill_recent, positions, prop_groups, mix, target, cap_factor, group_weight)[0] if f > 0 \
            else {p: 0.0 for p in fill_recent}
        g = group_minutes(fill, positions)
        props, rest = _shift_props(prop_min, positions, {k: base_groups[k] - g[k] for k in GROUPS})
        pts = fixed + sum((d.get("pts_rate") or 0.0) * props[p] for p, d in prop.items() if d.get("pts") is None)
        pts += sum((fill_pts_rate.get(p) or 0.0) * m for p, m in fill.items())
        return {"prop": props, "fill": fill, "points": pts, "fill_total": sum(fill.values()), "rest": rest}

    before = dict(base, **prop_min)
    if implied_points is None:
        return _finish(at(f0), None, f0, before, warn, names)
    room = sum(MAX_MINUTES - m for m in prop_min.values())
    lo = max(0.0, f0 - room)
    hi = max(f0, min(sum(fill_caps(fill_recent, cap_factor).values()), f0 + pmin))
    a, b = at(lo), at(hi)
    da, db = a["points"] - implied_points, b["points"] - implied_points
    why = None
    if da * db > 0:   # the total is out of reach: the end that comes closest
        if abs(da) <= abs(db):
            out, why = a, ("prop players alone project %.1f" % a["points"] if lo <= 1e-9
                           else "prop players at the 48-minute limit")
        else:
            out, why = b, ("no players without props to take minutes" if not fill_recent
                           else "fill players at the 48-minute limit" if cap_factor is None
                           else "fill players at their minutes caps")
    else:
        for _ in range(60):
            mid = (lo + hi) / 2.0
            if (at(mid)["points"] - implied_points) * da > 0:
                lo, da = mid, at(mid)["points"] - implied_points
            else:
                hi = mid
        out = at((lo + hi) / 2.0)
    out = _finish(out, implied_points, f0, before, warn, names)
    gap = out["points"] - implied_points
    if why and abs(gap) > POINTS_TOLERANCE:
        out["flags"].insert(0, "points fit short by %.1f points: %s, %s the %.1f team total" % (
            abs(gap), why, "over" if gap > 0 else "under", implied_points))
    return out


def _finish(out: dict, implied_points: Optional[float], f0: float, before: Dict[str, float],
            warn: Optional[float], names: Optional[Dict[str, str]]) -> dict:
    """Adds baseline_fill and flags: minutes the prop players could not take, and the players the fit pushed over
    the minutes warning (a player already over it before the fit, and not raised, is not flagged)."""
    rest = out.pop("rest", 0.0)
    out.update(baseline_fill=f0, flags=[])
    if implied_points is None:
        return out
    if abs(rest) > FLAG_SUM_TOLERANCE:
        out["flags"].append("points fit could not place %.1f minutes on the prop players" % abs(rest))
    if warn is not None:
        mins = dict(out["fill"], **out["prop"])
        for p in sorted(mins, key=lambda x: -mins[x]):
            if mins[p] > warn + 1e-9 and mins[p] > before.get(p, 0.0) + 0.05:
                out["flags"].append("%s fitted to %.1f min (warning above %g)" % (
                    (names or {}).get(p, p), mins[p], warn))
    return out


def points_scale(implied_points: Optional[float], prop_points: float,
                 fill_points: float) -> Tuple[Optional[float], Optional[str]]:
    """(factor on fill players' pts and fg3m, flag text when clipped); (None, None) without implied points or
    fill points."""
    if implied_points is None or fill_points <= 0:
        return None, None
    k = (implied_points - prop_points) / fill_points
    raw = 1.0 + POINTS_PULL * (k - 1.0)
    k_eff = min(max(raw, POINTS_CLIP[0]), POINTS_CLIP[1])
    if round(k_eff, 2) != round(raw, 2):   # a float hair past the clip is not a clip ("1.15x, wanted 1.15x")
        return k_eff, "points scale clipped at %.2fx (wanted %.2fx toward %.1f implied points)" % (
            k_eff, raw, implied_points)
    return k_eff, None
