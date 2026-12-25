from __future__ import annotations

import math

import pytest
from scipy import stats

from fp import nba_db
from fp.model import nba_props, nba_team

DAY = "2026-12-10"
GID = DAY + "_BOS_NYK"


@pytest.fixture
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    c.execute("INSERT INTO games(game_id, game_day, away_team, home_team, status) VALUES(?,?,?,?,?)",
              (GID, DAY, "BOS", "NYK", "scheduled"))
    c.commit()
    return c


def prop(con, pid, market, book, line, over, under, t="2026-12-10T10:00:00Z"):
    con.execute("INSERT INTO props(fetched_at, game_day, game_id, player_id, raw_name, market, book, line, "
                "over_price, under_price) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (t, DAY, GID, pid, "x", market, book, line, over, under))
    con.commit()


def gl(con, book, t="2026-12-10T10:00:00Z", spread=None, total=None, hml=None, aml=None):
    con.execute("INSERT INTO game_lines(game_id, book, fetched_at, spread_home, total, home_ml, away_ml) "
                "VALUES(?,?,?,?,?,?,?)", (GID, book, t, spread, total, hml, aml))
    con.commit()


def tt(con, team, book, line, over=-110, under=-110, t="2026-12-10T10:00:00Z"):
    con.execute("INSERT INTO team_totals(game_id, team, book, fetched_at, line, over_price, under_price) "
                "VALUES(?,?,?,?,?,?,?)", (GID, team, book, t, line, over, under))
    con.commit()


def test_even_price_mean_above_line(con):
    prop(con, "p1", "pts", "dk", 24.5, -110, -110)
    m = nba_props.consensus(con, DAY)[("p1", "pts")]["mean"]
    assert 24.5 < m < 25.5


def test_over_favored_higher_mean(con):
    prop(con, "p1", "pts", "dk", 24.5, -110, -110)
    prop(con, "p2", "pts", "dk", 24.5, -150, 125)
    c = nba_props.consensus(con, DAY)
    assert c[("p2", "pts")]["mean"] > c[("p1", "pts")]["mean"]


def test_poisson_closed_form(con):
    prop(con, "p1", "stl", "dk", 0.5, 150, -190)
    from fp.model.devig import two_way_novig
    p = two_way_novig(150, -190)
    assert nba_props.consensus(con, DAY)[("p1", "stl")]["mean"] == pytest.approx(-math.log(1 - p))


def test_a_one_sided_price_loses_8_percent_whatever_the_stat(con):
    from fp.model.devig import two_way_novig
    prop(con, "p1", "stl", "dk", 0.5, 150, None)                 # over only: implied 40%
    prop(con, "p1", "pts_reb_ast", "dk", 38.5, -110, None)
    prop(con, "p2", "stl", "dk", 0.5, None, -150)                # under only: implied 60%
    prop(con, "p3", "stl", "dk", 0.5, 150, -190)
    c = nba_props.consensus(con, DAY)
    assert c[("p1", "stl")]["quotes"]["dk"] == (0.5, pytest.approx(0.4 / 1.08))
    assert c[("p1", "stl")]["mean"] == pytest.approx(-math.log(1 - 0.4 / 1.08))
    assert c[("p1", "pts_reb_ast")]["quotes"]["dk"] == (38.5, pytest.approx(110 / 210 / 1.08))
    assert c[("p2", "stl")]["quotes"]["dk"] == (0.5, pytest.approx(1 - 0.6 / 1.08))
    assert c[("p3", "stl")]["quotes"]["dk"] == (0.5, two_way_novig(150, -190))


def test_the_cut_of_an_older_run_changes_one_sided_prices_only(con):
    prop(con, "p1", "stl", "dk", 0.5, 150, None)
    prop(con, "p2", "stl", "dk", 0.5, 150, -190)
    new, old = nba_props.consensus(con, DAY), nba_props.consensus(con, DAY, nba_db.ONE_SIDED_HOLD_BEFORE)
    assert old[("p1", "stl")]["quotes"]["dk"] == (0.5, pytest.approx(0.4 / 1.045))
    assert old[("p2", "stl")] == new[("p2", "stl")]


def test_circa_weight_3x(con):
    prop(con, "p1", "pts", "circasports", 24.5, -110, -110)
    prop(con, "p1", "pts", "dk", 25.5, -110, -110)
    r = nba_props.consensus(con, DAY)[("p1", "pts")]
    a, b = r["books"]["circasports"], r["books"]["dk"]
    assert r["mean"] == pytest.approx((3 * a + b) / 4)


def test_outlier_dropped(con):
    for b in ("a", "b", "c"):
        prop(con, "p1", "pts", b, 24.5, -110, -110)
    prop(con, "p1", "pts", "bad", 40.5, -110, -110)
    r = nba_props.consensus(con, DAY)[("p1", "pts")]
    assert r["n_books"] == 3 and "bad" not in r["books"]


def test_combos_and_null_player(con):
    prop(con, "p1", "pts_reb_ast", "dk", 38.5, -110, -110)
    prop(con, "p1", "reb_ast", "dk", 9.5, -110, -110)
    prop(con, None, "pts", "dk", 24.5, -110, -110)
    c = nba_props.consensus(con, DAY)
    assert ("p1", "pts_reb_ast") in c and ("p1", "reb_ast") in c
    assert all(k[0] is not None for k in c) and len(c) == 2


def test_nfl_market_ignored(con):
    prop(con, "p1", "rec_yds", "dk", 60.5, -110, -110)
    assert nba_props.consensus(con, DAY) == {}


def test_team_total_even_mean_is_line(con):
    tt(con, "NYK", "dk", 112.5)
    tt(con, "BOS", "dk", 109.5)
    g = nba_team.game_implied(con, GID)
    assert g["home_implied"] == pytest.approx(112.5) and g["away_implied"] == pytest.approx(109.5)
    assert g["home_source"] == "team_total" == g["away_source"]


def test_spread_total_fallback(con):
    gl(con, "dk", spread=-5, total=220)
    g = nba_team.game_implied(con, GID)
    assert g["home_implied"] == pytest.approx(112.5) and g["away_implied"] == pytest.approx(107.5)
    assert g["home_source"] == "spread_total" and g["spread_home"] == -5 and g["total"] == 220


def test_mixed(con):
    gl(con, "dk", spread=-5, total=220)
    tt(con, "NYK", "dk", 115.5)
    g = nba_team.game_implied(con, GID)
    assert g["home_source"] == "team_total" and g["home_implied"] == pytest.approx(115.5)
    assert g["away_source"] == "spread_total" and g["away_implied"] == pytest.approx(107.5)


def test_moneyline_only(con):
    gl(con, "dk", hml=-200, aml=170, total=220)
    from fp.model.devig import two_way_novig
    p = two_way_novig(-200, 170)
    exp = -12.0 * stats.norm.ppf(p)
    c = nba_team.consensus_line(con, GID)
    assert c["spread_home"] == pytest.approx(exp) and exp < 0 and c["total"] == 220


def test_latest_snapshot_wins(con):
    gl(con, "dk", t="2026-12-10T09:00:00Z", spread=-3, total=210)
    gl(con, "dk", t="2026-12-10T11:00:00Z", spread=-5, total=220)
    c = nba_team.consensus_line(con, GID)
    assert c["spread_home"] == -5 and c["total"] == 220 and c["n_books"] == 1
    tt(con, "NYK", "dk", 100.5, t="2026-12-10T09:00:00Z")
    tt(con, "NYK", "dk", 110.5, t="2026-12-10T11:00:00Z")
    assert nba_team.consensus_team_total(con, GID, "NYK") == (pytest.approx(110.5), 1)


def test_day_implied_skips_empty(con):
    assert nba_team.day_implied(con, DAY) == {}
    gl(con, "dk", spread=-5, total=220)
    assert GID in nba_team.day_implied(con, DAY)


def test_team_total_prefers_two_sided_line(con):
    from fp.model.devig import two_way_novig
    tt(con, "NYK", "dk", 112.5, -150, -120)
    tt(con, "NYK", "dk", 110.5, -110, None)
    exp = 112.5 + 12.0 * stats.norm.ppf(two_way_novig(-150, -120))
    assert nba_team.consensus_team_total(con, GID, "NYK") == (pytest.approx(exp), 1)


def test_team_total_one_sided_only_used_when_alone(con):
    tt(con, "NYK", "dk", 110.5, -110, None)
    r = nba_team.consensus_team_total(con, GID, "NYK")
    assert r is not None and r[1] == 1 and r[0] > 110.5 - 1
