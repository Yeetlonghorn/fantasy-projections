"""IDP tackle projections (positions LB, DB): stat 'tackles' (solo + assisted) + std/half/ppr points.

Market first: props.py de-vigs `tackles` (negative binomial r=15). Without a combined market but with
tackles_solo and/or tackle_assists markets: solo + assists; with only one side, the other is filled from
the player's solo share of his recent tackles (shrunk to league 0.65 with 30 pseudo-tackles).

Model fallback:
  team defensive tackles = opponent expected plays (team.py ctx[opp]['plays']) * team tackles per
      opponent play. Tackles per opponent play: league rate from team_week_stats history (def_tackles,
      opponent plays; default 1.0 when there is no history), team rate shrunk toward it with 250
      pseudo-plays (~4 games). More opponent plays -> proportionally more tackles.
  player share = his tackles / team tackles over his last <= 6 games (weights 0.85^i, current week
      excluded; team tackles = team_week_stats.def_tackles, else the sum of player tackles that week),
      shrunk toward a position share (LB 0.08, DB 0.055) with 1 pseudo-game.
  Out / IR / Doubtful -> 0 (Out left over from last week -> 1, fp.injuries); Questionable -> x0.85 (same as offense, market means too). 70% of the
      volume an injured player loses goes to his active same-position teammates without props, in
      proportion to their shares (the rest to DL / replacements).
  Cap: LB+DB together take at most a cap share of team tackles (history LB+DB share + 0.05, clipped
      to [0.65, 0.92]; default 0.85): if over, non-market players are scaled down (not below x0.6, so
      one bad prop can't zero out a room). No props and no history ->
      replacement share (LB 0.012, DB 0.010, ~0.7 tackles).
Simulation: tackles ~ NB(r=15) around the mean; 1 point per tackle in std/half/ppr (no DK IDP).
"""
from __future__ import annotations

import zlib
from collections import defaultdict

import numpy as np

from fp.markets import SCORING
from fp.model.simulate import N_SIMS, summarize
from fp.teams import norm_team

LEAGUE_TACKLES_PER_PLAY = 1.0
TEAM_RATE_PSEUDO_PLAYS = 250.0
BASE_OPP_PLAYS = 61.0
POS_SHARE = {"LB": 0.08, "DB": 0.055}
REP_SHARE = {"LB": 0.012, "DB": 0.010}
SHARE_PSEUDO_GAMES = 1.0
DECAY = 0.85
N_GAMES = 6
LB_DB_SHARE = 0.85        # cap on LB+DB share of team tackles (DL/others make the rest)
FILL_CLIP = (0.6, 1.0)
REDISTRIBUTE = 0.7
SOLO_SHARE = 0.65
SOLO_PSEUDO = 30.0
NB_R = 15.0
FANTASY_SYSTEMS = ("std", "half", "ppr")
TEAM_GAMES = 8


def _tackles(r: dict) -> float | None:
    t = r.get("tackles")
    if t is None and (r.get("tackles_solo") is not None or r.get("tackle_assists") is not None):
        t = (r.get("tackles_solo") or 0.0) + (r.get("tackle_assists") or 0.0)
    return None if t is None else float(t)


def team_week_tackles(team_rows: list[dict], player_rows: list[dict]) -> dict[tuple, float]:
    """(season, week, team) -> team defensive tackles: team_week_stats.def_tackles, else sum of players."""
    out: dict = defaultdict(float)
    for r in player_rows:
        t = _tackles(r)
        if t is not None and r.get("team"):
            out[(r["season"], r["week"], norm_team(r["team"]))] += t
    for r in team_rows:
        if r.get("def_tackles") is not None:
            out[(r["season"], r["week"], norm_team(r["team"]))] = float(r["def_tackles"])
    return {k: v for k, v in out.items() if v > 0}


def tackle_rates(team_rows: list[dict], tw: dict) -> tuple[float, dict[str, float]]:
    """(league tackles per opponent play, {team: shrunk rate}) from recent team-weeks (most recent first)."""
    plays = {(r["season"], r["week"], norm_team(r["team"])): r.get("plays") for r in team_rows}
    per_team = defaultdict(list)
    for r in team_rows:
        t, o = norm_team(r["team"]), norm_team(r.get("opp"))
        k = (r["season"], r["week"], t)
        op = plays.get((r["season"], r["week"], o))
        if t and k in tw and op and len(per_team[t]) < TEAM_GAMES:
            per_team[t].append((tw[k], float(op)))
    T = sum(a for v in per_team.values() for a, _ in v)
    P = sum(b for v in per_team.values() for _, b in v)
    league = T / P if P > 0 and T / P > 0.3 else LEAGUE_TACKLES_PER_PLAY
    rates = {t: (sum(a for a, _ in v) + league * TEAM_RATE_PSEUDO_PLAYS) / (sum(b for _, b in v) + TEAM_RATE_PSEUDO_PLAYS)
             for t, v in per_team.items()}
    return league, rates


def expected_team_tackles(opp_plays: float, rate: float) -> float:
    return max(opp_plays, 30.0) * rate


def player_share(pos: str, rows: list[dict] | None, tw: dict) -> tuple[float | None, int]:
    """Shrunk share of team tackles from the player's recent games (None without usable history)."""
    num = den = 0.0
    n = 0
    for r in rows or []:
        t = _tackles(r)
        tt = tw.get((r["season"], r["week"], norm_team(r.get("team"))))
        if t is None or not tt:
            continue
        w = DECAY ** n
        num += w * t
        den += w * tt
        n += 1
        if n >= N_GAMES:
            break
    if n == 0:
        return None, 0
    raw = num / den
    return (n * raw + SHARE_PSEUDO_GAMES * POS_SHARE.get(pos, 0.06)) / (n + SHARE_PSEUDO_GAMES), n


def solo_share(rows: list[dict] | None) -> float:
    s = a = 0.0
    for r in rows or []:
        if r.get("tackles_solo") is not None:
            s += r["tackles_solo"]
            a += r.get("tackle_assists") or 0.0
    return (s + SOLO_SHARE * SOLO_PSEUDO) / (s + a + SOLO_PSEUDO)


def market_tackles(mk: dict, rows: list[dict] | None = None) -> tuple[float, int] | None:
    """(mean, n_books) from a combined tackles market, else solo + assists markets."""
    if "tackles" in mk:
        return mk["tackles"]
    solo, ast = mk.get("tackles_solo"), mk.get("tackle_assists")
    if solo and ast:
        return solo[0] + ast[0], max(solo[1], ast[1])
    ss = solo_share(rows)
    if solo:
        return solo[0] / ss, solo[1]
    if ast:
        return ast[0] / (1.0 - ss), ast[1]
    return None


def allocate_team_tackles(team_tackles: float, roster: list[dict], market: dict, tw: dict,
                          lb_db_cap: float = LB_DB_SHARE) -> dict[str, dict]:
    """roster: [{pid, pos, avail, rows}]; market: {pid: {mkt: (mean, n_books)}}.
    -> {pid: {'mean', 'source', 'n_books'}}."""
    out, model = {}, {}
    lost = defaultdict(float)
    for p in roster:
        mt = market_tackles(market.get(p["pid"], {}), p.get("rows"))
        sh, _ = player_share(p["pos"], p.get("rows"), tw)
        if sh is not None and p["avail"] < 1:
            lost[p["pos"]] += (1 - p["avail"]) * sh * team_tackles
        if mt is not None and p["avail"] > 0:
            out[p["pid"]] = {"mean": mt[0] * p["avail"], "source": "market", "n_books": mt[1]}
        elif sh is None:
            out[p["pid"]] = {"mean": p["avail"] * REP_SHARE.get(p["pos"], 0.01) * team_tackles,
                             "source": "model", "n_books": 0}
        else:
            model[p["pid"]] = p["avail"] * sh * team_tackles
    # injured players' volume: REDISTRIBUTE of it to active same-position model players (by share)
    pos_of = {p["pid"]: p["pos"] for p in roster}
    for pos, amt in lost.items():
        tot = sum(v for pid, v in model.items() if pos_of[pid] == pos)
        if tot > 0:
            for pid in model:
                if pos_of[pid] == pos:
                    model[pid] *= 1 + REDISTRIBUTE * amt / tot
    # LB+DB together can't exceed the cap share of team tackles: scale model players down (not below 0.6)
    raw = sum(model.values())
    room = lb_db_cap * team_tackles - sum(v["mean"] for v in out.values())
    s = 1.0 if raw <= 0 or room >= raw else max(room / raw, FILL_CLIP[0])
    for pid, v in model.items():
        out[pid] = {"mean": v * s, "source": "model", "n_books": 0}
    return out


def simulate_tackles(mean: float, n: int = N_SIMS, seed: int | str = 0) -> np.ndarray:
    rng = np.random.default_rng(zlib.crc32(seed.encode()) if isinstance(seed, str) else seed)
    return rng.negative_binomial(NB_R, NB_R / (NB_R + mean), n).astype(float) if mean > 0 else np.zeros(n)


def tackle_distribution(mean: float, n: int = N_SIMS, seed: int | str = 0) -> tuple[dict, float]:
    draws = simulate_tackles(mean, n, seed)
    out = {sc: summarize(SCORING[sc]["tackles"] * draws, SCORING[sc]["tackles"] * mean) for sc in FANTASY_SYSTEMS}
    return out, float(draws.std())
