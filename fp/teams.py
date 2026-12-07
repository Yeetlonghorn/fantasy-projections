"""Canonical NFL team abbreviations (nflverse style) and alias normalization."""

from __future__ import annotations
TEAMS = [
    "ARI", "ATL", "BAL", "BUF", "CAR", "CHI", "CIN", "CLE", "DAL", "DEN", "DET", "GB",
    "HOU", "IND", "JAX", "KC", "LAC", "LAR", "LV", "MIA", "MIN", "NE", "NO", "NYG",
    "NYJ", "PHI", "PIT", "SEA", "SF", "TB", "TEN", "WAS",
]

_ALIASES = {
    "JAC": "JAX", "WSH": "WAS", "LA": "LAR", "STL": "LAR", "SD": "LAC", "OAK": "LV",
    "GNB": "GB", "KAN": "KC", "NWE": "NE", "NOR": "NO", "SFO": "SF", "TAM": "TB",
    "LVR": "LV",
}


def norm_team(abbr: str | None) -> str | None:
    """Return the canonical abbreviation for any common team alias, or None."""
    if not abbr:
        return None
    a = abbr.strip().upper()
    a = _ALIASES.get(a, a)
    return a if a in TEAMS else None
