"""Cash % (ADR 0029): each optimizer lineup's chance of cashing in a double-up or 50/50, by playing it against the
simulated field (fp.dfs.field, ADR 0030) in the same simulated games.

One simulated game = every player's DK points drawn from his own simulated numbers (the percentiles each projection
run saves, fp.model.simulate.quantile_grid: "if he is active", see fp.db.CASH_SCHEMA), with players of one real game moving together:
as in new simulated whole games (fp.model.nba_box_sim, ADR 0043; fp.model.nfl_box_sim, ADR 0048), runs from before those
by fitted correlations (fp.model.together). In it, the contest's other entries - 1 entrants are drawn from the field's lineups, and the
lineup cashes when fewer than `paid` of them beat it. A tie at the line counts as the share of the prize it pays: with
g entrants ahead, e tied and k places paid, it gets (k - g) / (e + 1) of a prize, between 0 and 1.

Cash % = the average of that over the simulated games. Expected profit = prize x Cash % - fee; break-even = fee /
prize. Each lineup is judged on its own: your other lineups in the same contest are not among its opponents.
A multi entry contest is played against the multi entry double-up field, any other against the single entry one
(ADR 0040). Every player is assumed active; one ruled OUT, or projected as not playing because no book has a prop on
him (ADR 0047), scores 0. Before lock only. It never changes which lineups are built, unless the
Owner builds for EV (fp.dfs.ev_lineups, ADR 0049).
"""
from __future__ import annotations

from collections import Counter, OrderedDict
import json
import threading
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

import numpy as np

from fp import injuries
from fp.dfs import entry_plan, field, ownership
from fp.dfs.settings import DOUBLE_UP, DOUBLE_UP_MULTI
from fp.model import nba_box_sim, nfl_box_sim, together
from fp.model.simulate import QUANTILES, unpack_quantiles

N_SIMS = 4000
NIGHTS = {"bad": 10, "typical": 50, "good": 90}     # percentiles of how many of your lineups cash
NFL_OUT = {"Out", "IR", "PUP", "Sus", "NA", "COV"}
NFL_TAGGED = {"Questionable", "Doubtful"}
NBA_TAGGED = {"DOUBT", "QUES", "GTD", "DTD", "PROB"}


# --------------------------------------------------------------------------- the simulation (pure)
def player_draws(quantiles: np.ndarray, n: int, rng: np.random.Generator) -> np.ndarray:
    """[players, QUANTILES] saved percentiles -> [players, n] draws, straight lines between the percentiles."""
    q = np.asarray(quantiles, dtype=float)
    x = np.clip(rng.random((q.shape[0], n)) * QUANTILES - 0.5, 0.0, QUANTILES - 1.0)
    lo = np.floor(x).astype(int)
    hi = np.minimum(lo + 1, QUANTILES - 1)
    rows = np.arange(q.shape[0])[:, None]
    return q[rows, lo] + (x - lo) * (q[rows, hi] - q[rows, lo])


def lineup_scores(draws: np.ndarray, lineups: Sequence[Sequence[int]]) -> np.ndarray:
    """[lineups, n]. Players are added in one fixed order, so two identical lineups score exactly the same."""
    idx = np.sort(np.asarray(lineups, dtype=int), axis=1)
    out = draws[idx[:, 0]]              # one player at a time: a contest can have thousands of lineups
    for k in range(1, idx.shape[1]):
        out += draws[idx[:, k]]
    return out


def payouts(mine: np.ndarray, field_scores: np.ndarray, entries: int, paid: int,
            rng: np.random.Generator) -> np.ndarray:
    """[lineups, n]: share of a prize each lineup wins in each simulated game. The entries - 1 opponents are drawn
    from the field's lineups (each equally likely, with repeats), the same opponents for all of your lineups."""
    n_field, n = field_scores.shape
    counts = rng.multinomial(entries - 1, np.full(n_field, 1.0 / n_field), size=n)       # [n, field]
    out = np.empty(mine.shape)
    for s in range(n):
        order = np.argsort(field_scores[:, s], kind="stable")
        score = field_scores[order, s]
        ahead = np.concatenate([np.cumsum(counts[s, order][::-1])[::-1], [0]])   # opponents at or above each place
        lo = np.searchsorted(score, mine[:, s], side="left")
        hi = np.searchsorted(score, mine[:, s], side="right")
        g, e = ahead[hi], ahead[lo] - ahead[hi]
        out[:, s] = np.clip((paid - g) / (e + 1.0), 0.0, 1.0)
    return out


def summarize(won: np.ndarray, fee: float, prize: float) -> dict:
    cash = won.mean(axis=1)
    count = won.sum(axis=0)
    return {
        "lineups": [{"cash": float(c), "profit": float(prize * c - fee)} for c in cash],
        "average": float(cash.mean()) if len(cash) else None,
        "break_even": float(fee / prize),
        "nights": {k: int(round(float(np.percentile(count, p)))) for k, p in NIGHTS.items()},
    }


def slate_draws(sport: str, players: List[dict], seed: Sequence[int], n: int) -> tuple:
    """([players + 1, n] DK points with players of a game moving together, the random generator to go on with). The
    last row is 0: anyone not in the slate's projections. OUT players and those without saved numbers score 0."""
    rng = np.random.default_rng([abs(int(x)) for x in seed])     # imported slates have negative ids
    q = np.array([np.zeros(QUANTILES) if p.get("out") or p.get("q") is None else p["q"] for p in players])
    draws = together.move_together(sport, players, player_draws(q, n, rng), seed=int(rng.integers(2 ** 31)))
    draws = _as_whole_games(sport, players, draws, [abs(int(x)) for x in seed])
    return np.vstack([draws, np.zeros((1, n))]), rng


def _as_whole_games(sport: str, players: List[dict], draws: np.ndarray, seed: List[int]) -> np.ndarray:
    """Games saved whole (p["box"], ADR 0043 and 0048): the same numbers per player, put in the order of new
    simulated games with everybody in them. Everyone's Floor, Median and Ceiling stay; who has a big game together changes."""
    games: Dict[bytes, List[int]] = {}
    for i, p in enumerate(players):
        if p.get("box") is not None and p.get("q") is not None and not p.get("out"):
            games.setdefault(p["box"], []).append(i)
    for k, (box, idx) in enumerate(games.items()):
        points = (nba_box_sim if sport == "nba" else nfl_box_sim).dk_points(box, draws.shape[1], sum(seed) + k)
        luck = np.random.default_rng(seed + [k])
        for i in idx:
            got = points.get(players[i]["player_id"])
            if got is not None:
                order = np.lexsort((luck.random(len(got)), got))        # equal scores in random order
                draws[i, order] = np.sort(draws[i])
    return draws


def slate_scores(sport: str, players: List[dict], groups: Sequence[List[List[int]]], seed: Sequence[int] = (0,),
                 n: int = N_SIMS) -> tuple:
    """([scores [lineups, n] of each group of lineups, all in the same simulated games], the random generator after
    it). players and lineups as in play."""
    draws, rng = slate_draws(sport, players, seed, n)
    at = {p["dk_player_id"]: i for i, p in enumerate(players)}
    pick = lambda lus: [[at.get(d, len(players)) for d in lu] for lu in lus]  # noqa: E731
    return [lineup_scores(draws, pick(g)) for g in groups], rng


def play(sport: str, players: List[dict], lineups: List[List[int]], field_lineups: List[List[int]],
         contest: dict, seed: Sequence[int] = (0,), n: int = N_SIMS) -> np.ndarray:
    """[lineups, n]: share of a prize each lineup wins in each simulated game. players: every projected player of the
    slate {dk_player_id, game_id, team, position, proj, q (QUANTILES numbers) or None, out}. lineups / field_lineups:
    lists of dk_player_id. contest: {entries, paid, fee, prize}."""
    (mine, against), rng = slate_scores(sport, players, [lineups, field_lineups], seed, n)
    return payouts(mine, against, int(contest["entries"]), int(contest["paid"]), rng)


def simulate(sport: str, players: List[dict], lineups: List[List[int]], field_lineups: List[List[int]],
             contest: dict, seed: Sequence[int] = (0,), n: int = N_SIMS) -> dict:
    """play, then each lineup's Cash % and the set's good and bad nights."""
    return summarize(play(sport, players, lineups, field_lineups, contest, seed, n),
                     float(contest["fee"]), float(contest["prize"]))


def check_contest(contest: dict) -> dict:
    """The contest as numbers; ValueError with a plain reason when it cannot be played."""
    c = {"entries": int(contest["entries"]), "paid": int(contest["paid"]), "fee": float(contest["fee"]),
         "prize": float(contest["prize"]), "multi": bool(contest.get("multi"))}
    if c["entries"] < 2:
        raise ValueError("A contest needs at least 2 entries.")
    if not 1 <= c["paid"] < c["entries"]:
        raise ValueError("Places paid must be at least 1 and fewer than the entries.")
    if c["fee"] <= 0 or c["prize"] <= c["fee"]:
        raise ValueError("The prize must be bigger than the entry fee.")
    return c


# --------------------------------------------------------------------------- from the database
def load_players(con, sport: str, gid: int, run_id: int) -> List[dict]:
    """Every salary row of the slate with its projection and saved simulated numbers (q None = none saved)."""
    status, out_col, props_col, nfl = "p.status", "p.minutes_source", "NULL", {}
    if sport != "nba":   # the same statuses the projections use: an Out left over from last week still counts (ADR 0028)
        status, out_col, props_col = "NULL", "NULL", "p.no_props"
        run = con.execute("SELECT season, week FROM projection_runs WHERE run_id = ?", (run_id,)).fetchone()
        nfl = injuries.week_statuses(con, run["season"], run["week"]) if run else {}
    boxes = {(r[0], r[1]): r[2] for r in con.execute(     # a started game's comes from the run it was frozen from, like his numbers
        "SELECT run_id, game_id, inputs FROM box_sim_inputs WHERE run_id IN"
        " (SELECT DISTINCT COALESCE(frozen_run_id, run_id) FROM fp_projections WHERE run_id = ?)", (run_id,))}
    rows = con.execute(
        f"""SELECT s.dk_player_id, s.player_id, s.name, s.team, s.position, s.roster_positions, s.game_id,
                   p.mean AS proj,
                   {status} AS status, {out_col} AS minutes_source, {props_col} AS no_props, q.q,
                   COALESCE(p.frozen_run_id, p.run_id) AS source_run, p.game_id AS sim_game
            FROM dk_salaries s
            LEFT JOIN fp_projections p ON p.player_id = s.player_id AND p.run_id = ? AND p.scoring = 'dk'
            LEFT JOIN dk_quantiles q ON q.player_id = s.player_id AND q.run_id = COALESCE(p.frozen_run_id, p.run_id)
            WHERE s.draft_group_id = ? ORDER BY s.dk_player_id""", (run_id, gid)).fetchall()
    out = []
    for r in rows:
        st = r["status"] if sport == "nba" else (nfl.get(r["player_id"]) or {}).get("status")
        is_out = (st == "OUT" or r["minutes_source"] == "out") if sport == "nba" else st in NFL_OUT
        no_props = bool(r["no_props"]) and not is_out
        out.append({"dk_player_id": r["dk_player_id"], "player_id": r["player_id"], "name": r["name"],
                    "team": r["team"], "position": r["position"], "roster_positions": r["roster_positions"],
                    "game_id": r["game_id"], "proj": r["proj"],
                    "out": bool(is_out) or no_props, "no_props": no_props,
                    "tagged": st in (NBA_TAGGED if sport == "nba" else NFL_TAGGED) and not no_props,
                    "box": boxes.get((r["source_run"], r["sim_game"])),
                    "q": unpack_quantiles(r["q"]) if r["q"] is not None and r["proj"] is not None else None})
    return out


_FIELD_CACHE: Dict[tuple, List[List[int]]] = {}


def field_for(con, sport: str, gid: int, run_id: int, sl: dict, out_ids=frozenset(), kind: str = DOUBLE_UP) -> tuple:
    """(field lineups, where they came from): the newest saved ownership update of this kind of double-up (fp.dfs.ownership, run in the
    background after each refresh) when it was built from this run, or from an earlier one none of whose players is
    now OUT (the field would have swapped him); otherwise the same field simulation run now and kept in memory. That
    can take minutes on a small slate."""
    r = con.execute("SELECT o.own_id, o.run_id, l.lineups FROM ownership_lineups l JOIN ownership_runs o"
                    " ON o.own_id = l.own_id WHERE l.draft_group_id = ? AND l.contest = ?", (gid, kind)).fetchone()
    if r:
        saved = json.loads(r["lineups"])
        if r["run_id"] == run_id or not any(d in out_ids for lu in saved for d in lu):
            return saved, {"contest": kind, "source": "saved", "own_id": r["own_id"], "run_id": r["run_id"]}
    key = (sport, gid, run_id, kind)
    if key not in _FIELD_CACHE:
        players = ownership.load_players(con, sport, gid, run_id)
        lineups = field.simulate(sport, players, ownership.settings_for(sport, sl["games"], kind),
                                 ownership.N_LINEUPS, seed=gid)
        for old in [k for k in list(_FIELD_CACHE) if k[:3] != key[:3]]:     # keep both kinds of the newest slate and run
            _FIELD_CACHE.pop(old, None)
        _FIELD_CACHE[key] = lineups
        return lineups, {"contest": kind, "source": "simulated"}
    return _FIELD_CACHE[key], {"contest": kind, "source": "simulated"}


# The simulated nights of the last few Cash % requests, so the entry plan (and its slider) never simulates again.
# (sport, cash_id) -> {won [lineups, nights], out: everyone OUT at the time, ...}. Lost on a restart: see StaleCash.
NIGHTS_KEPT = 6
_KEPT: "OrderedDict[tuple, dict]" = OrderedDict()
_KEPT_LOCK = threading.Lock()


class StaleCash(ValueError):
    """The nights behind the Cash % on screen are gone or out of date: work out Cash % again first."""


def _out_ids(players: List[dict]) -> frozenset:
    return frozenset(p["dk_player_id"] for p in players if p["out"])


def ready(con, sport: str, gid: int, run_id: int, contest: dict, now: Optional[datetime] = None) -> tuple:
    """(contest as numbers, players, the field's lineups, where they came from): what it takes to play lineups on a
    slate. ValueError with a plain reason when it cannot be done."""
    now = now or datetime.now(timezone.utc)
    contest = check_contest(contest)
    sl = ownership.slate(con, sport, gid)
    if sl is None:
        raise ValueError("This slate has no start times.")
    if now >= sl["lock"]:
        raise ValueError("Cash % and EV are for before lock only: this slate has started.")
    players = load_players(con, sport, gid, run_id)
    if not any(p["q"] is not None for p in players):
        raise ValueError("This projection run has no simulated numbers saved (runs from before Cash % existed). "
                         "Press Refresh for a new run.")
    field_lineups, source = field_for(con, sport, gid, run_id, sl, _out_ids(players),
                                      DOUBLE_UP_MULTI if contest["multi"] else DOUBLE_UP)
    if not field_lineups:
        raise ValueError("The field simulation found no legal lineups for this slate.")
    return contest, players, field_lineups, source


def cash_percent(con, sport: str, gid: int, run_id: int, lineups: List[List[int]], contest: dict,
                 now: Optional[datetime] = None, save: bool = True) -> dict:
    """Cash % of each lineup, and when saved cash_id (its row; plan_entries needs it). ValueError with a plain reason
    when it cannot be worked out."""
    now = now or datetime.now(timezone.utc)
    contest, players, field_lineups, source = ready(con, sport, gid, run_id, contest, now)
    by_id = {p["dk_player_id"]: p for p in players}
    missing = sorted({by_id[d]["name"] for lu in lineups for d in lu
                      if d in by_id and by_id[d]["q"] is None and not by_id[d]["out"]})
    won = play(sport, players, lineups, field_lineups, contest, seed=(gid, run_id))
    res = summarize(won, contest["fee"], contest["prize"])
    share = Counter(d for lu in field_lineups for d in set(lu))      # projected ownership: share of the field
    for lu, r in zip(lineups, res["lineups"]):
        r["ownership"] = round(100 * sum(share[d] for d in lu) / len(field_lineups), 1)    # total, in %
        r["tagged"] = [by_id[d]["name"] for d in lu if d in by_id and by_id[d]["tagged"]]
        r["out"] = [by_id[d]["name"] for d in lu if d in by_id and by_id[d]["out"] and not by_id[d]["no_props"]]
        r["no_props"] = [by_id[d]["name"] for d in lu if d in by_id and by_id[d]["no_props"]]
    res.update(field=dict(source, lineups=len(field_lineups)), contest=contest, run_id=run_id,
               missing=missing)
    if save:
        with con:
            cur = con.execute(
                "INSERT INTO cash_predictions (draft_group_id, run_id, created_at, lock_utc, contest, field, lineups,"
                " cash) VALUES (?,?,?,?,?,?,?,?)",
                (gid, run_id, ownership._iso(now), ownership._iso(ownership.slate(con, sport, gid)["lock"]), json.dumps(contest),
                 json.dumps(res["field"]), json.dumps(lineups), json.dumps([round(r["cash"], 4) for r in res["lineups"]])))
        res["cash_id"] = cur.lastrowid
        with _KEPT_LOCK:
            _KEPT.pop((sport, cur.lastrowid), None)
            _KEPT[(sport, cur.lastrowid)] = {
                "won": won, "contest": contest, "players": {d for lu in lineups for d in lu}, "gid": gid, "run_id": run_id, "out": _out_ids(players),
                # a player who scores 0 (OUT, or no simulated numbers) makes a lineup that nearly always misses
                "usable": [not any(d in by_id and (by_id[d]["out"] or by_id[d]["q"] is None) for d in lu)
                           for lu in lineups]}
            while len(_KEPT) > NIGHTS_KEPT:
                _KEPT.popitem(last=False)
    return res


def plan_entries(con, sport: str, cash_id: int, way: str, max_entries: Optional[int] = None,
                 bankroll: Optional[float] = None, stake: str = "balanced", give_up: float = 0.0,
                 now: Optional[datetime] = None) -> dict:
    """The entry plan (fp.dfs.entry_plan.plan) for the lineups of one Cash % request, on the same simulated nights.
    Saved on that request's cash_predictions row, the last plan of each way. ValueError with a plain reason when there
    is none; StaleCash when Cash % must be worked out again first."""
    now = now or datetime.now(timezone.utc)
    with _KEPT_LOCK:
        kept = _KEPT.get((sport, cash_id))
    if kept is None:
        raise StaleCash("Cash % has to be worked out again first.")
    sl = ownership.slate(con, sport, kept["gid"])
    if sl is None or now >= sl["lock"]:
        raise ValueError("The entry plan is for before lock only: this slate has started.")
    if _out_ids(load_players(con, sport, kept["gid"], kept["run_id"])) != kept["out"]:
        raise StaleCash("The players ruled OUT have changed since this Cash % was worked out.")
    if sport == "nba":                            # an NBA run keeps the statuses it was built with: ask the newest one
        newest = con.execute("SELECT MAX(run_id) FROM projection_runs WHERE game_day ="
                             " (SELECT game_day FROM projection_runs WHERE run_id = ?)", (kept["run_id"],)).fetchone()[0]
        if newest != kept["run_id"]:
            gone = [p["name"] for p in load_players(con, sport, kept["gid"], newest)
                    if p["out"] and p["dk_player_id"] in kept["players"] - kept["out"]]
            if gone:
                raise ValueError("Ruled OUT since these projections: %s. Reload the page and build new lineups."
                                 % ", ".join(gone))
    c = kept["contest"]
    res = entry_plan.plan(kept["won"], c["fee"], c["prize"], way, max_entries, bankroll, stake, give_up, kept["usable"])
    res["left_out"] = [i for i, ok in enumerate(kept["usable"]) if not ok]
    res["share"] = res["plan"]["entries"] / c["entries"]          # of the contest: your entries do not play each other
    with con:
        r = con.execute("SELECT plan FROM cash_predictions WHERE cash_id = ?", (cash_id,)).fetchone()
        if r is None:
            raise StaleCash("Cash % has to be worked out again first.")
        plans = json.loads(r["plan"]) if r["plan"] else {}
        plans.pop(way, None)                                      # the last key is the plan shown last
        plans[way] = {"saved_at": ownership._iso(now), "counts": res["counts"], "plan": _rounded(res["plan"])}
        if way != "single":
            plans[way]["max_entries"] = max_entries
        if way == "bankroll":
            plans[way].update(bankroll=bankroll, stake=stake)
        if way == "choice":
            plans[way].update(give_up=give_up)
        con.execute("UPDATE cash_predictions SET plan = ? WHERE cash_id = ?", (json.dumps(plans), cash_id))
    return res


def _rounded(row: dict) -> dict:
    return {k: round(v, 4) for k, v in row.items() if k != "counts"}
