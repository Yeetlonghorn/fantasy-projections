"""ADR 0019: fill-player minutes are fitted so the team's projected points equal its team total; prop players'
minutes move the other way inside the same position group; prop players' market stats never change."""
from __future__ import annotations

import pytest

from fp.model import nba_minutes as M

T = M.TEAM_MINUTES
EVEN = {"G": 0.4, "F": 0.4, "C": 0.2}
POS = {"pg": "PG", "sf": "SF", "c": "C", "pf": "PF", "fg": "SG", "ff": "SF", "fc": "C"}


def _team(**kw):
    # 4 prop players with pts props: 147.5 minutes, 74 points. 3 fill players (caps 40/40/36) share the other 94
    # minutes at 0.5 pts/min.
    prop = {"pg": {"minutes": 36.0, "pts": 25.0, "pts_rate": 0.7},
            "sf": {"minutes": 38.0, "pts": 20.0, "pts_rate": 0.6},
            "c": {"minutes": 36.0, "pts": 15.0, "pts_rate": 0.5},
            "pf": {"minutes": 37.5, "pts": 14.0, "pts_rate": 0.45}}
    prop.update(kw.pop("prop", {}))
    args = dict(fill_recent={"fg": 36.0, "ff": 34.0, "fc": 24.0}, positions=POS, mix=EVEN, prop=prop,
                fill_pts_rate={"fg": 0.5, "ff": 0.5, "fc": 0.5})
    args.update(kw)
    return args


def _total(res, args):
    pts = 0.0
    for p, d in args["prop"].items():
        pts += d["pts"] if d.get("pts") is not None else (d.get("pts_rate") or 0) * res["prop"][p]
    return pts + sum(args["fill_pts_rate"][p] * m for p, m in res["fill"].items())


def test_team_points_land_on_the_team_total_and_minutes_stay_at_target():
    args = _team()
    for implied in (74.0 + 35.0, 74.0 + 50.0):
        res = M.fit_points(implied, **args)
        assert res["points"] == pytest.approx(implied, abs=0.01)
        assert _total(res, args) == pytest.approx(implied, abs=0.01)
        assert sum(res["prop"].values()) + sum(res["fill"].values()) == pytest.approx(T, abs=0.01)
        assert res["flags"] == []


def test_fill_minutes_go_down_when_the_props_run_over_and_up_when_under():
    args = _team()
    base = M.fit_points(None, **args)
    assert base["fill_total"] == pytest.approx(base["baseline_fill"])
    low = M.fit_points(74.0 + 35.0, **args)
    high = M.fit_points(74.0 + 50.0, **args)
    assert low["fill_total"] < base["baseline_fill"] < high["fill_total"]
    assert sum(low["prop"].values()) > sum(args["prop"][p]["minutes"] for p in args["prop"])


def test_minutes_move_inside_the_position_group():
    # Only the guard group has a fill player, so lost fill minutes go to the prop guard only.
    args = _team(fill_recent={"fg": 30.0}, fill_pts_rate={"fg": 0.5})
    base = M.fit_points(None, **args)
    res = M.fit_points(74.0 + base["fill_total"] * 0.5 - 5.0, **args)   # 10 fewer fill minutes
    assert base["fill_total"] - res["fill_total"] == pytest.approx(10.0, abs=0.05)
    assert res["prop"]["pg"] - 36.0 == pytest.approx(10.0, abs=0.05)
    for p in ("sf", "c", "pf"):
        assert res["prop"][p] == pytest.approx(args["prop"][p]["minutes"])


def test_multi_position_prop_player_shares_his_groups():
    args = _team(fill_recent={"fc": 30.0}, fill_pts_rate={"fc": 0.5},
                 positions=dict(POS, pf="PF/C"))
    base = M.fit_points(None, **args)
    res = M.fit_points(74.0 + base["fill_total"] * 0.5 - 4.0, **args)   # 8 fewer fill minutes, all C
    gain_c, gain_pf = res["prop"]["c"] - 36.0, res["prop"]["pf"] - 37.5
    assert gain_c + gain_pf == pytest.approx(8.0, abs=0.05)
    # by minutes x share of C: c 36 x 1, pf 37.5 x 0.5
    assert gain_c / gain_pf == pytest.approx(36.0 / (37.5 * 0.5), rel=0.01)
    assert res["prop"]["pg"] == pytest.approx(36.0) and res["prop"]["sf"] == pytest.approx(38.0)


def test_prop_player_without_a_pts_prop_moves_with_his_minutes():
    args = _team(prop={"pf": {"minutes": 37.5, "pts": None, "pts_rate": 0.45}})
    implied = 60.0 + 0.45 * 37.5 + 47.0 - 5.0
    res = M.fit_points(implied, **args)
    assert _total(res, args) == pytest.approx(res["points"], abs=1e-6)
    assert res["points"] == pytest.approx(implied, abs=0.01)
    assert res["prop"]["pf"] > 37.5


def test_props_alone_over_the_total_give_fill_zero_and_a_flag():
    # 6 prop players, 38.5 minutes and 12 points each (72 points); one fill guard takes the other 10.5 minutes.
    prop = {k: {"minutes": 38.5, "pts": 12.0, "pts_rate": 0.4} for k in ("pg", "sf", "c", "pf", "p5", "p6")}
    args = _team(prop=prop, positions=dict(POS, p5="SG", p6="PF"), fill_recent={"fg": 10.0},
                 fill_pts_rate={"fg": 0.5})
    res = M.fit_points(70.0, **args)
    assert res["fill_total"] == pytest.approx(0.0) and all(m == 0 for m in res["fill"].values())
    assert sum(res["prop"].values()) == pytest.approx(T, abs=0.01)
    assert len(res["flags"]) == 1 and "prop players alone" in res["flags"][0] and "2.0 points" in res["flags"][0]
    assert res["flags"][0].startswith("points fit")


def test_the_48_minute_limit_is_never_passed_and_is_flagged():
    # The prop players have 4 minutes of room before 48 in all: the fill keeps the rest.
    args = _team(prop={"pg": {"minutes": 47.0, "pts": 25.0, "pts_rate": 0.7},
                       "sf": {"minutes": 47.0, "pts": 20.0, "pts_rate": 0.6},
                       "c": {"minutes": 47.0, "pts": 15.0, "pts_rate": 0.5},
                       "pf": {"minutes": 47.0, "pts": 14.0, "pts_rate": 0.45}})
    res = M.fit_points(74.0, **args)   # wants F = 0, but props can take only 4 more minutes
    assert max(res["prop"].values()) <= M.MAX_MINUTES + 1e-9
    assert sum(res["prop"].values()) == pytest.approx(4 * 48.0, abs=0.01)
    assert sum(res["fill"].values()) == pytest.approx(T - 4 * 48.0, abs=0.01)
    assert any("48-minute limit" in f for f in res["flags"])


def test_fill_caps_that_cannot_reach_the_total_are_flagged():
    args = _team()
    res = M.fit_points(200.0, **args)
    caps = sum(min(r * M.FILL_CAP_FACTOR, M.FILL_CAP_MINUTES) for r in args["fill_recent"].values())
    assert res["fill_total"] == pytest.approx(caps, abs=0.01)
    assert any("minutes caps" in f for f in res["flags"])


def test_warning_names_the_player_and_does_not_stop_the_fit():
    args = _team(warn=37.0, names={"c": "Giannis Antetokounmpo"})
    res = M.fit_points(74.0 + 35.0, **args)
    assert res["points"] == pytest.approx(109.0, abs=0.01)
    w = [f for f in res["flags"] if "Giannis" in f]
    assert len(w) == 1 and w[0] == "Giannis Antetokounmpo fitted to %.1f min (warning above 37)" % res["prop"]["c"]
    assert res["prop"]["c"] > 37.0


def test_no_team_total_keeps_todays_fill():
    args = _team()
    res = M.fit_points(None, **args)
    mins, _moved, _flag = M.team_fill(args["fill_recent"], POS, 147.5,
                                      M.group_minutes({p: d["minutes"] for p, d in args["prop"].items()}, POS),
                                      EVEN)
    assert res["fill"] == pytest.approx(mins) and res["flags"] == []
    assert res["prop"] == pytest.approx({p: d["minutes"] for p, d in args["prop"].items()})


def test_points_scale_clip_flag_has_no_rounding_ghost():
    # (implied - prop) / fill chosen so raw lands a hair over 1.15 by float error.
    k, flag = M.points_scale(100.0 + 1.3 * 20.0 + 1e-12, 100.0, 20.0)
    assert k == pytest.approx(1.15) and flag is None


def test_points_that_fall_as_fill_minutes_rise_still_fit():
    # A prop big without a pts prop scores 1.2/min, the fill players 0.3: points FALL as fill minutes rise.
    args = _team(prop={"c": {"minutes": 30.0, "pts": None, "pts_rate": 1.2}},
                 fill_pts_rate={"fg": 0.3, "ff": 0.3, "fc": 0.3})
    base = M.fit_points(None, **args)
    for target_pts in (base["points"] + 3.0, base["points"] - 3.0):
        res = M.fit_points(target_pts, **args)
        assert res["points"] == pytest.approx(target_pts, abs=0.01)
        assert not any("short" in f for f in res["flags"])


def test_fixed_points_count_in_the_team_total():
    args = _team()
    a = M.fit_points(74.0 + 40.0, **args)
    b = M.fit_points(74.0 + 40.0 + 12.0, fixed_points=12.0, **args)
    assert b["fill_total"] == pytest.approx(a["fill_total"], abs=0.01)
    assert b["points"] == pytest.approx(126.0, abs=0.01)


def test_a_player_over_the_warning_before_the_fit_is_not_flagged_unless_raised():
    args = _team(prop={"pg": {"minutes": 42.0, "pts": 25.0, "pts_rate": 0.7}}, warn=40.0, names={"pg": "Star"})
    base = M.fit_points(None, **args)
    up = M.fit_points(base["points"] + 5.0, **args)   # more fill minutes: prop players lose minutes
    assert up["prop"]["pg"] <= 42.0 and not any("Star" in f for f in up["flags"])
    down = M.fit_points(base["points"] - 20.0, **args)   # far fewer fill minutes: the guards lose some too
    assert down["prop"]["pg"] > 42.0 and any(f.startswith("Star fitted to") for f in down["flags"])


def test_without_the_cap_fill_players_go_past_1_5x_up_to_48():
    # ADR 0023: cap_factor None -> only the 48-minute limit holds the fill players.
    args = _team(cap_factor=None)
    res = M.fit_points(200.0, **args)
    assert max(res["fill"].values()) <= M.MAX_MINUTES + 1e-9
    assert res["fill_total"] > sum(min(r * 1.5, 40.0) for r in args["fill_recent"].values())
    assert any("48-minute limit" in f or "48-minute" in f for f in res["flags"])


def test_over_baseline_flags_name_players_past_the_factor():
    flags = M.over_baseline_flags({"a": 31.0, "b": 15.0, "c": 20.0}, {"a": 20.0, "b": 10.0, "c": 27.0}, 1.5,
                                  starters={"c"})
    assert flags == {"a": "31.0 min is 1.6x his 20.0-min baseline (flag above 1.5x)"}
    assert M.over_baseline_flags({"a": 31.0}, {"a": 20.0}, None) == {}
    assert M.over_baseline_flags({"c": 45.0}, {"c": 27.0}, 1.5, starters={"c"}) == {
        "c": "45.0 min is 1.7x his 27.0-min starter baseline (flag above 1.5x)"}
