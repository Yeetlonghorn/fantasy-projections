"""NBA projections from props, implied minutes and the 240-minute fill (#4, #6).

What is market and what is fill:
- MARKET: a stat's mean is the de-vigged consensus of the game day's matched player props
  (fp.model.nba_props.consensus). Combo props (pts+reb etc.) are stored as check rows only, never summed.
- PROP PLAYERS (a single-stat prop): minutes = implied minutes (market mean / per-minute rate), not blended with
  recent minutes (ADR 0015, fp.model.nba_minutes); un-propped stats = per-minute rate x those minutes, source
  'fill'. 'props-thin' when his box-score history is under 150 minutes (his rates lean on the position average).
- FILL PLAYERS (no single-stat prop, combo-only included): the minutes the prop players leave of 240 + expected
  overtime, split by position group (G/F/C) in the team's recent mix, then by team-recent minutes (ADR 0015).
  Prop minutes over the target: fill players get 0 and the team is flagged. Points fit (ADR 0019, setting
  points_fit): fill minutes then move up or down so the team's points equal its implied points, prop players'
  minutes moving the other way inside their position group (market stats kept, 48 hard, players over setting
  minutes_warning flagged); team_minutes.points_scale = fitted / pre-fit fill minutes. Runs without points_fit:
  fill pts and fg3m move halfway toward the implied points (clipped), points_scale = that factor. Stats are rate x minutes, source 'fill'; market_share 0. A team
  that cannot reach the target is flagged in team_minutes.flag, never hidden. team_minutes.fill_scale = fill
  minutes / the fill players' team-recent minutes (a summary; no single scale is applied any more).
  ADR 0023 (settings starter_minutes, fill_flag_factor): the fill splits by BASELINE minutes = team-recent minutes,
  raised to at least starter_minutes (27) for a RotoWire starter (one with none joins the pool at 27); no 1.5x cap
  (48 hard). Flags on the player's row (fp_projections.minutes_flag), not the team: a starter whose baseline was
  raised ('Spot starter'), a fill player past fill_flag_factor (1.5) x his baseline. Runs whose settings lack
  these keys: no starter floor, fill capped at min(1.5 x team-recent, 40).
  ADR 0031 (setting fill_fit): the baseline and the split are fitted on box scores (fp.model.nba_fill): the team's
  earlier games this season weighted by how recent they are and how much the same players were available, his
  minutes in today's role, benched games as 0; only a fitted share of the minutes goes through the position groups.
  It replaces team-recent minutes, starter_minutes and the last-10-games position mix. Runs without it: as above.
  ADR 0032 (setting play_chance, needs fill_fit): a fill player's minutes = his chance to play x his minutes if he
  plays (fp.model.nba_play_chance). The fitted fill above runs first and gives the chance; the minutes left and the
  points fit are then split by new weights. Both numbers are stored (fp_projections.play_chance, minutes_if_plays;
  NULL for everyone else) and the simulation draws a benched night as 0. Runs without it: as above.
  ADR 0045 (setting early_minutes, needs fill_fit): on a team with fewer than under_props (5) players with a
  single-stat prop, the expected minutes of the others come from a model fitted on all players
  (fp.model.nba_early_minutes): before the props are up they are not just the bench. The points step after
  the fill works on these minutes; the chance to play stays ADR 0032's. Teams with more props and runs without the setting: as above.
  ADR 0044 (setting props_locked, needs points_fit; fp.model.nba_bench): replaces the points fit. No minutes move toward
  the team total: prop players keep their implied minutes, and one factor on the fill players' pts and fg3m makes the
  team's points equal its implied points. On a team with at least bench_split.min_props prop players the fill's minutes
  are split again first, steeper. team_minutes.props_locked = 1 and points_scale = that factor. Runs without it: the
  points fit.
- Recent minutes of a prop player (shown, and used only when no prop implies minutes) count only games of the
  game day's season.
- Team-recent minutes = his minutes in the team's last 10 final games this season / the games he PLAYED in them,
  but at least 5 (fewer when the team has fewer games), counting only box rows for the player's CURRENT team. A
  player back from injury who has played 5 of the 10 keeps his real average (his status says whether he plays
  today); one seen once in garbage time does not look like a rotation player. A just-traded player without props
  (last game this season for another team) joins the pool with his recent minutes there x traded_factor (0.75;
  older runs: no fill minutes until he plays for his new team). The pool is exactly the players with such minutes > 0. The team's position mix is the same window's
  box-score minutes by group, everyone counted. A team with no final game this season yet (opening night) falls
  back to each player's recent minutes from any season, for both.
- A player without box-score history gets rates from his position (labeled in minutes_source 'props-position').
- OUT (#7, fp.nba_status; numbers PROVISIONAL, see fp.model.nba_minutes): a player whose status is in the setting
  out_statuses (OUT and DOUBT since 2026-12-11; OUT only for older runs) on a playing
  team is dropped from the prop players and the fill pool, gets 0 minutes (minutes_source 'out', mean 0, no stats).
  His minutes reach his teammates through the position mix: his group's need grows and the fill players there
  take it. Prop players' minutes do not change. team_minutes.out_minutes = the OUT players' team-recent minutes. An OUT player with no props, no team-recent minutes and no RotoWire starter slot
  (long-term injured) gets no row. A RotoWire starter with no single-stat prop who is not in his team's pool (just
  traded) joins it with his this-season recent minutes from any team. status, status_source, starter and
  props_pulled_at are stored on every row; pulled props change nothing in the numbers.
- SIMULATION (#8, fp.model.nba_simulate; PROVISIONAL): every non-OUT row is simulated minutes first, then stats
  given minutes. With the setting sit_chance, an injury-tagged player's Floor/Median/Ceiling/sd include his chance
  of sitting (the setting's chance to play by status); his mean stays "if he plays". fp_projections.mean = exact linear DK points + the simulated double/triple-double bonus (stored
  in bonus); sd, p10 (Floor), p50 (Median), p90 (Ceiling) come from the simulated DK points; single-stat sd from
  the draws. market_share stays the linear market fraction. OUT rows are all 0.
- RANGES (ADR 0029, setting ranges; fp.model.nba_ranges): how far each player's minutes and stats spread is fitted per
  player. The price solver and the simulation share it: a propped stat's mean is solved again from the same line and
  fair price under his range (minutes for that = the implied minutes of the first solve), then everything below runs
  on those means. Runs whose settings lack it keep the old fixed ranges.
- WHOLE BOX SCORES (ADR 0043, setting box_sim; fp.model.nba_box_sim): both teams of a game are simulated together, so
  minutes, points, assists, rebounds, steals and blocks add up in every simulated game. The averages above do not
  change. Runs whose settings lack it simulate each player by himself.
- FREEZE (ADR 0005): a game that has started (status in_progress/final/suspended, or tip_utc <= now; never when
  postponed/canceled) is not re-projected: its fp/stat/team_minutes rows are copied from the latest run of the
  game day created before its tip (frozen_run_id = that run, kept through later copies). Started with no pre-tip
  run (or no tip time) = projected live. Run notes list both.
"""
from __future__ import annotations

import copy
import datetime as dt
import functools
import json
import sqlite3
from types import MappingProxyType
from typing import Dict, Iterable, List, Mapping, NamedTuple, Optional

import numpy as np

from fp import nba_db, nba_markets, nba_status
from fp.model import (nba_bench, nba_box_sim, nba_early_minutes, nba_fill, nba_minutes, nba_play_chance, nba_props,
                      nba_ranges, nba_rates, nba_simulate, nba_team, reuse)


def _team_days(con: sqlite3.Connection, team: str, game_day: str, n: int) -> List[str]:
    """Game days of the team's last n final games this season (the game day's season, counted season types)
    before the day, newest first."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    rows = con.execute(
        "SELECT game_day FROM games WHERE (home_team=? OR away_team=?) AND status='final' AND game_day<? "
        "AND season=? AND season_type IN (" + types + ") ORDER BY game_day DESC, game_id DESC LIMIT ?",
        (team, team, game_day, nba_db.season_of(game_day), n)).fetchall()
    return [r[0] for r in rows]


TEAM_GAMES = 10   # PROVISIONAL: team games behind fill players' team-recent minutes and the position mix
MIN_GAMES = 5     # PROVISIONAL: team-recent minutes divide by at least this many games (fewer if the team has
                  # fewer), so a player seen once in garbage time does not look like a rotation player


def _team_box(con: sqlite3.Connection, team: str, days: List[str]):
    """Box rows (player_id, espn_position, minutes) with minutes on the given game days, this team's rows only."""
    if not days:
        return []
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    marks = ",".join("?" * len(days))
    return con.execute(
        "SELECT b.player_id, b.espn_position, b.minutes FROM box_scores b JOIN games g ON g.game_id=b.game_id "
        "WHERE g.game_day IN (" + marks + ") AND g.season_type IN (" + types + ") AND b.team=? AND b.played=1 "
        "AND b.minutes>0", list(days) + [team]).fetchall()


def _season_games(con: sqlite3.Connection, game_day: str) -> Dict[str, tuple]:
    """{player_id: ((team, minutes), ...)} of the games played in the game day's season before the day, newest first."""
    types = ",".join(str(int(t)) for t in nba_db.COUNTED_SEASON_TYPES)
    out: Dict[str, list] = {}
    for pid, team, minutes in con.execute(
            "SELECT b.player_id, b.team, b.minutes FROM games g JOIN box_scores b ON b.game_id = g.game_id "
            "WHERE g.game_day < ? AND g.season = ? AND g.season_type IN (" + types + ") AND b.played = 1 "
            "AND b.minutes > 0 AND b.player_id IS NOT NULL ORDER BY g.game_day DESC, g.game_id DESC",
            (game_day, nba_db.season_of(game_day))):
        out.setdefault(pid, []).append((team, minutes))
    return {pid: tuple(g) for pid, g in out.items()}


def _recent_of(games: Mapping[str, tuple], n: int, ids: Iterable[str]) -> Dict[str, Optional[float]]:
    """Mean minutes over each player's last n games of _season_games (None = none this season)."""
    out: Dict[str, Optional[float]] = {}
    for pid in ids:
        mins = [m for _team, m in games.get(pid, ())[:int(n)]]
        out[pid] = sum(mins) / len(mins) if mins else None
    return out


def _season_recent(con: sqlite3.Connection, game_day: str, n: int, ids: List[str]) -> Dict[str, Optional[float]]:
    """Mean minutes over each player's last n played games of the game day's season (None = none this season)."""
    return _recent_of(_season_games(con, game_day), n, ids)


class _History(NamedTuple):
    """What a run needs from past games only; the same objects serve later runs, so nothing may change them."""
    rates: nba_rates.RateTables
    ranges: Optional[nba_ranges.PlayerRanges]
    season: tuple                       # nba_fill.season_before
    games: Mapping[str, tuple]          # _season_games
    early: Optional[nba_early_minutes.Past]     # None: the setting early_minutes is off


def _history_checks(game_day: str) -> List[reuse.Check]:
    """Every stored value _history reads. A column, table or row range it starts to read must be added
    here."""
    text, whole = reuse.text, reuse.whole
    box = ([text(x) for x in ("game_id", "espn_player_id", "player_id", "team", "espn_position")] +
           [whole(x) for x in ("starter", "played", "ftm", "fga", "fta", "pf", "plus_minus") + nba_db.STATS] +
           [reuse.real("minutes")])
    games = ([text(x) for x in ("game_id", "game_day", "status", "home_team", "away_team")] +
             [whole(x) for x in ("season", "season_type", "home_score", "away_score")])
    return [
        # a game id starts with its day, so the first test finds the past games without a join; the second one adds a
        # past game with an odd id
        ("SELECT " + ", ".join(box) + " FROM box_scores WHERE game_id < ? OR game_id IN "
         "(SELECT game_id FROM games WHERE game_day < ? AND game_id >= ?)", (game_day,) * 3),
        ("SELECT " + ", ".join(games) + " FROM games WHERE game_day < ?", (game_day,)),
        ("SELECT " + text("player_id") + ", " + text("position") + " FROM players", ())]


def _history(con: sqlite3.Connection, game_day: str, settings: dict) -> _History:
    """The run's player history, reused from the last run of the day when none of it changed (fp.model.reuse)."""
    used = {k: copy.deepcopy(settings.get(k)) for k in ("season_weights", "rate_params")}
    with_ranges = dict(used, ranges=copy.deepcopy(settings.get("ranges")))
    with reuse.NBA.open(con, game_day, _history_checks(game_day)) as saved:
        return _History(
            saved.get("rates", used, lambda: nba_rates.RateTables(con, game_day, used)),
            saved.get("ranges", with_ranges, lambda: nba_ranges.PlayerRanges(con, game_day, with_ranges))
            if with_ranges["ranges"] else None,
            saved.get("season", None, lambda: tuple(nba_fill.season_before(con, game_day)))
            if settings.get("fill_fit") else (),
            saved.get("games", None, lambda: MappingProxyType(_season_games(con, game_day))),
            saved.get("early", None, lambda: nba_early_minutes.Past(con, game_day))
            if settings.get("fill_fit") and settings.get("early_minutes") else None)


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
    settings: None = the stored NBA settings. options: {"implied_weights": {stat: weight}} replaces the
    settings' implied_weights (none there: nba_minutes.BASE_WEIGHT, runs before ADR 0018); {"keep_draws": f}: f(player_id, minutes, {stat: draws}) gets every
    simulated player's draws (nba_simulate.simulate_player). cons: a precomputed nba_props.consensus, made with the
    settings' own one_sided_hold (re-runs reuse it). freeze False: no frozen
    copies, every game is computed fresh. snapshot {player_id: {team, status, status_source, starter}} replaces
    the day's status lookup and (for those players) the team: a re-run of an earlier run's inputs."""
    now = _aware(now)
    options = options or {}
    if freeze:
        frozen, live_started = _freeze_sources(con, game_day, now)
    else:
        frozen, live_started = {}, []
    if settings is None:
        settings = nba_db.get_settings(con)
    if cons is None:
        cons = nba_props.consensus(con, game_day, nba_props.one_sided_hold(settings))
    single: Dict[str, dict] = {}   # player_id -> {stat: consensus}
    combos: Dict[str, dict] = {}   # player_id -> {combo: consensus}
    for (pid, market), c in cons.items():
        if market in nba_db.STATS:
            single.setdefault(pid, {})[market] = c
        else:
            combos.setdefault(pid, {})[market] = c

    games = con.execute("SELECT game_id, home_team, away_team, season_type FROM games WHERE game_day=?",
                        (game_day,)).fetchall()
    team_game = {}
    for g in games:
        team_game[g["home_team"]] = (g["game_id"], g["away_team"])
        team_game[g["away_team"]] = (g["game_id"], g["home_team"])
    if not team_game:
        return None

    info = {}
    for r in con.execute("SELECT player_id, full_name, position, team FROM players"):
        r = dict(r)
        if snapshot is not None:
            # a re-run knows the source run's players only: anyone else may have changed teams since (a traded player
            # would show up on both), and everyone the source run projected has a row in it
            if r["player_id"] not in snapshot:
                continue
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
    history = _history(con, game_day, settings)
    # Keys added 2026-12-11; a stored run's settings without them (older runs) keep the old behavior.
    out_statuses = settings.get("out_statuses", [nba_status.OUT])
    traded_factor = settings.get("traded_factor")
    play_chances = nba_simulate.play_chances(settings.get("sit_chance"))
    implied_w = options.get("implied_weights") or settings.get("implied_weights")   # None: BASE_WEIGHT (old runs)
    out_set = {pid for pid in info if nba_status.is_out(st.get(pid), out_statuses)}
    prop_ids = sorted(p for p in single if p in info and p not in out_set)

    # Team-recent minutes of everyone on a playing team (prop, fill and OUT players alike), per playing team.
    team_recent: Dict[str, Dict[str, float]] = {}   # team -> {player_id: R_team}
    by_team: Dict[str, List[str]] = {}
    for pid, r in info.items():
        by_team.setdefault(r["team"], []).append(pid)
    positions = {r[0]: r[1] for r in con.execute("SELECT player_id, position FROM players")}
    mix: Dict[str, Dict[str, float]] = {}   # team -> {group: share of minutes}
    for team in team_game:
        days = _team_days(con, team, game_day, TEAM_GAMES)
        cands = by_team.get(team, [])
        pool = {}
        if days:
            sums: Dict[str, List[float]] = {}
            groups = {g: 0.0 for g in nba_minutes.GROUPS}
            for b in _team_box(con, team, days):
                pos = positions.get(b[0]) if b[0] is not None else None
                for g, f in nba_minutes.position_groups(pos or b[1]).items():
                    groups[g] += f * b[2]
                if b[0] is not None:
                    acc = sums.setdefault(b[0], [0.0, 0])
                    acc[0] += b[2]
                    acc[1] += 1
            for pid in cands:
                if pid in sums:
                    pool[pid] = sums[pid][0] / max(sums[pid][1], min(MIN_GAMES, len(days)))
            mix[team] = nba_minutes.mix_of(groups)
        else:
            for pid, (m, _n) in nba_rates.recent_minutes(con, game_day, settings["recent_games"], cands).items():
                if m:
                    pool[pid] = m
            mix[team] = nba_minutes.mix_of(nba_minutes.group_minutes(pool, positions))
        team_recent[team] = pool

    # RotoWire starters (not OUT) with no single-stat prop and no team-recent minutes (just traded): this season's
    # recent minutes from any team put them in the pool.
    joiners = [pid for pid, r in info.items() if pid not in out_set and pid not in single
               and st.get(pid, {}).get("starter") is not None and pid not in team_recent[r["team"]]]
    for pid, m in _recent_of(history.games, settings["recent_games"], joiners).items():
        if m:
            team_recent[info[pid]["team"]][pid] = m
    # Just-traded non-starters without props (setting traded_factor): his last game this season was for another
    # team, and he has no minutes for this one yet -> his recent minutes there x traded_factor. A re-run uses only
    # the snapshot's players (a later trade must not add anyone the source run did not project).
    if traded_factor:
        cands = [pid for pid, r in info.items() if pid not in out_set and pid not in single
                 and pid not in team_recent[r["team"]] and (snapshot is None or pid in snapshot)]
        moved = [pid for pid in cands if pid in history.games and history.games[pid][0][0] != info[pid]["team"]]
        for pid, m in _recent_of(history.games, settings["recent_games"], moved).items():
            if m:
                team_recent[info[pid]["team"]][pid] = m * float(traded_factor)

    fill_recent: Dict[str, Dict[str, float]] = {}   # team -> fill pool {player_id: R_team}
    out_recent: Dict[str, Dict[str, float]] = {}    # team -> {OUT player_id: R_team}
    for team in team_game:
        fill_recent[team] = {p: m for p, m in team_recent[team].items() if p not in single and p not in out_set}
        out_recent[team] = {p: team_recent[team].get(p, 0.0) for p in by_team.get(team, []) if p in out_set}
    # ADR 0023: fill_recent becomes each fill player's baseline; raw_recent keeps team-recent minutes for display.
    raw_recent = {team: dict(pool) for team, pool in fill_recent.items()}
    starter_floor = settings.get("starter_minutes")
    flag_factor = settings.get("fill_flag_factor")
    cap_factor = None if flag_factor else nba_minutes.FILL_CAP_FACTOR
    fill_starters = set()
    minutes_flags: Dict[str, List[str]] = {}   # player -> flags shown on his row (fp_projections.minutes_flag)
    if starter_floor:
        for pid, r in info.items():
            if (r["team"] in fill_recent and pid not in single and pid not in out_set
                    and st.get(pid, {}).get("starter") is not None):
                fill_starters.add(pid)
                pool = fill_recent[r["team"]]
                if pool.get(pid, 0.0) < float(starter_floor):
                    rec = raw_recent[r["team"]].get(pid)
                    minutes_flags.setdefault(pid, []).append(
                        "Spot starter: %s team-recent min, fill baseline raised to %g" % (
                            "no" if not rec else "%.1f" % rec, float(starter_floor)))
                pool[pid] = max(pool.get(pid, 0.0), float(starter_floor))
    # ADR 0031 (setting fill_fit): fitted baselines from this season's box scores replace the ones above. The pool is
    # everyone available without props who has played for the team this season, starts today or just came over. A team
    # without a final game this season keeps the baselines above. fill_weight = what the fill splits by.
    fill_fit = settings.get("fill_fit")
    fill_weight, group_weight = fill_recent, {team: 1.0 for team in team_game}
    split = settings.get("play_chance") if fill_fit else None   # ADR 0032: chance to play x minutes if he plays
    split_args: Dict[str, tuple] = {}    # team -> what nba_play_chance.team_split needs of the fitted fill
    chance: Dict[str, float] = {}        # fill player -> chance to play
    if fill_fit:
        fill_weight = dict(fill_recent)
        for team in team_game:
            avail = {p for p in by_team.get(team, []) if p not in out_set}
            starters = {p for p in avail if st.get(p, {}).get("starter") is not None}
            known = nba_fill.played_for(history.season, team) | starters | set(fill_recent[team])
            pool = {p for p in avail if p not in single and p in known}
            base, team_mix, new = nba_fill.team_baselines(history.season, team, pool, avail, starters or None, fill_fit,
                                                           positions)
            if not base:
                continue
            fill_recent[team], mix[team], group_weight[team] = base, team_mix, fill_fit["group_weight"]
            fill_weight[team] = {p: b ** fill_fit["power"] for p, b in base.items()}
            split_args[team] = (avail, starters or None)
            for p in pool:
                minutes_flags.pop(p, None)
            for p in new:
                minutes_flags[p] = ["Spot starter: no earlier start for this team, fill baseline %.1f leans on the "
                                    "average starter without props" % base[p]]
            fill_starters = (fill_starters - pool) | (pool & starters)
    # OUT players that would have been projected get a zero row.
    out_rows = sorted(p for p in out_set if p in single or team_recent[info[p]["team"]].get(p, 0.0) > 0
                      or st[p].get("starter") is not None)

    early = settings.get("early_minutes") if history.early is not None else None   # ADR 0045: minutes before props
    home = {g["home_team"] for g in games}
    playoffs = {t for g in games if g["season_type"] not in (None, 2) for t in (g["home_team"], g["away_team"])}

    fill_ids = sorted(p for pool in fill_recent.values() for p in pool)
    ids = sorted(set(prop_ids) | set(fill_ids))
    if not ids and not frozen:
        return None

    rates = history.rates.rates(ids)
    recent = _recent_of(history.games, settings["recent_games"], prop_ids)
    player_ranges = history.ranges
    if player_ranges is not None:
        first = {pid: nba_minutes.projected_minutes(nba_minutes.implied_minutes(
            {s: c["mean"] for s, c in single[pid].items()}, (rates.get(pid) or {}).get("rates"), recent.get(pid),
            implied_w)[0], recent.get(pid)) for pid in prop_ids}
        single = dict(single, **player_ranges.resolve({pid: single[pid] for pid in prop_ids}, first))
    implied_pts = {}
    for gid, d in nba_team.day_implied(con, game_day).items():
        g = next(x for x in games if x["game_id"] == gid)
        implied_pts[g["home_team"]] = d.get("home_implied")
        implied_pts[g["away_team"]] = d.get("away_implied")

    # Per player: minutes, stat means, sources. Prop players first (implied minutes, never rescaled).
    proj: Dict[str, dict] = {}
    for pid in prop_ids:
        rate = (rates.get(pid) or {}).get("rates")
        rsrc = (rates.get(pid) or {}).get("rate_source")
        hist = (rates.get(pid) or {}).get("history_minutes") or 0.0
        r_recent = recent.get(pid)
        means = {s: c["mean"] for s, c in single[pid].items()}
        implied, weight = nba_minutes.implied_minutes(means, rate, r_recent, implied_w)
        minutes = nba_minutes.projected_minutes(implied, r_recent)
        if implied is None:
            source = "recent" if minutes is not None else None
        else:
            if rsrc != "history":
                source = "props-position"
            else:
                source = "props-thin" if hist < nba_minutes.THIN_HISTORY else "props"
        combo_means = {c: v["mean"] for c, v in combos.get(pid, {}).items()}
        proj[pid] = {"minutes": minutes, "implied": implied, "recent": r_recent, "source": source,
                     "combo_min": nba_minutes.combo_minutes(combo_means, rate), "rate": rate, "prop": True}

    team_info = {}
    for team in team_game:
        team_props = {p: (proj[p]["minutes"] or 0.0) for p in prop_ids if info[p]["team"] == team}
        prop_min = sum(team_props.values())
        prop_groups = nba_minutes.group_minutes(team_props, positions)

        def place():
            return nba_minutes.team_fill(fill_weight[team], positions, prop_min, prop_groups, mix[team],
                                         cap_factor=cap_factor, group_weight=group_weight[team])
        mins, _moved, flag = place()
        if split and team in split_args and sum(mins.values()) > 0:
            avail, starters = split_args[team]
            p_play, fill_weight[team], mix[team] = nba_play_chance.team_split(
                history.season, team, mins, avail, starters, split, fill_fit["injured"], positions)
            group_weight[team] = split["minutes"]["group_weight"]
            chance.update(p_play)
            mins, _moved, flag = place()
        if early and team in split_args and len(team_props) < early["under_props"] and sum(mins.values()) > 0:
            confirmed = any((st.get(p) or {}).get("starter") == "confirmed" for p in split_args[team][0])
            model = history.early.minutes(
                nba_early_minutes.load(early["model"], confirmed), team, team_game[team][1], team in home, team in playoffs,
                set(mins) | set(team_props), [p for p in out_rows if info[p]["team"] == team], split_args[team][1],
                positions)
            fill_weight[team] = nba_early_minutes.share_out(model, mins, nba_minutes.TEAM_MINUTES - prop_min)
            group_weight[team] = 0.0        # the weights are the minutes: nothing goes through the position groups
            model = {p: m for p, m in model.items() if p in mins}       # not the ones with props
            fill_recent[team].update(model)     # his baseline for the 1.5x flag: what the model gives him by himself
            for p in model:
                minutes_flags.pop(p, None)      # "Spot starter" explains the fill's baseline, not used for him
            mins, _moved, flag = place()
        rsum = sum(raw_recent[team].values())
        scale = sum(mins.values()) / rsum if rsum > 0 else None
        team_info[team] = {"prop_min": prop_min, "scale": scale, "flag": flag, "fill": mins}
        for pid, m in mins.items():
            rate = (rates.get(pid) or {}).get("rates")
            combo_means = {c: v["mean"] for c, v in combos.get(pid, {}).items()}
            proj[pid] = {"minutes": m, "implied": None, "recent": raw_recent[team].get(pid), "source": "fill",
                         "combo_min": nba_minutes.combo_minutes(combo_means, rate), "rate": rate, "prop": False}

    # Points fit (ADR 0019, setting points_fit): fill minutes move so the team's points equal its team total; prop
    # players' minutes move the other way inside their position group; their market stats stay. Runs whose stored
    # settings have no points_fit (before 2026-12-12) keep the old points scaling below.
    # ADR 0044 (setting props_locked) replaces the fit: no minutes move toward the team total, the rates below do.
    points_fit = bool(settings.get("points_fit"))
    locked = points_fit and bool(settings.get("props_locked"))
    bench_split = settings.get("bench_split")
    for team in (team_game if locked else []):
        if sum(info[p]["team"] == team for p in prop_ids) < bench_split["min_props"]:
            continue
        ti = team_info[team]
        ti["fill"] = nba_bench.split(ti["fill"], chance, _recent_of(history.games, bench_split["games"], ti["fill"]),
                                     {p for p in ti["fill"] if st.get(p, {}).get("starter") is not None}, bench_split)
        for p, m in ti["fill"].items():
            proj[p]["minutes"] = m
    if points_fit and not locked:
        warn = settings.get("minutes_warning", nba_minutes.DEFAULT_MINUTES_WARNING)
        for team in team_game:
            ti = team_info[team]
            ti["implied"] = implied_pts.get(team)
            ti["points_scale"] = None
            if ti["implied"] is None:
                continue
            prop, still = {}, 0.0   # still: pts props of prop players without minutes (count, never move)
            for p in prop_ids:
                if info[p]["team"] != team:
                    continue
                c = single[p].get("pts")
                if proj[p]["minutes"] is None:
                    still += c["mean"] if c else 0.0
                    continue
                prop[p] = {"minutes": proj[p]["minutes"], "pts": c["mean"] if c else None,
                           "pts_rate": (proj[p]["rate"] or {}).get("pts")}
            fit = nba_minutes.fit_points(
                ti["implied"], fill_weight[team], positions, mix[team], prop,
                {p: (proj[p]["rate"] or {}).get("pts") for p in ti["fill"]}, warn=warn,
                names={p: info[p]["full_name"] for p in list(prop) + list(ti["fill"])}, fixed_points=still,
                cap_factor=cap_factor, group_weight=group_weight[team])
            for p, m in list(fit["prop"].items()) + list(fit["fill"].items()):
                proj[p]["minutes"] = m
            ti["fill"] = fit["fill"]
            ti["prop_min"] = sum((proj[p]["minutes"] or 0.0) for p in prop_ids if info[p]["team"] == team)
            rsum = sum(raw_recent[team].values())
            ti["scale"] = sum(fit["fill"].values()) / rsum if rsum > 0 else None
            # team_minutes.points_scale under the fit = fitted fill minutes / the fill before the fit
            ti["points_scale"] = fit["fill_total"] / fit["baseline_fill"] if fit["baseline_fill"] > 0 else None
            if fit["flags"]:
                ti["flag"] = "; ".join(([ti["flag"]] if ti["flag"] else []) + fit["flags"])

    # ADR 0023: flag fill players past fill_flag_factor x their baseline (after the fit, when there is one), on
    # the player's own row, not the team's.
    for team in team_game:
        for pid, text in nba_minutes.over_baseline_flags(team_info[team]["fill"], fill_recent[team], flag_factor,
                                                         fill_starters).items():
            minutes_flags.setdefault(pid, []).append(text)

    # Stats; then the fill players' pts and fg3m: to the team's implied points (ADR 0044), or toward them (old runs).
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
    for team in (team_game if locked or not points_fit else []):
        ti = team_info[team]
        prop_pts = sum(means_of[p].get("pts", 0.0) for p in prop_ids if info[p]["team"] == team)
        fill_pts = sum(means_of[p].get("pts", 0.0) for p in ti["fill"])
        if locked:
            k, pflag = nba_bench.rate_factor(implied_pts.get(team), prop_pts + fill_pts, fill_pts,
                                             bench_split["rate_range"])
        else:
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
    quantiles = {}   # player_id -> DK points if he plays (fp.model.simulate.quantile_grid), for Cash %
    def status_cols(pid):
        s_ = st.get(pid) or {}
        return (s_.get("status"), s_.get("source"), s_.get("starter"), pulled.get(pid),
                "; ".join(minutes_flags[pid]) if pid in minutes_flags and pid not in out_set else None)

    for pid in out_rows:
        p = info[pid]
        gid, opp = team_game[p["team"]]
        fp_rows.append((pid, "dk", p["full_name"], p["position"], p["team"], opp, gid, 0.0, None, None, None, "out",
                        0.0, None, 0.0, 0.0, 0.0, 0.0, 0.0) + status_cols(pid) + (None, None))
    splits = {}
    for pid in sorted(proj):
        if pid in chance and proj[pid]["minutes"] > 0:
            p_play, if_plays = (float(x) for x in nba_play_chance.if_he_plays(proj[pid]["minutes"], chance[pid]))
            splits[pid] = {"chance": p_play, "minutes": if_plays,
                           "variance": float(nba_play_chance.spread_variance(split["spread"], if_plays))}
    boxes, box_inputs = {}, {}
    if settings.get("box_sim"):      # both teams together, as one box score (ADR 0043)
        boxes, box_inputs = _simulate_games(game_day, games, proj, info, means_of, splits, player_ranges,
                                            settings["box_sim"])
    for pid in sorted(proj):
        d, p = proj[pid], info[pid]
        means = means_of[pid]
        play = play_chances.get((st.get(pid) or {}).get("status"), 1.0)
        sim_split = splits.get(pid)
        p_play, if_plays = (sim_split["chance"], sim_split["minutes"]) if sim_split else (None, None)
        keep = options.get("keep_draws")
        keep = None if keep is None else functools.partial(keep, pid)
        if pid in boxes:
            line = dict(boxes[pid])
            m = line.pop("minutes")
            sim = nba_simulate.describe(means, m, line, np.random.default_rng(nba_simulate.seed_for(game_day, pid)), play,
                                        None if sim_split is None else m > 0, p_play, keep)
        else:
            sim = nba_simulate.simulate_player(means, d["minutes"], nba_simulate.seed_for(game_day, pid),
                                               play_chance=play,
                                               ranges=None if player_ranges is None else
                                               player_ranges.for_player(pid, d["minutes"], d["prop"]), split=sim_split,
                                               keep_draws=keep)
        quantiles[pid] = sim["q"]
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
                        sim["p90"]) + status_cols(pid) + (p_play, if_plays))

    team_rows = []
    flagged = 0
    for team in sorted(team_game):
        ti = team_info[team]
        fill_sum = sum(ti["fill"].values())
        flagged += 1 if ti["flag"] else 0
        team_rows.append((team_game[team][0], team, nba_minutes.TEAM_MINUTES, ti["prop_min"] + fill_sum,
                          ti["prop_min"], ti["scale"], ti["points_scale"], ti["implied"], ti["flag"],
                          sum(out_recent[team].values()), int(locked)))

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
            "settings": settings, "quantiles": [(r[0], quantiles[r[0]]) for r in fp_rows if r[0] in quantiles],
            "box_inputs": [(g, b) for g, b in sorted(box_inputs.items()) if g not in frozen]}


def _simulate_games(game_day: str, games, proj, info, means_of, splits, player_ranges, params) -> tuple:
    """({player_id: his draws}, {game_id: what they were drawn from, packed}): every game of the day as whole box scores."""
    boxes, packed = {}, {}
    for g in games:
        teams = []
        for team in (g["home_team"], g["away_team"]):
            rows = []
            for pid in sorted(p for p in proj if info[p]["team"] == team):
                d = proj[pid]
                sd, shots = nba_simulate.MINUTES_SD, None
                if player_ranges is not None:
                    sd = player_ranges.minutes_sd(pid, d["minutes"], d["prop"])
                    shots = player_ranges.shots(pid)
                row = {"player_id": pid, "means": means_of[pid], "position": info[pid]["position"],
                       "minutes": d["minutes"], "minutes_sd": sd}
                if shots:
                    row["three_share"], row["free_share"] = (float(x) for x in shots["mix"])
                if pid in splits:
                    row["split"] = splits[pid]
                rows.append(row)
            teams.append(rows)
        seed = nba_simulate.seed_for(game_day, g["game_id"])
        res = nba_box_sim.simulate_game(teams, nba_simulate.N_SIMS, seed, params)
        packed[g["game_id"]] = nba_box_sim.pack(teams, seed, params)
        for rows, lines in zip(teams, res["players"]):
            boxes.update((r["player_id"], x) for r, x in zip(rows, lines))
    return boxes, packed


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
            "p50, p90, status, status_source, starter, props_pulled_at, minutes_flag, play_chance, minutes_if_plays) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [(run_id,) + r for r in fp_rows])
        con.executemany(
            "INSERT INTO team_minutes (run_id, game_id, team, target_minutes, minutes_sum, market_minutes, "
            "fill_scale, points_scale, implied_points, flag, out_minutes, props_locked) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(run_id,) + r for r in team_rows])
        con.executemany("INSERT INTO dk_quantiles (run_id, player_id, q) VALUES (?,?,?)",
                        [(run_id,) + r for r in res["quantiles"]])
        con.executemany("INSERT INTO box_sim_inputs (run_id, game_id, inputs) VALUES (?,?,?)",
                        [(run_id,) + r for r in res["box_inputs"]])
        for gid, src in frozen.items():
            con.execute(
                "INSERT INTO fp_projections (run_id, player_id, scoring, name, position, team, opp, game_id, minutes, "
                "implied_minutes, recent_minutes, combo_minutes, minutes_source, status, status_source, starter, "
                "props_pulled_at, mean, sd, p10, p50, p90, market_share, frozen_run_id, bonus, minutes_flag, play_chance, "
                "minutes_if_plays) "
                "SELECT ?, player_id, scoring, name, position, team, opp, game_id, minutes, implied_minutes, "
                "recent_minutes, combo_minutes, minutes_source, status, status_source, starter, props_pulled_at, "
                "mean, sd, p10, p50, p90, market_share, COALESCE(frozen_run_id, run_id), bonus, minutes_flag, "
                "play_chance, minutes_if_plays "
                "FROM fp_projections WHERE run_id=? AND game_id=?", (run_id, src, gid))
            con.execute(
                "INSERT INTO stat_projections (run_id, player_id, stat, mean, sd, source, n_books) "
                "SELECT ?, player_id, stat, mean, sd, source, n_books FROM stat_projections WHERE run_id=? AND "
                "player_id IN (SELECT player_id FROM fp_projections WHERE run_id=? AND game_id=?)",
                (run_id, src, src, gid))
            con.execute(
                "INSERT INTO team_minutes (run_id, game_id, team, target_minutes, minutes_sum, market_minutes, "
                "fill_scale, points_scale, implied_points, flag, out_minutes, props_locked) "
                "SELECT ?, game_id, team, target_minutes, minutes_sum, market_minutes, fill_scale, points_scale, "
                "implied_points, flag, out_minutes, props_locked FROM team_minutes WHERE run_id=? AND game_id=?",
                (run_id, src, gid))
    return run_id
