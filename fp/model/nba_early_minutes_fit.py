"""Fits the trees of fp.model.nba_early_minutes (ADR 0040) on box scores and saves them as a file numpy can read.

    pip install lightgbm==4.7.0
    python -m fp.model.nba_early_minutes_fit --name 2026-12-25 [--db PATH] [--last-season 2026]

LightGBM is needed here and nowhere else: not on the site, so it is not in requirements.txt. A new fit gets a new name, so
older runs keep reading the trees they were made with; the setting `early_minutes` says which one the site uses.

Every team game of the seasons is one case: everyone with the team who was available, with what was known before the tip,
against the minutes he got (0 when he did not enter). Box scores do not say whether a player who did not play was hurt or
not used. As in ADR 0031 that is drawn from P(injured | typical minutes): hurt = out, not used = available. A player who
was not used must look exactly like one who played, or the inputs give the answer away.
The settings were chosen in the research of 2026-12-24 and are not tuned here. `check` scores each season with trees
fitted on the others.
"""
from __future__ import annotations

import argparse
import json
import sys
import zlib
from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from fp import nba_db
from fp.model import nba_early_minutes as E
from fp.model import nba_fill

ROUNDS = 450
PARAMS = dict(objective="regression", learning_rate=0.04, num_leaves=48, min_data_in_leaf=150, feature_fraction=0.5,
              bagging_fraction=0.7, bagging_freq=1, lambda_l2=5.0, num_threads=2, verbosity=-1, seed=1)
FILL = {k: nba_db.DEFAULT_SETTINGS[k] for k in ("fill_fit", "play_chance")}
SEED = 1
# The order counts: a tree draws the inputs it may use by their number.
NAMES = tuple((
    "ew1 ew3 ew8 ew25 ewadj4 all3 all10 last1 last2 typ n l10 sd10 max10 gp5 gp15 missed idle starts started1 start10 "
    "same_role n_same_role dkpm usg pfpm pmpm pf1 out_now out_delta out_dlast out_pos dout_pos dlast_pos avail_typ "
    "avail_pos better better_pos nrot start_pos start_typ p0 p1 p2 base base_if share share2 home rest opp_rest game_no "
    "margin tot playoff absmargin prev_m prev_n elsewhere simple").split())
NODES = {"feat": np.int32, "thr": np.float64, "left": np.int32, "right": np.int32, "dleft": np.int32,
         "nanzero": np.int32, "value": np.float64}


def past_cases(con, last_season: int, morning: bool = False, fill: dict = FILL,
               seed: int = SEED) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
    """(inputs, keys) of every team game up to the season, one row per available player; keys = season, game_id, team,
    player, minutes. Inputs through the same code as the site's. morning: only what is known before the lineups are:
    starters guessed from everyone's last game, and a player who drops out that day (out tonight, played the team's last
    game) is still expected to play and gets 0 minutes."""
    rng = np.random.default_rng(seed)
    rows = E.box_rows(con, "AND g.season <= ?", (last_season,))
    scores = [s for s in E.final_scores(con) if s[0] <= last_season]
    strength, expected = E.Strength(), {}
    for s, day, gid, h, a, hs, as_ in scores:
        strength.start(s, day)
        expected[gid] = (h,) + strength.expected(h, a)
        strength.add(h, a, hs, as_)
    won_by = E.margins(scores)
    seasons, teams, days, opponents = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(set)
    for r in rows:
        seasons[r[0]].append(r)
        teams[(r[0], r[3])].append(r)
        opponents[r[2]].add(r[3])
        if (days[(r[0], r[3])] or [""])[-1] != r[1]:
            days[(r[0], r[3])].append(r[1])
    prev = {s + 1: E.averages(v) for s, v in seasons.items()}
    games = {s: E.games_of(v) for s, v in seasons.items()}
    parts: List[dict] = []
    for (season, team), mine in teams.items():
        if morning:
            rng = np.random.default_rng(zlib.crc32(("%s%s" % (season, team)).encode()))
        t = E.Team(mine)
        last = len(t.games) - 1 - t.L[::-1].argmax(0)
        margin = np.array([won_by.get((g, team), 0.0) for g in t.games])
        for i in range(1, len(t.games)):
            gid, day = t.games[i], t.days[i]
            here = t.V[i] & (last >= i)
            typ = nba_fill.typical(t.M[:i])
            hurt = (t.M[i] == 0) & (rng.random(len(typ)) < nba_fill.p_injured(typ, fill["fill_fit"]["injured"]))
            if morning:
                hurt = hurt & (t.M[i - 1] == 0)
            absent = ~(here & ~hurt)
            idx = np.nonzero(~absent)[0]
            starts = t.last_starts(i, absent) if morning else t.S[i]
            opp = next(iter(opponents[gid] - {team}))
            before = [d for d in days[(season, opp)] if d < day]
            home, eh, ea = expected[gid]
            game = {"home": home == team, "rest": E._rest(t.days[i - 1], day), "playoff": t.types[i] != 2, "tot": eh + ea,
                    "opp_rest": E._rest(before[-1] if before else None, day),
                    "margin": eh - ea if home == team else ea - eh}
            ids = [t.ids[j] for j in idx]
            x = E.game_inputs(t, i, absent, here, starts, idx, game, day, margin, fill)
            x.update(E.person_inputs(ids, team, day, games[season], prev.get(season, {})))
            x.update(_season=np.full(len(ids), season), _game_id=np.full(len(ids), gid), _team=np.full(len(ids), team),
                     _player=np.array(ids), _minutes=t.M[i][idx])
            parts.append(x)
    table = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    return {k: v for k, v in table.items() if k[0] != "_"}, {k[1:]: v for k, v in table.items() if k[0] == "_"}


def flatten(model) -> Dict[str, np.ndarray]:
    """All trees of a LightGBM model as one list of nodes. A leaf has feat -1 and points at itself."""
    a, roots = {k: [] for k in NODES}, []

    def add(node):
        i = len(a["feat"])
        for k in NODES:
            a[k].append(0)
        if "split_feature" not in node:
            a["feat"][i], a["left"][i], a["right"][i], a["value"][i] = -1, i, i, node["leaf_value"]
            return i
        if node["decision_type"] != "<=":
            raise ValueError("only number splits are read by the site")
        a["feat"][i], a["thr"][i], a["dleft"][i] = node["split_feature"], node["threshold"], int(node["default_left"])
        a["nanzero"][i] = int(node["missing_type"] == "None")
        a["left"][i], a["right"][i] = add(node["left_child"]), add(node["right_child"])
        return i
    for t in model.dump_model()["tree_info"]:
        roots.append(add(t["tree_structure"]))
    return dict({k: np.array(a[k], kind) for k, kind in NODES.items()}, roots=np.array(roots, np.int32))


def fit(inputs: Dict[str, np.ndarray], minutes: np.ndarray, fill: dict = FILL, rounds: int = ROUNDS,
        params: Optional[dict] = None, names: Sequence[str] = NAMES) -> E.Trees:
    import lightgbm
    X = np.column_stack([np.asarray(inputs[n], np.float32) for n in names])
    model = lightgbm.train(params or PARAMS, lightgbm.Dataset(X, label=minutes, feature_name=list(names)), rounds)
    return E.Trees(names, fill, flatten(model))


def save(trees: E.Trees, path) -> None:
    with open(str(path), "wb") as f:
        np.savez_compressed(f, names=np.array(trees.names), fill=np.array(json.dumps(trees.fill, sort_keys=True)),
                            **trees.arrays)


def check(inputs: Dict[str, np.ndarray], keys: Dict[str, np.ndarray]) -> List[str]:
    """Each season scored with trees fitted on the others: average miss in minutes, the fill against the trees."""
    model = np.zeros(len(keys["minutes"]))
    for s in np.unique(keys["season"]):
        a = keys["season"] == s
        model[a] = fit({k: v[~a] for k, v in inputs.items()}, keys["minutes"][~a]).predict({k: v[a] for k, v in inputs.items()})
    _, game = np.unique(np.char.add(keys["game_id"], keys["team"]), return_inverse=True)
    order = np.argsort(game, kind="stable")
    for at in np.split(order, np.nonzero(np.diff(game[order]))[0] + 1):
        model[at] = E.to_total(model[at], E.TARGET)
    y, regular = keys["minutes"], inputs["typ"] >= 20
    return ["%-28s n %6d  fill %.3f  trees %.3f" % (name, m.sum(), abs(inputs["share2"] - y)[m].mean(), abs(model - y)[m].mean())
            for name, m in (("20+ typical minutes, played", regular & (y > 0)), ("under 20 typical", ~regular))]


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Fit the NBA minutes used before the props are up.")
    ap.add_argument("--name", required=True, help="name of the fit, part of the file names")
    ap.add_argument("--db", default=None, help="NBA database path (default: the app's); only read")
    ap.add_argument("--last-season", type=int, default=2026)
    ap.add_argument("--check", action="store_true", help="also score each season with trees fitted on the others")
    args = ap.parse_args(argv)
    files = {confirmed: E.path_of(args.name, confirmed) for confirmed in (True, False)}
    if any(f.exists() for f in files.values()):
        sys.exit("a fit named %s exists: give a new fit a new name" % args.name)
    con = nba_db.connect(args.db) if args.db else nba_db.connect()
    try:
        for confirmed, path in files.items():
            inputs, keys = past_cases(con, args.last_season, morning=not confirmed)
            print("%s: %d player-games" % (path.name, len(keys["minutes"])), flush=True)
            if args.check:
                print("\n".join(check(inputs, keys)), flush=True)
            save(fit(inputs, keys["minutes"]), path)
    finally:
        con.close()


if __name__ == "__main__":
    main()
