"""Projection engine entry point.

    run_projections(con, season, week) -> run_id
    python -m fp.model.project --season 2026 --week 13

Pipeline: week games -> team contexts (team totals / lines) -> prop consensus (volume and yards
solved under each player's range, fp.model.nfl_ranges) -> per-team usage
allocation (markets first, usage model fills gaps, team adds up)
-> DSTs -> kickers (fp.model.kicker) and IDP tackles (fp.model.idp) -> both teams of each game simulated together
(fp.model.nfl_box_sim) -> write projection_runs / stat_projections / fp_projections. Missing data degrades to model
defaults; any per-team/per-player failure is logged in projection_runs.notes, never raised.
"""
from __future__ import annotations

import argparse
import copy
import json
import logging
import sqlite3
import sys
import traceback
from collections import defaultdict
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Mapping, NamedTuple, Optional

from fp import db, injuries
from fp.markets import IDP_POSITIONS, SCORING, SCORING_SYSTEMS
from fp.model import dst as dst_mod
from fp.model import dst_sacks
from fp.model import idp as idp_mod
from fp.model import kicker as kicker_mod
from fp.league.rules import offense_stats, step_means
from fp.model import nfl_box_sim, nfl_ranges, no_props, reuse
from fp.model.nfl_ranges import NflRanges, resolve_market
from fp.model.props import market_consensus
from fp.model.scoring import DST_WEIGHTS
from fp.model.simulate import N_SIMS, describe, fantasy_distribution, seed_of
from fp.model.team import build_team_contexts, week_games
from fp.model.usage import VOLUME_COLUMNS, allocate_team, availability, load_history, recent_player_rows
from fp.teams import norm_team

log = logging.getLogger("fp.model")
POSITIONS = ("QB", "RB", "WR", "TE")
# K / IDP positions (Sleeper detail positions mapped onto the contract's K, LB, DB)
DEF_POS_MAP = {"K": "K", "PK": "K", "LB": "LB", "ILB": "LB", "OLB": "LB", "MLB": "LB",
               "DB": "DB", "CB": "DB", "S": "DB", "SS": "DB", "FS": "DB"}
KICK_IDP_MARKETS = {"fg_made", "xp_made", "kicking_pts", "tackles", "tackles_solo", "tackle_assists", "def_sacks"}
# player_week_stats columns kickers and IDP use (any other is not read)
KICK_IDP_COLUMNS = ("season", "week", "team", "fg_att", "fg_made", "fg_made_0_39", "fg_made_40_49", "fg_made_50p",
                    "xp_att", "xp_made", "tackles", "tackles_solo", "tackle_assists")
SKIP_PLAYER_STATUS = {"inactive", "practice squad"}
OUT_PLAYER_STATUS = {"injured reserve", "physically unable to perform", "suspended", "non football injury"}


def _q(con, sql, args=()):
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.Error as e:
        log.warning("query failed: %s (%s)", e, sql[:60])
        return []


def build_rosters(con, teams: set[str], market: dict, notes: list, inj: dict) -> dict[str, list[dict]]:
    players = {}
    for r in _q(con, f"SELECT * FROM players WHERE position IN ({','.join('?' * len(POSITIONS))})", POSITIONS):
        players[r["player_id"]] = dict(r)
    # DK salaries (current team/position are authoritative); skip showdown captain rows
    dk = {}
    for r in _q(con, """SELECT player_id, name, position, team, MAX(salary) AS salary FROM dk_salaries
                        WHERE player_id IS NOT NULL AND roster_positions NOT LIKE 'CPT%'
                        GROUP BY player_id"""):
        t = norm_team(r["team"])
        if t in teams and r["position"] in POSITIONS:
            dk[r["player_id"]] = {"team": t, "pos": r["position"], "salary": r["salary"], "name": r["name"]}
    unmatched = _q(con, "SELECT COUNT(*) FROM dk_salaries WHERE player_id IS NULL AND position != 'DST'")
    if unmatched and unmatched[0][0]:
        notes.append(f"{unmatched[0][0]} DK salary rows without player_id skipped")
    market_pids = {pid for pid, mkt in market if mkt not in KICK_IDP_MARKETS}

    rosters: dict[str, list[dict]] = {t: [] for t in teams}
    seen = set()
    for pid in set(players) | set(dk):
        p = players.get(pid, {})
        d = dk.get(pid)
        team = d["team"] if d else norm_team(p.get("team"))
        pos = d["pos"] if d else p.get("position")
        if team not in teams or pos not in POSITIONS or pid in seen:
            continue
        pstat = (p.get("status") or "").lower()
        if pstat in SKIP_PLAYER_STATUS and not d and pid not in market_pids:
            continue
        i_ = inj.get(pid) or {}
        avail = 1.0 if i_.get("carried_out") else availability(i_.get("status"))
        if pstat in OUT_PLAYER_STATUS:
            avail = 0.0
        seen.add(pid)
        rosters[team].append({"pid": pid, "name": p.get("full_name") or (d or {}).get("name") or pid, "pos": pos,
                              "team": team, "avail": avail, "status": i_.get("status") or p.get("status"),
                              "on_dk": d is not None, "salary": d["salary"] if d else None})
    orphan = market_pids - seen
    if orphan:
        notes.append(f"{len(orphan)} players with props not on a slate roster (ignored)")
    return rosters


def _market_share(stats: dict, scoring: str) -> float:
    w = SCORING[scoring]
    tot = sum(abs(w.get(k, 0) * v["mean"]) for k, v in stats.items())
    mk = sum(abs(w.get(k, 0) * v["mean"]) for k, v in stats.items() if v["source"] == "market")
    return mk / tot if tot > 0 else 0.0


def build_def_rosters(con, teams: set[str], by_player: dict, inj: dict) -> dict[str, list[dict]]:
    """team -> [{pid, name, pos (K/LB/DB), team, avail, status}] from players + inj (injuries.week_statuses)."""
    out: dict[str, list[dict]] = {t: [] for t in teams}
    for r in _q(con, "SELECT * FROM players"):
        pos = DEF_POS_MAP.get((r["position"] or "").upper())
        team = norm_team(r["team"])
        if not pos or team not in teams:
            continue
        pstat = (r["status"] or "").lower()
        if pstat in SKIP_PLAYER_STATUS and r["player_id"] not in by_player:
            continue
        i_ = inj.get(r["player_id"]) or {}
        avail = 1.0 if i_.get("carried_out") else availability(i_.get("status"))
        if pstat in OUT_PLAYER_STATUS:
            avail = 0.0
        out[team].append({"pid": r["player_id"], "name": r["full_name"] or r["player_id"], "pos": pos, "team": team,
                          "avail": avail, "status": i_.get("status") or r["status"]})
    return out


def _lb_db_cap(prow_all: list[dict], tw: dict, real: set) -> float:
    """Cap on LB+DB share of team tackles: history share (team-weeks with real def_tackles) + 0.05."""
    lbdb = defaultdict(float)
    for r in prow_all:
        t = idp_mod._tackles(r)
        if t and DEF_POS_MAP.get((r.get("position") or "").upper()) in ("LB", "DB"):
            lbdb[(r["season"], r["week"], norm_team(r.get("team")))] += t
    num = den = 0.0
    for k, v in lbdb.items():
        if k in tw and k in real:
            num, den = num + v, den + tw[k]
    return min(max(num / den + 0.05, 0.65), 0.92) if den > 500 else idp_mod.LB_DB_SHARE


class KickIdpHistory(NamedTuple):
    """What kickers and IDP need from past weeks. Kept between runs (fp.model.reuse): read only."""
    rows: Mapping[str, tuple]           # player_id -> his last weeks, newest first
    team_tackles: Mapping[tuple, float]
    league_rate: float
    team_rate: Mapping[str, float]
    share: float


def kick_idp_history(con, season: int, week: int, gsis_map: dict) -> KickIdpHistory:
    rows_by_pid, prow_all = recent_player_rows(con, season, week, gsis_map, n=kicker_mod.KICK_GAMES,
                                               columns=KICK_IDP_COLUMNS)
    team_rows = [dict(r) for r in con.execute("""SELECT season, week, team, opp, plays, def_tackles
                                              FROM team_week_stats WHERE (season=? AND week<?) OR season=?
                                              ORDER BY season DESC, week DESC""", (season, week, season - 1))]
    tw = idp_mod.team_week_tackles(team_rows, prow_all)
    real = {(r["season"], r["week"], norm_team(r["team"])) for r in team_rows if r.get("def_tackles") is not None}
    league_rate, team_rate = idp_mod.tackle_rates(team_rows, tw)
    share = _lb_db_cap(prow_all, tw, real)
    rows = {pid: tuple(MappingProxyType(r) for r in rs) for pid, rs in rows_by_pid.items()}
    return KickIdpHistory(MappingProxyType(rows), MappingProxyType(tw), league_rate, MappingProxyType(team_rate), share)


def usage_history(con, season: int, week: int, gsis_map: dict) -> Mapping[str, Mapping[str, float]]:
    """load_history, read only (kept between runs)."""
    hist = load_history(con, season, week, gsis_map)
    return MappingProxyType({pid: MappingProxyType(h) for pid, h in hist.items()})


def _history_checks(season: int, week: int) -> list:
    """Every stored value the saved history reads. A column, table or season it starts to read must be added here."""
    text, whole, real = reuse.text, reuse.whole, reuse.real
    past = " WHERE (season=? AND week<?) OR season=?"
    args = (season, week, season - 1)
    who = ("gsis_id", "player_id", "position", "team")
    stats = [x for x in dict.fromkeys(VOLUME_COLUMNS + KICK_IDP_COLUMNS) if x not in who + ("season", "week")]
    return [
        ("SELECT " + ", ".join([text(x) for x in who] + [whole("season"), whole("week")] + [real(x) for x in stats]) +
         " FROM player_week_stats" + past, args),
        ("SELECT " + ", ".join([text("team"), text("opp"), whole("season"), whole("week"), real("plays"),
                                real("def_tackles")]) + " FROM team_week_stats" + past, args),
        ("SELECT " + text("gsis_id") + ", " + text("player_id") + " FROM players WHERE gsis_id IS NOT NULL", ())]


def project_kickers_idp(con, season, week, ctx, by_player, gsis_map, notes, inj,
                        history: Optional[KickIdpHistory] = None):
    """Kicker + IDP stat rows and fp rows (std/half/ppr), counts for the notes, and each kicker's simulation inputs
    (sim_inputs). Degrades to model/replacement levels without data."""
    rosters = build_def_rosters(con, set(ctx), by_player, inj)
    if history is None:
        history = kick_idp_history(con, season, week, gsis_map)
    rows_by_pid, tw, league_rate, team_rate, share = history
    stat_rows, fp_rows, sim_rows = [], [], []
    counts = {"K": 0, "LB": 0, "DB": 0}
    for team, roster in sorted(rosters.items()):
        c = ctx[team]
        # ---- kicker: one per team (props > recent kicks > anyone), skipping unavailable ones
        ks = [p for p in roster if p["pos"] == "K" and p["avail"] > 0]
        if ks:
            def kkey(p):
                mk = by_player.get(p["pid"], {})
                rs = rows_by_pid.get(p["pid"], [])
                return (any(m in mk for m in kicker_mod.MKT_SD), sum((r.get("fg_att") or 0) + (r.get("xp_att") or 0)
                                                                    for r in rs[:8]))
            p = max(ks, key=kkey)
            try:
                stats, info = kicker_mod.kicker_means(c, rows_by_pid.get(p["pid"]), by_player.get(p["pid"], {}),
                                                      p["avail"])
                dist, sds = kicker_mod.kicker_distribution(stats, info["rates"], seed=f"{season}-{week}-{p['pid']}")
                ms = kicker_mod.market_share(stats, info)
                for k, v in stats.items():
                    stat_rows.append((p["pid"], k, v["mean"], sds.get(k), v["source"], v["n_books"]))
                for sc, d in dist.items():
                    fp_rows.append((p["pid"], sc, p["name"], "K", team, c["opp"], c["game_id"], d["mean"], d["sd"],
                                    d["p10"], d["p50"], d["p90"], ms))
                sim_rows.append((p["pid"], json.dumps({"rates": info["rates"]})))
                counts["K"] += 1
            except Exception:  # noqa: BLE001
                notes.append(f"{team}: kicker failed: {traceback.format_exc(limit=1).strip().splitlines()[-1]}")
        elif any(p["pos"] == "K" for p in roster):
            notes.append(f"{team}: no available kicker")
        # ---- IDP tackles
        idp = [dict(p, rows=rows_by_pid.get(p["pid"])) for p in roster if p["pos"] in IDP_POSITIONS]
        if not idp:
            continue
        opp_plays = (ctx.get(c["opp"]) or {}).get("plays", idp_mod.BASE_OPP_PLAYS)
        team_tk = idp_mod.expected_team_tackles(opp_plays, team_rate.get(team, league_rate))
        try:
            alloc = idp_mod.allocate_team_tackles(team_tk, idp, by_player, tw, share)
        except Exception:  # noqa: BLE001
            notes.append(f"{team}: IDP allocation failed: {traceback.format_exc(limit=1).strip().splitlines()[-1]}")
            continue
        for p in idp:
            v = alloc.get(p["pid"])
            if v is None:
                continue
            dist, sd = idp_mod.tackle_distribution(v["mean"], seed=f"{season}-{week}-{p['pid']}")
            stat_rows.append((p["pid"], "tackles", v["mean"], sd, v["source"], v["n_books"]))
            for sc, d in dist.items():
                fp_rows.append((p["pid"], sc, p["name"], p["pos"], team, c["opp"], c["game_id"], d["mean"], d["sd"],
                                d["p10"], d["p50"], d["p90"], 1.0 if v["source"] == "market" else 0.0))
            counts[p["pos"]] += 1
    counts["tackle_rate"] = round(league_rate, 3)
    counts["lbdb_cap"] = round(share, 3)
    return stat_rows, fp_rows, counts, sim_rows


def _parse_ts(v) -> Optional[datetime]:
    """ISO string / datetime -> aware UTC datetime (naive treated as UTC); None if unparseable."""
    if v is None or v == "":
        return None
    if not isinstance(v, datetime):
        try:
            v = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def find_freeze_sources(con, season: int, week: int, games: dict, now: datetime) -> tuple[dict, list]:
    """For games with kickoff <= now: {game_id: source run_id} (latest run created before kickoff) and the
    list of started game_ids that have no pre-kickoff run (projected live)."""
    runs = []
    for r in _q(con, "SELECT run_id, created_at FROM projection_runs WHERE season=? AND week=?", (season, week)):
        t = _parse_ts(r["created_at"])
        if t is not None:
            runs.append((t, r["run_id"]))
    runs.sort()
    frozen, live_started = {}, []
    for gid, g in games.items():
        ko = _parse_ts(g.get("kickoff"))
        if ko is None or ko > now:
            continue
        src = [rid for t, rid in runs if t < ko]
        if src:
            frozen[gid] = src[-1]
        else:
            live_started.append(gid)
    return frozen, live_started


def simulate_games(ctx: dict, drawn: dict, dst_stats: dict, kickers: dict, seed: str, notes: list) -> tuple[list, dict]:
    """Both teams of each game together (ADR 0048): ([(game_id, what it was drawn from)], {player_id: (distribution, stat
    sds, fp.league.rules.step_means)}). Players projected for nothing are left out; so is a game that fails (noted)."""
    games: dict[str, list] = defaultdict(list)
    for team in sorted(drawn):
        games[ctx[team]["game_id"]].append(team)
    boxes, out = [], {}
    for gid, teams in sorted(games.items()):
        try:
            sides, means = [], {}
            for team in teams + [ctx[t]["opp"] for t in teams if len(teams) == 1]:
                rows = [r for r in drawn.get(team, []) if any(v > 0 for v in r[2].values())]
                means.update({p["pid"]: m for p, _s, m, _r in rows})
                sides.append({"team": team, "implied": float(ctx[team]["implied"]), "dst": dst_stats.get(team),
                              "kicker": kickers.get(team), "players": [{"player_id": p["pid"], "means": m, "ranges": r} for p, _s, m, r in rows]})
            box, got = nfl_box_sim.new_games(sides, seed_of(f"{seed}-{gid}"), N_SIMS)
            out.update({pid: describe(means[pid], g) + (step_means(offense_stats(g)),) for pid, g in got.items()})
            boxes.append((gid, box))
        except Exception:  # noqa: BLE001 - these players are simulated one by one instead
            notes.append(f"{gid}: whole-game simulation failed, players drawn alone: "
                         f"{traceback.format_exc(limit=1).strip().splitlines()[-1]}")
    return boxes, out


def run_projections(con: sqlite3.Connection, season: int, week: int, now=None, notes_extra: str = "",
                    ranges_cfg: Optional[dict] = None, no_props_hours: Optional[float] = None,
                    box_sim: Optional[bool] = None) -> int:
    """ranges_cfg: player ranges to use instead of fp/model/nfl_ranges.json ({} = the old fixed ranges, ADR 0029).
    no_props_hours: hours before kickoff from which a player without any prop counts as not playing (ADR 0047), 0 =
    never. None = as set (fp.model.no_props). box_sim: simulate each game whole (ADR 0048), or every
    player by himself. None = as set (fp.model.nfl_box_sim)."""
    notes: list[str] = []
    now_dt = _parse_ts(now) or datetime.now(timezone.utc)
    all_games = week_games(con, season, week)
    if not all_games:
        notes.append("no games found for this week")
    # freeze rule: started games with a pre-kickoff run are copied, not re-modeled
    frozen, live_started = find_freeze_sources(con, season, week, all_games, now_dt)
    games = {gid: g for gid, g in all_games.items() if gid not in frozen}
    # final games are not in week_games: copy them from their last pre-kickoff run too (never project live)
    finals = {}
    for r in _q(con, "SELECT away_team, home_team, kickoff_utc FROM games WHERE season=? AND week=? "
                     "AND lower(status) IN ('final', 'postponed', 'canceled')", (season, week)):
        gid = f"{season}_{week:02d}_{norm_team(r['away_team'])}_{norm_team(r['home_team'])}"
        finals[gid] = {"game_id": gid, "kickoff": r["kickoff_utc"]}
    if finals:
        fin_frozen, _ = find_freeze_sources(con, season, week, finals, datetime.max.replace(tzinfo=timezone.utc))
        frozen.update(fin_frozen)
    ctx = build_team_contexts(con, season, week, games, notes)
    try:
        market = market_consensus(con, season, week)
    except Exception as e:  # noqa: BLE001
        market, _ = {}, notes.append(f"props consensus failed: {e}")
    # past weeks only, reused from the last run of the week when none of it changed (fp.model.reuse)
    ranges_error, kick_idp = None, None
    with reuse.NFL.open(con, (season, week), _history_checks(season, week)) as saved:
        # read errors are raised here, not turned into "no rows" (_q): an empty history must not be kept
        gsis_map = {r["gsis_id"]: r["player_id"] for r in con.execute(
            "SELECT gsis_id, player_id FROM players WHERE gsis_id IS NOT NULL")}
        try:
            hist = saved.get("usage", None, lambda: usage_history(con, season, week, gsis_map))
        except sqlite3.Error as e:
            hist = {}
            notes.append(f"player usage history failed, replacement levels used: {e}")
        try:
            cfg = nfl_ranges.params() if ranges_cfg is None else ranges_cfg
            player_ranges = saved.get("ranges", cfg, lambda: NflRanges(con, season, week, gsis_map, copy.deepcopy(cfg)))
        except Exception as e:  # noqa: BLE001
            ranges_error = e
        try:
            kick_idp = saved.get("kick_idp", None, lambda: kick_idp_history(con, season, week, gsis_map))
        except Exception as e:  # noqa: BLE001 - project_kickers_idp tries again below and notes the failure
            log.warning("kicker / IDP history failed: %s", e)
    try:
        if ranges_error is not None:
            raise ranges_error
        market = resolve_market(market, player_ranges, {r["player_id"]: r["position"] for r in _q(
            con, "SELECT player_id, position FROM players")})
    except Exception as e:  # noqa: BLE001 - the old fixed ranges for the whole run, never half of each
        player_ranges = NflRanges(con, season, week, gsis_map, {})
        notes.append(f"player ranges failed, old fixed ranges used: {e}")
    by_player: dict[str, dict] = {}
    for (pid, mkt), v in market.items():
        by_player.setdefault(pid, {})[mkt] = (v["mean"], v["n_books"])
    inj = injuries.week_statuses(con, season, week)
    rosters = build_rosters(con, set(ctx), market, notes, inj)
    absent: set[str] = set()     # no prop from any book close to kickoff: projected as not playing
    try:
        hours = no_props.hours_set(con) if no_props_hours is None else no_props_hours
        prices = no_props.load_prices(con, season, week) if hours > 0 else None
        if prices is not None:
            for team, roster in rosters.items():
                absent |= no_props.not_playing(roster, prices, _parse_ts(games[ctx[team]["game_id"]].get("kickoff")),
                                               now_dt, hours)
    except Exception as e:  # noqa: BLE001 - all teams or none
        absent = set()
        notes.append(f"no-props check failed, nobody left out for it: {e}")
    if absent:
        notes.append(f"{len(absent)} players without any prop this close to kickoff: projected as not playing")
        for roster in rosters.values():
            for p in roster:
                if p["pid"] in absent:
                    p["avail"] = 0.0
    n_carried = sum(1 for ps in rosters.values() for p in ps
                    if (inj.get(p["pid"]) or {}).get("carried_out") and p["pid"] not in absent)
    if n_carried:
        notes.append(f"{n_carried} offensive players Out last week, no news yet: projected as playing")

    created = now_dt.replace(microsecond=0).isoformat()
    stat_rows, fp_rows = [], []
    sim_rows = []    # (player_id, JSON): what his simulated games need besides the stat means, for league scoring
    quantiles = []   # (player_id, DK points if he plays): fp.model.simulate.quantile_grid, for Cash %
    drawn: dict[str, list] = {}   # team -> [(player, stats, means, ranges)], simulated once every team is known
    dst_stats: dict[str, dict] = {}
    starters: dict[str, str | None] = {}  # team -> starting QB pid (allocated teams only)
    for team, roster in sorted(rosters.items()):
        c = ctx[team]
        for p in roster:
            p["hist"] = hist.get(p["pid"])
        try:
            alloc, T = allocate_team(c, roster, by_player)
        except Exception:  # noqa: BLE001
            notes.append(f"{team}: allocation failed: {traceback.format_exc(limit=1).strip().splitlines()[-1]}")
            continue
        starters[team] = T.get("starter_qb")
        for p in roster:
            stats = alloc.get(p["pid"])
            if stats is None:
                continue
            drawn.setdefault(team, []).append((p, stats, {k: v["mean"] for k, v in stats.items()},
                                               player_ranges.for_player(p["pid"], p["pos"])))

    # DST (after every offense, so the opposing starter is known): INTs = his pass_int props (ADR 0020);
    # sacks = defenders' sack props + the model for defenders without one (ADR 0022)
    try:
        sack_mkt = dst_sacks.sack_market(con, season, week, by_player,
                                         {t: dst_mod.model_sacks(ctx[t]) for t in starters}, notes)
    except Exception as e:  # noqa: BLE001
        sack_mkt = {}
        notes.append(f"DST sack props failed: {e}")
    for team in sorted(starters):
        c = ctx[team]
        try:
            qb = starters.get(c["opp"])
            c["opp_qb_int"] = (by_player.get(qb) or {}).get("pass_int") if qb else None
            c["sack_market"] = sack_mkt.get(team)
            m, sds, d = dst_mod.project_dst(c)
            quantiles.append((team, d["q"]))
            dst_stats[team] = m
            sim_rows.append((team, json.dumps({"opp_implied": float(c["opp_implied"])})))
            src = dst_mod.dst_sources(c)
            frac = dst_mod.market_fraction(c, m)
            for k, v in m.items():
                stat_rows.append((team, k, v, sds.get(k), "market" if k in src else "model", src.get(k, 0)))
            stat_pts = {k: w * m[k] for k, w in DST_WEIGHTS.items()}
            tot = sum(abs(v) for v in stat_pts.values()) + abs(d["mean"] - sum(stat_pts.values()))
            share = sum(abs(stat_pts[k]) * frac.get(k, 0.0) for k in src) / tot if tot > 0 else 0.0
            for sc in SCORING_SYSTEMS:  # DK DST rules used for every scoring system
                fp_rows.append((team, sc, f"{team} DST", "DST", team, c["opp"], c["game_id"], d["mean"], d["sd"],
                                d["p10"], d["p50"], d["p90"], share))
        except Exception:  # noqa: BLE001
            notes.append(f"{team}: DST failed")

    try:
        k_stats, k_fp, kd_counts, k_sim = project_kickers_idp(con, season, week, ctx, by_player, gsis_map, notes, inj,
                                                       kick_idp)
        stat_rows += k_stats
        fp_rows += k_fp
        sim_rows += k_sim
        kickers = {r[4]: r[0] for r in k_fp if r[3] == "K"}
    except Exception:  # noqa: BLE001
        kd_counts, kickers = {}, {}
        notes.append(f"K/IDP failed: {traceback.format_exc(limit=1).strip().splitlines()[-1]}")

    boxes, dists = [], {}
    if nfl_box_sim.is_on(con) if box_sim is None else box_sim:
        boxes, dists = simulate_games(ctx, drawn, dst_stats, kickers, f"{season}-{week}", notes)
    n_players = 0
    for team, rows in drawn.items():
        c = ctx[team]
        for p, stats, means, p_ranges in rows:
            pid = p["pid"]
            try:
                if pid in dists:
                    dist, sds, steps = dists[pid]
                    inputs = {"steps": steps}
                else:
                    dist, sds = fantasy_distribution(means, seed=f"{season}-{week}-{pid}", ranges=p_ranges)
                    inputs = {"ranges": p_ranges}
            except Exception:  # noqa: BLE001
                notes.append(f"{pid}: simulation failed")
                continue
            n_players += 1
            quantiles.append((pid, dist["dk"]["q"]))
            sim_rows.append((pid, json.dumps(inputs)))
            for k, v in stats.items():
                stat_rows.append((pid, k, v["mean"], sds.get(k), v["source"], v["n_books"]))
            for sc in SCORING_SYSTEMS:
                d = dist[sc]
                fp_rows.append((pid, sc, p["name"], p["pos"], team, c["opp"], c["game_id"], d["mean"], d["sd"],
                                d["p10"], d["p50"], d["p90"], _market_share(stats, sc)))

    n_tt = sum(1 for c in ctx.values() if c.get("has_team_totals"))
    head = (f"games={len(games)} teams={len(ctx)} teams_with_team_totals={n_tt} players={n_players} "
            f"market_player_stats={len(market)} hist_players={len(hist)} "
            + " ".join(f"{k}={v}" for k, v in kd_counts.items())).strip()
    freeze_note = ""
    if frozen or live_started:
        freeze_note = "frozen games: " + (", ".join(f"{g} (from run {r})" for g, r in sorted(frozen.items())) or "none")
        if live_started:
            freeze_note += "; started without pre-kickoff run (projected live): " + ", ".join(sorted(live_started))
    note = "; ".join([head] + ([freeze_note] if freeze_note else []) + ([notes_extra] if notes_extra else [])
                     + notes[:40])
    with con:
        cur = con.execute("INSERT INTO projection_runs(season, week, created_at, notes) VALUES (?,?,?,?)",
                          (season, week, created, note))
        run_id = cur.lastrowid
        con.executemany("INSERT OR REPLACE INTO stat_projections (run_id,player_id,stat,mean,sd,source,n_books) VALUES (?,?,?,?,?,?,?)",
                        [(run_id, *r) for r in stat_rows])
        con.executemany("INSERT OR REPLACE INTO fp_projections (run_id,player_id,scoring,name,position,team,opp,game_id,mean,sd,p10,p50,p90,market_share,no_props) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [(run_id, *r, 1 if r[0] in absent else None) for r in fp_rows])
        con.executemany("INSERT OR REPLACE INTO dk_quantiles (run_id, player_id, q) VALUES (?,?,?)",
                        [(run_id, *r) for r in quantiles])
        con.executemany("INSERT OR REPLACE INTO sim_inputs (run_id, player_id, inputs) VALUES (?,?,?)",
                        [(run_id, *r) for r in sim_rows])
        con.executemany("INSERT OR REPLACE INTO box_sim_inputs (run_id, game_id, inputs) VALUES (?,?,?)",
                        [(run_id, *r) for r in boxes])
        for gid, src in frozen.items():
            con.execute("""INSERT OR REPLACE INTO fp_projections
                           (run_id,player_id,scoring,name,position,team,opp,game_id,mean,sd,p10,p50,p90,market_share,no_props,
                            frozen_run_id)
                           SELECT ?,player_id,scoring,name,position,team,opp,game_id,mean,sd,p10,p50,p90,market_share,no_props,
                                  COALESCE(frozen_run_id, run_id)
                           FROM fp_projections WHERE run_id=? AND game_id=?""", (run_id, src, gid))
            con.execute("""INSERT OR REPLACE INTO stat_projections (run_id,player_id,stat,mean,sd,source,n_books)
                           SELECT ?,player_id,stat,mean,sd,source,n_books FROM stat_projections
                           WHERE run_id=? AND player_id IN
                                 (SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=?)""",
                        (run_id, src, src, gid))
            con.execute("""INSERT OR REPLACE INTO sim_inputs (run_id, player_id, inputs)
                           SELECT ?,player_id,inputs FROM sim_inputs WHERE run_id=? AND player_id IN
                                 (SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=?)""",
                        (run_id, src, src, gid))
    log.info("run %s: %s", run_id, head)
    return run_id


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--db", default=None, help="SQLite path (default FP_DB / data/fp.db)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    con = db.connect(a.db)
    run_id = run_projections(con, a.season, a.week)
    print(f"run_id={run_id}")
    for r in con.execute("""SELECT name, position, team, mean, sd, p90, market_share FROM fp_projections
                            WHERE run_id=? AND scoring='dk' ORDER BY mean DESC LIMIT 15""", (run_id,)):
        print(f"  {r['name']:<24} {r['position']:<3} {r['team']:<4} {r['mean']:6.2f} sd {r['sd']:5.2f} "
              f"p90 {r['p90']:6.2f} mkt {r['market_share']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
