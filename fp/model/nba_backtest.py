"""NBA daily backtest (#13): finished game days scored against the box scores.

Variant 'live' = the frozen pre-tip projections: for each final game, the latest run of that game day created
before the game's tip that has (live, not frozen-copied) DK rows for the game. Actuals come from ESPN box
scores (DK points incl. the DD/TD bonus). Rows go to backtest_rows, one summary per day to backtest_days;
scoring a day again replaces both (idempotent). Read it through summary() / GET /api/nba/backtest.

Re-run variants (#14): every other variant re-runs the same source run per game (nba_project.compute_run on that
run's own status/team snapshot, freeze off) with settings or options changed. 'rerun' changes nothing and must equal
'live' (metrics.mismatch_vs_live); compare() pairs each variant against 'rerun' (same code, same inputs). A game whose
inputs (props, game lines, team totals) were fetched after its source run, or whose source run predates a box score
of an earlier day, cannot be reproduced and is left out of every non-live variant (metrics.not_reproducible_games).

Time is always compared as aware datetimes (stored strings mix 'Z', '+00:00' and naive forms).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
import statistics
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from fp import nba_db, nba_markets
from fp.model import nba_props
from fp.model.nba_project import _ts, compute_run
from fp.names import search_name

PROVEN_DAYS = 10
MINUTES_BAND = 7.7   # fixed yardstick for minutes_coverage: the old minutes sd 6 -> +- 7.7, clipped to 0..48 (the
# simulation's own minutes range is per player since ADR 0029)
VARIANTS: "OrderedDict[str, Dict[str, Any]]" = OrderedDict([
    ("live", {"label": "What the site showed", "settings": {}, "options": {}}),
    ("rerun", {"label": "Re-run, same settings (check: should equal live)", "settings": {}, "options": {}}),
    ("points_only", {"label": "Minutes implied by the points prop only", "settings": {},
                     "options": {"implied_weights": {"pts": 1.0}}}),
    ("rates_before", {"label": "Rates as before Dec 11, 2026 (seasons 1/.5/.25/.125 for every stat, no recency, "
                               "shrinkage 150)",
                      "settings": {"season_weights": [1.0, 0.5, 0.25, 0.125]}, "options": {}}),
    ("points_fit", {"label": "Points fit turned on for runs from before it, Dec 2026 (ADR 0019); later runs unchanged",
                    "settings": {"points_fit": True, "minutes_warning": 40.0}, "options": {}}),
    ("props_not_locked", {"label": "Points fit: prop players' minutes not locked (before ADR 0044)",
                        "settings": {"props_locked": False}, "options": {}}),
    ("fill_fit", {"label": "Fitted fill: no-prop players' minutes fitted on box scores (ADR 0031)",
                  "settings": {"fill_fit": nba_db.DEFAULT_SETTINGS["fill_fit"], "play_chance": None, "early_minutes": None},
                  "options": {}}),
    ("fill_old", {"label": "Fill before ADR 0031: last 10 games, starters at least 27, strict position groups",
                  "settings": {"fill_fit": None, "play_chance": None, "early_minutes": None},
                  "options": {}}),
    ("play_chance", {"label": "No-prop players: chance to play x minutes if he plays (ADR 0032)",
                     "settings": {"fill_fit": nba_db.DEFAULT_SETTINGS["fill_fit"],
                                  "play_chance": nba_db.DEFAULT_SETTINGS["play_chance"], "early_minutes": None},
                     "options": {}}),
    ("ranges_before", {"label": "Floor/Median/Ceiling ranges as before Dec 21, 2026 (the same for every player; a chance to "
                                 "play stays)",
                       "settings": {"ranges": None}, "options": {}}),
    ("points_one_curve", {"label": "Points as Dec 21 to 24, 2026: one curve for both the average and the range (before "
                                   "ADR 0038)",
                          "settings": {"ranges": nba_db.RANGES_DEC21}, "options": {}}),
    ("one_sided_before", {"label": "One-sided prices as before Dec 24, 2026 (4.5% book cut instead of 8%, ADR 0039)",
                          "settings": {"one_sided_hold": nba_db.ONE_SIDED_HOLD_BEFORE}, "options": {}}),
    ("players_alone", {"label": "Every player simulated by himself, as before Dec 25, 2026 (before ADR 0043)",
                       "settings": {"box_sim": None}, "options": {}}),
    ("props_off", {"label": "Props off: every player prop hidden, team totals still on (how good our own minutes and "
                            "rates are, ADR 0033)", "settings": {}, "options": {"props_off": True}}),
    ("props_off_early", {"label": "Props off, minutes from the model for before the props are up (ADR 0045)",
                         "settings": {k: nba_db.DEFAULT_SETTINGS[k] for k in ("fill_fit", "play_chance", "early_minutes")},
                         "options": {"props_off": True}}),
    ("props_off_fill", {"label": "Props off, minutes from the fill as before ADR 0045",
                        "settings": {"fill_fit": nba_db.DEFAULT_SETTINGS["fill_fit"],
                                     "play_chance": nba_db.DEFAULT_SETTINGS["play_chance"], "early_minutes": None},
                        "options": {"props_off": True}}),
])


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 3)


def _mean(xs: List[float]) -> Optional[float]:
    return sum(xs) / len(xs) if xs else None


def _rmse(xs: List[float]) -> Optional[float]:
    return math.sqrt(sum(x * x for x in xs) / len(xs)) if xs else None


def _share(flags: List[bool]) -> Optional[float]:
    return sum(1 for f in flags if f) / len(flags) if flags else None


def metrics(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Metrics of backtest rows (dicts with the backtest_rows columns). Pure; used per day and pooled."""
    E = [r for r in rows if r["run_id"] is not None and r["resolved"] != "unresolved"
         and not (r["proj_minutes"] == 0 and r["act_minutes"] == 0)]
    em = [r for r in E if r["proj_minutes"] is not None]
    mins = [r["proj_minutes"] - r["act_minutes"] for r in em]
    dks = [r["proj_dk"] - r["act_dk"] for r in E]
    C = [r for r in E if r["p10"] is not None and r["p90"] is not None and (r["proj_minutes"] or 0) > 0]
    p50 = [r for r in C if r["p50"] is not None]
    mc = [r for r in E if (r["proj_minutes"] or 0) > 0]   # projected DNPs (0 minutes) count as misses
    base = [r for r in E if r["base_dk"] is not None]
    mae_base = _mean([abs(r["base_dk"] - r["act_dk"]) for r in base])
    mae_same = _mean([abs(r["proj_dk"] - r["act_dk"]) for r in base])
    skill = None if not base or not mae_base else 1 - mae_same / mae_base
    unproj = [r for r in rows if r["run_id"] is None]
    return {
        "n": len(E),
        "minutes_mae": _r(_mean([abs(x) for x in mins])), "minutes_bias": _r(_mean(mins)),
        "minutes_rmse": _r(_rmse(mins)),
        "dk_mae": _r(_mean([abs(x) for x in dks])), "dk_bias": _r(_mean(dks)), "dk_rmse": _r(_rmse(dks)),
        "coverage_n": len(C),
        "coverage": _r(_share([r["p10"] <= r["act_dk"] <= r["p90"] for r in C])),
        "below_floor": _r(_share([r["act_dk"] < r["p10"] for r in C])),
        "above_ceiling": _r(_share([r["act_dk"] > r["p90"] for r in C])),
        "below_p50": _r(_share([r["act_dk"] < r["p50"] for r in p50])),
        "minutes_coverage_n": len(mc),
        "minutes_coverage": _r(_share([max(0.0, r["proj_minutes"] - MINUTES_BAND) <= r["act_minutes"]
                                       <= min(48.0, r["proj_minutes"] + MINUTES_BAND) for r in mc])),
        "base_n": len(base), "dk_mae_base": _r(mae_base), "dk_mae_same": _r(mae_same), "skill": _r(skill),
        "dnp": sum(1 for r in E if (r["proj_minutes"] or 0) > 0 and r["played"] == 0),
        "out_played": sum(1 for r in rows if r["status"] == "OUT" and r["played"] == 1),
        "unprojected": len(unproj), "unprojected_minutes": _r(sum(r["act_minutes"] for r in unproj)),
        "unresolved": sum(1 for r in rows if r["resolved"] == "unresolved"),
        "name_matched": sum(1 for r in rows if r["resolved"] == "name"),
    }


def _actual_dk(b: sqlite3.Row) -> float:
    if not b["played"]:
        return 0.0
    stats = {s: b[s] for s in nba_db.STATS}
    return nba_markets.dk_points(stats) + nba_markets.dk_bonus(stats)


def _live_projected(con, rid, gid) -> List[Dict[str, Any]]:
    """The source run's own (not frozen-copied) DK rows of one game, as the dicts _score_game scores."""
    return [dict(r) for r in con.execute(
        "SELECT f.player_id, f.team, f.minutes, f.minutes_source, f.status, f.mean, f.p10, f.p50, f.p90, "
        "p.search_name FROM fp_projections f LEFT JOIN players p ON p.player_id = f.player_id "
        "WHERE f.run_id=? AND f.game_id=? AND f.scoring='dk' AND f.frozen_run_id IS NULL", (rid, gid))]


def match_boxes(boxes, projected) -> tuple:
    """A game's box rows -> ({player_id: (box row, 'id' or 'name')}, the rows with minutes that match nobody). A
    projected player without a row, on a team of the second list, may have played: his result is unresolved."""
    by_id = {b["player_id"]: b for b in boxes if b["player_id"]}
    loose = [b for b in boxes if not b["player_id"]]
    claimed = set()
    found = {}
    for p in projected:
        if p["player_id"] in by_id:
            found[p["player_id"]] = (by_id[p["player_id"]], "id")
            continue
        for b in loose:
            if b["espn_player_id"] not in claimed and b["team"] == p["team"] and p["search_name"] \
                    and search_name(b["name"]) == p["search_name"]:
                claimed.add(b["espn_player_id"])
                found[p["player_id"]] = (b, "name")
                break
    return found, [b for b in loose if b["espn_player_id"] not in claimed and (b["minutes"] or 0) > 0]


def _score_game(con, day, gid, tip, rid, kept_base, projected, variant="live") -> Dict[str, Any]:
    """-> {'rows': [row dicts], 'unmatched_box': n, 'unmatched_minutes': m} for one game, its source run id and the
    projected rows (dicts: player_id, team, minutes, minutes_source, status, mean, p10, p50, p90, search_name)."""
    boxes = con.execute("SELECT * FROM box_scores WHERE game_id=?", (gid,)).fetchall()
    found, left = match_boxes(boxes, projected)
    left_teams = {b["team"] for b in left}
    bases = {}
    for r in con.execute("SELECT player_id, dk_avg_pts, fetched_at FROM dk_salaries WHERE game_id=? "
                         "AND dk_avg_pts IS NOT NULL AND player_id IS NOT NULL ORDER BY fetched_at", (gid,)):
        t = _ts(r["fetched_at"])
        if t is not None and t < tip and r["player_id"] not in bases:
            bases[r["player_id"]] = r["dk_avg_pts"]
    rows = []
    for p in projected:
        pid = p["player_id"]
        b, how = found.get(pid, (None, None))
        if b is None:
            how = "unresolved" if p["team"] in left_teams else "none"
        rows.append({
            "game_day": day, "variant": variant, "player_id": pid, "game_id": gid, "run_id": rid, "team": p["team"],
            "minutes_source": p["minutes_source"], "status": p["status"], "proj_minutes": p["minutes"],
            "proj_dk": p["mean"], "p10": p["p10"], "p50": p["p50"], "p90": p["p90"],
            "base_dk": kept_base.get(pid, bases.get(pid)),
            "act_minutes": float(b["minutes"] or 0) if b is not None else 0.0,
            "act_dk": _actual_dk(b) if b is not None else 0.0,
            "played": 1 if b is not None and b["played"] else 0, "resolved": how})
    ids = {p["player_id"] for p in projected}
    for b in boxes:
        if b["player_id"] and b["played"] and b["player_id"] not in ids:
            rows.append({
                "game_day": day, "variant": variant, "player_id": b["player_id"], "game_id": gid, "run_id": None,
                "team": b["team"], "minutes_source": None, "status": None, "proj_minutes": None, "proj_dk": None,
                "p10": None, "p50": None, "p90": None, "base_dk": kept_base.get(b["player_id"]),
                "act_minutes": float(b["minutes"] or 0), "act_dk": _actual_dk(b), "played": 1, "resolved": "id"})
    return {"rows": rows, "unmatched_box": len(left), "unmatched_minutes": sum(b["minutes"] for b in left)}


_COLS = ("game_day", "variant", "player_id", "game_id", "run_id", "team", "minutes_source", "status", "proj_minutes",
         "proj_dk", "p10", "p50", "p90", "base_dk", "act_minutes", "act_dk", "played", "resolved")


def _plan(con, game_day: str) -> Dict[str, Any]:
    """The day's games sorted into pending / skipped / scorable, each scorable with its source run (the latest
    run created before the tip that has live DK rows for the game): {'games': [(gid, tip, run_id, settings_json,
    created_at)], 'skipped': n, 'pending': n}. One rule for every variant."""
    games = con.execute("SELECT game_id, tip_utc, status FROM games WHERE game_day=? "
                        "AND COALESCE(status,'') NOT IN ('postponed','canceled')", (game_day,)).fetchall()
    runs = []
    for r in con.execute("SELECT run_id, created_at, settings FROM projection_runs WHERE game_day=?", (game_day,)):
        t = _ts(r["created_at"])
        if t is not None:
            runs.append((t, r["run_id"], r["settings"]))
    runs.sort(reverse=True)
    out = {"games": [], "skipped": 0, "pending": 0}
    for g in games:
        gid = g["game_id"]
        ready = g["status"] == "final" and con.execute(
            "SELECT 1 FROM team_box_scores WHERE game_id=? LIMIT 1", (gid,)).fetchone()
        if not ready:
            out["pending"] += 1
            continue
        tip = _ts(g["tip_utc"])
        src = None
        if tip is not None:
            for t, rid, settings in runs:
                if t < tip and con.execute(
                        "SELECT 1 FROM fp_projections WHERE run_id=? AND game_id=? AND scoring='dk' "
                        "AND frozen_run_id IS NULL LIMIT 1", (rid, gid)).fetchone():
                    src = (rid, settings, t)
                    break
        if src is None:
            out["skipped"] += 1
            continue
        out["games"].append((gid, tip, src[0], src[1], src[2]))
    return out


def _dedupe(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    projected_ids = {r["player_id"] for r in rows if r["run_id"] is not None}
    seen = set()
    kept = []
    for r in rows:   # a player has one row a day: projected rows win over "played without a projection"
        if r["run_id"] is None and (r["player_id"] in projected_ids or r["player_id"] in seen):
            continue
        seen.add(r["player_id"])
        kept.append(r)
    return kept


def _store(con, game_day, variant, rows, scored, skipped, pending, settings, run_ids, extra, now,
           keep_empty=False):
    with con:
        con.execute("DELETE FROM backtest_rows WHERE game_day=? AND variant=?", (game_day, variant))
        con.execute("DELETE FROM backtest_days WHERE game_day=? AND variant=?", (game_day, variant))
        if not scored and not keep_empty:
            return None
        con.executemany("INSERT INTO backtest_rows (%s) VALUES (%s)" % (", ".join(_COLS), ",".join("?" * len(_COLS))),
                        [tuple(r[c] for c in _COLS) for r in rows])
        m = metrics(rows)
        m.update(extra)
        con.execute(
            "INSERT INTO backtest_days (game_day, variant, scored_at, settings, run_ids, games_scored, games_skipped, "
            "games_pending, metrics) VALUES (?,?,?,?,?,?,?,?,?)",
            (game_day, variant, now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             json.dumps(sorted(settings)), ",".join(str(i) for i in sorted(run_ids)), scored, skipped, pending,
             json.dumps(m)))
    return m if scored else None


def _kept_base(con, game_day, variant) -> Dict[str, float]:
    return {r["player_id"]: r["base_dk"] for r in con.execute(
        "SELECT player_id, base_dk FROM backtest_rows WHERE game_day=? AND variant=? AND base_dk IS NOT NULL",
        (game_day, variant))}


def _score_live(con, game_day, plan, now) -> Optional[Dict[str, Any]]:
    kept_base = _kept_base(con, game_day, "live")
    rows: List[Dict[str, Any]] = []
    used: Dict[int, Optional[str]] = {}
    unmatched_box, unmatched_minutes = 0, 0.0
    for gid, tip, rid, settings, _created in plan["games"]:
        res = _score_game(con, game_day, gid, tip, rid, kept_base, _live_projected(con, rid, gid))
        rows += res["rows"]
        unmatched_box += res["unmatched_box"]
        unmatched_minutes += res["unmatched_minutes"]
        used[rid] = settings
    return _store(con, game_day, "live", _dedupe(rows), len(plan["games"]), plan["skipped"], plan["pending"],
                  {s for s in used.values() if s}, used.keys(),
                  {"unmatched_box": unmatched_box, "unmatched_minutes": _r(unmatched_minutes)}, now)


def _later_than(values, created: dt.datetime) -> bool:
    for v in values:
        t = _ts(v)
        if t is not None and t > created:
            return True
    return False


def _not_reproducible(con, game_day: str, plan: Dict[str, Any]) -> Dict[str, str]:
    """{game_id: why} for scorable games whose inputs changed after their source run: props / game lines / team
    totals fetched later, or (whole run) a box score of an earlier game day fetched later."""
    out: Dict[str, str] = {}
    late_box: Dict[int, bool] = {}
    for gid, _tip, rid, _settings, created in plan["games"]:
        if rid not in late_box:
            late_box[rid] = _later_than(
                (r[0] for r in con.execute(
                    "SELECT DISTINCT t.fetched_at FROM team_box_scores t JOIN games g ON g.game_id=t.game_id "
                    "WHERE g.game_day < ?", (game_day,))), created)
        if late_box[rid]:
            out[gid] = "box scores fetched after the run"
            continue
        for table in ("props", "game_lines", "team_totals"):
            if _later_than((r[0] for r in con.execute(
                    "SELECT DISTINCT fetched_at FROM %s WHERE game_id=?" % table, (gid,))), created):
                out[gid] = "%s fetched after the run" % table
                break
    return out


def _effective_settings(con, run_settings: Optional[str], override: Dict[str, Any]) -> Dict[str, Any]:
    base = dict(nba_db.DEFAULT_SETTINGS)
    stored = {}
    if run_settings:
        try:
            stored = json.loads(run_settings)
        except ValueError:
            pass
    if "points_fit" not in stored:   # a run before ADR 0019 (or with no stored settings) re-runs the old way
        stored["points_fit"] = False
    stored.setdefault("fill_fit", None)   # a run before ADR 0031 re-runs with the fill it had
    stored.setdefault("play_chance", None)   # a run before ADR 0032 had no chance to play
    stored.setdefault("props_locked", False)   # a run before ADR 0044 re-runs with the points fit
    stored.setdefault("early_minutes", None)   # nor one before ADR 0045 its minutes before the props
    stored.setdefault("questionable_share", None)   # a run before ADR 0046; the optimizer's setting, no projection uses it
    if "ranges" not in stored:       # a run before ADR 0029 re-runs with the old fixed ranges
        stored["ranges"] = None
    stored.setdefault("one_sided_hold", nba_db.ONE_SIDED_HOLD_BEFORE)   # a run before ADR 0039 had the smaller cut
    stored.setdefault("box_sim", None)   # a run before ADR 0043 drew every player by himself
    base.update(stored)
    base.update(override)
    return base


def _snapshot(con, rid) -> Dict[str, Dict[str, Any]]:
    return {r["player_id"]: {"team": r["team"], "status": r["status"], "status_source": r["status_source"],
                             "starter": r["starter"], "position": r["position"]}
            for r in con.execute(
                "SELECT player_id, team, status, status_source, starter, position FROM fp_projections "
                "WHERE run_id=? AND scoring='dk' AND frozen_run_id IS NULL", (rid,))}


_MISMATCH_COLS = ("proj_minutes", "proj_dk", "p10", "p50", "p90")


def _mismatch(live: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> int:
    a = {r["player_id"]: r for r in live}
    b = {r["player_id"]: r for r in rows}
    n = 0
    for pid in set(a) | set(b):
        if pid not in a or pid not in b:
            n += 1
            continue
        for c in _MISMATCH_COLS:
            x, y = a[pid][c], b[pid][c]
            if (x is None) != (y is None) or (x is not None and abs(x - y) > 1e-6):
                n += 1
                break
    return n


def replay(con, game_day: str, plan: Dict[str, Any], left_out, override: Dict[str, Any], options: Dict[str, Any],
           cons_of):
    """Every source run of the day projected again on its own inputs, without the games in left_out: yields (its games
    from the plan, the settings used, nba_project.compute_run's result). options {"props_off": True}: no player props.
    cons_of: nba_props.consensus_by_hold of the day, asked for each run's own cut."""
    by_run: Dict[int, List[tuple]] = {}
    for g in plan["games"]:
        if g[0] not in left_out:
            by_run.setdefault(g[2], []).append(g)
    for rid, games in sorted(by_run.items()):
        eff = _effective_settings(con, games[0][3], override)
        cons = {} if options.get("props_off") else cons_of(nba_props.one_sided_hold(eff))
        yield games, eff, compute_run(con, game_day, games[0][4], settings=eff, options=options,
                                      snapshot=_snapshot(con, rid), cons=cons, freeze=False)


def projected_rows(res: Optional[Dict[str, Any]], gid: str, names: Dict[str, str]) -> List[Dict[str, Any]]:
    """One game's rows of a compute_run result, as the dicts _score_game scores."""
    return [{"player_id": r[0], "team": r[4], "minutes": r[7], "minutes_source": r[11], "mean": r[12], "p10": r[16],
             "p50": r[17], "p90": r[18], "status": r[19], "search_name": names.get(r[0])}
            for r in (res["fp_rows"] if res else []) if r[6] == gid]


def _score_variant(con, game_day, variant, plan, nonrep, cons_of, now) -> Optional[Dict[str, Any]]:
    spec = VARIANTS[variant]
    kept_base = dict(_kept_base(con, game_day, variant))
    kept_base.update(_kept_base(con, game_day, "live"))   # live's kept baseline wins
    names = {r[0]: r[1] for r in con.execute("SELECT player_id, search_name FROM players")}
    rows: List[Dict[str, Any]] = []
    used_runs = set()
    used_settings = set()
    unmatched_box, unmatched_minutes = 0, 0.0
    scored = 0
    for games, eff, res in replay(con, game_day, plan, nonrep, spec["settings"], spec["options"], cons_of):
        used_settings.add(json.dumps(eff, sort_keys=True))
        for gid, tip, rid, _s, _c in games:
            used_runs.add(rid)
            sc = _score_game(con, game_day, gid, tip, rid, kept_base, projected_rows(res, gid, names), variant)
            rows += sc["rows"]
            unmatched_box += sc["unmatched_box"]
            unmatched_minutes += sc["unmatched_minutes"]
            scored += 1
    rows = _dedupe(rows)
    extra = {"unmatched_box": unmatched_box, "unmatched_minutes": _r(unmatched_minutes),
             "not_reproducible_games": len(nonrep), "not_reproducible_ids": sorted(nonrep),
             "source_run_ids": sorted({g[2] for g in plan["games"]}), "mismatch_vs_live": None}
    if variant == "rerun":
        has_live = con.execute("SELECT 1 FROM backtest_days WHERE game_day=? AND variant='live'",
                               (game_day,)).fetchone()
        if has_live:
            live = [dict(r) for r in con.execute(
                "SELECT * FROM backtest_rows WHERE game_day=? AND variant='live'", (game_day,))
                if r["game_id"] not in nonrep]
            extra["mismatch_vs_live"] = _mismatch(live, rows)
    return _store(con, game_day, variant, rows, scored, plan["skipped"], plan["pending"], used_settings,
                  used_runs, extra, now, keep_empty=True)


def score_variants(con: sqlite3.Connection, game_day: str, variants: List[str],
                   now: Optional[dt.datetime] = None) -> Dict[str, Optional[Dict[str, Any]]]:
    """Score several variants of one game day (VARIANTS order, so 'live' goes before 'rerun') sharing one
    consensus per one-sided cut. -> {variant: the day's metrics, or None if no game could be scored}."""
    for v in variants:
        if v not in VARIANTS:
            raise ValueError("unknown backtest variant %r" % v)
    now = now or dt.datetime.now(dt.timezone.utc)
    plan = _plan(con, game_day)
    cons_of = nba_props.consensus_by_hold(con, game_day)
    nonrep = None
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    for v in VARIANTS:
        if v not in variants:
            continue
        if v == "live":
            out[v] = _score_live(con, game_day, plan, now)
            continue
        if nonrep is None:
            nonrep = _not_reproducible(con, game_day, plan)
        out[v] = _score_variant(con, game_day, v, plan, nonrep, cons_of, now)
    return out


def score_day(con: sqlite3.Connection, game_day: str, variant: str = "live",
              now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    """Score one game day; replaces its stored rows. -> the day's metrics, or None if no game could be scored."""
    if variant not in VARIANTS:
        raise ValueError("unknown backtest variant %r" % variant)
    return score_variants(con, game_day, [variant], now)[variant]


def rerun_recent(con: sqlite3.Connection, today: str, now: Optional[dt.datetime] = None,
                 max_days: int = 2) -> List[str]:
    """Re-run the non-live variants for game days that have a live backtest row, lie within NBA_BOX_DAYS_BACK days
    of today, and whose variant rows are missing or stale (different source runs or game count than live, or live
    still had games pending). At most max_days per call, most recent first. -> the days re-run."""
    from fp.pipeline import NBA_BOX_DAYS_BACK
    oldest = (dt.date.fromisoformat(today) - dt.timedelta(days=NBA_BOX_DAYS_BACK)).isoformat()
    others = [v for v in VARIANTS if v != "live"]
    done = []
    for d in con.execute("SELECT game_day, run_ids, games_scored, games_pending FROM backtest_days "
                         "WHERE variant='live' AND game_day>=? ORDER BY game_day DESC", (oldest,)).fetchall():
        if len(done) >= max_days:
            break
        have = {r["variant"]: r for r in con.execute(
            "SELECT variant, run_ids, games_scored, metrics FROM backtest_days WHERE game_day=?", (d["game_day"],))}
        stale = d["games_pending"] > 0
        for v in others:
            r = have.get(v)
            if r is None:
                stale = True
                break
            m = json.loads(r["metrics"])
            src = ",".join(str(i) for i in m.get("source_run_ids", []))
            if src != (d["run_ids"] or "") or r["games_scored"] + m.get("not_reproducible_games", 0) != d["games_scored"]:
                stale = True
                break
        if stale:
            score_variants(con, d["game_day"], others, now)
            done.append(d["game_day"])
    return done


def score_recent(con: sqlite3.Connection, today: str, variant: str = "live",
                 now: Optional[dt.datetime] = None) -> List[str]:
    """Score past game days with runs: the last 3 such days (late stats and box scores), plus days within the last
    NBA_BOX_DAYS_BACK days that are unscored or still had games pending. -> the days that scored."""
    from fp.pipeline import NBA_BOX_DAYS_BACK
    days = [r[0] for r in con.execute(
        "SELECT DISTINCT game_day FROM projection_runs WHERE game_day < ? ORDER BY game_day", (today,))]
    state = {r[0]: r[1] for r in con.execute(
        "SELECT game_day, games_pending FROM backtest_days WHERE variant=?", (variant,))}
    oldest = (dt.date.fromisoformat(today) - dt.timedelta(days=NBA_BOX_DAYS_BACK)).isoformat()
    todo = [d for d in days if d in days[-3:] or (d >= oldest and state.get(d, 1) > 0)]
    return [d for d in todo if score_day(con, d, variant, now) is not None]


_SPLIT_KEYS = ("n", "minutes_mae", "minutes_bias", "dk_mae", "dk_bias", "coverage")


def _split(rows: List[Dict[str, Any]], key) -> Dict[str, Dict[str, Any]]:
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        k = key(r)
        if k is not None:
            groups.setdefault(k, []).append(r)
    out = {}
    for k, g in groups.items():
        m = metrics(g)
        out[k] = {c: m[c] for c in _SPLIT_KEYS}
    return out


def _bucket(r: Dict[str, Any]) -> Optional[str]:
    pm = r["proj_minutes"]
    if pm is None:
        return None
    return "<20" if pm < 20 else ("20-30" if pm < 30 else "30+")


def summary(con: sqlite3.Connection, variant: str = "live", game_day: Optional[str] = None) -> Dict[str, Any]:
    if variant not in VARIANTS:
        raise ValueError("unknown backtest variant %r" % variant)
    day_rows = con.execute("SELECT * FROM backtest_days WHERE variant=? AND games_scored>0 ORDER BY game_day DESC", (variant,)).fetchall()
    rows = [dict(r) for r in con.execute("SELECT * FROM backtest_rows WHERE variant=?", (variant,))]
    days = []
    all_settings = set()
    for d in day_rows:
        settings = json.loads(d["settings"]) if d["settings"] else []
        all_settings.update(settings)
        days.append({"game_day": d["game_day"], "scored_at": d["scored_at"], "games_scored": d["games_scored"],
                     "games_skipped": d["games_skipped"], "games_pending": d["games_pending"],
                     "run_ids": [int(x) for x in (d["run_ids"] or "").split(",") if x],
                     "settings": settings, "metrics": json.loads(d["metrics"])})
    n_days = len(days)
    overall = metrics(rows)
    overall["unmatched_box"] = sum(d["metrics"].get("unmatched_box", 0) for d in days)
    overall["unmatched_minutes"] = _r(sum(d["metrics"].get("unmatched_minutes", 0) for d in days))
    daily = [d["metrics"]["coverage"] for d in days if d["metrics"].get("coverage") is not None]
    band = None
    if len(daily) >= 2 and overall["coverage"] is not None:
        half = 2 * statistics.stdev(daily) / math.sqrt(len(daily))
        band = [_r(overall["coverage"] - half), _r(overall["coverage"] + half)]
    overall["coverage_band"] = band
    proven = n_days >= PROVEN_DAYS
    out = {"variant": variant, "days_scored": n_days, "proven_days": PROVEN_DAYS, "proven": proven,
           "label": None if proven else "Not proven yet: %d of %d game days" % (n_days, PROVEN_DAYS),
           "settings_changed": len(all_settings) > 1, "overall": overall,
           "splits": {"minutes_source": _split(rows, lambda r: (r["minutes_source"] or "none")
                                                 if r["run_id"] is not None else None),
                      "minutes_bucket": _split(rows, _bucket)},
           "days": days}
    if game_day:
        names = {r[0]: r[1] for r in con.execute("SELECT player_id, full_name FROM players")}
        out["rows"] = [dict(r, name=names.get(r["player_id"])) for r in
                       con.execute("SELECT * FROM backtest_rows WHERE variant=? AND game_day=? ORDER BY player_id",
                                   (variant, game_day))]
    return out


def _in_errors(r: Dict[str, Any]) -> bool:
    """Is the row inside metrics()'s error population?"""
    return r["run_id"] is not None and r["resolved"] != "unresolved" \
        and not (r["proj_minutes"] == 0 and r["act_minutes"] == 0)


def _diff_band(diffs: List[float]) -> Optional[List[float]]:
    """Mean of the daily differences +- t(0.975, days-1) x sd / sqrt(days); None under 5 days."""
    n = len(diffs)
    if n < 5:
        return None
    from scipy import stats
    half = stats.t.ppf(0.975, n - 1) * statistics.stdev(diffs) / math.sqrt(n)
    mean = sum(diffs) / n
    return [_r(mean - half), _r(mean + half)]


def _sub(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return None if a is None or b is None else _r(a - b)


def compare(con: sqlite3.Connection) -> Dict[str, Any]:
    """Every variant except 'live' and 'rerun' against 'rerun' (same code, same inputs), paired on the same game
    day and player (both projected and inside the error population). A day whose source runs already had the variant's
    settings is left out: it would only add zero differences (e.g. ranges_before on a day run before ADR 0029).
    'reproduction' lists, per re-run day, how
    many rows differ from live and how many games could not be reproduced."""
    def by_day(variant):
        out: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for r in con.execute("SELECT * FROM backtest_rows WHERE variant=?", (variant,)):
            if _in_errors(r):
                out.setdefault(r["game_day"], {})[r["player_id"]] = dict(r)
        return out
    rerun_days = {r["game_day"]: json.loads(r["metrics"]) for r in con.execute(
        "SELECT game_day, metrics FROM backtest_days WHERE variant='rerun' ORDER BY game_day")}
    day_settings = {(r["game_day"], r["variant"]): r["settings"] for r in con.execute(
        "SELECT game_day, variant, settings FROM backtest_days")}
    base = by_day("rerun")
    repro = [{"game_day": d, "mismatch_vs_live": m.get("mismatch_vs_live"),
              "not_reproducible_games": m.get("not_reproducible_games", 0)} for d, m in sorted(rerun_days.items())]
    out_variants = []
    for name, spec in VARIANTS.items():
        if name in ("live", "rerun"):
            continue
        mine = by_day(name)
        days = []
        all_b: List[Dict[str, Any]] = []
        all_v: List[Dict[str, Any]] = []
        for d in sorted(set(base) & set(mine)):
            ids = sorted(set(base[d]) & set(mine[d]))
            same = not spec["options"] and day_settings.get((d, name)) == day_settings.get((d, "rerun"))
            if not ids or same:
                continue
            mb = metrics([base[d][i] for i in ids])
            mv = metrics([mine[d][i] for i in ids])
            all_b += [base[d][i] for i in ids]
            all_v += [mine[d][i] for i in ids]
            days.append({"game_day": d, "n": len(ids), "dk_mae_base": mb["dk_mae"], "dk_mae_variant": mv["dk_mae"],
                         "dk_mae_diff": _sub(mv["dk_mae"], mb["dk_mae"]),
                         "mismatch_vs_live": rerun_days.get(d, {}).get("mismatch_vs_live")})
        mb, mv = metrics(all_b), metrics(all_v)
        diffs = [x["dk_mae_diff"] for x in days]
        paired = {"n": len(all_b), "dk_mae_base": mb["dk_mae"], "dk_mae_variant": mv["dk_mae"],
                  "dk_mae_diff": _sub(mv["dk_mae"], mb["dk_mae"]),
                  "minutes_mae_base": mb["minutes_mae"], "minutes_mae_variant": mv["minutes_mae"],
                  "coverage_base": mb["coverage"], "coverage_variant": mv["coverage"],
                  "days_better": sum(1 for x in days if x["dk_mae_variant"] < x["dk_mae_base"]),
                  "diff_band": _diff_band(diffs)}
        out_variants.append({
            "variant": name, "label": spec["label"], "settings_override": spec["settings"],
            "options": spec["options"], "days_scored": len(days),
            "label_proven": None if len(days) >= PROVEN_DAYS else
            "Not proven yet: %d of %d game days" % (len(days), PROVEN_DAYS),
            "paired": paired, "days": days})
    return {"proven_days": PROVEN_DAYS, "variants": out_variants,
            "reproduction": {"days": repro, "total_mismatch": sum(x["mismatch_vs_live"] or 0 for x in repro)}}


if __name__ == "__main__":
    import argparse

    from fp.pipeline import today_et
    ap = argparse.ArgumentParser(description="Score NBA game days against box scores (live NBA database).")
    ap.add_argument("--game-day")
    a = ap.parse_args()
    c = nba_db.connect()
    scored = [a.game_day] if a.game_day and score_day(c, a.game_day) else (
        [] if a.game_day else score_recent(c, today_et()))
    s = summary(c)
    print("scored: %s" % (", ".join(scored) or "nothing"))
    print(s["label"] or "proven", json.dumps(s["overall"], indent=1))
