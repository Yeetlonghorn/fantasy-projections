"""NBA late-swap slot order: later tip-offs in UTIL / G / F, earlier ones in PG SG SF PF C."""
from __future__ import annotations

from fp.optimizer.nba import SLOTS, assign_slots


def pl(name, rp, hour, proj=30.0):
    return {"name": name, "roster_positions": rp, "tip_utc": f"2026-12-10T{hour:02d}:00:00Z", "proj": proj}


def slots(players):
    return {s: players[i]["name"] for s, i in assign_slots(players).items()}


def test_later_guard_goes_to_g_earlier_to_pg():
    ps = [pl("early", "PG/G/UTIL", 19), pl("late", "PG/G/UTIL", 22), pl("sg", "SG/G/UTIL", 19),
          pl("sf", "SF/F/UTIL", 19), pl("pf", "PF/F/UTIL", 19), pl("c", "C/UTIL", 19),
          pl("f2", "SF/F/UTIL", 19), pl("u", "C/UTIL", 19)]
    got = slots(ps)
    assert got["PG"] == "early" and got["G"] == "late"
    assert set(got) == set(SLOTS) and len(set(got.values())) == 8


def test_latest_player_goes_to_util():
    ps = [pl("pg", "PG/G/UTIL", 19), pl("sg", "SG/G/UTIL", 19), pl("sf", "SF/F/UTIL", 19),
          pl("pf", "PF/F/UTIL", 19), pl("c_early", "C/UTIL", 19), pl("c_late", "C/UTIL", 22),
          pl("g", "PG/G/UTIL", 20), pl("f", "SF/F/UTIL", 20)]
    got = slots(ps)
    assert got["UTIL"] == "c_late" and got["C"] == "c_early"
    assert {got["G"], got["F"]} == {"g", "f"}


def test_same_tip_higher_projection_takes_the_position_slot():
    ps = [pl("big", "PG/G/UTIL", 19, 50), pl("small", "PG/G/UTIL", 19, 20), pl("sg", "SG/UTIL", 19),
          pl("sf", "SF/F/UTIL", 19), pl("pf", "PF/F/UTIL", 19), pl("c", "C/UTIL", 19),
          pl("f2", "SF/F/UTIL", 19), pl("u", "C/UTIL", 19)]
    got = slots(ps)
    assert got["PG"] == "big" and got["G"] == "small"


def test_eligibility_always_wins_over_time():
    # the late player is the only C, so he must play C even though he tips last
    ps = [pl("c_late", "C/UTIL", 23), pl("pg", "PG/G/UTIL", 19), pl("sg", "SG/G/UTIL", 19),
          pl("sf", "SF/F/UTIL", 19), pl("pf", "PF/F/UTIL", 19), pl("g", "PG/G/UTIL", 19),
          pl("f", "PF/F/UTIL", 19), pl("u", "SF/F/UTIL", 21)]
    got = slots(ps)
    assert got["C"] == "c_late" and got["UTIL"] == "u"


def test_slot_lock_wins_over_the_late_swap_order():
    ps = [pl("early", "PG/G/UTIL", 19), pl("late", "PG/G/UTIL", 22), pl("sg", "SG/G/UTIL", 19),
          pl("sf", "SF/F/UTIL", 19), pl("pf", "PF/F/UTIL", 19), pl("c", "C/UTIL", 19),
          pl("f2", "SF/F/UTIL", 19), pl("u", "C/UTIL", 19)]
    got = {s: ps[i]["name"] for s, i in assign_slots(ps, {1: "PG"}).items()}
    assert got["PG"] == "late" and len(set(got.values())) == 8
