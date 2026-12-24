"""Player ranges (ADR 0029): the shared math, the price solver agreeing with the simulation, and old behaviour kept."""
from __future__ import annotations

import numpy as np
import pytest

from fp import nba_db
from fp.model import nba_ranges, nba_simulate, nfl_ranges, props, ranges, simulate


# ---------------- shared math ----------------
def test_blend_factor_leans_on_his_own_games_as_they_pile_up():
    # 10 games' worth of everyone; his misses are twice the usual size
    f = [float(ranges.blend_factor(2.0 * n, n, 10.0)) for n in (0, 10, 90)]
    assert f == pytest.approx([1.0, 1.5, 1.9])
    assert float(ranges.blend_factor(2.0 * 90, 90, None, 0.9)) == pytest.approx(0.9)     # own history switched off


def test_past_sums_never_include_the_game_itself_and_fade_by_season():
    player, season = np.array([0, 1, 0, 0]), np.array([2026, 2026, 2026, 2027])
    before, after, last = ranges.past_sums(player, season, np.array([[1.0], [5.0], [2.0], [4.0]]), 0.5)
    assert before[:, 0].tolist() == [0.0, 0.0, 1.0, 1.5]       # (1 + 2) x 0.5 before the new season's game
    assert after[:, 0].tolist() == [5.5, 5.0] and last.tolist() == [2027, 2026]


def test_negative_binomial_has_the_asked_for_variance():
    mu, r = 20.0, float(ranges.nb_size(20.0, 1.2, 2.5, 0.01))
    assert mu + mu * mu / r == pytest.approx(1.2 * (2.5 * mu + 0.01 * mu * mu))
    k = np.arange(0, 200)
    pmf = np.exp(ranges.nb_logpmf(k, mu, r))
    assert pmf.sum() == pytest.approx(1.0) and pmf[:21].sum() == pytest.approx(float(ranges.nb_cdf(20.7, mu, r)))
    assert float(ranges.nb_cdf(-1, mu, r)) == 0.0


# ---------------- NBA ----------------
def _nba_con(games=40, swing=4):
    """A: steady scorer, B: same average but scores swing far more, C: a player with no games."""
    con = nba_db.sqlite3.connect(":memory:")
    con.row_factory = nba_db.sqlite3.Row
    con.executescript(nba_db.SCHEMA + nba_db.CASH_SCHEMA)
    nba_db._migrate(con)
    con.executemany("INSERT INTO players (player_id, full_name, search_name, position) VALUES (?,?,?,?)",
                    [(p, p, p.lower(), "SG") for p in "ABC"])
    import datetime as dt
    for i in range(games):
        day = (dt.date(2026, 10, 25) + dt.timedelta(days=i)).isoformat()
        con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,'BOS','NYK',2027,2,'final')", (day, day))
        s = 1 if i % 2 else -1
        for p, d in (("A", swing), ("B", 3 * swing)):
            con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, "
                        "minutes, pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,'NYK',1,1,30,?,5,4,2,1,1,2)",
                        (day, p, p, p, 20 + s * d))
    return con


DAY = "2026-12-20"


def test_a_player_whose_points_swing_gets_a_wider_range_only_from_past_games():
    con = _nba_con()
    settings = dict(nba_db.DEFAULT_SETTINGS, ranges=nba_db.RANGES_DEC21)
    r = nba_ranges.PlayerRanges(con, DAY, settings)
    assert r.factor("B", "pts") > r.factor("C", "pts") == 1.0 > r.factor("A", "pts")
    assert r.factor("B", "fg3m") == 1.0                       # threes: his own history adds nothing (k None)
    # a wild game on the day itself changes nothing
    con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                "VALUES ('x',?,'BOS','NYK',2027,2,'final')", (DAY,))
    con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, pts) "
                "VALUES ('x','A','A','A','NYK',1,1,30,70)")
    assert nba_ranges.PlayerRanges(con, DAY, settings).factor("A", "pts") == r.factor("A", "pts")


@pytest.mark.parametrize("stat,line,p", [("pts", 24.5, 0.5), ("pts", 24.5, 0.58), ("reb", 7.5, 0.5), ("ast", 6.5, 0.45),
                                         ("fg3m", 2.5, 0.5), ("blk", 1.5, 0.4)])
@pytest.mark.parametrize("pid,minutes", [("B", 34.0), ("C", 18.0)])
def test_nba_simulated_games_land_over_the_line_as_often_as_the_price_says(stat, line, p, pid, minutes):
    r = nba_ranges.PlayerRanges(_nba_con(), DAY, dict(nba_db.DEFAULT_SETTINGS, ranges=nba_db.RANGES_DEC21))
    single = {pid: {stat: {"mean": line, "n_books": 1, "books": {"x": line}, "quotes": {"x": (line, p)}}}}
    mean = r.resolve(single, {pid: minutes})[pid][stat]["mean"]
    mine = r.for_player(pid, minutes, True)
    rng = np.random.default_rng(5)
    m = np.clip(rng.normal(minutes, mine["minutes_sd"], 200000), 0, 48)
    draws = nba_simulate._draw_range(rng, mean, m / m.mean(), *mine["stats"][stat])
    assert (draws > line).mean() == pytest.approx(p, abs=0.006)
    assert single[pid][stat]["mean"] == line                  # the shared consensus is not changed in place


def test_nba_stats_without_a_fitted_range_keep_their_mean():
    assert "tov" not in nba_db.DEFAULT_RANGES["stats"]
    r = nba_ranges.PlayerRanges(_nba_con(), DAY, nba_db.DEFAULT_SETTINGS)
    c = {"mean": 2.2, "n_books": 1, "books": {"x": 2.2}, "quotes": {"x": (2.5, 0.5)}}
    assert r.resolve({"A": {"tov": c}}, {"A": 30.0})["A"]["tov"] == c


def test_nba_player_with_no_minutes_or_history_still_simulates():
    r = nba_ranges.PlayerRanges(_nba_con(games=0), DAY, nba_db.DEFAULT_SETTINGS)
    for minutes in (None, 0.0, 12.0):
        s = nba_simulate.simulate_player({"pts": 6.0, "tov": 0.0}, minutes, 1, ranges=r.for_player("C", minutes, False))
        assert s["p10"] <= s["mean"] <= s["p90"]


# ---------------- NFL ----------------
CFG = nfl_ranges.params()


def _nfl(rows=(), season=2026, week=15):
    from fp import db
    con = db.sqlite3.connect(":memory:")
    con.row_factory = db.sqlite3.Row
    con.executescript(db.SCHEMA)
    con.executemany("INSERT INTO player_week_stats (season, week, gsis_id, player_id, position, rush_att, rush_yds, "
                    "targets, rec, rec_yds) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    return nfl_ranges.NflRanges(con, season, week, {}, CFG)


def test_nfl_file_only_holds_parts_that_beat_the_old_range():
    assert set(CFG["volume"]) == {"pass", "rush", "rec"} and set(CFG["yards"]) == {"rush", "rec"}


def test_nfl_own_history_and_position_move_the_range():
    steady = [(2026, w, "s", "S", "RB", 15, 65, 0, 0, 0) for w in range(1, 15)]
    wild = [(2026, w, "w", "W", "RB", 4 if w % 2 else 26, 65, 0, 0, 0) for w in range(1, 15)]
    r = _nfl(steady + wild)
    f = {p: r.for_player(p, "RB")["rush"]["volume"][0] for p in ("S", "W", "new")}
    assert f["S"] < f["new"] < f["W"]
    assert r.for_player("new", "QB")["rush"]["volume"][0] < f["new"]          # quarterbacks' carries vary less
    assert _nfl(steady + wild + [(2026, 15, "s", "S", "RB", 40, 200, 0, 0, 0)]).for_player("S")["rush"] == \
        r.for_player("S")["rush"]                                             # the week itself is not used


def _price(mkts):
    return {("P", m): {"mean": 1.0, "n_books": 1, "books": {"x": 1.0}, "quotes": {"x": q}} for m, q in mkts.items()}


@pytest.mark.parametrize("pos,mkts", [
    ("WR", {"rec": (4.5, 0.55), "rec_yds": (58.5, 0.5)}), ("TE", {"rec_yds": (31.5, 0.47)}),
    ("RB", {"rush_yds": (64.5, 0.5)}), ("QB", {"pass_att": (33.5, 0.5), "pass_cmp": (21.5, 0.5), "pass_yds": (244.5, 0.52)}),
    ("QB", {"pass_yds": (230.5, 0.5)}), ("QB", {"pass_yds": (294.5, 0.5)}), ("RB", {"rush_yds": (120.5, 0.5)})])
def test_nfl_simulated_games_land_over_the_line_as_often_as_the_price_says(pos, mkts):
    r = _nfl()
    out = nfl_ranges.resolve_market(_price(mkts), r, {"P": pos})
    means = {m: out[("P", m)]["mean"] for m in mkts}
    if "rec_yds" in means:
        means.setdefault("rec", means["rec_yds"] / r.yards_per_touch("rec", "P", pos))
        means["targets"] = means["rec"] / 0.68
    if "rush_yds" in means:
        means["rush_att"] = means["rush_yds"] / r.yards_per_touch("rush", "P", pos)
    if "pass_yds" in means:
        means.setdefault("pass_cmp", means["pass_yds"] / r.yards_per_touch("pass", "P", pos))
        means.setdefault("pass_att", means["pass_cmp"] / nfl_ranges.COMPLETION_RATE)
    draws = simulate.simulate_stats(means, 200000, seed=3, ranges=r.for_player("P", pos))
    for m, (line, p) in mkts.items():
        assert (draws[m] > line).mean() == pytest.approx(p, abs=0.012), m


def test_nfl_other_markets_and_no_ranges_change_nothing():
    m = _price({"anytime_td": (0.5, 0.4), "rush_rec_yds": (80.5, 0.5), "rec_yds": (50.5, 0.5)})
    new = nfl_ranges.resolve_market(m, _nfl(), {"P": "WR"})
    assert new[("P", "anytime_td")] == m[("P", "anytime_td")] and new[("P", "rush_rec_yds")] == m[("P", "rush_rec_yds")]
    assert new[("P", "rec_yds")]["mean"] > 50.5 and m[("P", "rec_yds")]["mean"] == 1.0
    from fp import db
    off = nfl_ranges.NflRanges(db.sqlite3.connect(":memory:"), 2026, 15, {}, {})
    assert nfl_ranges.resolve_market(m, off, {}) == m and off.for_player("P") == {}


def test_consensus_keeps_each_books_quote():
    row = {"player_id": "P", "market": "rec", "book": "x", "fetched_at": "t", "line": 4.5, "over_price": -110, "under_price": -110}
    c = props.consensus_from_rows([row])[("P", "rec")]
    assert c["quotes"]["x"] == (4.5, pytest.approx(0.5)) and set(c["books"]) == {"x"}


def test_nfl_run_falls_back_to_the_old_ranges_when_they_fail(tmp_path, monkeypatch):
    from fp.model import project
    from tests.fixtures_quant import make_fixture_db
    con = make_fixture_db(tmp_path / "fp.db")
    old = project.run_projections(con, 2026, 13, ranges_cfg={})

    def broken(*_a):
        raise ValueError("boom")
    monkeypatch.setattr(project, "resolve_market", broken)
    new = project.run_projections(con, 2026, 13)
    q = "SELECT player_id, mean, p10, p90 FROM fp_projections WHERE run_id=? AND scoring='dk' ORDER BY player_id"
    assert [tuple(r) for r in con.execute(q, (new,))] == [tuple(r) for r in con.execute(q, (old,))]
    assert "old fixed ranges used: boom" in con.execute("SELECT notes FROM projection_runs WHERE run_id=?", (new,)).fetchone()[0]
