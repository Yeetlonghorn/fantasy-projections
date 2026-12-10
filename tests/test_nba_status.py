"""NBA #7: who's OUT -- RotoWire lineups first, Sleeper injury status as the fallback (fp.nba_status)."""
from __future__ import annotations

import pytest

from fp import nba_db, nba_status

DAY = "2026-12-10"


@pytest.fixture
def con(tmp_path):
    c = nba_db.connect(tmp_path / "nba.db")
    c.executemany("INSERT INTO players (player_id, full_name, search_name, position, team, status, injury_status) "
                  "VALUES (?,?,?,?,?,?,?)", [
                      ("A", "Alpha", "alpha", "PG", "NYK", "ACT", None),      # RotoWire starter, no tag
                      ("B", "Beta", "beta", "SG", "NYK", "ACT", "Out"),       # RotoWire says Ques: RotoWire wins
                      ("C", "Gamma", "gamma", "C", "NYK", "ACT", "Out"),      # not on the card: Sleeper Out
                      ("D", "Delta", "delta", "SF", "BOS", "ACT", "GTD"),     # not on the card: Sleeper GTD
                      ("E", "Eps", "eps", "PF", "BOS", "ACT", None),          # no news anywhere
                      ("F", "Phi", "phi", "PF", "BOS", "ACT", None),          # RotoWire OFS
                      ("M", "Mia", "mia", "PF", "MIA", "ACT", "Out"),         # team not playing
                  ])
    c.execute("INSERT INTO games (game_id, game_day, away_team, home_team, status) VALUES (?,?,?,?,?)",
              ("2026-12-10_BOS_NYK", DAY, "BOS", "NYK", "scheduled"))
    c.executemany("INSERT INTO lineups (fetched_at, game_day, game_id, team, player_id, source_id, raw_name, position, "
                  "starter, lineup, injury, play_pct) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
                      ("t", DAY, "2026-12-10_BOS_NYK", "NYK", "A", "1", "Alpha", "PG", 1, "confirmed", None, 100),
                      ("t", DAY, "2026-12-10_BOS_NYK", "NYK", "B", "2", "Beta", "G", 0, "confirmed", "Ques", 50),
                      ("t", DAY, "2026-12-10_BOS_NYK", "BOS", "F", "6", "Phi", "F", 0, "expected", "OFS", 0),
                  ])
    c.commit()
    return c


def test_rotowire_first_sleeper_fallback(con):
    st = nba_status.day_status(con, DAY, today=DAY)
    assert set(st) == {"A", "B", "C", "D", "E", "F"}
    assert st["A"] == {"status": None, "source": "rotowire", "starter": "confirmed", "injury": None}
    assert st["B"]["status"] == "QUES" and st["B"]["source"] == "rotowire" and st["B"]["starter"] is None
    assert st["C"] == {"status": "OUT", "source": "sleeper", "starter": None, "injury": "Out"}
    assert st["D"]["status"] == "GTD" and st["D"]["source"] == "sleeper"
    assert st["E"] == {"status": None, "source": None, "starter": None, "injury": None}
    assert st["F"]["status"] == "OUT" and nba_status.is_out(st["F"]) and not nba_status.is_out(st["B"])


def test_page_unreadable_means_sleeper_for_everyone(con):
    con.execute("DELETE FROM lineups")
    st = nba_status.day_status(con, DAY, today=DAY)
    assert st["B"]["status"] == "OUT" and st["B"]["source"] == "sleeper"
    assert st["A"]["source"] is None


def test_unknown_tags_are_kept_but_never_out():
    assert nba_status.resolve({"starter": 0, "injury": "Rest"}, "Out")["status"] == "REST"
    assert nba_status.resolve(None, "Weird")["status"] == "WEIRD"
    assert not nba_status.is_out(nba_status.resolve(None, "Weird"))
    assert nba_status.resolve(None, "IR")["status"] == "OUT"


def test_pulled_props(con):
    con.executemany("INSERT INTO props (fetched_at, game_day, player_id, raw_name, market, book, line, pulled_at) "
                    "VALUES (?,?,?,?,?,?,?,?)", [
                        ("t", DAY, "A", "Alpha", "pts", "dk", 20.5, None),
                        ("t", DAY, "B", "Beta", "pts", "dk", 10.5, "2026-12-10T23:10:00+00:00"),
                        ("t", DAY, "B", "Beta", "reb", "dk", 3.5, "2026-12-10T23:10:00+00:00"),
                    ])
    assert nba_status.pulled_props(con, DAY) == {"B": "2026-12-10T23:10:00+00:00"}


def test_sleeper_fallback_only_for_today_and_later(con):
    # Sleeper's injury status is today's: a past game day uses RotoWire rows only (backtests, old days).
    past = nba_status.day_status(con, DAY, today="2026-12-11")
    assert past["C"] == {"status": None, "source": None, "starter": None, "injury": None}
    assert past["B"]["status"] == "QUES" and past["B"]["source"] == "rotowire"
    assert nba_status.day_status(con, DAY, today=DAY)["C"]["status"] == "OUT"
    assert nba_status.day_status(con, DAY, today="2026-12-09")["C"]["status"] == "OUT"
