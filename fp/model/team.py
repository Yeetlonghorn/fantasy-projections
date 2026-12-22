"""Game lines -> implied team points and expected team volume.

Implied points: preferred source is the de-vigged team-total market (table team_totals): per book's latest
quote, mean = line + sd * Phi^-1(P_fair(over)) (team points ~ normal, sd = 4 + 0.22*line, ~9 at 22.5), consensus = weighted book mean.
Fallback: home = total/2 - spread_home/2, away = total/2 + spread_home/2 (consensus = mean of
each book's latest line; moneyline -> spread via normal margin sd 13.5 when no spread is posted).
No lines -> recent points for/against blended with league average (22.5, +1.5 home).

Volume (league-average relationships, nudged toward the team's own recent tendencies):
  plays      = 61 + 0.25*(implied - 22.5)            [+ 50% of team's recent deviation from 61]
  dropback % = 0.60 - 0.007*(team margin)            [+ 60% of team's recent deviation from 0.60]
  sacks      = 6.5% of dropbacks; pass_att = dropbacks - sacks; rush_att = plays - dropbacks
  ypa (gross)= 6.9 + 0.08*(implied - 22.5); ypc = 4.3; cmp% = 65.5%; INT = 2.2% of att
  FGs        = 1.2 + 0.02*implied;  TDs = (implied - 3*FGs)/6.95, minus 0.12 non-offensive TDs
  pass share of offensive TDs = 0.58 + 0.5*(dropback% - 0.60), clipped to [0.40, 0.75]
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict

from scipy import stats

from fp.model.devig import two_way_novig
from fp.teams import norm_team

LEAGUE_PTS = 22.5
HFA = 1.5
BASE_PLAYS = 61.0
BASE_DB_RATE = 0.60

_GID = re.compile(r"^(\d{4})_(\d{2})_([A-Z]{2,3})_([A-Z]{2,3})$")


def parse_game_id(gid: str | None):
    m = _GID.match(gid or "")
    if not m:
        return None
    a, h = norm_team(m.group(3)), norm_team(m.group(4))
    return (int(m.group(1)), int(m.group(2)), a, h) if a and h else None


def week_games(con: sqlite3.Connection, season: int, week: int) -> dict[str, dict]:
    """game_id -> {game_id, away, home, kickoff}. Union of games, dk_salaries, game_lines, props.
    Games marked final in `games` are skipped."""
    games: dict[str, dict] = {}

    def add(gid, away, home, ko=None):
        away, home = norm_team(away), norm_team(home)
        if not away or not home or away == home:
            return
        gid = f"{season}_{week:02d}_{away}_{home}"
        if gid in final:
            return
        g = games.setdefault(gid, {"game_id": gid, "away": away, "home": home, "kickoff": ko})
        g["kickoff"] = g["kickoff"] or ko

    final = set()
    for r in con.execute("SELECT game_id, away_team, home_team, kickoff_utc, status FROM games WHERE season=? AND week=?",
                         (season, week)):
        if (r["status"] or "").lower() in ("final", "postponed", "canceled"):  # played (e.g. Thursday) or off: nothing to project
            final.add(f"{season}_{week:02d}_{norm_team(r['away_team'])}_{norm_team(r['home_team'])}")
            continue
        add(r["game_id"], r["away_team"], r["home_team"], r["kickoff_utc"])
    prefix = f"{season}_{week:02d}_%"
    for tbl in ("dk_salaries", "game_lines", "props"):
        try:
            ko_col = "kickoff_utc" if tbl == "dk_salaries" else "NULL"
            for r in con.execute(f"SELECT DISTINCT game_id, {ko_col} AS ko FROM {tbl} WHERE game_id LIKE ?", (prefix,)):
                p = parse_game_id(r["game_id"])
                if p and p[0] == season and p[1] == week:
                    add(r["game_id"], p[2], p[3], r["ko"])
        except sqlite3.Error:
            pass
    # dk_salaries rows without game_id: game_info like 'BUF@KC 12/06/2026 04:25PM ET'
    try:
        teams_known = {t for g in games.values() for t in (g["away"], g["home"])}
        for r in con.execute("SELECT DISTINCT game_info, team, opp, kickoff_utc FROM dk_salaries WHERE game_id IS NULL"):
            m = re.match(r"^\s*([A-Za-z]{2,3})\s*@\s*([A-Za-z]{2,3})", r["game_info"] or "")
            if m and norm_team(m.group(1)) not in teams_known:
                add(None, m.group(1), m.group(2), r["kickoff_utc"])
    except sqlite3.Error:
        pass
    return games


def consensus_line(con: sqlite3.Connection, game_id: str) -> dict | None:
    rows = con.execute("SELECT * FROM game_lines WHERE game_id=? ORDER BY fetched_at", (game_id,)).fetchall()
    latest = {}
    for r in rows:
        latest[r["book"]] = r  # ordered by fetched_at -> last wins
    spreads, totals = [], []
    for r in latest.values():
        if r["spread_home"] is not None:
            spreads.append(float(r["spread_home"]))
        elif r["home_ml"] is not None and r["away_ml"] is not None:
            p = two_way_novig(r["home_ml"], r["away_ml"])
            if p is not None and 0.01 < p < 0.99:
                spreads.append(-13.5 * float(stats.norm.ppf(p)))
        if r["total"] is not None and r["total"] > 0:
            totals.append(float(r["total"]))
    if not spreads and not totals:
        return None
    return {"spread_home": sum(spreads) / len(spreads) if spreads else None,
            "total": sum(totals) / len(totals) if totals else None, "n_books": len(latest)}


def team_pts_sd(line: float) -> float:
    """sd of a team's points: ~9 at a 22.5 total, narrower for low totals."""
    return 4.0 + 0.22 * max(line, 0.0)


def consensus_team_total(con: sqlite3.Connection, game_id: str, team: str) -> tuple[float, int] | None:
    """De-vigged consensus team implied points from team_totals, or None."""
    from fp.model.props import book_weight
    try:
        rows = con.execute("SELECT * FROM team_totals WHERE game_id=? AND team=? ORDER BY fetched_at",
                           (game_id, team)).fetchall()
    except sqlite3.Error:
        return None
    latest = {}
    for r in rows:
        if r["fetched_at"] != latest.get(r["book"], [None])[0]:
            latest[r["book"]] = [r["fetched_at"]]
        latest[r["book"]].append(r)
    vals = []
    for book, (_, *rs) in latest.items():
        best = None
        for r in rs:  # alt lines: closest to even
            if r["line"] is None or r["line"] <= 0:
                continue
            p = two_way_novig(r["over_price"], r["under_price"])
            p = 0.5 if p is None else p
            if best is None or abs(p - 0.5) < abs(best[1] - 0.5):
                best = (float(r["line"]), p)
        if best:
            p = min(max(best[1], 0.05), 0.95)
            vals.append((book, best[0] + team_pts_sd(best[0]) * float(stats.norm.ppf(p))))
    if not vals:
        return None
    w = sum(book_weight(b) for b, _ in vals)
    return sum(book_weight(b) * v for b, v in vals) / w, len(vals)


def team_history(con: sqlite3.Connection, season: int, week: int, n: int = 6) -> dict[str, dict]:
    """Recent per-team averages: plays, dropback rate, points for/against, defensive stats."""
    out = {}
    try:
        rows = con.execute(
            """SELECT * FROM team_week_stats WHERE (season=? AND week<?) OR season=?
               ORDER BY season DESC, week DESC""", (season, week, season - 1)).fetchall()
    except sqlite3.Error:
        return out
    by = defaultdict(list)
    game = {}  # (season, week, team) -> row: the opponent's row gives a team's INTs thrown / fumbles lost
    for r in rows:
        t = norm_team(r["team"])
        game[(r["season"], r["week"], t)] = r
        if t and len(by[t]) < n:
            by[t].append(dict(r))
    for t, rs in by.items():
        for x in rs:
            o = game.get((x["season"], x["week"], norm_team(x["opp"] or "")))
            x["int_thrown"] = o["def_int"] if o is not None else None
            x["fum_lost"] = o["fumbles_rec"] if o is not None else None
    for t, rs in by.items():
        def avg(k):
            v = [x.get(k) for x in rs if x.get(k) is not None]
            return sum(v) / len(v) if v else None
        pa, ra, pl = avg("pass_att"), avg("rush_att"), avg("plays")
        db_rate = sacks_taken = None
        if pa and ra and pl:
            sacks_taken = max(pl - pa - ra, 0)
            db_rate = (pa + sacks_taken) / pl
        out[t] = {"n": len(rs), "plays": pl, "db_rate": db_rate, "sacks_taken": sacks_taken, "pf": avg("points_for"), "pa": avg("points_against"),
                  "sacks": avg("sacks"), "def_int": avg("def_int"), "fumbles_rec": avg("fumbles_rec"),
                  "def_tds": avg("def_tds"), "int_thrown": avg("int_thrown"), "fum_lost": avg("fum_lost"), "fg_att": avg("fg_att"), "fg_made": avg("fg_made"),
                  "xp_att": avg("xp_att"), "xp_made": avg("xp_made"), "def_tackles": avg("def_tackles")}
    return out


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def team_volume(implied: float, margin: float, hist: dict | None = None) -> dict:
    """Expected team offense given implied points and expected margin (team pts - opp pts)."""
    plays = BASE_PLAYS + 0.25 * (implied - LEAGUE_PTS)
    db_rate = BASE_DB_RATE - 0.007 * margin
    if hist:
        if hist.get("plays"):
            plays += 0.5 * (hist["plays"] - BASE_PLAYS)
        if hist.get("db_rate"):
            db_rate += 0.6 * (hist["db_rate"] - BASE_DB_RATE)
    plays = _clip(plays, 50, 72)
    db_rate = _clip(db_rate, 0.42, 0.75)
    dropbacks = plays * db_rate
    sacks = 0.065 * dropbacks
    pass_att = dropbacks - sacks
    rush_att = plays - dropbacks
    ypa = 6.9 + 0.08 * (implied - LEAGUE_PTS)
    fgs = 1.2 + 0.02 * implied
    off_td = max(0.3, (implied - 3 * fgs) / 6.95 - 0.12)
    pass_frac = _clip(0.58 + 0.5 * (db_rate - BASE_DB_RATE), 0.40, 0.75)
    return {
        "plays": plays, "db_rate": db_rate, "sacks": sacks, "pass_att": pass_att, "rush_att": rush_att,
        "pass_cmp": 0.655 * pass_att, "pass_yds": ypa * pass_att, "pass_int": 0.022 * pass_att,
        "rush_yds": 4.3 * rush_att, "off_td": off_td, "pass_tds": off_td * pass_frac,
        "rush_tds": off_td * (1 - pass_frac), "fgs": fgs,
    }


def build_team_contexts(con: sqlite3.Connection, season: int, week: int, games: dict[str, dict],
                        notes: list | None = None) -> dict[str, dict]:
    hist = team_history(con, season, week)
    ctx = {}
    for gid, g in games.items():
        away, home = g["away"], g["home"]
        line = None
        try:
            line = consensus_line(con, gid)
        except sqlite3.Error:
            pass
        spread = line["spread_home"] if line else None
        total = line["total"] if line else None
        if total is None or spread is None:
            # history fallback: average of own offense and opponent defense, shrunk to league
            def est(t, o, home_side):
                h, ho = hist.get(t, {}), hist.get(o, {})
                pf = h.get("pf") or LEAGUE_PTS
                pa = ho.get("pa") or LEAGUE_PTS
                return 0.5 * LEAGUE_PTS + 0.25 * pf + 0.25 * pa + (HFA / 2 if home_side else -HFA / 2)
            eh, ea = est(home, away, True), est(away, home, False)
            if total is None:
                total = eh + ea
            if spread is None:
                spread = -(eh - ea)
            if notes is not None:
                notes.append(f"{gid}: no/partial game lines, used history (total {total:.1f}, spread {spread:+.1f})")
        imp_home = total / 2 - spread / 2
        imp_away = total / 2 + spread / 2
        tt_home, tt_away = consensus_team_total(con, gid, home), consensus_team_total(con, gid, away)
        if tt_home:
            imp_home = tt_home[0]
        if tt_away:
            imp_away = tt_away[0]
        if bool(tt_home) != bool(tt_away) and line and line["total"] is not None:
            # one side only: keep the game total from the full-game market
            if tt_home:
                imp_away = max(3.0, total - imp_home)
            else:
                imp_home = max(3.0, total - imp_away)
        total = imp_home + imp_away
        for team, opp, imp, oimp, is_home in ((home, away, imp_home, imp_away, True),
                                               (away, home, imp_away, imp_home, False)):
            v = team_volume(imp, imp - oimp, hist.get(team))
            ctx[team] = {"team": team, "opp": opp, "game_id": gid, "home": is_home, "implied": imp,
                         "opp_implied": oimp, "spread": -(imp - oimp), "total": total,
                         "has_lines": line is not None, "has_team_totals": bool(tt_home or tt_away), "n_books": line["n_books"] if line else 0,
                         "hist": hist.get(team, {}), "opp_hist": hist.get(opp, {}), **v}
    return ctx
