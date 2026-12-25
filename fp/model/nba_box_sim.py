"""One NBA game simulated as a whole box score (ADR 0043). Pure numpy, no database.

The older simulation (fp.model.nba_simulate.simulate_player) draws every player by himself. Here both teams are drawn
together, top down, so every simulated game adds up the way a real box score does:

  1. Possessions: one pace for both teams. Each possession ends in a made or missed 2 or 3, a trip to the line or a
     turnover; an offensive rebound gives another try. That gives both final scores. A tie goes to overtime.
  2. Minutes: 240 a team (+25 an overtime) in every game. Lopsided scores sit the regulars and let in players who may
     not play. Every other swing is taken from, or given to, teammates by how unsure their own minutes are.
  3. Who did what: the team's made shots, trips, turnovers and rebounds are shared out by each player's role and the
     minutes he got in that game. Assists come from teammates' made shots, rebounds from missed shots, steals from the
     opponent's turnovers, blocks from the opponent's missed twos.

It changes no projection: every weight is set so each player's average minutes and stats over the simulated games equal
the projected ones, and his minutes spread as far as his own range says (fp.model.nba_ranges, nba_play_chance).

Where a team's projections cannot add up (more projected minutes than 241.5, more rebounds than misses), minutes keep
adding up to the projected sum, and shots are missed more often until there are enough. Minutes nobody is projected for
go to an unnamed, average teammate, who is left out of the result.

The numbers behind it (setting `box_sim`, nba_db.DEFAULT_BOX_SIM) are measured on past box scores, see ADR 0043.
"""
from __future__ import annotations

import json
import zlib
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
from scipy import special

from fp import nba_db
from fp.model.nba_minutes import position_groups
from fp.model.nba_simulate import dk_draws

PARAMS = nba_db.DEFAULT_BOX_SIM
STATS = ("pts", "fg3m", "reb", "ast", "stl", "blk", "tov")
REGULATION, OVERTIME = 240.0, 25.0
PERIODS = 8                     # stretches of regulation, for the team behind to catch up in
EXPECTED = 241.5                # nba_minutes.TEAM_MINUTES: 240 and the average overtime
MAX_MINUTES = 48.0
MAX_REBOUNDED = 0.95            # of all missed shots, at most this share is somebody's rebound
MOST_THREES = 0.9
ROUNDS = 6                      # passes to bring averages onto the projected ones
_TINY = 1e-12
# per minute, for the unnamed teammate: league averages 2023-24 to 2026-27
UNNAMED = {"pts": 0.472, "fg3m": 0.055, "reb": 0.181, "ast": 0.110, "stl": 0.033, "blk": 0.020, "tov": 0.056}


def _share_out(rng: np.random.Generator, total: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """[players, n] counts adding up to total [n], by weight [players, n]."""
    s = weight.sum(0)
    p = (weight / np.maximum(s, _TINY)).T
    out = rng.multinomial(np.where(s > 0, total, 0).astype(np.int64), p).T
    return out.astype(float)


def _weights(target: np.ndarray, total: np.ndarray, minutes: np.ndarray, form: np.ndarray) -> np.ndarray:
    """[players, n] weights whose shares of `total` average out to each player's target."""
    base = minutes * form
    if target.sum() <= 0:
        return np.zeros_like(base)
    want = target / target.sum() * total.mean()
    c = np.where(base.mean(1) > 0, target / np.maximum(base.mean(1), _TINY), 0.0)
    for _ in range(ROUNDS):
        w = c[:, None] * base
        got = (w * (total / np.maximum(w.sum(0), _TINY))).mean(1)
        c = c * np.where(got > 0, want / np.maximum(got, _TINY), 0.0)
    return c[:, None] * base


class _Team:
    """What the projections say about one team."""

    def __init__(self, players: Sequence[dict], params: Dict[str, Any]):
        self.players = players
        mean = {s: np.array([max(float(p["means"].get(s) or 0.0), 0.0) for p in players]) for s in STATS}
        free = np.array([float(p.get("free_share", 0.158)) for p in players])
        three = np.array([float(p.get("three_share", 0.346)) for p in players])
        # threes: his own average, unless they alone would pass his points (as in fp.model.nba_shots)
        fg3 = np.where(3 * mean["fg3m"] <= MOST_THREES * mean["pts"], mean["fg3m"], MOST_THREES * mean["pts"] / 3)
        rest = mean["pts"] - 3 * fg3
        ft = rest * np.minimum(free / np.maximum(1 - three, 1e-9), 1.0)
        share = np.array([sum(params["oreb_share"][g] * f for g, f in position_groups(p.get("position")).items())
                          for p in players])
        self.two, self.three, self.ft = (rest - ft) / 2, fg3, ft
        self.oreb, self.dreb = mean["reb"] * share, mean["reb"] * (1 - share)
        self.ast, self.stl, self.blk, self.tov = mean["ast"], mean["stl"], mean["blk"], mean["tov"]
        self.miss2 = self.two.sum() * (1 / params["two_pct"] - 1)
        self.miss3 = self.three.sum() * (1 / params["three_pct"] - 1)

    def set_misses(self, other_dreb: float) -> None:
        """Enough misses for every projected rebound of them."""
        have, need = self.miss2 + self.miss3, (self.oreb.sum() + other_dreb) / MAX_REBOUNDED
        if need > 0 and have <= 0:
            self.miss2 = need
        elif have < need:
            self.miss2, self.miss3 = self.miss2 * need / have, self.miss3 * need / have

    def events(self, ft_pct: float) -> np.ndarray:
        """Expected made 2, missed 2, made 3, missed 3, trips with 2, 1 and 0 made, turnovers."""
        trips = self.ft.sum() / (2 * ft_pct)
        return np.array([self.two.sum(), self.miss2, self.three.sum(), self.miss3, trips * ft_pct ** 2,
                         trips * 2 * ft_pct * (1 - ft_pct), trips * (1 - ft_pct) ** 2, self.tov.sum()])


_POINTS = np.array([2, 0, 3, 0, 2, 1, 0, 0])


_MADE, _MISSED = [0, 2], [1, 3]


def _tilted(p: np.ndarray, lift: np.ndarray) -> np.ndarray:
    """[n, 8] event chances with made shots scaled by 1 + lift [n], taken from (or given to) the misses."""
    made, missed = p[_MADE].sum(), p[_MISSED].sum()
    out = np.tile(p, (len(lift), 1))
    if made <= 0 or missed <= 0:
        return out
    lift = np.clip(lift, -0.5, 0.5 * missed / made)
    out[:, _MADE] *= (1 + lift)[:, None]
    out[:, _MISSED] *= (1 - lift * made / missed)[:, None]
    return out


def _possessions(rng, count: np.ndarray, p: np.ndarray, p_oreb: float) -> tuple:
    """([n, 8] events, [n] offensive rebounds) of `count` [n] possessions with event chances p [n, 8]."""
    out, oreb = np.zeros((len(count), 8), dtype=np.int64), np.zeros(len(count), dtype=np.int64)
    while count.any():
        e = rng.multinomial(count, p)
        out += e
        count = rng.binomial(e[:, 1] + e[:, 3], p_oreb)
        oreb += count
    return out, oreb


def _final_scores(rng, teams: List[_Team], n: int, params: Dict[str, Any]) -> tuple:
    """(events per team, offensive rebounds per team, overtimes [n], margin [n])."""
    pace = np.exp(rng.normal(0.0, params["pace_sd"], n) - params["pace_sd"] ** 2 / 2)
    probs, p_oreb, base = [], [], []
    for t in teams:
        e = t.events(params["ft_pct"])
        misses = e[1] + e[3]
        probs.append(e / e.sum() if e.sum() > 0 else np.eye(8)[7])
        p_oreb.append(min(t.oreb.sum() / misses, MAX_REBOUNDED) if misses > 0 else 0.0)
        own = np.exp(rng.normal(0.0, params["own_pace_sd"], n) - params["own_pace_sd"] ** 2 / 2)
        base.append(max(e.sum() - t.oreb.sum(), 0.0) * REGULATION / EXPECTED * pace * own)

    usual = (probs[0] @ _POINTS * base[0].mean() - probs[1] @ _POINTS * base[1].mean())

    def play(size, live, lead):
        """One stretch; lead [n]: how far team 0 is ahead of what the projections expect by now."""
        parts = []
        for k in range(2):
            x = base[k] * size
            count = np.where(live, np.floor(x) + (rng.random(n) < x % 1), 0).astype(np.int64)
            parts.append(_possessions(rng, count, _tilted(probs[k], (lead if k else -lead) * params["catch_up"]), p_oreb[k]))
        return parts
    add = lambda a, b: [(x[0] + y[0], x[1] + y[1]) for x, y in zip(a, b)]  # noqa: E731
    everyone, lead = np.ones(n, dtype=bool), np.zeros(n)
    total = play(1.0 / PERIODS, everyone, lead)
    for q in range(1, PERIODS):
        lead = (total[0][0] - total[1][0]) @ _POINTS - usual * q / PERIODS
        total = add(total, play(1.0 / PERIODS, everyone, lead))
    margin = (total[0][0] - total[1][0]) @ _POINTS
    overtimes = np.zeros(n)
    if all(t.two.sum() + t.three.sum() > 0 for t in teams):
        # real games are level after 48 minutes more often than luck alone gives: some within 2 points count as level
        level = (margin == 0) | ((np.abs(margin) <= 2) & (rng.random(n) < params["late_tie"]))
        while level.any() and overtimes.max() < 6:
            live = level
            overtimes += live
            total = add(total, play(OVERTIME / REGULATION, live, np.zeros(n)))
            margin = (total[0][0] - total[1][0]) @ _POINTS
            level = live & (margin == 0)
    return [t[0].astype(float) for t in total], [t[1].astype(float) for t in total], overtimes, margin


def _tie(raw: np.ndarray, give: np.ndarray, total: np.ndarray, top: np.ndarray) -> np.ndarray:
    """raw [players, n] moved so each column adds up to total [n], each by his share of `give`, within 0.2 and top."""
    on = give > 0
    m = np.where(on, np.clip(raw, 0.2, top), 0.0)
    for _ in range(8):
        gap = total - m.sum(0)
        if np.abs(gap).max() < 1e-6:
            break
        room = np.where(gap > 0, m < top - 1e-9, m > 0.2 + 1e-9) & on
        g = np.where(room, give, 0.0)
        m = np.where(on, np.clip(m + g * (gap / np.maximum(g.sum(0), _TINY)), 0.2, top), 0.0)
    return m


def _has_minutes(p: dict) -> bool:
    return bool(p.get("split")) or (p.get("minutes") or 0) > 0


def _with_unnamed(players: Sequence[dict]) -> List[dict]:
    """The team, plus an average teammate for the minutes nobody is projected for."""
    planned = sum((p["split"]["minutes"] * p["split"]["chance"] if p.get("split") else p.get("minutes") or 0.0)
                  for p in players)
    spare = EXPECTED - planned
    if not players or spare < 0.5:
        return list(players)
    return list(players) + [{"unnamed": True, "means": {s: v * spare for s, v in UNNAMED.items()}, "minutes": spare,
                             "minutes_sd": 6.0 * np.sqrt(spare / 20.0)}]


def _minutes(rng, players: Sequence[dict], overtimes: np.ndarray, margin: np.ndarray, params: Dict[str, Any]) -> np.ndarray:
    """[players, n]. A player: {"minutes", "minutes_sd"} or, with a chance not to play, {"split": {"chance",
    "minutes" (if he plays), "variance"}}. No minutes: his row is all 1 (stats without minutes)."""
    n = len(margin)
    known = [i for i, p in enumerate(players) if _has_minutes(p)]
    out = np.ones((len(players), n))
    if not known:
        return out
    k = len(known)
    mean, sd, chance = np.zeros(k), np.zeros(k), np.ones(k)
    for j, i in enumerate(known):
        s = players[i].get("split")
        mean[j], sd[j], chance[j] = ((s["minutes"], np.sqrt(s["variance"]), s["chance"]) if s else
                                     (players[i]["minutes"], players[i]["minutes_sd"], 1.0))
    planned = float((mean * chance).sum())
    size = np.abs(margin)
    # who gets in: the more lopsided, the likelier
    place = np.empty(n)
    place[np.lexsort((rng.random(n), size))] = special.ndtri((np.arange(n) + 0.5) / n)
    lo, hi = params["enter"]
    rho = np.clip(lo + (chance - 0.4) / 0.4 * (hi - lo), min(lo, hi), max(lo, hi))[:, None]
    luck = rho * place + np.sqrt(1 - rho ** 2) * rng.standard_normal((k, n))
    on = np.zeros((k, n), dtype=bool)
    for j in range(k):
        on[j, np.argsort(-luck[j], kind="stable")[:max(int(round(chance[j] * n)), 1)]] = True
    regular = np.clip((mean - 18.0) / 12.0, 0.0, 1.0)[:, None]
    past = np.maximum(size - 8.0, 0.0)
    script = -params["blowout"] * regular * (past - past.mean()) + 5.0 * np.minimum(mean / 34.0, 1.0)[:, None] * overtimes
    swing = rng.standard_normal((k, n)) * sd[:, None]
    top = MAX_MINUTES + 5.0 * overtimes * np.ones((k, 1))
    top[[bool(players[i].get("unnamed")) for i in known]] = np.inf
    minutes = REGULATION + OVERTIME * overtimes
    total = minutes * planned / minutes.mean()
    give = np.where(on, np.maximum(sd, 0.5)[:, None] ** 2, 0.0)
    shift, stretch = mean.copy(), np.ones(k)
    count = np.maximum(on.sum(1), 1)
    for _ in range(2 * ROUNDS):
        m = _tie(shift[:, None] + stretch[:, None] * swing + script, give, total, top)
        now = m.sum(1) / count
        spread = np.sqrt(np.maximum((m ** 2).sum(1) / count - now ** 2, 0.0))
        shift += mean - now
        stretch *= np.clip(sd / np.maximum(spread, 0.1), 0.5, 2.0)
        stretch = np.clip(stretch, 0.0, 3.0)
    m = _tie(shift[:, None] + stretch[:, None] * swing + script, give, total, top)
    out[known] = m
    return out


def simulate_game(teams: Sequence[Sequence[dict]], n: int, seed: int, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Both teams' players -> {"players": [[{"minutes": [n] or None, stat: [n]}, ...] per team], "overtimes": [n],
    "teams": [{"pts", "misses", "tov", "made", "oreb"}, ...]} (team totals include the unnamed teammate).

    A player: {"means": {stat: average}, "minutes", "minutes_sd", "split" or None, "position", "three_share",
    "free_share"}. Stats without an average are left out of his result."""
    params = PARAMS if params is None else params
    rng = np.random.default_rng(seed)
    t = [_Team(_with_unnamed(p), params) for p in teams]
    for k in range(2):
        t[k].set_misses(t[1 - k].dreb.sum())
    events, oreb, overtimes, margin = _final_scores(rng, t, n, params)
    result: Dict[str, Any] = {"players": [], "overtimes": overtimes, "teams": []}
    for k in range(2):
        me, e, other, oe = t[k], events[k], t[1 - k], events[1 - k]
        size = len(me.players)
        if not size:
            result["players"].append([])
            result["teams"].append({})
            continue
        m = _minutes(rng, me.players, overtimes, -margin if k else margin, params)
        swing = lambda cv: rng.gamma(1 / cv ** 2, cv ** 2, (size, n)) if cv > 0 else np.ones((size, n))  # noqa: E731
        active = swing(params["active"])
        form = {name: swing(cv) * (active ** params["active_shots"] if name == "shots" else
                                   1.0 if name in ("fg3m", "ftm") else active) for name, cv in sorted(params["form"].items())}   # sorted: saved settings come back in another order

        def give(total, target, night):
            return _share_out(rng, total, _weights(target, total, m, night * np.ones((size, n))))
        two = give(e[:, 0], me.two, form["shots"])
        three = give(e[:, 2], me.three, form["shots"] * form["fg3m"])
        line = _weights(me.ft, 2 * e[:, 4] + e[:, 5], m, form["shots"] * form["ftm"] * np.ones((size, n)))
        ft = 2 * _share_out(rng, e[:, 4], line) + _share_out(rng, e[:, 5], line)
        made = two + three
        # assists: teammates' makes only
        rate = np.array(params["assisted"])
        expected = rate @ np.array([me.two.sum(), me.three.sum()])
        rate = np.minimum(rate * (me.ast.sum() / expected if expected > 0 else 0.0), 0.98)
        dished = rng.binomial(e[:, 0].astype(int), rate[0]) + rng.binomial(e[:, 2].astype(int), rate[1])
        others = 1 - made / np.maximum(made.sum(0), 1.0)
        ast = np.minimum(give(dished, me.ast, form["ast"] * others), made.sum(0) - made)
        # rebounds, steals and blocks: of the other team's misses and turnovers
        left = oe[:, 1] + oe[:, 3] - oreb[1 - k]
        open_ = other.miss2 + other.miss3 - other.oreb.sum()
        taken = lambda count, share, of: rng.binomial(count.astype(int), min(share / of, 1.0) if of > 0 else 0.0)  # noqa: E731
        reb = give(oreb[k], me.oreb, form["reb"]) + give(taken(left, me.dreb.sum(), open_), me.dreb, form["reb"])
        stl = give(taken(oe[:, 7], me.stl.sum(), other.tov.sum()), me.stl, form["stl"])
        blk = give(taken(oe[:, 1], me.blk.sum(), other.miss2), me.blk, form["blk"])
        tov = give(e[:, 7], me.tov, form["tov"])
        stats = {"pts": 2 * two + 3 * three + ft, "fg3m": three, "reb": reb, "ast": ast, "stl": stl, "blk": blk, "tov": tov}
        result["players"].append([
            dict({s: stats[s][i] for s in STATS if s in p["means"]},
                 minutes=m[i] if _has_minutes(p) else None)
            for i, p in enumerate(me.players) if not p.get("unnamed")])
        result["teams"].append({"pts": e @ _POINTS, "misses": e[:, 1] + e[:, 3], "made": e[:, 0] + e[:, 2],
                                "tov": e[:, 7], "oreb": oreb[k]})
    return result


# ---- the same game again later (Cash %) --------------------------------------------------------------------------------
def pack(teams: Sequence[Sequence[dict]], seed: int, params: Dict[str, Any]) -> bytes:
    """What simulate_game needs, small enough to save with every run."""
    short = lambda x: float("%.5g" % x) if isinstance(x, float) else x  # noqa: E731
    slim = [[{k: {a: short(b) for a, b in v.items()} if isinstance(v, dict) else short(v) for k, v in p.items()}
             for p in team] for team in teams]
    return zlib.compress(json.dumps({"teams": slim, "seed": seed, "params": params}).encode("utf-8"), 9)


def dk_points(blob: bytes, n: int, seed: int) -> Dict[str, np.ndarray]:
    """{player_id: [n] DK points} of a saved game, n new simulated games: column k is the same game for everybody."""
    g = json.loads(zlib.decompress(blob).decode("utf-8"))
    res = simulate_game(g["teams"], n, (g["seed"] + seed) % 2 ** 32, g["params"])
    return {p["player_id"]: dk_draws({s: x for s, x in d.items() if s != "minutes"}, n)[0]
            for team, rows in zip(g["teams"], res["players"]) for p, d in zip(team, rows)}
