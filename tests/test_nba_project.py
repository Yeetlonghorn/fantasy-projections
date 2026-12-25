from __future__ import annotations

import datetime as dt
import json

import pytest

from fp import nba_db, nba_markets
from fp.model import nba_project, nba_props

DAY = "2026-12-10"


@pytest.fixture
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    c.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) VALUES (?,?,?,?,?,?)", [
        ("A", "Alpha Guard", "alpha guard", "PG", "NYK", "Active"),
        ("B", "Beta Rookie", "beta rookie", "SG", "NYK", "Active"),
        ("C", "Gamma Combo", "gamma combo", "C", "BOS", "Active"),
        ("D", "Delta Off", "delta off", "SF", "MIA", "Active"),
        ("E", "Eps Full", "eps full", "PF", "BOS", "Active"),
    ])
    c.executemany("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                  "VALUES (?,?,?,?,?,?,?)", [
        ("2026-11-20_NYK_MIA", "2026-11-20", "NYK", "MIA", 2027, 2, "final"),
        ("2026-12-01_NYK_BOS", "2026-12-01", "NYK", "BOS", 2027, 2, "final"),
        ("2026-12-10_BOS_NYK", DAY, "BOS", "NYK", 2027, 2, "scheduled"),
    ])
    # A: 30 min (15 pts, 3 reb, 6 ast) and 20 min (5 pts, 1 reb, 0 ast); other stats 0.
    for gid, mins, pts, reb, ast in (("2026-11-20_NYK_MIA", 30, 15, 3, 6), ("2026-12-01_NYK_BOS", 20, 5, 1, 0)):
        c.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                  "pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,1,?,?,?,?,0,0,0,0)",
                  (gid, "1", "A", "x", "NYK", mins, pts, reb, ast))
    c.commit()
    return c


@pytest.fixture
def fixed_ranges(monkeypatch):
    """The old fixed ranges, so a market mean is exactly nba_props.consensus (ADR 0029 solves it again per player)."""
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "ranges", None)


def prop(con, pid, market, line=20.5, over=-110, under=-110, book="dk"):
    con.execute("INSERT INTO props (fetched_at, game_day, player_id, raw_name, market, book, line, over_price, under_price) "
                "VALUES (?,?,?,?,?,?,?,?,?)", ("2026-12-10T12:00:00Z", DAY, pid, "n", market, book, line, over, under))
    con.commit()


def stats(con, run, pid):
    return {r["stat"]: r for r in con.execute(
        "SELECT * FROM stat_projections WHERE run_id=? AND player_id=?", (run, pid))}


def test_all_seven_props_is_pure_market(con, fixed_ranges):
    for m in nba_db.STATS:
        prop(con, "E", m, line=5.5)
    cons = nba_props.consensus(con, DAY)
    run = nba_project.build_market_run(con, DAY)
    st = stats(con, run, "E")
    assert set(st) == set(nba_db.STATS)
    assert all(r["source"] == "market" and r["n_books"] == 1 for r in st.values())
    fp = con.execute("SELECT * FROM fp_projections WHERE run_id=? AND player_id='E'", (run,)).fetchone()
    want = nba_markets.dk_points({m: cons[("E", m)]["mean"] for m in nba_db.STATS})
    assert fp["bonus"] >= 0 and fp["mean"] == pytest.approx(want + fp["bonus"])   # #8: mean includes the DD/TD bonus
    assert fp["market_share"] == 1.0
    assert fp["scoring"] == "dk" and fp["name"] == "Eps Full" and fp["team"] == "BOS" and fp["opp"] == "NYK"
    assert fp["game_id"] == "2026-12-10_BOS_NYK" and fp["sd"] > 0 and fp["frozen_run_id"] is None
    # #6: no history -> league rates; minutes = implied minutes only (no recent minutes to blend)
    assert fp["minutes"] is not None and fp["minutes"] == pytest.approx(fp["implied_minutes"])
    assert fp["minutes_source"] == "props-position"


def test_pts_only_fills_other_stats(con, monkeypatch, fixed_ranges):
    from fp import nba_db
    own = {"half_life": None, "season_decay": 0.5, "shrinkage": 0.0}   # no shrinkage, no recency: hand rates below
    monkeypatch.setitem(nba_db.DEFAULT_SETTINGS, "rate_params", {s: own for s in nba_db.STATS})
    prop(con, "A", "pts", line=18.5)
    pts_mean = nba_props.consensus(con, DAY)[("A", "pts")]["mean"]
    run = nba_project.build_market_run(con, DAY)
    st = stats(con, run, "A")
    assert st["pts"]["source"] == "market"
    # #6: fill stats = per-minute rate x PROJECTED minutes (= implied, ADR 0015), not recent minutes.
    # rates: reb 4/50, ast 6/50 per minute. Implied minutes = 18.5-ish pts / 0.4 per minute, above recent 25.
    # 50 history minutes (< 150) -> 'props-thin'.
    fp = con.execute("SELECT * FROM fp_projections WHERE run_id=? AND player_id='A'", (run,)).fetchone()
    assert fp["recent_minutes"] == pytest.approx(25.0) and fp["minutes_source"] == "props-thin"
    assert fp["minutes"] == pytest.approx(fp["implied_minutes"]) and 25.0 < fp["minutes"] <= 48.0
    assert st["reb"]["source"] == "fill" and st["reb"]["n_books"] is None
    assert st["reb"]["mean"] == pytest.approx(4 / 50 * fp["minutes"])
    assert st["ast"]["mean"] == pytest.approx(6 / 50 * fp["minutes"])
    assert st["stl"]["mean"] == pytest.approx(0.0)
    assert fp["mean"] == pytest.approx(pts_mean + 1.25 * st["reb"]["mean"] + 1.5 * st["ast"]["mean"] + fp["bonus"])
    want_share = pts_mean / (pts_mean + 1.25 * st["reb"]["mean"] + 1.5 * st["ast"]["mean"])
    assert fp["market_share"] == pytest.approx(round(want_share, 3))
    assert fp["market_share"] < 1.0


def test_props_without_history_gets_position_rate_fill(con):
    # #6: no history -> pooled rates (no SG history here, so the league pool); only pts is market.
    prop(con, "B", "pts", line=10.5)
    run = nba_project.build_market_run(con, DAY)
    st = stats(con, run, "B")
    assert set(st) == set(nba_db.STATS)
    assert st["pts"]["source"] == "market" and all(st[s]["source"] == "fill" for s in st if s != "pts")
    fp = con.execute("SELECT * FROM fp_projections WHERE run_id=? AND player_id='B'", (run,)).fetchone()
    assert fp["minutes"] > 0 and fp["minutes_source"] == "props-position" and 0 < fp["market_share"] < 1


def test_combo_only_unmatched_and_no_game_ignored(con):
    prop(con, "C", "pts_reb", line=25.5)          # combo only
    prop(con, "D", "pts", line=15.5)              # MIA has no game
    prop(con, None, "pts", line=15.5)             # unmatched
    prop(con, "B", "pts", line=10.5)
    prop(con, "B", "pts_reb", line=15.5)
    run = nba_project.build_market_run(con, DAY)
    ids = {r[0] for r in con.execute("SELECT player_id FROM fp_projections WHERE run_id=?", (run,))}
    assert ids == {"B", "A"}  # A has no props but played for NYK recently: a fill player (#6)
    assert "pts_reb" in stats(con, run, "B")
    assert stats(con, run, "B")["pts_reb"]["source"] == "market"
    notes = con.execute("SELECT notes FROM projection_runs WHERE run_id=?", (run,)).fetchone()[0]
    assert notes.startswith("#8 sim: 1 with props, 1 filled")
    assert not stats(con, run, "C")


def test_no_props_returns_none_and_writes_nothing(con):
    prop(con, None, "pts")
    con.execute("DELETE FROM box_scores")  # no history -> no fill players either
    con.commit()
    assert nba_project.build_market_run(con, DAY) is None
    assert con.execute("SELECT COUNT(*) FROM projection_runs").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM fp_projections").fetchone()[0] == 0


def test_each_call_new_run(con):
    prop(con, "B", "pts")
    now = dt.datetime(2026, 12, 10, 12, tzinfo=dt.timezone.utc)
    r1 = nba_project.build_market_run(con, DAY, now=now)
    r2 = nba_project.build_market_run(con, DAY, now=now)
    assert r2 > r1
    row = con.execute("SELECT game_day, created_at FROM projection_runs WHERE run_id=?", (r2,)).fetchone()
    assert row["game_day"] == DAY and len(row["created_at"]) >= 19


def test_implied_minutes_use_the_settings_weights_and_old_runs_the_old_ones(con, monkeypatch, fixed_ranges):
    """ADR 0018: implied minutes weigh each stat by the settings' implied_weights; settings without the key (runs
    before it) use nba_minutes.BASE_WEIGHT (1 / .5 / .25)."""
    from fp.model import nba_minutes, nba_rates
    prop(con, "A", "pts", line=18.5)
    prop(con, "A", "ast", line=2.5)
    cons = nba_props.consensus(con, DAY)
    means = {m: cons[("A", m)]["mean"] for m in ("pts", "ast")}

    def implied(settings):
        run = nba_project.build_market_run(con, DAY)
        got = con.execute("SELECT implied_minutes FROM fp_projections WHERE run_id=? AND player_id='A'",
                          (run,)).fetchone()[0]
        rates = nba_rates.player_rates(con, DAY, settings, ["A"])["A"]["rates"]
        return got, rates

    s_new = nba_db.get_settings(con)
    got, rates = implied(s_new)
    want_new = nba_minutes.implied_minutes(means, rates, 25.0, s_new["implied_weights"])[0]
    want_old = nba_minutes.implied_minutes(means, rates, 25.0, nba_minutes.BASE_WEIGHT)[0]
    assert got == pytest.approx(want_new, abs=0.06) and abs(want_new - want_old) > 0.5
    monkeypatch.delitem(nba_db.DEFAULT_SETTINGS, "implied_weights")
    got_old, _ = implied(nba_db.get_settings(con))
    assert got_old == pytest.approx(want_old, abs=0.06)


def test_ranges_widen_the_spread_and_keep_the_points_average_and_a_run_without_them_is_unchanged(con):
    """ADR 0029 and 0038: the setting spreads the simulated games wider and leaves the points average at the first solve,
    where the one curve of Dec 21 lifted it; a run whose settings lack it is exactly the old projection."""
    prop(con, "E", "pts", line=20.5)
    first = nba_props.consensus(con, DAY)[("E", "pts")]["mean"]
    old = dict(nba_db.DEFAULT_SETTINGS)
    old.pop("ranges")
    now = dt.datetime(2026, 12, 10, 12, tzinfo=dt.timezone.utc)
    runs = {k: nba_project.compute_run(con, DAY, now, settings=s) for k, s in
            (("old", old), ("new", nba_db.DEFAULT_SETTINGS), ("dec21", dict(old, ranges=nba_db.RANGES_DEC21)))}
    mean = {k: next(r[2] for r in v["stat_rows"] if r[0] == "E" and r[1] == "pts") for k, v in runs.items()}
    assert mean["old"] == mean["new"] == first
    assert mean["dec21"] - mean["new"] > 0.1
    row = {k: next(r for r in v["fp_rows"] if r[0] == "E") for k, v in runs.items()}
    assert row["dec21"][15] > row["new"][15] > row["old"][15]             # sd of his simulated DK points


def test_a_run_uses_the_cut_in_its_settings_and_settings_without_one_the_old_cut(con, fixed_ranges):
    """ADR 0039: 8% off a one-sided price for new runs, 4.5% for a run stored without the setting."""
    prop(con, "E", "stl", line=1.5, under=None)
    new = nba_db.get_settings(con)
    assert new["one_sided_hold"] == 0.08
    old = dict(new)
    old.pop("one_sided_hold")
    for settings, hold in ((new, 0.08), (old, 0.045)):
        res = nba_project.compute_run(con, DAY, settings=settings)
        got = next(r[2] for r in res["stat_rows"] if r[0] == "E" and r[1] == "stl")
        assert got == pytest.approx(nba_props.consensus(con, DAY, hold)[("E", "stl")]["mean"])
    rid = nba_project.build_market_run(con, DAY)
    stored = json.loads(con.execute("SELECT settings FROM projection_runs WHERE run_id=?", (rid,)).fetchone()[0])
    assert stored["one_sided_hold"] == 0.08
