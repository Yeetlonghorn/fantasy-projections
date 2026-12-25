"""NBA props locked, bench steeper, bench rates to the team total (ADR 0044): the two pure steps, a run, re-runs."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from fp import nba_db
from fp.model import nba_backtest as B
from fp.model import nba_bench
from fp.model import nba_minutes as M
from fp.model import nba_project
from test_api_nba_rerun import DAY, GAME, _seed, at

Q = nba_db.DEFAULT_SETTINGS["bench_split"]


# ---- the split ------------------------------------------------------------------------------------------------------
def test_a_short_bench_total_goes_to_the_men_who_usually_play():
    # by hand: usual 20 and 10 against 15 minutes: power (30 / 15) ^ 1.5 = 2.8284; rule 7.1 : 1, so 13.151 and 1.849
    got = nba_bench.split({"A": 9.0, "B": 6.0}, {"A": 1.0, "B": 0.5}, {"A": 20.0, "B": 20.0}, set(), Q)
    assert got["A"] == pytest.approx(0.75 * 9 + 0.25 * 15 * 2 ** 2 ** 1.5 / (1 + 2 ** 2 ** 1.5))
    assert got["A"] == pytest.approx(10.036, abs=0.002)
    assert sum(got.values()) == pytest.approx(15.0)


def test_the_power_stays_between_its_limits():
    # usual 60 for 5 minutes wants power 41, gets 3; usual 3 for 30 wants 0.03, gets 0.4
    q = dict(Q, share=1.0)
    steep = nba_bench.split({"A": 2.5, "B": 2.5}, {}, {"A": 40.0, "B": 20.0}, set(), q)
    assert steep["A"] / steep["B"] == pytest.approx(8.0)
    flat = nba_bench.split({"A": 15.0, "B": 15.0}, {}, {"A": 2.0, "B": 1.0}, set(), q)
    assert flat["A"] / flat["B"] == pytest.approx(2 ** 0.4)


def test_a_limited_player_hands_the_rest_to_the_others_in_proportion():
    before = {"S": 30.0, "R": 24.0, "X": 8.0, "Y": 4.0}
    got = nba_bench.split(before, {}, {}, {"S"}, dict(Q, share=0.0))
    assert got == pytest.approx({"S": 24.0, "R": 20.0, "X": 22 * 2 / 3, "Y": 22 / 3})


def test_when_everybody_is_at_his_limit_the_limits_rise_together_but_never_past_48():
    got = nba_bench.split({"S": 40.0, "R": 26.0}, {}, {"S": 30.0, "R": 30.0}, {"S"}, Q)
    assert got == pytest.approx({"S": 36.0, "R": 30.0})          # 66 minutes on limits of 44
    assert nba_bench.split({"S": 48.0, "R": 48.0}, {}, {}, {"S"}, Q) == pytest.approx({"S": 48.0, "R": 48.0})


def test_no_minutes_or_no_bench_is_fine_and_a_man_without_games_counts_as_almost_nothing():
    assert nba_bench.split({}, {}, {}, set(), Q) == {}
    assert nba_bench.split({"A": 0.0}, {"A": 0.5}, {"A": 10.0}, set(), Q) == {"A": 0.0}
    got = nba_bench.split({"A": 10.0, "NEW": 10.0}, {}, {"A": 20.0, "NEW": None}, set(), Q)
    assert 7.4 < got["NEW"] < 7.6


# ---- the rate factor ------------------------------------------------------------------------------------------------
def test_the_factor_closes_the_whole_gap():
    assert nba_bench.rate_factor(110.0, 114.0, 20.0, [0.3, 2.5]) == (pytest.approx(0.8), None)


def test_a_factor_at_its_limit_is_flagged_with_the_points_missed():
    k, flag = nba_bench.rate_factor(100.0, 120.0, 20.0, [0.3, 2.5])
    assert k == 0.3
    assert flag == "points over the 100.0 team total by 6.0: bench scoring rates at their 0.3x limit"
    k, flag = nba_bench.rate_factor(150.0, 100.0, 20.0, [0.3, 2.5])
    assert k == 2.5 and flag == "points under the 150.0 team total by 20.0: bench scoring rates at their 2.5x limit"


def test_no_team_total_means_no_factor_and_no_bench_points_is_flagged():
    assert nba_bench.rate_factor(None, 100.0, 20.0, [0.3, 2.5]) == (None, None)
    k, flag = nba_bench.rate_factor(110.0, 120.0, 0.0, [0.3, 2.5])
    assert k is None and flag == "points over the 110.0 team total by 10.0: no bench points to scale"


# ---- a run ----------------------------------------------------------------------------------------------------------
@pytest.fixture()
def con(tmp_path):
    """NYK has 5 players with a single-stat prop (N3 only rebounds, no points prop), BOS one, no total for MIA / ORL."""
    path = tmp_path / "nba.db"
    _seed(path)
    c = nba_db.connect(path)
    for pid, market, line in (("N1", "pts", 14.5), ("N2", "pts", 11.5), ("N3", "reb", 4.5)):
        _prop(c, pid, market, line)
    c.commit()
    yield c
    c.close()


def _prop(c, pid, market, line):
    c.execute("INSERT INTO props (fetched_at, game_day, game_id, player_id, raw_name, market, book, line, over_price, "
              "under_price) VALUES ('2026-12-10T12:00:00Z',?,?,?,?,?,'fanduel',?,-110,-110)",
              (DAY, GAME, pid, pid, market, line))


def _run(con, **changed):
    s = dict(json.loads(json.dumps(nba_db.DEFAULT_SETTINGS)), **changed)
    res = nba_project.compute_run(con, DAY, at(12), settings=s)
    stats = {(r[0], r[1]): r[2] for r in res["stat_rows"]}
    return {r[0]: r for r in res["fp_rows"]}, stats, {r[1]: r for r in res["team_rows"]}, res


NYK_PROPS, NYK_BENCH = ("S1", "H1", "N1", "N2", "N3"), ("N4", "N5", "N6", "X1")


def test_props_keep_their_implied_minutes_and_the_bench_alone_meets_the_total(con):
    # box_sim off: in a whole box score (ADR 0043) a teammate's points also move a prop player's range and bonus
    rows, stats, teams, _ = _run(con, box_sim=None)
    for p in NYK_PROPS:
        assert rows[p][7] == pytest.approx(rows[p][8])                              # minutes = implied minutes
    plain, plain_stats, _, _ = _run(con, box_sim=None, bench_split=dict(Q, rate_range=[1.0, 1.0]))
    for p in NYK_PROPS:                       # also N3, who has no points prop: his rate x minutes, not scaled
        assert rows[p] == plain[p] and stats[(p, "pts")] == plain_stats[(p, "pts")]
    t = teams["NYK"]
    assert t[3] == pytest.approx(M.TEAM_MINUTES) and t[4] == pytest.approx(sum(rows[p][7] for p in NYK_PROPS))
    assert t[8] is None and sum(stats[(p, "pts")] for p in NYK_PROPS + NYK_BENCH) == pytest.approx(t[7])
    k = t[6]
    assert k != pytest.approx(1.0, abs=0.02)
    for p in NYK_BENCH:
        assert rows[p][7] == plain[p][7]
        for s in nba_db.STATS:
            assert stats[(p, s)] == pytest.approx(plain_stats[(p, s)] * (k if s in ("pts", "fg3m") else 1.0))
        assert rows[p][24] * rows[p][25] == pytest.approx(rows[p][7])                # chance x minutes if he plays


def test_the_factor_reaches_dk_points_and_the_simulated_range(con):
    low, _, _, _ = _run(con, bench_split=dict(Q, rate_range=[0.5, 0.5]))
    high, _, _, _ = _run(con, bench_split=dict(Q, rate_range=[2.0, 2.0]))
    for p in NYK_BENCH:
        assert high[p][12] > low[p][12] and high[p][15] > low[p][15] and high[p][18] > low[p][18]


def _before_the_match(con):
    """Everybody's minutes as the team fill places them: without a team total the points fit moves nobody."""
    con.execute("CREATE TEMP TABLE kept AS SELECT * FROM team_totals")
    con.execute("DELETE FROM team_totals")
    rows = _run(con, props_locked=False)[0]
    con.execute("INSERT INTO team_totals SELECT * FROM kept")
    con.execute("DROP TABLE kept")
    con.commit()
    return {p: r[7] for p, r in rows.items()}


@pytest.mark.parametrize("props", [4, 0])
def test_fewer_than_five_prop_players_are_locked_and_scaled_but_not_split_again(con, props):
    con.execute("DELETE FROM props WHERE player_id='N3'" if props else "DELETE FROM props")
    con.commit()
    rows, stats, teams, _ = _run(con)
    want = _before_the_match(con)
    assert {p: r[7] for p, r in rows.items()} == pytest.approx(want)
    assert max(rows[p][7] for p in rows if rows[p][11] == "fill" and rows[p][4] == "NYK") > 20     # no limit
    t = teams["NYK"]
    assert t[10] == 1 and t[8] is None and t[3] == pytest.approx(M.TEAM_MINUTES)
    assert sum(stats[(p, "pts")] for p in NYK_PROPS + NYK_BENCH) == pytest.approx(t[7])
    assert _run(con, props_locked=False)[2]["NYK"][10] == 0


def test_an_out_prop_player_does_not_count_toward_the_five(con, monkeypatch):
    monkeypatch.setattr("fp.nba_status.today_et", lambda: DAY)
    con.execute("UPDATE players SET injury_status='Out' WHERE player_id='N3'")
    con.commit()
    rows, want = _run(con)[0], _before_the_match(con)
    assert {p: r[7] for p, r in rows.items()} == pytest.approx(want)


def test_whole_box_scores_leave_every_minute_and_stat_as_matched(con):
    """ADR 0043 with 0044: the simulator draws around the matched numbers, it never moves them."""
    rows, stats, teams, _ = _run(con)
    plain, plain_stats, plain_teams, _ = _run(con, box_sim=None)
    assert stats == plain_stats and teams == plain_teams
    assert {p: r[7] for p, r in rows.items()} == {p: r[7] for p, r in plain.items()}
    for p in NYK_PROPS + NYK_BENCH:                              # DK points: only the simulated bonus may differ
        assert rows[p][12] - rows[p][14] == pytest.approx(plain[p][12] - plain[p][14])


def test_without_a_team_total_the_lock_and_the_split_stay_and_no_rate_moves(con):
    con.execute("DELETE FROM team_totals WHERE team='NYK'")
    con.commit()
    rows, stats, teams, _ = _run(con, box_sim=None)
    plain, plain_stats, _, _ = _run(con, box_sim=None, bench_split=dict(Q, rate_range=[1.0, 1.0]))
    assert teams["NYK"][10] == 1 and teams["NYK"][6] is None and teams["NYK"][8] is None
    of = lambda r: {k: v for k, v in r.items() if (k if isinstance(k, str) else k[0]) in NYK_PROPS + NYK_BENCH}  # noqa: E731
    assert of(rows) == of(plain) and of(stats) == of(plain_stats)
    assert all(rows[p][7] == pytest.approx(rows[p][8]) for p in NYK_PROPS)


def test_it_replaces_the_points_fit_so_it_needs_it(con):
    assert _run(con, points_fit=False)[:3] == _run(con, points_fit=False, props_locked=False)[:3]


def test_a_frozen_game_keeps_the_method_of_its_run(con):
    a = nba_project.build_market_run(con, DAY, now=at(12))
    con.execute("UPDATE games SET tip_utc='2026-12-10T19:00:00Z', status='in_progress' WHERE game_id=?", (GAME,))
    nba_db.save_settings(con, {"props_locked": False})
    b = nba_project.build_market_run(con, DAY, now=dt.datetime(2026, 12, 10, 20, tzinfo=dt.timezone.utc))
    get = "SELECT props_locked, points_scale, market_minutes FROM team_minutes WHERE run_id=? AND team='NYK'"
    x, y = (tuple(con.execute(get, (r,)).fetchone()) for r in (a, b))
    assert x == y and x[0] == 1


# ---- re-runs --------------------------------------------------------------------------------------------------------
def test_a_run_before_adr_0044_reruns_with_the_points_fit_and_the_old_method_is_scored_beside_the_new():
    old = json.dumps({"points_fit": True})
    assert B._effective_settings(None, old, {})["props_locked"] is False
    new = json.dumps(nba_db.DEFAULT_SETTINGS)
    assert B._effective_settings(None, new, {})["props_locked"] is True
    assert B._effective_settings(None, new, B.VARIANTS["props_not_locked"]["settings"])["props_locked"] is False


def test_the_setting_switches_back_over_the_api_and_the_page_gets_the_method(con, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from fp.api.app import app
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    client = TestClient(app)

    def nyk():
        nba_project.build_market_run(con, DAY, now=at(12))
        return next(t for t in client.get("/api/nba/projections?game_day=" + DAY).json()["teams"] if t["team"] == "NYK")
    assert nyk()["props_locked"] == 1
    assert client.put("/api/nba/settings", json={"props_locked": False}).json()["props_locked"] is False
    assert nyk()["props_locked"] == 0
