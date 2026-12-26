"""League points: one projection run's players under one ESPN league's rules (fp.league.rules).

Nothing is projected here. The same simulated games the run used are drawn again from what it saved, and the league's
rules are applied to them: QB, RB, WR and TE from the whole games in box_sim_inputs (ADR 0048), everyone else and older runs
player by player (stat means in stat_projections, the rest in sim_inputs, seeded by season, week and player).
As for the site's own scorings: mean = exact points of the stat means + the simulated average of what is not
proportional (yardage bonuses); a DST's mean is the average of its games. Floor and Ceiling come from the games.
A game copied at kickoff has its means and inputs copied too, so its league points stay the same.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections import OrderedDict
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np

from fp.league.rules import IDP, OFFENSE, LeagueRules, PositionRules, offense_stats
from fp.model import dst, idp, kicker, nfl_box_sim
from fp.model.simulate import N_SIMS, simulate_stats, summarize

KEEP = 12       # finished (run, rules) results kept in memory
_kept: "OrderedDict[Tuple[str, int, str], Dict[str, dict]]" = OrderedDict()
_lock = threading.Lock()
KEEP_MEANS = 100_000    # single league means kept for run_means: most players do not change from one run to the next
_means: "OrderedDict[tuple, float]" = OrderedDict()


def _derived(stats: Dict[str, Any], position: str) -> Dict[str, Any]:
    """Add the sums and differences ESPN scores; works on means and on simulated games."""
    if position in OFFENSE:
        return offense_stats(stats)
    out = dict(stats)
    if position == "DST":
        out["half_sacks"] = 2.0 * out["sacks"]
        out["return_td"] = out["int_td"] + out["fum_td"]
    return out


def simulated_games(position: str, player_id: str, means: Dict[str, float], inputs: Optional[Dict[str, Any]],
                    season: int, week: int) -> Optional[Tuple[Dict[str, float], Dict[str, np.ndarray]]]:
    """(stat means, simulated games) of a player drawn by himself, exactly as the run drew them. None: the run did not save
    what they need, or his games are in whole_games."""
    seed = f"{season}-{week}-{player_id}"
    if position in IDP:
        return dict(means), {"tackles": idp.simulate_tackles(means["tackles"], seed=seed)}
    if inputs is None or "steps" in inputs:
        return None
    if position == "K":
        return dict(means), kicker.simulate_kicker(means, inputs["rates"], seed=seed)
    if position == "DST":
        means = {**means, **dst.td_means(means)}
        games = dst.dst_stat_draws(means, inputs["opp_implied"], player_id)
    else:
        games = simulate_stats(means, seed=seed, ranges=inputs["ranges"])
    return _derived(means, position), _derived(games, position)


def whole_games(con: sqlite3.Connection, run_id: int) -> Iterator[Tuple[str, Dict[str, Dict[str, np.ndarray]], Dict[str, np.ndarray]]]:
    """(game_id, {player_id: his simulated games}, {DST or kicker: how good each game was for him}) of every game the run
    simulated whole, exactly as it drew them; one game at a time, they are big. Column k is the same game for everybody. A
    game copied at kickoff comes from the run it was copied from."""
    for r in con.execute("SELECT b.game_id, b.inputs FROM box_sim_inputs b JOIN (SELECT DISTINCT game_id,"
                         " COALESCE(frozen_run_id, run_id) AS run_id FROM fp_projections WHERE run_id=? AND scoring='ppr') f"
                         " ON f.run_id=b.run_id AND f.game_id=b.game_id ORDER BY b.game_id", (run_id,)).fetchall():
        players, others = nfl_box_sim.player_games(r[1], N_SIMS)
        yield r[0], {pid: offense_stats(g) for pid, g in players.items()}, others


def score(position: str, rules: PositionRules, means: Dict[str, float], games: Dict[str, np.ndarray]) -> dict:
    """{mean, sd, p10, p50, p90} of the league points."""
    pts = rules.points(games)
    if position == "DST":       # as fp.model.dst does: the average of the games themselves
        return summarize(pts)
    extra = float((pts - rules.linear_points(games)).mean()) if rules.every or rules.band else 0.0
    return summarize(pts, float(rules.linear_points(means)) + extra)


def _market_share(rules: PositionRules, means: Dict[str, float], sources: Dict[str, str]) -> float:
    w = {k: abs(v * means.get(k, 0.0)) for k, v in rules.weights().items()}
    src = {**sources, "pass_inc": sources.get("pass_att"), "turnovers": sources.get("pass_int")}
    total = sum(w.values())
    return sum(v for k, v in w.items() if src.get(k) == "market") / total if total > 0 else 0.0


def has_games(con: sqlite3.Connection, run_id: Optional[int]) -> bool:
    """Whether the run saved what league points need. Runs from before league scoring did not."""
    return con.execute("SELECT 1 FROM sim_inputs WHERE run_id=? LIMIT 1", (run_id,)).fetchone() is not None


def league_points(con: sqlite3.Connection, run_id: int, rules: LeagueRules) -> Dict[str, dict]:
    """player_id -> {position, mean, sd, p10, p50, p90, market_share} for every player of the run whose position the
    league scores. A run from before league scoring saved no inputs: only its LB and DB are there."""
    key = (str(con.execute("PRAGMA database_list").fetchone()[2]), run_id, json.dumps(rules.by_position, sort_keys=True))
    with _lock:         # one at a time: a page load right after a sync waits for its result instead of redoing it
        if key in _kept:
            _kept.move_to_end(key)
            return _kept[key]
        out = _league_points(con, run_id, rules)
        _kept[key] = out
        while len(_kept) > KEEP:
            _kept.popitem(last=False)
        return out


def _league_points(con: sqlite3.Connection, run_id: int, rules: LeagueRules) -> Dict[str, dict]:
    run = con.execute("SELECT season, week FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()
    if run is None:
        return {}
    means: Dict[str, Dict[str, float]] = {}
    sources: Dict[str, Dict[str, str]] = {}
    for r in con.execute("SELECT player_id, stat, mean, source FROM stat_projections WHERE run_id=?", (run_id,)):
        means.setdefault(r["player_id"], {})[r["stat"]] = r["mean"]
        sources.setdefault(r["player_id"], {})[r["stat"]] = r["source"]
    inputs = {r["player_id"]: json.loads(r["inputs"])
              for r in con.execute("SELECT player_id, inputs FROM sim_inputs WHERE run_id=?", (run_id,))}
    out: Dict[str, dict] = {}
    rows = {r["player_id"]: ("DST" if r["position"] == "DEF" else r["position"], r["market_share"]) for r in con.execute(
        "SELECT player_id, position, market_share FROM fp_projections WHERE run_id=? AND scoring='ppr'", (run_id,))}

    def add(pid: str, got: Optional[tuple]) -> None:
        pos, share = rows[pid]
        rule = rules.by_position[pos]
        if got is None:
            return
        d = {k: v + 0.0 for k, v in score(pos, rule, *got).items()}      # + 0.0: no "-0.0" on the page
        d["position"] = pos
        d["market_share"] = _market_share(rule, got[0], sources[pid]) if pos in OFFENSE else share
        out[pid] = d
    scored = {pid for pid, (pos, _share) in rows.items() if rules.by_position.get(pos) and pid in means}
    for _gid, players, _others in whole_games(con, run_id):
        for pid in sorted(scored & set(players)):
            add(pid, (_derived(means[pid], rows[pid][0]), players[pid]))
    for pid in sorted(scored - set(out)):
        add(pid, simulated_games(rows[pid][0], pid, means[pid], inputs.get(pid), run["season"], run["week"]))
    return out


# --------------------------------------------------------------------------- points over time
def _mean(position: str, rules: PositionRules, means: Dict[str, float], inputs: Optional[str], player_id: str,
          season: int, week: int) -> Optional[float]:
    """The mean `score` gives, without drawing games when nothing depends on them: rules that only multiply stat means.
    None: the run did not save what the player's points need."""
    if inputs is None and position not in IDP:
        return None
    if position != "DST" and not rules.every and not rules.band:
        return float(rules.linear_points(_derived(means, position))) + 0.0
    key = (position, repr(rules), player_id, season, week, inputs, tuple(sorted(means.items())))
    with _lock:
        if key in _means:
            _means.move_to_end(key)
            return _means[key]
    saved = json.loads(inputs) if inputs else None
    if saved and "steps" in saved:      # drawn with his whole game: the averages the rules need were saved with it
        out = float(rules.linear_points(_derived(means, position))) + rules.step_points(saved["steps"])
    else:
        out = score(position, rules, *simulated_games(position, player_id, means, saved, season, week))["mean"] + 0.0
    with _lock:
        _means[key] = out
        while len(_means) > KEEP_MEANS:
            _means.popitem(last=False)
    return out


def run_means(con: sqlite3.Connection, run_ids: List[int], rules: LeagueRules,
              players: Optional[Iterable[str]] = None) -> Dict[int, Dict[str, float]]:
    """run_id -> {player_id: league points}: the means of `league_points`, for many runs. players None = everyone.
    A player a run has no league points for is not in that run's dict."""
    ids = None if players is None else sorted(set(players))
    out: Dict[int, Dict[str, float]] = {}
    for run_id in run_ids:
        run = con.execute("SELECT season, week FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()
        got = out[run_id] = {}
        if run is None or ids == []:
            continue
        where, args = "run_id=?", [run_id]
        if ids is not None:
            where, args = f"run_id=? AND player_id IN ({','.join('?' * len(ids))})", [run_id, *ids]
        means: Dict[str, Dict[str, float]] = {}
        for r in con.execute(f"SELECT player_id, stat, mean FROM stat_projections WHERE {where}", args):
            means.setdefault(r[0], {})[r[1]] = r[2]
        inputs = {r[0]: r[1] for r in con.execute(f"SELECT player_id, inputs FROM sim_inputs WHERE {where}", args)}
        for r in con.execute(f"SELECT player_id, position FROM fp_projections WHERE {where} AND scoring='ppr'", args):
            pid, pos = r[0], "DST" if r[1] == "DEF" else r[1]
            rule = rules.by_position.get(pos)
            if not rule or pid not in means:
                continue
            v = _mean(pos, rule, means[pid], inputs.get(pid), pid, run["season"], run["week"])
            if v is not None:
                got[pid] = v
    return out
