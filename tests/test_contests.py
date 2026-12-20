"""DK contest history: entry history + full results imports, P/L summary, API (fp.contests, ADR 0026).
The CSVs follow DraftKings' layouts as known on 2026-12-20; not yet checked against a file from the Owner."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fp import contests, db

HISTORY = (
    "Sport,Game_Type,Entry_Key,Entry,Contest_Key,Contest_Date_EST,Place,Points,Winnings_Non_Ticket,"
    "Winnings_Ticket,Contest_Entries,Entry_Fee,Prize_Pool,Places_Paid\n"
    "NBA,Classic,9001,NBA $5 Double Up,111111,2026-12-01 19:00:00,3,310.5,$10.00,$0.00,100,$5.00,$450.00,45\n"
    "NBA,Classic,9002,NBA $3 Shootaround,222222,2026-12-02 19:00:00,4000,250.25,$0.00,$0.00,10000,$3.00,\"$25,000.00\",2300\n"
    "NBA,Classic,9003,NBA $3 Shootaround,222222,2026-12-02 19:00:00,1500,280.00,$5.00,$0.00,10000,$3.00,\"$25,000.00\",2300\n"
    "NFL,Classic,9004,NFL $20 Milly Maker,333333,2026-12-07 13:00:00,90000,120.1,$0.00,$0.00,200000,$20.00,\"$3,000,000.00\",45000\n"
    "NFL,Showdown Captain Mode,9005,NFL SD $1,444444,2026-12-08 20:15:00,10,150.0,$0.00,$2.00,500,$1.00,$450.00,100\n"
)

NBA_RESULTS = (
    "Rank,EntryId,EntryName,TimeRemaining,Points,Lineup,,Player,Roster Position,%Drafted,FPTS\n"
    "1,7001,shark (1/1),0,330.5,C Nikola Jokic F LeBron James G Stephen Curry PF Giannis Antetokounmpo PG Luka Doncic "
    "SF Jayson Tatum SG Devin Booker UTIL Anthony Davis,,Nikola Jokic,C,55.20%,70.25\n"
    "2,9003,Owner Guy (2/2),0,280,C Nikola Jokic F Kevin Durant G Stephen Curry PF Giannis Antetokounmpo PG Luka Doncic "
    "SF Jayson Tatum SG Devin Booker UTIL Anthony Davis,,Stephen Curry,G,40.10%,45\n"
    "3,9002,Owner Guy (1/2),0,250.25,C Joel Embiid F Kevin Durant G Stephen Curry PF Giannis Antetokounmpo PG Luka Doncic "
    "SF Jayson Tatum SG Devin Booker UTIL Anthony Davis,,Kevin Durant,F,12.00%,38.5\n"
    "4,7004,fish (1/1),0,200,C Joel Embiid F Kevin Durant G Stephen Curry PF Giannis Antetokounmpo PG Luka Doncic "
    "SF Jayson Tatum SG Devin Booker UTIL Anthony Davis,,,,,\n"
)

NFL_RESULTS = (
    "Rank,EntryId,EntryName,TimeRemaining,Points,Lineup,,Player,Roster Position,%Drafted,FPTS\n"
    "1,8001,a (1/1),0,150,QB Josh Allen RB Bijan Robinson RB Derrick Henry WR Ja'Marr Chase WR CeeDee Lamb "
    "WR Puka Nacua TE Travis Kelce FLEX Saquon Barkley DST Ravens,,Josh Allen,QB,20.5%,30.1\n"
    "2,8002,b (1/1),0,140,QB Lamar Jackson RB Bijan Robinson RB Derrick Henry WR Ja'Marr Chase WR CeeDee Lamb "
    "WR Puka Nacua TE Travis Kelce FLEX Saquon Barkley DST 49ers,,Ravens,DST,10%,12\n"
)


@pytest.fixture()
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    c = db.connect()
    yield c
    c.close()


def test_parse_helpers():
    assert contests._num("$25,000.00") == 25000.0
    assert contests._num("55.20%") == 55.2
    assert contests._num("") is None
    assert contests.username_of("Owner Guy (2/20)") == "Owner Guy"
    assert contests.username_of("solo") == "solo"
    assert contests.contest_key_from_name("contest-standings-187654321.csv") == "187654321"
    assert contests.contest_key_from_name("results.csv") is None
    assert contests.parse_lineup("C Nikola Jokic F LeBron James UTIL Anthony Davis", "nba") == [
        ("C", "Nikola Jokic"), ("F", "LeBron James"), ("UTIL", "Anthony Davis")]
    assert contests.parse_lineup("QB Josh Allen DST 49ers", "nfl") == [("QB", "Josh Allen"), ("DST", "49ers")]


def test_import_history_idempotent(con, tmp_path):
    r = contests.import_history(con, HISTORY, raw_dir=tmp_path / "raw")
    assert r == {"entries": 5, "new": 5, "updated": 0, "sports": {"nba": 3, "nfl": 2}}
    r = contests.import_history(con, "\ufeff" + HISTORY, raw_dir=tmp_path / "raw")
    assert r["new"] == 0 and r["updated"] == 5
    assert con.execute("SELECT COUNT(*) FROM dk_entries").fetchone()[0] == 5
    assert list((tmp_path / "raw").glob("entry-history-*.csv"))


def test_history_wrong_file(con):
    with pytest.raises(ValueError, match="entry history"):
        contests.import_history(con, "a,b\n1,2\n")


def test_summary_pl(con, tmp_path):
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    s = contests.summary(con, "nba")
    t = s["totals"]
    assert (t["entries"], t["contests"], t["fees"], t["winnings"], t["profit"]) == (3, 2, 11.0, 15.0, 4.0)
    assert t["roi"] == round(4 / 11, 4) and t["cashed"] == 2
    assert [c["contest_key"] for c in s["contests"]] == ["222222", "111111"]   # newest first
    c2 = s["contests"][0]
    assert (c2["entries"], c2["fees"], c2["winnings"], c2["profit"], c2["best_place"]) == (2, 6.0, 5.0, -1.0, 1500)
    assert [p["profit"] for p in s["series"]] == [5.0, 4.0]
    assert [m["key"] for m in s["by_month"]] == ["2026-12"]
    nfl = contests.summary(con, "nfl")["totals"]
    assert (nfl["fees"], nfl["winnings"], nfl["tickets"], nfl["profit"]) == (21.0, 2.0, 2.0, -19.0)
    assert set(s["all_sports"]) == {"nba", "nfl"}


def test_import_results_and_detail(con, tmp_path):
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    contests.set_username(con, "owner guy")
    r = contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    assert r == {"contest_key": "222222", "sport": "nba", "entries": 4, "players": 3, "mine": 2, "replaced": False}
    assert (tmp_path / "contest-standings-222222.csv").exists()
    r = contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    assert r["replaced"] and con.execute("SELECT COUNT(*) FROM dk_contest_standings").fetchone()[0] == 4
    assert contests.summary(con, "nba")["contests"][0]["has_results"] is True
    d = contests.contest(con, "222222")
    assert d["winning_score"] == 330.5 and d["field"] == 4 and d["min_cash_score"] is None   # 2300 places paid > 4 entries in the file
    assert [m["entry_key"] for m in d["mine"]] == ["9003", "9002"]
    m = d["mine"][0]
    assert m["winnings"] == 5.0 and m["rank"] == 2 and m["top_pct"] == 50.0
    assert m["lineup"][0] == {"slot": "C", "name": "Nikola Jokic", "pct_drafted": 55.2, "fpts": 70.25}
    assert m["total_own"] == round(55.2 + 12.0 + 40.1, 1)
    assert d["top_owned"][0]["name"] == "Nikola Jokic"


def test_results_contest_key_from_history(con, tmp_path):
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    r = contests.import_results(con, NBA_RESULTS, file_name="download.csv", raw_dir=tmp_path)
    assert r["contest_key"] == "222222"


def test_results_without_key_or_history(con, tmp_path):
    with pytest.raises(ValueError, match="contest ID"):
        contests.import_results(con, NFL_RESULTS, file_name="x.csv", raw_dir=tmp_path)
    r = contests.import_results(con, NFL_RESULTS, file_name="x.csv", contest_key="555555", raw_dir=tmp_path)
    assert r["sport"] == "nfl" and r["mine"] == 0
    s = contests.summary(con, "nfl")
    assert s["totals"]["entries"] == 0 and s["results_only"][0]["contest_key"] == "555555"
    assert contests.contest(con, "555555")["mine"] == []


def test_min_cash_score(con, tmp_path):
    contests.import_history(con, HISTORY.replace(",2300\n", ",2\n"), raw_dir=tmp_path)
    contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    assert contests.contest(con, "222222")["min_cash_score"] == 280


def test_detect_sport():
    assert contests.detect_sport(["CPT", "FLEX", "Josh"]) == "nfl"
    assert contests.detect_sport(["CPT", "UTIL"]) == "nba"
    assert contests.detect_sport(["QB", "PG"]) is None


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "api.db")
    from fp.api.app import app
    return TestClient(app)


def test_api_flow(client):
    assert client.get("/api/contests/settings").json() == {"username": ""}
    assert client.put("/api/contests/settings", json={"username": " Owner Guy "}).json() == {"username": "Owner Guy"}
    h = {"Content-Type": "text/csv"}
    assert client.post("/api/contests/history", content=HISTORY, headers=h).json()["entries"] == 5
    r = client.post("/api/contests/results", params={"file_name": "contest-standings-222222.csv", "sport": "nba"},
                    content=NBA_RESULTS, headers=h)
    assert r.status_code == 200 and r.json()["mine"] == 2
    s = client.get("/api/contests", params={"sport": "nba"}).json()
    assert s["totals"]["profit"] == 4.0 and s["username"] == "Owner Guy"
    assert client.get("/api/contests/222222").json()["mine"][0]["rank"] == 2
    assert client.get("/api/contests/999").status_code == 404
    bad = client.post("/api/contests/history", content="a,b\n1,2\n", headers=h)
    assert bad.status_code == 400 and "entry history" in bad.json()["detail"]
    assert client.post("/api/contests/results", content="", headers=h).status_code == 400
    assert client.get("/contests.html").status_code == 200
