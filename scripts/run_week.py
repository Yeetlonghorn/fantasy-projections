"""Run the whole weekly pipeline: ingest -> match IDs -> project -> (optionally) serve.

    python scripts/run_week.py --season 2026 --week 13            # full refresh + projections
    python scripts/run_week.py --season 2026 --week 13 --odds-only  # re-pull odds/injuries/salaries, re-project
    python scripts/run_week.py --season 2026 --week 13 --serve      # then start the site on :8000
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fp import db, ids  # noqa: E402
from fp.ingest import draftkings, espn, nflverse, rotowire, sleeper  # noqa: E402


def step(name, fn, *a, **k):
    t = time.time()
    try:
        out = fn(*a, **k)
        print(f"[ok]   {name}: {out if not isinstance(out, dict) else ''} ({time.time() - t:.1f}s)")
        return out
    except Exception as e:  # keep going: one broken source shouldn't kill the run
        print(f"[FAIL] {name}: {e!r}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--odds-only", action="store_true", help="skip slow history/player loads")
    ap.add_argument("--draft-group", type=int, default=None)
    ap.add_argument("--serve", action="store_true")
    a = ap.parse_args()

    con = db.connect()
    if not a.odds_only:
        step("sleeper players", sleeper.fetch_players, con)
        step("nflverse history", nflverse.fetch_weekly, con, [a.season - 1, a.season])
        step("espn schedule", espn.fetch_schedule, con, a.season, a.week)
    else:
        step("sleeper players/injuries", sleeper.fetch_players, con)
    step("draftkings salaries", draftkings.fetch_salaries, con, a.draft_group)
    step("rotowire props", rotowire.fetch_props, con, a.season, a.week)
    step("rotowire game lines", rotowire.fetch_game_lines, con, a.season, a.week)
    res = step("id matching", ids.resolve_all, con)
    if res:
        for t, r in res.items():
            print(f"       {t}: {r.get('matched')}/{r.get('total')}")

    from fp.model import project
    run_id = step("projections", project.run_projections, con, a.season, a.week)
    print(f"run_id={run_id}")

    if a.serve:
        subprocess.run([sys.executable, "-m", "uvicorn", "fp.api.app:app", "--host", "0.0.0.0", "--port", "8000"])


if __name__ == "__main__":
    main()
