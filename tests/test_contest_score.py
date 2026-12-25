"""Uploaded double-ups on the scorecard (fp.dfs.contest_score, ADR 0033): our field and Cash % against the real field."""
from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fp import db, nba_db, scorecard, scorecard_job
from fp.dfs import contest_score, field, ownership
from tests.test_cash import add_quantiles
from tests.test_ownership import LATE, LOCK, add_run, add_slate, nba_players


@pytest.fixture()
def dbs(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    f, n = db.connect(), nba_db.connect()
    yield f, n
    f.close()
    n.close()


def named_players():
    """A lone C, F or G in a name would read as a lineup slot."""
    return [dict(p, name="Player Num" + chr(97 + i // 26) + chr(97 + i % 26)) for i, p in enumerate(nba_players())]


def slate(n, P, gid=77, own=True):
    """A slate with projections, simulated numbers and (own) ownership saved an hour before lock."""
    add_slate(n, P, gid)
    rid = add_run(n, P, LOCK - timedelta(hours=2))
    add_quantiles(n, rid, P)
    if own:
        ownership.update_slate(n, "nba", gid, now=LOCK - timedelta(hours=1), n=40)
    return rid


def real_field(P, n=60):
    return field.simulate("nba", P, {"noise": 1.0, "fill_trust": 1.0}, n, seed=5)


def upload(f, P, lineups, key="555", name="NBA $3 Double Up", history=True, when="x"):
    by = {p["dk_player_id"]: p["name"] for p in P}
    entries = len(lineups)
    if history:
        f.execute("INSERT OR REPLACE INTO dk_entries (entry_key, contest_key, sport, game_type, contest_name, contest_date,"
                  " winnings_cash, winnings_ticket, entry_fee, contest_entries, prize_pool, places_paid, imported_at)"
                  " VALUES (?,?,'nba','Classic',?,'2026-12-18 19:00:00',0,0,3,?,?,?,'x')",
                  (key + "-0", key, name, entries, 6.0 * (entries * 44 // 100), entries * 44 // 100))
    f.execute("INSERT OR REPLACE INTO dk_contest_results (contest_key, sport, n_entries, imported_at) VALUES (?,'nba',?,?)",
              (key, entries, when))
    f.executemany("INSERT OR REPLACE INTO dk_contest_standings (contest_key, entry_key, rank, entry_name, username, points,"
                  " lineup) VALUES (?,?,?,'a','a',0,?)",
                  [(key, "%s-%d" % (key, i), i + 1, " ".join("%s %s" % x for x in zip(field.SLOTS["nba"], (by[d] for d in lu))))
                   for i, lu in enumerate(lineups)])
    f.executemany("INSERT OR REPLACE INTO dk_contest_players (contest_key, name, roster_position, pct_drafted, fpts)"
                  " VALUES (?,?,'UTIL',?,0)", [(key, by[d], v) for d, v in field.ownership(lineups).items()])
    f.commit()


def info(f, key="555"):
    return json.loads(f.execute("SELECT info FROM scorecard_slates WHERE slate=?", (key,)).fetchone()[0])


def lines(f, n):
    return {m["key"]: m for a in scorecard.summary(n, "nba", f)["areas"] for m in a["measures"]}


# ------------------------------------------------------------------ pure
def test_every_entry_against_all_the_others():
    """One simulated game at a time: the paid places, ties at the line sharing what is left."""
    scores = np.array([[50.0, 10], [40, 10], [30, 10], [20, 10]])
    got = contest_score.against_each_other(scores, 4, 2)
    assert got == pytest.approx([(1 + .5) / 2, (1 + .5) / 2, .25, .25])
    assert contest_score.against_each_other(np.random.default_rng(1).normal(size=(50, 400)), 50, 22).mean() == pytest.approx(.44)


def test_field_points_gives_nothing_for_a_player_who_is_out():
    P = [{"dk_player_id": 1, "proj": 30.0, "out": False}, {"dk_player_id": 2, "proj": 20.0, "out": True},
         {"dk_player_id": 3, "proj": None, "out": False}]
    assert contest_score.field_points([[1, 2, 3], [1, 1, 9]], P) == 45


# ------------------------------------------------------------------ a new upload
def test_a_new_contest_is_scored_from_what_was_saved_before_lock(dbs):
    f, n = dbs
    P = named_players()
    rid = slate(n, P)
    upload(f, P, real_field(P))
    before = [tuple(r) for r in n.execute("SELECT * FROM ownership_runs")]
    # news after lock: another run and a late swap, which must not be used
    for p in P:
        p["proj"] = 5.0 + p["proj"] / 2
    add_quantiles(n, add_run(n, P, LOCK + timedelta(minutes=10)), P)
    assert ownership.update_slate(n, "nba", 77, now=LATE - timedelta(minutes=5), n=40)
    assert contest_score.score_due(f, n) == ["555"]
    got = info(f)
    assert got["run_id"] == rid and got["read"] == 60 and got["why"] is None and not got["tuning"]
    assert [tuple(r) for r in n.execute("SELECT * FROM ownership_runs")][:len(before)] == before
    rows = {r["measure"]: r["num"] / r["den"] for r in f.execute("SELECT * FROM scorecard_rows")}
    assert 0 < rows["own.cash_err"] < 60 and rows["cash.draws"] < rows["own.cash_err"] and rows["own.strength"] > 0
    assert contest_score.due(f, n) == []
    m = lines(f, n)
    assert m["own.cash_err"]["slates"] == 1 and m["own.cash_err"]["level"] == "Not enough data"
    assert m["cash.beats"]["text"] in ("0 of 1", "1 of 1")


def test_a_field_like_the_real_one_has_no_ownership_error(dbs):
    f, n = dbs
    P = named_players()
    slate(n, P)
    upload(f, P, ownership.latest(n, 77)["lineups"] * 2)
    contest_score.score_due(f, n)
    rows = {r["measure"]: r["num"] for r in f.execute("SELECT * FROM scorecard_rows")}
    assert rows["own.strength"] == pytest.approx(0) and rows["own.popular"] == pytest.approx(0)
    assert rows["own.cash_err"] < 2


def test_the_gpp_guesses_saved_before_lock_do_not_change_a_double_up_score(dbs):
    """Every contest type's ownership is saved before lock, the GPPs last (ADR 0035): a double-up is scored from its own."""
    f, n = dbs
    P = named_players()
    slate(n, P)
    upload(f, P, real_field(P))
    contest_score.score_due(f, n)
    rows = lambda: [tuple(r) for r in f.execute("SELECT * FROM scorecard_rows ORDER BY measure")]  # noqa: E731
    alone, at_lock = rows(), ownership.at_lock(n, "nba", 77)
    for kind in ("gpp_single", "gpp_20", "gpp_150"):
        assert ownership.update_slate(n, "nba", 77, now=LOCK - timedelta(minutes=50), n=40, contest=kind)
    assert ownership.at_lock(n, "nba", 77) == at_lock
    f.execute("DELETE FROM scorecard_slates")
    assert contest_score.score_due(f, n) == ["555"] and rows() == alone
    # each type keeps its own lineups from before lock, so its guess can be scored later
    kept = dict(n.execute("SELECT contest, own_id FROM ownership_lock_lineups").fetchall())
    assert len(set(kept.values())) == 4
    gpp = ownership.at_lock(n, "nba", 77, "gpp_150")
    assert gpp["own"] == ownership.latest(n, 77, "gpp_150")["own"] != at_lock["own"]


def test_a_multi_entry_double_up_is_scored_on_its_own_ownership(dbs):
    """Its ownership measures use the multi entry numbers when they were saved before lock, else the double-up numbers
    the site showed. Cash % plays against the single entry field either way."""
    f, n = dbs
    P = named_players()
    slate(n, P)
    upload(f, P, real_field(P))         # every entry is the same user's
    assert contest_score.tuning.contest(f, n, "555")[0]["kind"] == "double_up_multi"
    rows = lambda: {r["measure"]: r["num"] for r in f.execute("SELECT * FROM scorecard_rows")}  # noqa: E731
    contest_score.score_due(f, n)
    before = rows()
    assert ownership.update_slate(n, "nba", 77, now=LOCK - timedelta(minutes=50), n=40, contest="double_up_multi")
    f.execute("DELETE FROM scorecard_slates")
    contest_score.score_due(f, n)
    after = rows()
    assert after["own.popular"] != before["own.popular"]
    assert {k: v for k, v in after.items() if k.startswith("cash.")} == {k: v for k, v in before.items() if k.startswith("cash.")}


def test_lineups_not_kept_before_lock_are_simulated_again_and_checked(dbs):
    _f, n = dbs
    P = named_players()
    slate(n, P)
    kept = ownership.at_lock(n, "nba", 77)["lineups"]
    n.execute("DELETE FROM ownership_lock_lineups")
    assert ownership.at_lock(n, "nba", 77)["lineups"] == kept
    n.execute("UPDATE dk_salaries SET salary=salary+1500")          # the slate is no longer what it was
    assert ownership.at_lock(n, "nba", 77)["lineups"] is None


@pytest.mark.parametrize("case, why", [
    ("small", "under 50 entries, doesn't count"), ("other", "not scored: not a Classic double-up"),
    ("no ownership", "not scored: no ownership was saved before lock"),
    ("no slate", "not scored: no saved salary slate matches"),
    ("no history", "not scored: not in the uploaded entry history")])
def test_a_contest_that_does_not_count_says_why(dbs, case, why):
    f, n = dbs
    P = named_players()
    if case != "no slate":
        slate(n, P, own=case != "no ownership")
    upload(f, P, real_field(P, 20 if case == "small" else 60), name="NBA $5 Shot" if case == "other" else "NBA $3 Double Up",
           history=case != "no history")
    contest_score.score_due(f, n)
    d = scorecard.summary(n, "nba", f)
    assert [c["why"] for c in d["contests"]] == [why] and d["contest_slates"] == 0
    assert contest_score.due(f, n) == []


def test_a_contest_is_scored_once_its_salary_slate_is_there(dbs):
    f, n = dbs
    P = named_players()
    upload(f, P, real_field(P))
    contest_score.score_due(f, n)
    assert contest_score.due(f, n) == []
    slate(n, P)
    assert contest_score.due(f, n) == ["555"]


def test_the_field_is_simulated_again_when_the_last_run_ruled_one_of_its_players_out(dbs, monkeypatch):
    """As the site does (cash.field_for)."""
    f, n = dbs
    P = named_players()
    slate(n, P)
    lost = ownership.latest(n, 77)["lineups"][0][0]
    upload(f, P, real_field(P))
    next(p for p in P if p["dk_player_id"] == lost)["out"] = True
    add_quantiles(n, add_run(n, P, LOCK - timedelta(minutes=5)), P)
    seen = []
    real = contest_score.measure
    monkeypatch.setattr(contest_score, "measure", lambda *a: seen.append(a[4]) or real(*a))
    contest_score.score_due(f, n)
    assert seen and not any(lost in lu for lu in seen[0])


def test_a_contest_that_breaks_says_so_and_is_tried_again(dbs, monkeypatch):
    f, n = dbs
    P = named_players()
    slate(n, P)
    upload(f, P, real_field(P))

    def broken(*a):
        raise MemoryError("odd")
    monkeypatch.setattr(contest_score, "measure", broken)
    contest_score.score_due(f, n, log=lambda s: None)
    assert "tried again" in info(f)["why"] and contest_score.due(f, n) == ["555"]


def test_a_contest_is_scored_again_when_its_history_arrives(dbs):
    f, n = dbs
    P = named_players()
    slate(n, P)
    lus = real_field(P)
    upload(f, P, lus, history=False)
    contest_score.score_due(f, n)
    upload(f, P, lus)
    assert contest_score.due(f, n) == ["555"]
    contest_score.score_due(f, n)
    assert info(f)["why"] is None


def test_the_tuning_contests_are_shown_but_never_count(dbs, monkeypatch):
    f, n = dbs
    P = named_players()
    slate(n, P, own=False)                     # nothing was saved before those locks
    monkeypatch.setattr(contest_score, "TUNED", frozenset(["555"]))
    monkeypatch.setattr(ownership, "N_LINEUPS", 40)
    upload(f, P, real_field(P, 20))
    contest_score.score_due(f, n)
    d = scorecard.summary(n, "nba", f)
    m = lines(f, n)["own.cash_err"]
    assert d["contests"][0]["why"] == "tuning, doesn't count" and d["contest_slates"] == 0
    assert m["value"] is None and m["level"] == "Not enough data" and m["tuning"].endswith(" points")


# ------------------------------------------------------------------ the page's numbers
def fake(f, i, games=None, better=5.0, err=2.0, tuning=False):
    scorecard.save(f, "nba", "contest", "c%d" % i, "2027-01-%02d 19:00:00" % (1 + i),
                   {"own.cash_err": (err, 1, 60), "cash.better": (better, 100, 60), "cash.given60": (6, 10, 10)},
                   {"name": "x", "entries": 60, "tuning": tuning, "why": None, "games": games or ["g%d" % i]}, counted=not tuning)


def test_so_many_of_ten_goes_by_the_last_ten_slates(dbs):
    f, n = dbs
    for i in range(12):
        fake(f, i, better=-1.0 if i < 4 else 5.0)       # the last 10: 2 lost, 8 won
    m = lines(f, n)
    assert m["cash.beats"]["text"] == "8 of 10" and m["cash.beats"]["level"] == "Pro" and m["cash.beats"]["range"] is None
    assert m["cash.beats"]["next"] == "1 more of the last 10 to reach Met"
    assert m["cash.better"]["text"] == "+3.0%" and m["cash.better"]["level"] == "Solid"
    assert m["cash.better"]["next"] == "2.0 points better to reach Pro"
    assert m["own.cash_err"]["level"] == "Pro"
    assert m["cash.given60"]["text"] == "60.0%" and m["cash.given60"]["level"] == "Not enough data"     # needs 100


def test_contests_that_share_a_game_are_one_slate_and_deleted_ones_are_left_out(dbs):
    f, n = dbs
    fake(f, 1, games=["a", "b"], better=-3.0)
    fake(f, 2, games=["b", "c"], better=5.0)
    fake(f, 3, err=50.0)
    f.execute("INSERT INTO dk_deleted_contests (contest_id, deleted_at) VALUES ('c3', 'x')")
    m = lines(f, n)
    assert m["cash.beats"]["text"] == "1 of 1" and m["cash.better"]["text"] == "+1.0%"
    assert m["own.cash_err"]["value"] == 2 and m["own.cash_err"]["slates"] == 1


def test_an_upload_starts_the_scoring(dbs, monkeypatch):
    from fp.api.app import app
    from tests.test_contests import HISTORY, NBA_RESULTS
    started = []
    monkeypatch.setattr(scorecard_job, "start", started.append)
    c, h = TestClient(app), {"Content-Type": "text/csv"}
    assert c.post("/api/contests/results", content="a,b\n", headers=h).status_code == 400
    assert started == []
    assert c.post("/api/contests/history", content=HISTORY, headers=h).status_code == 200
    assert c.post("/api/contests/results", params={"file_name": "contest-standings-222222.csv"}, content=NBA_RESULTS,
                  headers=h).status_code == 200
    assert started == ["contests", "contests"]
