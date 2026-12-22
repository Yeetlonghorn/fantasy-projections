"""NBA players without props: chance to play x minutes if he plays (ADR 0032, setting `play_chance`, needs `fill_fit`).

The fitted fill (fp.model.nba_fill) gives one number that averages over the games a player never enters. This splits it:
  1. now = the fitted fill's minutes for the team, before the points fit.
  2. chance to play = logistic(c0 + c1 ln now + c2 (ln now)^2 + c3 if he starts), now at least 0.05. It is the chance
     that a player who is available enters the game. An injury tag's chance to sit (setting sit_chance) comes on top.
  3. baseline if he plays = the fill baseline with its own numbers, games he did not enter left out.
  4. fill weight = chance^chance_power x baseline^power. The minutes left, then the points fit, are split by it (with
     this setting's own position mix and group_weight), so a team still adds up to 241.5. These are his expected
     minutes, used for DK points and by the optimizer.
  5. minutes if he plays = expected minutes / chance. Nobody averages more than MAX_IF_PLAYS when he plays: past that
     his chance is raised instead, so expected = chance x minutes if he plays always holds.
The simulation (fp.model.nba_simulate) draws "does he enter" first, then minutes around 5. with variance `spread`.
A team whose prop players already fill its minutes, or without a game this season, keeps the fill it had: no chance.
Setting: {"chance": [c0, c1, c2, c3], "minutes": {nba_fill.PARAMS and chance_power}, "spread": [a, b, c]}, all fitted by
fp.model.nba_play_chance_fit on top of the `fill_fit` numbers: refit it when those change.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from fp.model import nba_fill

PARAMS = nba_fill.PARAMS + ("chance_power",)
MIN_NOW = 0.05          # minutes; keeps ln(now) defined
MAX_IF_PLAYS = 46.0


def design(now, starts) -> np.ndarray:
    """What the chance is a logistic of, without the constant: ln now, (ln now)^2, starts."""
    ln = np.log(np.maximum(np.asarray(now, dtype=float), MIN_NOW))
    return np.column_stack([ln, ln ** 2, np.asarray(starts, dtype=float)])


def chance(coef: Sequence[float], now, starts) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-(coef[0] + design(now, starts) @ np.asarray(coef[1:], dtype=float))))


def weight(q: dict, p: np.ndarray, baseline: np.ndarray) -> np.ndarray:
    return p ** q["chance_power"] * baseline ** q["power"]


def team_split(rows: List[tuple], team: str, now: Dict[str, float], available: set, starters: Optional[set], q: dict,
               injured: Sequence[float], positions: Dict[str, Optional[str]]
               ) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
    """({player: chance to play}, {player: fill weight}, position mix) of one team's players without props. now = their
    fitted fill minutes; rows, available, starters, positions as in nba_fill.team_baselines; injured = fill_fit's."""
    t = nba_fill.team_today(rows, team, now, available, starters, positions)
    p = chance(q["chance"], [now[x] for x in t["pool"]], t["starts"][t["ix"]])
    m = dict(q["minutes"], injured=injured)
    b, mix = nba_fill.today_baselines(t, m, if_plays=True)
    return dict(zip(t["pool"], map(float, p))), dict(zip(t["pool"], map(float, weight(m, p, b)))), mix


def if_he_plays(expected: float, p: float) -> Tuple[float, float]:
    """(chance to play, minutes if he plays) with chance x minutes = expected."""
    p = max(p, min(expected / MAX_IF_PLAYS, 1.0))
    return p, expected / p


def spread_variance(spread: Sequence[float], minutes):
    """Variance of his minutes around `minutes` when he plays."""
    return np.maximum(spread[0] + spread[1] * minutes + spread[2] * minutes ** 2, 4.0)
