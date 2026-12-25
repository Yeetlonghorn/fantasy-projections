"""The scorecard (ADR 0033): how far each measure is from its goals. "How close are we?" on the Backtest page.

Every measure is one ratio, num / den, kept per slate in scorecard_rows, so the page only has to add slates up. Its 95%
range comes from drawing the slates again with repeats: players on one night share the same luck.

The levels in GOALS were set by the Owner on the date they carry (LEVELS_SET). Change one only with the Owner's
approval, and give it a new date.

python -m fp.scorecard nba|nfl       score every finished game day (NFL: week) that is not scored yet
python -m fp.scorecard contests      the same for the uploaded contests, both sports (fp.dfs.contest_score)
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

LEVELS = ("Solid", "Pro", "Met")
NOT_YET, NO_DATA = "Not yet", "Not enough data"
MIN_SLATES = 10
MIN_FOR_RANGE = 5       # slates before a 95% range is shown
LAST = 10
DRAWS = 2000
LEVELS_SET = "2026-12-23"

Row = Tuple[float, float, int]      # num, den, player games (or games, teams) behind it


class Goal(NamedTuple):
    key: str                # the measure in scorecard_rows; with parts: the start of their names
    area: str
    label: str
    # 'max' (at most) | 'min' (at least) | 'within' (plus or minus) | 'band' (low, high) | 'beat' (above 0, no levels) |
    # 'info' (only shown) | 'count' (how many of the last 10 slates are above 0; no range)
    kind: str
    levels: tuple = ()      # Solid, Pro, Met
    unit: str = "%"
    target: float = 0.0     # 'band' only: what a correct spread would give
    section: str = ""
    parts: bool = False     # several measures key.*: the worst one is judged, all are listed
    part_min: int = 0       # a part needs this many player games
    simple: str = ""        # a simple guess's measure, shown for comparison
    simple_label: str = ""
    slates: str = "day"     # 'day', or 'contest': contests on one slate are one slate
    min_slates: int = MIN_SLATES
    set_on: str = LEVELS_SET


_CONTESTS = (("own", "Ownership"), ("cash", "Cash %"))
AREAS = {"nba": (("minutes", "Player minutes"), ("rates", "Player rates"), ("ranges", "Score ranges and simulator")) + _CONTESTS,
         "nfl": (("volume", "Player volume"), ("rates", "Player rates"), ("ranges", "Score ranges and simulator"),) + _CONTESTS}

_RATE = (2.0, 1.0, 0.5)
_INSIDE = ((75, 85), (77, 83), (78, 82))
_TAIL10 = ((6, 14), (8, 12), (9, 11))
_HALF = ((45, 55), (47, 53), (48, 52))
_TAIL2 = ((1, 4), (1.25, 3), (1.5, 2.5))
_TOTAL = ((72, 88), (75, 85), (78, 82))
_WORST = ((73, 87), (75, 85), (77, 83))

SOURCES = {"nba": (("props", "Players with props"), ("fill", "Players without props")),
           "nfl": (("props", "Players mostly from props"), ("fill", "Players mostly from our own numbers"))}
# name, label, from, to (places in the spread, 0 to 1), what it should be, levels
SPREAD = (("inside", "Inside Floor to Ceiling", 0.1, 0.9, 80, _INSIDE), ("under", "Under Floor", 0.0, 0.1, 10, _TAIL10),
          ("over", "Over Ceiling", 0.9, 1.0, 10, _TAIL10), ("median", "Under Median", 0.0, 0.5, 50, _HALF),
          ("middle", "Inside the middle half", 0.25, 0.75, 50, _HALF),
          ("low2", "Very bad games, lowest 2%", 0.0, 0.02, 2, _TAIL2),
          ("high2", "Very good games, highest 2%", 0.98, 1.0, 2, _TAIL2))
RATES = (("pts", "Points"), ("reb", "Rebounds"), ("ast", "Assists"), ("fg3m", "Threes"), ("stl", "Steals"), ("blk", "Blocks"))
NFL_VOLUMES = (("pass_att", "Pass attempts"), ("rush_att", "Carries (from the rushing yards price)"),
               ("targets", "Targets (from the catches price)"))
NFL_RATES = (("pass_cmp", "Completions per attempt"), ("pass_yds", "Passing yards per attempt"),
             ("rec_yds", "Receiving yards per target"), ("pass_tds", "Passing touchdowns per attempt"),
             ("rec_tds", "Receiving touchdowns per target"))
OFF_STATS = ("pts", "reb", "ast", "fg3m")
PART_NAMES = dict(RATES, tov="Turnovers", minutes="Minutes", pass_att="Pass attempts", pass_cmp="Completions",
                  pass_yds="Passing yards", pass_tds="Passing touchdowns", pass_int="Interceptions", rush_att="Carries",
                  rush_yds="Rushing yards", targets="Targets", rec="Catches", rec_yds="Receiving yards",
                  rec_tds="Receiving touchdowns")
N_TOTALS = 4000         # simulated games behind the totals
SIMPLE_GAMES = 10       # the simple guesses: his last games this season
SIMPLE_MIN = 5          # games a simple spread needs


def _contest_goals() -> List[Goal]:
    """Both sports: the uploaded double-ups (fp.dfs.contest_score)."""
    c = dict(slates="contest")
    return [
        Goal("cash.draws", "ranges", "Change in a lineup's Cash % when only the random draws change", "max", (3, 2, 1),
             "points", section="Simulator", **c),
        Goal("own.cash_err", "own", "Cash % error caused by ownership", "max", (5, 3, 1.5), "points", **c),
        Goal("own.strength", "own", "Simulated field strength, distance from the real field in projected points", "max",
             (4, 2, 1), "points", **c),
        Goal("own.popular", "own", "Miss on players 10%+ owned", "max", (12, 8, 5), "points",
             simple="own.popular_luck", simple_label="A perfect projection would still miss by", **c),
        Goal("own.beats", "own", "Slates where it beats the simple baseline", "count", (7, 9, 10), "slates", **c),
        Goal("cash.better", "cash", "Error score, better than guessing the paid share", "min", (2, 5, 10), **c),
        Goal("cash.beats", "cash", "Slates that beat guessing", "count", (7, 8, 9), "slates", **c),
        Goal("cash.given60", "cash", "Lineups given 55% to 65% that really cashed", "band", ((50, 70), (55, 65), (57, 63)),
             target=60, min_slates=100, **c)]


def _nba_goals() -> List[Goal]:
    out = [
        Goal("min.miss", "minutes", "Players with props, average miss", "max", (4.2, 4.0, 3.9), "min"),
        Goal("min.bias", "minutes", "Players with props, average too high or low", "within", (0.5, 0.3, 0.15), "min"),
        Goal("min.off_extra", "minutes", "Props off, extra miss compared with the market", "max", (0.30, 0.15, 0.05), "min",
             simple="min.simple_extra", simple_label="Simple guess (average of his last 10 games)"),
        Goal("min.off_gap", "minutes", "Props off, distance from the market's minutes", "max", (2.4, 1.8, 1.2), "min"),
        Goal("min.fill_miss", "minutes", "Players without props, average miss", "max", (4.3, 4.0, 3.8), "min")]
    out += [Goal("rate." + s, "rates", name + ", extra miss compared with the market", "max",
                 (2.0, 1.0, 0.0) if s in ("stl", "blk") else _RATE) for s, name in RATES]
    out.append(Goal("off_gap", "rates", "Props off, distance from the closing numbers (worst stat)", "max", (8.0, 5.0, 2.5),
                    parts=True))
    return out + _range_goals("nba")


def _nfl_goals() -> List[Goal]:
    out = [Goal("points.miss", "volume", "DraftKings points, players mostly from props, average miss", "info", unit="points",
                simple="points.dk_avg", simple_label="DraftKings' own average")]
    out += [Goal("vol." + s, "volume", name + ", props off, extra miss compared with the market", "max", _RATE)
            for s, name in NFL_VOLUMES]
    out += [Goal("rate." + s, "rates", name + ", extra miss compared with the market", "max", _RATE) for s, name in NFL_RATES]
    return out + _range_goals("nfl")


def _range_goals(sport: str) -> List[Goal]:
    parts = "minutes and of each stat" if sport == "nba" else "each stat"
    out = []
    for src, title in SOURCES[sport]:
        out += [Goal("spread.%s.%s" % (src, k), "ranges", label, "band", levels, target=target, section=title)
                for k, label, _lo, _hi, target, levels in SPREAD]
        out += [
            Goal("groups." + src, "ranges", "Floor to Ceiling, worst position or projection size (300+ games)", "band",
                 _WORST, target=80, section=title, parts=True, part_min=300),
            Goal("stats." + src, "ranges", "Middle 80%% of %s (worst one)" % parts, "band", _INSIDE, target=80,
                 section=title, parts=True),
            Goal("score." + src, "ranges", "Whole spread, better than one made from his last 10 games", "beat",
                 section=title)]
    return out + [
        Goal("total.game", "ranges", "Real game total inside the middle 80% of simulated totals", "band", _TOTAL, target=80,
             section="Simulator"),
        Goal("total.team", "ranges", "Same for one team's players with props", "band", _TOTAL, target=80,
             section="Simulator")]


GOALS = {"nba": _nba_goals() + _contest_goals(), "nfl": _nfl_goals() + _contest_goals()}


# --------------------------------------------------------------------------- where a result lands in its spread
def place(points: np.ndarray, actual: float) -> Tuple[float, float]:
    """(from, to), 0 to 1: the part of the simulated spread a real result takes up. Simulated numbers equal to it are
    a tie, shared out evenly (a bench player's 0 can cover a third of his spread); without a tie it is the gap between
    the two simulated numbers around it."""
    n = len(points)
    lo, hi = int((points < actual - 0.01).sum()), int((points <= actual + 0.01).sum())
    if hi > lo:
        return lo / n, hi / n
    return max(0.0, (lo - 0.5) / n), min(1.0, (lo + 0.5) / n)


def part_inside(at: Tuple[float, float], lo: float, hi: float) -> float:
    """The share of a result's place that is between lo and hi."""
    return max(0.0, min(at[1], hi) - max(at[0], lo)) / (at[1] - at[0])


def spread_score(points: np.ndarray, actual: float) -> float:
    """One score for a whole spread, lower is better (CRPS): its average distance from the result, less half its
    average distance from itself. Being right and narrow both help."""
    p = np.sort(np.asarray(points, dtype=float))
    n = len(p)
    itself = 2.0 * float((p * (2 * np.arange(1, n + 1) - n - 1)).sum()) / n ** 2
    return float(np.abs(p - actual).mean()) - 0.5 * itself


# --------------------------------------------------------------------------- levels
def reaches(goal: Goal, value: float, level: int) -> bool:
    lim = goal.levels[level]
    if goal.kind == "band":
        return lim[0] <= value <= lim[1]
    if goal.kind in ("min", "count"):
        return value >= lim
    return (abs(value) if goal.kind == "within" else value) <= lim


def level_of(goal: Goal, value: Optional[float], rng: Optional[Sequence[float]], slates: int) -> str:
    """The label (ADR 0033): Solid and Pro by the number itself, Met only with the whole 95% range inside it."""
    if value is None or slates < goal.min_slates:
        return NO_DATA
    if goal.kind == "count" and reaches(goal, value, 2):
        return "Met"
    if reaches(goal, value, 2) and rng is not None and all(reaches(goal, x, 2) for x in rng):
        return "Met"
    return "Pro" if reaches(goal, value, 1) else "Solid" if reaches(goal, value, 0) else NOT_YET


def _distance(goal: Goal, value: float) -> Tuple[float, List[float]]:
    """(how far off the number is, the same for Solid, Pro and Met), on the side the number is on."""
    if goal.kind == "band":
        side = 1 if value >= goal.target else 0
        return abs(value - goal.target), [abs(x[side] - goal.target) for x in goal.levels]
    if goal.kind in ("min", "count"):
        return -value, [-x for x in goal.levels]
    return (abs(value) if goal.kind == "within" else value), list(goal.levels)


def progress(goal: Goal, value: float) -> float:
    """Where the number sits on the page's bar, 0 to 1: Solid at 1/3, Pro at 2/3, Met at 1."""
    d, (solid, pro, met) = _distance(goal, value)
    marks = [solid + 2 * (solid - met), solid, pro, met]
    return float(np.interp(-d, [-m for m in marks], [0.0, 1 / 3, 2 / 3, 1.0]))


def _num(goal: Goal, x: float, sign: bool = False) -> str:
    text = "%.*f" % (2 if goal.unit == "min" else 1, abs(x))
    if float(text) == 0:
        return text
    return ("-" if x < 0 else "+" if sign else "") + text


def _signed(goal: Goal) -> bool:
    return goal.kind in ("within", "beat", "min") or "extra" in goal.label


def next_step(goal: Goal, value: float, level: str) -> Optional[str]:
    if goal.kind == "beat" or level == "Met":
        return None
    at = -1 if level in (NOT_YET, NO_DATA) else LEVELS.index(level)
    todo = [i for i in range(at + 1, 3) if not reaches(goal, value, i)]
    if not todo:
        return "The number is at Met. Its whole 95% range must be inside Met too."
    d, marks = _distance(goal, value)
    gap = d - marks[todo[0]]
    if goal.kind == "count":
        return "%d more of the last %d to reach %s" % (gap, LAST, LEVELS[todo[0]])
    text = _num(goal, gap)
    word = "points" if goal.unit == "%" else goal.unit
    return "%s %s better to reach %s" % (text if float(text) else "under " + ("0.01" if goal.unit == "min" else "0.1"),
                                         word, LEVELS[todo[0]])


def _limit_text(goal: Goal, level: int) -> str:
    x = goal.levels[level]
    if goal.kind in ("min", "count"):
        return "%g%s" % (x, " of %d" % LAST if goal.kind == "count" else " or more")
    if goal.kind == "band":
        return "%g to %g" % x
    return ("within %g" if goal.kind == "within" else "%g or less") % x


# --------------------------------------------------------------------------- adding slates up
def estimate(rows: Sequence[Row], unit: str = "%") -> dict:
    """{value, range (None under MIN_FOR_RANGE slates), slates, n} of one measure's rows, one per slate."""
    a = np.array([(r[0], r[1]) for r in rows], dtype=float).reshape(-1, 2)
    k = 100.0 if unit == "%" else 1.0
    out = {"value": None, "range": None, "slates": len(a), "n": int(sum(r[2] for r in rows))}
    if len(a) and a[:, 1].sum() > 0:
        out["value"] = float(k * a[:, 0].sum() / a[:, 1].sum())
        if len(a) >= MIN_FOR_RANGE:
            times = np.random.default_rng(0).multinomial(len(a), np.full(len(a), 1 / len(a)), size=DRAWS)
            num, den = times @ a[:, 0], times @ a[:, 1]
            out["range"] = [float(x) for x in np.percentile(k * num[den > 0] / den[den > 0], [2.5, 97.5])]
    return out


def _counted(goal: Goal, rows: List[Row]) -> dict:
    """A 'count' measure: how many of its last 10 slates are above 0, as estimate() returns it."""
    last = rows[-LAST:]
    return {"value": float(sum(r[0] > 0 for r in last)) if last else None, "range": None, "slates": len(rows),
            "n": sum(r[2] for r in last)}


def _tuning(goal: Goal, rows: Dict[str, Dict[str, Row]], order: List[str]) -> Optional[str]:
    """What the contests used for tuning gave: shown, never counted."""
    got = [rows[goal.key][s] for s in order if s in rows.get(goal.key, {})]
    if not got:
        return None
    if goal.kind == "count":
        return "%d of %d" % (sum(r[0] > 0 for r in got), len(got))
    e = estimate(got, goal.unit)
    return "%s%s" % (_num(goal, e["value"], _signed(goal)), "%" if goal.unit == "%" else " " + goal.unit)


def _measure(goal: Goal, rows: Dict[str, Dict[str, Row]], order: List[str], tuning: Sequence[str] = ()) -> dict:
    """One line of the page. rows {measure: {slate: row}}; order = the slates that count, oldest first; tuning = the
    slates that are shown but never count."""
    of = lambda key: [rows[key][s] for s in order if s in rows.get(key, {})]  # noqa: E731
    key, parts, found = goal.key, [], []
    if goal.parts:
        found = [(k, estimate(of(k), goal.unit)) for k in sorted(rows) if k.startswith(goal.key + ".")]
        found = [(k, e) for k, e in found if e["value"] is not None and e["n"] >= goal.part_min]
        if found:
            key = max(found, key=lambda x: _distance(goal, x[1]["value"])[0])[0]
        parts = [{"label": PART_NAMES.get(k.rsplit(".", 1)[1], k.rsplit(".", 1)[1]), "text": _num(goal, e["value"]) + "%",
                  "n": e["n"], "worst": k == key} for k, e in found]
    count = goal.kind == "count"
    e = _counted(goal, of(key)) if count else estimate(of(key), goal.unit)
    suffix = "%" if goal.unit == "%" else " " + goal.unit
    sign = _signed(goal)
    text = lambda x: "%d of %d" % (x, min(LAST, e["slates"])) if count else _num(goal, x, sign) + suffix  # noqa: E731
    out = {"key": goal.key, "label": goal.label, "section": goal.section, "slates": e["slates"], "n": e["n"], "parts": parts,
           "value": e["value"], "range": e["range"], "text": None if e["value"] is None else text(e["value"]),
           "range_text": e["range"] and "%s to %s" % tuple(_num(goal, x, sign) for x in e["range"]),
           "target": "%g%%" % goal.target if goal.kind == "band" else None, "set_on": goal.set_on,
           "last": None, "simple": None, "tuning": _tuning(goal, rows, list(tuning)), "min_slates": goal.min_slates}
    if goal.kind == "info":
        out.update(level=None, info=True)
    elif goal.kind == "beat":
        out.update(level=None, beats=None if e["range"] is None or e["slates"] < MIN_SLATES else e["range"][0] > 0)
    else:
        level = level_of(goal, e["value"], e["range"], e["slates"])
        if level == "Met" and any(level_of(goal, p["value"], p["range"], p["slates"]) != "Met" for _k, p in found):
            level = "Pro"       # another part's range still reaches outside
        out.update(level=level, limits=[_limit_text(goal, i) for i in range(3)],
                   progress=None if e["value"] is None else progress(goal, e["value"]),
                   next=None if e["value"] is None or level == NO_DATA else next_step(goal, e["value"], level))
    if e["slates"] > LAST and not count:
        out["last"] = text(estimate(of(key)[-LAST:], goal.unit)["value"])
    if goal.simple:
        s = estimate(of(goal.simple), goal.unit)
        if s["value"] is None and tuning:
            s = estimate([rows[goal.simple][x] for x in tuning if x in rows.get(goal.simple, {})], goal.unit)
        out["simple"] = s["value"] is not None and {"label": goal.simple_label, "text": text(s["value"]) + " (n %d)" % s["n"]} or None
    return out


def _area_level(measures: List[dict]) -> str:
    """The lowest level among an area's measures that have one, so one good number can't hide a bad one. A spread that
    has to beat the simple one and doesn't counts as Not yet."""
    have = [m["level"] for m in measures if m["level"] not in (None, NO_DATA)]
    have += [NOT_YET for m in measures if m.get("beats") is False]
    return min(have, key=((NOT_YET,) + LEVELS).index) if have else NO_DATA


def _tenths(sport: str, rows: Dict[str, Dict[str, Row]], order: List[str]) -> List[dict]:
    out = []
    for src, title in SOURCES[sport]:
        bars = [estimate([rows["tenth.%s.%d" % (src, i)][s] for s in order if s in rows.get("tenth.%s.%d" % (src, i), {})])
                for i in range(10)]
        if bars[0]["value"] is not None:
            out.append({"title": title, "n": bars[0]["n"], "bars": [round(b["value"], 1) for b in bars]})
    return out


def _contests(con, sport: str) -> Tuple[Dict[str, Dict[str, Row]], List[str], List[str], List[dict]]:
    """(rows, slates that count, tuning contests, every contest for the page's list, newest first). Contests that share
    a game (a night's main and late slate) share its luck, so they are added up into one slate; the tuning contests
    are only shown and stay apart. Deleted contests are left out."""
    found = [dict(r, info=json.loads(r["info"])) for r in con.execute(
        "SELECT slate, played, counted, info FROM scorecard_slates WHERE sport=? AND kind='contest'"
        " AND slate NOT IN (SELECT contest_id FROM dk_deleted_contests) ORDER BY played, slate", (sport,))]
    raw: Dict[str, Dict[str, Row]] = {}
    for r in con.execute("SELECT slate, measure, num, den, n FROM scorecard_rows WHERE sport=? AND kind='contest'", (sport,)):
        raw.setdefault(r["slate"], {})[r["measure"]] = (r["num"], r["den"], r["n"])
    rows: Dict[str, Dict[str, Row]] = {}
    order: Dict[bool, List[str]] = {True: [], False: []}
    contests = []
    slate_of: Dict[str, str] = {}       # game -> the slate it is on
    for c in found:
        info, mine = c["info"], raw.get(c["slate"], {})
        if "cash.better" in mine:
            mine["cash.beats"] = mine["cash.better"]
        contests.append({"name": info["name"], "date": c["played"][:10], "entries": info["entries"], "why": info["why"],
                         "no_projection": info.get("no_projection", []), "read": info.get("read"),
                         "values": {k: 100 * r[0] / r[1] if k == "cash.better" else r[0] for k, r in mine.items()}})
        if not c["counted"] and not (info["tuning"] and mine):
            continue
        slate = c["slate"]
        if c["counted"]:
            slate = next((slate_of[g] for g in info["games"] if g in slate_of), slate)
            slate_of.update((g, slate) for g in info["games"])
        if slate not in order[bool(c["counted"])]:
            order[bool(c["counted"])].append(slate)
        for m, r in mine.items():
            old = rows.setdefault(m, {}).get(slate, (0.0, 0.0, 0))
            rows[m][slate] = (old[0] + r[0], old[1] + r[1], old[2] + r[2])
    return rows, order[True], order[False], contests[::-1]


def summary(con, sport: str, contests_con=None) -> dict:
    """What the page shows for one sport. con = its database, contests_con = fp.db, where the contests of both sports
    are (None = without them). Shape: {sport, slates, first, last, contest_slates, areas [{key, title, level, no_data
    (measures without enough slates), measures [...], tenths}], contests [...]}."""
    order = [r["slate"] for r in con.execute(
        "SELECT slate FROM scorecard_slates WHERE sport=? AND kind='day' AND counted=1 ORDER BY played, slate", (sport,))]
    rows: Dict[str, Dict[str, Row]] = {}
    for r in con.execute("SELECT slate, measure, num, den, n FROM scorecard_rows WHERE sport=? AND kind='day'", (sport,)):
        rows.setdefault(r["measure"], {})[r["slate"]] = (r["num"], r["den"], r["n"])
    of_contests, counted, tuned, contests = _contests(contests_con, sport) if contests_con else ({}, [], [], [])
    rows.update(of_contests)
    orders = {"day": (order, ()), "contest": (counted, tuned)}
    areas = []
    for key, title in AREAS.get(sport, ()):
        ms = [_measure(g, rows, *orders[g.slates]) for g in GOALS[sport] if g.area == key]
        areas.append({"key": key, "title": title, "level": _area_level(ms), "measures": ms,
                      "no_data": sum(m["level"] == NO_DATA for m in ms),
                      "tenths": _tenths(sport, rows, order) if key == "ranges" else []})
    return {"sport": sport, "slates": len(order), "first": order[0] if order else None,
            "last": order[-1] if order else None, "contest_slates": len(counted), "tuning_slates": len(tuned),
            "min_slates": MIN_SLATES, "areas": areas, "contests": contests}


# --------------------------------------------------------------------------- storage
def save(con, sport: str, kind: str, slate: str, played: str, rows: Dict[str, Row], info: Dict[str, Any],
         counted: bool = True, now: Optional[datetime] = None) -> None:
    """Replace one slate's rows. info: what it was scored from, to see later whether that changed."""
    now = now or datetime.now(timezone.utc)
    with con:
        con.execute("DELETE FROM scorecard_rows WHERE sport=? AND kind=? AND slate=?", (sport, kind, slate))
        con.execute("INSERT OR REPLACE INTO scorecard_slates (sport, kind, slate, played, scored_at, counted, info)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (sport, kind, slate, played, now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), int(counted),
                     json.dumps(info, sort_keys=True)))
        con.executemany("INSERT INTO scorecard_rows (sport, kind, slate, measure, num, den, n) VALUES (?,?,?,?,?,?,?)",
                        [(sport, kind, slate, m, float(r[0]), float(r[1]), int(r[2])) for m, r in sorted(rows.items())])


class Tally:
    """Adds up one slate's rows."""

    def __init__(self):
        self._sum: Dict[str, List[float]] = {}

    def add(self, measure: str, num: float, den: float = 1.0) -> None:
        s = self._sum.setdefault(measure, [0.0, 0.0, 0])
        s[0] += num
        s[1] += den
        s[2] += 1

    def rows(self) -> Dict[str, Row]:
        return {m: (s[0], s[1], int(s[2])) for m, s in self._sum.items()}

    def add_place(self, name: str, at: Tuple[float, float]) -> None:
        """One result's place in his DraftKings spread: every measure of SPREAD, and the ten bars."""
        for key, _label, lo, hi, _target, _levels in SPREAD:
            self.add("spread.%s.%s" % (name, key), part_inside(at, lo, hi))
        self.add_tenths(name, at)

    def add_tenths(self, name: str, at: Tuple[float, float]) -> None:
        for i in range(10):
            self.add("tenth.%s.%d" % (name, i), part_inside(at, i / 10, (i + 1) / 10))

    def add_part(self, src: str, part: str, spread: np.ndarray, actual: float) -> None:
        """One stat's (or his minutes') result on its simulated spread."""
        at = place(spread, actual)
        self.add("stats.%s.%s" % (src, part), part_inside(at, 0.1, 0.9))
        self.add_tenths("%s.%s" % (src, part), at)


# --------------------------------------------------------------------------- scoring a spread, both sports
def _size(points: float) -> str:
    low = 10 * min(4, int(max(points, 0.0) // 10))
    return "%d+ points" % low if low == 40 else "%d to %d points" % (low, low + 10)


def score_player(t: Tally, src: str, position: str, spread: np.ndarray, real: float, last: Sequence[float]) -> None:
    """A real DraftKings score on the player's simulated spread. last = his last games' scores, for the simple spread."""
    at = place(spread, real)
    t.add_place(src, at)
    for group in (position, _size(float(spread.mean()))):
        t.add("groups.%s.%s" % (src, group), part_inside(at, 0.1, 0.9))
    if len(last) >= SIMPLE_MIN:
        simple = spread_score(np.array(last), real)
        t.add("score." + src, simple - spread_score(spread, real), simple)


def score_totals(t: Tally, sport: str, players: List[dict]) -> None:
    """The real points of a game's players, and of each team's players with props, on their simulated totals. players =
    everyone projected for the game (the roles in move_together need them all); real None = left out of the totals."""
    from fp.dfs import cash
    from fp.model import together
    known = [i for i, p in enumerate(players) if p["real"] is not None]
    if not known:
        return
    if all(p.get("draws") is not None for p in players):      # simulated together already (ADR 0043)
        draws = np.array([p["draws"] for p in players])
    else:
        draws = cash.player_draws(np.array([p["q"] for p in players]), N_TOTALS, np.random.default_rng(1))
        draws = together.move_together(sport, players, draws, seed=1)

    def add(name, idx):
        at = place(draws[idx].sum(axis=0), sum(players[i]["real"] for i in idx))
        t.add("total." + name, part_inside(at, 0.1, 0.9))
        t.add_tenths("total." + name, at)
    add("game", known)
    for team in sorted({p["team"] for p in players}):
        idx = [i for i in known if players[i]["team"] == team and players[i]["src"] == "props"]
        if len(idx) >= 3:
            add("team", idx)


def main(argv: List[str]) -> None:
    if argv not in (["nba"], ["nfl"], ["contests"]):
        raise SystemExit("usage: python -m fp.scorecard nba|nfl|contests")
    from fp import db, nba_db
    if argv == ["contests"]:
        from fp.dfs import contest_score
        fcon, ncon = db.connect(), nba_db.connect()
        try:
            keys = contest_score.score_due(fcon, ncon)
        finally:
            fcon.close()
            ncon.close()
        print("[ok]   contest scorecard: %s" % (", ".join(keys) or "nothing new"))
        return
    from fp.model import nba_scorecard, nfl_scorecard
    con, scorer = (nba_db.connect(), nba_scorecard) if argv == ["nba"] else (db.connect(), nfl_scorecard)
    try:
        days = scorer.score_due(con)
    finally:
        con.close()
    print("[ok]   %s scorecard: %s" % (argv[0], ", ".join(days) or "nothing new"))


if __name__ == "__main__":
    main(sys.argv[1:])
