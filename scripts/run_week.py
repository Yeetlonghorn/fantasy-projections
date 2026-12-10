"""Run the weekly pipeline and (optionally) serve the site.

    python scripts/run_week.py                      # current week (auto-detected), full refresh
    python scripts/run_week.py --odds-only          # fast: odds, injuries, salaries, re-project
    python scripts/run_week.py --serve              # refresh, then serve on http://localhost:8000
                                                    #   and auto-refresh odds every 30 minutes
    python scripts/run_week.py --season 2026 --week 13   # a specific week
    python scripts/run_week.py --sport nba          # NBA: Sleeper players + ESPN schedule; game day = next not yet final
"""
from __future__ import annotations
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from fp import db, pipeline  # noqa: E402


def free_port(port: int) -> None:
    """If an older copy of the site is still running on this port, stop it so the new code serves."""
    import socket
    import subprocess
    import time
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) != 0:
            return  # port is free
    print(f"An older copy of the site is running on port {port}; stopping it...")
    if os.name == "nt":
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
        pids = {l.split()[-1] for l in out.splitlines()
                if f":{port} " in l and "LISTENING" in l and l.split()[-1].isdigit()}
        for pid in pids - {str(os.getpid())}:
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    else:
        subprocess.run(["sh", "-c", f"lsof -ti tcp:{port} -sTCP:LISTEN | xargs -r kill"], capture_output=True)
    time.sleep(1.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sport", choices=pipeline.SPORTS, default="nfl")
    ap.add_argument("--game-day", help="NBA game day YYYY-MM-DD (ET); default the next game day with a game not yet final")
    ap.add_argument("--season", type=int)
    ap.add_argument("--week", type=int)
    ap.add_argument("--odds-only", action="store_true", help="skip the slow history download")
    ap.add_argument("--draft-group", type=int, default=None)
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other devices on your network")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--refresh-minutes", type=int, default=30,
                    help="auto-refresh both sports every N min (NBA also every 10 min before tip-off; 0 = off)")
    a = ap.parse_args()

    if a.sport == "nba":
        pipeline.run(sport="nba", game_day=a.game_day)
    else:
        con = db.connect()
        odds_only = a.odds_only and pipeline.has_history(con)  # first run always loads history
        con.close()
        pipeline.run(a.season, a.week, odds_only=odds_only, draft_group=a.draft_group)

    if a.serve:
        import uvicorn
        # Auto-refresh for both sports, each on its own schedule (NBA: every 10 min before the first tip).
        os.environ["FP_REFRESH_MIN"] = str(a.refresh_minutes)
        if a.season and a.week:
            os.environ["FP_SEASON"], os.environ["FP_WEEK"] = str(a.season), str(a.week)
        free_port(a.port)
        print(f"\nSite: http://localhost:{a.port}   (Ctrl+C to stop)\n")
        uvicorn.run("fp.api.app:app", host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
