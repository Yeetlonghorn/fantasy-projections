"""Canonical stat / prop market names and fantasy scoring rules (shared contract)."""

# Canonical stat keys. Props markets use the same keys.
MARKETS = [
    "pass_yds", "pass_tds", "pass_att", "pass_cmp", "pass_int",
    "rush_yds", "rush_att", "rush_tds",
    "rec", "rec_yds", "rec_tds",
    "anytime_td",          # yes/no: probability of >=1 rush/rec TD
    "rush_rec_yds",        # combo prop, used only as extra evidence
    "pass_rush_yds",
]

# Stats that make up a projection (what stat_projections must contain per position).
PROJECTED_STATS = [
    "pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int",
    "rush_att", "rush_yds", "rush_tds",
    "targets", "rec", "rec_yds", "rec_tds",
    "fumbles_lost", "two_pt",
]

SCORING = {
    "std": {
        "pass_yds": 0.04, "pass_tds": 4, "pass_int": -2,
        "rush_yds": 0.1, "rush_tds": 6,
        "rec": 0.0, "rec_yds": 0.1, "rec_tds": 6,
        "fumbles_lost": -2, "two_pt": 2,
    },
}
SCORING["half"] = {**SCORING["std"], "rec": 0.5}
SCORING["ppr"] = {**SCORING["std"], "rec": 1.0}
# DraftKings NFL classic: 4pt pass TD, -1 INT, 1 PPR, bonuses at 300 pass / 100 rush / 100 rec yds.
SCORING["dk"] = {**SCORING["ppr"], "pass_int": -1, "fumbles_lost": -1}
DK_BONUSES = {"pass_yds": (300, 3), "rush_yds": (100, 3), "rec_yds": (100, 3)}

SCORING_SYSTEMS = ["std", "half", "ppr", "dk"]
