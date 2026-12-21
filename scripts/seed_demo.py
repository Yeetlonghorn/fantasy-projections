"""Fill FP_DB with fake-but-realistic data for UI development.
Usage: FP_DB=data/app.db python scripts/seed_demo.py [--season 2026 --week 14]
"""
from __future__ import annotations
import argparse
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fp import db  # noqa: E402
from fp.markets import DK_BONUSES, SCORING  # noqa: E402
from fp.teams import TEAMS  # noqa: E402

FIRST = ["Jalen", "Marcus", "Devon", "Tyrese", "Caleb", "Amari", "Darius", "Isaiah", "Malik", "Trey", "Jordan",
         "Cooper", "Brock", "Kyler", "Justin", "Davante", "Travis", "Saquon", "Derrick", "Nico", "Zay", "Rashee"]
LAST = ["Walker", "Hughes", "Brooks", "Mitchell", "Jefferson", "Coleman", "Ford", "Reed", "Hayes", "Palmer",
        "Dixon", "Stone", "Fields", "Weaver", "Barnes", "Chase", "Pierce", "Lawson", "Booker", "Sims", "Moss"]


def make_stats(pos: str, tier: int, rng: random.Random) -> dict:
    """tier 0 = starter ... higher = lower on depth chart."""
    k = [1.0, 0.65, 0.35, 0.18][min(tier, 3)] * rng.uniform(0.8, 1.2)
    s = {}
    if pos == "QB":
        s = dict(pass_att=rng.uniform(30, 40), pass_yds=rng.uniform(220, 300), pass_tds=rng.uniform(1.3, 2.0),
                 pass_int=rng.uniform(0.5, 0.9), rush_att=rng.uniform(2, 7), rush_yds=rng.uniform(8, 40),
                 rush_tds=rng.uniform(0.1, 0.4))
        s = {a: b * (1 if tier == 0 else 0.1) for a, b in s.items()}
    elif pos == "RB":
        s = dict(rush_att=17 * k, rush_yds=75 * k, rush_tds=0.55 * k, rec=3.2 * k, rec_yds=24 * k, rec_tds=0.12 * k)
    elif pos == "WR":
        s = dict(rec=6.2 * k, rec_yds=78 * k, rec_tds=0.5 * k, rush_att=0.2, rush_yds=1.5, rush_tds=0.01)
    elif pos == "TE":
        s = dict(rec=4.6 * k, rec_yds=48 * k, rec_tds=0.38 * k)
    elif pos == "K":
        s = dict(fg_made_0_39=rng.uniform(0.7, 1.2), fg_made_40_49=rng.uniform(0.4, 0.8), fg_made_50p=rng.uniform(0.15, 0.45),
                 fg_missed=rng.uniform(0.2, 0.4), xp_made=rng.uniform(1.8, 3.2))
        s["fg_made"] = s["fg_made_0_39"] + s["fg_made_40_49"] + s["fg_made_50p"]
        return s
    elif pos in ("LB", "DB"):
        return dict(tackles=(7.5 if pos == "LB" else 5.5) * k * rng.uniform(0.85, 1.15))
    s["fumbles_lost"] = 0.02 * k
    s["two_pt"] = 0.02 * k
    return s


def points(stats: dict, scoring: str) -> float:
    rules = SCORING[scoring]
    pts = sum(stats.get(k, 0) * v for k, v in rules.items())
    if scoring == "dk":  # expected bonus approximation
        for stat, (thr, bonus) in DK_BONUSES.items():
            y = stats.get(stat, 0)
            if y > 0:
                pts += bonus * min(0.6, max(0.0, (y - thr * 0.55) / (thr * 1.2)))
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--week", type=int, default=14)
    a = ap.parse_args()
    rng = random.Random(42)
    if db.DB_PATH.name == "fp.db":
        sys.exit("refusing to wipe the real DB; set FP_DB=data/app.db")
    con = db.connect()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ts = now.isoformat()
    for t in ["players", "games", "dk_salaries", "injuries", "projection_runs", "stat_projections", "fp_projections"]:
        con.execute(f"DELETE FROM {t}")

    teams = TEAMS[:]
    rng.shuffle(teams)
    games = []
    # One week across all windows (Dec 2026 = EST, UTC-5): TNF, Sun 1pm x7, Sun 4:05 x2, Sun 4:25 x3, SNF, MNF x2.
    kickoffs = ([datetime(2026, 12, 4, 1, 15)] + [datetime(2026, 12, 6, 18, 0)] * 7 +
                [datetime(2026, 12, 6, 21, 5)] * 2 + [datetime(2026, 12, 6, 21, 25)] * 3 +
                [datetime(2026, 12, 7, 1, 20)] + [datetime(2026, 12, 8, 1, 15)] * 2)
    for i, ko in enumerate(kickoffs):
        away, home = teams[2 * i], teams[2 * i + 1]
        ko = ko.replace(tzinfo=timezone.utc)
        gid = f"{a.season}_{a.week:02d}_{away}_{home}"
        games.append((gid, away, home, ko.isoformat()))
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?,?)",
                    (gid, a.season, a.week, ko.isoformat(), away, home, "scheduled"))
    opp_of, gid_of, ko_of = {}, {}, {}
    for gid, away, home, ko in games:
        opp_of[away], opp_of[home] = home, away
        gid_of[away] = gid_of[home] = gid
        ko_of[away] = ko_of[home] = ko

    # roster
    extra = []  # K / LB / DB, same tuple shape; kept out of `players` so DK logic is untouched
    players = []  # (pid, name, pos, team, tier, stats)
    n = 0
    names_used = set()
    for team in TEAMS:
        for pos, count in [("QB", 2), ("RB", 4), ("WR", 5), ("TE", 2)]:
            for tier in range(count):
                while True:
                    name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                    if name not in names_used:
                        names_used.add(name)
                        break
                n += 1
                players.append((f"{4000 + n}", name, pos, team, tier, make_stats(pos, tier, rng)))
        players.append((team, f"{team} D/ST", "DST", team, 0, {}))
    # kickers and IDP (no DK salaries / DK projections for these)
    for team in TEAMS:
        for pos, count in [("K", 1), ("LB", 3), ("DB", 3)]:
            for tier in range(count):
                name = f"{rng.choice(FIRST)} {rng.choice(LAST)} {pos}{tier + 1}"  # name pool is exhausted by offense
                n += 1
                extra.append((f"{4000 + n}", name, pos, team, tier, make_stats(pos, tier, rng)))
    for pid, name, pos, team, *_ in players + extra:
        con.execute("INSERT INTO players VALUES (?,?,?,?,?,?,?,?,?)",
                    (pid, name, name.lower(), "DEF" if pos == "DST" else pos, team, None, None, "Active", ts))

    # runs: previous week (older) + two runs for target week
    run_ids = []
    for wk, mins in [(a.week - 1, 3000), (a.week, 600), (a.week, 30)]:
        cur = con.execute("INSERT INTO projection_runs (season, week, created_at, notes) VALUES (?,?,?,?)",
                          (a.season, wk, (now - timedelta(minutes=mins)).isoformat(), "demo"))
        run_ids.append(cur.lastrowid)
    for run_id in run_ids[1:]:
        jitter = 1.0 if run_id == run_ids[-1] else 0.93
        for pid, name, pos, team, tier, stats in players + extra:
            if pos != "DST":
                for st, v in stats.items():
                    con.execute("INSERT INTO stat_projections VALUES (?,?,?,?,?,?,?)",
                                (run_id, pid, st, round(v * jitter, 2), round(v * 0.45 + 0.1, 2),
                                 "market" if tier < 2 and rng.random() < 0.8 else "model", rng.randint(1, 5)))
            for sc in ("std", "half", "ppr", "dk"):
                if pos in ("K", "LB", "DB") and sc == "dk":
                    continue
                if pos == "DST":
                    mean = rng.uniform(3.0, 9.5) * (1.0 if sc != "dk" else 1.05)
                    sd = 3.6
                else:
                    mean = points(stats, sc) * jitter
                    sd = max(1.5, mean * rng.uniform(0.5, 0.75))
                if mean < 0.4:
                    continue
                share = 0.0 if pos == "DST" else (rng.uniform(0.6, 0.95) if tier < 2 else rng.uniform(0.0, 0.4))
                con.execute("INSERT INTO fp_projections (run_id,player_id,scoring,name,position,team,opp,game_id,mean,sd,p10,p50,p90,market_share) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (run_id, pid, sc, name, pos, team, opp_of[team], gid_of[team], round(mean, 2), round(sd, 2),
                             round(max(0, mean - 1.28 * sd), 2), round(mean - 0.1 * sd, 2), round(mean + 1.4 * sd, 2),
                             round(share, 2)))

    # injuries
    skill = [p for p in players if p[2] != "DST" and p[4] == 0]
    for pid, name, pos, team, *_ in rng.sample(skill, 10):
        status = rng.choice(["Questionable", "Questionable", "Doubtful", "Out", "IR"])
        con.execute("INSERT INTO injuries (player_id,raw_name,team,status,detail,source,updated_at) VALUES (?,?,?,?,?,?,?)",
                    (pid, name, team, status, rng.choice(["Hamstring", "Ankle", "Knee", "Illness"]), "rotowire", ts))
    # stale older row superseded by Active
    p0 = skill[0]
    con.execute("INSERT INTO injuries (player_id,raw_name,team,status,detail,source,updated_at) VALUES (?,?,?,?,?,?,?)",
                (p0[0], p0[1], p0[3], "Questionable", "Calf", "rotowire", (now - timedelta(days=3)).isoformat()))

    # DK salaries: Main slate (Sunday games), plus Primetime (SNF-MNF)
    def salary(pos, mean_dk):
        base = {"QB": 4300 + mean_dk * 120, "RB": 3000 + mean_dk * 280, "WR": 3000 + mean_dk * 300,
                "TE": 2500 + mean_dk * 330, "DST": 2000 + mean_dk * 90}[pos]
        return int(min(max(base, 2500 if pos != "DST" else 2000), 9500) // 100 * 100)

    dk_mean = {}
    for pid, name, pos, team, tier, stats in players:
        dk_mean[pid] = points(stats, "dk") if pos != "DST" else rng.uniform(3, 9)
    dk_id = 20000
    for dg, glist, fetched in [(120001, games[1:13], now - timedelta(hours=2)), (120002, games[13:], now - timedelta(hours=1))]:
        gset = {g[0] for g in glist}
        for pid, name, pos, team, tier, stats in players:
            if gid_of[team] not in gset or dk_mean[pid] < 3.0 or (pos != "DST" and tier > 2):
                continue
            dk_id += 1
            rp = {"QB": "QB", "RB": "RB/FLEX", "WR": "WR/FLEX", "TE": "TE/FLEX", "DST": "DST"}[pos]
            away, home = gid_of[team].split("_")[2:]
            con.execute("INSERT INTO dk_salaries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (dg, dk_id, pid, name, pos, rp, salary(pos, dk_mean[pid]), team, opp_of[team], gid_of[team],
                         f"{away}@{home}", ko_of[team], round(dk_mean[pid] * 0.9, 1), fetched.isoformat()))
    # Frozen rows: TNF game (already kicked off) copied unchanged from the older run of the week.
    tnf = games[0][0]
    con.execute("UPDATE fp_projections SET frozen_run_id=? WHERE run_id=? AND game_id=?", (run_ids[1], run_ids[2], tnf))
    con.commit()
    print(f"seeded {len(players)} players, runs {run_ids}, db={db.DB_PATH}")


if __name__ == "__main__":
    main()
