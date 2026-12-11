"""ADR 0015: prop minutes are implied minutes (no recent blend); the team fill places what the prop players leave
of the target by position group; thin histories are pulled toward the position rate."""
from __future__ import annotations

import pytest

from fp import nba_db
from fp.model import nba_minutes as M
from fp.model import nba_rates

T = M.TEAM_MINUTES
EVEN = {"G": 0.4, "F": 0.4, "C": 0.2}


def test_projected_minutes_are_implied_not_blended():
    assert M.projected_minutes(40.0, 25.0) == 40.0
    assert M.projected_minutes(55.0, 30.0) == M.MAX_MINUTES
    assert M.projected_minutes(None, 22.0) == 22.0
    assert M.projected_minutes(None, None) is None


def test_position_groups():
    assert M.position_groups("PG/SG") == {"G": 1.0}
    assert M.position_groups("SG/SF") == {"G": 0.5, "F": 0.5}
    assert M.position_groups("PF/C") == {"F": 0.5, "C": 0.5}
    g = M.position_groups("PG/SG/SF")
    assert g["G"] == pytest.approx(2 / 3) and g["F"] == pytest.approx(1 / 3)
    assert M.position_groups("C") == {"C": 1.0} and M.position_groups("F") == {"F": 1.0}
    assert M.position_groups(None) == {g: pytest.approx(1 / 3) for g in M.GROUPS}


def test_fill_lands_exactly_on_the_target():
    recent = {"g": 30.0, "f": 30.0, "c": 25.0, "b": 15.0}
    pos = {"g": "PG", "f": "SF", "c": "C", "b": "PF"}
    mins, moved, flag = M.team_fill(recent, pos, 120.0, {"G": 60.0, "F": 40.0, "C": 20.0}, EVEN)
    assert sum(mins.values()) == pytest.approx(T - 120.0)
    assert flag is None and moved == pytest.approx(0.0)


def test_prop_minutes_over_target_give_fill_zero_and_a_flag():
    mins, _, flag = M.team_fill({"a": 20.0, "b": 10.0}, {"a": "PG", "b": "C"}, 250.0,
                                {"G": 100.0, "F": 100.0, "C": 50.0}, EVEN)
    assert mins == {"a": 0.0, "b": 0.0}
    assert "250.0" in flag and "over" in flag


def test_props_just_under_target_fill_only_the_rest_no_floor():
    # The old fill floored its scale at 0.5x and pushed teams over the target; now the fill takes only what is left.
    mins, _, flag = M.team_fill({"a": 30.0, "b": 30.0}, {"a": "PG", "b": "C"}, 235.0,
                                {"G": 95.0, "F": 95.0, "C": 45.0}, EVEN)
    assert sum(mins.values()) == pytest.approx(T - 235.0) and flag is None


def test_the_open_group_goes_to_its_position():
    # Props cover the guards and forwards; the 48 center minutes go to the center, not the equal-minutes guard.
    mins, _, _ = M.team_fill({"g": 30.0, "c": 30.0}, {"g": "SG", "c": "C"}, T - 48.0,
                             {"G": 96.6, "F": 96.6, "C": 0.0}, EVEN)
    assert mins["c"] == pytest.approx(40.0)            # capped at 40 ...
    assert mins["g"] == pytest.approx(8.0)             # ... the rest spills to the guard
    assert sum(mins.values()) == pytest.approx(48.0)


def test_a_group_with_no_fill_player_spills_to_the_others():
    mins, moved, flag = M.team_fill({"g": 20.0, "f": 20.0}, {"g": "PG", "f": "SF"}, T - 30.0,
                                    {"G": 80.0, "F": 80.0, "C": 21.5}, EVEN)
    assert moved > 0 and sum(mins.values()) == pytest.approx(30.0) and flag is None


def test_caps_that_cannot_reach_the_target_are_flagged():
    mins, _, flag = M.team_fill({"a": 10.0}, {"a": "PG"}, 100.0, {"G": 40.0, "F": 40.0, "C": 20.0}, EVEN)
    assert mins["a"] == pytest.approx(15.0)
    assert "capped" in flag


def _con(tmp_path, a_minutes):
    c = nba_db.connect(tmp_path / "nba.db")
    c.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status) "
                  "VALUES (?,?,?,?,?,?)", [("A", "A", "a", "PG", "NYK", "Active"), ("V", "V", "v", "PG", "BOS", "Active")])
    c.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
              "VALUES ('g1','2026-12-01','BOS','NYK',2027,2,'final')")
    # A scores 1.0 pts/min over a_minutes; V scores 0.5 pts/min over 10,000 minutes (dominates the PG pool).
    for pid, mins, pts in (("A", a_minutes, a_minutes), ("V", 10000, 5000)):
        c.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, minutes, "
                  "pts, reb, ast, fg3m, stl, blk, tov) VALUES ('g1',?,?,?,?,1,1,?,?,0,0,0,0,0,0)",
                  ("e" + pid, pid, pid, "NYK", mins, pts))
    c.commit()
    return c


def test_thin_history_rates_are_pulled_toward_the_position_rate(tmp_path):
    con = _con(tmp_path, 150)
    settings = {"rate_params": {s: {"half_life": None, "season_decay": 0.5, "shrinkage": 150.0} for s in nba_rates.nba_db.STATS}}
    r = nba_rates.player_rates(con, "2026-12-10", settings, ["A", "V"])
    pool = (150 + 5000) / (150 + 10000)
    assert r["A"]["rates"]["pts"] == pytest.approx((150 + 150 * pool) / 300)   # halfway at 150 minutes
    assert r["A"]["rate_source"] == "history"
    assert r["V"]["rates"]["pts"] == pytest.approx(0.5, abs=0.01)              # a veteran barely moves
