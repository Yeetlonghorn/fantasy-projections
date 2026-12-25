"""web/fast_solver.js against the server's optimizer (n=1, randomness=0): the same best total, never a broken rule.
Runs the page's own file in a browser, so it needs Playwright with Chromium; without it the tests are skipped."""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from fp.optimizer import dk, nba

JS = Path(__file__).resolve().parent.parent / "web" / "fast_solver.js"
TEAMS = ["A", "B", "C", "D", "E", "F", "G", "H"]
NBA_SLOTS = {"PG": "PG/G/UTIL", "SG": "SG/G/UTIL", "SF": "SF/F/UTIL", "PF": "PF/F/UTIL", "C": "C/UTIL", "PG/SG": "PG/SG/G/UTIL",
             "SG/SF": "SG/SF/G/F/UTIL", "SF/PF": "SF/PF/F/UTIL", "PF/C": "PF/C/F/UTIL"}


@pytest.fixture(scope="module")
def page():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except pw.Error:
            pytest.skip("no Chromium for Playwright")
        pg = browser.new_page()
        pg.add_script_tag(content=JS.read_text(encoding="utf-8"))
        yield pg
        browser.close()


def nfl_pool(seed, teams=8):
    rnd, pool = random.Random(seed), []
    for i, t in enumerate(TEAMS[:teams]):
        for pos, n in (("QB", 2), ("RB", 4), ("WR", 6), ("TE", 3), ("DST", 1)):
            for _ in range(n):
                sal = rnd.randrange(2000, 3800, 100) if pos == "DST" else rnd.randrange(2500, 9000, 100)
                pool.append(dict(position=pos, roster_positions=pos, salary=sal, team=t, opp=TEAMS[i ^ 1], game_id=f"g{i // 2}",
                                 kickoff_utc=f"2026-12-06T1{i // 2}:00:00Z", proj=round(max(0.0, sal / 700 + rnd.gauss(0, 4)), 4)))
    return [dict(p, dk_player_id=i + 1, name=f"P{i + 1}", sd=3.0) for i, p in enumerate(pool)]


def nba_pool(seed, teams=8):
    rnd, pool = random.Random(seed), []
    for i, t in enumerate(TEAMS[:teams]):
        for _ in range(12):
            pos, sal = rnd.choice(list(NBA_SLOTS)), rnd.randrange(3000, 11000, 100)
            pool.append(dict(position=pos, roster_positions=NBA_SLOTS[pos], salary=sal, team=t, opp=TEAMS[i ^ 1], game_id=f"g{i // 2}",
                             tip_utc=f"2026-12-06T1{i // 2}:00:00Z", proj=round(max(0.0, sal / 200 + rnd.gauss(0, 6)), 4)))
    return [dict(p, dk_player_id=i + 1, name=f"P{i + 1}", sd=5.0) for i, p in enumerate(pool)]


def js_players(sport, pool):
    """As web/fast_lineup.js hands them over."""
    out = []
    for p in pool:
        slots = [s for s in dict.fromkeys(nba.SLOTS) if s in p["roster_positions"].split("/")] if sport == "nba" else \
            [p["position"]] + (["FLEX"] if p["position"] in dk.SKILL else [])
        out.append({"id": p["dk_player_id"], "pos": p["position"], "slots": slots, "team": p["team"], "opp": p["opp"],
                    "game": p["game_id"], "salary": p["salary"], "proj": p["proj"], "name": p["name"],
                    "start": p.get("kickoff_utc") or p.get("tip_utc")})
    return out


def fast(page, sport, pool, *, locks=(), excludes=(), slot=None, min_salary=0, stack=0, bring=0, no_opp_dst=False):
    r = page.evaluate("""([sport, ps, o]) => { const t = performance.now(), opts = {...o, locks: new Set(o.locks)},
        r = fpFast.solve(sport, ps, opts); r.ms = performance.now() - t;
        if (r.players) { r.problems = fpFast.problems(sport, r.players, opts, o.games);
          r.seated = fpFast.order(sport, r.players, opts.slot).map(p => p.id); }
        return r; }""", [sport, js_players(sport, [p for p in pool if p["dk_player_id"] not in set(excludes)]),
                         {"locks": list(locks), "slot": {str(k): v for k, v in (slot or {}).items()}, "minSalary": min_salary,
                          "stack": stack, "bring": bring, "noOppDst": no_opp_dst,
                          "games": len({p["game_id"] for p in pool})}])
    return r


def compare(page, sport, pool, *, locks=(), excludes=(), slot=None, min_salary=0, stack=0, bring=0, no_opp_dst=False):
    more = {} if sport == "nba" else dict(qb_stack=stack, bring_back=bring, no_opp_dst=no_opp_dst)
    try:
        want = (nba if sport == "nba" else dk).optimize(pool, 1, locks=locks, excludes=excludes, slot_locks=slot, min_salary=min_salary, **more)
    except ValueError:
        want = []
    got = fast(page, sport, pool, locks=locks, excludes=excludes, slot=slot, min_salary=min_salary, stack=stack, bring=bring,
               no_opp_dst=no_opp_dst)
    if not want:
        assert got.get("why"), got
        return got
    assert got.get("players"), (got, want[0]["proj"])
    assert got["proj"] == pytest.approx(want[0]["proj"], abs=2e-4 + 1e-6 * want[0]["proj"]) and not got["problems"]
    ids = [p["id"] for p in got["players"]]
    assert set(locks) | set(slot or {}) <= set(ids) and not set(excludes) & set(ids) and len(set(ids)) == len(ids)
    theirs = [p["dk_player_id"] for p in want[0]["players"]]
    if set(ids) == set(theirs) and sport == "nba":     # the same players: the same slots too (G and F may trade places)
        assert got["seated"][:5] + got["seated"][7:] == theirs[:5] + theirs[7:] and set(got["seated"][5:7]) == set(theirs[5:7])
    slots = (nba if sport == "nba" else dk).SLOTS
    where = {pid: s for pid, s in zip(got["seated"], slots)}
    assert all(where[k] == v for k, v in (slot or {}).items())
    return got


def choice(rnd, pool, k):
    return [p["dk_player_id"] for p in rnd.sample(pool, k)]


@pytest.mark.parametrize("seed", range(12))
def test_nfl_matches_the_server(page, seed):
    rnd = random.Random(seed)
    pool = nfl_pool(seed, rnd.choice([4, 6, 8]))
    compare(page, "nfl", pool)
    locks = choice(rnd, pool, rnd.randrange(0, 3))
    rest = [p for p in pool if p["dk_player_id"] not in locks]
    compare(page, "nfl", pool, locks=locks, excludes=choice(rnd, rest, 15), no_opp_dst=seed % 2 == 0,
            stack=seed % 4, bring=seed % 3, min_salary=[0, 49500, 50000][seed % 3])
    flex = rnd.choice([p for p in pool if p["position"] in dk.SKILL])
    compare(page, "nfl", pool, slot={flex["dk_player_id"]: "FLEX"}, excludes=choice(rnd, [p for p in pool if p is not flex], 20))


@pytest.mark.parametrize("seed", range(12))
def test_nba_matches_the_server(page, seed):
    rnd = random.Random(seed)
    pool = nba_pool(seed, rnd.choice([4, 6, 8]))
    compare(page, "nba", pool)
    locks = choice(rnd, pool, rnd.randrange(0, 4))
    rest = [p for p in pool if p["dk_player_id"] not in locks]
    compare(page, "nba", pool, locks=locks, excludes=choice(rnd, rest, 15), min_salary=[0, 49500, 50000][seed % 3])
    who = rnd.choice(pool)
    slot = rnd.choice(who["roster_positions"].split("/"))
    compare(page, "nba", pool, slot={who["dk_player_id"]: slot}, excludes=choice(rnd, [p for p in pool if p is not who], 20))


def test_team_and_game_rules_when_they_bite(page):
    """One loaded team, then one loaded game: the plain best lineup is not allowed and the next legal one is found."""
    pool = nfl_pool(3)
    for p in pool:
        p["proj"] += 12 if p["team"] == "A" else 0
    got = compare(page, "nfl", pool)
    assert sum(p["team"] == "A" and p["pos"] != "DST" for p in got["players"]) == 4
    two = nba_pool(5, 4)
    for p in two:
        p["proj"] += 25 if p["game_id"] == "g0" else 0
        p["salary"] = 3000 + p["salary"] % 2000 // 100 * 100
    got = compare(page, "nba", two)
    assert sum(p["game"] == "g1" for p in got["players"]) == 1


def test_only_one_game_left_is_no_lineup(page):
    """DraftKings wants two games: with one left after the excludes the server builds nothing, and so does the page."""
    for sport, pool in (("nfl", nfl_pool(2)), ("nba", nba_pool(2))):
        assert "why" in compare(page, sport, pool, excludes=[p["dk_player_id"] for p in pool if p["game_id"] != "g0"])


def test_locks_that_cannot_work_are_said(page):
    pool = nfl_pool(1)
    qbs = [p["dk_player_id"] for p in pool if p["position"] == "QB"][:2]
    assert fast(page, "nfl", pool, locks=qbs)["why"] == "Your locked players do not fit one lineup."
    dear = sorted((p for p in nba_pool(1)), key=lambda p: -p["salary"])
    big = nba_pool(1)
    assert "why" in fast(page, "nba", big, locks=[p["dk_player_id"] for p in dear[:6]])


def test_best_single_swap(page):
    """Against trying every swap: the biggest gain that keeps the lineup legal, and never a locked player."""
    pool = nfl_pool(7)
    base = dk.optimize(pool, 1, excludes=[p["dk_player_id"] for p in pool if p["proj"] > 9], qb_stack=0, no_opp_dst=False)[0]
    ids = [p["dk_player_id"] for p in base["players"]]
    keep = ids[0]
    got = page.evaluate("""([ps, ids, keep]) => { const by = new Map(ps.map(p => [p.id, p]));
        const s = fpFast.bestSwap("nfl", ids.map(i => by.get(i)), ps, {locks: new Set([keep]), slot: {}}); return s && [s.out.id, s.in.id, s.gain]; }""",
                        [js_players("nfl", pool), ids, keep])
    by, best = {p["dk_player_id"]: p for p in pool}, 0.0
    for o in ids:
        for p in pool:
            if o == keep or p["dk_player_id"] in ids:
                continue
            forced = [i for i in ids if i != o] + [p["dk_player_id"]]
            if sum(by[i]["salary"] for i in forced) <= 50000 and p["proj"] - by[o]["proj"] > best and dk.optimize(
                    [by[i] for i in forced], 1, locks=forced, qb_stack=0, no_opp_dst=False):
                best = p["proj"] - by[o]["proj"]
    assert got[0] != keep and got[2] == pytest.approx(best)


@pytest.mark.parametrize("seed", range(4))
def test_nba_matches_the_server_with_questionable_players(page, tmp_path, seed):
    """From the database on: the pool the page gets already holds the lowered points (ADR 0042), so both build from them."""
    from fp import nba_db
    con = nba_db.connect(tmp_path / "nba.db")
    con.execute("INSERT INTO projection_runs (run_id, game_day, created_at, settings) VALUES (1, '2026-12-06', 'x', ?)",
                ('{"questionable_share": 0.63}',))
    for i, p in enumerate(nba_pool(seed)):
        con.execute("INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, roster_positions, salary, team,"
                    " opp, game_id, tip_utc, fetched_at) VALUES (1,?,?,?,?,?,?,?,?,?,?,'x')",
                    (p["dk_player_id"], p["name"], p["name"], p["position"], p["roster_positions"], p["salary"], p["team"], p["opp"],
                     p["game_id"], p["tip_utc"]))
        con.execute("INSERT INTO fp_projections (run_id, player_id, scoring, name, team, mean, status) VALUES (1,?,'dk',?,?,?,?)",
                    (p["name"], p["name"], p["team"], p["proj"], "QUES" if i % 3 == 0 else None))
    pool, _ = nba.load_pool(con, 1, 1)
    con.close()
    assert any(p["play_share"] for p in pool)
    full = [dict(p, proj=p["full_proj"]) for p in pool]
    assert compare(page, "nba", pool)["proj"] < compare(page, "nba", full)["proj"]
    tagged = next(p["dk_player_id"] for p in pool if p["play_share"])
    compare(page, "nba", pool, locks=[tagged])
