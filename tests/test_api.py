from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fp import db


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import importlib.util
    import sys
    from pathlib import Path

    path = tmp_path_factory.mktemp("api") / "t.db"
    mp = pytest.MonkeyPatch()
    mp.setattr(db, "DB_PATH", path)
    spec = importlib.util.spec_from_file_location("seed_demo", Path(__file__).parent.parent / "scripts" / "seed_demo.py")
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    mp.setattr(sys, "argv", ["seed", "--season", "2026", "--week", "14"])
    seed.main()
    from fp.api.app import app
    yield TestClient(app)
    mp.undo()


def test_weeks(client):
    w = client.get("/api/weeks").json()
    assert [(x["season"], x["week"]) for x in w] == [(2026, 14), (2026, 13)]
    assert w[0]["run_id"] > w[1]["run_id"]


def test_slates(client):
    s = client.get("/api/slates", params={"season": 2026, "week": 14}).json()
    assert {x["games"] for x in s} == {12, 3}
    assert s[0]["games"] == 12 and s[0]["label"] and s[0]["players"] > 0 and s[0]["earliest_kickoff"]


def test_projections_dk(client):
    j = client.get("/api/projections", params={"season": 2026, "week": 14, "scoring": "dk"}).json()
    rows = j["rows"]
    assert rows and rows[0]["rank"] == 1
    assert all(rows[i]["proj"] >= rows[i + 1]["proj"] for i in range(len(rows) - 1))
    priced = [r for r in rows if r["salary"]]
    assert priced and all(abs(r["value"] - r["proj"] / (r["salary"] / 1000)) < 0.01 for r in priced)
    assert any(r["injury"] for r in rows)
    assert all((r["injury"] or {}).get("status") != "Active" for r in rows)
    qb = next(r for r in rows if r["position"] == "QB")
    assert "pass_yds" in qb["stats"]
    for r in rows:
        assert set(r["sources"]) == set(r["stats"]) == set(r["n_books"])
        assert set(r["sources"].values()) <= {"market", "model"}
    srcs = [v for r in rows for v in r["sources"].values()]
    assert "market" in srcs and "model" in srcs


def test_projections_filters(client):
    p = {"season": 2026, "week": 14, "scoring": "ppr"}
    assert {r["position"] for r in client.get("/api/projections", params={**p, "position": "QB"}).json()["rows"]} == {"QB"}
    flex = {r["position"] for r in client.get("/api/projections", params={**p, "position": "FLEX"}).json()["rows"]}
    assert flex == {"RB", "WR", "TE"}
    assert client.get("/api/projections", params={**p, "position": "XX"}).status_code == 400
    assert client.get("/api/projections", params={**p, "scoring": "bad"}).status_code == 400
    assert client.get("/api/projections", params={"season": 2026, "week": 1}).json()["rows"] == []


def test_run_id_selects_older_run(client):
    w = client.get("/api/weeks").json()[0]
    new = client.get("/api/projections", params={"season": 2026, "week": 14}).json()
    old = client.get("/api/projections", params={"season": 2026, "week": 14, "run_id": w["run_id"] - 1}).json()
    assert old["run_id"] == w["run_id"] - 1 and old["rows"][0]["proj"] != new["rows"][0]["proj"]


def _req(client):
    run = client.get("/api/weeks").json()[0]["run_id"]
    dg = client.get("/api/slates", params={"season": 2026, "week": 14}).json()[0]["draft_group_id"]
    return {"run_id": run, "draft_group_id": dg}


def test_optimize_and_locks(client):
    base = _req(client)
    pool = client.get("/api/pool", params=base).json()
    lock = next(p for p in pool if p["position"] == "WR")
    excl = next(p for p in pool if p["position"] == "QB")
    r = client.post("/api/optimize", json={**base, "n": 4, "locks": [lock["dk_player_id"]],
                                           "excludes": [excl["dk_player_id"]], "min_unique": 2})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["n"] == 4
    for lu in j["lineups"]:
        assert lu["salary"] <= 50000 and len(lu["players"]) == 9
        ids = [p["dk_player_id"] for p in lu["players"]]
        assert lock["dk_player_id"] in ids and excl["dk_player_id"] not in ids
    assert j["exposure"][0]["pct"] <= 100


def test_pool_has_the_rankings_floor_and_ceiling(client):
    base = _req(client)
    pool = client.get("/api/pool", params=base).json()
    con = db.connect()
    want = {r["player_id"]: (r["p10"], r["p90"]) for r in con.execute(
        "SELECT player_id, p10, p90 FROM fp_projections WHERE run_id = ? AND scoring = 'dk'", (base["run_id"],))}
    con.close()
    assert any(p["player_id"] in want for p in pool)
    for p in pool:  # a salary row without a projection has no floor or ceiling, never a made-up 0
        assert (p["p10"], p["p90"]) == want.get(p["player_id"], (None, None))


def test_optimize_slot_lock(client):
    base = _req(client)
    pool = client.get("/api/pool", params=base).json()
    rb = next(p for p in pool if p["position"] == "RB")
    r = client.post("/api/optimize", json={**base, "n": 2, "qb_stack": 0, "slot_locks": {str(rb["dk_player_id"]): "FLEX"}})
    assert r.status_code == 200, r.text
    for lu in r.json()["lineups"]:
        assert [p["dk_player_id"] for p in lu["players"] if p["slot"] == "FLEX"] == [rb["dk_player_id"]]
    bad = client.post("/api/optimize", json={**base, "slot_locks": {str(rb["dk_player_id"]): "QB"}})
    assert bad.status_code == 422 and "cannot play QB" in bad.json()["detail"]


def test_optimize_exposure(client):
    base = _req(client)
    r = client.post("/api/optimize", json={**base, "n": 4, "max_exposure": 0.5, "qb_stack": 0}).json()
    assert max(e["count"] for e in r["exposure"]) <= 2


def test_optimize_exposure_sum(client):
    r = client.post("/api/optimize", json={**_req(client), "n": 5, "qb_stack": 0}).json()
    pct = {e["dk_player_id"]: e["pct"] for e in r["exposure"]}
    sums = []
    for lu in r["lineups"]:
        exp = round(sum(pct[p["dk_player_id"]] for p in lu["players"]), 1)
        assert lu["exposure_sum"] == exp
        sums.append(exp)
    s = r["exposure_sum"]
    assert s["min"] == min(sums) and s["max"] == max(sums)
    assert abs(s["avg"] - sum(sums) / len(sums)) <= 0.05


def test_optimize_csv(client):
    r = client.post("/api/optimize/csv", json={**_req(client), "n": 2})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    lines = r.text.strip().split("\n")
    assert lines[0] == "QB,RB,RB,WR,WR,WR,TE,FLEX,DST" and len(lines) == 3


def test_optimize_errors(client):
    assert client.post("/api/optimize", json={"run_id": 1, "draft_group_id": 999}).status_code == 404
    assert client.post("/api/optimize", json={**_req(client), "n": 0}).status_code == 422


def test_static_pages(client):
    assert client.get("/").status_code == 200
    assert client.get("/optimizer.html").status_code == 200


def _proj(client, **kw):
    return client.get("/api/projections", params={"season": 2026, "week": 14, "scoring": "ppr", **kw}).json()["rows"]


def test_kicker_projections(client):
    rows = _proj(client, position="K")
    assert rows and {r["position"] for r in rows} == {"K"}
    assert [r["pos_rank"] for r in rows[:3]] == ["K1", "K2", "K3"]
    for s in ("fg_made", "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "xp_made"):
        assert s in rows[0]["stats"]


def test_idp_projections(client):
    lb, db_, idp = (_proj(client, position=p) for p in ("LB", "DB", "IDP"))
    assert lb and db_ and {r["position"] for r in lb} == {"LB"} and {r["position"] for r in db_} == {"DB"}
    assert {r["position"] for r in idp} == {"LB", "DB"} and len(idp) == len(lb) + len(db_)
    assert lb[0]["pos_rank"] == "LB1" and "tackles" in lb[0]["stats"]
    # IDP overall ordering is by projection, pos_rank counts within each position
    assert all(idp[i]["proj"] >= idp[i + 1]["proj"] for i in range(len(idp) - 1))
    assert {r["pos_rank"] for r in idp if r["position"] == "DB"} >= {"DB1", "DB2"}


def test_all_and_flex_exclude_k_idp(client):
    for p in ("ALL", "FLEX"):
        assert not {r["position"] for r in _proj(client, position=p)} & {"K", "LB", "DB"}
    assert "DST" in {r["position"] for r in _proj(client, position="ALL")}


def test_k_idp_have_no_dk_rows(client):
    for p in ("K", "LB", "DB", "IDP"):
        assert _proj(client, position=p, scoring="dk") == []
    assert not {r["position"] for r in _proj(client, scoring="dk")} & {"K", "LB", "DB"}


def test_games_windows(client):
    g = client.get("/api/games", params={"season": 2026, "week": 14}).json()
    assert len(g) == 16
    by_ko = {x["kickoff_utc"][:16]: x["window"] for x in g}
    assert by_ko["2026-12-04T01:15"] == "TNF"        # Thu 8:15pm ET
    assert by_ko["2026-12-06T18:00"] == "Sun early"  # Sun 13:00 ET
    assert by_ko["2026-12-06T21:25"] == "Sun late"   # Sun 16:25 ET
    assert by_ko["2026-12-07T01:20"] == "SNF"        # Sun 20:20 ET
    assert by_ko["2026-12-08T01:15"] == "MNF"        # Mon 20:15 ET
    assert [x["kickoff_utc"] for x in g] == sorted(x["kickoff_utc"] for x in g)
    assert g[0]["away"] and g[0]["home"] and "started" in g[0] and g[0]["status"]


def test_kickoff_window_edges():
    from datetime import datetime, timezone
    from fp.api.app import kickoff_window
    w = lambda *a: kickoff_window(datetime(*a, tzinfo=timezone.utc))
    assert w(2026, 12, 6, 14, 30) == "Sun morning"  # 9:30 ET (London)
    assert w(2026, 12, 6, 19, 59) == "Sun early"
    assert w(2026, 12, 6, 20, 0) == "Sun late"      # 15:00 ET
    assert w(2026, 12, 7, 0, 59) == "Sun late"
    assert w(2026, 12, 7, 1, 0) == "SNF"            # 20:00 ET
    assert w(2026, 9, 6, 17, 0) == "Sun early"      # DST: 13:00 EDT


def test_from_kickoff_filter(client):
    allr = _proj(client)
    late = _proj(client, from_kickoff="2026-12-06T21:00:00Z")
    games = {g["game_id"]: g["kickoff_utc"] for g in client.get("/api/games", params={"season": 2026, "week": 14}).json()}
    assert 0 < len(late) < len(allr)
    assert all(games[r["game_id"]] >= "2026-12-06T21:00" for r in late)
    assert [r["rank"] for r in late] == list(range(1, len(late) + 1))
    mnf = _proj(client, from_kickoff="2026-12-08T01:15:00+00:00")
    assert mnf and {games[r["game_id"]][:16] for r in mnf} == {"2026-12-08T01:15"}
    assert _proj(client, from_kickoff="2027-01-01T00:00:00Z") == []
    assert client.get("/api/projections", params={"season": 2026, "week": 14, "from_kickoff": "junk"}).status_code == 400


def test_frozen_run_id_passthrough(client):
    rows = _proj(client)
    frozen = [r for r in rows if r["frozen_run_id"] is not None]
    assert frozen and len(frozen) < len(rows)
    runs = client.get("/api/weeks").json()[0]["run_id"]
    assert all(r["frozen_run_id"] < runs for r in frozen)
    assert all(r["frozen_run_id"] is None for r in rows if r["game_id"] not in {x["game_id"] for x in frozen})


def test_default_slate_prefers_unfinished():
    from fp.api.app import _default_slate
    sl = [{"draft_group_id": 1, "finished": True}, {"draft_group_id": 2, "finished": False}]
    assert _default_slate(sl) == 2
    assert _default_slate([{"draft_group_id": 1, "finished": True}]) == 1
    assert _default_slate([]) is None


def test_slate_selection_changes_pool_and_optimize(client):
    s = client.get("/api/slates", params={"season": 2026, "week": 14}).json()
    assert sum(1 for x in s if x["default"]) == 1
    run = client.get("/api/weeks").json()[0]["run_id"]
    small = next(x for x in s if x["games"] == 3)
    big = next(x for x in s if x["games"] == 12)
    p_small = client.get("/api/pool", params={"run_id": run, "draft_group_id": small["draft_group_id"]}).json()
    p_big = client.get("/api/pool", params={"run_id": run, "draft_group_id": big["draft_group_id"]}).json()
    assert len(p_small) == small["players"] < len(p_big)
    ids_small = {p["dk_player_id"] for p in p_small}
    r = client.post("/api/optimize", json={"run_id": run, "draft_group_id": small["draft_group_id"], "n": 2})
    assert r.status_code == 200, r.text
    for lu in r.json()["lineups"]:
        assert len(lu["players"]) == 9
        assert {p["team"] for p in lu["players"]} <= {p["team"] for p in p_small}


def test_slates_empty_shape(client):
    # a week with no DK rows returns an empty list (the page shows the empty state)
    r = client.get("/api/slates", params={"season": 2026, "week": 1})
    assert r.status_code == 200 and r.json() == []


def test_import_slate_endpoint(client, monkeypatch):
    import sys
    import types
    from fp import pipeline
    seen = {}

    def fake_import(con, csv_text, label=None):
        seen.update(text=csv_text, label=label)
        return {"draft_group_id": -7, "rows": 3, "games": 1, "label": label or "x"}

    mod = types.ModuleType("fp.ingest.draftkings")
    mod.import_salary_csv = fake_import
    monkeypatch.setitem(sys.modules, "fp.ingest.draftkings", mod)
    calls = []
    monkeypatch.setattr("fp.model.project.run_projections", lambda con, s, w, *a, **k: calls.append((s, w)) or 1)
    r = client.post("/api/slates/import", params={"season": 2026, "week": 14, "label": "Sun main"},
                    content="Position,Name\nQB,A\n", headers={"Content-Type": "text/csv"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["draft_group_id"] == -7 and j["rows"] == 3 and j["label"] == "Sun main" and j["reprojecting"] is True
    assert seen["text"].startswith("Position") and seen["label"] == "Sun main"
    import time
    for _ in range(50):
        if not pipeline.STATUS["running"]:
            break
        time.sleep(0.05)
    assert calls == [(2026, 14)] and not pipeline.STATUS["running"]
    assert client.post("/api/slates/import", content="  ", headers={"Content-Type": "text/csv"}).status_code == 400


def test_optimize_swap_time(client):
    """Late swap: players kicking off before swap_utc are left out unless locked."""
    base = _req(client)
    pool = client.get("/api/pool", params=base).json()
    kos = sorted({p["kickoff_utc"] for p in pool if p["kickoff_utc"]})
    assert len(kos) >= 2
    swap = kos[1]
    early = {p["dk_player_id"] for p in pool if p["kickoff_utc"] and p["kickoff_utc"] < swap}
    r = client.post("/api/optimize", json={**base, "n": 3, "qb_stack": 0, "swap_utc": swap})
    assert r.status_code == 200, r.text
    for lu in r.json()["lineups"]:
        assert not early & {p["dk_player_id"] for p in lu["players"]}
    held = next(p for p in pool if p["dk_player_id"] in early and p["position"] in ("RB", "WR"))
    r = client.post("/api/optimize", json={**base, "n": 2, "qb_stack": 0, "swap_utc": swap,
                                           "locks": [held["dk_player_id"]]})
    assert r.status_code == 200, r.text
    for lu in r.json()["lineups"]:
        ids = {p["dk_player_id"] for p in lu["players"]}
        assert held["dk_player_id"] in ids and not (early - {held["dk_player_id"]}) & ids
    assert client.post("/api/optimize", json={**base, "swap_utc": "soon"}).status_code == 422
