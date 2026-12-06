"""Run the weekly pipeline and (optionally) serve the site.

    python scripts/run_week.py                      # current week (auto-detected), full refresh
    python scripts/run_week.py --odds-only          # fast: odds, injuries, salaries, re-project
    python scripts/run_week.py --serve              # refresh, then serve on http://localhost:8000
                                                    #   and auto-refresh odds every 30 minutes
    python scripts/run_week.py --season 2026 --week 13   # a specific week
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from fp import db, pipeline  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int)
    ap.add_argument("--week", type=int)
    ap.add_argument("--odds-only", action="store_true", help="skip the slow history download")
    ap.add_argument("--draft-group", type=int, default=None)
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other devices on your network")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--refresh-minutes", type=int, default=30, help="auto-refresh while serving (0 = off)")
    a = ap.parse_args()

    con = db.connect()
    odds_only = a.odds_only and pipeline.has_history(con)  # first run always loads history
    con.close()
    pipeline.run(a.season, a.week, odds_only=odds_only, draft_group=a.draft_group)

    if a.serve:
        import uvicorn
        os.environ["FP_REFRESH_MIN"] = str(a.refresh_minutes)
        if a.season and a.week:
            os.environ["FP_SEASON"], os.environ["FP_WEEK"] = str(a.season), str(a.week)
        print(f"\nSite: http://localhost:{a.port}   (Ctrl+C to stop)\n")
        uvicorn.run("fp.api.app:app", host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
