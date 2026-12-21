"""Runs fp.dfs.ownership after a refresh, in its own low-priority process, so it can never slow projections or the
page down. One at a time per sport; a refresh that ends meanwhile gets one more run afterwards."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Dict

from fp import db, nba_db

ROOT = Path(__file__).resolve().parent.parent.parent
TIMEOUT_S = 15 * 60
_lock = threading.Lock()
_state: Dict[str, str] = {}   # sport -> 'running' | 'again'


def _run(sport: str) -> None:
    env = dict(os.environ, FP_DB=str(db.DB_PATH), FP_NBA_DB=str(nba_db.DB_PATH))
    kw: dict = {}
    cmd = [sys.executable, "-m", "fp.dfs.ownership", sport]
    if os.name == "nt":
        kw["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
    else:
        cmd = ["nice", "-n", "10"] + cmd
    r = subprocess.run(cmd, cwd=ROOT, env=env, timeout=TIMEOUT_S, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, **kw)
    lines = [x for x in (r.stdout or "").splitlines() if x.startswith("[")]
    print("\n".join(lines) if r.returncode == 0 else f"[FAIL] {sport} ownership: {(r.stdout or '')[-500:]}")


def _work(sport: str) -> None:
    while True:
        try:
            _run(sport)
        except Exception as e:  # ownership is extra: it must never end the caller
            print(f"[FAIL] {sport} ownership: {e!r}")
        with _lock:
            if _state.get(sport) != "again":
                _state.pop(sport, None)
                return
            _state[sport] = "running"


def start(sport: str) -> bool:
    """Start the job in the background. False = one is running; it will run once more when done."""
    with _lock:
        if sport in _state:
            _state[sport] = "again"
            return False
        _state[sport] = "running"
    threading.Thread(target=_work, args=(sport,), daemon=True, name=f"ownership-{sport}").start()
    return True
