"""Run the weekly pipeline and (optionally) serve the site.

    python scripts/run_week.py                      # current week (auto-detected), full refresh
    python scripts/run_week.py --odds-only          # fast: odds, injuries, salaries, re-project
    python scripts/run_week.py --serve              # refresh, then serve on http://localhost:8000
                                                    #   and auto-refresh both sports (times: fp/pipeline.py)
    python scripts/run_week.py --season 2026 --week 13   # a specific week
    python scripts/run_week.py --sport nba          # NBA: Sleeper players + ESPN schedule; game day = next not yet final
    python scripts/run_week.py --serve --host 0.0.0.0    # the PC server: reachable from the home network
    python scripts/run_week.py --serve --host 0.0.0.0 --copy-from 192.168.1.77   # once: take the Mac's databases
    python scripts/run_week.py --serve --from-pc 192.168.1.50   # another computer: the PC's databases, no refresh
                                                    #   (address saved to data/server.txt; later starts use it;
                                                    #   --live to refresh here instead)
"""
from __future__ import annotations
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from fp import db, pipeline, snapshot  # noqa: E402


def lan_address() -> str:
    """This computer's address on the home network (for the other computer to reach the site)."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the outgoing interface
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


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
                    help="0 = auto-refresh off; any other number = on. NFL: 6 AM; on a game day also every hour, every "
                         "30 min from 90 min before the first kickoff and 5 min before each kickoff. NBA: game days only, every hour from noon "
                         "(from 6 AM when the first tip is before 3 PM) and "
                         "15, 10 and 5 min before each tip-off")
    ap.add_argument("--from-pc", nargs="?", const="", default=None, metavar="ADDRESS",
                    help="load the PC server's databases and serve them without refreshing "
                         "(address saved to data/server.txt; used on every later start)")
    ap.add_argument("--live", action="store_true", help="refresh here even when data/server.txt names a PC")
    ap.add_argument("--copy-from", metavar="ADDRESS",
                    help="once: replace this computer's databases with another computer's (e.g. the Mac's, to set up "
                         "the PC server), then run as usual; the address is not saved")
    a = ap.parse_args()

    if a.copy_from:
        if a.serve:
            free_port(a.port)
        print(f"Copying the databases from {snapshot.base_url(a.copy_from)} (one time) ...")
        for m in snapshot.download(a.copy_from):  # an error stops here: nothing was replaced
            print("  " + m)
        a.live = True

    server = None if a.live else (a.from_pc or snapshot.saved_server())
    if a.from_pc == "" and not server:
        ap.error("--from-pc needs the PC's address the first time, e.g. --from-pc 192.168.1.50")
    if server:
        if a.serve:
            free_port(a.port)  # a local copy still running would hold the files being replaced
        print(f"Loading the PC server's databases from {snapshot.base_url(server)} ...")
        try:
            for m in snapshot.download(server):
                print("  " + m)
            print("Showing the PC's numbers; auto-refresh is off here "
                  "(the page's Refresh button would refresh this copy).")
        except Exception as e:  # noqa: BLE001
            print(f"\nCould NOT load them: {e}\n"
                  "Check that the site is running on the PC and that its address opens in this browser.\n"
                  "Showing THIS computer's own databases (not refreshed), which may differ from the PC's.")
        if a.from_pc:
            snapshot.SERVER_FILE.write_text(a.from_pc.strip() + "\n", encoding="utf-8")
        a.refresh_minutes = 0  # the PC refreshes; refreshing here would make the numbers differ
    elif a.sport == "nba":
        pipeline.run(sport="nba", game_day=a.game_day)
    else:
        con = db.connect()
        odds_only = a.odds_only and pipeline.has_history(con)  # first run always loads history
        con.close()
        pipeline.run(a.season, a.week, odds_only=odds_only, draft_group=a.draft_group)

    if a.serve:
        import uvicorn
        # Auto-refresh for both sports, each on its own schedule (fp/pipeline.py, "refresh schedule").
        os.environ["FP_REFRESH_MIN"] = str(a.refresh_minutes)
        if a.season and a.week:
            os.environ["FP_SEASON"], os.environ["FP_WEEK"] = str(a.season), str(a.week)
        free_port(a.port)
        print(f"\nSite: http://localhost:{a.port}   (Ctrl+C to stop)")
        if a.host == "0.0.0.0":
            print(f"Other computers at home: http://{lan_address()}:{a.port}")
        print()
        uvicorn.run("fp.api.app:app", host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
