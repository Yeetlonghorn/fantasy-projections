"""Runs fp.scorecard in the background: 'nba' and 'nfl' after a full refresh (finished game days and weeks),
'contests' after an upload.
Scores what is not scored yet. One at a time per kind; asked again meanwhile, it runs once more afterwards."""
from __future__ import annotations

import threading
from typing import Dict

from fp import background

TIMEOUT_S = 60 * 60     # the first run scores every day since 2026-12-10, about 4 minutes
_lock = threading.Lock()
_again: Dict[str, bool] = {}    # kind -> asked for again; a missing kind is not running


def _run(sport: str) -> None:
    background.run_module(["fp.scorecard", sport], TIMEOUT_S)


def _work(sport: str) -> None:
    while True:
        try:
            _run(sport)
        except Exception as e:  # the scorecard is extra: it must never end the caller
            print(f"[FAIL] {sport} scorecard: {e}")
        with _lock:
            if not _again[sport]:
                del _again[sport]
                return
            _again[sport] = False


def start(sport: str) -> bool:
    """False = one is running; it then runs once more."""
    with _lock:
        if sport in _again:
            _again[sport] = True
            return False
        _again[sport] = False
    threading.Thread(target=_work, args=(sport,), daemon=True, name=f"scorecard-{sport}").start()
    return True


def running(sport: str) -> bool:
    with _lock:
        return sport in _again
