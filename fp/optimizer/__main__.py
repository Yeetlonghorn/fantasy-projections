"""CLI: python -m fp.optimizer --run-id X --draft-group 157298 -n 20 --out data/exports/lineups.csv"""
from __future__ import annotations
import argparse
from pathlib import Path

from fp import db
from fp.optimizer.dk import load_pool, optimize, to_dk_csv


def main():
    ap = argparse.ArgumentParser(prog="fp.optimizer")
    ap.add_argument("--run-id", type=int, required=True)
    ap.add_argument("--draft-group", type=int, required=True)
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("--out", default="data/exports/lineups.csv")
    ap.add_argument("--lock", type=int, nargs="*", default=[])
    ap.add_argument("--exclude", type=int, nargs="*", default=[])
    ap.add_argument("--max-exposure", type=float, default=1.0)
    ap.add_argument("--min-unique", type=int, default=1)
    ap.add_argument("--qb-stack", type=int, default=1)
    ap.add_argument("--bring-back", type=int, default=0)
    ap.add_argument("--max-per-team", type=int, default=4)
    ap.add_argument("--min-salary", type=int, default=0)
    ap.add_argument("--randomness", type=float, default=0.0)
    ap.add_argument("--seed", type=int)
    a = ap.parse_args()
    con = db.connect()
    pool = load_pool(con, a.run_id, a.draft_group)
    print(f"pool: {len(pool)} players")
    lus = optimize(pool, a.n, locks=a.lock, excludes=a.exclude, max_exposure=a.max_exposure,
                   min_unique=a.min_unique, qb_stack=a.qb_stack, bring_back=a.bring_back,
                   max_per_team=a.max_per_team, min_salary=a.min_salary,
                   randomness=a.randomness, seed=a.seed)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_dk_csv(lus))
    for i, lu in enumerate(lus, 1):
        print(f"#{i} proj {lu['proj']:.1f} salary {lu['salary']}: " + ", ".join(p["name"] for p in lu["players"]))
    print(f"wrote {len(lus)} lineups to {out}")


if __name__ == "__main__":
    main()
