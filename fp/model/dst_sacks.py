"""DST sacks from the defenders' sack props (ADR 0022).

Books list sack props for only 2-5 defenders a team (the main pass rushers), so the team number is built up:

  team sacks = c * sum(listed defenders' prop means) + model sacks * (1 - share)

* prop mean: the usual consensus (fp.model.props): de-vigged, book-weighted, Poisson line -> mean. Yes-only
  "to record a sack" bets (RotoWire line 0.25) are stored as a 0.5 line with a one-way hold.
* share: the listed defenders' part of their team's sacks. Each defender's sacks per game over his last
  N_GAMES appearances (any team), shrunk toward the slate's average listed-defender rate by PRIOR_GAMES
  games, divided by the team's sacks per game over its last N_GAMES games; capped at MAX_SHARE.
* c: one factor per slate = sum(model * share) / sum(props) over the teams with props. Prop means run high
  (half sacks can cash an over 0.5; the yes-only hold is assumed), so the level is anchored to the fitted
  model and the market decides which teams get more or fewer. Fewer than MIN_TEAMS teams with props:
  no market sacks this run (c would be too noisy).
* model sacks keeps the rest: defenders with no line, and every team without sack props.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from fp.teams import norm_team

MARKET = "def_sacks"
N_GAMES = 17
PRIOR_GAMES = 4.0
MAX_SHARE = 0.85
MIN_TEAMS = 6


def defender_props(con: sqlite3.Connection, season: int, week: int, by_player: dict) -> Dict[str, Dict[str, tuple]]:
    """team -> {player_id: (prop mean, n_books)} for defenders with a def_sacks consensus."""
    out: Dict[str, Dict[str, tuple]] = defaultdict(dict)
    rows = con.execute("SELECT DISTINCT player_id, team FROM props WHERE season=? AND week=? AND market=? "
                       "AND player_id IS NOT NULL", (season, week, MARKET)).fetchall()
    for r in rows:
        v = (by_player.get(r["player_id"]) or {}).get(MARKET)
        t = norm_team(r["team"] or "")
        if v and t:
            out[t][r["player_id"]] = v
    return dict(out)


def _team_rate(con: sqlite3.Connection, season: int, week: int, team: str) -> Optional[float]:
    rows = con.execute("""SELECT sacks FROM team_week_stats WHERE team=? AND ((season=? AND week<?) OR season=?)
                          ORDER BY season DESC, week DESC LIMIT ?""", (team, season, week, season - 1, N_GAMES)).fetchall()
    v = [r["sacks"] for r in rows if r["sacks"] is not None]
    return sum(v) / len(v) if v else None


def _player_games(con: sqlite3.Connection, season: int, week: int, pid: str) -> Tuple[float, int]:
    """(sacks, games) over his last N_GAMES appearances in player_week_stats."""
    rows = con.execute("""SELECT def_sacks FROM player_week_stats WHERE player_id=? AND ((season=? AND week<?) OR season=?)
                          ORDER BY season DESC, week DESC LIMIT ?""", (pid, season, week, season - 1, N_GAMES)).fetchall()
    return float(sum(r["def_sacks"] or 0.0 for r in rows)), len(rows)


def shares(con: sqlite3.Connection, season: int, week: int, props: Dict[str, Dict[str, tuple]]) -> Dict[str, float]:
    """team -> listed defenders' share of the team's sacks."""
    games = {pid: _player_games(con, season, week, pid) for t in props for pid in props[t]}
    tot_s, tot_g = sum(s for s, _ in games.values()), sum(g for _, g in games.values())
    prior = tot_s / tot_g if tot_g else 0.0
    out = {}
    for t, players in props.items():
        rate = _team_rate(con, season, week, t)
        if not rate:
            continue
        own = sum((games[p][0] + PRIOR_GAMES * prior) / (games[p][1] + PRIOR_GAMES) for p in players)
        out[t] = min(own / rate, MAX_SHARE)
    return out


def combine(model: Dict[str, float], props: Dict[str, Dict[str, tuple]], share: Dict[str, float]
            ) -> Tuple[Dict[str, dict], Optional[float]]:
    """-> ({team: {'mean', 'market', 'share', 'n_books'}}, c). Empty when fewer than MIN_TEAMS teams qualify."""
    teams = [t for t in props if t in model and t in share and props[t]]
    if len(teams) < MIN_TEAMS:
        return {}, None
    psum = {t: sum(m for m, _ in props[t].values()) for t in teams}
    denom = sum(psum.values())
    if denom <= 0:
        return {}, None
    c = sum(model[t] * share[t] for t in teams) / denom
    out = {}
    for t in teams:
        mkt = c * psum[t]
        out[t] = {"mean": mkt + model[t] * (1.0 - share[t]), "market": mkt, "share": share[t],
                  "n_books": max(n for _, n in props[t].values())}
    return out, c


def sack_market(con: sqlite3.Connection, season: int, week: int, by_player: dict, model: Dict[str, float],
                notes: Optional[List[str]] = None) -> Dict[str, dict]:
    """team -> combined sacks for every DST being projected (`model`: team -> fitted model sack mean)."""
    props = {t: v for t, v in defender_props(con, season, week, by_player).items() if t in model}
    if not props:
        return {}
    out, c = combine(model, props, shares(con, season, week, props))
    if notes is not None:
        if out:
            notes.append(f"DST sacks from defender props: {len(out)} teams, c={c:.3f}")
        else:
            notes.append(f"DST sacks: defender props for only {len(props)} teams (< {MIN_TEAMS}), model only")
    return out
