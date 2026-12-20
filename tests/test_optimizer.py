from __future__ import annotations

import random
import time
from collections import Counter

from fp.optimizer.dk import optimize, to_dk_csv

TEAMS = ["A", "B", "C", "D", "E", "F", "G", "H"]
GAMES = {t: (f"g{i//2}", TEAMS[i ^ 1]) for i, t in enumerate(TEAMS)}


def make_pool(seed=1):
    rnd = random.Random(seed)
    pool, pid = [], 1
    for t in TEAMS:
        gid, opp = GAMES[t]
        spec = [("QB", 2, "QB"), ("RB", 4, "RB/FLEX"), ("WR", 6, "WR/FLEX"), ("TE", 2, "TE/FLEX"), ("DST", 1, "DST")]
        for pos, cnt, rp in spec:
            for _ in range(cnt):
                sal = rnd.randrange(2500, 9000, 100) if pos != "DST" else rnd.randrange(2000, 3500, 100)
                pool.append(dict(dk_player_id=pid, player_id=str(pid), name=f"P{pid}", position=pos,
                                 roster_positions=rp, salary=sal, team=t, opp=opp, game_id=gid,
                                 proj=sal / 700 + rnd.random() * 4, sd=3.0, p90=0,
                                 kickoff_utc=f"2026-12-06T1{TEAMS.index(t)//2}:00:00Z"))
                pid += 1
    return pool


POOL = make_pool()
BY = {p["dk_player_id"]: p for p in POOL}


def check_valid(lu, qb_stack=1):
    ps = lu["players"]
    assert [p["slot"] for p in ps] == ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST"]
    assert len({p["dk_player_id"] for p in ps}) == 9
    assert sum(p["salary"] for p in ps) == lu["salary"] <= 50000
    pos = Counter(p["position"] for p in ps)
    assert pos["QB"] == 1 and pos["DST"] == 1 and 2 <= pos["RB"] <= 3 and 3 <= pos["WR"] <= 4 and 1 <= pos["TE"] <= 2
    for p in ps:
        if p["slot"] in ("RB", "WR", "TE", "QB", "DST"):
            assert p["position"] == p["slot"]
        else:
            assert p["position"] in ("RB", "WR", "TE")
    assert len({p["game_id"] for p in ps}) >= 2
    qb = ps[0]
    assert sum(1 for p in ps if p["position"] in ("WR", "TE") and p["team"] == qb["team"]) >= qb_stack
    dst = ps[8]
    assert not any(p["team"] == dst["opp"] for p in ps[:8])
    assert max(Counter(p["team"] for p in ps[:8]).values()) <= 4


def test_single_valid():
    lus = optimize(POOL, 1)
    assert len(lus) == 1
    check_valid(lus[0])


def test_multi_unique_and_exposure():
    lus = optimize(POOL, 10, min_unique=3, max_exposure=0.3, seed=1)
    assert len(lus) == 10
    sets = [{p["dk_player_id"] for p in lu["players"]} for lu in lus]
    for lu in lus:
        check_valid(lu)
    for i in range(10):
        for j in range(i):
            assert len(sets[i] - sets[j]) >= 3
    c = Counter(x for s in sets for x in s)
    assert max(c.values()) <= 3


def test_locks_excludes_and_overrides():
    best = optimize(POOL, 1)[0]
    ids = [p["dk_player_id"] for p in best["players"]]
    lus = optimize(POOL, 3, excludes=[ids[0]], locks=[ids[1]], exposures={ids[2]: (0, 0)})
    for lu in lus:
        got = {p["dk_player_id"] for p in lu["players"]}
        assert ids[0] not in got and ids[1] in got and ids[2] not in got


def test_stack_two_and_bring_back():
    for lu in optimize(POOL, 3, qb_stack=2, bring_back=1, randomness=0.2, seed=3):
        check_valid(lu, qb_stack=2)
        qb = lu["players"][0]
        assert any(p["team"] == qb["opp"] and p["position"] != "DST" for p in lu["players"][1:8])


def test_infeasible_returns_empty_or_partial():
    assert optimize(POOL, 2, locks=[1, 2]) == []  # two QBs locked


def test_speed_20_lineups():
    pool = make_pool(2)
    t = time.time()
    lus = optimize(pool, 20, min_unique=2, randomness=0.3, seed=0)
    assert len(lus) == 20 and time.time() - t < 30


def test_csv():
    lus = optimize(POOL, 2)
    lines = to_dk_csv(lus).strip().split("\n")
    assert lines[0] == "QB,RB,RB,WR,WR,WR,TE,FLEX,DST"
    assert len(lines) == 3 and all(len(l.split(",")) == 9 for l in lines)


def test_flex_gets_the_latest_kickoff_and_ties_keep_the_higher_projection_in_the_position_slot():
    from fp.optimizer.dk import _build
    def pl(i, pos, ko, proj):
        return dict(dk_player_id=i, name=f"P{i}", position=pos, salary=5000, proj=proj,
                    kickoff_utc=f"2026-12-06T{ko}:00:00Z")
    pool = [pl(0, "QB", 18, 20), pl(1, "RB", 18, 15), pl(2, "RB", 21, 10), pl(3, "RB", 13, 18),
            pl(4, "WR", 13, 12), pl(5, "WR", 13, 11), pl(6, "WR", 13, 10), pl(7, "TE", 13, 8), pl(8, "DST", 13, 5)]
    flex = [p for p in _build(pool, list(range(9)))["players"] if p["slot"] == "FLEX"]
    assert flex[0]["dk_player_id"] == 2  # latest RB
    pool[2]["kickoff_utc"] = pool[1]["kickoff_utc"]  # tie at 18:00: lower projection (10 < 15) goes to FLEX
    flex = [p for p in _build(pool, list(range(9)))["players"] if p["slot"] == "FLEX"]
    assert flex[0]["dk_player_id"] == 2

