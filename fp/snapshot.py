"""Use the PC server's databases on another computer (ADR 0024).

The always-on PC runs the site and owns the real `fp.db` / `nba.db`. Another computer on the same home
network (the Owner's Mac, for coding) downloads a consistent snapshot of both from the PC's
`/api/snapshot` and serves it without refreshing, so it shows exactly the PC's numbers.

- `make_snapshot(src)`: a consistent copy of a live database (SQLite backup API), for the endpoint.
- `download(server)`: fetch both snapshots into `data/`, keeping the previous local copies in `data/backups/`.
- The PC's address: `--from-pc ADDR`, else `data/server.txt` (written on first use).
"""
from __future__ import annotations

import ipaddress
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SERVER_FILE = DATA / "server.txt"
SPORT_FILES = {"nfl": "fp.db", "nba": "nba.db"}
HEADERS = {"User-Agent": "Mozilla/5.0"}


def is_local_client(host: Optional[str]) -> bool:
    """Only this computer and the home network may download the databases."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host in ("localhost", "testclient")
    return ip.is_loopback or ip.is_private or ip.is_link_local


def make_snapshot(src: Path) -> Path:
    """A consistent copy of a database the site may be writing, in a temp file the caller deletes."""
    fd, name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    s = sqlite3.connect(str(src), timeout=30)
    d = sqlite3.connect(name)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    return Path(name)


def saved_server() -> Optional[str]:
    if SERVER_FILE.exists():
        txt = SERVER_FILE.read_text(encoding="utf-8").strip()
        return txt or None
    return None


def base_url(server: str) -> str:
    s = server.strip().rstrip("/")
    if "://" not in s:
        s = "http://" + s
    if s.count(":") < 2:  # no port given
        s += ":8000"
    return s


def _check(path: Path) -> None:
    con = sqlite3.connect(str(path))
    try:
        ok = con.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        raise RuntimeError(f"downloaded database failed its check: {ok}")


def local_paths() -> Dict[str, Path]:
    """Where this computer's site reads each sport's database (FP_DB / FP_NBA_DB honoured)."""
    from fp import db, nba_db
    return {"nfl": Path(db.DB_PATH), "nba": Path(nba_db.DB_PATH)}


def download(server: str, targets: Optional[Dict[str, Path]] = None) -> List[str]:
    """Replace this computer's databases with the PC server's. Returns messages; raises on failure
    (nothing local is replaced unless every download succeeded)."""
    url = base_url(server)
    targets = targets or local_paths()
    got = []
    try:
        for sport, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".download")
            with requests.get(f"{url}/api/snapshot", params={"sport": sport}, headers=HEADERS,
                              timeout=30, stream=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            _check(tmp)
            got.append((sport, tmp))
    except Exception:
        for _, tmp in got:
            tmp.unlink()
        raise
    msgs = []
    for sport, tmp in got:
        target = targets[sport]
        backups = target.parent / "backups"
        if target.exists():
            backups.mkdir(exist_ok=True)
            snap = make_snapshot(target)
            shutil.move(str(snap), str(backups / (target.name + ".before-pull")))
        for side in ("-wal", "-shm"):
            q = Path(str(target) + side)
            if q.exists():
                q.unlink()
        os.replace(tmp, target)
        msgs.append(f"{target.name}: {target.stat().st_size / 1e6:.0f} MB from {url}")
    return msgs
