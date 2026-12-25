"""No prop by kickoff means he does not play (ADR 0047): the rule, a run with it, and everything that reads the run."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from fp import db, injuries
from fp.dfs import cash
from fp.ids import surname
from fp.model import nfl_scorecard, no_props, no_props_check
from fp.model.nfl_scorecard import Week
from fp.model.no_props import Prices, not_playing
from fp.model.project import run_projections
from fp.optimizer import dk
from tests.fixtures_quant import GAMES, SEASON, TS, WEEK, make_fixture_db

KICKOFF = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)     # NYG @ PHI
NOW = KICKOFF - timedelta(hours=1)
ROLES = [("QB1", "QB"), ("RB1", "RB"), ("WR1", "WR"), ("WR2", "WR"), ("TE1", "TE"), ("RB2", "RB"), ("WR3", "WR"), ("QB2", "QB")]


# --------------------------------------------------------------------------- the rule
def _roster(**avail):
    return [{"pid": r, "name": "Joe Player" + r, "pos": pos, "team": "NYG", "avail": avail.get(r, 1.0)} for r, pos in ROLES]


def _prices(n=5, age=timedelta(minutes=5), unmatched=()):
    return Prices({r: NOW - age for r, _pos in ROLES[:n]}, {"NYG": set(unmatched)})


def _out(roster=None, prices=None, kickoff=KICKOFF, now=NOW, hours=12):
    return not_playing(roster or _roster(), prices or _prices(), kickoff, now, hours)


def test_backs_and_receivers_without_a_prop_do_not_play_quarterbacks_are_left_alone():
    assert _out() == {"RB2", "WR3"}


def test_it_waits_for_the_last_hours_before_kickoff():
    assert _out(now=KICKOFF - timedelta(hours=12), prices=Prices({r: KICKOFF - timedelta(hours=12) for r, _ in ROLES[:5]}, {}))
    assert _out(now=KICKOFF - timedelta(hours=12, minutes=1)) == set()
    assert _out(now=KICKOFF) == set() and _out(kickoff=None) == set() and _out(hours=0) == set()


def test_it_needs_the_teams_props_to_be_up_and_fresh():
    assert _out(prices=_prices(n=4)) == set()
    assert _out(prices=_prices(age=no_props.MAX_AGE)) and _out(prices=_prices(age=no_props.MAX_AGE + timedelta(seconds=1))) == set()
    assert _out(prices=Prices({}, {})) == set()


def test_a_prop_we_could_not_match_to_a_player_may_be_his():
    """Zonovan Knight, week 15: his props say Bam Knight."""
    roster = _roster()
    roster[5]["name"] = "Zonovan Knight Jr."
    assert _out(roster, _prices(unmatched=[surname("Bam Knight")])) == {"WR3"}


def test_a_player_already_out_is_not_reported():
    assert _out(_roster(WR3=0.0)) == {"RB2"}


# --------------------------------------------------------------------------- a projection run
def _price(con, pid, market="anytime_td", line=0.5, over=600, under=None):
    con.execute("INSERT INTO props (fetched_at, season, week, game_id, player_id, raw_name, team, market, book, line, over_price, under_price)"
                " VALUES (?,?,?,?,?,'x',?,?,'fanduel',?,?,?)", (NOW.isoformat(), SEASON, WEEK, GAMES[1][0], pid, pid[:3], market, line, over, under))


@pytest.fixture()
def fx(tmp_path):
    con = make_fixture_db(tmp_path / "fp.db")
    with con:
        con.execute("UPDATE props SET fetched_at=? WHERE fetched_at=?", (NOW.isoformat(), TS))
        gid, away, home, _s, _t, ko = GAMES[1]
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status)"
                    " VALUES (?,?,?,?,?,?,'scheduled')", (gid, SEASON, WEEK, ko, away, home))
        con.execute("UPDATE games SET kickoff_utc=?", (ko,))        # both games at the same time
        con.execute("UPDATE dk_salaries SET kickoff_utc=?", (ko,))
        _price(con, "PHI_RB2")      # WR2 is hurt: Philadelphia's fifth price
    yield con
    con.close()


def _numbers(con, run_id):
    return ([tuple(r)[1:] for r in con.execute("SELECT * FROM stat_projections WHERE run_id=? ORDER BY player_id, stat", (run_id,))],
            [tuple(r)[1:] for r in con.execute("SELECT * FROM fp_projections WHERE run_id=? ORDER BY player_id, scoring", (run_id,))])


def _dk(con, run_id):
    return {r["player_id"]: r for r in con.execute("SELECT * FROM fp_projections WHERE run_id=? AND scoring='dk'", (run_id,))}


def _stat(con, run_id, pid, stat):
    return con.execute("SELECT mean FROM stat_projections WHERE run_id=? AND player_id=? AND stat=?", (run_id, pid, stat)).fetchone()[0]


def test_a_run_close_to_kickoff_gives_him_nothing_and_his_volume_to_teammates(fx):
    # WR3 stays: only a touchdown price, so his targets come out of what the priced players leave
    with fx:
        _price(fx, "NYG_WR3")
    before, after = (run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=h) for h in (0, 12))
    old, new = _dk(fx, before), _dk(fx, after)
    assert {p for p, r in new.items() if r["no_props"]} == {"NYG_RB2", "NYG_WR4", "PHI_WR3", "KC_RB2", "KC_WR3", "BUF_RB2", "BUF_WR3"}
    assert not any(r["no_props"] for r in old.values())
    assert old["NYG_RB2"]["mean"] > 1 and (new["NYG_RB2"]["mean"], new["NYG_RB2"]["p90"]) == (0, 0)
    assert _stat(fx, after, "NYG_RB2", "rush_att") == _stat(fx, after, "NYG_RB2", "targets") == 0
    assert _stat(fx, after, "NYG_WR3", "targets") > _stat(fx, before, "NYG_WR3", "targets")
    note = fx.execute("SELECT notes FROM projection_runs WHERE run_id=?", (after,)).fetchone()[0]
    assert "without any prop this close to kickoff" in note


def test_early_or_with_props_missing_a_run_is_as_before(fx):
    early = KICKOFF - timedelta(hours=30)
    with fx:
        fx.execute("UPDATE props SET fetched_at=?", (early.isoformat(),))
    assert _numbers(fx, run_projections(fx, SEASON, WEEK, now=early, no_props_hours=12)) == \
        _numbers(fx, run_projections(fx, SEASON, WEEK, now=early, no_props_hours=0))
    # the same prices an hour before kickoff: old, so the download has been failing
    assert _numbers(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12)) == \
        _numbers(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=0))
    with fx:
        fx.execute("DELETE FROM props")
    assert _numbers(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12)) == \
        _numbers(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=0))


def test_a_price_brings_him_back_on_the_next_run(fx):
    assert _dk(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12))["NYG_RB2"]["mean"] == 0
    with fx:
        _price(fx, "NYG_RB2", "rush_yds", 25.5, -110, -110)
    r = _dk(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12))["NYG_RB2"]
    assert r["mean"] > 1 and r["no_props"] is None


def test_it_wins_over_an_out_left_over_from_last_week(fx):
    """ADR 0028 would project him as playing."""
    old = (injuries.week_start(fx, SEASON, WEEK).timestamp() - 3600) * 1000
    with fx:
        fx.execute("UPDATE injuries SET news_updated=? WHERE player_id='PHI_WR2'", (old,))
    assert _dk(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=0))["PHI_WR2"]["mean"] > 1
    run = run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12)
    r = _dk(fx, run)["PHI_WR2"]
    assert (r["mean"], r["no_props"]) == (0, 1)
    assert "projected as playing" not in fx.execute("SELECT notes FROM projection_runs WHERE run_id=?", (run,)).fetchone()[0]


def test_a_started_game_keeps_the_mark(fx):
    run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12)
    r = _dk(fx, run_projections(fx, SEASON, WEEK, now=KICKOFF + timedelta(minutes=5), no_props_hours=12))["NYG_RB2"]
    assert r["frozen_run_id"] is not None and (r["mean"], r["no_props"]) == (0, 1)


def test_the_switch(fx, tmp_path, capsys):
    path = str(tmp_path / "fp.db")
    zero = lambda: _dk(fx, run_projections(fx, SEASON, WEEK, now=NOW))["NYG_RB2"]["mean"] == 0  # noqa: E731
    assert no_props.hours_set(fx) == no_props.HOURS and zero()     # on unless switched off
    for value, hours in (("on", no_props.HOURS), ("3", 3.0), ("0.5", 0.5), ("off", 0.0)):
        assert no_props.main([value, "--db", path]) == 0
        assert no_props.hours_set(fx) == hours and zero() == (hours >= 1)
    for typo in ("maybe", "nan", "inf", "-3"):
        with pytest.raises(ValueError):
            no_props.main([typo, "--db", path] if typo[0] != "-" else ["--db", path, "--", typo])
    assert no_props.hours_set(fx) == 0


# --------------------------------------------------------------------------- what reads the run
def _pool(con, run_id):
    return dk.load_pool(con, run_id, con.execute("SELECT MIN(draft_group_id) FROM dk_salaries").fetchone()[0])


def test_the_optimizer_leaves_him_out_unless_the_owner_locks_him(fx):
    pool = _pool(fx, run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12))
    for team in ("KC", "BUF", "PHI", "NYG"):
        if not any(p["position"] == "DST" and p["team"] == team for p in pool):
            pool.append({"dk_player_id": "D" + team, "player_id": team, "name": team, "position": "DST", "salary": 2500, "team": team,
                         "opp": {"KC": "BUF", "BUF": "KC", "PHI": "NYG", "NYG": "PHI"}[team], "game_id": team, "proj": 6.0, "sd": 5.0})
    gone = {p["dk_player_id"] for p in pool if p.get("no_props")}
    him = next(p["dk_player_id"] for p in pool if p.get("player_id") == "NYG_RB2")
    assert him in gone
    # he costs nothing and would be the best pick of all: still not picked
    for p in pool:
        if p["dk_player_id"] in gone:
            p.update(proj=50.0, salary=2000)
    free = dk.optimize(pool, 2, qb_stack=0, max_per_team=8)
    assert len(free) == 2 and not any(p["dk_player_id"] in gone for lu in free for p in lu["players"])
    locked = dk.optimize(pool, 1, qb_stack=0, max_per_team=8, locks=[him])[0]["players"]
    assert [p["dk_player_id"] for p in locked if p["dk_player_id"] in gone] == [him]


def test_cash_percent_counts_him_as_zero_but_does_not_call_him_out(fx):
    run = run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12)
    gid = fx.execute("SELECT MIN(draft_group_id) FROM dk_salaries").fetchone()[0]
    got = {p["player_id"]: p for p in cash.load_players(fx, "nfl", gid, run)}
    assert (got["NYG_RB2"]["out"], got["NYG_RB2"]["no_props"], max(got["NYG_RB2"]["q"])) == (True, True, 0)
    assert (got["NYG_RB1"]["out"], got["NYG_RB1"]["no_props"]) == (False, False)


def test_the_projections_page_says_why(fx, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from fp.api.app import app
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=12)
    rows = TestClient(app).get("/api/projections?season=%d&week=%d&scoring=dk" % (SEASON, WEEK)).json()["rows"]
    got = {r["player_id"]: r for r in rows}
    assert (got["NYG_RB2"]["proj"], got["NYG_RB2"]["no_props"]) == (0, True) and got["NYG_RB1"]["no_props"] is False


# --------------------------------------------------------------------------- the scorecard and the evidence
@pytest.fixture()
def played(fx, monkeypatch):
    """The week projected with and without the rule and played. NYG_RB2 played although nobody priced him."""
    monkeypatch.setattr(nfl_scorecard, "FIRST_WEEK", Week(SEASON, WEEK))

    def make(hours):
        with fx:
            for t in ("projection_runs", "fp_projections", "stat_projections", "dk_quantiles", "sim_inputs"):
                fx.execute("DELETE FROM %s" % t)
            fx.execute("DELETE FROM player_week_stats WHERE week=?", (WEEK,))
            fx.execute("UPDATE games SET status='scheduled'")
        run = run_projections(fx, SEASON, WEEK, now=NOW, no_props_hours=hours)
        with fx:
            fx.execute("UPDATE games SET status='final'")
            for r in fx.execute("SELECT player_id, gsis_id, position, team FROM players WHERE player_id LIKE '%\\_RB1' ESCAPE '\\'"
                                " OR player_id LIKE '%\\_WR1' ESCAPE '\\' OR player_id='NYG_RB2'").fetchall():
                fx.execute("INSERT INTO player_week_stats (season, week, gsis_id, player_id, position, team, offense_snaps, dk_pts,"
                           " rush_att, targets) VALUES (?,?,?,?,?,?,30,9,8,4)", (SEASON, WEEK, r[1], r[0], r[2], r[3]))
        return run
    return fx, make


def test_the_props_off_test_does_not_know_who_had_no_prop(played):
    """Else hiding every price would still tell our own numbers who sits."""
    con, make = played
    rows = {}
    for h in (0, 12):
        make(h)
        rows[h] = nfl_scorecard.measure_week(con, Week(SEASON, WEEK))[0]
    off = lambda r, v: r["vol." + v][0] + r["vol." + v][1]  # noqa: E731 - (our miss - the market's) + the market's
    for v in ("rush_att", "targets"):
        assert off(rows[12], v) == pytest.approx(off(rows[0], v))
    # his 9 real points against our 0 are a miss, not left out
    assert rows[12]["spread.fill.inside"][2] == rows[0]["spread.fill.inside"][2] == 1
    assert rows[0]["spread.fill.inside"][1] == 1 and rows[12]["spread.fill.inside"][0] == 0


@pytest.mark.parametrize("hours", [0, 12])
def test_the_evidence_reads_the_same_from_runs_made_with_and_without_the_rule(played, hours):
    con, make = played
    make(hours)
    w = Week(SEASON, WEEK)
    c = no_props_check.count(con, w, 0)
    assert c.teams == c.all_teams == 4 and [p[:2] for p in c.played] == [("nygrb2", "NYG")]
    assert no_props_check.count(con, w, 6).teams == 0           # no run then
    rows = no_props_check.replay(con, w)
    out = [r for r in rows if r["group"] == "left out"]
    assert len(out) == c.none and all(r["new"]["dk"] == 0 < r["old"]["dk"] for r in out)
    got = no_props_check.compare(out, "dk")
    assert got["new"] == 0 and got["real"] == 9 and got["n"] == c.none


def test_the_cutoff_is_the_earliest_time_from_which_every_later_one_passes():
    ok, bad = no_props_check.Count(4, 4, 100, [()] * 5), no_props_check.Count(4, 4, 100, [()] * 6)
    assert no_props_check.cutoff({0: [ok, ok], 1: [ok, ok], 3: [ok, bad], 6: [ok, ok]}) == 1
    assert no_props_check.cutoff({0: [bad]}) is None
