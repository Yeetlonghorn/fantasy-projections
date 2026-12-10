"""Canonical NBA team abbreviations (NBA.com / Sleeper style) and alias normalization.

Shared contract: change it only through the CEO. Every NBA source's team goes through norm_team.
"""
from __future__ import annotations

from typing import Optional

TEAMS = [
    "ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW",
    "HOU", "IND", "LAC", "LAL", "MEM", "MIA", "MIL", "MIN", "NOP", "NYK",
    "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR", "UTA", "WAS",
]

# ESPN (GS, NO, SA, NY, UTAH, WSH), DraftKings (PHO), Basketball-Reference style (BRK, CHO, ...).
_ALIASES = {
    "GS": "GSW", "GOS": "GSW", "NO": "NOP", "NOR": "NOP", "SA": "SAS", "NY": "NYK",
    "UTAH": "UTA", "UTH": "UTA", "WSH": "WAS", "PHO": "PHX", "BRK": "BKN",
    "CHO": "CHA", "CHH": "CHA", "NJ": "BKN",
}


def norm_team(abbr: Optional[str]) -> Optional[str]:
    """Return the canonical NBA abbreviation for any common team alias, or None (unknown, e.g. All-Star teams)."""
    if not abbr:
        return None
    a = abbr.strip().upper()
    a = _ALIASES.get(a, a)
    return a if a in TEAMS else None
