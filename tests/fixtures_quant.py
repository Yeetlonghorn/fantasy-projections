"""Synthetic mini-slate for the projection engine (NFL 2026 week 13).

Games: BUF @ KC (in `games`, with team_totals) and NYG @ PHI (NOT in `games`: must be derived from
dk_salaries / game_lines; no team_totals -> spread+total fallback).
Per team: QB1, QB2 (backup, no history), RB1, RB2, WR1, WR2, WR3, TE1 with weeks 7-12 history.
Props from draftkings / fanduel / pinnacle for QB1, RB1, WR1, WR2, TE1 (RB2 and WR3 have none).
PHI WR2 is Out. NYG has a rookie WR on DK with no history and no props. One unmatched prop row.
Some history rows have player_id NULL (resolved via players.gsis_id), as nflverse delivers them.
"""
from __future__ import annotations

import random
import zlib

from fp import db
from fp.model.devig import prob_to_american

SEASON, WEEK = 2026, 13
TS_OLD = "2026-12-05T12:00:00+00:00"
TS = "2026-12-06T07:00:00+00:00"
GAMES = [("2026_13_BUF_KC", "BUF", "KC", -2.5, 49.5, "2026-12-06T21:25:00+00:00"),
         ("2026_13_NYG_PHI", "NYG", "PHI", -7.5, 42.5, "2026-12-06T18:00:00+00:00")]
IMPLIED = {"KC": 26.0, "BUF": 23.5, "PHI": 25.0, "NYG": 17.5}
BOOKS = ["draftkings", "fanduel", "pinnacle"]

# per-game history means by role
ROLES = {
    "QB1": dict(pos="QB", pass_att=35, pass_cmp=23, pass_yds=260, pass_tds=1.8, pass_int=0.6,
                rush_att=4.5, rush_yds=22, rush_tds=0.15, salary=7000),
    "QB2": dict(pos="QB", salary=4500, nohist=True),
    "RB1": dict(pos="RB", rush_att=16, rush_yds=72, rush_tds=0.55, targets=4, rec=3.2, rec_yds=25, rec_tds=0.12,
                salary=7200),
    "RB2": dict(pos="RB", rush_att=7, rush_yds=30, rush_tds=0.2, targets=2, rec=1.6, rec_yds=12, rec_tds=0.05,
                salary=4800),
    "WR1": dict(pos="WR", targets=9, rec=6, rec_yds=80, rec_tds=0.55, rush_att=0.3, rush_yds=2, salary=7800),
    "WR2": dict(pos="WR", targets=6.5, rec=4.2, rec_yds=55, rec_tds=0.35, salary=5600),
    "WR3": dict(pos="WR", targets=4, rec=2.6, rec_yds=32, rec_tds=0.2, salary=3800),
    "TE1": dict(pos="TE", targets=5.5, rec=4, rec_yds=42, rec_tds=0.3, salary=4900),
}
STAT_KEYS = ["pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int", "rush_att", "rush_yds", "rush_tds",
             "targets", "rec", "rec_yds", "rec_tds"]


def pid(team, role):
    return f"{team}_{role}"


def _half(x):
    return int(x) + 0.5


def make_fixture_db(path) -> "db.sqlite3.Connection":
    rng = random.Random(7)
    con = db.connect(path)
    players, dk, hist, props, inj = [], [], [], [], []
    dk_id = 1000
    for gid, away, home, spread, total, ko in GAMES:
        for team, opp in ((away, home), (home, away)):
            mult = IMPLIED[team] / 22.5
            roles = dict(ROLES)
            if team == "NYG":
                roles["WR4"] = dict(pos="WR", salary=3500, nohist=True)  # rookie: no history, no props
            for role, r in roles.items():
                p = pid(team, role)
                name = f"{team.title()} {role}"
                gsis = f"00-{zlib.crc32(p.encode()) % 10**7:07d}"
                players.append((p, name, name.lower().replace(" ", ""), r["pos"], team, gsis, None, "Active", TS))
                dk_id += 1
                info = f"{away}@{home} 12/06/2026 01:00PM ET"
                dk.append((157000, dk_id, p, name, r["pos"], f"{r['pos']}/FLEX" if r["pos"] != "QB" else "QB",
                           r["salary"], team, opp, gid, info, ko, None, TS))
                if r.get("nohist"):
                    continue
                for wk in range(7, 13):
                    vals = {k: max(0.0, round(r.get(k, 0) * rng.uniform(0.8, 1.2))) for k in STAT_KEYS}
                    for k in ("pass_tds", "rush_tds", "rec_tds", "pass_int"):
                        vals[k] = float(rng.random() < r.get(k, 0) / 1.2) if r.get(k, 0) < 1 else round(r[k] * rng.uniform(.6, 1.4))
                    vals["rec"] = min(vals["rec"], vals["targets"])
                    hist.append((SEASON, wk, gsis, p if wk % 2 else None, name, r["pos"], team, "XXX",
                                 *[vals[k] for k in STAT_KEYS], 0.0, 0.0, None, None, None, None, None))
            # props
            for role, mk in (("QB1", {"pass_yds": 255 * mult, "pass_tds": 1.5, "pass_att": 34.5 * mult ** .3,
                                      "pass_int": 0.5, "rush_yds": 20.5}),
                             ("RB1", {"rush_yds": 68 * mult, "rec": 2.5, "rec_yds": 20 * mult, "rush_rec_yds": 90 * mult}),
                             ("WR1", {"rec": 5.5 * mult, "rec_yds": 72 * mult}),
                             ("WR2", {"rec": 3.5 * mult, "rec_yds": 48 * mult}),
                             ("TE1", {"rec": 3.5, "rec_yds": 38 * mult})):
                if team == "PHI" and role == "WR2":
                    continue  # injured -> no props
                p = pid(team, role)
                for i, book in enumerate(BOOKS):
                    for market, base in mk.items():
                        line = _half(base) if market not in ("pass_tds", "pass_int") else (1.5 if market == "pass_tds" else 0.5)
                        o, u = [(-115, -105), (-110, -110), (-104, -108)][i]
                        if market == "pass_tds":
                            pf = min(0.75, 0.5 * mult ** 1.5)
                            o, u = prob_to_american(pf * 1.025), prob_to_american((1 - pf) * 1.025)
                        props.append((TS, SEASON, WEEK, gid, p, f"{team} {role}", team, market, book, line, o, u))
                    # older stale snapshot that must be ignored
                    props.append((TS_OLD, SEASON, WEEK, gid, p, f"{team} {role}", team, "rec_yds" if role != "QB1" else "pass_yds",
                                  book, 5.5, -110, -110))
                p_td = {"QB1": 0.14, "RB1": 0.52, "WR1": 0.42, "WR2": 0.30, "TE1": 0.32}[role] * mult ** 0.8
                for i, book in enumerate(BOOKS):
                    if book == "pinnacle":
                        props.append((TS, SEASON, WEEK, gid, p, "x", team, "anytime_td", book, 0.5,
                                      prob_to_american(p_td * 1.025), prob_to_american((1 - p_td) * 1.025)))
                    else:
                        props.append((TS, SEASON, WEEK, gid, p, "x", team, "anytime_td", book, 0.5,
                                      prob_to_american(p_td * 1.07), None))
    props.append((TS, SEASON, WEEK, GAMES[0][0], None, "Unknown Guy", "KC", "rec_yds", "draftkings", 40.5, -110, -110))
    inj.append((pid("PHI", "WR2"), "Phi WR2", "PHI", "Out", "Hamstring", "sleeper", TS))
    inj.append((pid("KC", "WR3"), "Kc WR3", "KC", "Questionable", "Ankle", "sleeper", TS))

    lines = []
    for gid, away, home, spread, total, ko in GAMES:
        for i, book in enumerate(BOOKS):
            lines.append((gid, book, TS_OLD, spread + 1.5, -110, -110, total - 3, -110, -110, None, None))  # stale
            lines.append((gid, book, TS, spread + (0.5 if i == 1 else 0) - (0.5 if i == 2 else 0), -110, -110, total,
                          -110, -110, None, None))
    tt = []
    gid, away, home = GAMES[0][:3]
    for book in BOOKS:
        tt.append((gid, home, book, TS, 25.5, -120, -100))   # fair ~ slightly over 25.5 -> ~26
        tt.append((gid, away, book, TS, 23.5, -110, -110))
    team_hist = []
    for team in IMPLIED:
        for wk in range(7, 13):
            team_hist.append((SEASON, wk, team, "XXX", 23 + rng.uniform(-6, 6), 22 + rng.uniform(-6, 6),
                              34 + rng.uniform(-4, 4), 26 + rng.uniform(-4, 4), 62 + rng.uniform(-4, 4),
                              2.4 + rng.uniform(-1, 1), 0.8, 0.5, 0.1))
    with con:
        con.executemany("INSERT INTO players VALUES (?,?,?,?,?,?,?,?,?)", players)
        con.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (GAMES[0][0], SEASON, WEEK, GAMES[0][5], "BUF", "KC", None, "scheduled", None, None))
        con.executemany("INSERT INTO dk_salaries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", dk)
        con.executemany("INSERT INTO dk_salaries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [(157000, 9000 + 2 * i + j, t, f"{t} DST", "DST", "DST", 3000, t, o, g, f"{a}@{h}", ko, None, TS)
                         for i, (g, a, h, _, _, ko) in enumerate(GAMES) for j, (t, o) in enumerate(((a, h), (h, a)))])
        con.executemany("INSERT INTO player_week_stats (season,week,gsis_id,player_id,name,position,team,opp,pass_att,pass_cmp,pass_yds,pass_tds,pass_int,rush_att,rush_yds,rush_tds,targets,rec,rec_yds,rec_tds,fumbles_lost,two_pt,target_share,air_yards_share,offense_snaps,offense_pct,dk_pts) VALUES (" + ",".join("?" * 27) + ")", hist)
        con.executemany("INSERT INTO team_week_stats (season,week,team,opp,points_for,points_against,pass_att,rush_att,plays,sacks,def_int,fumbles_rec,def_tds) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", team_hist)
        con.executemany("INSERT INTO props VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", props)
        con.executemany("INSERT INTO injuries VALUES (?,?,?,?,?,?,?)", inj)
        con.executemany("INSERT INTO game_lines VALUES (?,?,?,?,?,?,?,?,?,?,?)", lines)
        con.executemany("INSERT INTO team_totals VALUES (?,?,?,?,?,?,?)", tt)
    return con
