"""Lineups built for EV (fp.dfs.ev_lineups, ADR 0049): better chance to cash, same rules as the projection optimizer."""
from __future__ import annotations

import itertools
from collections import Counter
from datetime import timedelta

import numpy as np
import pytest

from fp.dfs import cash, ev_lineups
from fp.model.simulate import QUANTILES
from fp.optimizer import dk, nba
from tests.test_api_nba_optimizer import DAY, DG, SEED, client  # noqa: F401 - the fixture
from tests.test_cash import DU, add_quantiles
from tests.test_optimizer import make_pool
from tests.test_ownership import LOCK, add_run, add_slate, con, nba_players  # noqa: F401 - the fixture


def ids(lineups):
    return [[p["dk_player_id"] for p in lu["players"]] for lu in lineups]


def world(sport, pool, seed=0, n=3000):
    """A slate where projections mislead: every player's real average is off by up to 4 points, so EV has something to find."""
    rng = np.random.default_rng(seed)
    q = [np.clip(p["proj"] + rng.uniform(-4, 4) + np.linspace(-8, 8, QUANTILES), 0, None) for p in pool]
    players = [dict(p, q=x, out=False) for p, x in zip(pool, q)]
    build = dk.optimize if sport == "nfl" else nba.optimize
    field = [ids(build([dict(p, proj=max(0.0, p["proj"] + 0.6 * p["sd"] * z)) for p, z in zip(pool, rng.standard_normal(len(pool)))],
                       1, **({"qb_stack": 0} if sport == "nfl" else {})))[0] for _ in range(25)]     # 25 entrants who disagree
    return players, field, ev_lineups.climber(sport, pool, players, field, DU, (1, seed), n)


def nba_pool():
    return [dict(p, opp="", tip_utc=p["start"]) for p in nba_players(48)]


def cash_of(sport, players, lineups, field):
    return cash.play(sport, players, lineups, field, DU, seed=(9, 9), n=8000).mean(axis=1)


def test_the_line_is_the_last_paid_opponent():
    field = np.arange(100, dtype=float)[:, None] * np.ones((1, 2000))
    line = ev_lineups.cash_lines(field, 1001, 440, np.random.default_rng(1))
    assert line.mean() == pytest.approx(56, abs=1)
    # the same line as Cash %: above it always cashes, below it never does
    won = cash.payouts(np.vstack([line + .5, line - .5]), field, 1001, 440, np.random.default_rng(1))
    assert (won[0] == 1).all() and (won[1] == 0).all()


@pytest.mark.parametrize("sport", ["nfl", "nba"])
def test_ev_lineups_cash_more_than_projection_lineups(sport):
    pool = make_pool() if sport == "nfl" else nba_pool()
    players, field, climb = world(sport, pool)
    build = dk.optimize if sport == "nfl" else nba.optimize
    kw = dict(qb_stack=0, no_opp_dst=False) if sport == "nfl" else {}
    by_proj, by_ev = ids(build(pool, 3, min_unique=2, **kw)), ids(build(pool, 3, min_unique=2, improve=climb, **kw))
    assert cash_of(sport, players, by_ev, field).mean() > cash_of(sport, players, by_proj, field).mean() + 0.05
    assert all(len(set(a) & set(b)) <= len(a) - 2 for a, b in itertools.combinations(by_ev, 2))


def test_nfl_rules_hold_for_ev_as_the_optimizer_itself_sees_them():
    """Every rule at once. The optimizer, told to use exactly the EV lineup's players, must agree that it is legal."""
    pool = make_pool(4)
    _, _, climb = world("nfl", pool, 4)
    rb = next(p for p in pool if p["position"] == "RB")
    gone = {p["dk_player_id"] for p in pool[::9]} - {rb["dk_player_id"]}
    top = Counter(d for lu in ids(dk.optimize(pool, 6, improve=climb)) for d in lu).most_common(1)[0][0]
    rules = dict(qb_stack=2, bring_back=1, no_opp_dst=True, max_per_team=4,
                 slot_locks={rb["dk_player_id"]: "FLEX"}, excludes=gone)
    exposures = {top: (0.0, 0.34)} if top != rb["dk_player_id"] and top not in gone else {}
    lus = dk.optimize(pool, 6, min_unique=3, exposures=exposures, improve=climb, **rules)
    assert len(lus) == 6 and ids(lus) != ids(dk.optimize(pool, 6, min_unique=3, exposures=exposures, **rules))
    for lu in lus:
        mine = {p["dk_player_id"] for p in lu["players"]}
        again = dk.optimize([p for p in pool if p["dk_player_id"] in mine], 1, **rules)
        assert again and set(ids(again)[0]) == mine and not mine & gone
        assert next(p for p in lu["players"] if p["slot"] == "FLEX")["dk_player_id"] == rb["dk_player_id"]
        assert lu["salary"] <= 50000
    assert all(len(set(a) & set(b)) <= 6 for a, b in itertools.combinations(ids(lus), 2))
    assert sum(top in lu for lu in ids(lus)) <= 2 or not exposures


def test_nba_slots_locks_and_excluded_teams_hold_for_ev():
    pool = nba_pool()
    _, _, climb = world("nba", pool)
    pinned = next(p for p in pool if p["team"] != "T3" and "SG" in nba._eligible(p))
    rules = dict(slot_locks={pinned["dk_player_id"]: "UTIL"}, exclude_teams=["T3"])
    lus = nba.optimize(pool, 5, min_unique=2, improve=climb, **rules)
    assert len(lus) == 5
    for lu in lus:
        assert [p["slot"] for p in lu["players"]] == nba.SLOTS and all(p["slot"] in nba._eligible(p) for p in lu["players"])
        assert lu["players"][7]["dk_player_id"] == pinned["dk_player_id"] and "T3" not in {p["team"] for p in lu["players"]}
        assert lu["salary"] <= 50000 and len({p["game_id"] for p in lu["players"]}) >= 2


def test_a_questionable_player_sits_in_part_of_the_games():
    pool = nba_pool()
    players = [dict(p, q=np.full(QUANTILES, 10.0), out=False) for p in pool]
    pool[0]["play_share"] = 0.63
    climb = ev_lineups.climber("nba", pool, players, ids(nba.optimize(pool, 2)), DU, (1, 1), 5000)
    assert (climb.draws[0] > 0).mean() == pytest.approx(0.63, abs=0.03) and (climb.draws[1] == 10).all()


def test_ev_from_the_database_uses_the_contest_and_is_refused_after_lock(con):  # noqa: F811
    P = nba_players()
    add_slate(con, P)
    rid = add_run(con, P, LOCK - timedelta(hours=3))
    add_quantiles(con, rid, P)
    pool = nba.load_pool(con, rid, 77)[0]
    before = LOCK - timedelta(hours=1)
    climb, about = ev_lineups.prepare(con, "nba", 77, rid, pool, dict(DU, multi=True), now=before)
    assert about["contest"]["multi"] and about["field"]["contest"] == "double_up_multi"
    a, b = ids(nba.optimize(pool, 2, improve=climb)), ids(nba.optimize(pool, 2, improve=ev_lineups.prepare(
        con, "nba", 77, rid, pool, dict(DU, multi=True), now=before)[0]))
    assert len(a) == 2 and a == b                                           # same slate, run and contest: same lineups
    with pytest.raises(ValueError, match="before lock"):
        ev_lineups.prepare(con, "nba", 77, rid, pool, DU, now=LOCK)
    with pytest.raises(ValueError, match="bigger than the entry fee"):
        ev_lineups.prepare(con, "nba", 77, rid, pool, dict(DU, prize=2.0), now=before)


def test_the_api_builds_for_ev_only_when_asked(client, monkeypatch):  # noqa: F811
    body = {"game_day": DAY, "draft_group_id": DG, "n": 2}
    plain = client.post("/api/nba/optimize", json=body).json()
    assert plain["ev"] is None
    r = client.post("/api/nba/optimize", json=dict(body, optimize_for="ev"))
    assert r.status_code == 422 and "contest" in r.json()["detail"]
    r = client.post("/api/nba/optimize", json=dict(body, optimize_for="ev", contest=DU))     # the fixture's slate is over
    assert r.status_code == 422 and "before lock" in r.json()["detail"]
    assert client.post("/api/nba/optimize", json=dict(body, optimize_for="gpp")).status_code == 422

    def fake(con, sport, gid, run_id, pool, contest, now=None):
        assert (sport, gid, run_id, contest["paid"]) == ("nba", DG, 1, 44)
        players = [dict(p, q=np.linspace(0, 2 * p["proj"], QUANTILES), out=False) for p in pool]
        field = ids(plain["lineups"])
        return ev_lineups.climber("nba", pool, players, field, contest, (1, 1), 500), {"contest": contest, "field": {}}
    monkeypatch.setattr(ev_lineups, "prepare", fake)
    got = client.post("/api/nba/optimize", json=dict(body, optimize_for="ev", contest=DU)).json()
    assert got["n"] == 2 and got["ev"]["contest"]["entries"] == 100
    assert {p[0] for p in SEED} >= {d for lu in ids(got["lineups"]) for d in lu}
