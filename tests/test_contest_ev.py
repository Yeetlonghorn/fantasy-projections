"""Actual EV of finished contests (fp.dfs.contest_ev, ADR 0033): the Owner's lineups against the really entered ones."""
from __future__ import annotations

import csv
import io
from datetime import timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fp import contests, db, nba_db
from fp.dfs import cash, contest_ev, field, ownership
from tests.test_cash import add_quantiles
from tests.test_ownership import LATE, LOCK, add_run, add_slate, nba_players

KEY = "555555"


# --------------------------------------------------------------------------- the simulation
def won(scores, mine, prizes, what="won"):
    """One simulated night, one player per lineup."""
    draws = np.array([[float(s)] for s in scores] + [[0.0]])
    return contest_ev.prize_money(draws, [[i] for i in range(len(scores))], mine, prizes)[what].tolist()


def test_places_and_ties_are_paid_like_draftkings():
    everyone = [0, 1, 2, 3]
    assert won([50, 40, 30, 20], everyone, [6, 6]) == [6, 6, 0, 0]
    assert won([50, 40, 40, 20], everyone, [6, 6]) == [6, 3, 3, 0]            # two tied for one paid place
    assert won([40, 40, 40, 40], [2], [6]) == [1.5]
    assert won([20, 50, 30, 40], everyone, [100, 40, 10]) == [0, 100, 10, 40]
    assert won([50, 50, 30, 30], everyone, [100, 40, 10]) == [70, 70, 5, 5]   # tied places are added up and split
    assert won([50, 50, 30, 30], everyone, [100, 40, 10], "cash") == [1, 1, .5, .5]


def test_every_prize_goes_to_someone_and_blocks_do_not_matter():
    rng = np.random.default_rng(2)
    draws = np.vstack([rng.gamma(4, 6, (30, 450)), np.zeros((1, 450))])
    lus = [rng.choice(30, 8, replace=False).tolist() for _ in range(39)] + [[]]      # one entry never set a lineup
    lus[5] = list(reversed(lus[4]))                                                  # the same lineup, other order
    prizes = [50, 20, 10] + [5] * 14
    r = contest_ev.prize_money(draws, lus, range(40), prizes)
    got = r["won"]
    assert got.sum() == pytest.approx(150) and r["cash"].sum() == pytest.approx(17)
    assert got[4] == got[5] and got[39] == 0 and r["total_error"] == pytest.approx(0, abs=1e-9)
    one = np.array([contest_ev.prize_money(draws[:, [s]], lus, range(40), prizes)["won"] for s in range(450)])
    assert np.allclose(got, one.mean(axis=0)) and np.allclose(r["error"], one.std(axis=0) / np.sqrt(450))


# --------------------------------------------------------------------------- a whole contest
def upload(con, P, lineups, name="NBA $3 Double Up", paid=4, results=True, entries=None, pool=None):
    n = entries or len(lineups)
    contests.import_history(con, (
        "Sport,Game_Type,Entry_Key,Entry,Contest_Key,Contest_Date_EST,Place,Points,Winnings_Non_Ticket,"
        "Winnings_Ticket,Contest_Entries,Entry_Fee,Prize_Pool,Places_Paid\n"
        "NBA,Classic,9000,%s,%s,2026-12-18 19:00:00,3,200,$6.00,$0.00,%d,$3.00,$%d.00,%d\n" % (name, KEY, n, pool or 6 * paid, paid)))
    if not results:
        return
    names, buf = {p["dk_player_id"]: p["name"] for p in P}, io.StringIO()
    w = csv.writer(buf)
    w.writerow("Rank,EntryId,EntryName,TimeRemaining,Points,Lineup,,Player,Roster Position,%Drafted,FPTS".split(","))
    used = sorted({d for lu in lineups for d in lu})
    for i in range(max(len(lineups), len(used))):
        left = [i + 1, 9000 + i, "p%d" % i, 0, 200 - i,
                " ".join("%s %s" % (s, names[d]) for s, d in zip(field.SLOTS["nba"], lineups[i]))] if i < len(lineups) else [""] * 6
        right = [names[used[i]], "UTIL", "%.2f%%" % (100 * sum(used[i] in lu for lu in lineups) / len(lineups)), 20] \
            if i < len(used) else [""] * 4
        w.writerow(left + [""] + right)
    contests.import_results(con, buf.getvalue(), file_name="contest-standings-%s.csv" % KEY)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    f, n = db.connect(), nba_db.connect()
    P = nba_players()
    add_slate(n, P)
    yield f, n, P, field.simulate("nba", P, {"noise": 0.4}, 10, seed=1)
    f.close()
    n.close()


def test_the_page_works_it_out_saves_it_and_drops_it_with_the_file(world):
    f, n, P, lus = world
    rid = add_run(n, P, LOCK - timedelta(hours=1))
    add_quantiles(n, rid, P)
    upload(f, P, lus)
    api = TestClient(__import__("fp.api.app", fromlist=["app"]).app)
    before = api.get("/api/contests").json()
    assert before["ev"] is None and before["contests"][0]["ev"] is None and before["contests"][0]["ev_problem"] is None
    r = api.post("/api/contests/%s/ev" % KEY)
    assert r.status_code == 200, r.text
    got = r.json()
    me = got["entries"]["9000"]
    assert list(got["entries"]) == ["9000"] and got["field"] == 10 and got["run_id"] == rid and not got["rebuilt"]
    assert me["ev"] == pytest.approx(6 * me["cash"] - 3, abs=1e-3) and 0 < me["cash"] < 1 and got["break_even"] == .5
    after = api.get("/api/contests").json()
    assert after["contests"][0]["ev"] == round(me["ev"], 2)
    assert after["ev"] == {"slates": {"nba": 1}, "typed": None,
                           "flat": {"contests": 1, "ev": round(me["ev"], 2), "profit": 3.0, "fees": 3.0}}
    d = api.get("/api/contests/%s" % KEY).json()
    assert d["mine"][0]["ev"] == me and d["ev"]["prize"] == 6 and "entries" not in d["ev"]
    everyone = contest_ev.work_out(f, n, KEY, everyone=True)
    assert sum(e["cash"] for e in everyone["entries"].values()) == pytest.approx(4, abs=1e-3)
    assert everyone["entries"]["9000"] == me                       # same contest and projections, same numbers
    upload(f, P, lus)                                              # a new file: worked out again on request
    assert api.get("/api/contests").json()["contests"][0]["ev"] is None


def test_the_real_lineups_decide_not_the_scores_or_the_ownership_simulation(world):
    f, n, P, lus = world
    rid = add_run(n, P, LOCK - timedelta(hours=1))
    add_quantiles(n, rid, P)
    upload(f, P, [lus[0]] * 10)                                    # everybody entered the same lineup
    assert contest_ev.work_out(f, n, KEY)["entries"]["9000"]["cash"] == pytest.approx(.4)


def test_each_player_has_his_last_projection_before_his_own_game(world):
    f, n, P, lus = world
    assert add_run(n, P, LOCK - timedelta(hours=1))
    late = add_run(n, P, LATE - timedelta(minutes=5))              # started games are copied into it unchanged
    add_run(n, P, LATE + timedelta(minutes=5))
    sl = ownership.slate(n, "nba", 77)
    assert contest_ev.final_run(n, sl) == late
    n.execute("DELETE FROM projection_runs WHERE run_id < ?", (late,))
    assert contest_ev.final_run(n, sl) is None                     # nothing from before lock


def test_players_without_a_projection_are_named(world):
    f, n, P, lus = world
    gone = next(p for p in P if p["dk_player_id"] == lus[3][0])
    gone["proj"] = None
    rid = add_run(n, P, LOCK - timedelta(hours=1))
    add_quantiles(n, rid, P)
    upload(f, P, lus)
    real = 100 * sum(gone["dk_player_id"] in lu for lu in lus) / 10
    assert contest_ev.work_out(f, n, KEY)["missing"] == [{"name": gone["name"], "own": real}]


@pytest.mark.parametrize("gap,tagged,ok", [(0.5, False, True), (9.0, False, False), (9.0, True, True)])
def test_old_runs_are_simulated_again_only_when_that_matches_what_was_shown(world, monkeypatch, gap, tagged, ok):
    f, n, P, lus = world
    add_run(n, P, LOCK - timedelta(hours=1))
    upload(f, P, lus)
    flat = np.linspace(0, 40, cash.QUANTILES)
    ids = [r[0] for r in n.execute("SELECT player_id FROM dk_salaries")]
    monkeypatch.setattr(contest_ev, "_rebuild", lambda *a: {
        i: {"q": flat, "saved": (20.0, 36.0), "rebuilt": (20.0, 36.0 + gap), "tagged": tagged} for i in ids})
    if ok:
        assert contest_ev.work_out(f, n, KEY)["rebuilt"] is True
    else:
        with pytest.raises(ValueError, match="without the simulated numbers"):
            contest_ev.work_out(f, n, KEY)


@pytest.mark.parametrize("how,why", [(dict(name="NBA $3 Shootaround"), "add its payouts"), (dict(results=False), "full results"),
                                     (dict(entries=12), "10 of the contest's 12")])
def test_plain_reasons(world, how, why):
    f, n, P, lus = world
    upload(f, P, lus, **how)
    with pytest.raises(ValueError, match=why):
        contest_ev.work_out(f, n, KEY)
    r = TestClient(__import__("fp.api.app", fromlist=["app"]).app).post("/api/contests/%s/ev" % KEY)
    assert r.status_code == 422 and why in r.json()["detail"]


def test_a_shared_name_goes_to_the_player_who_fits_the_slot():
    P = [{"name": "Sam Lee", "roster_positions": "PG/G/UTIL"}, {"name": "Sam Lee Jr.", "roster_positions": "C/UTIL"}]
    got = contest_ev.field_lineups([{"lineup": "C Sam Lee"}, {"lineup": "PG Sam Lee"}, {"lineup": ""}], "nba", P)
    assert got == [[1], [0], []]
    with pytest.raises(ValueError, match="Bo Ray"):
        contest_ev.field_lineups([{"lineup": "C Bo Ray"}], "nba", P)


# --------------------------------------------------------------------------- payouts typed in by the Owner
def test_a_gpp_is_worked_out_once_its_payouts_are_typed_in(world):
    f, n, P, lus = world
    add_quantiles(n, add_run(n, P, LOCK - timedelta(hours=1)), P)
    upload(f, P, lus, name="NBA $3 Shootaround", pool=24)
    api = TestClient(__import__("fp.api.app", fromlist=["app"]).app)
    c = api.get("/api/contests").json()["contests"][0]
    assert c["needs_payouts"] and not c["typed_payouts"] and api.get("/api/contests/%s" % KEY).json()["needs_payouts"]
    url = "/api/contests/%s/payouts" % KEY
    r = api.put(url, json={"text": "1st $12\n2nd - 4th $5"})
    assert r.status_code == 422 and "$27.00" in r.json()["detail"] and "$24.00" in r.json()["detail"]
    r = api.put(url, json={"text": "1st $14\n2nd $10"})
    assert r.status_code == 422 and "pay 2 places, DraftKings says 4" in r.json()["detail"]
    assert api.post("/api/contests/%s/ev" % KEY).status_code == 422           # nothing wrong was saved
    assert api.put(url, json={"text": "1st $12\n2nd - 4th $4"}).json() == {"payouts": [[1, 1, 12.0], [2, 4, 4.0]]}
    got = api.post("/api/contests/%s/ev" % KEY).json()
    assert got["typed"] and got["prize"] is None and got["break_even"] is None and got["nights"] == contest_ev.N_PRIZE_SIMS
    s = api.get("/api/contests").json()
    assert s["ev"]["flat"] is None and s["ev"]["typed"]["contests"] == 1 and s["ev"]["slates"] == {}
    assert s["contests"][0]["ev"] == round(got["entries"]["9000"]["ev"], 2) and not s["contests"][0]["needs_payouts"]
    everyone = contest_ev.work_out(f, n, KEY, n=2000, everyone=True)["entries"].values()
    assert sum(e["ev"] for e in everyone) == pytest.approx(24 - 30, abs=1e-2)       # the pool minus every fee
    upload(f, P, lus, name="NBA $3 Shootaround", pool=24)                    # new files keep the payouts
    assert api.get("/api/contests/%s" % KEY).json()["payouts"] == [[1, 1, 12.0], [2, 4, 4.0]]
    api.post("/api/contests/%s/ev" % KEY)
    api.put(url, json={"text": ""})                                          # taken away: the EV goes too
    c = api.get("/api/contests").json()["contests"][0]
    assert c["needs_payouts"] and c["ev"] is None


def test_payouts_equal_to_a_double_up_give_the_double_up_ev(world):
    f, n, P, lus = world
    add_quantiles(n, add_run(n, P, LOCK - timedelta(hours=1)), P)
    upload(f, P, lus)
    flat = contest_ev.work_out(f, n, KEY, n=1000)["entries"]
    contests.save_payouts(f, KEY, "1-4 $6")
    assert contest_ev.work_out(f, n, KEY, n=1000)["entries"] == flat


def test_the_same_contest_on_another_day_suggests_its_payouts(world):
    f, n, P, lus = world
    upload(f, P, lus, name="NBA $3 Shootaround", pool=24)
    row = ("Sport,Game_Type,Entry_Key,Entry,Contest_Key,Contest_Date_EST,Place,Points,Winnings_Non_Ticket,Winnings_Ticket,"
           "Contest_Entries,Entry_Fee,Prize_Pool,Places_Paid\n"
           "NBA,Classic,%s,NBA $3 Shootaround,%s,2026-12-19 19:00:00,3,200,$0,$0,10,$3.00,$%d,4\n")
    contests.import_history(f, row % (8001, "666666", 24))
    contests.import_history(f, row % (8002, "777777", 30))
    contests.save_payouts(f, "666666", "1 12\n2-4 4")
    contests.save_payouts(f, "777777", "1 15\n2-4 5")
    assert contests.contest(f, KEY)["payouts_like"] == [[1, 1, 12.0], [2, 4, 4.0]]


@pytest.mark.parametrize("text", [
    "1st $1,000.00\n2nd $500\n3rd - 10th $20.50",
    "Place\tPrize\n1st\t$1,000.00\n2nd\t$500.00\n3rd - 10th\t$20.50\n",
    "3rd \u2013 10th\n$20.50\n\n1st\n$1,000.00\n2nd\n$500.00",       # place and prize on their own lines, any order
    "1: 1000\n2 - $500\n3 to 10 = 20.5"])
def test_payouts_are_read_as_typed_or_pasted(text):
    assert contests.parse_payouts(text) == [[1, 1, 1000.0], [2, 2, 500.0], [3, 10, 20.5]]


@pytest.mark.parametrize("text,why", [
    ("1st $100\n3rd $20", "Check place 2"), ("1st $100\n1st $20", "Check place 2"), ("2nd $100", "Check place 1"),
    ("1st $10\n2nd $20", "no more than the place above"), ("1st $0", "more than \\$0"), ("1 - 100", "No prize after"),
    ("1st $100 + Ticket", "Couldn't read"), ("1st\n2nd $5", "No prize after"), ("1st $10\n2-9000000 $1", "Check place 2"),
    ("Place Prize", "No payouts")])
def test_payout_mistakes_are_named(text, why):
    with pytest.raises(ValueError, match=why):
        contests.parse_payouts(text)


@pytest.mark.parametrize("name", ["NBA $1 50-50", "NBA $1 50/50", "NBA $1 Double Up", "NBA $1 Double-Up"])
def test_double_ups_and_50_50s_need_no_payouts(name):
    assert contests.ev_problem("nba", "Classic", name, 4, 1.0, 7.2) is None
    assert contests.ev_problem("nba", "Classic", name, 4, 1.0, None) == contests.NEEDS_PAYOUTS
