"""Field settings per contest type, sport and slate size (what each means: fp.dfs.field.DEFAULTS).

Double-up, single entry: fitted. Copied by hand from `python -m fp.dfs.ownership_tuning` on 2026-12-21: 4 NFL and 6 NBA
double-ups, Dec 10-20. Fitted again on 2026-12-24 with the NBA ones of Dec 22 and 23: nothing changed. NFL swap_share is not measured: none of those slates had late news that changed a swap, so it is
still the starting guess. NBA swap_share is a rough estimate: the misses hardly differ between shares.

Double-up, multi entry (ADR 0040): NBA noise fitted on two slates, Dec 22 and 23; the rest is single entry's, as two slates
can't settle it. NFL has no results yet, so it uses the single entry settings and counts as a guess.

GPPs: guesses (ADR 0035), until the Owner's uploaded GPP results replace them. To replace one, copy what
`python -m fp.dfs.ownership_tuning --contest <type>` prints into FITTED under that type and sport; the page then
stops calling it a guess."""
from __future__ import annotations

from typing import Dict

SMALL_GAMES = 5   # "small" slate = this many games or fewer (ADR 0030)

DOUBLE_UP = "double_up"                # single entry; also every double-up saved before ADR 0040
DOUBLE_UP_MULTI = "double_up_multi"
DOUBLE_UPS = (DOUBLE_UP, DOUBLE_UP_MULTI)
# In the order the page lists them and the background job works them out.
CONTESTS = {
    DOUBLE_UP: "Double-up: single entry",
    DOUBLE_UP_MULTI: "Double-up: multi entry",
    "gpp_single": "GPP: single entry / 3-max",
    "gpp_20": "GPP: up to 20 entries each",
    "gpp_150": "GPP: up to 150 entries each",
}

FITTED: Dict[str, Dict[str, Dict[str, dict]]] = {
    DOUBLE_UP: {
        "nfl": {"small": {"noise": 0.2, "fill_trust": 1.0, "swap_share": 0.25},
                "big": {"noise": 0.2, "fill_trust": 1.0, "swap_share": 0.25}},
        "nba": {"small": {"noise": 0.35, "fill_trust": 0.55, "swap_share": 0.5},
                "big": {"noise": 0.2, "fill_trust": 0.55, "swap_share": 0.5}},
    },
    DOUBLE_UP_MULTI: {
        "nba": {"small": {"noise": 0.15, "fill_trust": 0.55, "swap_share": 0.5},
                "big": {"noise": 0.15, "fill_trust": 0.55, "swap_share": 0.5}},
    },
}
# The GPP guess: the double-up field with one thing changed, entrants who disagree more (noise), so ownership is
# spread over more players; the more entries each may have, the more. Everything else stays as in double-ups.
GUESSED_NOISE = {
    "gpp_single": {"nfl": {"small": 0.35, "big": 0.35}, "nba": {"small": 0.55, "big": 0.35}},
    "gpp_20": {"nfl": {"small": 0.55, "big": 0.55}, "nba": {"small": 0.8, "big": 0.55}},
    "gpp_150": {"nfl": {"small": 0.8, "big": 0.8}, "nba": {"small": 1.1, "big": 0.8}},
}
# The baseline's one setting (field.baseline), fitted the same way. A type without its own uses the double-up one.
STEEPNESS: Dict[str, Dict[str, float]] = {DOUBLE_UP: {"nfl": 1.5, "nba": 0.3}}


def is_guess(contest: str, sport: str) -> bool:
    return sport not in FITTED.get(contest, {})


def field_settings(contest: str, sport: str, group: str) -> dict:
    """The settings in use for a contest type: fitted when there are any, else the guess."""
    if is_guess(contest, sport):
        same = dict(FITTED[DOUBLE_UP][sport][group])
        return dict(same, noise=GUESSED_NOISE[contest][sport][group]) if contest in GUESSED_NOISE else same
    return dict(FITTED[contest][sport][group])


def steepness(contest: str, sport: str) -> float:
    return STEEPNESS.get(contest, {}).get(sport, STEEPNESS[DOUBLE_UP][sport])
