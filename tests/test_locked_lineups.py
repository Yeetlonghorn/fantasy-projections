"""Locked lineups: a built lineup is saved per slate and late swapped from later (NFL and NBA)."""
from __future__ import annotations

from test_api import client as nfl  # noqa: F401  (seeded NFL site)
from test_api_nba_optimizer import DAY, DG, client as nba  # noqa: F401  (seeded NBA game day)

URL = "/api/locked_lineups"


def _body(sport, dg, lu):
    return {"sport": sport, "draft_group_id": dg,
            "players": [{k: p[k] for k in ("dk_player_id", "slot", "proj")} for p in lu["players"]]}


def _list(c, sport, dg):
    return c.get(URL, params={"sport": sport, "draft_group_id": dg}).json()


def _nba_build(c, **kw):
    r = c.post("/api/nba/optimize", json={"game_day": DAY, "draft_group_id": DG, "n": 1, **kw})
    assert r.status_code == 200, r.text
    return r.json()["lineups"][0]


def test_nba_save_list_delete(nba):
    lu = _nba_build(nba)
    r = nba.post(URL, json=_body("nba", DG, lu))
    assert r.status_code == 200, r.text
    got = r.json()
    assert [(p["slot"], p["dk_player_id"], p["name"], p["salary"]) for p in got["players"]] == \
        [(p["slot"], p["dk_player_id"], p["name"], p["salary"]) for p in lu["players"]]
    assert got["salary"] == lu["salary"] and abs(got["proj"] - lu["proj"]) < 0.1
    assert nba.post(URL, json=_body("nba", DG, lu)).json()["id"] == got["id"]  # twice = once
    assert _list(nba, "nba", DG) == [got]
    assert _list(nba, "nba", DG + 1) == [] and _list(nba, "nfl", DG) == []
    assert nba.delete(f"{URL}/{got['id']}").json() == {"deleted": True}
    assert nba.delete(f"{URL}/{got['id']}").json() == {"deleted": False}
    assert _list(nba, "nba", DG) == []


def test_bad_lineups_are_refused(nba):
    good = _body("nba", DG, _nba_build(nba))
    for change in (lambda b: b["players"].pop(),
                   lambda b: b["players"][0].update(dk_player_id=999999),
                   lambda b: b["players"][0].update(dk_player_id=b["players"][1]["dk_player_id"]),
                   lambda b: b.update(draft_group_id=DG + 1)):
        b = {**good, "players": [dict(p) for p in good["players"]]}
        change(b)
        assert nba.post(URL, json=b).status_code == 422
    assert nba.post(URL, json={**good, "sport": "mlb"}).status_code == 400
    assert _list(nba, "nba", DG) == []


def test_nfl_save_then_late_swap(nfl):
    """What the page's Late swap button sends: started players locked in their slots, the rest rebuilt."""
    run = nfl.get("/api/weeks").json()[0]["run_id"]
    dg = nfl.get("/api/slates", params={"season": 2026, "week": 14}).json()[0]["draft_group_id"]
    req = {"run_id": run, "draft_group_id": dg, "n": 1}
    lu = nfl.post("/api/optimize", json=req).json()["lineups"][0]
    got = nfl.post(URL, json=_body("nfl", dg, lu)).json()
    assert [p["slot"] for p in got["players"]] == [p["slot"] for p in lu["players"]]
    starts = sorted({p["start_utc"] for p in got["players"]})
    assert len(starts) > 1
    swap = starts[-1]
    held = {p["dk_player_id"]: p["slot"] for p in got["players"] if p["start_utc"] < swap}
    new = nfl.post("/api/optimize", json={**req, "locks": list(held), "slot_locks": held, "swap_utc": swap}).json()
    ps = {p["dk_player_id"]: p for p in new["lineups"][0]["players"]}
    assert all(ps[i]["slot"] == s for i, s in held.items())
    assert all(p["kickoff_utc"] >= swap for i, p in ps.items() if i not in held)
    nfl.delete(f"{URL}/{got['id']}")
