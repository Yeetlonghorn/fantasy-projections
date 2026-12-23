"""Runs fp.dfs.ownership in its own low-priority process, so it can never slow projections or the page down: after a
refresh for every slate due, or for one slate the optimizer page asks for. One at a time per sport; the rest wait."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from fp import db, nba_db

ROOT = Path(__file__).resolve().parent.parent.parent
TIMEOUT_S = 30 * 60   # about 15 s per slate and contest type
_lock = threading.Lock()
_jobs: Dict[str, List[Optional[int]]] = {}   # sport -> the running job, then the waiting ones; None = every slate due
_failed: Set[Tuple[str, int]] = set()        # slates asked for whose last job failed


def _run(sport: str, gid: Optional[int] = None) -> None:
    env = dict(os.environ, FP_DB=str(db.DB_PATH), FP_NBA_DB=str(nba_db.DB_PATH))
    kw: dict = {}
    cmd = [sys.executable, "-m", "fp.dfs.ownership", sport] + ([] if gid is None else [str(gid)])
    if os.name == "nt":
        kw["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
    else:
        cmd = ["nice", "-n", "10"] + cmd
    r = subprocess.run(cmd, cwd=ROOT, env=env, timeout=TIMEOUT_S, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, **kw)
    if r.returncode:
        raise RuntimeError((r.stdout or "")[-500:])
    print("\n".join(x for x in (r.stdout or "").splitlines() if x.startswith("[")))


def _work(sport: str) -> None:
    while True:
        with _lock:
            gid = _jobs[sport][0]
        ok = True
        try:
            _run(sport, gid)
        except Exception as e:  # ownership is extra: it must never end the caller
            ok = False
            print(f"[FAIL] {sport} ownership: {e}")
        with _lock:
            if gid is not None and not ok:
                _failed.add((sport, gid))
            _jobs[sport].pop(0)
            if not _jobs[sport]:
                del _jobs[sport]
                return


def start(sport: str, gid: Optional[int] = None) -> bool:
    """Start the job in the background: one slate (gid), or every slate due. False = another is running and this one
    waits for it (once, however often it is asked for)."""
    with _lock:
        _failed.discard((sport, gid))  # type: ignore[arg-type]
        jobs = _jobs.get(sport)
        if jobs is not None:
            # a refresh during its own job means newer projections, so that one runs again; a slate does not
            if gid not in (jobs if gid is not None else jobs[1:]):
                jobs.append(gid)
            return False
        _jobs[sport] = [gid]
    threading.Thread(target=_work, args=(sport,), daemon=True, name=f"ownership-{sport}").start()
    return True


def pending(sport: str) -> List[Optional[int]]:
    """The running job, then the waiting ones: a draft group, or None for every slate due."""
    with _lock:
        return list(_jobs.get(sport, []))


def failed(sport: str, gid: int) -> bool:
    with _lock:
        return (sport, gid) in _failed
