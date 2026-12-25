"""Cash % (fp.dfs.cash, ADR 0029): lineups against the simulated field in the same simulated games."""
from __future__ import annotations

import datetime as dt
import json
from datetime import timedelta

import numpy as np
import pytest

from fp.dfs import cash, ownership
from fp.model import nba_project
from fp.model.simulate import QUANTILES, quantile_grid, unpack_quantiles
from tests.fixtures_quant import make_fixture_db
from tests.test_nba_project import DAY, con as nba_con, prop  # noqa: F401 - the fixture
from tests.test_ownership import LOCK, add_run, add_slate, con, nba_players  # noqa: F401 - the fixture

RNG = lambda: np.random.default_rng(5)  # noqa: E731
DU = {"entries": 100, "paid": 44, "fee": 3.0, "prize": 6.0}


def flat(v):
    return np.full(QUANTILES, float(v))


def test_saved_percentiles_round_trip_and_draws_follow_them():
    vals = np.random.default_rng(1).gamma(2.0, 8.0, 20000)
    q = unpack_quantiles(quantile_grid(vals, shift=1.0))
    assert len(q) == QUANTILES and np.allclose(q, np.percentile(vals, (np.arange(QUANTILES) + .5) * 100 / QUANTILES) + 1, atol=.05)
    d = cash.player_draws(np.vstack([q, flat(7)]), 40000, RNG())
    assert np.median(d[0]) == pytest.approx(np.median(vals) + 1, abs=.4) and (d[1] == 7).all()


def test_ties_at_the_line_get_their_share_of_the_prize():
    field = np.full((1, 1), 10.0)
    won = lambda me, entries, paid: cash.payouts(np.array([[me]]), field, entries, paid, RNG())[0, 0]  # noqa: E731
    assert won(10.5, 5, 2) == 1 and won(9.5, 5, 2) == 0
    assert won(10.0, 3, 1) == pytest.approx(1 / 3) and won(10.0, 10, 4) == pytest.approx(0.4)


def test_the_line_comes_from_the_opponents_drawn():
    field = np.arange(100, dtype=float)[:, None] * np.ones((1, 3000))     # opponents 0..99, all equally likely
    won = cash.payouts(np.full((1, 3000), 49.5), field, 1000, 500, RNG())
    assert won.mean() == pytest.approx(0.5, abs=0.05)
    assert cash.payouts(np.full((1, 3000), 70.5), field, 1000, 500, RNG()).mean() == 1.0


def players(n=12, games=3):
    return [{"dk_player_id": i, "game_id": "g%d" % (i % games), "team": "T%d" % (i % (2 * games)), "position": "PG",
             "proj": 10.0 + i, "q": flat(10 + i), "out": False} for i in range(n)]


def test_your_lineup_against_a_field_of_copies_cashes_the_paid_share():
    P = players()
    lu = [[0, 1, 2, 3, 4, 5, 6, 7]]
    res = cash.simulate("nba", P, lu, lu * 5, {"entries": 10, "paid": 4, "fee": 1, "prize": 2}, n=200)
    assert res["lineups"][0]["cash"] == pytest.approx(0.4) and res["break_even"] == 0.5
    assert res["lineups"][0]["profit"] == pytest.approx(2 * 0.4 - 1)


def test_better_lineups_cash_more_and_out_players_score_zero():
    P = players()
    for p in P:
        p["q"] = np.linspace(0, 2 * p["proj"], QUANTILES)
    field = [[0, 1, 2, 3, 4, 5, 6, 7], [1, 2, 3, 4, 5, 6, 7, 8]]
    best = [4, 5, 6, 7, 8, 9, 10, 11]
    res = cash.simulate("nba", P, [best, field[0]], field, DU, n=3000)
    assert res["lineups"][0]["cash"] > 0.8 > res["lineups"][1]["cash"]
    for i in (9, 10, 11):
        P[i]["out"] = True
    assert cash.simulate("nba", P, [best], field, DU, n=3000)["lineups"][0]["cash"] < res["lineups"][0]["cash"] - .3
    nights = res["nights"]
    assert 0 <= nights["bad"] <= nights["typical"] <= nights["good"] <= 2


def test_same_slate_and_run_same_numbers():
    P = players()
    for p in P:
        p["q"] = np.linspace(0, 2 * p["proj"], QUANTILES)
    f = [[0, 1, 2, 3, 4, 5, 6, 7], [1, 2, 3, 4, 5, 6, 7, 8]]
    a, b = [cash.simulate("nba", P, [[4, 5, 6, 7, 8, 9, 10, 11]], f, DU, seed=(1, 2), n=500) for _ in range(2)]
    assert a == b
    assert cash.simulate("nba", P, [[4, 5, 6, 7, 8, 9, 10, 11]], f, DU, seed=(-35, 2), n=50)   # an imported slate


@pytest.mark.parametrize("bad", [dict(entries=1), dict(paid=0), dict(paid=100), dict(prize=3.0)])
def test_a_contest_that_cannot_be_played_is_refused(bad):
    with pytest.raises(ValueError):
        cash.check_contest(dict(DU, **bad))


# --------------------------------------------------------------------------- with a database
def add_quantiles(con, rid, P):
    con.executemany("INSERT INTO dk_quantiles (run_id, player_id, q) VALUES (?,?,?)",
                    [(rid, str(p["dk_player_id"]), quantile_grid(np.random.default_rng(i).normal(p["proj"], 8, 4000)))
                     for i, p in enumerate(P) if p["proj"] is not None])
    con.commit()


def test_cash_percent_from_the_database_is_saved_and_refused_after_lock(con):  # noqa: F811
    P = nba_players()
    P[3]["out"] = True
    add_slate(con, P)
    rid = add_run(con, P, LOCK - timedelta(hours=3))
    before = LOCK - timedelta(hours=1)
    with pytest.raises(ValueError, match="no simulated numbers"):
        cash.cash_percent(con, "nba", 77, rid, [], DU, now=before)
    add_quantiles(con, rid, P)
    field = ownership.predict(ownership.slate(con, "nba", 77), ownership.load_players(con, "nba", 77, rid), before,
                              ownership.settings_for("nba", 4), 0.3, n=60)["lineups"]
    lus = [field[0], field[1][:7] + [P[3]["dk_player_id"]]]
    res = cash.cash_percent(con, "nba", 77, rid, lus, DU, now=before)
    assert res["field"] == {"contest": "double_up", "source": "simulated", "lineups": 500} and "proven" not in res
    assert res["lineups"][1]["out"] == [P[3]["name"]] and 0 < res["lineups"][0]["cash"] < 1
    saved = con.execute("SELECT run_id, contest, lineups, cash FROM cash_predictions").fetchall()
    assert len(saved) == 1 and saved[0]["run_id"] == rid and json.loads(saved[0]["lineups"]) == lus
    assert json.loads(saved[0]["cash"]) == [round(r["cash"], 4) for r in res["lineups"]]
    with pytest.raises(ValueError, match="before lock"):
        cash.cash_percent(con, "nba", 77, rid, lus, DU, now=LOCK)


def test_a_saved_field_from_the_same_run_is_used(con):  # noqa: F811
    P = nba_players()
    add_slate(con, P)
    rid = add_run(con, P, LOCK - timedelta(hours=3))
    add_quantiles(con, rid, P)
    before = LOCK - timedelta(hours=1)
    own_id = ownership.update_slate(con, "nba", 77, now=before, n=40)
    ownership.update_slate(con, "nba", 77, now=before, n=40, contest="gpp_150")   # newer, but not a double-up field
    field = ownership.latest(con, 77)["lineups"]
    res = cash.cash_percent(con, "nba", 77, rid, [field[0]], DU, now=before, save=False)
    share = {d: sum(d in lu for lu in field) / len(field) for d in field[0]}
    assert res["lineups"][0]["ownership"] == pytest.approx(100 * sum(share.values()), abs=0.05)  # total, in %
    res = cash.cash_percent(con, "nba", 77, rid, [[p["dk_player_id"] for p in P[:8]]], DU, now=before, save=False)
    assert res["field"] == {"contest": "double_up", "source": "saved", "own_id": own_id, "run_id": rid, "lineups": 40}
    assert con.execute("SELECT COUNT(*) FROM cash_predictions").fetchone()[0] == 0
    newer = add_run(con, P, LOCK - timedelta(hours=2))           # nothing changed for the field: the saved one is used
    add_quantiles(con, newer, P)
    lu = [[p["dk_player_id"] for p in P[:8]]]
    assert cash.cash_percent(con, "nba", 77, newer, lu, DU, now=before, save=False)["field"]["own_id"] == own_id
    field = ownership.latest(con, 77)["lineups"]
    P[[p["dk_player_id"] for p in P].index(field[0][0])]["out"] = True     # one of its players is OUT now
    newest = add_run(con, P, LOCK - timedelta(minutes=90))
    add_quantiles(con, newest, P)
    assert cash.cash_percent(con, "nba", 77, newest, lu, DU, now=before, save=False)["field"]["source"] == "simulated"


def test_a_multi_entry_contest_plays_against_the_multi_entry_field(con, monkeypatch):  # noqa: F811
    P = nba_players()
    add_slate(con, P)
    rid = add_run(con, P, LOCK - timedelta(hours=3))
    add_quantiles(con, rid, P)
    before = LOCK - timedelta(hours=1)
    single = ownership.update_slate(con, "nba", 77, now=before, n=40)
    lu, multi = [[p["dk_player_id"] for p in P[:8]]], dict(DU, multi=True)
    ask = lambda c: cash.cash_percent(con, "nba", 77, rid, lu, c, now=before, save=False)["field"]  # noqa: E731
    monkeypatch.setattr(ownership, "N_LINEUPS", 30)
    cash._FIELD_CACHE.clear()
    assert ask(multi) == {"contest": "double_up_multi", "source": "simulated", "lineups": 30}   # never the single entry field
    ran = []
    monkeypatch.setattr(cash.field, "simulate", lambda *a, **k: ran.append(a))
    assert ask(multi)["lineups"] == 30 and not ran                                              # kept in memory
    monkeypatch.undo()
    own_id = ownership.update_slate(con, "nba", 77, now=before, n=40, contest="double_up_multi")
    assert ask(multi)["own_id"] == own_id != single == ask(DU)["own_id"]
    assert cash.check_contest(multi)["multi"] is True and cash.check_contest(DU)["multi"] is False


# --------------------------------------------------------------------------- the runs save the simulated numbers
def test_nfl_runs_save_every_dk_players_simulated_numbers(tmp_path):
    from fp.model import project
    c = make_fixture_db(tmp_path / "fp.db")
    rid = project.run_projections(c, 2026, 13)
    rows = {r[0]: (r[1], unpack_quantiles(r[2])) for r in c.execute(
        "SELECT p.player_id, p.mean, q.q FROM fp_projections p JOIN dk_quantiles q USING (run_id, player_id)"
        " WHERE p.run_id=? AND p.scoring='dk'", (rid,))}
    pos = dict(c.execute("SELECT player_id, position FROM fp_projections WHERE run_id=? AND scoring='dk'", (rid,)).fetchall())
    offense = {p for p, x in pos.items() if x in ("QB", "RB", "WR", "TE", "DST")}
    assert offense and offense <= set(rows)
    for pid in offense:
        mean, q = rows[pid]
        assert q.mean() == pytest.approx(mean, abs=0.6 + 0.04 * mean) and (np.diff(q) >= 0).all()


def test_nba_runs_save_the_simulated_numbers_if_he_plays(nba_con):  # noqa: F811
    prop(nba_con, "B", "pts")
    rid = nba_project.build_market_run(nba_con, DAY, now=dt.datetime(2026, 12, 10, 12, tzinfo=dt.timezone.utc))
    got = nba_con.execute("SELECT p.mean, q.q FROM fp_projections p JOIN dk_quantiles q USING (run_id, player_id)"
                          " WHERE p.run_id=? AND p.player_id='B'", (rid,)).fetchone()
    assert unpack_quantiles(got["q"]).mean() == pytest.approx(got["mean"], rel=0.05)


def test_the_page_gets_a_plain_reason_when_cash_cannot_be_worked_out(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from fp import db, nba_db
    from fp.api.app import app
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    c = nba_db.connect()
    P = nba_players()
    add_slate(c, P)
    rid = add_run(c, P, LOCK - timedelta(hours=3))
    c.close()
    body = {"sport": "nba", "draft_group_id": 77, "run_id": rid, "lineups": [[p["dk_player_id"] for p in P[:8]]],
            "entries": 100, "paid": 44, "fee": 3, "prize": 6}
    r = TestClient(app).post("/api/cash", json=body)   # the slate in the fixture locked in 2026
    assert r.status_code == 422 and ("before lock" in r.json()["detail"] or "simulated numbers" in r.json()["detail"])
    assert TestClient(app).post("/api/cash", json=dict(body, sport="nhl")).status_code == 422


def test_a_leftover_nfl_out_is_not_scored_as_out(tmp_path):
    # ADR 0028: last week's Out counts as Questionable until there is news. Cash % must agree with the projections.
    con = make_fixture_db(tmp_path / "f.db")
    season, week = con.execute("SELECT season, week FROM games LIMIT 1").fetchone()
    start = cash.injuries.week_start(con, season, week)
    con.execute("DELETE FROM injuries")
    rid = con.execute("INSERT INTO projection_runs (season, week, created_at) VALUES (?,?,'2026-12-01T00:00:00Z')",
                      (season, week)).lastrowid
    for i, (pid, days) in enumerate((("old", -2), ("new", 1)), 1):
        con.execute("INSERT INTO injuries (player_id, raw_name, team, status, source, updated_at, news_updated) "
                    "VALUES (?,?,'MIA','Out','sleeper','2026-12-01T00:00:00Z',?)",
                    (pid, pid, (start + timedelta(days=days)).timestamp() * 1000))
        con.execute("INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, team, position, "
                    "roster_positions, salary, fetched_at) VALUES (77,?,?,?,'MIA','RB','RB/FLEX',5000,'2026-12-01T00:00:00Z')",
                    (i, pid, pid))
    old, new = cash.load_players(con, "nfl", 77, rid)
    assert (old["out"], old["tagged"]) == (False, True)
    assert (new["out"], new["tagged"]) == (True, False)


# --------------------------------------------------------------------------- the entry plan on the same nights (ADR 0036)
@pytest.fixture
def shown(con):  # noqa: F811
    """A slate with Cash % worked out for four lineups, one of them with an OUT player."""
    P = nba_players()
    P[3]["out"] = True
    add_slate(con, P)
    rid = add_run(con, P, LOCK - timedelta(hours=3))
    add_quantiles(con, rid, P)
    before = LOCK - timedelta(hours=1)
    ownership.update_slate(con, "nba", 77, now=before, n=40)
    f = ownership.latest(con, 77)["lineups"]
    lus = [f[0], f[1], f[2], f[3][:7] + [P[3]["dk_player_id"]]]
    return con, rid, before, cash.cash_percent(con, "nba", 77, rid, lus, DU, now=before)


def test_plan_uses_the_nights_behind_cash_percent(shown, monkeypatch):
    con, _, before, res = shown  # noqa: F811
    monkeypatch.setattr(cash, "play", lambda *a, **k: pytest.fail("the slider must not simulate again"))
    for give_up in (0, .5, 1):
        p = cash.plan_entries(con, "nba", res["cash_id"], "choice", max_entries=12, give_up=give_up, now=before)
        assert sum(p["counts"]) == 12 and p["counts"][3] == 0 and p["left_out"] == [3] and p["share"] == pytest.approx(.12)
        assert p["plan"]["profit"] == pytest.approx(sum(c * r["profit"] for c, r in zip(p["counts"], res["lineups"])))
    p = cash.plan_entries(con, "nba", res["cash_id"], "single", now=before)
    best = max(range(4), key=lambda i: res["lineups"][i]["cash"])
    assert p["counts"] == [int(i == best and res["lineups"][i]["profit"] > 0) for i in range(4)]


def test_plan_is_saved_on_the_cash_percent_row(shown):
    con, _, before, res = shown  # noqa: F811
    for kw in (dict(way="choice", max_entries=12, give_up=.2), dict(way="single"),
               dict(way="choice", max_entries=12, give_up=.7)):
        p = cash.plan_entries(con, "nba", res["cash_id"], now=before, **kw)
    rows = con.execute("SELECT plan FROM cash_predictions").fetchall()
    assert len(rows) == 1
    saved = json.loads(rows[0]["plan"])
    assert list(saved) == ["single", "choice"]                    # the last one of each way, the one shown last at the end
    assert saved["choice"]["counts"] == p["counts"] and saved["choice"]["give_up"] == .7
    assert saved["choice"]["max_entries"] == 12 and saved["choice"]["plan"]["entries"] == 12


def test_plan_is_refused_after_lock(shown):
    con, _, before, res = shown  # noqa: F811
    with pytest.raises(ValueError, match="before lock"):
        cash.plan_entries(con, "nba", res["cash_id"], "single", now=LOCK)
    assert con.execute("SELECT plan FROM cash_predictions").fetchone()["plan"] is None


def test_nba_gets_a_bankroll_plan_too(shown):
    con, _, before, res = shown  # noqa: F811
    p = cash.plan_entries(con, "nba", res["cash_id"], "bankroll", max_entries=5, bankroll=1e6, now=before)
    best = max(range(3), key=lambda i: res["lineups"][i]["profit"])          # the fourth has an OUT player
    good = res["lineups"][best]["profit"] > 0
    assert p["counts"] == [5 * int(good and i == best) for i in range(4)] and p["skip"] == (None if good else "break_even")
    saved = json.loads(con.execute("SELECT plan FROM cash_predictions").fetchone()["plan"])["bankroll"]
    assert saved["bankroll"] == 1e6 and saved["stake"] == "balanced"


def test_plan_asks_for_new_cash_percent_when_the_nights_are_gone_or_someone_is_ruled_out(shown):
    con, rid, before, res = shown  # noqa: F811
    con.execute("UPDATE fp_projections SET status = 'OUT' WHERE run_id = ? AND player_id ="
                " (SELECT player_id FROM fp_projections WHERE run_id = ? AND status IS NOT 'OUT' LIMIT 1)", (rid, rid))
    with pytest.raises(cash.StaleCash, match="OUT"):
        cash.plan_entries(con, "nba", res["cash_id"], "single", now=before)
    cash._KEPT.clear()                                          # a server restart
    with pytest.raises(cash.StaleCash):
        cash.plan_entries(con, "nba", res["cash_id"], "single", now=before)


def test_an_nba_player_ruled_out_in_a_newer_run_stops_the_plan(shown):
    con, rid, before, res = shown  # noqa: F811
    lu = json.loads(con.execute("SELECT lineups FROM cash_predictions").fetchone()[0])[0]
    P = nba_players()
    add_run(con, P, LOCK - timedelta(hours=2))                    # newer projections, nobody new OUT: the plan stands
    assert cash.plan_entries(con, "nba", res["cash_id"], "single", now=before)["way"] == "single"
    p = next(p for p in P if p["dk_player_id"] == lu[0])
    p["out"] = True
    add_run(con, P, LOCK - timedelta(minutes=90))
    with pytest.raises(ValueError, match="Ruled OUT since") as e:
        cash.plan_entries(con, "nba", res["cash_id"], "single", now=before)
    assert p["name"] in str(e.value) and not isinstance(e.value, cash.StaleCash)     # new Cash % would not help


def test_only_the_last_few_nights_are_kept(shown):
    con, rid, before, res = shown  # noqa: F811
    lus = json.loads(con.execute("SELECT lineups FROM cash_predictions").fetchone()[0])
    for _ in range(cash.NIGHTS_KEPT):
        cash.cash_percent(con, "nba", 77, rid, lus, DU, now=before)
    assert len(cash._KEPT) == cash.NIGHTS_KEPT and ("nba", res["cash_id"]) not in cash._KEPT


def test_old_databases_get_the_plan_column(tmp_path):
    from fp import db, nba_db
    for mod, name in ((db, "fp.db"), (nba_db, "nba.db")):
        c = mod.connect(tmp_path / name)
        c.executescript("DROP TABLE cash_predictions; CREATE TABLE cash_predictions (cash_id INTEGER PRIMARY KEY,"
                        " draft_group_id INTEGER, cash TEXT); INSERT INTO cash_predictions (cash) VALUES ('[0.5]');")
        c.close()
        nba_db._ready.clear()                                     # as a new process would open it
        c = mod.connect(tmp_path / name)
        c.execute("UPDATE cash_predictions SET plan = ?", ('{"single": 1}',))
        assert tuple(c.execute("SELECT cash, plan FROM cash_predictions").fetchone()) == ("[0.5]", '{"single": 1}')
        c.close()


def test_the_page_is_told_to_work_out_cash_percent_again(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from fp import db, nba_db
    from fp.api.app import app
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    post = lambda **kw: TestClient(app).post("/api/cash/plan", json=dict(dict(sport="nba", cash_id=987654), **kw))  # noqa: E731
    assert post(way="single").status_code == 409
    assert post(way="bankroll", max_entries=5, bankroll=100).status_code == 409
    assert post(sport="nhl", way="single").status_code == 422
