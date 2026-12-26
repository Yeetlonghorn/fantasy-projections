"""One NFL game simulated as a whole (ADR 0048). Pure numpy; only the on/off switch at the end reads the database.

The older simulation (fp.model.simulate) draws every player by himself. Here both teams are drawn together, top down,
so every simulated game adds up the way a real one does:

  1. Scores: each team's points come from the real scores of teams with a similar implied total (fp.model.dst, the
     points a DST allows). A score is then split into the touchdowns, field goals and extra points that can make it.
  2. Touchdowns are passing or rushing ones. Pass attempts, completions, carries and yards per touch follow how the
     game went: a team that is behind passes more, one that is ahead runs more, a team that scores gains more per touch.
  3. Who did what: the team's completions, targets and carries are shared out by each player's role. Every passing
     touchdown is one of the catches, every rushing touchdown one of the carries. Yards are gained per catch and per
     carry. The quarterback's completions, yards and touchdowns are the sum of his receivers'.

It changes no projection: every share is set so that each player's average over the simulated games is the projected
one, and his catches, carries and pass attempts spread about as far as his own range says (fp.model.nfl_ranges).
How closely: ADR 0048.

A DST and a kicker keep the simulation of their own (fp.model.dst, fp.model.kicker); the game only says which of their
nights is a good one. Catches, yards or touchdowns nobody is projected for go to an unnamed teammate, who is left out.
Targets may pass the quarterback's attempts where the projections themselves do.

The numbers behind it (nfl_box_sim.json) are fitted on past seasons by research/nfl_box_sim/fit.py.

    python -m fp.model.nfl_box_sim          is it on?
    python -m fp.model.nfl_box_sim off      from the next run on, simulate every player by himself again (or: on)
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import zlib
from functools import lru_cache
from math import comb, factorial
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import special

from fp.markets import PROJECTED_STATS
from fp.model import dst
from fp.model.scoring import DST_WEIGHTS, dst_points_allowed, points_draws
from fp.model.sharing import ROUNDS, TINY, share_out, weights
from fp.model.simulate import volume_and_shape

SETTING = "nfl_whole_games"                     # app_settings: 'on' or 'off'. No row = on
PARAMS_PATH = Path(__file__).with_name("nfl_box_sim.json")
MOST_TDS, MOST_RETURNS, MOST_FGS = 11, 3, 8     # in one team's game
MAX_TILT = 8.0
MAX_RATE = 0.98                                 # completions per attempt in one simulated game
LEAST_VOLUME = 0.3                              # of the usual volume, when yards per touch are worked out
LEAST = 1e-4                                    # catches or carries: fewer than this is nobody's role
TDS_OFF = 0.15                                  # a team this far off cannot be drawn whole (a pass counts twice, thrown and caught)
UNNAMED = {"rec": 1.2, "rush": 0.5}             # yards shape per touch of the unnamed teammate


@lru_cache(maxsize=1)
def params() -> Dict[str, Any]:
    return json.loads(PARAMS_PATH.read_text(encoding="utf-8"))


# ---- 1. scores and how they were made ----------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _ways(rates: Tuple[float, ...]) -> Tuple[np.ndarray, ...]:
    """Every way to make a score: (points, offensive TDs, return TDs, field goals, extra points, how likely), sorted by
    points. rates: offensive TDs, return TDs, field goals and safeties a game; extra point and 2 points per TD."""
    td, ret, fg, saf, one, two = rates
    poisson = lambda k, m: np.exp(-m) * m ** k / factorial(k)  # noqa: E731
    likely: Dict[tuple, float] = {}
    for o in range(MOST_TDS):
        for r in range(MOST_RETURNS + 1):
            t = o + r
            for f in range(MOST_FGS + 1):
                for s in (0, 1):
                    base = poisson(o, td) * poisson(r, ret) * poisson(f, fg) * (saf if s else 1 - saf)
                    for a in range(t + 1):
                        for b in range(t - a + 1):
                            way = (6 * t + a + 2 * b + 3 * f + 2 * s, o, r, f, a)
                            likely[way] = likely.get(way, 0.0) + (base * comb(t, a) * comb(t - a, b) * one ** a * two ** b
                                                                  * (1 - one - two) ** (t - a - b))
    rows = np.array([k + (v,) for k, v in sorted(likely.items())])
    return tuple(rows.T)


def _scoring(rng, score: np.ndarray, tds: float, returns: float, rates: Sequence[float]) -> Tuple[np.ndarray, ...]:
    """(offensive TDs, return TDs, field goals, extra points) [n] of each simulated score, averaging `tds` and `returns`
    as far as the scores allow."""
    pts, off, ret, fgs, extra, likely = _ways(tuple(rates))
    n_scores = int(max(pts.max(), score.max())) + 1
    group = pts.astype(int)
    p = np.bincount(score.astype(int), minlength=n_scores) / len(score)
    x, log_w, tilt = np.stack([off, ret]), np.log(likely), np.zeros(2)
    want = np.array([tds, returns])

    def shares(t):
        lw = log_w + t @ x
        top = np.full(n_scores, -np.inf)
        np.maximum.at(top, group, lw)
        w = np.exp(lw - top[group])
        return w / np.bincount(group, w, n_scores)[group]
    for _ in range(25):
        q = shares(tilt) * p[group]
        gap = want - x @ q
        if np.abs(gap).max() < 1e-6:
            break
        within = np.zeros((2, 2))
        by_score = np.stack([np.bincount(group, q * row, n_scores) for row in x])
        for i in range(2):
            for j in range(2):
                within[i, j] = (x[i] * x[j] * q).sum() - (by_score[i] * by_score[j] / np.maximum(p, TINY)).sum()
        step = np.linalg.solve(within + 1e-6 * np.eye(2), gap)
        tilt = np.clip(tilt + np.clip(step, -1.5, 1.5), -MAX_TILT, MAX_TILT)
    q = shares(tilt)
    first = np.searchsorted(group, np.arange(n_scores))
    run = np.cumsum(q)
    along = run - np.where(first[group] > 0, run[np.maximum(first[group] - 1, 0)], 0.0)     # 0 to 1 within one score
    pick = np.searchsorted(group + np.minimum(along, 1.0 - 1e-9), score + rng.random(len(score)) * (1 - 2e-9))
    pick = np.minimum(pick, np.searchsorted(group, score, side="right") - 1)
    return off[pick], ret[pick], fgs[pick], extra[pick]


def _scores(rng, chances: Sequence[np.ndarray], n: int, together: float) -> Tuple[List[np.ndarray], List[float]]:
    """([n] points per team, their averages). chances: each team's chance of scoring 0, 1, 2, ... points."""
    z = rng.standard_normal((2, n))
    z[1] = together * z[0] + np.sqrt(1 - together ** 2) * z[1]
    out, mean = [], []
    for k in (0, 1):
        pmf = np.asarray(chances[k], dtype=float)
        pmf = pmf / pmf.sum()
        out.append(np.minimum(np.searchsorted(np.cumsum(pmf), special.ndtr(z[k]) * (1 - 1e-12)), len(pmf) - 1).astype(float))
        mean.append(float(pmf @ np.arange(len(pmf))))
    return out, mean


# ---- 2. and 3. one team ------------------------------------------------------------------------------------------------
def _even(x: np.ndarray) -> np.ndarray:
    return x / max(float(x.mean()), TINY)


def _swing(effect: Sequence[float], went: np.ndarray, volume: Optional[np.ndarray] = None) -> np.ndarray:
    """[n] multipliers averaging 1: how the game went (`went`: both scores, passing and rushing touchdowns) and how much
    more than usual was thrown, caught or run (more of it, less each time)."""
    out = np.asarray(effect[:len(went)]) @ went
    if volume is not None and volume.any():
        out = out + effect[4] * np.log(np.maximum(volume / volume.mean(), LEAST_VOLUME))
    return _even(np.exp(out - out.mean()))


def _with_luck(night: np.ndarray, z: np.ndarray, cv2: float) -> np.ndarray:
    """`night` [n] times luck with squared spread cv2, still averaging 1."""
    return _even(night * np.exp(np.sqrt(np.log1p(max(cv2, 0.0))) * z))


def _shares(rng, target: np.ndarray, total: np.ndarray, cv2: np.ndarray) -> np.ndarray:
    """[players, n] weights whose shares of `total` average each player's target, and whose night-to-night swings give
    him the spread of a count with this target and squared spread cv2 beyond pure luck. The team's own swings are part
    of that; a player steadier than his team (a quarterback's runs) moves less with it."""
    on = target > LEAST
    weight = np.zeros((len(target), len(total)))
    if not on.any() or total.mean() <= 0:
        return weight
    want = target[on] / target[on].sum() * total.mean()
    aim = want + want ** 2 * cv2[on]
    size = np.maximum(total, 0.5) / total.mean()
    spread = max((float(total.var()) - total.mean()) / total.mean() ** 2, TINY)
    follow = np.minimum(np.sqrt(cv2[on] / spread), 1.0)[:, None]
    z = rng.standard_normal((int(on.sum()), len(total)))
    own, c = np.log1p(np.maximum(cv2[on] - spread, 0.0)), want.copy()
    steady = size ** (follow - 1)
    for k in range(ROUNDS + 2):
        w = c[:, None] * steady * np.exp(np.sqrt(own)[:, None] * z)
        p = w / w.sum(0)
        got = p * total
        now = got.mean(1)
        c = c * want / np.maximum(now, TINY)
        if k < ROUNDS:
            wide = (got * (1 - p)).mean(1) + got.var(1)
            own = np.clip(own + (follow[:, 0] >= 1) * (aim - wide) / want ** 2 * (1 - p.mean(1)), 0.0, 1.2 * np.log1p(cv2[on]))
    weight[on] = c[:, None] * steady * np.exp(np.sqrt(own)[:, None] * z)
    return weight


def _to_touches(rng, total: np.ndarray, touches: np.ndarray, target: np.ndarray) -> np.ndarray:
    """[players, n] touchdowns adding up to total [n]: each is one of the touches [players, n], and each player's average
    is his target."""
    if target.sum() <= 0 or not total.any():
        return np.zeros_like(touches)
    want = target / target.sum() * total.mean()
    c = target / np.maximum(touches.mean(1), TINY) * (touches.mean(1) > 0)
    luck = rng.random((int(total.max()), touches.shape[1]))
    got = np.zeros_like(touches)
    for _ in range(ROUNDS):
        got = np.zeros_like(touches)
        for j, u in enumerate(luck):
            live = np.flatnonzero(total > j)
            run = np.cumsum(c[:, None] * (touches[:, live] - got[:, live]), axis=0)
            who = (u[live] * run[-1] < run).argmax(0)
            some = run[-1] > 0
            got[who[some], live[some]] += 1
        now = got.mean(1)
        c = c * np.where(now > 0, want / np.maximum(now, TINY), 1.0)
    return got


def _yards(rng, mean: np.ndarray, touches: np.ndarray, shape: np.ndarray, night: np.ndarray, tds: np.ndarray,
           per_td: float) -> np.ndarray:
    """[players, n] yards averaging each player's mean: gamma per touch, more on a good team night and with a touchdown."""
    base = touches * night * np.exp(per_td * tds)
    usual = base.mean(1)
    spread = float(night.var())
    out = np.zeros_like(touches)
    for i in range(len(mean)):
        if mean[i] <= 0:
            continue
        if usual[i] <= 0:           # yards without a single touch: nothing to build them from
            out[i] = mean[i]
            continue
        k = 1 / max(1 / shape[i] - touches[i].mean() * spread, 0.2 / shape[i])     # his range includes the team's nights
        gained = rng.gamma(np.maximum(touches[i] * k, TINY)) / k
        out[i] = np.where(touches[i] > 0, gained * night * np.exp(per_td * tds[i]) * mean[i] / usual[i], 0.0)
    return out


class _Team:
    """What the projections say about one team."""

    def __init__(self, team: dict):
        self.players = team["players"]
        self.mean = {s: np.array([max(float(p["means"].get(s) or 0.0), 0.0) for p in self.players]) for s in PROJECTED_STATS}
        m = self.mean
        passers = np.flatnonzero(m["pass_att"] + m["pass_cmp"] + m["pass_yds"] + m["pass_tds"] > 0)
        if len(passers) > 1:
            raise ValueError("%s: two projected passers" % team.get("team"))
        self.passer = int(passers[0]) if len(passers) else None
        # the team's passing: the quarterback's, or his receivers' where theirs add up to more
        self.total = {}
        for whole, part in (("pass_cmp", "rec"), ("pass_yds", "rec_yds"), ("pass_tds", "rec_tds")):
            self.total[whole] = max(float(m[whole].sum()), float(m[part].sum()))
            m[part] = np.append(m[part], self.total[whole] - m[part].sum())             # the unnamed teammate
        self.total["pass_att"] = max(float(m["pass_att"].sum()), self.total["pass_cmp"] / 0.9)
        self.total["pass_int"] = float(m["pass_int"].sum())
        for s in ("targets", "rush_att", "rush_yds", "rush_tds"):
            m[s] = np.append(m[s], 0.0)
        m["targets"][-1] = m["rec"][-1]
        self.tds = self.total["pass_tds"] + float(m["rush_tds"].sum())
        self.cv2, self.shape = {}, {}
        for g, s in (("rec", "rec"), ("rush", "rush_att")):
            of = [volume_and_shape(p.get("ranges"), g, float(m[s][i])) for i, p in enumerate(self.players)]
            self.cv2[g] = np.array([1 / size if m[s][i] > 0 else 0.0 for i, (size, _) in enumerate(of)] + [0.0])
            self.shape[g] = np.array([shape for _, shape in of] + [UNNAMED[g]])
        qb = None if self.passer is None else self.players[self.passer].get("ranges")
        self.pass_cv2 = 1 / volume_and_shape(qb, "pass", self.total["pass_att"])[0] if self.total["pass_att"] > 0 else 0.0


def _play(rng, t: _Team, tds: np.ndarray, went: np.ndarray, z: np.ndarray, par: Dict[str, Any]) -> Tuple[List[dict], Dict[str, np.ndarray]]:
    """(one team's stats per player, the team's own). went: [2, n] both scores against their averages, in tens."""
    n, m, tot = len(tds), t.mean, t.total
    share = tot["pass_tds"] / t.tds if t.tds > 0 else 0.0
    if 0 < share < 1:
        k = 1 / par["pass_share"] - 1
        share = rng.beta(share * k, (1 - share) * k, n)
    pass_td = rng.binomial(tds.astype(np.int64), share).astype(float)
    rush_td = tds - pass_td
    went = np.vstack([went, pass_td - pass_td.mean(), rush_td - rush_td.mean()])
    effect = par["effect"]

    # passing: attempts, completions, who caught them and who else was thrown at
    night = _swing(effect["pass_att"], went)
    night = _with_luck(night, z[0], t.pass_cv2 - float(night.var()))        # his range includes how games go
    att = np.maximum(rng.poisson(tot["pass_att"] * night).astype(float), pass_td)
    good = _swing(effect["pass_cmp"], went, att)
    rate = tot["pass_cmp"] / max(float((att * good).mean()), TINY)
    for _ in range(3):
        rate *= tot["pass_cmp"] / max(float((att * np.minimum(rate * good, MAX_RATE)).mean()), TINY)
    cmp_ = np.maximum(rng.binomial(att.astype(np.int64), np.minimum(rate * good, MAX_RATE)).astype(float), pass_td)
    roles = _shares(rng, m["rec"], cmp_, t.cv2["rec"])
    rec = share_out(rng, cmp_, roles)
    missed = np.maximum(m["targets"] - m["rec"], 0.0)
    thrown = att - cmp_
    ratio = missed.sum() / max(float(thrown.mean()), TINY)
    over = rng.binomial((thrown * np.ceil(ratio)).astype(np.int64), min(ratio / max(np.ceil(ratio), 1.0), 1.0)).astype(float)
    roles[~roles.any(1)] = 1.0                  # thrown at, never catching: no swings known
    targets = rec + share_out(rng, over, weights(missed, over, np.ones_like(roles), roles))
    rec_td = _to_touches(rng, pass_td, rec, m["rec_tds"])
    rec_yds = _yards(rng, m["rec_yds"], rec, t.shape["rec"], _swing(effect["rec_yds"], went, cmp_), rec_td, par["td_yards"]["rec"])

    # rushing
    runs = float(m["rush_att"].sum())
    night = _swing(effect["rush_att"], went)
    usual = float(night.var()) + par["rush_cv2"]            # how far a team's carries swing, less where a steady runner has many
    follow = float(m["rush_att"] @ np.minimum(np.sqrt(t.cv2["rush"] / usual), 1.0)) / max(runs, TINY)
    carries = rng.poisson(runs * _with_luck(night, z[1], par["rush_cv2"] * follow ** 2)).astype(float)
    carries = np.maximum(carries, rush_td) if runs > 0 else np.zeros(n)
    car = share_out(rng, carries, _shares(rng, m["rush_att"], carries, t.cv2["rush"]))
    car_td = _to_touches(rng, rush_td, car, m["rush_tds"])
    car_yds = _yards(rng, m["rush_yds"], car, t.shape["rush"], _swing(effect["rush_yds"], went, carries), car_td, par["td_yards"]["rush"])

    picks = rng.poisson(tot["pass_int"] * _even(_even(att) * _swing(effect["pass_int"], went))).astype(float)
    team = {"pass_att": att, "pass_cmp": cmp_, "pass_yds": rec_yds.sum(0), "pass_tds": pass_td, "pass_int": picks}
    out = []
    for i in range(len(t.players)):
        d = {s: np.zeros(n) for s in team}
        if i == t.passer:
            for s, x in team.items():
                his = m[s][i] / tot[s] if tot[s] > 0 else 0.0           # under 1 only where his receivers add up to more
                d[s] = x if his > 1 - 1e-9 else x * his if s == "pass_yds" else rng.binomial(x.astype(np.int64), his).astype(float)
        d.update(rush_att=car[i], rush_yds=car_yds[i], rush_tds=car_td[i], targets=targets[i], rec=rec[i],
                 rec_yds=rec_yds[i], rec_tds=rec_td[i], fumbles_lost=rng.poisson(m["fumbles_lost"][i], n).astype(float),
                 two_pt=rng.poisson(m["two_pt"][i] * _even(tds), n).astype(float))
        out.append(d)
    team["fumbles_lost"] = sum((d["fumbles_lost"] for d in out), np.zeros(n))
    return out, team


def _defense(rng, means: Dict[str, float], allowed: np.ndarray, returns: np.ndarray, went: np.ndarray, other: Dict[str, np.ndarray],
             par: Dict[str, Any]) -> np.ndarray:
    """[n] DK points of a DST in these games: the other offense's points, interceptions and fumbles, its own returns."""
    def taken(mean, theirs):
        usual = float(theirs.mean())
        if usual <= 0:
            return rng.poisson(mean, len(theirs))
        kept = rng.binomial(theirs.astype(np.int64), min(mean / usual, 1.0))
        return kept + rng.poisson(max(mean - usual, 0.0), len(theirs))
    d = {"sacks": rng.poisson(means["sacks"] * _swing(par["effect"]["sacks"], went)),
         "def_int": taken(means["def_int"], other["pass_int"]), "fum_rec": taken(means["fum_rec"], other["fumbles_lost"]),
         "def_td": returns}
    for s in ("safety", "blocked_kick"):
        d[s] = rng.poisson(means.get(s) or 0.0, len(allowed))
    return sum(w * d[s] for s, w in DST_WEIGHTS.items()) + dst_points_allowed(allowed).astype(float)


def simulate_game(teams: Sequence[dict], n: int, seed: int, par: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Both teams -> {"players": [[{stat: [n]}, ...] per team], "teams": [{"pts", "tds", "returns", "fgs", "pass_att",
    "dst", "kicks", ...} per team]}. "dst" = the DK points of the team's DST, "kicks" = 3 x field goals + extra points.

    A team: {"team", "implied" points, "players": [{"player_id", "means": {stat: average}, "ranges"}], "dst": {stat:
    average} or None, and "chances" of each score where they are saved}. ranges as from fp.model.nfl_ranges.for_player. ValueError: the team cannot be drawn this way."""
    par = params() if par is None else par
    rng = np.random.default_rng(seed)
    t = [_Team(x) for x in teams]
    chances = [x["chances"] if x.get("chances") else dst.points_allowed_pmf(float(x["implied"])) for x in teams]
    pts, usual = _scores(rng, chances, n, par["scores"])
    z = np.linalg.cholesky(np.array(par["luck"])) @ rng.standard_normal((4, n))
    made, players, side = [], [], []
    for k in (0, 1):
        returns = float((teams[k].get("dst") or {}).get("def_td", par["ways"][1]))
        made.append(_scoring(rng, pts[k], t[k].tds, returns, par["ways"]))
    went = [np.stack([(pts[j] - usual[j]) / 10 for j in order]) for order in ((0, 1), (1, 0))]
    for k in (0, 1):
        got, team = _play(rng, t[k], made[k][0], went[k], z[2 * k:2 * k + 2], par)
        players.append(got)
        side.append(dict(team, pts=pts[k], tds=made[k][0], returns=made[k][1], fgs=made[k][2],
                         kicks=3 * made[k][2] + made[k][3]))
    for k in (0, 1):
        side[k]["dst"] = _defense(rng, teams[k]["dst"], pts[1 - k], made[k][1], went[1 - k], side[1 - k], par) \
            if teams[k].get("dst") else np.zeros(n)
    return {"players": players, "teams": side}


# ---- the same game again later (Cash %, league points, the scorecard) ---------------------------------------------------
def pack(teams: Sequence[dict], seed: int, par: Optional[Dict[str, Any]] = None) -> bytes:
    """What simulate_game needs, small enough to save with every run. The run draws its own games from this too
    (`redraw`), so that they can be drawn again exactly."""
    def short(x):
        if isinstance(x, dict):
            return {k: short(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [short(v) for v in x]
        return float("%.6g" % x) if isinstance(x, float) else x
    # the chances of each score are saved too: fitting the DST numbers again must not change a saved game
    teams = [dict(t, chances=[round(float(x), 7) for x in dst.points_allowed_pmf(float(t["implied"]))]) for t in teams]
    game = {"teams": short(teams), "seed": seed, "params": params() if par is None else par}
    return zlib.compress(json.dumps(game, sort_keys=True).encode("utf-8"), 9)


def redraw(blob: bytes, n: int, seed: int = 0) -> Tuple[List[dict], Dict[str, Any]]:
    """(the teams, simulate_game's result) of a saved game. seed 0 and the run's n = the very games the run drew."""
    g = json.loads(zlib.decompress(blob).decode("utf-8"))
    return g["teams"], simulate_game(g["teams"], n, (g["seed"] + seed) % 2 ** 32, g["params"])


def player_games(blob: bytes, n: int, seed: int = 0) -> Tuple[Dict[str, Dict[str, np.ndarray]], Dict[str, np.ndarray]]:
    """({player_id: his simulated stats}, {player_id of a DST or kicker: how good each of these games was for him}).
    Column k is the same game for everybody."""
    teams, res = redraw(blob, n, seed)
    players = {p["player_id"]: d for t, rows in zip(teams, res["players"]) for p, d in zip(t["players"], rows)}
    others = {}
    for t, side in zip(teams, res["teams"]):
        if t.get("dst"):
            others[t["team"]] = side["dst"]
        if t.get("kicker"):
            others[t["kicker"]] = side["kicks"]
    return players, others


def new_games(teams: Sequence[dict], seed: int, n: int) -> Tuple[bytes, Dict[str, Dict[str, np.ndarray]]]:
    """(what to save, {player_id: his simulated stats}) for a projection run. ValueError: these projections cannot be
    drawn as one game, because a team has two passers or its touchdowns do not go with its points."""
    blob = pack(teams, seed)
    players = player_games(blob, n)[0]
    for t in teams:
        want, got = (sum(x) for x in zip((0.0, 0.0), *(
            (float(p["means"].get(s) or 0.0), float(players[p["player_id"]][s].mean()))
            for p in t["players"] for s in ("rush_tds", "rec_tds", "pass_tds"))))
        if abs(got - want) > TDS_OFF:
            raise ValueError("%s: its projected touchdowns do not go with its points" % t["team"])
    return blob, players


def dk_points(blob: bytes, n: int, seed: int) -> Dict[str, np.ndarray]:
    """{player_id: [n] DK points} of a saved game, n new simulated games."""
    players, others = player_games(blob, n, seed)
    return dict({pid: points_draws(d, "dk") for pid, d in players.items()}, **others)


def in_order_of(values: np.ndarray, nights: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """The same values, the best one in the game with the best `nights`; equal nights in random order."""
    out = np.empty_like(values, dtype=float)
    out[np.lexsort((rng.random(len(nights)), nights))] = np.sort(values)
    return out


# ---- the switch --------------------------------------------------------------------------------------------------------
def is_on(con: sqlite3.Connection) -> bool:
    r = con.execute("SELECT value FROM app_settings WHERE key=?", (SETTING,)).fetchone()
    return r is None or r[0] != "off"


def main(argv: Optional[List[str]] = None) -> int:
    from fp import db
    ap = argparse.ArgumentParser(description="NFL games simulated whole (ADR 0048)")
    ap.add_argument("value", nargs="?", choices=("on", "off"))
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    con = db.connect(a.db)
    try:
        if a.value is not None:
            with con:
                con.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)", (SETTING, a.value))
        print("NFL games simulated whole: " + ("on" if is_on(con) else "off, every player by himself"))
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
