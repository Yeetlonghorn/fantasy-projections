from __future__ import annotations

import pytest

from fp.db import connect
from fp.ids import resolve, resolve_all
from fp.names import search_name

PLAYERS = [
    ("1", "Marquise Brown", "WR", "KC", "00-0001"),
    ("2", "DJ Moore", "WR", "CHI", "00-0002"),
    ("3", "Josh Allen", "QB", "BUF", "00-0003"),
    ("4", "Josh Allen", "LB", "JAX", "00-0004"),
    ("5", "Kenneth Walker III", "RB", "SEA", "00-0005"),
    ("6", "Michael Pittman Jr.", "WR", "IND", "00-0006"),
    ("7", "Amon-Ra St. Brown", "WR", "DET", "00-0007"),
    ("8", "Chigoziem Okonkwo", "TE", "TEN", "00-0008"),
    ("9", "Mike Williams", "WR", "PIT", "00-0009"),
    ("10", "Mike Williams", "WR", "NYJ", "00-0010"),
    ("11", "Christopher Rodriguez", "RB", "WAS", "00-0011"),
    ("12", "Zonovan Knight", "RB", "ARI", "00-0012"),
]


@pytest.fixture
def con(tmp_path):
    c = connect(tmp_path / "t.db")
    for pid, n, pos, team, gsis in PLAYERS:
        c.execute("INSERT INTO players(player_id,full_name,search_name,position,team,gsis_id,status) VALUES(?,?,?,?,?,?,'Active')",
                  (pid, n, search_name(n), pos, team, gsis))
    for t, n in [("DET", "Detroit Lions"), ("KC", "Kansas City Chiefs")]:
        c.execute("INSERT INTO players(player_id,full_name,search_name,position,team,status) VALUES(?,?,?,'DEF',?,'Active')",
                  (t, n, search_name(n), t))
    c.commit()
    return c


def test_exact_and_suffix(con):
    assert resolve(con, "rotowire", "Kenneth Walker", "SEA") == "5"
    assert resolve(con, "rotowire", "Michael Pittman", "IND") == "6"
    assert resolve(con, "rotowire", "Amon-Ra St Brown", "DET") == "7"


def test_dots_and_nicknames(con):
    assert resolve(con, "rotowire", "D.J. Moore", "CHI") == "2"
    assert resolve(con, "rotowire", "Hollywood Brown", "KC") == "1"
    assert resolve(con, "rotowire", "Chig Okonkwo", "TEN") == "8"
    assert resolve(con, "rotowire", "Chris Rodriguez", "WAS") == "11"
    assert resolve(con, "rotowire", "Bam Knight", "ARI") == "12"   # props have no position to help


def test_tiebreak_team_and_position(con):
    assert resolve(con, "rotowire", "Josh Allen", "BUF") == "3"
    assert resolve(con, "rotowire", "Josh Allen", "JAX") == "4"
    assert resolve(con, "draftkings", "Josh Allen", None, "QB") == "3"
    assert resolve(con, "rotowire", "Mike Williams", "NYJ") == "10"
    assert resolve(con, "rotowire", "Mike Williams") is None  # ambiguous, no hint


def test_team_lastname_fallback(con):
    assert resolve(con, "rotowire", "Michael Pittman", "IND") == "6"
    assert resolve(con, "rotowire", "Ken Walker", "SEA") == "5"


def test_stale_team_single_candidate(con):
    assert resolve(con, "draftkings", "Marquise Brown", "DAL", "WR") == "1"


def test_unknown(con):
    assert resolve(con, "rotowire", "Nobody Atall", "KC") is None


def test_dst(con):
    assert resolve(con, "draftkings", "Lions ", "DET", "DST") == "DET"
    assert resolve(con, "draftkings", "Kansas City Chiefs", None, "DST") == "KC"


def test_source_ids_and_cache(con):
    assert resolve(con, "nflverse", "whatever", source_id="00-0003") == "3"
    assert resolve(con, "rotowire", "Hollywood Brown", "KC") == "1"
    row = con.execute("SELECT player_id FROM player_aliases WHERE source='rotowire' AND source_key='hollywoodbrown|KC'").fetchone()
    assert row[0] == "1"
    # cache is used: change the alias and see it returned
    con.execute("UPDATE player_aliases SET player_id='2' WHERE source='rotowire' AND source_key='hollywoodbrown|KC'")
    assert resolve(con, "rotowire", "Hollywood Brown", "KC") == "2"


def test_resolve_all(con):
    con.execute("INSERT INTO props(fetched_at,season,week,raw_name,team,market,book) VALUES('x',2026,13,'D.J. Moore','CHI','rec_yds','b')")
    con.execute("INSERT INTO props(fetched_at,season,week,raw_name,team,market,book) VALUES('x',2026,13,'Ghost Player','CHI','rec_yds','b')")
    con.execute("""INSERT INTO dk_salaries(draft_group_id,dk_player_id,name,position,roster_positions,salary,team,fetched_at)
                   VALUES(1,1,'Lions ','DST','DST',3000,'DET','x'),(1,2,'Josh Allen','QB','QB/FLEX',7000,'BUF','x')""")
    con.execute("INSERT INTO injuries(raw_name,team,status,source,updated_at) VALUES('Hollywood Brown','KC','Out','rotowire','x')")
    con.execute("INSERT INTO player_week_stats(season,week,gsis_id,name,position,team) VALUES(2026,1,'00-0007','Amon-Ra St. Brown','WR','DET')")
    con.commit()
    r = resolve_all(con)
    assert r["props"]["matched"] == 1 and r["props"]["unmatched"] == ["Ghost Player (CHI)"]
    assert r["dk_salaries"]["rate"] == 1.0
    assert con.execute("SELECT player_id FROM dk_salaries WHERE position='DST'").fetchone()[0] == "DET"
    assert r["injuries"]["rate"] == 1.0
    assert con.execute("SELECT player_id FROM player_week_stats").fetchone()[0] == "7"


def test_idp_and_kicker_resolution(tmp_path):
    c = connect(tmp_path / "i.db")
    for pid, n, pos, team, gsis in [("20", "Fred Warner", "LB", "SF", "00-0020"), ("21", "Derwin James", "DB", "LAC", "00-0021"),
                                    ("22", "Brandon Aubrey", "K", "DAL", "00-0022")]:
        c.execute("INSERT INTO players(player_id,full_name,search_name,position,team,gsis_id,status) VALUES(?,?,?,?,?,?,'Active')",
                  (pid, n, search_name(n), pos, team, gsis))
    assert resolve(c, "rotowire", "Fred Warner", "SF", "ILB") == "20"      # ILB -> LB
    assert resolve(c, "rotowire", "Derwin James Jr.", "LAC", "S") == "21"  # S -> DB
    assert resolve(c, "rotowire", "Brandon Aubrey", "DAL", "PK") == "22"
    c.execute("INSERT INTO player_week_stats(season,week,gsis_id,name,position,team) VALUES(2025,1,'00-0020','Fred Warner','LB','SF')")
    c.execute("INSERT INTO player_week_stats(season,week,gsis_id,name,position,team) VALUES(2025,1,'00-9999','Derwin James','DB','LAC')")
    c.commit()
    resolve_all(c)
    got = dict(c.execute("SELECT gsis_id, player_id FROM player_week_stats").fetchall())
    assert got == {"00-0020": "20", "00-9999": "21"}   # gsis join, then name fallback for DB
