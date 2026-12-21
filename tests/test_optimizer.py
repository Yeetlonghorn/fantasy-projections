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


def test_slot_lock_puts_a_receiver_in_flex_and_keeps_his_position_slots_full():
    wr = max((p for p in POOL if p["position"] == "WR"), key=lambda p: p["proj"])
    for lu in optimize(POOL, 3, slot_locks={wr["dk_player_id"]: "FLEX"}, seed=2, randomness=0.2):
        check_valid(lu)
        flex = [p for p in lu["players"] if p["slot"] == "FLEX"][0]
        assert flex["dk_player_id"] == wr["dk_player_id"]
        assert sum(1 for p in lu["players"] if p["slot"] == "WR") == 3


def test_slot_lock_in_own_position_keeps_him_out_of_flex():
    # the latest-kickoff RB would normally go to FLEX; locked at RB he must stay in an RB slot
    rbs = sorted((p for p in POOL if p["position"] == "RB"), key=lambda p: p["kickoff_utc"])
    late = rbs[-1]
    for lu in optimize(POOL, 3, slot_locks={late["dk_player_id"]: "RB"}, seed=4, randomness=0.3):
        check_valid(lu)
        slot = [p["slot"] for p in lu["players"] if p["dk_player_id"] == late["dk_player_id"]]
        assert slot == ["RB"]


def test_bad_slot_locks_are_refused():
    import pytest
    qb = next(p for p in POOL if p["position"] == "QB")
    wrs = [p for p in POOL if p["position"] == "WR"][:4]
    with pytest.raises(ValueError, match="cannot play FLEX"):
        optimize(POOL, 1, slot_locks={qb["dk_player_id"]: "FLEX"})
    with pytest.raises(ValueError, match="Too many players locked in WR"):
        optimize(POOL, 1, slot_locks={p["dk_player_id"]: "WR" for p in wrs})


def _nba_pool():
    rnd, pool, pid = random.Random(3), [], 1
    teams = ["AAA", "BBB", "CCC", "DDD"]
    for ti, t in enumerate(teams):
        for rp in ["PG/G/UTIL", "SG/G/UTIL", "SF/F/UTIL", "PF/F/UTIL", "C/UTIL", "PG/SG/G/UTIL", "SF/PF/F/UTIL"]:
            sal = rnd.randrange(3500, 10000, 100)
            pool.append({"dk_player_id": pid, "player_id": str(pid), "name": f"N{pid}", "position": rp.split("/")[0],
                         "roster_positions": rp, "salary": sal, "team": t, "opp": teams[ti ^ 1],
                         "game_id": f"g{ti // 2}", "tip_utc": f"2026-12-10T{19 + ti // 2}:00:00Z",
                         "proj": sal / 250 + rnd.random() * 5, "sd": 8.0})
            pid += 1
    return pool


def test_nba_slot_lock():
    import pytest
    from fp.optimizer.nba import optimize as nba_optimize
    pool = _nba_pool()
    combo = next(p for p in pool if p["roster_positions"] == "PG/SG/G/UTIL")
    for lu in nba_optimize(pool, 3, slot_locks={combo["dk_player_id"]: "UTIL"}, randomness=0.2, seed=1):
        got = {p["slot"]: p["dk_player_id"] for p in lu["players"]}
        assert got["UTIL"] == combo["dk_player_id"]
    with pytest.raises(ValueError, match="cannot play C"):
        nba_optimize(pool, 1, slot_locks={combo["dk_player_id"]: "C"})
    pgs = [p for p in pool if p["roster_positions"] == "PG/G/UTIL"][:2]
    with pytest.raises(ValueError, match="both locked in PG"):
        nba_optimize(pool, 1, slot_locks={p["dk_player_id"]: "PG" for p in pgs})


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
