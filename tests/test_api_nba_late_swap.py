"""NBA #12: late swap (planning tool), checked only through the HTTP API over a seeded game day.

Expected lineups below were worked out with a brute force over every legal set (scratch script, not the
optimizer): kept players fixed in their slots, the rest filled from games tipping at or after the swap time."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from fp import db

DAY = "2026-12-10"
DG = 9101
SLOTS = ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]
T1, T2, T3 = "2026-12-11T00:00:00Z", "2026-12-11T00:30:00Z", "2026-12-11T02:00:00Z"
G1, G2, G3 = "2026-12-10_BOS_NYK", "2026-12-10_MIA_ORL", "2026-12-10_LAL_DEN"
TIP = {G1: T1, G2: T2, G3: T3}

# dk_player_id, name, team, opp, game, roster_positions, salary, mean (None = OUT)
SEED = [
    (101, "Nyk Star", "NYK", "BOS", G1, "PG/G/UTIL", 11000, 60.0),
    (102, "Nyk Big", "NYK", "BOS", G1, "C/UTIL", 10500, 58.0),
    (105, "Bos Guard", "BOS", "NYK", G1, "SG/G/UTIL", 9000, 52.0),
    (124, "Bos Bench", "BOS", "NYK", G1, "C/UTIL", 3600, 22.0),
    (125, "Nyk Bench", "NYK", "BOS", G1, "PG/SG/G/UTIL", 3200, 21.0),
    (106, "Mia Point", "MIA", "ORL", G2, "PG/G/UTIL", 7000, 44.0),
    (107, "Mia Wing", "MIA", "ORL", G2, "SG/SF/G/F/UTIL", 6500, 41.0),
    (108, "Orl Forward", "ORL", "MIA", G2, "PF/F/UTIL", 6000, 38.0),
    (109, "Orl Center", "ORL", "MIA", G2, "C/UTIL", 5500, 35.0),
    (120, "Mia Bench", "MIA", "ORL", G2, "PG/G/UTIL", 4000, 26.0),
    (118, "Orl Hurt Wing", "ORL", "MIA", G2, "SF/F/UTIL", 5000, None),
    (111, "Lal Guard", "LAL", "DEN", G3, "PG/G/UTIL", 4500, 31.0),
    (112, "Lal Wing", "LAL", "DEN", G3, "SF/F/UTIL", 4000, 30.0),
    (113, "Den Forward", "DEN", "LAL", G3, "PF/F/UTIL", 3800, 28.0),
    (114, "Den Cheap Center", "DEN", "LAL", G3, "C/UTIL", 3000, 40.0),
    (116, "Lal Big", "LAL", "DEN", G3, "PF/C/F/UTIL", 5000, 33.0),
    (117, "Den Wing", "DEN", "LAL", G3, "SF/SG/G/F/UTIL", 6000, 36.0),
    (123, "Den Bench", "DEN", "LAL", G3, "PF/F/UTIL", 3400, 23.0),
]
# The lineup the Owner holds: 40,200 salary, 220.0 projected (118 is OUT, so 0).
HELD = {"PG": 101, "SG": 125, "SF": 118, "PF": 108, "C": 124, "G": 120, "F": 112, "UTIL": 123}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fp import nba_db
    from fp.api import app as appmod
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    # real clock = an hour before the first tip unless a test moves it
    monkeypatch.setattr(appmod, "_now", lambda: datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc))
    db.connect().close()
    con = nba_db.connect(tmp_path / "nba.db")
    con.execute("INSERT INTO dk_slates (draft_group_id, game_day, label, source, games, start_utc, fetched_at) "
                "VALUES (?,?,?,?,?,?,?)", (DG, DAY, "Main", "import", 3, T1, "2026-12-10T12:00:00Z"))
    con.execute("INSERT INTO projection_runs (run_id, game_day, created_at) VALUES (1, ?, ?)", (DAY, "2026-12-10T12:00:00Z"))
    for dk, name, team, opp, game, rp, sal, mean in SEED:
        pid = "P%d" % dk
        out = mean is None
        con.execute("INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, roster_positions, "
                    "salary, team, opp, game_id, game_day, tip_utc, dk_status, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (DG, dk, pid, name, rp.split("/")[0], rp, sal, team, opp, game, DAY, TIP[game], "",
                     "2026-12-10T12:00:00Z"))
        m = 0.0 if out else mean
        con.execute("INSERT INTO fp_projections (run_id, player_id, scoring, name, team, minutes, minutes_source, status, "
                    "mean, sd, p10, p50, p90) VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, "dk", name, team, 0.0 if out else 30.0, "out" if out else "market",
                     "OUT" if out else "ACTIVE", m, m / 4, m * 0.6, m, m * 1.4))
    con.commit()
    con.close()
    return TestClient(appmod.app)


def swap(client, swap_utc, lineup=None, **kw):
    body = {"game_day": DAY, "draft_group_id": DG, "lineup": dict(HELD if lineup is None else lineup),
            "swap_utc": swap_utc}
    body.update(kw)
    return client.post("/api/nba/late_swap", json=body)


def by_slot(j):
    return {p["slot"]: p["dk_player_id"] for p in j["lineup"]}


# ---- swap time dropdown
def test_pool_lists_the_slates_tip_times_in_order(client):
    j = client.get("/api/nba/pool", params={"game_day": DAY, "draft_group_id": DG}).json()
    assert j["tips"] == [{"tip_utc": T1, "game_ids": [G1]}, {"tip_utc": T2, "game_ids": [G2]},
                         {"tip_utc": T3, "game_ids": [G3]}]


def test_pool_left_out_rows_carry_what_the_builder_needs(client):
    j = client.get("/api/nba/pool", params={"game_day": DAY, "draft_group_id": DG}).json()
    hurt = [x for x in j["left_out"] if x["dk_player_id"] == 118][0]
    assert hurt["reason"] == "OUT"
    assert hurt["roster_positions"] == "SF/F/UTIL" and hurt["game_id"] == G2 and hurt["tip_utc"] == T2


# ---- locking by swap time
def test_games_before_the_swap_time_keep_their_players_in_their_slots(client):
    r = swap(client, T2)
    assert r.status_code == 200, r.text
    j = r.json()
    assert [p["slot"] for p in j["lineup"]] == SLOTS
    got = by_slot(j)
    assert (got["PG"], got["SG"], got["C"]) == (101, 125, 124)
    assert {p["dk_player_id"] for p in j["lineup"] if p["kept"]} == {101, 124, 125}
    # other players from the 7pm game (102, 105) are out of the pool
    assert sorted(got.values()) == [101, 106, 107, 108, 114, 117, 124, 125]
    assert j["proj_before"] == pytest.approx(220.0)
    assert j["proj_after"] == pytest.approx(302.0)
    assert j["gain"] == pytest.approx(82.0)
    assert j["salary_after"] == 46300 and j["salary_before"] == 40200


def test_swap_at_first_tip_reopens_every_slot(client):
    j = swap(client, T1).json()
    assert not any(p["kept"] for p in j["lineup"])
    assert j["proj_after"] == pytest.approx(331.0)


def test_kept_out_player_stays_with_zero(client):
    j = swap(client, T3).json()
    got = by_slot(j)
    assert got["SF"] == 118  # his game tipped before the swap time: he cannot be swapped, OUT or not
    sf = [p for p in j["lineup"] if p["slot"] == "SF"][0]
    assert sf["kept"] and sf["proj"] == 0
    assert {got["F"], got["UTIL"]} == {114, 117}
    assert j["proj_after"] == pytest.approx(243.0)


# ---- out -> in list
def test_out_in_list_with_gains(client):
    j = swap(client, T3).json()
    sw = {s["slot"]: s for s in j["swaps"]}
    assert set(sw) == {"F", "UTIL"}
    assert (sw["F"]["out"]["dk_player_id"], sw["F"]["in"]["dk_player_id"]) == (112, 117)
    assert sw["F"]["gain"] == pytest.approx(6.0)
    assert (sw["UTIL"]["out"]["dk_player_id"], sw["UTIL"]["in"]["dk_player_id"]) == (123, 114)
    assert sw["UTIL"]["gain"] == pytest.approx(17.0)
    assert j["gain"] == pytest.approx(23.0)


def test_players_staying_keep_their_slot_and_out_player_shows_reason(client):
    j = swap(client, T2).json()
    sw = {s["slot"]: s for s in j["swaps"]}
    assert set(sw) == {"SF", "G", "F", "UTIL"}  # 108 stays at PF: not listed
    assert sw["SF"]["out"]["dk_player_id"] == 118 and sw["SF"]["out"]["reason"] == "OUT"
    assert sw["G"]["in"]["dk_player_id"] == 106 and sw["G"]["gain"] == pytest.approx(18.0)
    assert {sw["SF"]["in"]["dk_player_id"], sw["F"]["in"]["dk_player_id"]} == {107, 117}


def test_no_better_lineup_means_no_swaps(client):
    best = {"PG": 101, "SG": 125, "SF": 107, "PF": 108, "C": 124, "G": 106, "F": 117, "UTIL": 114}
    j = swap(client, T2, lineup=best).json()
    assert j["swaps"] == [] and j["gain"] == pytest.approx(0.0)


# ---- manual locks and team excludes
def test_manual_lock_on_a_swappable_player_keeps_him(client):
    j = swap(client, T2, locks=[112]).json()
    assert 112 in by_slot(j).values()
    assert j["proj_after"] == pytest.approx(296.0)


def test_lock_on_a_non_lineup_player_whose_game_has_tipped_is_422(client):
    r = swap(client, T2, locks=[102])
    assert r.status_code == 422
    assert "Nyk Big" in r.json()["detail"]


def test_team_exclude_removes_swappable_players(client):
    j = swap(client, T2, exclude_teams=["den"]).json()
    got = by_slot(j)
    assert not {p["team"] for p in j["lineup"]} & {"DEN"}
    assert 123 not in got.values()
    assert j["proj_after"] == pytest.approx(294.0)


def test_team_exclude_does_not_remove_kept_players(client):
    j = swap(client, T2, exclude_teams=["NYK"]).json()
    got = by_slot(j)
    assert (got["PG"], got["SG"]) == (101, 125)


# ---- banner flag
def test_no_banner_when_the_clock_is_before_the_swap_time(client):
    j = swap(client, T2).json()
    assert j["clock_ahead"] is False and j["started"] == []


def test_banner_flag_when_the_swap_time_is_earlier_than_the_clock(client, monkeypatch):
    from fp.api import app as appmod
    monkeypatch.setattr(appmod, "_now", lambda: datetime(2026, 12, 11, 0, 40, tzinfo=timezone.utc))
    j = swap(client, T1).json()
    assert j["clock_ahead"] is True
    # games the plan treats as swappable that have really tipped
    assert j["started"] == [{"game_id": G1, "tip_utc": T1}, {"game_id": G2, "tip_utc": T2}]


# ---- builder validation
def test_ineligible_player_in_a_slot_is_422_naming_him(client):
    r = swap(client, T2, lineup=dict(HELD, PG=102))
    assert r.status_code == 422
    assert "Nyk Big" in r.json()["detail"] and "PG" in r.json()["detail"]


def test_missing_slot_duplicate_and_unknown_player_are_422(client):
    held = dict(HELD)
    del held["UTIL"]
    assert swap(client, T2, lineup=held).status_code == 422
    assert swap(client, T2, lineup=dict(HELD, UTIL=101)).status_code == 422
    assert swap(client, T2, lineup=dict(HELD, UTIL=999)).status_code == 422


def test_over_the_cap_is_422(client):
    r = swap(client, T2, lineup=dict(HELD, G=105, UTIL=102))  # 40,200 - 4,000 - 3,400 + 9,000 + 10,500
    assert r.status_code == 422
    assert "50,000" in r.json()["detail"]


def test_bad_swap_time_is_422(client):
    assert swap(client, "not a time").status_code == 422


# ---- review fixes
def test_locked_and_excluded_player_is_422_naming_him(client):
    r = swap(client, T2, locks=[107], excludes=[107])
    assert r.status_code == 422
    assert "Mia Wing" in r.json()["detail"]


def test_a_held_player_who_only_changes_slot_is_marked_as_a_move(client):
    # 106 (PG/G) must take G (PG and C are kept, UTIL goes to 114), so held 107 moves from G to SF or F
    held = dict(HELD, G=107)
    j = swap(client, T2, lineup=held).json()
    sw = {s["slot"]: s for s in j["swaps"]}
    assert sw["G"]["out"]["dk_player_id"] == 107 and sw["G"]["in"]["dk_player_id"] == 106
    new_slot = sw["G"]["out"]["moved_to"]
    assert new_slot in ("SF", "F")
    assert sw[new_slot]["in"]["dk_player_id"] == 107 and sw[new_slot]["in"]["moved_from"] == "G"
    assert sw["UTIL"]["out"]["moved_to"] is None and sw["UTIL"]["in"]["moved_from"] is None
