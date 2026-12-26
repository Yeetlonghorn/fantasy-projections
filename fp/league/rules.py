"""An ESPN league's scoring rules, applied to our projected stats.

ESPN sends each rule as a statId and its points, with other points for some positions (`pointsOverrides`, keyed by lineup
slot). The ids below were checked on 2026-12-23 against 2026 box scores: ESPN's own stat values for 5,498 player-games,
454 kicker-games, 448 DST-games and 395 defender-games match the nflverse numbers we store, apart from a few games where
the two count a tackle, target or lost fumble differently. ESPN counts blocked kicks as missed, and so do we (attempts -
made). The labels are ESPN's, as listed by the open-source espn-api client; ids no projected stat goes with were not checked.

A rule we have no projection for is never estimated: `LeagueRules.unscored` names it.
"""
from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import numpy as np

OFFENSE = ("QB", "RB", "WR", "TE")
IDP = ("LB", "DB")
POSITIONS = OFFENSE + ("K", "DST") + IDP
# our position -> ESPN lineup slots whose pointsOverrides apply to it (the first one listed wins)
POSITION_SLOTS = {"QB": (0,), "RB": (2,), "WR": (4,), "TE": (6,), "K": (17,), "DST": (16,), "LB": (10,),
                  "DB": (14, 12, 13)}

# statId -> our stat, points per unit
LINEAR = {0: "pass_att", 1: "pass_cmp", 2: "pass_inc", 3: "pass_yds", 4: "pass_tds", 20: "pass_int",
          23: "rush_att", 24: "rush_yds", 25: "rush_tds", 41: "rec", 53: "rec", 42: "rec_yds", 43: "rec_tds",
          58: "targets", 62: "two_pt", 72: "fumbles_lost", 73: "turnovers",
          74: "fg_made_50p", 77: "fg_made_40_49", 80: "fg_made_0_39", 198: "fg_made_50p",
          83: "fg_made", 84: "fg_att", 85: "fg_missed", 86: "xp_made", 87: "xp_att", 88: "xp_missed",
          95: "def_int", 96: "fum_rec", 97: "blocked_kick", 98: "safety", 99: "sacks", 100: "half_sacks",
          94: "return_td", 103: "int_td", 104: "fum_td", 105: "def_td", 120: "pts_allowed", 187: "pts_allowed",
          109: "tackles"}
# statId -> (our stat, N): points for every full N
EVERY = {5: ("pass_yds", 5), 6: ("pass_yds", 10), 7: ("pass_yds", 20), 8: ("pass_yds", 25), 9: ("pass_yds", 50),
         10: ("pass_yds", 100), 11: ("pass_cmp", 5), 12: ("pass_cmp", 10), 13: ("pass_inc", 5), 14: ("pass_inc", 10),
         27: ("rush_yds", 5), 28: ("rush_yds", 10), 29: ("rush_yds", 20), 30: ("rush_yds", 25), 31: ("rush_yds", 50),
         32: ("rush_yds", 100), 33: ("rush_att", 5), 34: ("rush_att", 10),
         47: ("rec_yds", 5), 48: ("rec_yds", 10), 49: ("rec_yds", 20), 50: ("rec_yds", 25), 51: ("rec_yds", 50),
         52: ("rec_yds", 100), 54: ("rec", 5), 55: ("rec", 10), 110: ("tackles", 3), 111: ("tackles", 5)}
_PA = ((0, 0), (1, 6), (7, 13), (14, 17), (18, 21), (22, 27), (28, 34), (35, 45), (46, None))
# statId -> (our stat, from, to): points when the game total is in that range, both ends included; to None = no end
BAND: Dict[int, Tuple[str, int, Optional[int]]] = {
    17: ("pass_yds", 300, 399), 18: ("pass_yds", 400, None), 37: ("rush_yds", 100, 199), 38: ("rush_yds", 200, None),
    56: ("rec_yds", 100, 199), 57: ("rec_yds", 200, None)}
BAND.update({i: ("pts_allowed", lo, hi) for i, (lo, hi) in zip((89, 90, 91, 92, 121, 122, 123, 124, 125), _PA)})
BAND.update({i: ("pts_allowed", lo, hi) for i, (lo, hi) in zip(range(188, 197), _PA)})
# Rules we project only as one number: scored when the league gives them all the same points, else named.
TOGETHER = {(19, 26, 44): "two_pt", (93, 101, 102): "kick_td", (107, 108): "tackles"}
YARDS_ALLOWED = set(range(127, 138))
FG_50_59, FG_60 = 198, 201
SIXTY_AS_FIFTY = "60+ yard FG (counted as 50-59 yards)"

LABELS = {
    15: "40+ yard TD pass", 16: "50+ yard TD pass", 19: "2pt pass", 26: "2pt rush", 44: "2pt catch",
    21: "passing completion %", 22: "passing yards per game", 35: "40+ yard TD rush", 36: "50+ yard TD rush",
    39: "rushing yards per attempt", 40: "rushing yards per game", 45: "40+ yard TD catch", 46: "50+ yard TD catch",
    59: "yards after catch", 60: "receiving yards per catch", 61: "receiving yards per game",
    63: "fumble recovered for a TD", 64: "sacked", 65: "passing fumble", 66: "rushing fumble", 67: "receiving fumble",
    68: "fumble (lost or not)", 69: "passing fumble lost", 70: "rushing fumble lost", 71: "receiving fumble lost",
    75: "FG attempt, 50+ yards", 76: "missed FG, 50+ yards", 78: "FG attempt, 40-49 yards",
    79: "missed FG, 40-49 yards", 81: "FG attempt, 0-39 yards", 82: "missed FG, 0-39 yards",
    93: "blocked kick return TD", 94: "fumble or interception return TD", 95: "interception", 96: "fumble recovery",
    97: "blocked kick", 98: "safety", 99: "sack", 100: "half sack", 101: "kickoff return TD", 102: "punt return TD",
    103: "interception return TD", 104: "fumble return TD", 105: "return TD", 106: "forced fumble",
    107: "assisted tackle", 108: "solo tackle", 112: "stuff", 113: "pass defensed", 114: "kickoff return yards",
    115: "punt return yards", 116: "every 10 kickoff return yards", 117: "every 25 kickoff return yards",
    118: "every 10 punt return yards", 119: "every 25 punt return yards", 126: "points allowed per game",
    175: "0-9 yard TD pass", 176: "10-19 yard TD pass", 177: "20-29 yard TD pass", 178: "30-39 yard TD pass",
    179: "0-9 yard TD rush", 180: "10-19 yard TD rush", 181: "20-29 yard TD rush", 182: "30-39 yard TD rush",
    183: "0-9 yard TD catch", 184: "10-19 yard TD catch", 185: "20-29 yard TD catch", 186: "30-39 yard TD catch",
    197: "points allowed per game", 199: "FG attempt, 50-59 yards", 200: "missed FG, 50-59 yards",
    201: "60+ yard FG", 202: "FG attempt, 60+ yards", 203: "missed FG, 60+ yards", 204: "offensive 2pt return",
    205: "defensive 2pt return", 206: "2pt return", 207: "offensive 1pt safety", 208: "defensive 1pt safety",
    209: "1pt safety", 210: "game played", 211: "passing first down", 212: "rushing first down",
    213: "receiving first down", 214: "FG made yards", 215: "FG missed yards", 216: "FG attempt yards"}
LABELS.update({217 + i: "every %d FG made yards" % n for i, n in enumerate((5, 10, 20, 25, 50, 100))})
LABELS.update({223 + i: "every %d FG missed yards" % n for i, n in enumerate((5, 10, 20, 25, 50, 100))})
LABELS.update({229 + i: "every %d FG attempt yards" % n for i, n in enumerate((5, 10, 20, 25, 50, 100))})
LABELS.update({i: "yards allowed" for i in YARDS_ALLOWED})


def _who(stat_id: int) -> Tuple[str, ...]:
    """Positions a rule is about. Punter, head coach and unknown ids: () (see `parse`)."""
    if stat_id <= 73 or 175 <= stat_id <= 186 or stat_id in (204, 207) or 210 <= stat_id <= 213:
        return OFFENSE
    if 74 <= stat_id <= 88 or 198 <= stat_id <= 203 or 214 <= stat_id <= 234:
        return ("K",)
    if 101 <= stat_id <= 102 or 114 <= stat_id <= 119:      # returns: whoever runs them back, and his DST
        return OFFENSE + ("DST",) + IDP
    if 107 <= stat_id <= 113:
        return IDP
    if 93 <= stat_id <= 106:
        return ("DST",) + IDP
    if 89 <= stat_id <= 92 or 120 <= stat_id <= 137 or 187 <= stat_id <= 197 or stat_id in (205, 206, 208, 209):
        return ("DST",)
    return ()


# rules the DST projection covers but individual defenders' does not (theirs is tackles only)
_DST_ONLY = set(range(93, 107))


def offense_stats(stats: Dict[str, Any]) -> Dict[str, Any]:
    """A QB's, RB's, WR's or TE's stats with the sums and differences ESPN scores; means and simulated games alike."""
    return {**stats, "pass_inc": stats.get("pass_att", 0.0) - stats.get("pass_cmp", 0.0),
            "turnovers": stats.get("pass_int", 0.0) + stats.get("fumbles_lost", 0.0)}


def step_means(games: Dict[str, np.ndarray]) -> Dict[str, float]:
    """The simulated average of every rule that is not proportional and could be about these stats, by step_key. Saved with
    each run, so that a mean under any league's rules needs no games drawn again."""
    out = {step_key(stat, n): float(np.floor(np.maximum(games[stat], 0.0) / n).mean())
           for stat, n in EVERY.values() if stat in games}
    out.update({step_key(stat, lo, hi): float(((games[stat] >= lo) & (games[stat] < (np.inf if hi is None else hi + 1))).mean())
                for stat, lo, hi in BAND.values() if stat in games})
    return {k: round(v, 6) for k, v in out.items() if v}


def step_key(stat: str, *numbers: Optional[int]) -> str:
    """"pass_yds/25" = for every 25, "pass_yds/300/399" = from 300 to 399, "pass_yds/400/" = from 400."""
    return "/".join([stat] + ["" if n is None else str(n) for n in numbers])


class PositionRules(NamedTuple):
    linear: Dict[str, float]                                        # stat -> points each
    every: List[Tuple[str, int, float]]                             # (stat, N, points)
    band: List[Tuple[str, int, Optional[int], float]]               # (stat, from, to, points)

    def __bool__(self) -> bool:
        return bool(self.linear or self.every or self.band)

    def linear_points(self, stats: Dict[str, Any]):
        """Works on means (numbers) and on simulated games (arrays) alike."""
        return sum(w * stats[k] for k, w in self.linear.items() if k in stats)

    def points(self, games: Dict[str, np.ndarray]) -> np.ndarray:
        """League points of every simulated game."""
        out = np.zeros(len(next(iter(games.values())))) + self.linear_points(games)
        for stat, n, pts in self.every:
            if stat in games:
                out += pts * np.floor(np.maximum(games[stat], 0.0) / n)
        for stat, lo, hi, pts in self.band:
            if stat in games:
                out += pts * ((games[stat] >= lo) & (games[stat] < (np.inf if hi is None else hi + 1)))
        return out

    def step_points(self, steps: Dict[str, float]) -> float:
        """The average points of `every` and `band`, from step_means."""
        return (sum(pts * steps.get(step_key(stat, n), 0.0) for stat, n, pts in self.every)
                + sum(pts * steps.get(step_key(stat, lo, hi), 0.0) for stat, lo, hi, pts in self.band))

    def weights(self) -> Dict[str, float]:
        """Rough points per unit of each stat, for the market share only."""
        w = dict(self.linear)
        for stat, n, pts in self.every:
            w[stat] = w.get(stat, 0.0) + pts / n
        return w


class LeagueRules(NamedTuple):
    by_position: Dict[str, PositionRules]
    unscored: List[Dict[str, Any]]      # {"rule", "positions", "points"}: in the league's rules, not in our points
    yards_allowed: bool                 # the league scores DST yards allowed, which we do not project


def _points(item: Dict[str, Any], position: str) -> float:
    over = item.get("pointsOverrides") or {}
    for slot in POSITION_SLOTS[position]:
        if str(slot) in over:
            return float(over[str(slot)])
    return float(item.get("points") or 0.0)


def parse(items: List[Dict[str, Any]], positions: Tuple[str, ...] = POSITIONS) -> LeagueRules:
    """positions: those the league has a lineup slot for; rules about other positions are ignored."""
    by_id = {int(i["statId"]): i for i in items}
    unscored: Dict[Tuple[str, float], List[str]] = {}
    out, yards = {}, False

    def skip(stat_id: int, pos: str, pts: float, label: Optional[str] = None) -> None:
        name = label or LABELS.get(stat_id) or "ESPN rule number %d" % stat_id
        unscored.setdefault((name, pts), []).append(pos)

    set_for = {i: item.get("pointsOverrides") or {} for i, item in by_id.items()}
    for pos in positions:
        rules = PositionRules({}, [], [])
        pts_of = {i: _points(item, pos) for i, item in by_id.items()}
        together = {i: stat for ids, stat in TOGETHER.items() for i in ids}
        same = {stat: len({pts_of.get(i, 0.0) for i in ids}) == 1 for ids, stat in TOGETHER.items()}
        done = set()
        for i, pts in pts_of.items():
            if not pts:
                continue
            who = _who(i)
            if not who:
                if not 138 <= i <= 174:     # punters and head coaches are shown as "no projection" themselves
                    skip(i, pos, pts)
                continue
            if pos not in who:
                if any(set_for[i].get(str(s)) for s in POSITION_SLOTS[pos]):    # the league gives him points for it
                    skip(i, pos, pts)
                continue
            if pos == "DST" and i in YARDS_ALLOWED:
                yards = True
                continue
            if pos in IDP and i in _DST_ONLY or i in (101, 102) and pos != "DST":
                skip(i, pos, pts)
            elif i in together:
                stat = together[i]
                if not same[stat]:
                    skip(i, pos, pts)
                elif stat not in done:
                    done.add(stat)
                    rules.linear[stat] = rules.linear.get(stat, 0.0) + pts
            elif i == FG_60:                # we project every FG from 50 yards as one number
                if pts != pts_of.get(FG_50_59):
                    skip(i, pos, pts, SIXTY_AS_FIFTY if pts_of.get(FG_50_59) else "60+ yard FG (not counted)")
            elif i in LINEAR:
                rules.linear[LINEAR[i]] = rules.linear.get(LINEAR[i], 0.0) + pts
            elif i in EVERY:
                rules.every.append(EVERY[i] + (pts,))
            elif i in BAND:
                rules.band.append(BAND[i] + (pts,))
            else:
                skip(i, pos, pts)
        if pos == "K" and pts_of.get(FG_50_59) and not pts_of.get(FG_60):
            skip(FG_60, pos, 0.0, SIXTY_AS_FIFTY)
        out[pos] = rules
    return LeagueRules(out, [{"rule": n, "positions": p, "points": pts} for (n, pts), p in unscored.items()], yards)
