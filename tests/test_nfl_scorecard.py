"""NFL scorecard (fp.model.nfl_scorecard, ADR 0033 part 4): a finished week scored from its last run before kickoff."""
from __future__ import annotations

import json

import numpy as np
import pytest

from fp import scorecard
from fp.model import nfl_scorecard
from fp.model.nfl_scorecard import Week
from fp.model.project import run_projections
from tests.fixtures_quant import GAMES, TS, make_fixture_db

W = Week(2026, 13)
ZERO = {k: 0.0 for k in ("pass_att", "pass_cmp", "pass_yds", "pass_tds", "rush_att", "rush_yds", "targets", "rec",
                         "rec_yds", "rec_tds")}


@pytest.fixture()
def week(tmp_path, monkeypatch):
    """The model's mini slate, projected before kickoff and played: everyone did exactly what was projected."""
    yield from played(tmp_path, monkeypatch, True)


@pytest.fixture()
def old_week(tmp_path, monkeypatch):
    """The same from before whole games (ADR 0048): every player simulated by himself."""
    yield from played(tmp_path, monkeypatch, False)


def played(tmp_path, monkeypatch, box_sim):
    monkeypatch.setattr(nfl_scorecard, "FIRST_WEEK", W)
    con = make_fixture_db(tmp_path / "fp.db")
    gid, away, home, _s, _t, ko = GAMES[1]
    run = run_projections(con, *W, now="2026-12-06T08:00:00+00:00", no_props_hours=0, box_sim=box_sim)
    with con:
        con.execute("UPDATE projection_runs SET created_at='2026-12-06T08:00:00+00:00'")
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status)"
                    " VALUES (?,?,?,?,?,?,'final')", (gid, 2026, 13, ko, away, home))
        con.execute("UPDATE games SET status='final'")
        con.execute("UPDATE dk_salaries SET dk_avg_pts=10")
        means = {}
        for r in con.execute("SELECT player_id, stat, mean FROM stat_projections WHERE run_id=?", (run,)):
            means.setdefault(r["player_id"], {})[r["stat"]] = r["mean"]
        for r in con.execute("SELECT f.player_id, f.position, f.team, f.mean, p.gsis_id FROM fp_projections f JOIN players p"
                             " USING (player_id) WHERE f.run_id=? AND f.scoring='dk' AND f.position IN ('QB','RB','WR','TE')"
                             " AND f.mean>0", (run,)).fetchall():
            m = means[r["player_id"]]
            con.execute("INSERT INTO player_week_stats (season, week, gsis_id, player_id, position, team, offense_snaps, dk_pts,"
                        " %s) VALUES (%s)" % (", ".join(ZERO), ",".join("?" * (8 + len(ZERO)))),
                        (2026, 13, r["gsis_id"], r["player_id"], r["position"], r["team"], 40, r["mean"])
                        + tuple(m.get(k, 0.0) for k in ZERO))
            con.execute("INSERT INTO offense_snaps (season, week, team, search_name, snaps) SELECT 2026, 13, ?, search_name, 40"
                        " FROM players WHERE player_id=?", (r["team"], r["player_id"]))
    yield con
    con.close()


def rows_of(con):
    return {r["measure"]: (r["num"], r["den"], r["n"]) for r in con.execute("SELECT * FROM scorecard_rows WHERE kind='day'")}


def test_with_props_the_replay_gives_the_projections_of_the_run(week):
    """Same method, same prices: props on must come back exactly, so results equal to them leave no market miss."""
    rows, info = nfl_scorecard.measure_week(week, W)
    assert info["games"] == 2 and info["left_out"] == [] and "no_spread" not in info
    for v in ("vol.pass_att", "vol.rush_att", "vol.targets"):
        assert rows[v][1] == pytest.approx(0, abs=0.02) and rows[v][0] > 0.1     # and the props-off side does differ
    assert rows["points.miss"][0] == pytest.approx(0, abs=1e-6)


def test_ranges_place_every_player_who_played_and_was_projected(week):
    rows, _info = nfl_scorecard.measure_week(week, W)
    n = week.execute("SELECT COUNT(*) FROM player_week_stats WHERE week=13").fetchone()[0]
    assert rows["spread.props.inside"][2] + rows["spread.fill.inside"][2] == n
    assert rows["spread.props.inside"][0] == rows["spread.props.inside"][1]      # the projection itself is in his range
    assert rows["total.game"][:2] == (2.0, 2.0)
    assert rows["stats.props.pass_yds"][2] == 4 and rows["stats.props.targets"][2] == 15   # RB1, WR1, WR2, TE1; one is out
    for i in range(10):
        assert rows["tenth.props.%d" % i][1] == rows["spread.props.inside"][1]


def test_a_player_on_the_field_without_a_stat_scored_a_real_zero(week):
    """The stats file has no row for him. Left out, only the better games of small roles would count."""
    n = lambda: nfl_scorecard.measure_week(week, W)[0]["spread.fill.inside"][2]  # noqa: E731
    before = n()
    with week:
        week.execute("DELETE FROM player_week_stats WHERE week=13 AND player_id='NYG_WR4'")
    assert n() == before
    with week:
        week.execute("DELETE FROM offense_snaps WHERE week=13 AND search_name=(SELECT search_name FROM players"
                     " WHERE player_id='NYG_WR4')")
    assert n() == before - 1        # no snap either: he did not play


def test_past_games_without_a_stat_count_as_zero():
    from fp import db
    con = db.connect(":memory:")
    con.executemany("INSERT INTO offense_snaps (season, week, team, search_name, snaps) VALUES (2026,?,'KC','ab',9)",
                    [(10,), (11,), (13,)])
    results, past = {}, nfl_scorecard.defaultdict(dict, x={11: 4.0})
    nfl_scorecard._add_zeros(con, W, [{"player_id": "x", "team": "KC", "search_name": "ab"}], results, past)
    assert past["x"] == {10: 0.0, 11: 4.0} and results["x"]["dk_pts"] == 0


def test_prices_fetched_after_the_run_keep_a_game_out_of_the_props_off_test(week):
    with week:
        week.execute("UPDATE props SET fetched_at='2026-12-06T12:00:00+00:00' WHERE game_id=? AND fetched_at=?", (GAMES[0][0], TS))
    rows, info = nfl_scorecard.measure_week(week, W)
    assert info["left_out"] == [GAMES[0][0]]
    assert rows["vol.pass_att"][2] == 2 and rows["total.game"][2] == 2      # its ranges still count


def test_a_run_whose_spread_cannot_be_rebuilt_is_not_guessed(old_week):
    week = old_week
    with week:
        week.execute("UPDATE fp_projections SET p90=p90+1 WHERE player_id='KC_WR1'")
        week.execute("DELETE FROM dk_quantiles WHERE player_id='KC_WR1'")
    _rows, info = nfl_scorecard.measure_week(week, W)
    assert info["no_spread"] == 1


def test_a_real_zero_shares_the_place_of_the_simulated_zeros(old_week):
    """The saved spread is moved a hair to fit the mean; placed there, a 0 would look like one of his worst games ever."""
    week = old_week
    p = next(p for p in nfl_scorecard._projected(week, 1, GAMES[1][0]) if p["player_id"] == "NYG_WR4")
    _q, draws, _stats = nfl_scorecard._spread(W, p, [None] + [nfl_scorecard.nfl_ranges.NflRanges(week, *W, {}).for_player(
        p["player_id"], p["position"])])
    zeros = float((draws == 0).mean())
    assert zeros > 0.05
    assert scorecard.place(draws, 0.0)[1] == pytest.approx(zeros, abs=0.02)


def test_compare_measures_volume_and_rates_apart():
    def n(source="market", **kw):
        return {k: {"mean": kw.get(k, 0.0), "source": source} for k in ZERO}
    t = scorecard.Tally()
    on = {"a": n(targets=8.0, rec_yds=80.0, rec_tds=0.5), "b": n("model", targets=5.0, rec_yds=50.0)}
    off = {"a": n(targets=6.0, rec_yds=48.0, rec_tds=0.6), "b": n(targets=5.0, rec_yds=50.0)}
    real = {"a": dict(ZERO, targets=10.0, rec_yds=90.0, rec_tds=1.0), "b": dict(ZERO, targets=1.0)}
    nfl_scorecard.compare(t, on, off, {"a": {"rec_yds": (80, 3), "rec": (5, 3)}}, real)
    rows = t.rows()
    assert rows["vol.targets"] == (2.0, 2.0, 1)             # market missed by 2, ours by 4; b has no price
    assert rows["rate.rec_yds"] == (0.0, 10.0, 1)           # 10 a target gives 100, ours 8 gives 80: both miss by 10
    assert "rate.rec_tds" not in rows                       # no touchdown price: the market's rate would be ours


def test_the_market_side_is_the_price_not_the_blend():
    def n(**kw):
        return {k: {"mean": kw.get(k, 0.0), "source": "market"} for k in ZERO}
    t = scorecard.Tally()
    nfl_scorecard.compare(t, {"q": n(pass_att=30.0, pass_yds=270.0)}, {"q": n(pass_att=30.0, pass_yds=210.0)},
                          {"q": {"pass_yds": (240, 5), "pass_att": (32, 5)}}, {"q": dict(ZERO, pass_att=32.0, pass_yds=250.0)})
    assert t.rows()["vol.pass_att"] == (2.0, 0.0, 1)            # the price says 32 attempts, not the blended 30
    assert t.rows()["rate.pass_yds"][1] == pytest.approx(10)    # and 240 yards, not 270


def test_a_week_is_scored_once_and_again_when_its_stats_are_corrected(week):
    assert nfl_scorecard.score_due(week) == ["2026 week 13"] and nfl_scorecard.score_due(week) == []
    with week:
        week.execute("UPDATE player_week_stats SET dk_pts=dk_pts+6 WHERE week=13 AND player_id='KC_WR1'")
    assert nfl_scorecard.score_due(week) == ["2026 week 13"]
    s = scorecard.summary(week, "nfl", week)
    assert s["slates"] == 1 and s["first"] == "2026 week 13"
    assert [a["key"] for a in s["areas"]] == ["volume", "rates", "ranges", "own", "cash"]
    info = s["areas"][0]["measures"][0]
    assert info["info"] and info["level"] is None and info["text"].endswith("points")
    assert s["areas"][0]["level"] == "Not enough data"      # one week never gets a level


@pytest.mark.parametrize("change", ["UPDATE games SET status='scheduled' WHERE home_team='KC'",
                                    "DELETE FROM player_week_stats WHERE week=13 AND team='KC'",
                                    "DELETE FROM offense_snaps WHERE week=13 AND team='KC'"])
def test_a_week_waits_for_its_games_and_stats(week, change):
    with week:
        week.execute(change)
    assert nfl_scorecard.due(week) == []


def test_weeks_before_the_first_are_not_scored(week, monkeypatch):
    monkeypatch.setattr(nfl_scorecard, "FIRST_WEEK", Week(2026, 14))
    assert nfl_scorecard.due(week) == []


def test_it_changes_no_projection(week):
    tables = ("projection_runs", "stat_projections", "fp_projections", "dk_quantiles", "props", "player_week_stats")
    dump = lambda: json.dumps([[repr(tuple(r)) for r in week.execute("SELECT * FROM " + t)] for t in tables])  # noqa: E731
    before = dump()
    nfl_scorecard.score_due(week)
    assert dump() == before and np.isfinite([r[0] for r in rows_of(week).values()]).all()


def test_a_full_nfl_refresh_starts_the_scoring_and_an_odds_refresh_does_not(monkeypatch):
    from fp import pipeline, scorecard_job
    from fp.api import app as app_mod
    from fp.dfs import ownership_job
    started = []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: 1)
    monkeypatch.setattr(pipeline, "has_history", lambda con: True)
    monkeypatch.setattr(ownership_job, "start", lambda *a: None)
    monkeypatch.setattr(scorecard_job, "start", started.append)
    app_mod._refresh(odds_only=True)
    assert started == []
    app_mod._refresh(odds_only=False)
    assert started == ["nfl"]
