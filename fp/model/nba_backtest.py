"""NBA daily backtest (#13): finished game days scored against the box scores.

Variant 'live' = the frozen pre-tip projections: for each final game, the latest run of that game day created
before the game's tip that has (live, not frozen-copied) DK rows for the game. Actuals come from ESPN box
scores (DK points incl. the DD/TD bonus). Rows go to backtest_rows, one summary per day to backtest_days;
scoring a day again replaces both (idempotent). Read it through summary() / GET /api/nba/backtest.

Time is always compared as aware datetimes (stored strings mix 'Z', '+00:00' and naive forms).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
import statistics
from typing import Any, Dict, List, Optional

from fp import nba_db, nba_markets
from fp.model.nba_project import _ts
from fp.names import search_name

PROVEN_DAYS = 10
MINUTES_BAND = 7.7   # the #8 sim's minutes sd 6 -> p10..p90 = projected minutes +- 7.7, clipped to 0..48
VARIANTS = ("live",)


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


def _score_game(con, day, gid, tip, rid, kept_base) -> Dict[str, Any]:
    """-> {'rows': [row dicts], 'unmatched_box': n, 'unmatched_minutes': m} for one game and its source run."""
    projected = con.execute(
        "SELECT f.player_id, f.team, f.minutes, f.minutes_source, f.status, f.mean, f.p10, f.p50, f.p90, p.search_name "
        "FROM fp_projections f LEFT JOIN players p ON p.player_id = f.player_id "
        "WHERE f.run_id=? AND f.game_id=? AND f.scoring='dk' AND f.frozen_run_id IS NULL", (rid, gid)).fetchall()
    boxes = con.execute("SELECT * FROM box_scores WHERE game_id=?", (gid,)).fetchall()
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
    left = [b for b in loose if b["espn_player_id"] not in claimed and (b["minutes"] or 0) > 0]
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
            "game_day": day, "variant": "live", "player_id": pid, "game_id": gid, "run_id": rid, "team": p["team"],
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
                "game_day": day, "variant": "live", "player_id": b["player_id"], "game_id": gid, "run_id": None,
                "team": b["team"], "minutes_source": None, "status": None, "proj_minutes": None, "proj_dk": None,
                "p10": None, "p50": None, "p90": None, "base_dk": kept_base.get(b["player_id"]),
                "act_minutes": float(b["minutes"] or 0), "act_dk": _actual_dk(b), "played": 1, "resolved": "id"})
    return {"rows": rows, "unmatched_box": len(left), "unmatched_minutes": sum(b["minutes"] for b in left)}


_COLS = ("game_day", "variant", "player_id", "game_id", "run_id", "team", "minutes_source", "status", "proj_minutes",
         "proj_dk", "p10", "p50", "p90", "base_dk", "act_minutes", "act_dk", "played", "resolved")


def score_day(con: sqlite3.Connection, game_day: str, variant: str = "live",
              now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    """Score one game day; replaces its stored rows. -> the day's metrics, or None if no game could be scored."""
    if variant not in VARIANTS:
        raise ValueError("unknown backtest variant %r" % variant)
    now = now or dt.datetime.now(dt.timezone.utc)
    games = con.execute("SELECT game_id, tip_utc, status FROM games WHERE game_day=? "
                        "AND COALESCE(status,'') NOT IN ('postponed','canceled')", (game_day,)).fetchall()
    runs = []
    for r in con.execute("SELECT run_id, created_at, settings FROM projection_runs WHERE game_day=?", (game_day,)):
        t = _ts(r["created_at"])
        if t is not None:
            runs.append((t, r["run_id"], r["settings"]))
    runs.sort(reverse=True)
    kept_base = {r["player_id"]: r["base_dk"] for r in con.execute(
        "SELECT player_id, base_dk FROM backtest_rows WHERE game_day=? AND variant=? AND base_dk IS NOT NULL",
        (game_day, variant))}
    rows: List[Dict[str, Any]] = []
    scored = skipped = pending = 0
    used: Dict[int, Optional[str]] = {}
    unmatched_box, unmatched_minutes = 0, 0.0
    for g in games:
        gid = g["game_id"]
        ready = g["status"] == "final" and con.execute(
            "SELECT 1 FROM team_box_scores WHERE game_id=? LIMIT 1", (gid,)).fetchone()
        if not ready:
            pending += 1
            continue
        tip = _ts(g["tip_utc"])
        src = None
        if tip is not None:
            for t, rid, settings in runs:
                if t < tip and con.execute(
                        "SELECT 1 FROM fp_projections WHERE run_id=? AND game_id=? AND scoring='dk' "
                        "AND frozen_run_id IS NULL LIMIT 1", (rid, gid)).fetchone():
                    src = (rid, settings)
                    break
        if src is None:
            skipped += 1
            continue
        res = _score_game(con, game_day, gid, tip, src[0], kept_base)
        rows += res["rows"]
        unmatched_box += res["unmatched_box"]
        unmatched_minutes += res["unmatched_minutes"]
        used[src[0]] = src[1]
        scored += 1
    projected_ids = {r["player_id"] for r in rows if r["run_id"] is not None}
    seen = set()
    kept = []
    for r in rows:   # a player has one row a day: projected rows win over "played without a projection"
        if r["run_id"] is None and (r["player_id"] in projected_ids or r["player_id"] in seen):
            continue
        seen.add(r["player_id"])
        kept.append(r)
    rows = kept
    with con:
        con.execute("DELETE FROM backtest_rows WHERE game_day=? AND variant=?", (game_day, variant))
        con.execute("DELETE FROM backtest_days WHERE game_day=? AND variant=?", (game_day, variant))
        if not scored:
            return None
        con.executemany("INSERT INTO backtest_rows (%s) VALUES (%s)" % (", ".join(_COLS), ",".join("?" * len(_COLS))),
                        [tuple(r[c] for c in _COLS) for r in rows])
        m = metrics(rows)
        m["unmatched_box"] = unmatched_box
        m["unmatched_minutes"] = _r(unmatched_minutes)
        settings = sorted({s for s in used.values() if s})
        con.execute(
            "INSERT INTO backtest_days (game_day, variant, scored_at, settings, run_ids, games_scored, games_skipped, "
            "games_pending, metrics) VALUES (?,?,?,?,?,?,?,?,?)",
            (game_day, variant, now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), json.dumps(settings),
             ",".join(str(i) for i in sorted(used)), scored, skipped, pending, json.dumps(m)))
    return m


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
    day_rows = con.execute("SELECT * FROM backtest_days WHERE variant=? ORDER BY game_day DESC", (variant,)).fetchall()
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
