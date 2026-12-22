"""NBA fill baseline fitted on box scores (ADR 0031): how many minutes a player without props is expected to play, given
who is available today. Replaces team-recent minutes and the 27-minute starter floor as the weights of the team fill
(fp.model.nba_minutes). Every number is fitted by fp.model.nba_fill_fit and lives in the setting `fill_fit`.

A player's baseline = weighted mean of his minutes in the team's earlier games this season and a prior:
    b = (sum_g w_g m_g + prior_games x prior) / (sum_g w_g + prior_games)
    w_g = (1 + age / memory_games)^(-memory_decay) x exp(-sim_all D_g - sim_same S_g) x z_g
  * age = team games ago (0 = the last one). The curve falls fast, then slowly: last night counts most, and a game a
    month ago keeps a little weight, which decides when it is the one that looks like today.
  * D_g = how different the team's availability was: every teammate who played then and is missing today, or the other
    way round, adds his typical minutes / 48 x P(injured). S_g = the same, each teammate counted by the share of
    position (G/F/C) he has in common with the player.
  * z_g: only games in the role he has today (starter / bench) count; 1 when he played. A game he did not play counts
    as 0 minutes with weight 1 - P(injured).
  * P(injured) = logistic in his typical minutes: a regular who does not play was hurt, a deep reserve was not used.
    Fitted on the saved days' statuses (OUT vs available but not used).
  * prior = the fitted mean of his role among players without props; a player with minutes for another team this
    season is moved the fitted traded_share of the way to his average there.
  * typical minutes = his mean over the games he played for the team this season.
The team fill then splits the minutes left in proportion to b^power: the fitted share group_weight of it through the
position groups (the team's mix of minutes, games weighted by age and D_g), the rest over the whole team.
"""
from __future__ import annotations

import sqlite3
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from fp import nba_db
from fp.model import nba_minutes

GROUPS = nba_minutes.GROUPS
PARAMS = ("memory_games", "memory_decay", "sim_all", "sim_same", "prior_games", "prior_starter", "prior_bench",
          "traded_share", "power", "group_weight")      # plus injured = [intercept, slope]
MIN_BASELINE = 1e-3     # numerical only: keeps b^power defined; not a minutes floor


def p_injured(typical, injured: Sequence[float]):
    """Chance that a player with these typical minutes who did not play was injured, not benched."""
    return 1.0 / (1.0 + np.exp(-(injured[0] + injured[1] * np.asarray(typical, dtype=float))))


def shares(position: Optional[str]) -> np.ndarray:
    g = nba_minutes.position_groups(position)
    return np.array([g.get(x, 0.0) for x in GROUPS])


def typical(M: np.ndarray) -> np.ndarray:
    n = (M > 0).sum(axis=0)
    return np.where(n > 0, M.sum(axis=0) / np.maximum(n, 1), 0.0)


def features(M: np.ndarray, V: np.ndarray, S: np.ndarray, P: np.ndarray, pool: np.ndarray, present: np.ndarray,
             starts: np.ndarray, injured: Sequence[float]) -> Dict[str, np.ndarray]:
    """What the baseline needs from a team's earlier games (oldest first), per (game, pool player).
    M [games, players] minutes (0 = did not play), V with the team by then, S started, P [players, 3] position
    shares, pool = player indices, present [players] available today, starts [players] starts today."""
    on = M > 0
    typ = typical(M)
    pj = p_injured(typ, injured)
    diff = (on != present[None, :]) * (typ * pj / nba_minutes.MAX_MINUTES)[None, :]
    own = diff[:, pool]
    z = np.where(on[:, pool], 1.0, 1.0 - pj[pool][None, :]) * V[:, pool] * (S[:, pool] == starts[pool][None, :])
    return {"m": M[:, pool], "z": z, "age": np.arange(len(M) - 1, -1, -1, dtype=float),
            "team_diff": diff.sum(axis=1), "diff": diff.sum(axis=1)[:, None] - own,
            "same": diff @ (P @ P[pool].T) - own * (P[pool] ** 2).sum(axis=1)[None, :], "groups": M @ P}


def prior(q: dict, starts: np.ndarray, elsewhere: np.ndarray) -> np.ndarray:
    """Prior minutes; elsewhere = the player's mean minutes for other teams this season (nan = none)."""
    mu = np.where(starts, q["prior_starter"], q["prior_bench"])
    return np.where(np.isnan(elsewhere), mu, mu + q["traded_share"] * (np.nan_to_num(elsewhere) - mu))


def game_weight(q: dict, age: np.ndarray) -> np.ndarray:
    return (1.0 + age / q["memory_games"]) ** (-q["memory_decay"])


def baselines(q: dict, f: Dict[str, np.ndarray], starts: np.ndarray, elsewhere: np.ndarray,
              if_plays: bool = False) -> Tuple[np.ndarray, Dict[str, float]]:
    """(baseline minutes per pool player, {group: share of the team's minutes}) for one team. if_plays: only the games
    he entered count, none as 0 minutes (fp.model.nba_play_chance)."""
    rec = game_weight(q, f["age"])
    w = rec[:, None] * np.exp(-q["sim_all"] * f["diff"] - q["sim_same"] * f["same"]) * f["z"]
    if if_plays:
        w = w * (f["m"] > 0)
    k = q["prior_games"]
    b = ((w * f["m"]).sum(axis=0) + k * prior(q, starts, elsewhere)) / (w.sum(axis=0) + k)
    g = (rec * np.exp(-q["sim_all"] * f["team_diff"])) @ f["groups"]
    return np.maximum(b, MIN_BASELINE), nba_minutes.mix_of(dict(zip(GROUPS, (float(x) for x in g))))


class TeamHistory:
    """One team's final games of one season as arrays, oldest first (ids = our player ids, 'e<espn id>' unmatched)."""

    def __init__(self, games: List[Tuple[str, str, Dict[str, Tuple[int, float]]]], position: Dict[str, Optional[str]],
                 extra: Sequence[str] = ()):
        """games = [(game_day, game_id, {player: (started, minutes)})]; extra = players without a box row yet."""
        self.days = [g[0] for g in games]
        self.game_ids = [g[1] for g in games]
        self.ids = sorted({p for g in games for p in g[2]} | set(extra))
        self.ix = {p: i for i, p in enumerate(self.ids)}
        shape = (len(games), len(self.ids))
        self.M, self.S, self.L = np.zeros(shape), np.zeros(shape, dtype=bool), np.zeros(shape, dtype=bool)
        for i, (_d, _g, box) in enumerate(games):
            for p, (st, m) in box.items():
                j = self.ix[p]
                self.M[i, j], self.S[i, j], self.L[i, j] = m, bool(st), True
        self.V = np.logical_or.accumulate(self.L, axis=0)      # with the team from his first box row on
        self.P = np.array([shares(position.get(p)) for p in self.ids]).reshape(len(self.ids), len(GROUPS))


def box_rows(con: sqlite3.Connection, where: str = "", args: Sequence = ()) -> List[tuple]:
    """(season, game_day, game_id, team, player key, starter, minutes, position) of counted final games, in order."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    return [tuple(r) for r in con.execute(
        "SELECT g.season, g.game_day, g.game_id, b.team, COALESCE(b.player_id, 'e' || b.espn_player_id), b.starter, "
        "CASE WHEN b.played = 1 THEN COALESCE(b.minutes, 0) ELSE 0 END, COALESCE(p.position, b.espn_position) "
        "FROM games g JOIN box_scores b ON b.game_id = g.game_id LEFT JOIN players p ON p.player_id = b.player_id "
        "WHERE g.status = 'final' AND g.season_type IN (" + types + ") " + where +
        " ORDER BY g.game_day, g.game_id", tuple(args))]


def season_before(con: sqlite3.Connection, game_day: str) -> List[tuple]:
    """box_rows of the game day's season before the day."""
    return box_rows(con, "AND g.season = ? AND g.game_day < ?", (nba_db.season_of(game_day), game_day))


def played_for(rows: List[tuple], team: str) -> set:
    return {r[4] for r in rows if r[3] == team and r[6] > 0}


def elsewhere_minutes(rows: List[tuple], team: str, players: Sequence[str]) -> Dict[str, float]:
    """{player: mean minutes in the games he played for other teams this season}."""
    want, acc = set(players), {}
    for r in rows:
        if r[4] in want and r[3] != team and r[6] > 0:
            acc.setdefault(r[4], []).append(r[6])
    return {p: sum(v) / len(v) for p, v in acc.items()}


def team_today(rows: List[tuple], team: str, pool: Sequence[str], available: set, starters: Optional[set],
               positions: Dict[str, Optional[str]]) -> Optional[dict]:
    """One team's earlier games and who plays today, from season_before() rows; None without an earlier team game or a
    pool. Arguments: see team_baselines."""
    games: Dict[str, tuple] = {}
    pos = dict(positions)
    for _s, day, gid, t, p, st, m, po in rows:
        if t == team:
            games.setdefault(gid, (day, gid, {}))[2][p] = (st, m)
            pos.setdefault(p, po)
    if not games or not pool:
        return None
    pool = sorted(pool)
    h = TeamHistory(list(games.values()), pos, extra=pool)
    if starters is None:
        on = h.M > 0
        last = len(h.M) - 1 - on[::-1].argmax(axis=0)
        starts = on.any(axis=0) & h.S[last, np.arange(len(h.ids))]
    else:
        starts = np.array([p in starters for p in h.ids])
    other = elsewhere_minutes(rows, team, pool)
    return {"h": h, "pool": pool, "ix": np.array([h.ix[p] for p in pool]), "starts": starts,
            "present": np.array([p in available for p in h.ids]),
            "elsewhere": np.array([other.get(p, np.nan) for p in pool])}


def today_baselines(t: dict, q: dict, if_plays: bool = False) -> Tuple[np.ndarray, Dict[str, float]]:
    """baselines() of a team_today()."""
    h, ix = t["h"], t["ix"]
    return baselines(q, features(h.M, h.V, h.S, h.P, ix, t["present"], t["starts"], q["injured"]), t["starts"][ix],
                     t["elsewhere"], if_plays)


def team_baselines(rows: List[tuple], team: str, pool: Sequence[str], available: set, starters: Optional[set], q: dict,
                   positions: Dict[str, Optional[str]]) -> Tuple[Dict[str, float], Dict[str, float], set]:
    """Today's baselines of one team from season_before() rows: ({pool player: minutes}, position mix, pool players
    who start today without an earlier start for the team). available = everyone who can play today, prop players
    too. starters None = no lineup posted: everyone keeps the role of his last game played. Needs at least one earlier team game; ({}, {}, set()) otherwise."""
    t = team_today(rows, team, pool, available, starters, positions)
    if t is None:
        return {}, {}, set()
    b, mix = today_baselines(t, q)
    new = {p for p, j in zip(t["pool"], t["ix"]) if t["starts"][j] and not t["h"].S[:, j].any()}
    return dict(zip(t["pool"], (float(x) for x in b))), mix, new
