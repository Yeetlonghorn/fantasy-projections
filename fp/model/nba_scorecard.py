"""Scores one finished NBA game day for the scorecard (fp.scorecard, ADR 0033): minutes, rates, score ranges and the
simulator.

Each game is projected again from its last run before the tip (fp.model.nba_backtest.replay), twice: as the site had
it, and with every player prop hidden (the props-off test). Games whose inputs changed after that run are left out, as
in every backtest re-run. Days through BACKFILL_UNTIL ran before today's fill and ranges existed or were final, so they
are re-run with the settings in force when they are scored (raise METHOD to score them again after a settings change); later days keep their own run's settings.
Nothing here writes a projection.
"""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from fp import nba_db, scorecard
from fp.dfs import cash
from fp.model import nba_backtest, nba_props, nba_rates, together
from fp.model.simulate import unpack_quantiles

FIRST_DAY = "2026-12-10"            # the first day with projections
BACKFILL_UNTIL = "2026-12-22"
_NEW_SETTINGS = ("fill_fit", "play_chance", "ranges")
METHOD = 1                          # raise it when the scoring below changes: every day is then scored again
N_TOTALS = 4000
SIMPLE_GAMES = 10                   # the simple guesses: his last 10 games this season
SIMPLE_MIN = 5                      # games a simple spread needs


def _by_player(res: dict, games: set) -> Dict[str, dict]:
    names = ("player_id", None, None, "position", "team", None, "game_id", "minutes", None, None, None, "source", "proj")
    out = {}
    for r in res["fp_rows"]:
        if r[6] in games:
            out[r[0]] = dict({n: v for n, v in zip(names, r) if n}, status=r[19])
    return out


def _past_games(con, game_day: str) -> Dict[str, List[dict]]:
    """{player_id: his box rows this season before the day, newest first}, games he sat out included."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    out = defaultdict(list)
    for r in con.execute("SELECT b.* FROM box_scores b JOIN games g ON g.game_id=b.game_id WHERE g.game_day<? AND g.season=?"
                         " AND g.season_type IN (" + types + ") AND b.player_id IS NOT NULL"
                         " ORDER BY g.game_day DESC, g.game_id DESC", (game_day, nba_db.season_of(game_day))):
        out[r["player_id"]].append(r)
    return out


def _minutes_and_rates(t: scorecard.Tally, on: Dict[str, dict], off: Dict[str, dict], off_stats: dict, cons: dict, rates: dict,
                       box: dict, past: dict) -> None:
    """Players with full props (not 'props-thin') who played: the market's minutes and ours with props off, against the
    result. A player our model leaves out with props off still counts in the market's own rows."""
    for pid, a in on.items():
        x = box.get(pid)
        if x is None or not x["played"] or a["source"] != "props":
            continue
        real, market = x["minutes"], a["minutes"]
        t.add("min.miss", abs(market - real))
        t.add("min.bias", market - real)
        if pid not in off:
            continue
        ours = off[pid]["minutes"]
        t.add("min.off_extra", abs(ours - real) - abs(market - real))
        t.add("min.off_gap", abs(ours - market))
        last = [g["minutes"] for g in past.get(pid, ()) if g["played"]][:SIMPLE_GAMES]
        if last:
            t.add("min.simple_extra", abs(np.mean(last) - real) - abs(market - real))
        rate = (rates.get(pid) or {}).get("rates") or {}
        for s, _name in scorecard.RATES:
            c = cons.get((pid, s))
            if not c or not rate.get(s) or off_stats.get((pid, s)) is None:
                continue
            by_market = abs(c["mean"] / max(market, 1.0) * real - x[s])
            t.add("rate." + s, abs(rate[s] * real - x[s]) - by_market, by_market)
            if s in scorecard.OFF_STATS:
                t.add("off_gap." + s, abs(off_stats[(pid, s)] - c["mean"]), c["mean"])


def _size(points: float) -> str:
    low = 10 * min(4, int(points // 10))
    return "%d+ points" % low if low == 40 else "%d to %d points" % (low, low + 10)


def _spreads(t: scorecard.Tally, on: Dict[str, dict], quantiles: Dict[str, np.ndarray], places: dict, box: dict,
             unresolved: set, past: dict) -> List[dict]:
    """Every projected player's result on his simulated spread -> the players for the simulated totals; real None =
    not counted: a player with props who did not play (his spread is "if he is active"; without props he keeps his
    zeros), or one whose result is not known."""
    out = []
    for pid, p in on.items():
        q, x = quantiles.get(pid), box.get(pid)
        if q is None or p["source"] == "out" or p["status"] == "OUT":
            continue
        src = "props" if (p["source"] or "").startswith("props") else "fill"
        played = x is not None and bool(x["played"])
        row = {"dk_player_id": pid, "game_id": p["game_id"], "team": p["team"], "position": p["position"],
               "proj": p["proj"], "q": q, "real": None, "src": src}
        out.append(row)
        if pid in unresolved or (src == "props" and not played):
            continue
        real = nba_backtest._actual_dk(x) if played else 0.0
        at = scorecard.place(q, real)
        t.add_place(src, at)
        inside = scorecard.part_inside(at, 0.1, 0.9)
        for group in ((p["position"] or "?").split("/")[0], _size(float(q.mean()))):
            t.add("groups.%s.%s" % (src, group), inside)
        for part, spread in places.get(pid, {}).items():
            got = (x[part] or 0) if played else 0
            at = scorecard.place(spread, got)
            t.add("stats.%s.%s" % (src, part), scorecard.part_inside(at, 0.1, 0.9))
            t.add_tenths("%s.%s" % (src, part), at)
        last = [nba_backtest._actual_dk(g) for g in past.get(pid, ()) if g["played"] or src == "fill"][:SIMPLE_GAMES]
        if len(last) >= SIMPLE_MIN:
            simple = scorecard.spread_score(np.array(last), real)
            t.add("score." + src, simple - scorecard.spread_score(q, real), simple)
        row["real"] = real
    return out


def _totals(t: scorecard.Tally, players: List[dict]) -> None:
    """The real points of a game's players, and of each team's players with props, on their simulated totals."""
    n = N_TOTALS
    draws = cash.player_draws(np.array([p["q"] for p in players]), n, np.random.default_rng(1))
    draws = together.move_together("nba", players, draws, seed=1)

    def add(name, idx):
        at = scorecard.place(draws[idx].sum(axis=0), sum(players[i]["real"] for i in idx))
        t.add("total." + name, scorecard.part_inside(at, 0.1, 0.9))
        t.add_tenths("total." + name, at)
    known = [i for i, p in enumerate(players) if p["real"] is not None]
    if known:
        add("game", known)
    for team in sorted({p["team"] for p in players}):
        idx = [i for i in known if players[i]["team"] == team and players[i]["src"] == "props"]
        if len(idx) >= 3:
            add("team", idx)


def measure_day(con, game_day: str) -> Tuple[Dict[str, scorecard.Row], Dict[str, Any]]:
    """(the day's rows, what they were made from). No rows when no game can be projected again."""
    plan = nba_backtest._plan(con, game_day)
    left_out = nba_backtest._not_reproducible(con, game_day, plan)
    override = {k: nba_db.DEFAULT_SETTINGS[k] for k in _NEW_SETTINGS} if game_day <= BACKFILL_UNTIL else {}
    cons = nba_props.consensus(con, game_day)
    past = _past_games(con, game_day)
    names = {r[0]: r[1] for r in con.execute("SELECT player_id, search_name FROM players")}
    t = scorecard.Tally()
    settings, scored = set(), 0
    places: Dict[str, Dict[str, np.ndarray]] = {}

    def keep(pid, minutes, stats):
        places[pid] = dict(stats, **({} if minutes is None else {"minutes": minutes}))
    run = lambda **o: nba_backtest.replay(con, game_day, plan, left_out, override, o, cons)  # noqa: E731
    for (games, eff, on_res), (_g, _e, off_res) in zip(run(keep_draws=keep), run(props_off=True)):
        if not on_res:
            continue
        ids = {g[0] for g in games}
        scored += len(ids)
        settings.add(json.dumps(eff, sort_keys=True))
        box, unresolved = {}, set()
        for gid in ids:
            projected = nba_backtest.projected_rows(on_res, gid, names)
            found, left = nba_backtest.match_boxes(
                con.execute("SELECT * FROM box_scores WHERE game_id=?", (gid,)).fetchall(), projected)
            box.update((pid, b) for pid, (b, _how) in found.items())
            teams = {b["team"] for b in left}
            unresolved |= {p["player_id"] for p in projected if p["player_id"] not in found and p["team"] in teams}
        on = _by_player(on_res, ids)
        off = _by_player(off_res, ids) if off_res else {}
        _minutes_and_rates(t, on, off, {(r[0], r[1]): r[2] for r in off_res["stat_rows"]} if off_res else {}, cons,
                           nba_rates.player_rates(con, game_day, eff), box, past)
        for gid, tip, rid, _s, _c in games:
            sc = nba_backtest._score_game(con, game_day, gid, tip, rid, {}, nba_backtest.projected_rows(on_res, gid, names))
            for r in sc["rows"]:
                if r["minutes_source"] == "fill" and nba_backtest._in_errors(r):
                    t.add("min.fill_miss", abs(r["proj_minutes"] - r["act_minutes"]))
        q = {pid: unpack_quantiles(b) for pid, b in on_res["quantiles"]}
        players = _spreads(t, on, q, places, box, unresolved, past)
        places.clear()
        for gid in sorted(ids):
            of = [p for p in players if p["game_id"] == gid]
            if of:
                _totals(t, of)
    return t.rows(), dict(_source(con, plan), games_scored=scored, left_out=left_out, settings=sorted(settings))


def _source(con, plan: dict) -> Dict[str, Any]:
    """What a day's score depends on; the day is scored again when it changes (late stat corrections too)."""
    box = [con.execute("SELECT count(*), count(player_id), sum(minutes), sum(pts + 1.25 * reb + 1.5 * ast + 0.5 * fg3m"
                       " + 2.0 * stl + 2.0 * blk - 0.5 * tov) FROM box_scores WHERE game_id=?", (g[0],)).fetchone()
           for g in sorted(plan["games"])]
    return {"runs": sorted([g[0], g[2]] for g in plan["games"]), "pending": plan["pending"], "method": METHOD,
            "box": [[r[0], r[1], round(r[2] or 0, 2), round(r[3] or 0, 2)] for r in box]}


def due(con) -> List[str]:
    """Finished game days that are not scored yet, or whose games or source runs changed since; newest first."""
    have = {r["slate"]: json.loads(r["info"]) for r in con.execute(
        "SELECT slate, info FROM scorecard_slates WHERE sport='nba' AND kind='day'")}
    out = []
    for r in con.execute("SELECT game_day FROM backtest_days WHERE variant='live' AND games_scored>0 AND game_day>=?"
                         " ORDER BY game_day DESC", (FIRST_DAY,)).fetchall():
        old = have.get(r[0])
        now = _source(con, nba_backtest._plan(con, r[0]))
        if now["runs"] and (old is None or any(old.get(k) != v for k, v in now.items())):
            out.append(r[0])
    return out


def score_due(con, now: Optional[dt.datetime] = None, log=print) -> List[str]:
    """Score every day due. A day is stored even when no game of it could be projected again, so it isn't tried on
    every refresh; it then doesn't count."""
    done = []
    for day in due(con):
        try:
            rows, info = measure_day(con, day)
        except Exception as e:  # one odd day must not stop the others
            log("[FAIL] nba scorecard, %s: %r" % (day, e))
            continue
        scorecard.save(con, "nba", "day", day, day, rows, info, counted=bool(rows), now=now)
        done.append(day)
    return done
