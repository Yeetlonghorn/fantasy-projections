"""Win chance of the week's fantasy matchup (fp.league.matchup, fp.league.store.week_matchup)."""
from __future__ import annotations

import json

import numpy as np
import pytest

from fp import db
from fp.league import espn, matchup, points, store
from tests import fake_espn
from tests.fixtures_quant import SEASON, WEEK
from tests.test_league import BEFORE, EARLY, SIGN_IN, connected, con, site  # noqa: F401 - fixtures


def versus(con, now=BEFORE):  # noqa: F811
    league, run = store.get(con, "777"), db.latest_run_id(con, SEASON, WEEK)
    return store.week_matchup(con, league, run, store.week_lineups(con, league, run, now), now)


def test_draws_keep_every_projection_and_its_spread(con, site):  # noqa: F811
    league = connected(con)
    run, rules = db.latest_run_id(con, SEASON, WEEK), store.league_rules(league)
    ids = ["KC_QB1", "KC_WR1", "PHI", "BUF_K1", "KC_RB1"]
    proj, got = points.league_points(con, run, rules), matchup.draws(con, run, rules, ids + ["nobody"])
    assert set(got) == set(ids)
    for pid in ids:
        assert got[pid].mean() == pytest.approx(proj[pid]["mean"]) and got[pid].std() == pytest.approx(proj[pid]["sd"], rel=.02)
    assert np.corrcoef(got["KC_QB1"], got["KC_WR1"])[0, 1] > 0.15       # a QB and his receiver rise together


def test_win_chance_counts_a_tie_half():
    assert matchup.win_chance(np.array([1., 2., 3., 0.1 + 0.2]), np.array([0., 2., 9., 0.3])) == 0.5


def test_matchup_against_the_opponents_espn_lineup(con, site):  # noqa: F811
    connected(con)
    m = versus(con)
    lu = store.week_lineups(con, store.get(con, "777"), db.latest_run_id(con, SEASON, WEEK), BEFORE)
    assert m["opponent"] == {"team_id": 2, "name": "The Rivals"} and m["through"] == WEEK and not m["over"]
    assert m["mine"]["total"] == pytest.approx(lu["current_points"])
    assert 0.9 < m["win"] <= m["win_optimal"] <= 1         # nine starters against two projected ones
    assert [p["name"] for p in m["players"] if p["why"] == "no_projection"] == ["Total Stranger"]
    assert m["theirs"]["left"] == 2
    # seen from the other side it is the rest of 100%
    store.set_my_team(con, "777", 2)
    assert versus(con)["win"] == pytest.approx(1 - m["win"])


def test_finished_players_count_espns_points(con, site):  # noqa: F811
    con.execute("UPDATE games SET status='final' WHERE game_id='2026_13_NYG_PHI'")
    mine = [fake_espn.played(e, 0.0 if e["playerId"] == 3 else 30.5) if e["playerId"] in (3, 8, 1) else e for e in fake_espn.MINE]
    others = [fake_espn.played(e, 12.25) if e["playerId"] == 22 else e for e in fake_espn.OTHERS]
    site.raw = fake_espn.answer(mine=mine, others=others)
    connected(con)
    m = versus(con, EARLY)
    points_of = {r["espn_id"]: r["points"] for r in con.execute("SELECT espn_id, points FROM league_players")}
    assert points_of[8] == 30.5 and points_of[3] == 0 and points_of[22] == 12.25
    assert points_of[1] is None                             # his game is not over: his points still move
    assert points_of[6] is None                             # ESPN sent no stats of his: not taken for a 0
    assert m["mine"]["scored"] == 30.5 and m["theirs"]["scored"] == 12.25 and m["theirs"]["left"] == 1


def test_decided_week(con, site):  # noqa: F811
    connected(con)                                          # projected before the games, synced again after them
    con.execute("UPDATE games SET status='final'")
    site.raw = fake_espn.answer(mine=[fake_espn.played(e, 10) for e in fake_espn.MINE],
                                others=[fake_espn.played(e, 20) for e in fake_espn.OTHERS])
    store.connect_league(con, "777", SEASON, SIGN_IN, EARLY)
    m = versus(con, EARLY)
    assert all(p["game"]["score"] is None for p in m["players"] if p["game"])      # final, but no score stored: none made up
    # the unmatched starter counts too once ESPN has his points
    assert m["over"] and m["win"] == 1 and m["theirs"]["total"] == 60 and m["mine"]["total"] == 90


def test_each_player_has_his_opponent_and_the_final_score(con, site):  # noqa: F811
    connected(con)
    con.execute("UPDATE games SET status='final', away_score=17, home_score=24 WHERE game_id='2026_13_NYG_PHI'")
    con.execute("UPDATE games SET status='in_progress', away_score=3, home_score=7 WHERE game_id<>'2026_13_NYG_PHI'")
    league, run = store.get(con, "777"), db.latest_run_id(con, SEASON, WEEK)
    games = {p["team"]: p["game"] for t in (1, 2) for p in store.roster(con, league, run, EARLY, t)}
    assert games["PHI"] == {"opp": "NYG", "home": True, "score": [24, 17]}
    assert games["KC"]["opp"] and games["KC"]["score"] is None          # still being played: no score that goes stale


def test_two_week_matchup_brings_the_first_weeks_points(con, site):  # noqa: F811
    site.raw = fake_espn.answer(matchup=fake_espn.versus(weeks=(12, 13, 14), home_before=(80.0,), away_before=(300.0,), adjustment=1.5))
    connected(con)
    m = versus(con)
    assert m["through"] == 14 and m["mine"]["before"] == 81.5 and m["theirs"]["before"] == 301.5 and m["win"] < 0.01


@pytest.mark.parametrize("change,why", [("bye", "no_opponent"), ("other", "no_matchup"), ("missing", "no_matchup"),
                                        ("old sync", "no_matchup")])
def test_no_matchup_is_said_and_never_stops_the_sync(con, site, change, why):  # noqa: F811
    if change == "bye":
        site.raw = fake_espn.answer(matchup=fake_espn.versus(away=None))
    elif change == "other":
        site.raw = fake_espn.answer(matchup=fake_espn.versus(home=3, away=2))
    elif change == "missing":
        del site.raw["league"]["schedule"]
    connected(con)
    if change == "old sync":
        con.execute("UPDATE leagues SET matchups=NULL")
    assert versus(con) == {"why": why}


def test_home_bonus_and_missing_earlier_points():
    raw = fake_espn.answer(matchup=fake_espn.versus(weeks=(12, 13), home_before=(80.0,), away_before=(70.0,)))
    raw["league"]["settings"]["scoringSettings"].update(homeTeamBonus=3, playoffHomeTeamBonus=9)
    pair = {"home": 1, "away": 2, "home_points": 83.0, "away_points": 70.0}
    assert espn.parse(raw)["matchups"] == {"weeks": [12, 13], "pairs": [pair]}
    del raw["league"]["schedule"][1]["away"]["pointsByScoringPeriod"]["12"]
    assert espn.parse(raw)["matchups"] is None              # never a made-up 0


def test_the_chance_is_saved_before_each_kickoff(con, site):  # noqa: F811
    connected(con)
    saved = [json.loads(r[0]) for r in con.execute("SELECT matchup FROM league_lineups")]
    assert len(saved) == 2 and all(s["win"] == versus(con)["win"] and s["players"] for s in saved)


def test_old_databases_get_the_new_columns(tmp_path):
    c = db.connect(tmp_path / "old.db")
    for table, col in (("leagues", "matchups"), ("league_players", "points"), ("league_lineups", "matchup")):
        c.execute(f"ALTER TABLE {table} DROP COLUMN {col}")
    c.commit()
    c.close()
    c = db.connect(tmp_path / "old.db")
    for table, col in (("leagues", "matchups"), ("league_players", "points"), ("league_lineups", "matchup")):
        assert col in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    c.close()


def test_the_time_a_finished_players_points_came_in_is_kept(con, site):  # noqa: F811
    con.execute("UPDATE games SET status='final' WHERE game_id='2026_13_NYG_PHI'")
    site.raw = fake_espn.answer(mine=[fake_espn.played(e, 30.5) if e["playerId"] in (8, 1) else e for e in fake_espn.MINE])
    connected(con)

    def at():
        return {r["espn_id"]: r["points_at"] for r in con.execute("SELECT espn_id, points_at FROM league_players")}
    first = at()
    assert first[8] and first[1] is None                    # 1: his game is not over
    con.execute("UPDATE games SET status='final'")
    store.connect_league(con, "777", SEASON, SIGN_IN, EARLY)
    assert at()[8] == first[8] and at()[1] == store._iso(EARLY) > first[8]
    con.execute("UPDATE league_players SET points_at=NULL")   # stored by an older version: by its last sync at the latest
    league = store.get(con, "777")
    run = db.latest_run_id(con, SEASON, WEEK)
    assert {p["final_at"] for p in store.roster(con, league, run, EARLY) if p["final"] is not None} == {store._iso(EARLY)}
