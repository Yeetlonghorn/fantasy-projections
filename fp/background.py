"""Heavy jobs run as `python -m <module>` in their own low-priority process, so they never slow projections or the
page down. Used by fp.dfs.ownership_job and fp.scorecard_job."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import List

from fp import db, nba_db

ROOT = Path(__file__).resolve().parent.parent


def run_module(args: List[str], timeout_s: float) -> None:
    """Run and wait. Prints the job's own '[...]' lines; raises with the end of its output when it fails."""
    env = dict(os.environ, FP_DB=str(db.DB_PATH), FP_NBA_DB=str(nba_db.DB_PATH))
    kw: dict = {}
    cmd = [sys.executable, "-m"] + args
    if os.name == "nt":
        kw["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
    else:
        cmd = ["nice", "-n", "10"] + cmd
    r = subprocess.run(cmd, cwd=ROOT, env=env, timeout=timeout_s, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, **kw)
    if r.returncode:
        raise RuntimeError((r.stdout or "")[-500:])
    print("\n".join(x for x in (r.stdout or "").splitlines() if x.startswith("[")))
