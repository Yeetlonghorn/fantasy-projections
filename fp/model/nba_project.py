"""NBA market-only projections (#4).

What is market and what is fill:
- MARKET: a stat's mean is the de-vigged consensus of the game day's matched player props
  (fp.model.nba_props.consensus). Combo props (pts+reb etc.) are stored as check rows only, never summed.
- FILL (provisional): a stat with no prop of its own = the player's per-minute rate (nba_rates.player_rates)
  x recent minutes (nba_rates.recent_minutes). It is labeled source 'fill' and has no n_books. A player with no
  box-score history gets no fill: the stat stays missing.
  The fill is provisional until #6 (implied minutes + 240-minute fill) replaces recent minutes.
DK points here have no double/triple-double bonus; the simulation (#8) adds it.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Dict, Optional

from fp import nba_db, nba_markets
from fp.model import nba_props, nba_rates


def build_market_run(con: sqlite3.Connection, game_day: str) -> Optional[int]:
    """Write one projection run for the game day from props; returns run_id, or None (nothing written)
    when no matched props belong to a player playing that day."""
    cons = nba_props.consensus(con, game_day)
    single = {}  # player_id -> {stat: consensus}
    combo_only = set()
    for (pid, market), c in cons.items():
        if market in nba_db.STATS:
            single.setdefault(pid, {})[market] = c
    for (pid, market) in cons:
        if pid not in single:
            combo_only.add(pid)

    games = con.execute("SELECT game_id, home_team, away_team FROM games WHERE game_day=?", (game_day,)).fetchall()
    team_game = {}
    for g in games:
        team_game[g["home_team"]] = (g["game_id"], g["away_team"])
        team_game[g["away_team"]] = (g["game_id"], g["home_team"])

    players = {}
    for pid in single:
        r = con.execute("SELECT full_name, position, team FROM players WHERE player_id=?", (pid,)).fetchone()
        if r is not None and r["team"] in team_game:
            players[pid] = r
    if not players:
        return None
    ids = sorted(players)

    settings = nba_db.get_settings(con)
    rates = nba_rates.player_rates(con, game_day, settings["season_weights"], ids)
    recent = nba_rates.recent_minutes(con, game_day, settings["recent_games"], ids)

    stat_rows = []
    fp_rows = []
    for pid in ids:
        p = players[pid]
        minutes = (recent.get(pid) or (None, 0))[0]
        rate = (rates.get(pid) or {}).get("rates")
        means: Dict[str, float] = {}
        market_stats = set()
        for stat in nba_db.STATS:
            c = single[pid].get(stat)
            if c is not None:
                means[stat] = c["mean"]
                market_stats.add(stat)
                stat_rows.append((pid, stat, c["mean"], "market", c["n_books"]))
            elif rate and minutes is not None and rate.get(stat) is not None:
                means[stat] = rate[stat] * minutes
                stat_rows.append((pid, stat, means[stat], "fill", None))
        for combo in nba_markets.COMBOS:
            c = cons.get((pid, combo))
            if c is not None:
                stat_rows.append((pid, combo, c["mean"], "market", c["n_books"]))
        total = sum(abs(nba_markets.DK_SCORING[s] * m) for s, m in means.items())
        mkt = sum(abs(nba_markets.DK_SCORING[s] * means[s]) for s in market_stats)
        share = round(mkt / total, 3) if total > 0 else 1.0
        gid, opp = team_game[p["team"]]
        fp_rows.append((pid, "dk", p["full_name"], p["position"], p["team"], opp, gid, minutes,
                        nba_markets.dk_points(means), share))

    notes = ("market-only (#4): %d players with props, %d combo-only skipped; DK points without DD/TD bonus; "
             "un-propped stats = per-minute rate x recent minutes" % (len(ids), len(combo_only)))
    created = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with con:
        cur = con.execute("INSERT INTO projection_runs (game_day, created_at, notes) VALUES (?,?,?)",
                          (game_day, created, notes))
        run_id = cur.lastrowid
        con.executemany(
            "INSERT INTO stat_projections (run_id, player_id, stat, mean, source, n_books) VALUES (?,?,?,?,?,?)",
            [(run_id,) + r for r in stat_rows])
        con.executemany(
            "INSERT INTO fp_projections (run_id, player_id, scoring, name, position, team, opp, game_id, minutes, "
            "mean, market_share) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(run_id,) + r for r in fp_rows])
    return run_id
