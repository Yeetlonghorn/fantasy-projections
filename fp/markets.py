"""Canonical stat / prop market names and fantasy scoring rules (shared contract)."""

from __future__ import annotations
# Canonical stat keys. Props markets use the same keys.
MARKETS = [
    "pass_yds", "pass_tds", "pass_att", "pass_cmp", "pass_int",
    "rush_yds", "rush_att", "rush_tds",
    "rec", "rec_yds", "rec_tds",
    "anytime_td",          # yes/no: probability of >=1 rush/rec TD
    "rush_rec_yds",        # combo prop, used only as extra evidence
    "pass_rush_yds",
    # kickers
    "fg_made",             # field goals made O/U
    "xp_made",             # extra points made O/U
    "kicking_pts",         # total kicking points O/U (3/FG + 1/XP, no distance bonus)
    # IDP
    "tackles",             # solo + assisted tackles O/U
]

# Stats that make up a projection (what stat_projections must contain per position).
PROJECTED_STATS = [
    "pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int",
    "rush_att", "rush_yds", "rush_tds",
    "targets", "rec", "rec_yds", "rec_tds",
    "fumbles_lost", "two_pt",
]

# Kicker stats (position K). FG made split by distance band; misses counted separately.
KICKER_STATS = [
    "fg_att", "fg_made", "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "fg_missed",
    "xp_att", "xp_made", "xp_missed",
]

# IDP stats (positions LB, DB). Tackles only for now: solo + assisted combined.
IDP_STATS = ["tackles"]
IDP_POSITIONS = ["LB", "DB"]

SCORING = {
    "std": {
        "pass_yds": 0.04, "pass_tds": 4, "pass_int": -2,
        "rush_yds": 0.1, "rush_tds": 6,
        "rec": 0.0, "rec_yds": 0.1, "rec_tds": 6,
        "fumbles_lost": -2, "two_pt": 2,
        # kickers (standard season-long)
        "fg_made_0_39": 3, "fg_made_40_49": 4, "fg_made_50p": 5, "fg_missed": -1,
        "xp_made": 1, "xp_missed": -1,
        # IDP: 1 point per tackle (solo or assisted)
        "tackles": 1.0,
    },
}
SCORING["half"] = {**SCORING["std"], "rec": 0.5}
SCORING["ppr"] = {**SCORING["std"], "rec": 1.0}
# DraftKings NFL classic: 4pt pass TD, -1 INT, 1 PPR, bonuses at 300 pass / 100 rush / 100 rec yds.
# DraftKings has no kickers or IDP: drop those keys.
SCORING["dk"] = {k: v for k, v in {**SCORING["ppr"], "pass_int": -1, "fumbles_lost": -1}.items()
                 if k not in KICKER_STATS and k not in IDP_STATS}
DK_BONUSES = {"pass_yds": (300, 3), "rush_yds": (100, 3), "rec_yds": (100, 3)}

SCORING_SYSTEMS = ["std", "half", "ppr", "dk"]
