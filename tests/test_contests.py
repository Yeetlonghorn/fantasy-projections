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
    s = contests.summary(con, ["nba"])
    t = s["totals"]
    assert (t["entries"], t["contests"], t["fees"], t["winnings"], t["profit"]) == (3, 2, 11.0, 15.0, 4.0)
    assert t["roi"] == round(4 / 11, 4) and t["cashed"] == 2
    assert [c["contest_key"] for c in s["contests"]] == ["222222", "111111"]   # newest first
    c2 = s["contests"][0]
    assert (c2["entries"], c2["fees"], c2["winnings"], c2["profit"], c2["best_place"]) == (2, 6.0, 5.0, -1.0, 1500)
    assert [p["profit"] for p in s["series"]] == [5.0, 4.0]
    assert [m["key"] for m in s["by_month"]] == ["2026-12"]
    nfl = contests.summary(con, ["nfl"])["totals"]
    assert (nfl["fees"], nfl["winnings"], nfl["tickets"], nfl["profit"]) == (21.0, 2.0, 2.0, -19.0)
    assert set(s["all_sports"]) == {"nba", "nfl"}


def test_import_results_and_detail(con, tmp_path):
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    contests.set_username(con, "owner guy")
    r = contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    assert r == {"contest_key": "222222", "sport": "nba", "entries": 4, "players": 3, "mine": 2, "replaced": False,
                 "deleted": False}
    assert (tmp_path / "contest-standings-222222.csv").exists()
    r = contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    assert r["replaced"] and con.execute("SELECT COUNT(*) FROM dk_contest_standings").fetchone()[0] == 4
    assert contests.summary(con, ["nba"])["contests"][0]["has_results"] is True
    d = contests.contest(con, "222222")
    assert d["winning_score"] == 330.5 and d["field"] == 4 and d["min_cash_score"] is None   # 2300 places paid > 4 entries in the file
    assert [m["entry_key"] for m in d["mine"]] == ["9003", "9002"]
    m = d["mine"][0]
    assert m["winnings"] == 5.0 and m["rank"] == 2 and m["top_pct"] == 50.0
    assert m["lineup"][0] == {"slot": "C", "name": "Nikola Jokic", "pct_drafted": 55.2, "fpts": 70.25}
    assert m["total_own"] == round(55.2 + 12.0 + 40.1, 1)
    assert d["top_owned"][0]["name"] == "Nikola Jokic"


def test_ownership_adds_up_a_players_slots(con, tmp_path):
    rows = NBA_RESULTS.replace("Stephen Curry,G,40.10%,45", "Nikola Jokic,UTIL,10.05%,70.25")
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    contests.import_results(con, rows, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    d = contests.contest(con, "222222")
    assert d["top_owned"][0]["name"] == "Nikola Jokic" and d["top_owned"][0]["pct_drafted"] == pytest.approx(65.25)
    assert d["mine"][0]["lineup"][0]["pct_drafted"] == pytest.approx(65.25)


def test_results_contest_key_from_history(con, tmp_path):
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    r = contests.import_results(con, NBA_RESULTS, file_name="download.csv", raw_dir=tmp_path)
    assert r["contest_key"] == "222222"


def test_results_without_key_or_history(con, tmp_path):
    with pytest.raises(ValueError, match="contest ID"):
        contests.import_results(con, NFL_RESULTS, file_name="x.csv", raw_dir=tmp_path)
    r = contests.import_results(con, NFL_RESULTS, file_name="x.csv", contest_key="555555", raw_dir=tmp_path)
    assert r["sport"] == "nfl" and r["mine"] == 0
    s = contests.summary(con, ["nfl"])
    assert s["totals"]["entries"] == 0 and s["results_only"][0]["contest_key"] == "555555"
    assert contests.contest(con, "555555")["mine"] == []


def test_min_cash_score(con, tmp_path):
    contests.import_history(con, HISTORY.replace(",2300\n", ",2\n"), raw_dir=tmp_path)
    contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    assert contests.contest(con, "222222")["min_cash_score"] == 280


def test_summary_combined_and_filters(con, tmp_path):
    contests.import_history(con, HISTORY + "GOLF,Classic,9006,PGA $1,666666,2026-12-09 07:00:00,5,1,$0.00,$0.00,9,"
                            "$1.00,$9.00,2\n", raw_dir=tmp_path)
    contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    contests.import_results(con, NFL_RESULTS, file_name="contest-standings-555555.csv", raw_dir=tmp_path)

    def ids(**kw):
        return [c["id"] for c in contests.summary(con, kw.pop("sports", ["nfl", "nba"]), **kw)["contests"]]

    s = contests.summary(con, ["nfl", "nba"])
    assert (s["totals"]["entries"], s["totals"]["profit"]) == (5, -15.0)     # NBA +4, NFL -19
    assert [(g["key"], g["profit"]) for g in s["by_sport"]] == [("nba", 4.0), ("nfl", -19.0)]
    assert s["series"][-1]["profit"] == -15.0
    assert s["game_types"] == ["Classic", "Showdown Captain Mode"] and set(s["all_sports"]) == {"golf", "nba", "nfl"}
    assert ids(sports=None)[0] == "666666"
    assert ids(game_type="Showdown Captain Mode") == ["444444"]
    assert ids(date_from="2026-12-02", date_to="2026-12-07") == ["333333", "222222"]   # both days included
    assert ids(search="MILLY") == ["333333"] and ids(search="1111") == ["111111"]
    assert ids(has_results=True) == ["222222"] and "222222" not in ids(has_results=False)
    f = contests.summary(con, ["nfl", "nba"], search="shootaround")
    assert f["totals"]["profit"] == -1.0 and f["series"] == [{"date": "2026-12-02", "profit": -1.0}]

    def orphans(**kw):
        return [c["id"] for c in contests.summary(con, ["nfl", "nba"], **kw)["results_only"]]
    assert orphans() == orphans(search="5555") == orphans(has_results=True) == ["555555"]
    assert orphans(game_type="Classic") == orphans(date_from="2026-01-01") == orphans(has_results=False) == []


def test_delete_and_restore(con, tmp_path):
    no_key = "NFL,Classic,9007,NFL no key,,2026-12-07 13:00:00,1,1,$0.00,$0.00,9,$7.00,$9.00,2\n"
    contests.import_history(con, HISTORY + no_key, raw_dir=tmp_path)
    contests.import_results(con, NFL_RESULTS, file_name="contest-standings-555555.csv", raw_dir=tmp_path)
    assert contests.delete(con, ["333333", "9007", "555555", "nope"]) == 3
    assert contests.delete(con, ["333333"]) == 0
    contests.import_history(con, HISTORY + no_key, raw_dir=tmp_path)          # uploading again doesn't bring it back
    assert contests.import_results(con, NFL_RESULTS, file_name="contest-standings-555555.csv",
                                   raw_dir=tmp_path)["deleted"] is True
    s = contests.summary(con, ["nfl"])
    assert [c["id"] for c in s["contests"]] == ["444444"] and s["results_only"] == []
    assert s["totals"]["profit"] == 1.0 and s["all_sports"]["nfl"]["profit"] == 1.0
    gone = {d["id"]: (d["sport"], d["entries"], d["profit"]) for d in contests.summary(con, ["nba"])["deleted"]}
    assert gone == {"333333": ("nfl", 1, -20.0), "9007": ("nfl", 1, -7.0), "555555": ("nfl", 0, None)}
    assert contests.restore(con, ["333333", "9007", "555555", "111111"]) == 3
    s = contests.summary(con, ["nfl"])
    assert s["totals"]["profit"] == -26.0 and s["deleted"] == [] and len(s["results_only"]) == 1


def test_single_or_multi_entry(con, tmp_path):
    lim = contests.entry_limit
    assert lim("NFL MASSIVE $5 Double Up [Single Entry]", None) == {"multi": False, "limit": 1, "most": None, "guess": False}
    assert lim("NBA $15K And-One [3 Entry Max]", 2) == {"multi": True, "limit": 3, "most": 2, "guess": False}
    assert lim("NBA $2 Double Up", 17) == {"multi": True, "limit": None, "most": 17, "guess": False}
    assert lim("NBA $1 Double Up", 1) == {"multi": False, "limit": None, "most": 1, "guess": True}
    assert lim("NBA $1 Double Up", None) is None
    contests.import_history(con, HISTORY, raw_dir=tmp_path)
    contests.import_results(con, NBA_RESULTS, file_name="contest-standings-222222.csv", raw_dir=tmp_path)
    contests.import_results(con, NFL_RESULTS, file_name="contest-standings-555555.csv", raw_dir=tmp_path)
    s = contests.summary(con)
    got = {c["contest_key"]: c["entry_limit"] for c in s["contests"]}
    assert got["222222"] == {"multi": True, "limit": None, "most": 2, "guess": False} and got["111111"] is None
    assert s["results_only"][0]["entry_limit"]["guess"] is True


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
    s = client.get("/api/contests").json()                                    # NFL and NBA together
    assert s["totals"]["profit"] == -15.0
    assert client.get("/api/contests", params={"sport": "all", "has_results": "true"}).json()["totals"]["entries"] == 2
    assert client.post("/api/contests/delete", json={"ids": ["333333"]}).json() == {"deleted": 1}
    assert client.get("/api/contests").json()["totals"]["profit"] == 5.0
    assert client.post("/api/contests/restore", json={"ids": ["333333"]}).json() == {"restored": 1}
    assert client.get("/api/contests/222222").json()["mine"][0]["rank"] == 2
    assert client.get("/api/contests/999").status_code == 404
    bad = client.post("/api/contests/history", content="a,b\n1,2\n", headers=h)
    assert bad.status_code == 400 and "entry history" in bad.json()["detail"]
    assert client.post("/api/contests/results", content="", headers=h).status_code == 400
    assert client.get("/contests.html").status_code == 200
