"""NBA minutes before the props are up (ADR 0045, setting `early_minutes`, needs `fill_fit`).

The fill (ADR 0031, 0032) was fitted on players who never get props. Until the props come out the site also used it for
regulars, and missed them by more than a plain average of the last games. This model is fitted on ALL players. It gives
the expected minutes (games he never enters count as 0) of the players without props on a team with fewer than
`under_props` players with a single-stat prop. Everyone else keeps his minutes: players with props (ADR 0015) and the
bench of a team whose props are up.

  1. inputs(): 60 numbers per available player, all known before the tip: his recent minutes at several speeds, his role,
     who is out tonight against who was out lately, how good both teams are, rest. Only games before the game day.
  2. Trees: 450 boosted trees, fitted by fp.model.nba_early_minutes_fit with LightGBM and saved as plain arrays
     (nba_early_minutes_<name>_tip.npz and _morning.npz). The site reads them with numpy; it never needs LightGBM.
     _tip was fitted knowing who starts and who is out, and is used once the team's lineup is confirmed. _morning was
     fitted on guessed starters, with that day's late scratches still in the pool, and is used until then.
  3. share_out(): the model's minutes moved to 241.5 minus the prop players' minutes, players with middling minutes most.
     A player without a single game this season or last has nothing to go by and keeps the fill's number.
The points fit, the chance to play and the ranges then run on these minutes as on any others.

The fill's own numbers are among the inputs. They come from the fill settings of the day the trees were fitted, stored in
the file, so refitting the fill does not change what the trees are fed.
Setting: {"model": name of the fit, "under_props": 5}; None, or a run's settings without it: the fill alone.
"""
from __future__ import annotations

import functools
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from types import MappingProxyType
from typing import Collection, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from fp import nba_db
from fp.model import nba_fill, nba_minutes, nba_play_chance

TARGET = nba_minutes.TEAM_MINUTES
MOST = 46.0                             # expected minutes: nobody averages more
STATS = ("minutes", "pts", "reb", "ast", "stl", "blk", "tov", "fga", "fta", "pf", "plus_minus")
# How good a team is, from past scores only: each game moves both teams' points by RATE of the surprise, the home team
# is HOME better, and CARRY of it is kept into the next season.
RATE, HOME, CARRY, LEAGUE_POINTS, LEAGUE_RATE = 0.06, 2.4, 0.65, 113.0, 0.005


# ---- the trees ------------------------------------------------------------------------------------------------------
class Trees(NamedTuple):
    names: Tuple[str, ...]              # inputs, in the order the trees number them
    fill: dict                          # {"fill_fit", "play_chance"}: the fill settings behind the fill inputs
    arrays: Mapping[str, np.ndarray]    # one entry per node; a leaf has feat -1 and points at itself

    def predict(self, x: Mapping[str, np.ndarray]) -> np.ndarray:
        """Expected minutes per player, before the team adds up."""
        a = self.arrays
        X = np.column_stack([np.asarray(x[n], np.float32) for n in self.names]).astype(float)
        row = np.arange(len(X))[:, None]
        at = np.repeat(a["roots"][None, :], len(X), axis=0)         # [players, trees]: the node each one stands on
        while True:
            f = a["feat"][at]
            if (f < 0).all():
                return np.clip(a["value"][at].sum(axis=1), 0.0, MOST)
            v = X[row, np.maximum(f, 0)]
            gap = np.isnan(v)
            go = np.where(gap & (a["nanzero"][at] == 0), a["dleft"][at] == 1, np.where(gap, 0.0, v) <= a["thr"][at])
            at = np.where(f < 0, at, np.where(go, a["left"][at], a["right"][at]))


def path_of(name: str, confirmed: bool) -> Path:
    return Path(__file__).with_name("nba_early_minutes_%s_%s.npz" % (name, "tip" if confirmed else "morning"))


@functools.lru_cache(maxsize=4)
def load(name: str, confirmed: bool) -> Trees:
    """The trees of a fit: for a team whose lineup is confirmed, or for one whose starters and late scratches are open."""
    with np.load(str(path_of(name, confirmed)), allow_pickle=False) as z:
        d = {k: z[k] for k in z.files}
    return Trees(tuple(str(n) for n in d.pop("names")), json.loads(str(d.pop("fill"))), MappingProxyType(d))


# ---- past games -----------------------------------------------------------------------------------------------------
class Team:
    """One team's games of one season as arrays [games, players], oldest first."""

    def __init__(self, rows: Sequence[tuple], extra: Collection[str] = (), positions: Optional[dict] = None):
        """rows = box_rows() of the team; extra = players without a row; positions beat the ones in the rows."""
        ix = {}
        for r in rows:
            ix.setdefault(r[2], len(ix))
        self.games = list(ix)
        self.days = [None] * len(ix)
        self.types = [None] * len(ix)
        self.ids = sorted({r[4] for r in rows} | set(extra))
        self.ix = {p: i for i, p in enumerate(self.ids)}
        shape = (len(ix), len(self.ids))
        a, b = np.array([ix[r[2]] for r in rows], int), np.array([self.ix[r[4]] for r in rows], int)
        self.X = {}
        for k, stat in enumerate(STATS):
            self.X[stat] = np.zeros(shape)
            self.X[stat][a, b] = [r[8 + k] for r in rows]
        self.M = self.X["minutes"]
        self.S, self.L = np.zeros(shape, bool), np.zeros(shape, bool)
        self.S[a, b] = [r[5] == 1 for r in rows]
        self.L[a, b] = True
        self.V = np.logical_or.accumulate(self.L, axis=0)      # with the team from his first box row on
        pos = {}
        for r in rows:
            self.days[ix[r[2]]], self.types[ix[r[2]]] = r[1], r[7]
            pos[r[4]] = r[6]
        pos.update({p: v for p, v in (positions or {}).items() if v})
        self.P = np.array([nba_fill.shares(pos.get(p)) for p in self.ids]).reshape(len(self.ids), 3)

    def last_starts(self, i: int, absent: np.ndarray) -> np.ndarray:
        """The guess while no lineup is posted for the team's game i: who started his own last game and is not out. More
        than five (a starter is back): the five who usually play most."""
        on = self.M[:i] > 0
        out = on.any(axis=0) & self.S[i - 1 - on[::-1].argmax(axis=0), np.arange(len(self.ids))] & ~absent
        if out.sum() > 5:
            most = np.argsort(-(nba_fill.typical(self.M[:i]) * out))[:5]
            out = np.isin(np.arange(len(out)), most)
        return out


def box_rows(con: sqlite3.Connection, where: str = "", args: Sequence = ()) -> List[tuple]:
    """(season, game_day, game_id, team, player key, starter, position, season_type, *STATS) of counted final games, in
    order; a player who did not enter has 0 everywhere he has nothing."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    return [tuple(r) for r in con.execute(
        "SELECT g.season, g.game_day, g.game_id, b.team, COALESCE(b.player_id, 'e' || b.espn_player_id), b.starter, "
        "COALESCE(p.position, b.espn_position), g.season_type, "
        "CASE WHEN b.played = 1 THEN COALESCE(b.minutes, 0) ELSE 0 END, "
        + ", ".join("COALESCE(b.%s, 0)" % s for s in STATS[1:]) +
        " FROM games g JOIN box_scores b ON b.game_id = g.game_id LEFT JOIN players p ON p.player_id = b.player_id "
        "WHERE g.status = 'final' AND g.season_type IN (" + types + ") " + where +
        " ORDER BY g.game_day, g.game_id, b.espn_player_id", tuple(args))]


def final_scores(con: sqlite3.Connection, before: str = "9999") -> List[tuple]:
    """(season, game_day, game_id, home, away, home score, away score) of the final games before the day, in order."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    return [tuple(r) for r in con.execute(
        "SELECT season, game_day, game_id, home_team, away_team, home_score, away_score FROM games WHERE status = 'final' "
        "AND season_type IN (" + types + ") AND home_score IS NOT NULL AND away_score IS NOT NULL AND game_day < ? "
        "ORDER BY game_day, game_id", (before,))]


class Strength:
    """Every team's scoring and defending, learned game by game. Ask expected() before add()ing the game."""

    def __init__(self):
        self.attack, self.defense = defaultdict(float), defaultdict(float)
        self.league, self.moved, self.season, self.day = LEAGUE_POINTS, 0.0, None, None

    def start(self, season: int, day: str) -> None:
        """Before the first question or game of a day. The league average moves only once a day is over."""
        if self.season is not None and season != self.season:
            for side in (self.attack, self.defense):
                for t in side:
                    side[t] *= CARRY
        self.season = season
        if day != self.day:
            self.league, self.moved, self.day = self.league + self.moved, 0.0, day

    def expected(self, home: str, away: str) -> Tuple[float, float]:
        """(home points, away points)."""
        return (self.league + self.attack.get(home, 0.0) - self.defense.get(away, 0.0) + HOME / 2,
                self.league + self.attack.get(away, 0.0) - self.defense.get(home, 0.0) - HOME / 2)

    def add(self, home: str, away: str, home_score: float, away_score: float) -> None:
        eh, ea = self.expected(home, away)
        dh, da = home_score - eh, away_score - ea
        self.attack[home] += RATE * dh
        self.defense[away] -= RATE * dh
        self.attack[away] += RATE * da
        self.defense[home] -= RATE * da
        self.moved += LEAGUE_RATE * (dh + da) / 2


def margins(scores: Sequence[tuple]) -> Dict[Tuple[str, str], float]:
    """{(game_id, team): points won by}."""
    out = {}
    for _s, _d, gid, h, a, hs, as_ in scores:
        out[(gid, h)], out[(gid, a)] = float(hs - as_), float(as_ - hs)
    return out


def averages(rows: Sequence[tuple]) -> Dict[str, Tuple[float, int]]:
    """{player: (mean minutes of the games he entered, how many)} of one season's box_rows()."""
    got = defaultdict(list)
    for r in rows:
        if r[8] > 0:
            got[r[4]].append(r[8])
    return {p: (float(np.mean(m)), len(m)) for p, m in got.items()}


# ---- the inputs -----------------------------------------------------------------------------------------------------
def _days(a: str, b: str) -> int:
    return int((np.datetime64(b) - np.datetime64(a)).astype(int))


def _rest(last: Optional[str], day: str) -> int:
    return 7 if last is None else min(_days(last, day), 7)


def _blowout(margin: np.ndarray) -> np.ndarray:
    """Minutes a 30-minute player loses in a game decided by this much (ADR 0031: 30+ costs a starter 4.9)."""
    return -np.clip((np.abs(margin) - 9.0) / 21.0, 0.0, 1.2) * 4.5


def game_inputs(t: Team, i: int, absent: np.ndarray, here: np.ndarray, starts: np.ndarray, idx: np.ndarray,
                game: Mapping[str, float], day: str, won_by: np.ndarray, fill: dict) -> Dict[str, np.ndarray]:
    """What the team's games before game i say about players idx (i = len(t.games): a game not in the history). absent =
    out tonight, here = with the team, starts = starts tonight, all per player of t; won_by = the margin of each earlier
    game; game = home, rest, opp_rest, margin, tot (expected margin and total points), playoff; fill = Trees.fill."""
    M, S, V, P = t.M[:i], t.S[:i], t.V[:i], t.P
    q, split = fill["fill_fit"], fill["play_chance"]
    injured = q["injured"]
    absent = absent.astype(float)
    on = M > 0
    n = on.sum(0)
    typ = np.where(n > 0, M.sum(0) / np.maximum(n, 1), 0.0)
    later = on[::-1].cumsum(0)[::-1] - on                   # games he played after this one
    age = np.arange(i - 1, -1, -1, dtype=float)
    f = {}

    def recent(half, X=M, mask=on, by_played=True):
        w = (0.5 ** ((later if by_played else age[:, None]) / half)) * mask
        s = w.sum(0)
        return np.where(s > 0, (w * X).sum(0) / np.maximum(s, 1e-12), np.nan)
    for half in (1.0, 3.0, 8.0, 25.0):
        f["ew%g" % half] = recent(half)
    # his minutes had every game been an average one: regulars sit out the end of a blowout, the deep bench plays it
    f["ewadj4"] = recent(4.0, M - _blowout(won_by[:i])[:, None] * np.clip((typ - 17.0) / 13.0, -1.0, 1.0)[None, :] * on)
    f["all3"], f["all10"] = recent(3.0, mask=V, by_played=False), recent(10.0, mask=V, by_played=False)
    f["last1"], f["last2"] = M[-1], (M[-2] if i > 1 else np.full(len(typ), np.nan))
    f["typ"], f["n"] = typ, n
    last10 = (later < 10) & on
    k = last10.sum(0)
    m10 = (M * last10).sum(0) / np.maximum(k, 1)
    f["l10"] = np.where(k > 0, m10, np.nan)
    f["sd10"] = np.where(k > 2, np.sqrt(np.maximum((M ** 2 * last10).sum(0) / np.maximum(k, 1) - m10 ** 2, 0)), np.nan)
    f["max10"] = np.where(k > 0, (M * last10).max(0), np.nan)
    for w in (5, 15):
        f["gp%d" % w] = on[-w:].mean(0)
    f["missed"] = np.where(n > 0, on[::-1].argmax(0), i)    # team games since he last played
    f["idle"] = np.array([min(_days(t.days[i - 1 - int(x)], day), 60) if c else 60 for x, c in zip(f["missed"], n)])
    f["starts"] = starts
    f["started1"] = np.where(n > 0, S[i - 1 - np.minimum(f["missed"], i - 1).astype(int), np.arange(len(typ))], 0.0)
    f["start10"] = np.where(k > 0, (S * last10).sum(0) / np.maximum(k, 1), np.nan)
    f["same_role"] = recent(6.0, mask=on & (S == starts[None, :]))
    f["n_same_role"] = (on & (S == starts[None, :])).sum(0)
    # how good he is and how he plays, slowly moving, per minute
    slow = 0.5 ** (later / 30.0) * on
    per_minute = lambda X: (slow * X).sum(0) / np.maximum((slow * M).sum(0), 20.0)  # noqa: E731
    X = {s: x[:i] for s, x in t.X.items()}
    f["dkpm"] = per_minute(X["pts"] + 1.25 * X["reb"] + 1.5 * X["ast"] + 2 * X["stl"] + 2 * X["blk"] - 0.5 * X["tov"])
    f["usg"] = per_minute(X["fga"] + 0.44 * X["fta"] + X["tov"])
    f["pfpm"], f["pmpm"], f["pf1"] = per_minute(X["pf"]), per_minute(X["plus_minus"]), X["pf"][-1]
    # who is missing tonight against who was missing lately
    want = typ * ((V[-1] | starts | (absent < 1)) & here)
    hurt = nba_fill.p_injured(typ, injured)
    fresh = 0.5 ** (age / 3.0)
    out_now = want * absent
    delta = out_now - want * ((~on * hurt[None, :] * fresh[:, None]).sum(0) / fresh.sum())
    since_last = out_now - want * ~on[-1] * hurt
    same = P @ P.T
    others = lambda x: same @ x - np.diag(same) * x  # noqa: E731         by the share of position they have in common
    f["out_now"], f["out_delta"], f["out_dlast"] = (x.sum() - x for x in (out_now, delta, since_last))
    f["out_pos"], f["dout_pos"], f["dlast_pos"] = others(out_now), others(delta), others(since_last)
    av = want * (1 - absent)
    f["avail_typ"], f["avail_pos"] = np.full(len(typ), av.sum()), others(av)
    f["better"] = (av[None, :] > av[:, None]).sum(1)
    f["better_pos"] = (same * (av[None, :] > av[:, None])).sum(1)
    f["nrot"] = np.full(len(typ), (av >= 12).sum())
    st = starts.astype(float)
    f["start_pos"], f["start_typ"] = others(st), np.full(len(typ), (typ * st).sum())
    for c in range(3):
        f["p%d" % c] = P[:, c]
    out = {name: np.asarray(v, float)[idx] for name, v in f.items()}
    # what the fill would say (ADR 0031, 0032), with nobody's props
    ft = nba_fill.features(M, V, S, P, idx, absent < 0.5, starts, injured)
    nowhere, role = np.full(len(idx), np.nan), starts[idx]
    out["base"], _ = nba_fill.baselines(q, ft, role, nowhere)
    out["base_if"], _ = nba_fill.baselines(dict(split["minutes"], injured=injured), ft, role, nowhere, True)
    w = out["base"] ** q["power"]
    out["share"] = TARGET * w / max(w.sum(), 1e-9)
    w = nba_play_chance.weight(split["minutes"], nba_play_chance.chance(split["chance"], np.minimum(out["share"], 40), role),
                               out["base_if"])
    out["share2"] = TARGET * w / max(w.sum(), 1e-9)
    for name, v in dict(game, game_no=i, absmargin=abs(game["margin"])).items():
        out[name] = np.full(len(idx), float(v))
    return out


def person_inputs(ids: Sequence[str], team: str, day: str, games: Mapping[str, Sequence[tuple]],
                  prev: Mapping[str, Tuple[float, int]]) -> Dict[str, np.ndarray]:
    """His minutes last season, for other teams this season, and in his last 10 games for anyone. games = {player:
    ((day, team, minutes), ...)} this season, oldest first, entered games only."""
    out = {k: [] for k in ("prev_m", "prev_n", "elsewhere", "simple")}
    for p in ids:
        m, n = prev.get(p, (np.nan, 0))
        past = [g for g in games.get(p, ()) if g[0] < day]
        away = [g[2] for g in past if g[1] != team]
        out["prev_m"].append(m)
        out["prev_n"].append(n)
        out["elsewhere"].append(np.mean(away) if away else np.nan)
        out["simple"].append(np.mean([g[2] for g in past[-10:]]) if past else np.nan)
    return {k: np.array(v, float) for k, v in out.items()}


def games_of(rows: Sequence[tuple]) -> Dict[str, Tuple[tuple, ...]]:
    got = defaultdict(list)
    for r in rows:
        if r[8] > 0:
            got[r[4]].append((r[1], r[3], r[8]))
    return {p: tuple(g) for p, g in got.items()}


# ---- a run ----------------------------------------------------------------------------------------------------------
class Past:
    """All that a run of the game day needs from the games before it. Shared between runs: nothing changes it."""

    def __init__(self, con: sqlite3.Connection, game_day: str):
        season = nba_db.season_of(game_day)
        rows = box_rows(con, "AND g.season = ? AND g.game_day < ?", (season, game_day))
        self.day = game_day
        self.rows: Dict[str, tuple] = {}
        for r in rows:
            self.rows.setdefault(r[3], []).append(r)
        self.rows = {t: tuple(v) for t, v in self.rows.items()}
        self.games = games_of(rows)
        self.prev = averages(box_rows(con, "AND g.season = ? AND g.game_day < ?", (season - 1, game_day)))
        scores = final_scores(con, game_day)
        self.won_by = margins(scores)
        self.strength = Strength()
        for s, day, _gid, h, a, hs, as_ in scores:
            self.strength.start(s, day)
            self.strength.add(h, a, hs, as_)
        self.strength.start(season, game_day)

    def inputs(self, team: str, opp: str, home: bool, playoff: bool, players: Collection[str], out: Collection[str],
               starters: Optional[Collection[str]], positions: dict, fill: dict) -> Tuple[List[str], Dict[str, np.ndarray]]:
        """(players in order, their inputs) of tonight's game; ([], {}) when the team has not played this season.
        players = everyone projected who can play, with props or without; out = the projected ones who are out;
        starters None = no lineup posted (Team.last_starts)."""
        if team not in self.rows or not players:
            return [], {}
        t = Team(self.rows[team], extra=set(players) | set(out), positions=positions)
        i = len(t.games)
        idx = np.array([t.ix[p] for p in sorted(players)])
        absent = np.ones(len(t.ids), bool)
        absent[idx] = False
        here = ~absent
        here[[t.ix[p] for p in out]] = True
        starts = t.last_starts(i, absent) if starters is None else np.array([p in starters for p in t.ids])
        eh, ea = self.strength.expected(*((team, opp) if home else (opp, team)))
        game = {"home": home, "rest": _rest(t.days[-1], self.day), "playoff": playoff, "tot": eh + ea,
                "opp_rest": _rest(self.rows[opp][-1][1] if opp in self.rows else None, self.day),
                "margin": eh - ea if home else ea - eh}
        won_by = np.array([self.won_by.get((g, team), 0.0) for g in t.games])
        x = game_inputs(t, i, absent, here, starts & ~absent, idx, game, self.day, won_by, fill)
        ids = [t.ids[j] for j in idx]
        return ids, dict(x, **person_inputs(ids, team, self.day, self.games, self.prev))

    def minutes(self, trees: Trees, team: str, *args) -> Dict[str, float]:
        """{player: expected minutes} of tonight's game, before the team adds up; arguments as inputs(), without fill.
        Players without a game this season or last are left out: the model has nothing to go by."""
        ids, x = self.inputs(team, *args, trees.fill)
        if not ids:
            return {}
        return {p: float(m) for p, m in zip(ids, trees.predict(x)) if p in self.games or p in self.prev}


def to_total(minutes: np.ndarray, total: float) -> np.ndarray:
    """The minutes moved so that they add up to the total: players with middling minutes move most."""
    out = np.asarray(minutes, float).copy()
    for _ in range(3):
        v = np.clip(out, 0.3, None) * np.clip(nba_minutes.MAX_MINUTES - out, 1.0, None)
        out = np.clip(out + (total - out.sum()) * v / v.sum(), 0.0, MOST)
    return out


def share_out(model: Mapping[str, float], today: Mapping[str, float], left: float) -> Dict[str, float]:
    """The rule: `left` minutes over the team's players without props. today = {player: the fill's minutes}; a player
    the model has no number for keeps that, the others take the model's, moved to add up."""
    known = sorted(p for p in today if p in model)
    if not known:
        return dict(today)
    out = {p: m for p, m in today.items() if p not in model}
    rest = to_total(np.array([model[p] for p in known]), max(0.0, left - sum(out.values())))
    out.update(zip(known, (float(m) for m in rest)))
    return out
