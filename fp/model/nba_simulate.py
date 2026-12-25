"""NBA minutes-first simulation of DK points (#8), one player by himself. Pure numpy, no database.

Since ADR 0043 (setting `box_sim`) the draws come from whole box scores (fp.model.nba_box_sim) and only describe() is
used, to turn a player's draws into his result. simulate_player still serves runs without that setting.

PROVISIONAL constants, pending the Owner on issue #8: N_SIMS 5000, MINUTES_SD 6.0 (normal minutes, clipped to
0-48), the stat dispersions of fp.model.nba_props (negative binomial for pts/reb/ast/fg3m, Poisson for
stl/blk/tov).

Method: draw minutes M ~ clip(Normal(projected minutes, MINUTES_SD), 0, 48); scale_i = M_i / mean(M) (so every
stat keeps its market mean). Each stat is then drawn given minutes with mean = market mean x scale_i. The
conditional dispersion is widened/narrowed so the TOTAL spread (minutes variation included) matches the market's
base distribution: cv2 = var(scale); NB size r_cond = (1 + cv2) / (1/r - cv2); Poisson when 1/r <= cv2 or
r_cond > 1000. DK points per draw = linear scoring + double-double (+1.5, two of pts/reb/ast/blk/stl at 10+) and
triple-double (+3 more, three of them) bonuses. Reported mean = exact linear mean + simulated mean bonus; p10 =
Floor, p50 = Median, p90 = Ceiling. Limitation: when the minutes variance alone is already as large as the market
spread (cv2 >= 1/r, roughly players under 27-30 minutes with MINUTES_SD 6) or for Poisson stats, the total spread
is WIDER than the prop distribution (minutes variance sits on top of it).

Player ranges (ADR 0029, setting `ranges`): simulate_player(ranges=...) replaces the minutes sd and, for the stats
listed there, draws the stat given minutes with its own fitted variance (fp.model.ranges), the same one the price
solver used. With ranges["shots"] (ADR 0038) points are his threes, twos and free throws (fp.model.nba_shots)
around an average the solver took without them. Stats not listed, and runs without the setting, work as above. Seeded per player and game day, so reruns give identical numbers.

Chance to play (ADR 0032, setting `play_chance`): simulate_player(split=...) for a player without props. In 1 - chance
of the draws he never enters and scores exactly 0. In the rest his minutes come from a Beta on 0-48 around his minutes
if he plays, and every stat is scaled up to those minutes. The reported mean stays the expected one, zeros included.
An injury tag's chance to sit still applies on top, to the ranges only.
"""
from __future__ import annotations

import zlib
from typing import Callable, Dict, Optional

import numpy as np

from fp import nba_markets
from fp.model import nba_play_chance, nba_props, nba_shots
from fp.model import ranges as range_math
from fp.model.simulate import quantile_grid, summarize

N_SIMS = 5000
MINUTES_SD = 6.0
MAX_MINUTES = 48.0
# Chance an injury-tagged player plays, by status (RotoWire's play-probability classes; setting sit_chance,
# Owner 2026-12-11). Used only for Floor/Median/Ceiling and sd: the reported mean stays "if he plays"; the
# optimizer counts part of it until the news is in (ADR 0046, setting questionable_share). DOUBT is treated as OUT, so it rarely reaches here.
# The default table is the setting itself (fp.nba_db.DEFAULT_SETTINGS["sit_chance"]); this is the first version,
# used by runs whose settings say sit_chance = True (DTD 0.5; Sleeper's DTD is loose, so it is 0.75 now).
PLAY_CHANCE_V1 = {"DOUBT": 0.25, "QUES": 0.5, "GTD": 0.5, "DTD": 0.5, "PROB": 0.75}


def play_chances(setting) -> dict:
    """The NBA setting sit_chance -> {status: chance he plays}. False/None = off ({}); True = PLAY_CHANCE_V1."""
    if setting is True:
        return dict(PLAY_CHANCE_V1)
    return dict(setting) if isinstance(setting, dict) else {}


def seed_for(game_day: str, player_id: str) -> int:
    return zlib.crc32(("%s|%s" % (game_day, player_id)).encode("utf-8"))


def _draw(rng: np.random.Generator, stat: str, mean: float, scale: np.ndarray) -> np.ndarray:
    n = len(scale)
    if mean <= 0:
        return np.zeros(n)
    mu = mean * scale
    if stat in nba_props.POISSON or stat not in nba_props.NB_SIZE:
        return rng.poisson(mu).astype(float)
    cv2 = float(scale.var())
    gap = 1.0 / nba_props.NB_SIZE[stat] - cv2
    if gap <= 1e-9:
        return rng.poisson(mu).astype(float)
    r = (1.0 + cv2) / gap
    if r > 1000:
        return rng.poisson(mu).astype(float)
    safe = np.maximum(mu, 1e-12)
    out = rng.negative_binomial(r, r / (r + safe)).astype(float)
    out[mu <= 0] = 0.0
    return out


def _draw_range(rng: np.random.Generator, mean: float, scale: np.ndarray, factor: float, phi: float,
                tau: float) -> np.ndarray:
    if mean <= 0:
        return np.zeros(len(scale))
    mu = np.maximum(mean * scale, 1e-9)
    r = range_math.nb_size(mu, factor, phi, tau)
    return rng.negative_binomial(r, r / (r + mu)).astype(float)


def _entered_minutes(rng: np.random.Generator, minutes: float, variance: float, n: int) -> np.ndarray:
    """Minutes of a player who enters: Beta on 0-48 with this mean (kept within 1-46) and variance."""
    mu = min(max(minutes, 1.0), nba_play_chance.MAX_IF_PLAYS) / MAX_MINUTES
    size = max(mu * (1.0 - mu) * MAX_MINUTES ** 2 / variance - 1.0, 0.5)
    return MAX_MINUTES * rng.beta(mu * size, (1.0 - mu) * size, n)


def simulate_player(means: Dict[str, float], minutes: Optional[float], seed: int, n: int = N_SIMS,
                    play_chance: float = 1.0, ranges: Optional[dict] = None, split: Optional[dict] = None,
                    keep_draws: Optional[Callable] = None) -> dict:
    """-> {mean, sd, p10, p50, p90, bonus, stat_sd {stat: sd}, q (simulate.quantile_grid: his DK points if he is active,
    with the 0 of every game he never enters when split is given)} for one player's stat means and projected minutes.
    play_chance < 1: that share of draws (after the playing draws, so they are unchanged) score 0; sd, p10, p50
    and p90 come from the mix, while mean, bonus and stat_sd stay as if he plays.
    ranges: {"minutes_sd": x, "stats": {stat: (factor, phi, tau)}, "shots": {"spread", "mix"} or None}
    (nba_ranges.PlayerRanges.for_player); None = the old ranges.
    split: {"chance", "minutes" (if he plays), "variance"} (fp.model.nba_play_chance): means and minutes are averages
    over entering the game or not, and so are the reported mean, bonus and stat_sd; None = no such split.
    keep_draws(minutes, {stat: draws}): handed the draws behind the result (0 where he never enters; minutes None
    without projected minutes), for the scorecard. It changes nothing."""
    rng = np.random.default_rng(seed)
    m = None
    if split is not None:
        means = {s: v / split["chance"] for s, v in means.items()}
        m = _entered_minutes(rng, split["minutes"], split["variance"], n)
        scale = m / m.mean()
    elif minutes is None or minutes <= 0:
        scale = np.ones(n)
    else:
        sd = MINUTES_SD if ranges is None else ranges["minutes_sd"]
        m = np.clip(rng.normal(minutes, sd, n), 0.0, MAX_MINUTES)
        scale = m / m.mean()
    fitted = {} if ranges is None else ranges["stats"]
    shots = None if ranges is None else ranges.get("shots")
    draws = {s: _draw_range(rng, float(v), scale, *fitted[s]) if s in fitted else _draw(rng, s, float(v), scale)
             for s, v in means.items() if s in nba_markets.DK_SCORING and not (s == "pts" and shots)}
    if shots and "pts" in means:
        draws["pts"] = nba_shots.draw_points(rng, float(means["pts"]), scale, shots["spread"], shots["mix"],
                                             draws.get("fg3m"), float(means.get("fg3m") or 0.0))
    on = None
    if split is not None:
        on = rng.permutation(n) < max(int(round(split["chance"] * n)), 1)
        means = {s: v * split["chance"] for s, v in means.items()}
    return describe(means, m, draws, rng, play_chance, on, None if split is None else split["chance"], keep_draws)


def dk_draws(draws: Dict[str, np.ndarray], n: int) -> tuple:
    """(DK points with the double-double and triple-double bonus, the bonus alone) of n simulated stat lines."""
    pts, n_dd = np.zeros(n), np.zeros(n)
    for s, d in draws.items():
        pts += nba_markets.DK_SCORING[s] * d
    for s in nba_markets.DK_DD_STATS:
        if s in draws:
            n_dd += (draws[s] >= 10)
    bonus = nba_markets.DK_DOUBLE_DOUBLE * (n_dd >= 2) + nba_markets.DK_TRIPLE_DOUBLE * (n_dd >= 3)
    return pts + bonus, bonus


def describe(means: Dict[str, float], m: Optional[np.ndarray], draws: Dict[str, np.ndarray], rng: np.random.Generator,
             play_chance: float = 1.0, on: Optional[np.ndarray] = None, chance: Optional[float] = None,
             keep_draws: Optional[Callable] = None) -> dict:
    """simulate_player's result from a player's draws. means: his projected averages, games he never enters included.
    on [n]: the games he enters, for a player with a chance not to (chance = that share); his draws elsewhere don't count."""
    n = len(next(iter(draws.values()))) if draws else N_SIMS
    total, bonus = dk_draws(draws, n)
    if on is not None:
        m, draws = np.where(on, m, 0.0), {s: np.where(on, d, 0.0) for s, d in draws.items()}
        bonus_mean = chance * float(bonus[on].mean())
        mean = nba_markets.dk_points(means) + bonus_mean
        want, have = mean * n / int(on.sum()), float(total[on].mean())     # exact mean by scaling: a 0 stays exactly 0
        total = np.where(on, total * (want / have) if want > 0 and have > 0 else total + want - have, 0.0)
        out = dict(summarize(total), mean=mean)
        shift = 0.0
    else:
        bonus_mean = float(bonus.mean())
        mean = nba_markets.dk_points(means) + bonus_mean
        out = summarize(total, exact_mean=mean)
        shift = mean - float(total.mean())
    out["q"] = quantile_grid(total, shift)
    if play_chance < 1.0:
        shifted = total + shift       # active draws, centred on the exact mean
        mixed = np.where(rng.random(n) < play_chance, shifted, 0.0)
        q10, q50, q90 = np.percentile(mixed, [10, 50, 90])
        out.update(sd=float(mixed.std()), p10=float(min(q10, mean)), p50=float(q50), p90=float(max(q90, mean)))
    if keep_draws is not None:
        keep_draws(m, draws)
    out["bonus"] = bonus_mean
    out["stat_sd"] = {s: float(d.std()) for s, d in draws.items()}
    return out
