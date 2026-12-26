"""Win chance of a fantasy matchup: both teams' starters in the same simulated games (ADR 0042).

Every starter still to play gets the league points of his own simulated games (fp.league.points), the ones his
projection, Floor and Ceiling come from. A run that simulated its NFL games whole (ADR 0048) has everyone of a game in
the same one already, across the two fantasy teams as well; a DST's and a kicker's own games are put in the order of how
good each was for him. In older runs, which simulated game is which is rearranged so that players of one NFL game move
together (fp.model.together, ADR 0029). Win chance = the share of the simulated weeks one team ends above the other, a
tie counting half. No projection changes.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections import OrderedDict
from typing import Dict, FrozenSet, Iterable, List, Tuple

import numpy as np

from fp.league import points
from fp.league.rules import LeagueRules
from fp.model import nfl_box_sim, together
from fp.model.simulate import N_SIMS

KEEP = 12       # finished draws kept in memory
_kept: "OrderedDict[Tuple[str, int, str, FrozenSet[str]], Dict[str, np.ndarray]]" = OrderedDict()
_lock = threading.Lock()


def draws(con: sqlite3.Connection, run_id: int, rules: LeagueRules, player_ids: Iterable[str]) -> Dict[str, np.ndarray]:
    """player_id -> his league points in N_SIMS simulated weeks, each averaging to his projection. A player without
    league points in this run is not in it."""
    want = frozenset(player_ids)
    key = (str(con.execute("PRAGMA database_list").fetchone()[2]), run_id, json.dumps(rules.by_position, sort_keys=True), want)
    with _lock:
        if key not in _kept:
            _kept[key] = _draws(con, run_id, rules, want)
        _kept.move_to_end(key)
        while len(_kept) > KEEP:
            _kept.popitem(last=False)
        return _kept[key]


def _draws(con: sqlite3.Connection, run_id: int, rules: LeagueRules, want: FrozenSet[str]) -> Dict[str, np.ndarray]:
    run = con.execute("SELECT season, week FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()
    proj = points.league_points(con, run_id, rules)
    own: Dict[str, np.ndarray] = {}
    whole: Dict[str, np.ndarray] = {}       # players of games simulated whole: already in the right order
    order = np.random.default_rng(run_id)
    nights: Dict[str, np.ndarray] = {}
    for _gid, players, others in points.whole_games(con, run_id):
        for pid in sorted(want & set(proj) & set(players)):
            pts = rules.by_position[proj[pid]["position"]].points(players[pid])
            whole[pid] = pts + (proj[pid]["mean"] - pts.mean())
        nights.update({pid: x for pid, x in others.items() if pid in want})
    for pid in sorted((want & set(proj)) - set(whole)):
        means = {r[0]: r[1] for r in con.execute("SELECT stat, mean FROM stat_projections WHERE run_id=? AND player_id=?",
                                                 (run_id, pid))}
        saved = con.execute("SELECT inputs FROM sim_inputs WHERE run_id=? AND player_id=?", (run_id, pid)).fetchone()
        pos = proj[pid]["position"]
        got = points.simulated_games(pos, pid, means, json.loads(saved[0]) if saved else None, run["season"], run["week"])
        if got is None:
            continue
        pts = rules.by_position[pos].points(got[1])
        own[pid] = pts + (proj[pid]["mean"] - pts.mean())
        if pid in nights:
            whole[pid] = nfl_box_sim.in_order_of(own.pop(pid), nights[pid], order)
    if not own:
        return whole
    # A player's role (RB1, WR2..) depends on his whole NFL team, so everyone projected in these games takes part.
    # Kickers and individual defenders have no fitted link and move alone.
    rows = con.execute("""SELECT f.player_id, f.game_id, f.team, f.position, d.mean AS proj FROM fp_projections f
                          LEFT JOIN fp_projections d ON d.run_id=f.run_id AND d.player_id=f.player_id AND d.scoring='dk'
                          WHERE f.run_id=? AND f.scoring='ppr' ORDER BY f.player_id""", (run_id,)).fetchall()
    games = {r["game_id"] for r in rows if r["player_id"] in own}
    players: List[dict] = [{**dict(r), "position": "DST" if r["position"] == "DEF" else r["position"]}
                           for r in rows if r["game_id"] in games]
    flat = np.zeros(N_SIMS)
    moved = together.move_together("nfl", players, np.array([own.get(p["player_id"], flat) for p in players]), seed=run_id)
    return {**whole, **{p["player_id"]: moved[i] for i, p in enumerate(players) if p["player_id"] in own}}


def win_chance(mine: np.ndarray, theirs: np.ndarray) -> float:
    """Share of the simulated weeks `mine` ends above `theirs`. ESPN scores to the hundredth; a tie counts half."""
    a, b = np.round(mine, 2), np.round(theirs, 2)
    return float(np.mean(a > b) + 0.5 * np.mean(a == b))
