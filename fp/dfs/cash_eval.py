"""Cash % on the Owner's uploaded double-ups (ADR 0029): what it would have said before lock, against who cashed.

Every Classic double-up with a full results file and a saved slate (fp.dfs.ownership_tuning.contests). For each:
  * projections: the last run before lock. "as shown" = that run as the site had it; its simulated numbers were not
    saved yet (runs before Cash % existed), so they are rebuilt from its stat means with the same seeds and the
    ranges of the time (checked: the rebuilt mean / Ceiling match the saved ones). NBA "today" = the same slate
    re-run from the run's inputs with today's settings (props as fetched before lock); NFL has no such re-run.
  * field: the field simulation with the fitted double-up settings (fp.dfs.settings). Those settings were tuned on
    these same contests, so the field is not held out.
  * every entry's final lineup in the results file gets a Cash % with the contest's real size, places paid, fee and
    prize; cashed = its rank was paid. The Owner's own entry is marked.
Judged two ways (ADR 0029): does Cash % beat guessing the paid share for every lineup (Brier score: mean squared gap,
lower is better), and do lineups given about x% cash about x% of the time. Entries of one contest share one night,
so a contest counts as one slate however many entries it has.

Evidence only, reads both databases, writes nothing:
python -m fp.dfs.cash_eval [--fp-db PATH] [--nba-db PATH] [--json PATH] [--workers N]
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sqlite3
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from fp import db, nba_db
from fp.contests import parse_lineup
from fp.dfs import cash, field, ownership
from fp.dfs import ownership_tuning as tuning
from fp.model import nba_simulate
from fp.model.simulate import fantasy_distribution, unpack_quantiles
from fp.names import search_name

BINS = (0.0, 0.2, 0.35, 0.5, 0.65, 0.8, 1.0001)


def _ro(path) -> sqlite3.Connection:
    con = sqlite3.connect("file:%s?mode=ro" % Path(path).resolve().as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    return con


# --------------------------------------------------------------------------- projections of a past run
def rebuilt_nba(con, run_id: int, game_day: str) -> Dict[str, dict]:
    """{player_id: {proj, sd, market_share, out, tagged, source, q, saved}} of an old run, simulated again."""
    settings = json.loads(con.execute("SELECT settings FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()[0] or "{}")
    if settings.get("ranges"):
        raise ValueError("run %d has player ranges: its simulated numbers are saved, nothing to rebuild" % run_id)
    means = defaultdict(dict)
    for r in con.execute("SELECT player_id, stat, mean FROM stat_projections WHERE run_id=?", (run_id,)):
        if r["stat"] in nba_db.STATS:
            means[r["player_id"]][r["stat"]] = r["mean"]
    out = {}
    for r in con.execute("SELECT player_id, mean, sd, p90, minutes, minutes_source, status, market_share FROM fp_projections"
                         " WHERE run_id=? AND scoring='dk' AND frozen_run_id IS NULL", (run_id,)):
        is_out = r["status"] == "OUT" or r["minutes_source"] == "out"
        sim = None if is_out else nba_simulate.simulate_player(
            means[r["player_id"]], r["minutes"], nba_simulate.seed_for(game_day, r["player_id"]))
        out[r["player_id"]] = {"proj": r["mean"], "sd": r["sd"], "market_share": r["market_share"], "out": is_out,
                               "tagged": r["status"] in cash.NBA_TAGGED, "source": r["minutes_source"],
                               "q": None if sim is None else unpack_quantiles(sim["q"]),
                               "saved": (r["mean"], r["p90"]), "rebuilt": None if sim is None else (sim["mean"], sim["p90"])}
    return out


def today_nba(con, run_id: int, game_day: str) -> Dict[str, dict]:
    """The same run's inputs projected again with today's settings; props as fetched by the run's time."""
    from fp.model import nba_backtest, nba_project, nba_props
    run = con.execute("SELECT created_at FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()
    rows = [dict(r) for r in con.execute(
        "SELECT player_id, market, book, fetched_at, line, over_price, under_price FROM props"
        " WHERE game_day=? AND player_id IS NOT NULL AND fetched_at <= ?", (game_day, run["created_at"]))]
    res = nba_project.compute_run(con, game_day, ownership.utc(run["created_at"]),
                                  settings=nba_backtest._effective_settings(con, None, {}),
                                  snapshot=nba_backtest._snapshot(con, run_id),
                                  cons=nba_props.consensus_from_rows(rows), freeze=False)
    q = dict(res["quantiles"])
    out = {}
    for r in res["fp_rows"]:
        pid, is_out = r[0], r[11] == "out" or r[19] == "OUT"
        out[pid] = {"proj": r[12], "sd": r[15], "market_share": r[13], "out": is_out,
                    "tagged": r[19] in cash.NBA_TAGGED, "source": r[11],
                    "q": None if is_out or pid not in q else unpack_quantiles(q[pid])}
    return out


def rebuilt_nfl(con, run_id: int, season: int, week: int) -> Dict[str, dict]:
    """Old NFL run (before player ranges), simulated again: offense from its stat means, DST from its stat means and
    the opponent's implied points (its points-allowed mean less the fitted offset)."""
    from fp.model import dst
    means = defaultdict(dict)
    for r in con.execute("SELECT player_id, stat, mean FROM stat_projections WHERE run_id=?", (run_id,)):
        means[r["player_id"]][r["stat"]] = r["mean"]
    # The injuries table holds only the latest statuses, not what was known before this old lock, so past slates
    # assume every player plays (a player who sat scores 0 in the actual results either way).
    offset = dst.params()["pa"]["offset"]
    out = {}
    for r in con.execute("SELECT player_id, position, mean, sd, p90, market_share FROM fp_projections"
                         " WHERE run_id=? AND scoring='dk' AND position IN ('QB','RB','WR','TE','DST')", (run_id,)):
        pid, m = r["player_id"], means[r["player_id"]]
        if r["position"] == "DST":
            pts, _ = dst.dst_draws(m, round(m["pts_allowed"] - offset, 2), pid)
            sim = fantasy_summary(pts)
        else:
            d = fantasy_distribution(m, seed=f"{season}-{week}-{pid}")[0]["dk"]
            sim = {"mean": d["mean"], "p90": d["p90"], "q": unpack_quantiles(d["q"])}
        out[pid] = {"proj": r["mean"], "sd": r["sd"], "market_share": r["market_share"],
                    "out": False, "tagged": False,
                    "source": None, "q": sim["q"], "saved": (r["mean"], r["p90"]), "rebuilt": (sim["mean"], sim["p90"])}
    return out


def fantasy_summary(pts: np.ndarray) -> dict:
    from fp.model.simulate import quantile_grid, summarize
    s = summarize(pts)
    return {"mean": s["mean"], "p90": s["p90"], "q": unpack_quantiles(quantile_grid(pts))}


# --------------------------------------------------------------------------- one contest
def slate_players(con, sport: str, gid: int, proj: Dict[str, dict]) -> List[dict]:
    col = ownership.START[sport]
    out = []
    for r in con.execute(f"SELECT dk_player_id, player_id, name, team, position, roster_positions, salary, game_id,"
                         f" {col} AS start FROM dk_salaries WHERE draft_group_id=? ORDER BY dk_player_id", (gid,)):
        p = proj.get(r["player_id"]) or {}
        out.append(dict(dict(r), proj=p.get("proj"), sd=p.get("sd"), market_share=p.get("market_share"),
                        out=bool(p.get("out")), tagged=bool(p.get("tagged")), q=p.get("q"), source=p.get("source")))
    return out


def entries_of(fcon, c: dict, players: List[dict]) -> List[dict]:
    """Every entry of the contest whose lineup is fully on the slate: {ids, cashed, owner, rank}."""
    info = fcon.execute("SELECT places_paid FROM dk_entries WHERE contest_key=? LIMIT 1", (c["contest_key"],)).fetchone()
    mine = {r[0] for r in fcon.execute("SELECT entry_key FROM dk_entries WHERE contest_key=?", (c["contest_key"],))}
    by_name = {}
    for p in players:
        by_name.setdefault(search_name(p["name"]), p["dk_player_id"])
    out = []
    for r in fcon.execute("SELECT entry_key, rank, lineup FROM dk_contest_standings WHERE contest_key=?",
                          (c["contest_key"],)):
        ids = [by_name.get(search_name(n)) for _, n in parse_lineup(r["lineup"], c["sport"])]
        if len(ids) == len(field.SLOTS[c["sport"]]) and None not in ids:
            out.append({"ids": ids, "cashed": r["rank"] <= info["places_paid"], "owner": r["entry_key"] in mine,
                        "rank": r["rank"]})
    return out


def score_contest(fcon, con, c: dict, proj: Dict[str, dict], label: str) -> dict:
    e = fcon.execute("SELECT contest_entries, places_paid, entry_fee, prize_pool FROM dk_entries WHERE contest_key=?"
                     " LIMIT 1", (c["contest_key"],)).fetchone()
    contest = {"entries": e["contest_entries"], "paid": e["places_paid"], "fee": e["entry_fee"],
               "prize": e["prize_pool"] / e["places_paid"]}
    players = slate_players(con, c["sport"], c["gid"], proj)
    sl = ownership.slate(con, c["sport"], c["gid"])
    fld = field.simulate(c["sport"], players, ownership.settings_for(c["sport"], sl["games"]), ownership.N_LINEUPS,
                         seed=c["gid"])
    ent = entries_of(fcon, c, players)
    res = cash.simulate(c["sport"], [p for p in players if p["proj"] is not None],
                        [x["ids"] for x in ent], fld, contest, seed=(c["gid"], 0))
    pred = np.array([r["cash"] for r in res["lineups"]])
    got = np.array([x["cashed"] for x in ent], dtype=float)
    share = contest["paid"] / contest["entries"]
    owner = [(float(p), bool(g)) for p, g, x in zip(pred, got, ent) if x["owner"]]
    return {"contest": c["name"], "date": c["date"], "sport": c["sport"], "projections": label,
            "entries": contest["entries"], "scored": len(ent), "paid_share": round(share, 3),
            "mean_cash": round(float(pred.mean()), 3), "actual_share": round(float(got.mean()), 3),
            "brier": round(float(((pred - got) ** 2).mean()), 4), "brier_guess": round(float(((share - got) ** 2).mean()), 4),
            "owner": owner, "pred": pred.round(4).tolist(), "cashed": got.tolist(),
            "no_prop_bias": no_prop_bias(con, c, players) if c["sport"] == "nba" else None}


def no_prop_bias(con, c: dict, players: List[dict]) -> Optional[dict]:
    """Projected minus actual DK of the slate's players who played, by where their minutes came from."""
    games = {p["game_id"] for p in players}
    act = {}
    for r in con.execute("SELECT player_id, pts, reb, ast, fg3m, stl, blk, tov FROM box_scores WHERE played=1 AND"
                         " minutes>0 AND game_id IN (%s)" % ",".join("?" * len(games)), list(games)):
        act[r["player_id"]] = cash_dk(dict(r))
    out = defaultdict(list)
    for p in players:
        if p["proj"] is not None and not p["out"] and p["player_id"] in act:
            out["props" if p["source"] == "props" else "no props"].append(p["proj"] - act[p["player_id"]])
    return {k: {"n": len(v), "bias": round(float(np.mean(v)), 2)} for k, v in out.items()}


def cash_dk(r: dict) -> float:
    from fp import nba_markets
    return nba_markets.dk_points(r) + nba_markets.dk_bonus(r)


# --------------------------------------------------------------------------- all of them
def calibration(rows: List[dict]) -> List[dict]:
    pred = np.concatenate([r["pred"] for r in rows])
    got = np.concatenate([r["cashed"] for r in rows])
    out = []
    for lo, hi in zip(BINS[:-1], BINS[1:]):
        m = (pred >= lo) & (pred < hi)
        if m.any():
            out.append({"given": "%d-%d%%" % (100 * lo, min(100, 100 * hi)), "lineups": int(m.sum()),
                        "contests": len({r["contest"] + r["date"] for r in rows if any(lo <= p < hi for p in r["pred"])}),
                        "mean_given": round(float(pred[m].mean()), 3), "cashed": round(float(got[m].mean()), 3)})
    return out


def score_one(job) -> List[dict]:
    """Both rows of one contest (NBA: as shown and today; NFL: as shown); [] with a reason when it has no run."""
    fp_path, nba_path, c = job
    print("[..] %s %s" % (c["name"], c["date"]), flush=True)
    fcon, ncon = _ro(fp_path), _ro(nba_path)
    con = ncon if c["sport"] == "nba" else fcon
    sl = ownership.slate(con, c["sport"], c["gid"])
    rid = ownership.run_at(con, sl, sl["lock"] - timedelta(seconds=1))
    if rid is None:
        return [{"skipped": "%s %s: no projections before lock" % (c["name"], c["date"])}]
    if c["sport"] == "nba":
        gd = con.execute("SELECT game_day FROM projection_runs WHERE run_id=?", (rid,)).fetchone()[0]
        shown = rebuilt_nba(con, rid, gd)
        rows = [score_contest(fcon, con, c, shown, "as shown"), score_contest(fcon, con, c, today_nba(con, rid, gd), "today")]
    else:
        shown = rebuilt_nfl(con, rid, *sl["key"])
        rows = [score_contest(fcon, con, c, shown, "as shown")]
    gap = [abs(a - b) for p in shown.values() if p.get("rebuilt") for a, b in zip(p["saved"], p["rebuilt"])]
    rows[0]["rebuild_gap"] = round(max(gap), 3) if gap else None
    return rows


def run(fp_path: str, nba_path: str, workers: int = 4, sport: Optional[str] = None) -> dict:
    found, skipped = tuning.contests(_ro(fp_path), _ro(nba_path))
    found = [c for c in found if sport in (None, c["sport"])]
    jobs = [(fp_path, nba_path, c) for c in found]
    with mp.Pool(min(workers, len(jobs) or 1), maxtasksperchild=1) as pool:     # a fresh process per contest
        done = pool.map(score_one, jobs, chunksize=1)
    rows = [r for got in done for r in got if "skipped" not in r]
    skipped += [r["skipped"] for got in done for r in got if "skipped" in r]
    groups = {}
    for key in sorted({(r["sport"], r["projections"]) for r in rows}):
        g = [r for r in rows if (r["sport"], r["projections"]) == key]
        groups["%s %s" % key] = {
            "contests": len(g), "lineups": sum(r["scored"] for r in g),
            "contests_beating_the_guess": sum(r["brier"] < r["brier_guess"] for r in g),
            "brier": round(float(np.mean([r["brier"] for r in g])), 4),
            "brier_guess": round(float(np.mean([r["brier_guess"] for r in g])), 4),
            "calibration": calibration(g)}
    return {"contests": rows, "groups": groups, "skipped": skipped}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fp-db", default=str(db.DB_PATH))
    ap.add_argument("--nba-db", default=str(nba_db.DB_PATH))
    ap.add_argument("--json", default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--sport", choices=("nfl", "nba"), default=None)
    a = ap.parse_args()
    res = run(a.fp_db, a.nba_db, a.workers, a.sport)
    for r in res["contests"]:
        print("%-45s %s %-8s entries %5d scored %5d paid %.3f | Cash %% avg %.3f cashed %.3f | Brier %.4f guess %.4f"
              " | yours %s | rebuild gap %s | no-prop bias %s" % (
                  r["contest"][:45], r["date"][:10], r["projections"], r["entries"], r["scored"], r["paid_share"],
                  r["mean_cash"], r["actual_share"], r["brier"], r["brier_guess"],
                  [(round(p, 3), g) for p, g in r["owner"]], r.get("rebuild_gap"), r["no_prop_bias"]))
    for k, g in res["groups"].items():
        print(k, {x: y for x, y in g.items() if x != "calibration"})
        for b in g["calibration"]:
            print("   ", b)
    print("skipped:", res["skipped"])
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
