"""Player-name normalization used for cross-source matching."""
from __future__ import annotations
import re
import unicodedata

_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")


def search_name(name: str) -> str:
    """'Amon-Ra St. Brown Jr.' -> 'amonrastbrown'. Stable key for fuzzy joins."""
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    n = n.replace(".", " ").replace("'", "").replace("-", " ")
    n = _SUFFIX.sub(" ", n)
    return re.sub(r"[^a-z]", "", n)
