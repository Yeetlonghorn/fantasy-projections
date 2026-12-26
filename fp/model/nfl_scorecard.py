"""Scores one finished NFL week for the scorecard (fp.scorecard, ADR 0033): volume, rates, score ranges and the
simulator. Nothing here writes a projection. QB, RB, WR and TE only.

Ranges: each game's last run before kickoff, as saved. A game simulated whole (ADR 0048) is drawn again from what it
was drawn from. Runs from before the full spreads were saved (week 16) are
simulated again from their saved means, seeds and ranges, and used only when that gives the Floor and Ceiling saved
then (to within rounding).

Props-off test: each game's teams are projected twice with today's method from the prices and lines of that last
refresh, once with player props and once without any, team totals on in both. Who was on the team and who was out comes
from the saved run. A Questionable tag is not saved with a run, so its small cut is missing on both sides, and the
starting quarterback is the run's. Games whose prices were fetched after the run are left out. A player the run left out
because no book had a prop on him (ADR 0047) is left out with props on only: without props nobody could have known.
"""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

import numpy as np

from fp import scorecard
from fp.model import nfl_box_sim, nfl_ranges, project, props, simulate, usage
from fp.model.scoring import points_draws
from fp.model.team import build_team_contexts, parse_game_id
from fp.teams import norm_team

FIRST_WEEK = (2026, 14)             # week 13 has runs for its last few games only
METHOD = 1                          # raise it when the scoring changes: every week is then scored again
MOSTLY_PROPS = 0.5                  # market share of the projection from which a player counts as "mostly from props"
SAME = 0.011                        # a rebuilt spread must give the saved Floor and Ceiling this closely
MIN_VOLUME = 1.0                    # chances a rate needs under it, on both sides
VOLUMES = ("pass_att", "rush_att", "targets")
# rate: (the stat, its chances, prices that make the stat a market number, prices for the chances). Both must be priced,
# or the "market's" rate would be our own. Catches per target and everything per carry can't be scored: no book here
# prices targets or carries. (Targets come from the catches price over our catch rate, the same with props and without.)
RATES = {"pass_cmp": ("pass_att", ("pass_cmp",), ("pass_att",)), "pass_yds": ("pass_att", ("pass_yds",), ("pass_att",)),
         "rec_yds": ("targets", ("rec_yds",), ("rec",)),
         "pass_tds": ("pass_att", ("pass_tds",), ("pass_att",)),
         "rec_tds": ("targets", ("rec_tds", "anytime_td"), ("rec",))}


class Week(NamedTuple):
    season: int
    week: int

    @property
    def slate(self) -> str:
        return "%d week %d" % self


# --------------------------------------------------------------------------- what the week was projected from
def _games(con, w: Week) -> Dict[str, dict]:
    out = {}
    for r in con.execute("SELECT game_id, kickoff_utc, status FROM games WHERE season=? AND week=?"
                         " AND lower(COALESCE(status,'')) NOT IN ('postponed','canceled')", w):
        _s, _w, away, home = parse_game_id(r["game_id"]) or (0, 0, None, None)
        if away:
            out[r["game_id"]] = {"game_id": r["game_id"], "away": away, "home": home, "kickoff": r["kickoff_utc"],
                                 "final": (r["status"] or "").lower() == "final"}
    return out


def _runs(con, w: Week, games: Dict[str, dict]) -> Dict[str, int]:
    """{game_id: its last run before kickoff}; a game without one is not there."""
    return project.find_freeze_sources(con, w.season, w.week, games, dt.datetime.max.replace(tzinfo=dt.timezone.utc))[0]


def _changed_after(con, gid: str, run_id: int) -> bool:
    """True when the prices kept for the game are newer than the run."""
    made = project._parse_ts(con.execute("SELECT created_at FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()[0])
    for table in ("props", "team_totals", "game_lines"):
        last = project._parse_ts(con.execute("SELECT MAX(fetched_at) FROM %s WHERE game_id=?" % table, (gid,)).fetchone()[0])
        if last is not None and last > made:
            return True
    return False


def _results(con, w: Week, ids: Dict[str, str]) -> Dict[str, dict]:
    """{player_id: his row of the week} of everyone with a stat who played on offense (or has no snap count)."""
    out = {}
    for r in con.execute("SELECT * FROM player_week_stats WHERE season=? AND week=? AND dk_pts IS NOT NULL"
                         " AND (offense_snaps IS NULL OR offense_snaps>0)", w):
        pid = r["player_id"] or ids.get(r["gsis_id"])
        if pid:
            out[pid] = {k: r[k] if isinstance(r[k], str) else r[k] or 0.0 for k in r.keys()}
    return out


def _past_points(con, w: Week, ids: Dict[str, str]) -> Dict[str, Dict[int, float]]:
    """{player_id: {week: DraftKings points}} of his games with a stat this season before the week."""
    out: Dict[str, Dict[int, float]] = defaultdict(dict)
    for r in con.execute("SELECT week, gsis_id, player_id, dk_pts FROM player_week_stats WHERE season=? AND week<?"
                         " AND dk_pts IS NOT NULL AND (offense_snaps IS NULL OR offense_snaps>0)", w):
        out[r["player_id"] or ids.get(r["gsis_id"])][r["week"]] = r["dk_pts"]
    return out


def _add_zeros(con, w: Week, players: List[dict], results: Dict[str, dict], past: Dict[str, Dict[int, float]]) -> None:
    """The stats file leaves out a player who was on the field and did nothing. His 0 is a real result: without it only
    the better games of the small roles would count. Matched by team and name (the snap counts have no player id)."""
    weeks = defaultdict(set)
    for r in con.execute("SELECT team, search_name, week FROM offense_snaps WHERE season=? AND week<=?", w):
        weeks[(r["team"], r["search_name"])].add(r["week"])
    for p in players:
        pid = p["player_id"]
        on_field = weeks.get((norm_team(p["team"]), p["search_name"]), ())
        if w.week in on_field and pid not in results:
            results[pid] = defaultdict(float)
        for wk in on_field:
            if wk < w.week:
                past[pid].setdefault(wk, 0.0)


def _projected(con, run_id: int, gid: str) -> List[dict]:
    marks = ",".join("?" * len(project.POSITIONS))
    out = [dict(r) for r in con.execute(
        "SELECT f.player_id, f.name, f.position, f.team, f.game_id, f.mean, f.p10, f.p90, f.market_share, f.no_props,"
        " p.search_name,"
        " COALESCE(f.frozen_run_id, f.run_id) AS made FROM fp_projections f LEFT JOIN players p ON p.player_id=f.player_id"
        " WHERE f.run_id=? AND f.game_id=? AND f.scoring='dk' AND f.position IN (%s) ORDER BY f.player_id" % marks,
        (run_id, gid) + project.POSITIONS)]
    means = defaultdict(dict)
    for r in con.execute("SELECT player_id, stat, mean FROM stat_projections WHERE run_id=?", (run_id,)):
        means[r["player_id"]][r["stat"]] = r["mean"]
    saved = dict(con.execute("SELECT player_id, q FROM dk_quantiles WHERE run_id=?", (int(out[0]["made"]),)).fetchall()) if out else {}
    for p in out:
        p.update(means=means[p["player_id"]], saved=saved.get(p["player_id"]))
    return out


def _plays(p: dict) -> bool:
    return any(v > 0 for v in p["means"].values())


# --------------------------------------------------------------------------- ranges and the simulator
def _spread(w: Week, p: dict, ranges: List[Optional[dict]]) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], dict]:
    """(his simulated DraftKings points as saved, the same to place a result in, his simulated stats) as the run had
    them; None or {} when not known. The saved ones are moved a hair to fit the mean, so a real 0 would fall under every
    simulated 0 instead of sharing their place: results are placed in the draws themselves."""
    seed = "%d-%d-%s" % (w.season, w.week, p["player_id"])
    for r in ranges:
        d = simulate.fantasy_distribution(p["means"], seed=seed, ranges=r)[0]["dk"]
        if abs(d["p10"] - p["p10"]) <= SAME and abs(d["p90"] - p["p90"]) <= SAME:
            stats = simulate.simulate_stats(p["means"], seed=seed, ranges=r)
            return simulate.unpack_quantiles(p["saved"] or d["q"]), points_draws(stats, "dk"), stats
    q = simulate.unpack_quantiles(p["saved"]) if p["saved"] else None
    return q, q, {}


def _stats_scored(p: dict) -> List[str]:
    """The stats his position is projected for: a receiver's 0 carries say nothing about the simulator."""
    if p["position"] == "QB":
        return ["pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int", "rush_att", "rush_yds"]
    return (["rush_att", "rush_yds"] if p["position"] == "RB" else []) + ["targets", "rec", "rec_yds", "rec_tds"]


def _whole_game(con, players: List[dict]) -> Dict[str, dict]:
    """{player_id: his simulated stats} of a game simulated whole, {} for one that was not. Column k is one game."""
    r = con.execute("SELECT inputs FROM box_sim_inputs WHERE run_id=? AND game_id=?",
                    (players[0]["made"], players[0]["game_id"])).fetchone() if players else None
    return nfl_box_sim.player_games(r[0], simulate.N_SIMS)[0] if r else {}


def _ranges(t: scorecard.Tally, w: Week, players: List[dict], ranges: Callable, results: dict, past: dict,
            dk_avg: Dict[str, float], info: dict, whole: Dict[str, dict]) -> None:
    """One game's players on their simulated spreads. His spread is "if he is active" with props and without, so a
    player who did not play is left out in both groups. So is one projected for nothing at all (out, or a backup
    quarterback): he has no spread to judge. But one we gave 0 for having no props who did play counts, as our miss."""
    rows = []
    for p in players:
        x = results.get(p["player_id"])
        if not _plays(p) and not (p["no_props"] and x is not None):
            continue
        stats = whole.get(p["player_id"]) or {}
        if stats:
            q, draws = simulate.unpack_quantiles(p["saved"]), points_draws(stats, "dk")
        else:
            q, draws, stats = _spread(w, p, [ranges(p), None])
        src = "props" if (p["market_share"] or 0) >= MOSTLY_PROPS else "fill"
        if q is None:
            info["no_spread"] = info.get("no_spread", 0) + 1
            continue
        row = {"dk_player_id": p["player_id"], "game_id": p["game_id"], "team": p["team"], "position": p["position"],
               "proj": p["mean"], "q": q, "real": None if x is None else x["dk_pts"], "src": src,
               "draws": None if not whole else draws if stats else np.zeros(simulate.N_SIMS)}
        rows.append(row)
        if x is None:
            continue
        last = [pts for _wk, pts in sorted(past.get(p["player_id"], {}).items(), reverse=True)]
        scorecard.score_player(t, src, p["position"], draws, row["real"], last[:scorecard.SIMPLE_GAMES])
        for s in _stats_scored(p) if stats else ():
            t.add_part(src, s, stats[s], x[s])
        if src == "props" and dk_avg.get(p["player_id"]) is not None:
            t.add("points.miss", abs(p["mean"] - row["real"]))
            t.add("points.dk_avg", abs(dk_avg[p["player_id"]] - row["real"]))
    scorecard.score_totals(t, "nfl", rows)


# --------------------------------------------------------------------------- the props-off test
def _roster(con, team: str, players: List[dict], hist, kickoff: str) -> List[dict]:
    """The run's players of one team as usage.allocate_team wants them. All his numbers 0 = he was out (or a backup
    quarterback)."""
    dk = dict(con.execute("SELECT player_id, MAX(salary) FROM dk_salaries WHERE player_id IS NOT NULL AND kickoff_utc<=?"
                          " AND roster_positions NOT LIKE 'CPT%' GROUP BY player_id", (kickoff,)).fetchall())
    return [{"pid": p["player_id"], "pos": p["position"], "team": team, "on_dk": p["player_id"] in dk,
             "salary": dk.get(p["player_id"]), "hist": hist.get(p["player_id"]),
             "avail": float(_plays(p) or bool(p["no_props"])), "no_props": bool(p["no_props"])}
            for p in players if norm_team(p["team"]) == team]


def without_no_props(roster: List[dict]) -> List[dict]:
    return [dict(p, avail=0.0 if p["no_props"] else p["avail"]) for p in roster]


def _market(con, w: Week, player_ranges) -> Dict[str, dict]:
    got = nfl_ranges.resolve_market(props.market_consensus(con, *w), player_ranges, dict(
        con.execute("SELECT player_id, position FROM players").fetchall()))
    out: Dict[str, dict] = defaultdict(dict)
    for (pid, market), v in got.items():
        out[pid][market] = (v["mean"], v["n_books"])
    return out


def compare(t: scorecard.Tally, on: Dict[str, dict], off: Dict[str, dict], market: Dict[str, dict], results: dict) -> None:
    """One team's numbers with props and without against what happened: volume, and each rate given the real volume. The
    market's side is the price itself where the stat has one: the projection blends it with the team's other prices."""
    for pid, a in on.items():
        x, b, priced = results.get(pid), off[pid], market.get(pid) or {}
        if x is None:
            continue
        by_price = lambda s: priced[s][0] if s in priced else a[s]["mean"]  # noqa: E731
        for v in VOLUMES:
            if a[v]["source"] == "market":
                by_market = abs(by_price(v) - x[v])
                t.add("vol." + v, abs(b[v]["mean"] - x[v]) - by_market, by_market)
        for s, (v, stat_prices, volume_prices) in RATES.items():
            if min(a[v]["mean"], b[v]["mean"]) < MIN_VOLUME or not any(m in priced for m in stat_prices) \
                    or not any(m in priced for m in volume_prices):
                continue
            by_market = abs(by_price(s) / by_price(v) * x[v] - x[s])
            t.add("rate." + s, abs(b[s]["mean"] / b[v]["mean"] * x[v] - x[s]) - by_market, by_market)


# --------------------------------------------------------------------------- one week
def measure_week(con, w: Week) -> Tuple[Dict[str, scorecard.Row], Dict[str, Any]]:
    games = _games(con, w)
    runs = _runs(con, w, games)
    t = scorecard.Tally()
    info: Dict[str, Any] = {"games": len(runs), "left_out": []}
    gsis = dict(con.execute("SELECT gsis_id, player_id FROM players WHERE gsis_id IS NOT NULL").fetchall())
    player_ranges = nfl_ranges.NflRanges(con, w.season, w.week, gsis)
    of = lambda p: player_ranges.for_player(p["player_id"], p["position"])  # noqa: E731
    hist = usage.load_history(con, w.season, w.week, gsis)
    results, past, market = _results(con, w, gsis), _past_points(con, w, gsis), _market(con, w, player_ranges)
    ctx = build_team_contexts(con, w.season, w.week, {g: games[g] for g in runs})
    dk_avg = dict(con.execute("SELECT player_id, MAX(dk_avg_pts) FROM dk_salaries WHERE game_id LIKE ? AND player_id IS NOT"
                              " NULL GROUP BY player_id", ("%d_%02d_%%" % w,)).fetchall())
    for gid, run_id in sorted(runs.items()):
        players = _projected(con, run_id, gid)
        _add_zeros(con, w, players, results, past)
        _ranges(t, w, players, of, results, past, dk_avg, info, _whole_game(con, players))
        if _changed_after(con, gid, run_id):
            info["left_out"].append(gid)
            continue
        for team in (games[gid]["away"], games[gid]["home"]):
            roster = _roster(con, team, players, hist, games[gid]["kickoff"])
            if roster:
                on = usage.allocate_team(ctx[team], without_no_props(roster), market)[0]
                off = usage.allocate_team(ctx[team], [dict(p) for p in roster], {})[0]
                compare(t, on, off, market, results)
    return t.rows(), info


def _source(con, w: Week, games: Dict[str, dict], runs: Dict[str, int]) -> Dict[str, Any]:
    """What a week's score depends on; it is scored again when this changes (nflverse corrects stats for days)."""
    stats = con.execute("SELECT COUNT(*) AS players, COUNT(DISTINCT team) AS teams, ROUND(SUM(dk_pts), 1) AS dk_pts,"
                        " SUM(targets) AS targets, SUM(rush_att) AS rush_att, SUM(pass_att) AS pass_att, SUM(pass_cmp) AS pass_cmp"
                        " FROM player_week_stats WHERE season=? AND week=?", w).fetchone()
    snaps = con.execute("SELECT COUNT(DISTINCT team) AS snap_teams, COUNT(*) AS snap_players FROM offense_snaps"
                        " WHERE season=? AND week=?", w).fetchone()
    return {"method": METHOD, "runs": sorted(map(list, runs.items())), "games": len(games), **dict(stats), **dict(snaps)}


def due(con) -> List[Week]:
    """Weeks with every game final and every team's stats and snap counts in that are not scored yet, or changed since; newest first."""
    have = {r["slate"]: json.loads(r["info"]) for r in con.execute(
        "SELECT slate, info FROM scorecard_slates WHERE sport='nfl' AND kind='day'")}
    out = []
    for r in con.execute("SELECT DISTINCT season, week FROM projection_runs ORDER BY season DESC, week DESC").fetchall():
        w = Week(*r)
        games = _games(con, w)
        if w < FIRST_WEEK or not games or not all(g["final"] for g in games.values()):
            continue
        source = _source(con, w, games, _runs(con, w, games))
        if source["runs"] and min(source["teams"], source["snap_teams"]) >= 2 * len(games) \
                and have.get(w.slate, {}).get("source") != source:
            out.append(w)
    return out


def score_due(con, now: Optional[dt.datetime] = None, log=print) -> List[str]:
    done = []
    for w in due(con):
        try:
            games = _games(con, w)
            source = _source(con, w, games, _runs(con, w, games))
            rows, info = measure_week(con, w)
        except Exception as e:  # one odd week must not stop the others
            log("[FAIL] nfl scorecard, %s: %r" % (w.slate, e))
            continue
        played = max(g["kickoff"] or "" for g in games.values())
        scorecard.save(con, "nfl", "day", w.slate, played, rows, dict(info, source=source), counted=bool(rows), now=now)
        done.append(w.slate)
    return done
