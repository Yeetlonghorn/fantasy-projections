"""NBA projections from props, implied minutes and the 240-minute fill (#4, #6).

What is market and what is fill:
- MARKET: a stat's mean is the de-vigged consensus of the game day's matched player props
  (fp.model.nba_props.consensus). Combo props (pts+reb etc.) are stored as check rows only, never summed.
- PROP PLAYERS (a single-stat prop): minutes = implied minutes (market mean / per-minute rate) blended with recent
  minutes (fp.model.nba_minutes); un-propped stats = per-minute rate x those minutes, source 'fill'.
- FILL PLAYERS (no single-stat prop, combo-only included): on a playing team, played in its last 10 game days.
  Their minutes are team-recent minutes scaled so the team sums to 240 + expected overtime; their pts and fg3m
  move halfway toward the team's implied points (clipped). Stats are rate x minutes, source 'fill';
  market_share 0. A team that cannot reach the target is flagged in team_minutes.flag, never hidden.
- Recent minutes of a prop player count only from games of the game day's season (a stale prior-season average
  would drag a changed role down); none this season -> minutes = implied ('props-thin' when history is < 150 min).
- Team-recent minutes = minutes in the team's last 5 final games this season (divided by the games found) and
  only box rows for the player's CURRENT team: a just-traded player without props gets no fill minutes until he
  plays for his new team. The pool is exactly the players with such minutes > 0 (so no separate last-10-days rule
  is needed). A team with no final game this season yet (opening night) falls back to each player's recent
  minutes from any season.
- A player without box-score history gets rates from his position (labeled in minutes_source 'props-position').
- OUT (#7, fp.nba_status; numbers PROVISIONAL, see fp.model.nba_minutes): a player whose status is OUT on a playing
  team is dropped from the prop players and the fill pool, gets 0 minutes (minutes_source 'out', mean 0, no stats),
  and his team-recent minutes go to the team's fill players (same-position players first) before the fill. Prop
  players' minutes do not change. An OUT player with no props, no team-recent minutes and no RotoWire starter slot
  (long-term injured) gets no row. A RotoWire starter with no single-stat prop who is not in his team's pool (just
  traded) joins it with his this-season recent minutes from any team. status, status_source, starter and
  props_pulled_at are stored on every row; pulled props change nothing in the numbers.
- SIMULATION (#8, fp.model.nba_simulate; PROVISIONAL): every non-OUT row is simulated minutes first, then stats
  given minutes. fp_projections.mean = exact linear DK points + the simulated double/triple-double bonus (stored
  in bonus); sd, p10 (Floor), p50 (Median), p90 (Ceiling) come from the simulated DK points; single-stat sd from
  the draws. market_share stays the linear market fraction. OUT rows are all 0.
- FREEZE (ADR 0005): a game that has started (status in_progress/final/suspended, or tip_utc <= now; never when
  postponed/canceled) is not re-projected: its fp/stat/team_minutes rows are copied from the latest run of the
  game day created before its tip (frozen_run_id = that run, kept through later copies). Started with no pre-tip
  run (or no tip time) = projected live. Run notes list both.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Dict, List, Optional

from fp import nba_db, nba_markets, nba_status
from fp.model import nba_minutes, nba_props, nba_rates, nba_simulate, nba_team


def _team_days(con: sqlite3.Connection, team: str, game_day: str, n: int) -> List[str]:
    """Game days of the team's last n final games this season (the game day's season, counted season types)
    before the day, newest first."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    rows = con.execute(
        "SELECT game_day FROM games WHERE (home_team=? OR away_team=?) AND status='final' AND game_day<? "
        "AND season=? AND season_type IN (" + types + ") ORDER BY game_day DESC, game_id DESC LIMIT ?",
        (team, team, game_day, nba_db.season_of(game_day), n)).fetchall()
    return [r[0] for r in rows]


def _minutes_by_player(con: sqlite3.Connection, team: str, days: List[str]) -> Dict[str, float]:
    """{player_id: total minutes} on the given game days, counting only box rows for this team."""
    out: Dict[str, float] = {}
    if not days:
        return out
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    marks = ",".join("?" * len(days))
    for r in con.execute(
            "SELECT b.player_id, SUM(b.minutes) FROM box_scores b JOIN games g ON g.game_id=b.game_id "
            "WHERE g.game_day IN (" + marks + ") AND g.season_type IN (" + types + ") AND b.team=? AND b.played=1 "
            "AND b.minutes>0 AND b.player_id IS NOT NULL GROUP BY b.player_id", list(days) + [team]):
        out[r[0]] = r[1]
    return out


def _season_recent(con: sqlite3.Connection, game_day: str, n: int, ids: List[str]) -> Dict[str, Optional[float]]:
    """Mean minutes over each player's last n played games of the game day's season (None = none this season)."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    sql = ("SELECT b.minutes FROM box_scores b JOIN games g ON g.game_id = b.game_id "
           "WHERE b.player_id = ? AND g.game_day < ? AND g.season = ? AND g.season_type IN (" + types + ") "
           "AND b.played = 1 AND b.minutes > 0 ORDER BY g.game_day DESC, g.game_id DESC LIMIT ?")
    out: Dict[str, Optional[float]] = {}
    for pid in ids:
        mins = [r[0] for r in con.execute(sql, (pid, game_day, nba_db.season_of(game_day), int(n)))]
        out[pid] = sum(mins) / len(mins) if mins else None
    return out


def _ts(v) -> Optional[dt.datetime]:
    if not v:
        return None
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _freeze_sources(con: sqlite3.Connection, game_day: str, now: dt.datetime):
    """-> ({game_id: source run_id}, [started game_ids with no pre-tip run]) for the game day's started games."""
    runs = []
    for r in con.execute("SELECT run_id, created_at FROM projection_runs WHERE game_day=?", (game_day,)):
        t = _ts(r["created_at"])
        if t is not None:
            runs.append((t, r["run_id"]))
    runs.sort()
    frozen: Dict[str, int] = {}
    live: List[str] = []
    for g in con.execute("SELECT game_id, status, tip_utc FROM games WHERE game_day=?", (game_day,)).fetchall():
        status = (g["status"] or "").lower()
        if status in ("postponed", "canceled"):
            continue
        tip = _ts(g["tip_utc"])
        if not (status in ("in_progress", "final", "suspended") or (tip is not None and tip <= now)):
            continue
        src = None
        if tip is not None:
            for t, rid in runs:
                if t < tip and con.execute("SELECT 1 FROM fp_projections WHERE run_id=? AND game_id=? LIMIT 1",
                                           (rid, g["game_id"])).fetchone():
                    src = rid
        if src is None:
            live.append(g["game_id"])
        else:
            frozen[g["game_id"]] = src
    return frozen, live


def _aware(now: Optional[dt.datetime]) -> dt.datetime:
    now = now or dt.datetime.now(dt.timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)


def compute_run(con: sqlite3.Connection, game_day: str, now: Optional[dt.datetime] = None,
                settings: Optional[dict] = None, options: Optional[dict] = None, snapshot: Optional[dict] = None,
                cons: Optional[dict] = None, freeze: bool = True) -> Optional[dict]:
    """Everything build_market_run does except the writes -> {fp_rows, stat_rows, team_rows, frozen, notes,
    settings} (rows are the tuples build_market_run inserts), or None when nothing would be written.
    settings: None = the stored NBA settings. options: {"implied_weights": {stat: weight}} replaces
    nba_minutes.BASE_WEIGHT. cons: a precomputed nba_props.consensus (re-runs reuse it). freeze False: no frozen
    copies, every game is computed fresh. snapshot {player_id: {team, status, status_source, starter}} replaces
    the day's status lookup and (for those players) the team: a re-run of an earlier run's inputs."""
    now = _aware(now)
    options = options or {}
    if freeze:
        frozen, live_started = _freeze_sources(con, game_day, now)
    else:
        frozen, live_started = {}, []
    if cons is None:
        cons = nba_props.consensus(con, game_day)
    single: Dict[str, dict] = {}   # player_id -> {stat: consensus}
    combos: Dict[str, dict] = {}   # player_id -> {combo: consensus}
    for (pid, market), c in cons.items():
        if market in nba_db.STATS:
            single.setdefault(pid, {})[market] = c
        else:
            combos.setdefault(pid, {})[market] = c

    games = con.execute("SELECT game_id, home_team, away_team FROM games WHERE game_day=?", (game_day,)).fetchall()
    team_game = {}
    for g in games:
        team_game[g["home_team"]] = (g["game_id"], g["away_team"])
        team_game[g["away_team"]] = (g["game_id"], g["home_team"])
    if not team_game:
        return None

    info = {}
    for r in con.execute("SELECT player_id, full_name, position, team FROM players"):
        r = dict(r)
        if snapshot is not None and r["player_id"] in snapshot:
            r["team"] = snapshot[r["player_id"]].get("team")
            if snapshot[r["player_id"]].get("position") is not None:
                r["position"] = snapshot[r["player_id"]]["position"]
        if r["team"] in team_game:
            info[r["player_id"]] = r
    if snapshot is None:
        st = nba_status.day_status(con, game_day)
    else:
        st = {pid: {"status": s.get("status"), "source": s.get("status_source"), "starter": s.get("starter")}
              for pid, s in snapshot.items()}
    pulled = nba_status.pulled_props(con, game_day)
    out_set = {pid for pid in info if nba_status.is_out(st.get(pid))}
    prop_ids = sorted(p for p in single if p in info and p not in out_set)
    if settings is None:
        settings = nba_db.get_settings(con)

    # Team-recent minutes of everyone on a playing team (prop, fill and OUT players alike), per playing team.
    team_recent: Dict[str, Dict[str, float]] = {}   # team -> {player_id: R_team}
    by_team: Dict[str, List[str]] = {}
    for pid, r in info.items():
        by_team.setdefault(r["team"], []).append(pid)
    for team in team_game:
        last5 = _team_days(con, team, game_day, 5)
        cands = by_team.get(team, [])
        pool = {}
        if last5:
            mins = _minutes_by_player(con, team, last5)
            for pid in cands:
                if mins.get(pid, 0.0) > 0:
                    pool[pid] = mins[pid] / len(last5)
        else:
            for pid, (m, _n) in nba_rates.recent_minutes(con, game_day, settings["recent_games"], cands).items():
                if m:
                    pool[pid] = m
        team_recent[team] = pool

    # RotoWire starters (not OUT) with no single-stat prop and no team-recent minutes (just traded): this season's
    # recent minutes from any team put them in the pool.
    joiners = [pid for pid, r in info.items() if pid not in out_set and pid not in single
               and st.get(pid, {}).get("starter") is not None and pid not in team_recent[r["team"]]]
    for pid, m in _season_recent(con, game_day, settings["recent_games"], joiners).items():
        if m:
            team_recent[info[pid]["team"]][pid] = m

    fill_recent: Dict[str, Dict[str, float]] = {}   # team -> fill pool {player_id: R_team}
    out_recent: Dict[str, Dict[str, float]] = {}    # team -> {OUT player_id: R_team}
    for team in team_game:
        fill_recent[team] = {p: m for p, m in team_recent[team].items() if p not in single and p not in out_set}
        out_recent[team] = {p: team_recent[team].get(p, 0.0) for p in by_team.get(team, []) if p in out_set}
    # OUT players that would have been projected get a zero row.
    out_rows = sorted(p for p in out_set if p in single or team_recent[info[p]["team"]].get(p, 0.0) > 0
                      or st[p].get("starter") is not None)

    fill_ids = sorted(p for pool in fill_recent.values() for p in pool)
    ids = sorted(set(prop_ids) | set(fill_ids))
    if not ids and not frozen:
        return None

    rates = nba_rates.player_rates(con, game_day, settings["season_weights"], ids)
    recent = _season_recent(con, game_day, settings["recent_games"], prop_ids)
    implied_pts = {}
    for gid, d in nba_team.day_implied(con, game_day).items():
        g = next(x for x in games if x["game_id"] == gid)
        implied_pts[g["home_team"]] = d.get("home_implied")
        implied_pts[g["away_team"]] = d.get("away_implied")

    # Per player: minutes, stat means, sources. Prop players first (minutes never rescaled).
    proj: Dict[str, dict] = {}
    for pid in prop_ids:
        rate = (rates.get(pid) or {}).get("rates")
        rsrc = (rates.get(pid) or {}).get("rate_source")
        hist = (rates.get(pid) or {}).get("history_minutes") or 0.0
        r_recent = recent.get(pid)
        means = {s: c["mean"] for s, c in single[pid].items()}
        implied, weight = nba_minutes.implied_minutes(means, rate, r_recent,
                                                       options.get("implied_weights"))
        minutes = nba_minutes.projected_minutes(implied, weight, r_recent, hist)
        if implied is None:
            source = "recent" if minutes is not None else None
        else:
            if rsrc != "history":
                source = "props-position"
            else:
                source = "props-thin" if r_recent is None and hist < nba_minutes.H0 else "props"
        combo_means = {c: v["mean"] for c, v in combos.get(pid, {}).items()}
        proj[pid] = {"minutes": minutes, "implied": implied, "recent": r_recent, "source": source,
                     "combo_min": nba_minutes.combo_minutes(combo_means, rate), "rate": rate, "prop": True}

    team_info = {}
    for team in team_game:
        prop_min = sum((proj[p]["minutes"] or 0.0) for p in prop_ids if info[p]["team"] == team)
        base = nba_minutes.redistribute_out(fill_recent[team], out_recent[team],
                                            {p: info[p]["position"] for p in info if info[p]["team"] == team})
        mins, scale, total, flag = nba_minutes.team_fill(base, prop_min)
        team_info[team] = {"prop_min": prop_min, "scale": scale, "flag": flag, "fill": mins}
        for pid, m in mins.items():
            rate = (rates.get(pid) or {}).get("rates")
            combo_means = {c: v["mean"] for c, v in combos.get(pid, {}).items()}
            proj[pid] = {"minutes": m, "implied": None, "recent": fill_recent[team][pid], "source": "fill",
                         "combo_min": nba_minutes.combo_minutes(combo_means, rate), "rate": rate, "prop": False}

    # Stats; then points scaling of the fill players toward each team's implied points.
    means_of: Dict[str, Dict[str, float]] = {}
    src_of: Dict[str, Dict[str, str]] = {}
    for pid, d in proj.items():
        means, src = {}, {}
        for stat in nba_db.STATS:
            c = single.get(pid, {}).get(stat)
            if c is not None:
                means[stat], src[stat] = c["mean"], "market"
            elif d["rate"] and d["minutes"] is not None and d["rate"].get(stat) is not None:
                means[stat], src[stat] = d["rate"][stat] * d["minutes"], "fill"
        means_of[pid], src_of[pid] = means, src
    for team in team_game:
        ti = team_info[team]
        prop_pts = sum(means_of[p].get("pts", 0.0) for p in prop_ids if info[p]["team"] == team)
        fill_pts = sum(means_of[p].get("pts", 0.0) for p in ti["fill"])
        k, pflag = nba_minutes.points_scale(implied_pts.get(team), prop_pts, fill_pts)
        ti["points_scale"], ti["implied"] = k, implied_pts.get(team)
        if pflag:
            ti["flag"] = pflag if not ti["flag"] else ti["flag"] + "; " + pflag
        if k is not None:
            for p in ti["fill"]:
                for stat in ("pts", "fg3m"):
                    if stat in means_of[p]:
                        means_of[p][stat] *= k

    stat_rows = []
    fp_rows = []
    def status_cols(pid):
        s_ = st.get(pid) or {}
        return (s_.get("status"), s_.get("source"), s_.get("starter"), pulled.get(pid))

    for pid in out_rows:
        p = info[pid]
        gid, opp = team_game[p["team"]]
        fp_rows.append((pid, "dk", p["full_name"], p["position"], p["team"], opp, gid, 0.0, None, None, None, "out",
                        0.0, None, 0.0, 0.0, 0.0, 0.0, 0.0) + status_cols(pid))
    for pid in sorted(proj):
        d, p = proj[pid], info[pid]
        means = means_of[pid]
        sim = nba_simulate.simulate_player(means, d["minutes"], nba_simulate.seed_for(game_day, pid))
        for stat in nba_db.STATS:
            if stat in means:
                c = single.get(pid, {}).get(stat)
                stat_rows.append((pid, stat, means[stat], sim["stat_sd"].get(stat), src_of[pid][stat],
                                  c["n_books"] if c else None))
        for combo in nba_markets.COMBOS:
            c = combos.get(pid, {}).get(combo)
            if c is not None:
                stat_rows.append((pid, combo, c["mean"], None, "market", c["n_books"]))
        total = sum(abs(nba_markets.DK_SCORING[s] * m) for s, m in means.items())
        mkt = sum(abs(nba_markets.DK_SCORING[s] * means[s]) for s, x in src_of[pid].items() if x == "market")
        share = (round(mkt / total, 3) if total > 0 else 1.0) if d["prop"] else 0.0
        gid, opp = team_game[p["team"]]
        fp_rows.append((pid, "dk", p["full_name"], p["position"], p["team"], opp, gid, d["minutes"], d["implied"],
                        d["recent"], d["combo_min"], d["source"], sim["mean"], share, sim["bonus"], sim["sd"], sim["p10"], sim["p50"],
                        sim["p90"]) + status_cols(pid))

    team_rows = []
    flagged = 0
    for team in sorted(team_game):
        ti = team_info[team]
        fill_sum = sum(ti["fill"].values())
        flagged += 1 if ti["flag"] else 0
        team_rows.append((team_game[team][0], team, nba_minutes.TEAM_MINUTES, ti["prop_min"] + fill_sum,
                          ti["prop_min"], ti["scale"], ti["points_scale"], ti["implied"], ti["flag"],
                          sum(out_recent[team].values())))

    n_props = len(prop_ids)
    # started games with a pre-tip run are copied, not re-modeled: drop their fresh rows, and the fresh rows of
    # anyone in a copied game (a player who changed teams after the tip keeps his frozen row)
    frozen_players = set()
    for gid, src in frozen.items():
        frozen_players.update(r[0] for r in con.execute(
            "SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=?", (src, gid)))
    game_of = {r[0]: r[6] for r in fp_rows}
    fp_rows = [r for r in fp_rows if r[6] not in frozen and r[0] not in frozen_players]
    stat_rows = [r for r in stat_rows if game_of.get(r[0]) not in frozen and r[0] not in frozen_players]
    team_rows = [r for r in team_rows if r[0] not in frozen]
    if not (fp_rows or frozen):
        return None
    notes = "#8 sim: %d with props, %d filled, %d teams flagged, %d OUT" % (n_props, len(fill_ids), flagged,
                                                                          len(out_rows))
    if frozen:
        notes += "; frozen: " + ", ".join("%s (from run %d)" % (g, r) for g, r in sorted(frozen.items()))
    if live_started:
        notes += "; started without a pre-tip run (projected live): " + ", ".join(sorted(live_started))
    return {"fp_rows": fp_rows, "stat_rows": stat_rows, "team_rows": team_rows, "frozen": frozen, "notes": notes,
            "settings": settings}


def build_market_run(con: sqlite3.Connection, game_day: str, now: Optional[dt.datetime] = None) -> Optional[int]:
    """Write one projection run for the game day (props + implied minutes + team fill, simulated, started games
    frozen); returns run_id, or None (nothing written) when no player on a playing team gets a projection."""
    now = _aware(now)
    res = compute_run(con, game_day, now)
    if res is None:
        return None
    fp_rows, stat_rows, team_rows = res["fp_rows"], res["stat_rows"], res["team_rows"]
    frozen, notes, settings = res["frozen"], res["notes"], res["settings"]
    from fp import pipeline  # here: pipeline imports this module
    created = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with con:
        cur = con.execute("INSERT INTO projection_runs (game_day, created_at, notes, settings, code_version) "
                          "VALUES (?,?,?,?,?)",
                          (game_day, created, notes, json.dumps(settings, sort_keys=True), pipeline.VERSION))
        run_id = cur.lastrowid
        con.executemany(
            "INSERT INTO stat_projections (run_id, player_id, stat, mean, sd, source, n_books) VALUES (?,?,?,?,?,?,?)",
            [(run_id,) + r for r in stat_rows])
        con.executemany(
            "INSERT INTO fp_projections (run_id, player_id, scoring, name, position, team, opp, game_id, minutes, "
            "implied_minutes, recent_minutes, combo_minutes, minutes_source, mean, market_share, bonus, sd, p10, "
            "p50, p90, status, status_source, starter, props_pulled_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [(run_id,) + r for r in fp_rows])
        con.executemany(
            "INSERT INTO team_minutes (run_id, game_id, team, target_minutes, minutes_sum, market_minutes, "
            "fill_scale, points_scale, implied_points, flag, out_minutes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(run_id,) + r for r in team_rows])
        for gid, src in frozen.items():
            con.execute(
                "INSERT INTO fp_projections (run_id, player_id, scoring, name, position, team, opp, game_id, minutes, "
                "implied_minutes, recent_minutes, combo_minutes, minutes_source, status, status_source, starter, "
                "props_pulled_at, mean, sd, p10, p50, p90, market_share, frozen_run_id, bonus) "
                "SELECT ?, player_id, scoring, name, position, team, opp, game_id, minutes, implied_minutes, "
                "recent_minutes, combo_minutes, minutes_source, status, status_source, starter, props_pulled_at, "
                "mean, sd, p10, p50, p90, market_share, COALESCE(frozen_run_id, run_id), bonus "
                "FROM fp_projections WHERE run_id=? AND game_id=?", (run_id, src, gid))
            con.execute(
                "INSERT INTO stat_projections (run_id, player_id, stat, mean, sd, source, n_books) "
                "SELECT ?, player_id, stat, mean, sd, source, n_books FROM stat_projections WHERE run_id=? AND "
                "player_id IN (SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=?)",
                (run_id, src, src, gid))
            con.execute(
                "INSERT INTO team_minutes (run_id, game_id, team, target_minutes, minutes_sum, market_minutes, "
                "fill_scale, points_scale, implied_points, flag, out_minutes) "
                "SELECT ?, game_id, team, target_minutes, minutes_sum, market_minutes, fill_scale, points_scale, "
                "implied_points, flag, out_minutes FROM team_minutes WHERE run_id=? AND game_id=?",
                (run_id, src, gid))
    return run_id
