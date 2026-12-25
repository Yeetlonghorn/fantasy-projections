"""Ownership per contest type (ADR 0030, 0035): the field simulation, late swap, saved predictions, contest matching, scoring."""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from fp import db, nba_db
from fp.dfs import field, ownership, ownership_job
from fp.dfs import ownership_tuning as tuning
from fp.dfs import settings as field_settings

LOCK = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)      # 7pm ET on the 18th
LATE = LOCK + timedelta(hours=2)
POS = ["PG", "SG", "SF", "PF", "C"]
FLEX = {"PG": "PG/G/UTIL", "SG": "SG/G/UTIL", "SF": "SF/F/UTIL", "PF": "PF/F/UTIL", "C": "C/UTIL"}


def nba_players(n=40, seed=3):
    """Two early games and two late ones; projections roughly follow salary."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        g = i % 4
        sal = int(rng.integers(30, 100)) * 100
        out.append({"dk_player_id": 1000 + i, "name": f"Player {chr(65 + i % 26)}{'x' * (i // 26)}", "team": f"T{g}",
                    "position": POS[(i // 4) % 5], "roster_positions": FLEX[POS[(i // 4) % 5]], "salary": sal,
                    "game_id": f"g{g}", "start": ownership._iso(LOCK if g < 2 else LATE),
                    "proj": sal / 210 + float(rng.normal(0, 3)), "sd": 9.0, "market_share": 1.0, "out": False})
    return out


def by_id(players):
    return {p["dk_player_id"]: p for p in players}


def check_legal(sport, players, lineups):
    P = by_id(players)
    for lu in lineups:
        assert len(set(lu)) == len(field.SLOTS[sport]) == len(lu)
        assert sum(P[d]["salary"] for d in lu) <= 50000
        assert len({P[d]["game_id"] for d in lu}) >= 2
        assert all(s in field.slots_for(sport, P[d]) for s, d in zip(field.SLOTS[sport], lu))


# --------------------------------------------------------------------------- building lineups
def test_the_best_lineup_is_really_the_best():
    """Against every combination of a pool small enough to try them all."""
    P = nba_players(13)
    for i, pos in enumerate(["PG/SG/G/UTIL", "SF/PF/F/UTIL", "C/UTIL", "PG/G/UTIL"]):
        P[i]["roster_positions"] = pos
    score = np.array([p["proj"] for p in P])
    sal = np.array([float(p["salary"]) for p in P])
    elig = [field.slots_for("nba", p) for p in P]
    got = field.best_lineup("nba", score, sal, elig, [p["game_id"] for p in P], np.ones(13, bool),
                            field.SLOTS["nba"], 50000, set())
    best = 0.0
    for c in itertools.combinations(range(13), 8):
        if sal[list(c)].sum() <= 50000 and score[list(c)].sum() > best:
            try:
                field.seat(list(c), elig, [""] * 13, field.SLOTS["nba"])
            except ValueError:
                continue
            best = score[list(c)].sum()
    assert got is not None and score[got].sum() == pytest.approx(best)


@pytest.mark.parametrize("n", [40, 160])
def test_same_best_lineup_as_the_site_optimizer(n):
    from fp.optimizer import nba
    P = nba_players(n)
    lu = field.simulate("nba", P, {"noise": 0.0}, 1)[0]
    check_legal("nba", P, [lu])
    site = nba.optimize([dict(p, opp="", tip_utc=p["start"]) for p in P], 1)[0]
    assert sum(by_id(P)[d]["proj"] for d in lu) == pytest.approx(site["proj"], abs=1e-3)


def test_nfl_lineups_are_legal_and_match_the_site_optimizer():
    from fp.optimizer import dk
    rng = np.random.default_rng(5)
    P = []
    for i, (pos, k) in enumerate((p, k) for p, m in (("QB", 6), ("RB", 14), ("WR", 20), ("TE", 9), ("DST", 6))
                                 for k in range(m)):
        P.append({"dk_player_id": i, "name": f"n{i}", "team": f"T{k % 4}", "opp": f"T{(k % 4) ^ 1}", "position": pos,
                  "roster_positions": pos, "salary": int(rng.integers(28, 85)) * 100, "game_id": f"g{k % 4 // 2}",
                  "start": ownership._iso(LOCK), "proj": float(rng.uniform(4, 22)), "sd": 6.0})
    check_legal("nfl", P, field.simulate("nfl", P, {"noise": 0.4}, 15))
    lu = field.simulate("nfl", P, {"noise": 0.0}, 1)[0]
    site = dk.optimize(P, 1, qb_stack=0, no_opp_dst=False, max_per_team=9)[0]
    assert sum(P[d]["proj"] for d in lu) == pytest.approx(site["proj"], abs=1e-3)


def test_a_lineup_never_comes_from_one_game():
    P = nba_players(40)
    for p in P:
        p["proj"] += 60 if p["game_id"] == "g0" else 0
        p["salary"] = 5000
    check_legal("nba", P, field.simulate("nba", P, {"noise": 0.0}, 1))


def test_same_slate_same_lineups_and_only_players_with_a_projection():
    P = nba_players()
    P[0].update(proj=None)
    P[1].update(proj=90.0, salary=3000, out=True)
    a = field.simulate("nba", P, {"noise": 0.3}, 12, seed=7)
    assert a == field.simulate("nba", list(reversed(P)), {"noise": 0.3}, 12, seed=7)
    assert not {1000, 1001} & {d for lu in a for d in lu}
    check_legal("nba", P, a)
    own = field.ownership(a)
    assert sum(own.values()) == pytest.approx(800)


def test_the_field_believes_less_of_a_projection_no_market_backs():
    P = nba_players()
    P[5].update(proj=40.0, salary=3500, market_share=0.0)
    d = P[5]["dk_player_id"]
    full = field.ownership(field.simulate("nba", P, {"noise": 0.2, "fill_trust": 1.0}, 20))
    half = field.ownership(field.simulate("nba", P, {"noise": 0.2, "fill_trust": 0.4}, 20))
    assert full[d] > 90 and half.get(d, 0) < 50


# --------------------------------------------------------------------------- late swap
def _locked(share, change):
    P = nba_players()
    before = field.simulate("nba", P, {"noise": 0.4}, 40, seed=1)
    started = {p["dk_player_id"] for p in P if p["start"] == ownership._iso(LOCK)}
    change(P, before)
    after = field.simulate("nba", P, {"noise": 0.4, "swap_share": share}, 40, seed=1, lineups=before, started=started)
    return P, before, after, started


def test_after_lock_started_players_stay_in_their_slots():
    def news(P, before):
        for p in P:
            if p["start"] == ownership._iso(LATE):
                p["proj"] = max(1.0, 60 - p["proj"])
            else:
                p["proj"] = 99.0      # must not matter any more
    P, before, after, started = _locked(1.0, news)
    check_legal("nba", P, after)
    assert after != before
    for a, b in zip(before, after):
        assert all(y == x for x, y in zip(a, b) if x in started)
        assert not [y for x, y in zip(a, b) if x not in started and y in started]


def test_a_ruled_out_late_player_is_always_swapped_and_others_keep_their_lineup():
    hit = {}

    def news(P, before):
        late = [d for lu in before for d in lu if by_id(P)[d]["start"] == ownership._iso(LATE)]
        hit["d"] = max(set(late), key=late.count)
        by_id(P)[hit["d"]]["out"] = True
    P, before, after, _ = _locked(0.0, news)
    had = [hit["d"] in lu for lu in before]
    assert any(had) and not all(had)
    assert not any(hit["d"] in lu for lu in after)
    assert [a == b for a, b in zip(before, after)] == [not h for h in had]


def test_a_ruled_out_early_player_stays_in_the_lineup():
    def news(P, before):
        early = next(d for d in before[0] if by_id(P)[d]["start"] == ownership._iso(LOCK))
        by_id(P)[early].update(out=True, proj=0.0)
    _, before, after, _ = _locked(0.0, news)
    assert before == after


# --------------------------------------------------------------------------- baseline
def test_baseline_fills_whole_lineups_and_likes_value():
    P = nba_players()
    b = field.baseline("nba", P, 0.4)
    assert sum(b.values()) == pytest.approx(800) and max(b.values()) <= 100
    P[3]["proj"] += 15
    assert field.baseline("nba", P, 0.4)[P[3]["dk_player_id"]] > b[P[3]["dk_player_id"]]
    P[3]["out"] = True
    assert P[3]["dk_player_id"] not in field.baseline("nba", P, 0.4)


def test_after_lock_the_baseline_still_adds_up_to_full_lineups():
    P = nba_players()
    before = field.baseline("nba", P, 0.4)
    kept = {p["dk_player_id"]: before[p["dk_player_id"]] for p in P if p["start"] == ownership._iso(LOCK)}
    for p in P:
        p["proj"] += 9 if p["dk_player_id"] % 3 else -3
    after = field.baseline("nba", P, 0.4, kept)
    assert sum(after.values()) == pytest.approx(800)
    assert all(after[d] == v for d, v in kept.items())
    assert any(after[d] != before[d] for d in after if d not in kept)


# --------------------------------------------------------------------------- saved predictions
@pytest.fixture()
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    yield c
    c.close()


def add_slate(con, P, gid=77):
    con.execute("INSERT INTO dk_slates (draft_group_id, game_day, label, source, games, start_utc, fetched_at)"
                " VALUES (?, '2026-12-18', 'Main', 'lobby', 4, ?, 'x')", (gid, ownership._iso(LOCK)))
    con.executemany("INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, roster_positions,"
                    " salary, team, game_id, game_day, tip_utc, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,'2026-12-18',?,'x')",
                    [(gid, p["dk_player_id"], str(p["dk_player_id"]), p["name"], p["position"], p["roster_positions"],
                      p["salary"], p["team"], p["game_id"], p["start"]) for p in P])
    con.commit()


def add_run(con, P, when):
    rid = con.execute("INSERT INTO projection_runs (game_day, created_at) VALUES ('2026-12-18', ?)",
                      (ownership._iso(when),)).lastrowid
    con.executemany("INSERT INTO fp_projections (run_id, player_id, scoring, name, team, mean, sd, market_share, status)"
                    " VALUES (?,?,'dk',?,?,?,?,?,?)",
                    [(rid, str(p["dk_player_id"]), p["name"], p["team"], p["proj"], p["sd"], p["market_share"],
                      "OUT" if p["out"] else None) for p in P if p["proj"] is not None])
    con.commit()
    return rid


def test_every_update_is_saved_and_a_started_player_keeps_his_number(con):
    P = nba_players()
    P[0]["proj"] = None
    add_slate(con, P)
    t1, t2, t3 = LOCK - timedelta(hours=3), LOCK - timedelta(minutes=5), LATE - timedelta(minutes=5)
    assert ownership.update_slate(con, "nba", 77, t1, 20) is None          # no projections yet
    add_run(con, P, t1)
    assert ownership.update_slate(con, "nba", 77, t1, 20)
    assert ownership.update_slate(con, "nba", 77, t1, 20) is None          # same projections: nothing new
    for p in P:
        p["proj"] = p["proj"] and p["proj"] + (4 if p["dk_player_id"] % 3 else -4)
    add_run(con, P, t2)
    assert ownership.update_slate(con, "nba", 77, t2, 20)
    at_lock = ownership.latest(con, 77)
    assert P[0]["dk_player_id"] not in at_lock["own"]                       # no projection: no number
    late = [p for p in P if p["start"] == ownership._iso(LATE)]
    top = max(late, key=lambda p: at_lock["own"].get(p["dk_player_id"], 0))
    top["out"] = True
    add_run(con, P, t3)
    assert ownership.update_slate(con, "nba", 77, t3, 20)
    got = ownership.at_lock_and_final(con, 77)
    assert got["lock"]["own"] == pytest.approx(at_lock["own"])
    for p in P:
        if p not in late:
            for k in ("own", "base"):
                assert got["final"][k].get(p["dk_player_id"]) == got["lock"][k].get(p["dk_player_id"])
    assert got["lock"]["own"][top["dk_player_id"]] > 0 and top["dk_player_id"] not in got["final"]["own"]
    assert con.execute("SELECT COUNT(*) FROM ownership_runs").fetchone()[0] == 3
    assert con.execute("SELECT COUNT(*) FROM ownership_lineups").fetchone()[0] == 1
    add_run(con, P, LATE)
    assert ownership.update_slate(con, "nba", 77, LATE, 20) is None        # every game has started


def test_a_slate_first_seen_after_lock_gets_no_numbers(con):
    P = nba_players()
    add_slate(con, P)
    add_run(con, P, LOCK - timedelta(hours=1))
    assert ownership.update_slate(con, "nba", 77, LOCK + timedelta(minutes=1), 20) is None
    assert ownership.at_lock_and_final(con, 77) is None


def test_due_slates_lock_today_and_still_have_a_game_to_start(con):
    add_slate(con, nba_players())
    assert ownership.due(con, "nba", LOCK - timedelta(hours=8)) == [77]
    assert ownership.due(con, "nba", LATE - timedelta(minutes=1)) == [77]
    assert ownership.due(con, "nba", LATE) == []
    assert ownership.due(con, "nba", LOCK - timedelta(hours=26)) == []
    con.execute("UPDATE dk_salaries SET game_id='g0'")                     # a one-game Showdown
    assert ownership.due(con, "nba", LOCK - timedelta(hours=8)) == []


def test_a_slate_over_several_days_keeps_updating_after_its_first_day(con):
    P = nba_players()
    for p in P:
        if p["start"] == ownership._iso(LATE):
            p["start"] = ownership._iso(LOCK + timedelta(days=3))
    add_slate(con, P)
    two_days_on = LOCK + timedelta(days=2)
    assert ownership.due(con, "nba", two_days_on) == []                    # never simulated before lock: too late
    add_run(con, P, LOCK - timedelta(hours=1))
    ownership.update_slate(con, "nba", 77, LOCK - timedelta(hours=1), 20)
    assert ownership.due(con, "nba", two_days_on) == [77]
    assert ownership.due(con, "nba", LOCK + timedelta(days=3)) == []


def test_old_databases_get_the_ownership_tables(tmp_path):
    for m in (db, nba_db):
        c = m.connect(tmp_path / (m.__name__ + ".db"))
        assert c.execute("SELECT COUNT(*) FROM ownership_runs").fetchone()[0] == 0
        c.close()


# --------------------------------------------------------------------------- scoring and fitting
def test_contests_match_their_slate_and_score_missing_players(tmp_path, con):
    f = db.connect(tmp_path / "fp.db")
    P = nba_players()
    P[0]["proj"] = None
    add_slate(con, P)
    add_run(con, P, LOCK - timedelta(minutes=5))
    for key, name, when in (("1", "NBA $3 Double Up", "2026-12-18 19:00:00"), ("2", "NBA $5 Shot", "2026-12-18 19:00:00"),
                            ("3", "NBA $1 Double Up", "2026-12-18 21:00:00")):
        f.execute("INSERT INTO dk_entries (entry_key, contest_key, sport, game_type, contest_name, contest_date,"
                  " winnings_cash, winnings_ticket, entry_fee, imported_at) VALUES (?,?,'nba','Classic',?,?,0,0,1,'x')",
                  ("e" + key, key, name, when))
        f.execute("INSERT INTO dk_contest_results (contest_key, sport, n_entries, imported_at) VALUES (?,'nba',62,'x')", (key,))
        f.executemany("INSERT INTO dk_contest_players (contest_key, name, roster_position, pct_drafted, fpts)"
                      " VALUES (?,?,?,?,0)", [(key, P[0]["name"], "PG", 30.0), (key, P[0]["name"], "UTIL", 10.0),
                                              (key, P[1]["name"], "PG", 50.0)])
    data, skipped = tuning.load(f, con)
    f.close()
    assert [d["contest_key"] for d in data] == ["1"] and len(skipped) == 2
    t = dict(data[0]["target"])
    assert t[P[0]["dk_player_id"]] == 40.0 and len(t) == len(P)           # drafted without a projection: scored
    assert tuning.average_miss({}, data[0]["target"]) == pytest.approx(90 / len(P))
    assert [s[0] for s in data[0]["steps"]] == [LOCK - timedelta(seconds=1), LATE - timedelta(seconds=1)]


def test_held_out_settings_never_see_their_own_slate():
    losses = {0: {0: 0.0, 1: 9.0}, 1: {0: 5.0, 1: 1.0}, 2: {0: 5.0, 1: 1.0}}
    assert tuning.leave_one_out(losses, lambda s: "all")[0] == 1            # slate 0 alone prefers setting 0


def test_slates_that_share_games_are_held_out_together():
    losses = {0: {0: 0.0, 1: 9.0}, 1: {0: 0.0, 1: 9.0}, 2: {0: 5.0, 1: 1.0}}
    apart = tuning.leave_one_out(losses, lambda s: "all")
    together = tuning.leave_one_out(losses, lambda s: "all", lambda a, b: {a, b} == {0, 1})
    assert (apart[0], together[0]) == (0, 1)


def test_the_swap_share_is_fitted_without_the_slate_it_is_judged_on():
    """Slate 0's share may only use the others' misses under the settings fitted without slate 0."""
    chosen = {0: 7, 1: 8, 2: 8}
    miss = {(i, g): {0: 5.0, 1: 5.0} for i in range(3) for g in (7, 8)}
    miss[(1, 7)] = miss[(2, 7)] = {0: 9.0, 1: 1.0}
    miss[(1, 8)] = miss[(2, 8)] = {0: 1.0, 1: 9.0}
    assert tuning.held_out_swaps(chosen, miss, lambda s: "all", lambda a, b: False)[0] == 1


def test_a_group_starts_at_the_shared_settings_and_moves_with_its_own_slates():
    losses = {i: {0: 2.0, 1: 1.0} for i in range(20)}                       # the sport prefers setting 1
    losses.update({i: {0: 1.0, 1: 1.6} for i in range(20, 32)})             # this group prefers setting 0
    assert tuning.pick(losses, [20], list(losses)) == 1
    assert tuning.pick(losses, list(range(20, 32)), list(losses)) == 0


# --------------------------------------------------------------------------- background job
def test_the_job_runs_once_more_when_asked_while_running(monkeypatch):
    import threading
    calls, go, done = [], threading.Event(), threading.Event()

    def run(sport, gid=None):
        calls.append(sport)
        if len(calls) == 1:
            go.wait(5)
            raise RuntimeError("boom")      # a failure must not stop the next one
        done.set()
    monkeypatch.setattr(ownership_job, "_run", run)
    assert ownership_job.start("nba") is True
    assert ownership_job.start("nba") is False and ownership_job.start("nba") is False
    go.set()
    assert done.wait(5) and calls == ["nba", "nba"]


def test_a_refresh_starts_the_job_only_when_it_made_projections(monkeypatch):
    from fp import pipeline
    from fp.api import app as app_mod
    calls = []
    monkeypatch.setattr(ownership_job, "start", calls.append)
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: None)
    app_mod._refresh(sport="nba")
    assert calls == []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: 5)
    app_mod._refresh(sport="nba")
    app_mod._refresh(odds_only=False)
    assert calls == ["nba", "nfl"]


def test_a_slate_asked_for_waits_its_turn_and_a_failure_is_remembered(monkeypatch):
    import threading
    calls, go = [], threading.Event()

    def run(sport, gid=None):
        calls.append(gid)
        go.wait(5)
        if gid == 77 and calls.count(77) == 1:
            raise RuntimeError("boom")
    monkeypatch.setattr(ownership_job, "_run", run)
    assert ownership_job.start("nba") is True
    assert ownership_job.start("nba", 77) is False and ownership_job.start("nba", 77) is False   # asked for once
    worker = next(t for t in threading.enumerate() if t.name == "ownership-nba")
    assert ownership_job.pending("nba") == [None, 77] and ownership_job.pending("nfl") == []
    go.set()
    worker.join(5)
    assert calls == [None, 77] and ownership_job.pending("nba") == [] and ownership_job.failed("nba", 77)
    ownership_job.start("nba", 77)
    for t in threading.enumerate():
        if t.name == "ownership-nba":
            t.join(5)
    assert not ownership_job.failed("nba", 77)


# --------------------------------------------------------------------------- what the optimizer pages show
def test_the_page_gets_the_newest_numbers_and_whether_they_can_be_updated(con):
    P = nba_players()
    P[0]["proj"] = None
    add_slate(con, P)
    early = LOCK - timedelta(hours=30)          # a slate for another day can be calculated too
    assert ownership.view(con, "nba", 77, early)["reason"] == "No projections for this slate yet."
    add_run(con, P, early)
    v = ownership.view(con, "nba", 77, early)
    assert v == {"own": {}, "created_at": None, "can_update": True, "reason": None, "guess": False}
    ownership.update_slate(con, "nba", 77, early, n=20)
    v = ownership.view(con, "nba", 77, early)
    assert not v["can_update"] and v["created_at"] == ownership._iso(early)
    assert P[0]["dk_player_id"] not in v["own"]                      # no projection, no number
    assert sum(v["own"].values()) == pytest.approx(800, abs=3)
    add_run(con, P, early + timedelta(hours=1))
    assert ownership.view(con, "nba", 77, early + timedelta(hours=2))["can_update"]
    done = ownership.view(con, "nba", 77, LOCK + timedelta(days=1))  # over: the numbers stay, nothing to update
    assert done["own"] == v["own"] and not done["can_update"]


def test_the_page_says_why_a_slate_has_no_ownership(con):
    P = nba_players()
    add_slate(con, P)
    add_run(con, P, LOCK - timedelta(hours=1))
    late = ownership.view(con, "nba", 77, LOCK + timedelta(minutes=1))
    assert not late["can_update"] and "started before" in late["reason"]
    one = [p for p in P if p["game_id"] == P[0]["game_id"]]
    add_slate(con, one, gid=78)
    single = ownership.view(con, "nba", 78, LOCK - timedelta(minutes=1))
    assert not single["can_update"] and "two or more games" in single["reason"]
    assert ownership.view(con, "nba", 999, LOCK)["reason"] == "This slate has no start times."


def test_ownership_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from fp.api import app as app_mod
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    soon = datetime.now(timezone.utc) + timedelta(days=2)
    P = [dict(p, start=ownership._iso(soon)) for p in nba_players()]
    c = nba_db.connect()
    add_slate(c, P)
    add_run(c, P, datetime.now(timezone.utc) - timedelta(hours=1))
    asked = []
    monkeypatch.setattr(ownership_job, "start", lambda sport, gid=None: asked.append((sport, gid)))
    api, q = TestClient(app_mod.app), {"sport": "nba", "draft_group_id": 77}
    r = api.get("/api/ownership", params=q).json()
    assert r["can_update"] and not r["running"] and r["problem"] is None and r["own"] == {}
    assert api.post("/api/ownership", json=q).status_code == 200 and asked == [("nba", 77)]
    monkeypatch.setattr(ownership_job, "pending", lambda sport: [77])
    assert api.get("/api/ownership", params=q).json()["running"]
    monkeypatch.setattr(ownership_job, "pending", lambda sport: [None])      # the after-refresh job: today's slates only
    assert not api.get("/api/ownership", params=q).json()["running"]
    ownership.update_slate(c, "nba", 77, n=20)
    c.close()
    r = api.get("/api/ownership", params=q).json()
    assert r["own"] and not r["can_update"]
    assert api.post("/api/ownership", json=q).status_code == 200 and len(asked) == 1     # nothing new to work out
    assert api.post("/api/ownership", json=dict(q, draft_group_id=5)).status_code == 422
    assert api.get("/api/ownership", params=dict(q, sport="mlb")).status_code >= 400
    assert (r["contest"], r["guess"], len(r["contests"])) == ("double_up", False, 5)
    g = api.get("/api/ownership", params=dict(q, contest="gpp_20")).json()       # only double-ups were worked out
    assert g["own"] == {} and g["can_update"] and g["guess"] and g["contest"] == "gpp_20"
    assert api.post("/api/ownership", json=dict(q, contest="gpp_20")).status_code == 200 and len(asked) == 2
    assert api.get("/api/ownership", params=dict(q, contest="nope")).status_code == 422


def test_one_slate_from_the_command_line(monkeypatch, con, capsys):
    monkeypatch.setattr(ownership, "_connect", lambda sport: con)
    asked = []
    monkeypatch.setattr(ownership, "update_slate", lambda c, sport, gid, contest: asked.append((gid, contest)))
    monkeypatch.setattr(ownership, "view", lambda c, sport, gid, contest: {"can_update": True})
    with pytest.raises(SystemExit):
        ownership.main(["nba", "77"])       # still not done afterwards = a failure, not a quiet success
    assert asked == [(77, c) for c in field_settings.CONTESTS]


# --------------------------------------------------------------------------- contest types (ADR 0035)
GPPS = [c for c in field_settings.CONTESTS if c not in field_settings.DOUBLE_UPS]


def test_each_contest_type_has_its_own_numbers(con, monkeypatch):
    monkeypatch.setattr(ownership, "due", lambda c, sport: [77])
    P = nba_players()
    add_slate(con, P)
    now = datetime.now(timezone.utc)
    for t in ("dk_salaries", "dk_slates"):      # the slate starts tomorrow, whatever day the test runs
        col = "tip_utc" if t == "dk_salaries" else "start_utc"
        con.execute(f"UPDATE {t} SET {col}=?", (ownership._iso(now + timedelta(days=1)),))
    add_run(con, P, now - timedelta(minutes=5))
    order = []
    real = ownership.update_slate
    monkeypatch.setattr(ownership, "update_slate",
                        lambda c, s, g, contest: order.append(contest) or real(c, s, g, n=60, contest=contest))
    assert ownership.update_due(con, "nba") == 5 and order[:2] == ["double_up", "double_up_multi"]
    views = {c: ownership.view(con, "nba", 77, contest=c) for c in field_settings.CONTESTS}
    assert not any(v["can_update"] for v in views.values())
    assert [v["guess"] for v in views.values()] == [False, False, True, True, True]
    top5 = [sum(sorted(views[c]["own"].values())[-5:]) for c in ["double_up"] + GPPS]
    assert top5 == sorted(top5, reverse=True) and top5[0] > top5[-1] + 20   # more entries each = less crowded
    assert all(sum(v["own"].values()) == pytest.approx(800, abs=3) for v in views.values())


def test_a_gpp_late_swaps_from_its_own_lineups(con):
    P = nba_players()
    add_slate(con, P)
    add_run(con, P, LOCK - timedelta(hours=1))
    for c in ("double_up", "gpp_150"):
        ownership.update_slate(con, "nba", 77, LOCK - timedelta(hours=1), 20, c)
    before = {c: ownership.latest(con, 77, c) for c in ("double_up", "gpp_150")}
    assert before["double_up"]["lineups"] != before["gpp_150"]["lineups"]
    add_run(con, P, LOCK + timedelta(minutes=30))
    ownership.update_slate(con, "nba", 77, LOCK + timedelta(hours=1), 20, "gpp_150")
    assert ownership.latest(con, 77)["lineups"] == before["double_up"]["lineups"]
    early = {p["dk_player_id"] for p in P if p["start"] == ownership._iso(LOCK)}
    got = ownership.latest(con, 77, "gpp_150")
    assert all(b == a for x, y in zip(before["gpp_150"]["lineups"], got["lineups"]) for a, b in zip(x, y) if a in early)
    scored = ownership.at_lock_and_final(con, 77, "gpp_150")
    assert scored["lock"]["own"] == before["gpp_150"]["own"]
    assert ownership.update_slate(con, "nba", 77, LOCK + timedelta(hours=1), 20, "gpp_20") is None   # none before lock


@pytest.mark.parametrize("m", [db, nba_db])
def test_ownership_saved_before_contest_types_becomes_double_up(tmp_path, m):
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE ownership_runs (own_id INTEGER PRIMARY KEY AUTOINCREMENT, draft_group_id INTEGER NOT NULL,
          run_id INTEGER NOT NULL, created_at TEXT NOT NULL, lock_utc TEXT NOT NULL, n_lineups INTEGER NOT NULL,
          settings TEXT NOT NULL, own TEXT NOT NULL, base TEXT NOT NULL);
        CREATE TABLE ownership_lineups (draft_group_id INTEGER PRIMARY KEY, own_id INTEGER NOT NULL, lineups TEXT NOT NULL);
        INSERT INTO ownership_runs VALUES (5, 77, 1, '2026-12-18T20:00:00Z', '2026-12-19T00:00:00Z', 1, '{}', '{"1": 50}', '{"1": 40}');
        INSERT INTO ownership_lineups VALUES (77, 5, '[[1]]');""")
    c.close()
    for _ in range(2):                          # connecting again changes nothing
        c = m.connect(path)
        assert ownership.latest(c, 77) == {"own": {1: 50}, "base": {1: 40}, "lineups": [[1]]}
        assert ownership.latest(c, 77, "gpp_20") is None
        c.execute("INSERT OR REPLACE INTO ownership_lineups (draft_group_id, contest, own_id, lineups)"
                  " VALUES (77, 'gpp_20', 6, '[]')")
        assert c.execute("SELECT COUNT(*) FROM ownership_lineups").fetchone()[0] == 2
        c.close()


def test_every_guess_is_a_setting_the_fitting_tool_can_compare():
    for c in field_settings.CONTESTS:
        for sport in ("nfl", "nba"):
            for games in (3, 9):
                assert tuning.in_use(c, {"sport": sport, "slate": {"games": games}})


def test_multi_entry_double_ups_without_results_use_the_single_entry_settings():
    for games in (3, 9):
        assert ownership.settings_for("nfl", games, "double_up_multi") == ownership.settings_for("nfl", games)
        assert ownership.settings_for("nba", games, "double_up_multi") != ownership.settings_for("nba", games)
    assert field_settings.is_guess("double_up_multi", "nfl") and not field_settings.is_guess("double_up_multi", "nba")


def test_a_fitted_gpp_replaces_the_guess(monkeypatch):
    mine = {"noise": 0.1, "fill_trust": 0.7, "swap_share": 0.0}
    monkeypatch.setitem(field_settings.FITTED, "gpp_20", {"nba": {"small": mine, "big": mine}})
    assert ownership.settings_for("nba", 9, "gpp_20") == mine and not field_settings.is_guess("gpp_20", "nba")
    assert field_settings.is_guess("gpp_20", "nfl") and field_settings.is_guess("gpp_150", "nba")


def test_contest_type_from_the_draftkings_name():
    t = tuning.contest_type
    assert t("NFL Single Entry $2 Double Up") == t("NBA $1 Double Up", 1) == t("NBA $1 Double Up") == "double_up"
    assert t("NBA $2 Double Up", 17) == t("NBA $2 Double Up [20 Entry Max]", 1) == "double_up_multi"
    assert t("NFL $100K Spy [Single Entry]") == t("NBA $15K And-One [3 Entry Max]") == "gpp_single"
    assert t("NFL $300K Play-Action [20 Entry Max]", 20) == "gpp_20"
    assert t("NFL $3M Fantasy Football Millionaire [$1M to 1st]", 150) == "gpp_150"
    assert t("NBA $5 Shot", 3) == "gpp_single" and t("NBA $5 Shot") is None      # no tag, nobody to count
    for other in ("NFL $1 50-50", "UCL $3 a vs. b", "NBA $5 Triple Up", "NFL $5 Satellite [20 Entry Max]", None):
        assert t(other, 20) is None


def test_the_first_uploaded_gpp_is_scored_against_the_guess(tmp_path, con, monkeypatch):
    """One slate: nothing to hold out, so it is judged with the guess, and the fit still runs."""
    f = db.connect(tmp_path / "fp.db")
    P = nba_players()
    add_slate(con, P)
    add_run(con, P, LOCK - timedelta(minutes=5))
    f.execute("INSERT INTO dk_entries (entry_key, contest_key, sport, game_type, contest_name, contest_date, winnings_cash,"
              " winnings_ticket, entry_fee, imported_at) VALUES ('e','9','nba','Classic','NBA $5 Shot','2026-12-18 19:00:00',0,0,1,'x')")
    f.execute("INSERT INTO dk_contest_results (contest_key, sport, n_entries, imported_at) VALUES ('9','nba',500,'x')")
    f.executemany("INSERT INTO dk_contest_standings (contest_key, entry_key, username) VALUES ('9',?,?)",
                  [(str(i), "a" if i < 12 else f"u{i}") for i in range(30)])
    f.execute("INSERT INTO dk_contest_players (contest_key, name, roster_position, pct_drafted) VALUES ('9',?,'PG',30)",
              (P[1]["name"],))
    assert tuning.load(f, con)[0] == [] and tuning.load(f, con, "gpp_150")[0] == []
    data, _ = tuning.load(f, con, "gpp_20")
    f.close()

    class Pool:                                  # the same work without other processes
        def __init__(self, workers, init, args):
            init(*args)
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None
        imap_unordered = staticmethod(lambda fn, jobs: [fn(j) for j in jobs])
    monkeypatch.setattr(tuning.mp, "Pool", Pool)
    res = tuning.tune(data, 5, 1, "gpp_20")
    s = res["slates"][0]
    assert s["settings"] == ownership.settings_for("nba", 4, "gpp_20")
    assert s["in_use"] == pytest.approx(s["miss"]["lock"])
    assert set(res["fitted"]["nba"]) == {"small", "big"}
    tuning.report(res, log=lambda *a: None)


def test_single_against_multi_entry_on_the_same_slate(tmp_path):
    f = db.connect(tmp_path / "fp.db")
    f.executemany("INSERT INTO dk_contest_standings (contest_key, entry_key, username) VALUES (?,?,?)",
                  [("s", f"s{i}", f"u{i}") for i in range(100)] + [("m", f"m{i}", f"u{i // 4}") for i in range(100)])
    lim = {"s": {"multi": False, "limit": 1, "most": 1, "guess": False}, "m": {"multi": True, "limit": None, "most": 4, "guess": False}}
    c = lambda k, gid, own: {"contest_key": k, "sport": "nba", "gid": gid, "date": "2026-12-22 19:00:00", "entries": 100,
                             "actual": own, "entry_limit": lim[k]}
    multi, single = c("m", 1, {"a": 60.0, "b": 5.0, "d": 12.0}), c("s", 1, {"a": 50.0, "b": 2.0})
    g, = tuning.entry_gaps(f, [multi, single])
    assert g["players"] == 2 and g["gap"] == pytest.approx(11.0) and g["names"][0] == ("d", 0, 12)
    assert g["luck"][0] < g["luck"][1]           # one user's four lineups count as less than four
    assert tuning.entry_gaps(f, [multi, c("s", 2, {"a": 50.0})]) == [] == tuning.entry_gaps(f, [single, single])
    tuning.report_entries([g], log=lambda *a: None)
    f.close()
