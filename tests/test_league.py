"""ESPN league sync: scoring rules -> league points, roster -> optimal lineup, sync, saved lineups."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from fp import db
from fp.league import espn, lineup, points, rules, store
from fp.model.project import run_projections
from fp.model.scoring import dst_points_allowed, DST_WEIGHTS
from fp.model import dst
from tests import fake_espn
from tests.fixtures_quant import SEASON, WEEK, make_fixture_db

EARLY, LATE = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc), datetime(2026, 12, 6, 21, 25, tzinfo=timezone.utc)
BEFORE = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def item(stat_id, pts, **over):
    return {"statId": stat_id, "points": pts, "pointsOverrides": {k.strip("s"): v for k, v in over.items()}}


def one(items, position, stats):
    """League points of one finished game."""
    r = rules.parse(items).by_position[position]
    return float(r.points(points._derived({k: np.array([float(v)]) for k, v in stats.items()}, position))[0])


# --------------------------------------------------------------------------- rules
def test_linear_every_and_bonus_rules():
    qb = {"pass_yds": 312, "pass_att": 40, "pass_cmp": 25, "pass_tds": 2, "pass_int": 1, "fumbles_lost": 1}
    assert one([item(3, 0.04), item(4, 4), item(20, -2), item(72, -2)], "QB", qb) == pytest.approx(12.48 + 8 - 4)
    assert one([item(8, 1)], "QB", qb) == 12                    # every 25 yards, whole steps only
    assert one([item(17, 3), item(18, 5)], "QB", qb) == 3       # 300-399, not 400+
    assert one([item(17, 3), item(18, 5)], "QB", {**qb, "pass_yds": 400}) == 5
    assert one([item(2, -1)], "QB", qb) == -15                  # incompletions
    assert one([item(73, -2)], "QB", qb) == -4                  # turnovers


def test_position_points_override():
    items = [item(53, 1, s6=1.5)]
    assert one(items, "TE", {"rec": 4}) == 6 and one(items, "WR", {"rec": 4}) == 4


@pytest.mark.parametrize("allowed,want", [(0, 5), (6, 4), (7, 3), (13, 3), (14, 1), (17, 1), (18, 0), (27, 0), (28, -1),
                                          (35, -3), (45, -3), (46, -5)])
def test_dst_uses_the_leagues_own_points_allowed_steps(allowed, want):
    zero = {k: 0 for k in ("sacks", "def_int", "fum_rec", "safety", "blocked_kick", "def_td", *dst.TD_PARTS)}
    assert one(fake_espn.DEFAULTS["settings"]["scoringSettings"]["scoringItems"], "DST",
               {**zero, "pts_allowed": allowed}) == want


def test_rules_we_do_not_project_are_named_not_estimated():
    r = rules.parse(fake_espn.DEFAULTS["settings"]["scoringSettings"]["scoringItems"], rules.OFFENSE + ("K", "DST"))
    named = {u["rule"]: u["positions"] for u in r.unscored}
    assert named["kickoff return TD"] == list(rules.OFFENSE) and named["2pt return"] == ["DST"]
    assert "60+ yard FG (counted as 50-59 yards)" in named
    assert r.yards_allowed and not any("yards allowed" in n for n in named)
    assert rules.parse([item(9999, 3)], ("QB",)).unscored == [
        {"rule": "ESPN rule number 9999", "positions": ["QB"], "points": 3.0}]


def test_points_the_league_gives_a_position_are_named_even_where_unusual():
    r = rules.parse([item(113, 0, **{"16": 1})], ("QB", "DST"))        # passes defensed, for the DST only
    assert r.unscored == [{"rule": "pass defensed", "positions": ["DST"], "points": 1.0}]
    assert not rules.parse([item(113, 1)], ("QB", "DST")).unscored


@pytest.mark.parametrize("sixty", [[], [item(201, 0)]])
def test_long_field_goals_without_a_rule_of_their_own_are_named(sixty):
    r = rules.parse([item(198, 5)] + sixty, ("QB", "K"))
    assert r.unscored == [{"rule": "60+ yard FG (counted as 50-59 yards)", "positions": ["K"], "points": 0.0}]
    assert not rules.parse([item(198, 5), item(201, 5)], ("K",)).unscored


def test_numbers_we_project_together_need_equal_points():
    same = rules.parse([item(107, 1), item(108, 1)], ("LB",))
    assert same.by_position["LB"].linear == {"tackles": 1.0} and not same.unscored
    split = rules.parse([item(107, 0.5), item(108, 1)], ("LB",))
    assert not split.by_position["LB"] and {u["rule"] for u in split.unscored} == {"solo tackle", "assisted tackle"}
    two = rules.parse([item(19, 2), item(26, 2)], ("QB",))      # catches score nothing: not the same
    assert not two.by_position["QB"] and len(two.unscored) == 2


# --------------------------------------------------------------------------- league points
@pytest.fixture()
def con(tmp_path):
    c = make_fixture_db(tmp_path / "t.db")
    c.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?,?)",
              ("2026_13_NYG_PHI", SEASON, WEEK, EARLY.isoformat(), "NYG", "PHI", "scheduled"))
    fake_espn.name_players(c)
    yield c
    c.close()


PPR_AS_ESPN = [item(3, .04), item(4, 4), item(20, -2), item(24, .1), item(25, 6), item(53, 1), item(42, .1), item(43, 6),
               item(72, -2), item(62, 2), item(80, 3), item(77, 4), item(198, 5), item(85, -1), item(86, 1), item(88, -1),
               item(109, 1)]
DK_AS_ESPN = [item(3, .04), item(4, 4), item(20, -1), item(24, .1), item(25, 6), item(53, 1), item(42, .1), item(43, 6),
              item(72, -1), item(62, 2), item(17, 3), item(18, 3), item(37, 3), item(38, 3), item(56, 3), item(57, 3)]


@pytest.mark.parametrize("items,scoring", [(PPR_AS_ESPN, "ppr"), (DK_AS_ESPN, "dk")])
def test_same_rules_give_the_sites_own_numbers(con, items, scoring):
    """Floor, Ceiling and bonuses come from the very games the run simulated."""
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    got = points.league_points(con, run, rules.parse(items))
    rows = [r for r in con.execute("SELECT * FROM fp_projections WHERE run_id=? AND scoring=? AND position!='DST'",
                                   (run, scoring))]
    assert len(rows) > 30
    for r in rows:
        for k in ("mean", "sd", "p10", "p50", "p90"):
            assert got[r["player_id"]][k] == pytest.approx(r[k], abs=1e-9), (r["player_id"], k)


def test_dst_games_are_the_runs_games(con):
    """With DraftKings' steps and TD points the rescored DST equals the site's."""
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    m = {r["stat"]: r["mean"] for r in con.execute(
        "SELECT stat, mean FROM stat_projections WHERE run_id=? AND player_id='PHI'", (run,))}
    inputs = json.loads(con.execute("SELECT inputs FROM sim_inputs WHERE run_id=? AND player_id='PHI'", (run,)).fetchone()[0])
    _, games = points.simulated_games("DST", "PHI", m, inputs, SEASON, WEEK)
    pts = sum(w * games[k] for k, w in DST_WEIGHTS.items()) + dst_points_allowed(games["pts_allowed"])
    r = con.execute("SELECT mean, p90 FROM fp_projections WHERE run_id=? AND player_id='PHI' AND scoring='dk'", (run,)).fetchone()
    assert pts.mean() == pytest.approx(r["mean"]) and np.percentile(pts, 90) == pytest.approx(r["p90"])
    assert np.array_equal(games["def_td"], games["int_td"] + games["fum_td"] + games["kick_td"])


@pytest.mark.parametrize("bonus", [[], [item(17, 3), item(8, 1), item(37, 3), item(56, 3)]])
def test_points_over_time_are_the_same_numbers(con, bonus):
    """run_means (My team's lines) takes a shorter way than league_points; it must land on the same mean."""
    r = rules.parse(fake_espn.DEFAULTS["settings"]["scoringSettings"]["scoringItems"] + bonus)
    run = run_projections(con, SEASON, WEEK)
    want = {pid: d["mean"] for pid, d in points.league_points(con, run, r).items()}
    for _ in range(2):          # worked out, then remembered
        got = points.run_means(con, [run], r)[run]
        assert set(got) == set(want) and all(got[p] == pytest.approx(want[p], abs=1e-9) for p in want)
    assert len(want) > 20
    one_player = sorted(want)[0]
    assert points.run_means(con, [run], r, [one_player, "nobody"])[run] == {one_player: pytest.approx(want[one_player], abs=1e-9)}


def test_started_players_points_never_move(con):
    r = rules.parse(DK_AS_ESPN + [item(i, p) for i, p in ((89, 5), (99, 1), (95, 2), (105, 6), (80, 3), (109, 1))])
    first = points.league_points(con, run_projections(con, SEASON, WEEK, now=BEFORE), r)
    con.execute("UPDATE props SET line=line+20 WHERE market IN ('rec_yds','rush_yds','pass_yds')")
    con.commit()
    second = points.league_points(con, run_projections(con, SEASON, WEEK, now=EARLY + timedelta(hours=1)), r)
    started = [p for p in first if p.startswith(("NYG", "PHI"))]
    assert {p[4:7] or "DST" for p in started} >= {"QB1", "K1", "LB1", "DST"}
    assert all(first[p] == second[p] for p in started)
    assert second["KC_WR1"]["mean"] > first["KC_WR1"]["mean"]


def test_a_run_from_before_league_scoring_has_no_league_points(con):
    run = run_projections(con, SEASON, WEEK, now=BEFORE)
    con.execute("DELETE FROM sim_inputs")
    con.execute("DELETE FROM box_sim_inputs")
    assert points.league_points(con, run, rules.parse(DK_AS_ESPN)) == {}


# --------------------------------------------------------------------------- lineup
RB, WR, FLEX, QB = 2, 4, 23, 0


def man(key, slot, pts, eligible, started=False, plays=True):
    return {"key": key, "slot": slot, "points": pts, "eligible": eligible + [20, 21], "started": started, "plays": plays}


def test_flex_is_used_best():
    ps = [man("a", RB, 10, [RB, FLEX]), man("b", 20, 12, [RB, FLEX]), man("c", FLEX, 9, [WR, FLEX]), man("d", WR, 8, [WR, FLEX])]
    got = lineup.optimize(ps, {RB: 1, WR: 1, FLEX: 1, 20: 5})
    assert {k for k, s in got.items() if s != 20} == {"a", "b", "c"} and got["c"] == WR
    assert lineup.total(ps, got) == 31


def test_no_better_lineup_means_no_changes():
    ps = [man("a", RB, 10, [RB, FLEX]), man("b", FLEX, 12, [RB, FLEX]), man("c", 20, 9, [RB, FLEX])]
    assert lineup.optimize(ps, {RB: 1, FLEX: 1, 20: 5}) == {"a": RB, "b": FLEX, "c": 20}


def test_started_players_stay_put():
    ps = [man("bad", RB, 1, [RB], started=True), man("good", 20, 20, [RB]), man("late", WR, 2, [WR]),
          man("done", 20, 30, [WR], started=True)]
    assert lineup.optimize(ps, {RB: 1, WR: 1, 20: 5}) == {"bad": RB, "good": 20, "late": WR, "done": 20}


def test_no_projection_stays_and_is_not_counted_and_ir_is_never_used():
    ps = [man("dl", 11, None, [11]), man("x", 20, 5, [11]), man("ir", 21, 50, [RB]), man("r", RB, 3, [RB])]
    got = lineup.optimize(ps, {11: 1, RB: 1, 20: 5, 21: 1})
    assert got == {"dl": 11, "x": 20, "r": RB}
    assert lineup.total(ps, got) == 3


def test_out_player_is_replaced_and_not_moved_around():
    ps = [man("out", RB, 0.0, [RB], plays=False), man("in", 20, 4, [RB]), man("bye", 20, 0.0, [WR], plays=False)]
    assert lineup.optimize(ps, {RB: 1, WR: 1, 20: 5}) == {"out": 20, "in": RB, "bye": 20}


def test_a_dst_projected_below_zero_still_starts():
    ps = [man("d", 16, -1.0, [16]), man("e", 20, -0.4, [16])]
    assert lineup.optimize(ps, {16: 1, 20: 5}) == {"d": 20, "e": 16}


# --------------------------------------------------------------------------- sync
@pytest.fixture()
def site(monkeypatch, tmp_path):
    s = fake_espn.Site()
    monkeypatch.setattr(espn.requests, "get", s.get)
    monkeypatch.setattr(espn, "RAW", tmp_path / "raw")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    return s


SIGN_IN = espn.SignIn(fake_espn.S2, fake_espn.SWID)


def connected(con, now=BEFORE):
    run_projections(con, SEASON, WEEK, now=BEFORE)
    store.connect_league(con, "777", SEASON, SIGN_IN, now)
    return store.get(con, "777")


def test_players_are_matched_and_the_rest_listed(con, site):
    league = connected(con)
    assert league["my_team_id"] == 1 and league["week"] == WEEK
    who = store.owners(con, league)
    assert who["KC_QB1"] == {"status": "mine", "team": "My Team"} and who["PHI"]["status"] == "mine"
    assert who["PHI_WR1"] == {"status": "taken", "team": "The Rivals"}
    assert who["NYG_WR1"]["status"] == "waivers" and "NYG_TE1" not in who
    assert [u["name"] for u in store.unmatched(con, league)] == ["Nobody Known", "Total Stranger"]


def test_a_wrong_espn_id_or_another_position_is_not_a_match(con, site):
    con.execute("UPDATE players SET espn_id='1' WHERE player_id='PHI_TE1'")     # Sleeper's id on the wrong man
    con.execute("UPDATE players SET espn_id='500' WHERE player_id='KC_WR2'")
    ps = [dict(espn._player(fake_espn.player(*p))) for p in
          ((1, "Kc QB1", "QB", "KC"), (500, "Patrick WR2", "WR", "BUF"), (3, "Kc LB1", "WR", "KC"))]
    store.match(con, ps)
    assert [p["player_id"] for p in ps] == ["KC_QB1", "KC_WR2", None]


def test_week_lineups(con, site):
    league = connected(con)
    got = store.week_lineups(con, league, db.latest_run_id(con, SEASON, WEEK), BEFORE)
    by = {p["name"]: p for p in got["players"]}
    assert by["Phi WRtwo"]["points"] == 0 and by["Phi WRtwo"]["why"] == "out"
    assert by["Nobody Known"]["why"] == "no_projection" and by["Nobody Known"]["optimal_slot"] == 20
    names = {p["key"]: p["name"] for p in got["players"]}
    assert {names[k] for k in got["start"]} == {"Phi RBone", "Buf WRtwo"} and "Phi WRtwo" in {names[k] for k in got["sit"]}
    assert got["gain"] == pytest.approx(got["optimal_points"] - got["current_points"]) and got["gain"] > 0
    assert "Buf WR1" not in {names.get(r[k]) for r in got["rows"] for k in ("current", "optimal")}      # IR
    # once PHI has kicked off its players stay, also on the bench
    later = store.week_lineups(con, league, db.latest_run_id(con, SEASON, WEEK), EARLY)
    assert {names[k] for k in later["start"]} == {"Buf WRtwo"} and {names[k] for k in later["sit"]} == {"Buf WRthree"}


def test_a_player_left_out_for_having_no_props_never_starts_and_says_why(con, site):
    """ADR 0047."""
    league = connected(con)
    con.execute("UPDATE props SET fetched_at=? WHERE fetched_at>'2026-12-06'", (BEFORE.isoformat(),))
    run = run_projections(con, SEASON, WEEK, now=BEFORE, no_props_hours=12)
    got = store.week_lineups(con, league, run, BEFORE)
    p = next(p for p in got["players"] if p["name"] == "Buf WRthree")
    assert (p["points"], p["why"], p["plays"], p["injury"], p["optimal_slot"]) == (0, "no_props", False, None, 20)


def test_bye_counts_as_zero_and_questionable_as_projected(con, site):
    con.execute("UPDATE players SET team='CHI' WHERE player_id='KC_WR1'")
    con.execute("INSERT INTO injuries (player_id,raw_name,team,status,source,updated_at) VALUES ('KC_RB1','x','KC','Questionable','sleeper','2026-12-06')")
    con.commit()
    site.raw = fake_espn.answer(mine=[fake_espn.entry(5, "Kc WR1", "WR", "CHI", 4), fake_espn.entry(2, "Kc RB1", "RB", "KC", 2)])
    con.execute("DELETE FROM dk_salaries WHERE player_id='KC_WR1'")
    con.execute("DELETE FROM props WHERE player_id='KC_WR1'")
    league = connected(con)
    run = db.latest_run_id(con, SEASON, WEEK)
    by = {p["player_id"]: p for p in store.week_lineups(con, league, run, BEFORE)["players"]}
    assert (by["KC_WR1"]["points"], by["KC_WR1"]["why"]) == (0.0, "bye")
    assert by["KC_RB1"]["injury"] == "Questionable" and by["KC_RB1"]["plays"]
    assert by["KC_RB1"]["points"] == points.league_points(con, run, store.league_rules(league))["KC_RB1"]["mean"] > 0


@pytest.mark.parametrize("break_it,says", [
    (lambda s: setattr(s, "down", espn.requests.ConnectionError("cookie " + fake_espn.S2)), "could not be reached"),
    (lambda s: setattr(s, "raw", {"league": {"oops": 1}, "waivers": {}}), "expected form"),
    (lambda s: setattr(s, "raw", {"league": None, "waivers": None}), "could not be read")])
def test_a_failed_sync_keeps_the_last_good_rosters(con, site, break_it, says):
    before = connected(con)
    espn.save_sign_in(SIGN_IN)
    rows = [tuple(r) for r in con.execute("SELECT * FROM league_players ORDER BY espn_id")]
    break_it(site)
    store.sync(con, "777", SEASON)
    after = store.get(con, "777")
    assert says in after["last_error"] and fake_espn.S2 not in after["last_error"]
    assert after["synced_at"] == before["synced_at"]
    assert [tuple(r) for r in con.execute("SELECT * FROM league_players ORDER BY espn_id")] == rows
    site.down, site.raw = None, fake_espn.answer(name="Renamed")
    store.sync(con, "777", SEASON)
    assert store.get(con, "777")["last_error"] is None and store.get(con, "777")["name"] == "Renamed"


def test_expired_sign_in_is_said(con, site):
    connected(con)
    espn.save_sign_in(espn.SignIn("x" * 30, fake_espn.SWID))
    store.sync(con, "777", SEASON)
    assert "expired" in store.get(con, "777")["last_error"]


def test_lineups_are_saved_before_each_kickoff_and_then_left_alone(con, site):
    connected(con)
    def saved():
        return {r["kickoff_utc"]: dict(r) for r in con.execute("SELECT * FROM league_lineups")}
    first = saved()
    assert list(sorted(first)) == [EARLY.isoformat(), LATE.isoformat()]
    p = {x["name"]: x for x in json.loads(first[EARLY.isoformat()]["players"])}
    assert p["Phi RBone"]["slot"] == 20 and p["Phi RBone"]["optimal_slot"] != 20
    # the Owner changes his lineup after the first kickoff: only the later game's row follows
    mine = [fake_espn.entry(e["playerId"], e["playerPoolEntry"]["player"]["fullName"], "WR", "BUF", 20)
            if e["playerId"] == 9 else e for e in fake_espn.MINE]
    site.raw = fake_espn.answer(mine=mine)
    got = store.download_all(["777"], SEASON)   # no sign-in saved: refused, nothing saved
    store.save_all(con, got, EARLY + timedelta(minutes=5), EARLY + timedelta(minutes=5))
    assert saved() == first
    espn.save_sign_in(SIGN_IN)
    store.save_all(con, store.download_all(["777"], SEASON), EARLY + timedelta(minutes=5), EARLY + timedelta(minutes=5))
    now = saved()
    assert now[EARLY.isoformat()] == first[EARLY.isoformat()]
    assert now[LATE.isoformat()]["saved_at"] > first[LATE.isoformat()]["saved_at"]
    assert now[LATE.isoformat()]["current_points"] < first[LATE.isoformat()]["current_points"]


def test_an_older_read_never_replaces_a_newer_one(con, site):
    """A refresh reads ESPN, the Owner presses Sync, the refresh then stores what it read."""
    connected(con)
    espn.save_sign_in(SIGN_IN)
    early = store.download_all(["777"], SEASON)
    site.raw = fake_espn.answer(name="Newer")
    store.save_all(con, store.download_all(["777"], SEASON), BEFORE + timedelta(minutes=2), BEFORE)
    newer = store.get(con, "777")
    store.save_all(con, early, BEFORE + timedelta(minutes=1), BEFORE)
    store.save_all(con, {"777": (None, "no answer")}, BEFORE + timedelta(minutes=1), BEFORE)
    assert store.get(con, "777") == newer and newer["name"] == "Newer"


def test_rosters_that_cannot_be_stored_are_said_and_kept(con, site, monkeypatch):
    before = connected(con)
    espn.save_sign_in(SIGN_IN)
    monkeypatch.setattr(store, "match", lambda *a: 1 / 0)
    store.sync(con, "777", SEASON)
    after = store.get(con, "777")
    assert "could not be stored" in after.pop("last_error") and before.pop("last_error") is None and after == before


def test_an_old_season_does_not_sync(con, site):
    connected(con)
    assert store.league_ids(con, SEASON - 1) == []
    assert store.league_ids(con, SEASON) == store.league_ids(con, SEASON + 1) == ["777"]


def test_no_lineup_from_a_run_without_league_points(con, site):
    league = connected(con)
    con.execute("DELETE FROM sim_inputs")
    con.execute("DELETE FROM box_sim_inputs")
    con.execute("DELETE FROM league_lineups")
    con.commit()
    assert store.week_lineups(con, league, db.latest_run_id(con, SEASON, WEEK), BEFORE) is None
    assert store.save_lineups(con, "777", BEFORE) == 0


def test_owner_picked_team_survives_a_sync_without_sign_in(con, site):
    site.private = False
    store.connect_league(con, "777", SEASON, None, BEFORE)
    assert store.get(con, "777")["my_team_id"] is None
    assert store.week_lineups(con, store.get(con, "777"), None, BEFORE) is None
    store.set_my_team(con, "777", 2)
    store.sync(con, "777", SEASON)
    assert store.get(con, "777")["my_team_id"] == 2


def test_a_league_scored_by_categories_is_refused(con, site):
    site.raw["league"]["settings"]["scoringSettings"]["scoringType"] = "H2H_CATEGORY"
    with pytest.raises(espn.LeagueError, match="categories"):
        store.connect_league(con, "777", SEASON, SIGN_IN)
    assert store.league_ids(con) == []


def test_sign_in_is_tidied_or_refused():
    got = espn.clean_sign_in(f' "espn_s2={fake_espn.S2}" ', fake_espn.SWID.strip("{}").lower())
    assert got == SIGN_IN and fake_espn.S2 not in repr(got) + str(got) + f"{got}"
    assert espn.clean_sign_in(" ", "") is None
    for s2, swid in ((fake_espn.S2, ""), ("", fake_espn.SWID), (fake_espn.S2 + "; a=b", fake_espn.SWID),
                     (fake_espn.S2 + "\r\nX: y", fake_espn.SWID), (fake_espn.S2, "{nope}")):
        with pytest.raises(espn.LeagueError) as e:
            espn.clean_sign_in(s2, swid)
        assert fake_espn.S2 not in str(e.value)


def test_league_number():
    assert espn.league_number("https://fantasy.espn.com/football/team?leagueId=123456&teamId=3") == "123456"
    assert espn.league_number(" 99 ") == "99"
    with pytest.raises(espn.LeagueError):
        espn.league_number("my league")
