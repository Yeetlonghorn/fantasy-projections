"""NBA #11: DK Classic optimizer, checked only through the HTTP API over a seeded game day."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fp import db

DAY = "2026-12-10"
DG = 9001
SLOTS = ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]
G1, G2, G3 = "2026-12-10_BOS_NYK", "2026-12-10_MIA_ORL", "2026-12-10_LAL_DEN"

# dk_player_id, name, team, opp, game, roster_positions, salary, mean
# Game 1 holds the five best projections (50,000 together, so the top 8 by projection are over the cap and the
# top lineup by projection would use one game); 114 is a cheap C-only player.
SEED = [
    (101, "Nyk Star", "NYK", "BOS", G1, "PG/G/UTIL", 11000, 60.0),
    (102, "Nyk Big", "NYK", "BOS", G1, "C/UTIL", 10500, 58.0),
    (103, "Bos Wing", "BOS", "NYK", G1, "SF/F/UTIL", 10000, 56.0),
    (104, "Bos Forward", "BOS", "NYK", G1, "PF/F/UTIL", 9500, 54.0),
    (105, "Bos Guard", "BOS", "NYK", G1, "SG/G/UTIL", 9000, 52.0),
    (106, "Mia Point", "MIA", "ORL", G2, "PG/G/UTIL", 7000, 44.0),
    (107, "Mia Wing", "MIA", "ORL", G2, "SG/SF/G/F/UTIL", 6500, 41.0),
    (108, "Orl Forward", "ORL", "MIA", G2, "PF/F/UTIL", 6000, 38.0),
    (109, "Orl Center", "ORL", "MIA", G2, "C/UTIL", 5500, 35.0),
    (110, "Orl Guard", "ORL", "MIA", G2, "PG/SG/G/UTIL", 5000, 34.0),
    (111, "Lal Guard", "LAL", "DEN", G3, "PG/G/UTIL", 4500, 31.0),
    (112, "Lal Wing", "LAL", "DEN", G3, "SF/F/UTIL", 4000, 30.0),
    (113, "Den Forward", "DEN", "LAL", G3, "PF/F/UTIL", 3800, 28.0),
    (114, "Den Cheap Center", "DEN", "LAL", G3, "C/UTIL", 3000, 40.0),
    (115, "Den Guard", "DEN", "LAL", G3, "SG/G/UTIL", 3500, 27.0),
    (116, "Lal Big", "LAL", "DEN", G3, "PF/C/F/UTIL", 5000, 33.0),
    (117, "Den Wing", "DEN", "LAL", G3, "SF/SG/G/F/UTIL", 6000, 36.0),
    (120, "Mia Bench", "MIA", "ORL", G2, "PG/G/UTIL", 4000, 26.0),
    (121, "Orl Bench", "ORL", "MIA", G2, "SG/G/UTIL", 3800, 25.0),
    (122, "Lal Bench", "LAL", "DEN", G3, "SF/F/UTIL", 3600, 24.0),
    (123, "Den Bench", "DEN", "LAL", G3, "PF/F/UTIL", 3400, 23.0),
    (124, "Bos Bench", "BOS", "NYK", G1, "C/UTIL", 3600, 22.0),
    (125, "Nyk Bench", "NYK", "BOS", G1, "PG/SG/G/UTIL", 3200, 21.0),
]
OUT_ID, UNMATCHED_ID = 118, 119
OUT_NAME, UNMATCHED_NAME = "Nyk Hurt Guard", "Mystery Rookie"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fp import nba_db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", tmp_path / "nba.db")
    db.connect().close()
    con = nba_db.connect(tmp_path / "nba.db")
    con.execute("INSERT INTO dk_slates (draft_group_id, game_day, label, source, games, start_utc, fetched_at) "
                "VALUES (?,?,?,?,?,?,?)", (DG, DAY, "Main", "import", 3, "2026-12-10T19:00:00Z", "2026-12-10T12:00:00Z"))
    con.execute("INSERT INTO projection_runs (run_id, game_day, created_at) VALUES (1, ?, ?)", (DAY, "2026-12-10T12:00:00Z"))
    rows = list(SEED) + [
        (OUT_ID, OUT_NAME, "NYK", "BOS", G1, "PG/G/UTIL", 9000, 0.0),
        (UNMATCHED_ID, UNMATCHED_NAME, "BOS", "NYK", G1, "SF/F/UTIL", 8000, None),
    ]
    for dk, name, team, opp, game, rp, sal, mean in rows:
        pid = None if mean is None else "P%d" % dk
        con.execute("INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, roster_positions, "
                    "salary, team, opp, game_id, game_day, tip_utc, dk_status, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (DG, dk, pid, name, rp.split("/")[0], rp, sal, team, opp, game, DAY, "2026-12-10T19:00:00Z", "",
                     "2026-12-10T12:00:00Z"))
        if pid:
            out = dk == OUT_ID
            con.execute("INSERT INTO fp_projections (run_id, player_id, scoring, name, team, minutes, minutes_source, status, "
                        "mean, sd, p10, p50, p90) VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (pid, "dk", name, team, 0.0 if out else 30.0, "out" if out else "market",
                         "OUT" if out else "ACTIVE", mean, mean / 4, mean * 0.6, mean, mean * 1.4))
    con.commit()
    con.close()
    from fp.api.app import app
    return TestClient(app)


def build(client, **kw):
    body = {"game_day": DAY, "draft_group_id": DG, "n": 10}
    body.update(kw)
    return client.post("/api/nba/optimize", json=body)


def ids(lu):
    return [p["dk_player_id"] for p in lu["players"]]


def test_every_lineup_is_valid(client):
    r = build(client, n=20)
    assert r.status_code == 200, r.text
    lineups = r.json()["lineups"]
    assert len(lineups) == 20
    roster = {s[0]: s for s in SEED}
    seen = set()
    for lu in lineups:
        assert [p["slot"] for p in lu["players"]] == SLOTS
        assert len(set(ids(lu))) == 8
        for p in lu["players"]:
            assert p["dk_player_id"] in roster, "OUT or unmatched player in a lineup"
            assert p["slot"] in p["roster_positions"].split("/")
        assert lu["salary"] == sum(p["salary"] for p in lu["players"]) <= 50000
        assert len({p["game_id"] for p in lu["players"]}) >= 2
        seen.add(tuple(sorted(ids(lu))))
    assert len(seen) == 20


def test_top_lineup_is_the_known_best(client):
    # Worked out from SEED (and checked against a brute force over all 8-player sets, not against the optimizer):
    # the five game-1 stars cost 50,000 so they cannot all play; best legal lineup is 333.0 at exactly 50,000.
    top = build(client, n=3).json()["lineups"][0]
    assert sorted(ids(top)) == [104, 105, 106, 107, 108, 110, 112, 114]
    assert top["salary"] == 50000
    assert top["proj"] == pytest.approx(333.0)
    assert [p["dk_player_id"] for p in top["players"] if p["slot"] == "C"] == [114]  # the only C-eligible player in it


def test_exclude_teams(client):
    r = build(client, n=10, exclude_teams=["nyk", "BOS"])
    assert r.status_code == 200, r.text
    for lu in r.json()["lineups"]:
        assert not {p["team"] for p in lu["players"]} & {"NYK", "BOS"}


def test_lock_on_excluded_team_is_422_naming_him(client):
    r = build(client, locks=[101], exclude_teams=["NYK"])
    assert r.status_code == 422
    assert "Nyk Star" in r.json()["detail"]


def _counts(lineups):
    c = {}
    for lu in lineups:
        for i in ids(lu):
            c[i] = c.get(i, 0) + 1
    return c


def test_locks_and_excludes(client):
    lus = build(client, n=10, locks=[101, 114], excludes=[104, 106]).json()["lineups"]
    assert lus
    for lu in lus:
        assert {101, 114} <= set(ids(lu))
        assert not {104, 106} & set(ids(lu))


def test_global_max_exposure(client):
    lus = build(client, n=10, max_exposure=0.5).json()["lineups"]
    assert len(lus) == 10
    assert max(_counts(lus).values()) <= 5


def test_per_player_exposure_cap(client):
    lus = build(client, n=10, exposures={"114": 0.2, "107": 0.0}).json()["lineups"]
    c = _counts(lus)
    assert c.get(114, 0) <= 2 and c.get(107, 0) == 0


def test_min_unique(client):
    lus = build(client, n=8, min_unique=3).json()["lineups"]
    assert len(lus) == 8
    for a in range(len(lus)):
        for b in range(a):
            assert len(set(ids(lus[a])) - set(ids(lus[b]))) >= 3


def test_min_salary(client):
    lus = build(client, n=10, min_salary=49500).json()["lineups"]
    assert lus and all(49500 <= lu["salary"] <= 50000 for lu in lus)


def test_randomness_is_reproducible_with_a_seed(client):
    a = build(client, n=5, randomness=0.5, seed=7).json()["lineups"]
    b = build(client, n=5, randomness=0.5, seed=7).json()["lineups"]
    c = build(client, n=5, randomness=0.5, seed=8).json()["lineups"]
    assert [ids(x) for x in a] == [ids(x) for x in b]
    assert [ids(x) for x in a] != [ids(x) for x in c]


def test_exposure_sum(client):
    d = build(client, n=10).json()
    pct = {e["dk_player_id"]: e["pct"] for e in d["exposure"]}
    sums = []
    for lu in d["lineups"]:
        assert lu["exposure_sum"] == pytest.approx(sum(pct[i] for i in ids(lu)), abs=0.11)
        sums.append(lu["exposure_sum"])
    assert d["exposure_sum"]["avg"] == pytest.approx(sum(sums) / len(sums), abs=0.11)
    assert d["exposure_sum"]["min"] == min(sums) and d["exposure_sum"]["max"] == max(sums)


def test_csv_matches_the_json_lineups(client):
    body = {"game_day": DAY, "draft_group_id": DG, "n": 6, "randomness": 0.3, "seed": 3}
    lus = client.post("/api/nba/optimize", json=body).json()["lineups"]
    r = client.post("/api/nba/optimize/csv", json=body)
    assert r.status_code == 200 and r.text.endswith("\n")
    lines = r.text.splitlines()
    assert lines[0] == "PG,SG,SF,PF,C,G,F,UTIL"
    assert len(lines) == 1 + len(lus)
    for line, lu in zip(lines[1:], lus):
        assert [int(x) for x in line.split(",")] == ids(lu)


def test_pool_lists_out_and_unmatched_as_left_out(client):
    d = client.get("/api/nba/pool", params={"game_day": DAY, "draft_group_id": DG}).json()
    row_ids = {r["dk_player_id"] for r in d["rows"]}
    assert OUT_ID not in row_ids and UNMATCHED_ID not in row_ids
    assert {s[0] for s in SEED} == row_ids
    left = {x["dk_player_id"]: x for x in d["left_out"]}
    assert left[OUT_ID]["reason"] == "OUT" and left[OUT_ID]["name"] == OUT_NAME
    assert left[UNMATCHED_ID]["reason"] == "no projection"
    assert [x["salary"] for x in d["left_out"]] == [9000, 8000]
    star = next(r for r in d["rows"] if r["dk_player_id"] == 101)
    assert star["proj"] == 60.0 and star["salary"] == 11000 and star["frozen"] is False


def test_locking_an_out_player_is_422_naming_him(client):
    r = build(client, locks=[OUT_ID])
    assert r.status_code == 422 and OUT_NAME in r.json()["detail"]


def test_unknown_slate_is_404(client):
    r = client.get("/api/nba/pool", params={"game_day": DAY, "draft_group_id": 1})
    assert r.status_code == 404
    assert build(client, draft_group_id=1).status_code == 404


def test_locking_an_out_player_by_player_id_is_422_naming_him(client):
    r = build(client, locks=["P%d" % OUT_ID])
    assert r.status_code == 422 and OUT_NAME in r.json()["detail"]


def test_locking_an_unknown_id_is_422(client):
    r = build(client, locks=[999999])
    assert r.status_code == 422 and "999999" in r.json()["detail"]


def test_a_short_build_says_how_many_were_asked_for(client):
    """A lock with max exposure 50% can only fill 5 of 10 lineups: the answer says so instead of a silent 5."""
    j = build(client, n=10, max_exposure=0.5, locks=[101]).json()
    assert j["n"] == 5 and j["requested"] == 10


def _early_game1(tmp_path):
    from fp import nba_db
    con = nba_db.connect(tmp_path / "nba.db")
    con.execute("UPDATE dk_salaries SET tip_utc=? WHERE game_id=?", ("2026-12-10T18:00:00Z", G1))
    con.commit()
    con.close()


def test_swap_time_leaves_out_earlier_games_unless_locked(client, tmp_path):
    _early_game1(tmp_path)
    lus = build(client, n=5, swap_utc="2026-12-10T19:00:00Z").json()["lineups"]
    assert lus
    for lu in lus:
        assert G1 not in {p["game_id"] for p in lu["players"]}
    lus = build(client, n=5, swap_utc="2026-12-10T19:00:00Z", locks=[101]).json()["lineups"]
    for lu in lus:
        assert [p["dk_player_id"] for p in lu["players"] if p["game_id"] == G1] == [101]


def test_swap_time_at_first_tip_is_the_whole_slate(client, tmp_path):
    _early_game1(tmp_path)
    top = build(client, n=1, swap_utc="2026-12-10T18:00:00Z").json()["lineups"][0]
    assert sorted(ids(top)) == [104, 105, 106, 107, 108, 110, 112, 114]


def test_bad_swap_time_is_422(client):
    r = build(client, swap_utc="soon")
    assert r.status_code == 422
    assert "Swap time" in r.json()["detail"]


# ---- Questionable players until the news is in (ADR 0046)
def _tag(tmp_path, status, starter=None, settings='{"questionable_share": 0.63}', who=("P114",)):
    from fp import nba_db
    con = nba_db.connect(tmp_path / "nba.db")
    con.execute("UPDATE projection_runs SET settings=? WHERE run_id=1", (settings,))
    con.executemany("UPDATE fp_projections SET status=?, starter=? WHERE player_id=?", [(status, starter, p) for p in who])
    con.commit()
    con.close()


def _row(client, dk_id):
    rows = client.get("/api/nba/pool", params={"game_day": DAY, "draft_group_id": DG}).json()["rows"]
    return next(r for r in rows if r["dk_player_id"] == dk_id)


@pytest.mark.parametrize("status,starter,share,want", [
    ("QUES", None, 0.63, 0.63), ("GTD", None, 0.63, 0.63), ("DTD", "expected", 0.63, 0.63), ("QUES", "confirmed", 0.63, None),
    ("PROB", None, 0.63, None), ("DOUBT", None, 0.63, None), ("OUT", None, 0.63, None), (None, None, 0.63, None),
    ("QUES", None, None, None), ("QUES", None, 1, None)])
def test_play_share(status, starter, share, want):
    from fp.optimizer.nba import play_share
    assert play_share(status, starter, share) == want


def test_questionable_player_counts_in_part_everywhere_on_the_optimizer(client, tmp_path):
    _tag(tmp_path, "QUES", who=("P104",))
    r = _row(client, 104)
    assert r["proj"] == pytest.approx(34.02) and r["full_proj"] == 54.0 and r["play_share"] == 0.63
    assert (r["sd"], r["p10"], r["p50"], r["p90"]) == pytest.approx((13.5, 32.4, 54.0, 75.6))     # they hold his chance to sit already
    top = build(client, n=1).json()["lineups"][0]
    assert 104 not in ids(top) and top["proj"] < 333.0
    j = build(client, n=1, locks=[104]).json()                                     # the Owner's lock wins
    lu = j["lineups"][0]
    him = next(p for p in lu["players"] if p["dk_player_id"] == 104)
    assert him["proj"] == pytest.approx(34.02) and him["salary"] == 9500
    assert lu["proj"] == pytest.approx(sum(p["proj"] for p in lu["players"]))
    assert next(e for e in j["exposure"] if e["dk_player_id"] == 104)["proj"] == pytest.approx(34.02)
    body = {"game_day": DAY, "draft_group_id": DG, "n": 1}
    assert [int(x) for x in client.post("/api/nba/optimize/csv", json=body).text.splitlines()[1].split(",")] == ids(top)


@pytest.mark.parametrize("status,starter,settings", [
    ("QUES", "confirmed", '{"questionable_share": 0.63}'), (None, None, '{"questionable_share": 0.63}'),
    ("PROB", None, '{"questionable_share": 0.63}'), ("QUES", None, '{"questionable_share": 1}'), ("QUES", None, "{}"),
    ("QUES", None, None)])                                                          # {} and None: a run from before the setting
def test_everyone_counts_in_full_without_a_cut(client, tmp_path, status, starter, settings):
    before = build(client, n=5, randomness=0.3, seed=4).json()["lineups"]
    _tag(tmp_path, status, starter, settings)
    after = build(client, n=5, randomness=0.3, seed=4).json()["lineups"]
    assert [ids(x) for x in after] == [ids(x) for x in before] and [x["proj"] for x in after] == [x["proj"] for x in before]
    assert _row(client, 114)["proj"] == 40.0 and _row(client, 114)["play_share"] is None


def test_rankings_keep_the_full_points_and_show_the_optimizers(client, tmp_path):
    _tag(tmp_path, "GTD")
    rows = {r["player_id"]: r for r in client.get("/api/nba/projections", params={"game_day": DAY}).json()["rows"]}
    assert rows["P114"]["mean"] == 40.0 and rows["P114"]["optimizer_points"] == pytest.approx(25.2)
    assert rows["P114"]["play_share"] == 0.63
    assert rows["P101"]["mean"] == 60.0 and rows["P101"]["optimizer_points"] is None and rows["P101"]["play_share"] is None


def test_a_new_run_stores_the_setting_and_it_can_be_turned_off(client):
    assert client.get("/api/nba/settings").json()["questionable_share"] == 0.63
    assert client.put("/api/nba/settings", json={"questionable_share": 1}).json()["questionable_share"] == 1
    assert client.put("/api/nba/settings", json={"questionable_share": 0}).status_code == 422
