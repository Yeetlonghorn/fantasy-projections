"""NBA game lines -> implied team points (market-only, #4).

PROVISIONAL constants, pending the Owner and the backtest (#14):
  NBA_TEAM_PTS_SD = 12.0   sd of a team's points (team-total price -> mean shift)
  NBA_MARGIN_SD   = 12.0   sd of the game margin (moneyline -> spread when a book posts no spread)
Per team: de-vigged team-total consensus if any ("team_total"), else the game line
home = total/2 - spread_home/2, away = total/2 + spread_home/2 ("spread_total").
"""
from __future__ import annotations

import sqlite3
from typing import Dict, Optional, Tuple

from scipy import stats

from fp.model.devig import novig_over, two_way_novig
from fp.model.props import book_weight

NBA_TEAM_PTS_SD = 12.0
NBA_MARGIN_SD = 12.0


def _wmean(pairs) -> Optional[float]:
    w = sum(book_weight(b) for b, _ in pairs)
    return sum(book_weight(b) * v for b, v in pairs) / w if w else None


def consensus_line(con: sqlite3.Connection, game_id: str) -> Optional[dict]:
    rows = con.execute("SELECT * FROM game_lines WHERE game_id=? ORDER BY fetched_at", (game_id,)).fetchall()
    latest = {}
    for r in rows:
        latest[r["book"]] = r  # ordered by fetched_at -> last wins
    spreads, totals = [], []
    for book, r in latest.items():
        if r["spread_home"] is not None:
            spreads.append((book, float(r["spread_home"])))
        elif r["home_ml"] is not None and r["away_ml"] is not None:
            p = two_way_novig(r["home_ml"], r["away_ml"])
            if p is not None and 0.01 < p < 0.99:
                spreads.append((book, -NBA_MARGIN_SD * float(stats.norm.ppf(p))))
        if r["total"] is not None and r["total"] > 0:
            totals.append((book, float(r["total"])))
    if not spreads and not totals:
        return None
    return {"spread_home": _wmean(spreads), "total": _wmean(totals), "n_books": len(latest)}


def consensus_team_total(con: sqlite3.Connection, game_id: str, team: str) -> Optional[Tuple[float, int]]:
    try:
        rows = con.execute("SELECT * FROM team_totals WHERE game_id=? AND team=? ORDER BY fetched_at",
                           (game_id, team)).fetchall()
    except sqlite3.Error:
        return None
    snap: Dict[str, tuple] = {}
    for r in rows:
        cur = snap.get(r["book"])
        if cur is None or r["fetched_at"] > cur[0]:
            snap[r["book"]] = (r["fetched_at"], [r])
        elif r["fetched_at"] == cur[0]:
            cur[1].append(r)
    vals = []
    for book, (_, rs) in snap.items():
        best = None  # (two_sided, line, p); two-sided lines beat one-sided, then closest to even
        for r in rs:
            if r["line"] is None or r["line"] <= 0:
                continue
            p = novig_over(r["over_price"], r["under_price"], "team_total")
            if p is None:
                continue
            two = r["over_price"] is not None and r["under_price"] is not None
            if best is None or (two, -abs(p - 0.5)) > (best[0], -abs(best[2] - 0.5)):
                best = (two, float(r["line"]), p)
        if best:
            p = min(max(best[2], 0.05), 0.95)
            vals.append((book, best[1] + NBA_TEAM_PTS_SD * float(stats.norm.ppf(p))))
    if not vals:
        return None
    return _wmean(vals), len(vals)


def game_implied(con: sqlite3.Connection, game_id: str) -> Optional[dict]:
    g = con.execute("SELECT away_team, home_team FROM games WHERE game_id=?", (game_id,)).fetchone()
    if not g:
        return None
    line = consensus_line(con, game_id)
    spread = line["spread_home"] if line else None
    total = line["total"] if line else None
    out = {"spread_home": spread, "total": total, "n_books": line["n_books"] if line else 0}
    found = False
    for side, team, sign in (("home", g["home_team"], -1.0), ("away", g["away_team"], 1.0)):
        tt = consensus_team_total(con, game_id, team)
        if tt:
            out[side + "_implied"], out[side + "_source"] = tt[0], "team_total"
        elif spread is not None and total is not None:
            out[side + "_implied"], out[side + "_source"] = total / 2 + sign * spread / 2, "spread_total"
        else:
            out[side + "_implied"], out[side + "_source"] = None, None
            continue
        found = True
    return out if found else None


def day_implied(con: sqlite3.Connection, game_day: str) -> Dict[str, dict]:
    out = {}
    for r in con.execute("SELECT game_id FROM games WHERE game_day=?", (game_day,)).fetchall():
        d = game_implied(con, r["game_id"])
        if d:
            out[r["game_id"]] = d
    return out
