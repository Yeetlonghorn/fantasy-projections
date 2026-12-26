"""The league endpoints: who may connect, what never leaves this computer, and what the Rankings page gets."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from fp import db, pipeline
from fp.league import espn, store
from fp.model.project import run_projections
from tests import fake_espn
from tests.fixtures_quant import SEASON, WEEK, make_fixture_db

BODY = {"league": "https://fantasy.espn.com/football/league?leagueId=777", "espn_s2": fake_espn.S2, "swid": fake_espn.SWID}
SECRETS = (fake_espn.S2, fake_espn.SWID, fake_espn.SWID.strip("{}"))


@pytest.fixture()
def env(monkeypatch, tmp_path):
    from fp.api.app import app
    path = tmp_path / "data" / "fp.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    con = make_fixture_db(path)
    fake_espn.name_players(con)
    ko = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)
    con.execute("DELETE FROM games")
    for i, (away, home) in enumerate((("NYG", "PHI"), ("BUF", "KC"))):
        con.execute("INSERT INTO games (game_id, season, week, kickoff_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?,?)",
                    (f"2026_13_{away}_{home}", SEASON, WEEK, (ko + timedelta(hours=3 * i)).isoformat(), away, home, "scheduled"))
    con.commit()
    run_projections(con, SEASON, WEEK)
    con.close()
    site = fake_espn.Site()
    monkeypatch.setattr(espn.requests, "get", site.get)
    monkeypatch.setattr(espn, "RAW", tmp_path / "raw")
    pc = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000))
    phone = TestClient(app, base_url="http://192.168.1.50:8000", client=("192.168.1.77", 5000))
    return pc, phone, site, tmp_path


def test_without_a_league_the_page_gets_nothing(env):
    pc, phone, _, _ = env
    assert phone.get("/api/leagues").json() == {"leagues": [], "can_connect": False, "can_sign_in": False}
    assert pc.get("/api/leagues").json() == {"leagues": [], "can_connect": True, "can_sign_in": True}


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "100.64.0.9"}, {"Tailscale-User-Login": "a@b.c"}, {"Host": "pc.tail1234.ts.net"},
    {"Host": "evil.example"}, {"Origin": "http://evil.example"}, {"Origin": "null"}])
def test_connect_is_refused_through_a_proxy_or_from_another_page(env, headers):
    pc, _, site, tmp = env
    assert pc.post("/api/leagues/connect", json=BODY, headers=headers).status_code == 403
    assert not site.calls and not espn.sign_in_path().exists()


def test_only_the_pc_may_connect_choose_or_remove(env):
    pc, phone, site, _ = env
    assert phone.post("/api/leagues/connect", json=BODY).status_code == 403 and not site.calls
    assert pc.post("/api/leagues/connect", json=BODY, headers={"Origin": "http://localhost:8000"}).status_code == 200
    assert phone.put("/api/leagues/777/team", json={"team_id": 2}).status_code == 403
    assert phone.delete("/api/leagues/777").status_code == 403
    assert phone.get("/api/leagues").json()["leagues"][0]["name"] == "Made-up League"
    assert phone.post("/api/leagues/777/sync").json()["last_error"] is None
    assert pc.delete("/api/leagues/777").status_code == 200 and pc.get("/api/leagues").json()["leagues"] == []


def test_the_sign_in_never_leaves_its_file(env, capfd):
    pc, _, site, tmp = env
    seen = []

    def keep(r):
        seen.append(r.text + str(r.headers))
        return r
    keep(pc.post("/api/leagues/connect", json=BODY))
    keep(pc.post("/api/leagues/connect", json={**BODY, "league": "nonsense"}))
    keep(pc.post("/api/leagues/connect", json={**BODY, "swid": 5}))
    keep(pc.post("/api/leagues/connect", json={**BODY, "espn_s2": fake_espn.S2 + " x"}))
    keep(pc.post("/api/leagues/connect", content=json.dumps(BODY)[:-1], headers={"Content-Type": "application/json"}))
    site.down = espn.requests.ConnectionError(fake_espn.S2)
    keep(pc.post("/api/leagues/777/sync"))
    keep(pc.post("/api/leagues/connect", json=BODY))
    for url in ("/api/leagues", f"/api/leagues/777/week?season={SEASON}&week={WEEK}", "/api/status",
                f"/api/projections?season={SEASON}&week={WEEK}&scoring=league&league_id=777"):
        keep(pc.get(url))
    snap = pc.get("/api/snapshot?sport=nfl")
    assert snap.status_code == 200
    out = capfd.readouterr()
    files = [p.read_bytes() for p in tmp.rglob("*") if p.is_file() and p != espn.sign_in_path()]
    assert len(files) >= 2
    for secret in SECRETS:
        assert not any(secret in t for t in seen) and secret not in out.out + out.err
        assert secret.encode() not in snap.content and not any(secret.encode() in f for f in files)
    assert json.loads(espn.sign_in_path().read_text())["espn_s2"] == fake_espn.S2
    assert b"Real" not in b"".join(files)       # nor the league members' names


def test_sign_in_file_is_ignored_by_git():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ("espn_cookies.json", "espn_cookies.json.new"):
        assert subprocess.run(["git", "check-ignore", "-q", f"data/{name}"], cwd=str(root)).returncode == 0


def test_a_refused_sign_in_is_not_saved(env):
    pc, _, _, _ = env
    r = pc.post("/api/leagues/connect", json={**BODY, "espn_s2": "wrongwrongwrongwrongwrong"})
    assert r.status_code == 400 and "refused" in r.json()["detail"]
    assert not espn.sign_in_path().exists() and pc.get("/api/leagues").json()["leagues"] == []


def test_a_public_league_does_not_replace_the_saved_sign_in(env):
    pc, _, site, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    good = espn.saved_sign_in()
    site.private = False
    assert pc.post("/api/leagues/connect", json={**BODY, "espn_s2": "mistyped" * 5}).status_code == 200
    assert espn.saved_sign_in() == good


def test_a_second_league_uses_the_saved_sign_in(env):
    pc, _, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    assert pc.post("/api/leagues/connect", json={"league": "888"}).json() == {"league_id": "888"}
    assert len(pc.get("/api/leagues").json()["leagues"]) == 2


def test_league_tab_and_week(env):
    pc, phone, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    p = {"season": SEASON, "week": WEEK}
    rows = phone.get("/api/projections", params={**p, "scoring": "league", "league_id": "777"}).json()["rows"]
    assert [r["rank"] for r in rows] == list(range(1, len(rows) + 1))
    assert all(a["proj"] >= b["proj"] for a, b in zip(rows, rows[1:]))
    ppr = {r["player_id"]: r for r in phone.get("/api/projections", params={**p, "scoring": "ppr"}).json()["rows"]}
    assert {r["player_id"] for r in rows} == set(ppr)
    for r in rows:      # ESPN's default PPR rules = our PPR for these positions; DST has its own steps
        same = r["proj"] == pytest.approx(ppr[r["player_id"]]["proj"])
        assert same == (r["position"] != "DST"), r["name"]
        assert set(r) == set(ppr[r["player_id"]])
    w = phone.get("/api/leagues/777/week", params=p).json()
    assert w["current"] and w["yards_allowed"] and w["owners"]["KC_QB1"]["status"] == "mine"
    assert w["matchup"]["opponent"]["name"] == "The Rivals" and 0 < w["matchup"]["win"] <= 1
    assert w["lineup"]["gain"] > 0 and [u["name"] for u in w["unmatched"]] == ["Nobody Known", "Total Stranger"]


def test_colors_and_lineup_on_the_rosters_week_only(env):
    pc, _, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    w = pc.get("/api/leagues/777/week", params={"season": SEASON, "week": WEEK - 1}).json()
    assert w["current"] is False and not {"owners", "lineup"} & set(w)


def test_bad_requests(env):
    pc, _, _, _ = env
    p = {"season": SEASON, "week": WEEK}
    assert pc.get("/api/projections", params={**p, "scoring": "league"}).status_code == 400
    assert pc.get("/api/projections", params={**p, "scoring": "ppr", "league_id": "777"}).status_code == 400
    assert pc.get("/api/projections", params={**p, "scoring": "league", "league_id": "777"}).status_code == 404
    assert pc.post("/api/leagues/777/sync").status_code == 404
    pc.post("/api/leagues/connect", json=BODY)
    assert pc.put("/api/leagues/777/team", json={"team_id": 55}).status_code == 400


def test_a_scheduled_refresh_syncs_after_the_projections(env, monkeypatch):
    """The refresh reads the leagues too; without one it asks ESPN's fantasy site nothing."""
    pc, _, site, _ = env

    def refresh():
        for m in (pipeline.sleeper, pipeline.espn, pipeline.draftkings, pipeline.rotowire):
            for n in dir(m):
                if n.startswith("download"):
                    monkeypatch.setattr(m, n, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
        lines = []
        run = pipeline.run(SEASON, WEEK, odds_only=True, log=lines.append)
        return run, "\n".join(lines)
    _, log = refresh()
    assert not site.calls and "espn leagues" not in log
    pc.post("/api/leagues/connect", json=BODY)
    con = db.connect()
    site.raw = fake_espn.answer(name="After the refresh")
    run, log = refresh()
    assert "[ok]   espn leagues: 1 of 1 leagues" in log
    assert store.get(con, "777")["name"] == "After the refresh"
    assert {r[0] for r in con.execute("SELECT run_id FROM league_lineups")} == {run}
    site.down = espn.requests.Timeout("x")
    _, log = refresh()
    assert "0 of 1 leagues; 777: ESPN could not be reached" in log
    assert pc.get("/api/leagues").json()["leagues"][0]["last_error"].startswith("ESPN could not be reached")
    con.close()


def _runs(n):
    """n more projection runs of the week, each with one betting price moved, so the numbers differ."""
    con = db.connect()
    for i in range(n):
        con.execute("UPDATE props SET line = line * 1.05 WHERE player_id='KC_QB1' AND line IS NOT NULL")
        con.commit()
        run_projections(con, SEASON, WEEK)
    con.close()


def test_history_is_the_league_points_of_every_run(env):
    pc, phone, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    _runs(2)
    p = {"season": SEASON, "week": WEEK}
    h = phone.get("/api/leagues/777/history", params=p).json()
    assert h["current"] and len(h["runs"]) == 3 and h["without_points"] == 0
    assert h["runs"] == sorted(h["runs"], key=lambda r: r["run_id"]) and all(r["created_at"] for r in h["runs"])
    w = phone.get("/api/leagues/777/week", params=p).json()
    assert w["run_id"] == h["runs"][-1]["run_id"]
    mine = {x["player_id"] for x in w["lineup"]["players"] if x["player_id"]}
    assert set(h["points"]) == mine                     # the Owner's own players unless others are asked for
    for i, run in enumerate(h["runs"]):                 # the very numbers of the My league tab of that run
        rows = phone.get("/api/projections", params={**p, "scoring": "league", "league_id": "777", "run_id": run["run_id"]}).json()["rows"]
        want = {r["player_id"]: r["proj"] for r in rows}
        assert mine - set(want) == {"BUF_K1"}           # ALL leaves the kicker out
        assert all(h["points"][pid][i] == pytest.approx(want[pid], abs=1e-9) for pid in mine & set(want))
    now = {x["player_id"]: x["points"] for x in w["lineup"]["players"] if x["why"] is None}
    assert now and all(h["points"][pid][-1] == pytest.approx(v, abs=1e-9) for pid, v in now.items())


def test_history_of_chosen_players_and_runs(env):
    pc, phone, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    _runs(1)
    p = {"season": SEASON, "week": WEEK}
    first = phone.get("/api/leagues/777/history", params=p).json()["runs"][0]["run_id"]
    h = phone.get("/api/leagues/777/history", params={**p, "players": "BUF_QB1,nobody", "runs": str(first)}).json()
    assert [r["run_id"] for r in h["runs"]] == [first]
    assert h["points"]["BUF_QB1"][0] > 0 and h["points"]["nobody"] == [None]
    every = phone.get("/api/leagues/777/history", params={**p, "players": "all", "runs": str(first)}).json()["points"]
    assert every["BUF_QB1"] == h["points"]["BUF_QB1"] and len(every) > 20
    assert phone.get("/api/leagues/777/history", params={**p, "runs": "x"}).status_code == 400


def test_history_never_fills_a_run_without_league_points(env):
    """Runs from before league scoring saved no simulation inputs: they are counted and left out, not estimated."""
    pc, phone, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    _runs(1)
    con = db.connect()
    first = con.execute("SELECT MIN(run_id) FROM projection_runs WHERE week=?", (WEEK,)).fetchone()[0]
    con.execute("DELETE FROM sim_inputs WHERE run_id=?", (first,))
    con.commit()
    con.close()
    h = phone.get("/api/leagues/777/history", params={"season": SEASON, "week": WEEK}).json()
    assert len(h["runs"]) == 1 and h["runs"][0]["run_id"] > first and h["without_points"] == 1


def test_history_is_for_the_rosters_week_only(env):
    pc, _, _, _ = env
    pc.post("/api/leagues/connect", json=BODY)
    assert pc.get("/api/leagues/777/history", params={"season": SEASON, "week": WEEK - 1}).json() == {"current": False}
    assert pc.get("/api/leagues/999/history", params={"season": SEASON, "week": WEEK}).status_code == 404


@pytest.mark.parametrize("name,table", [("index.html", ".tw"), ("team.html", ".tml")])
def test_the_scoring_note_is_closed_below_the_table_until_clicked(env, name, table):
    from pathlib import Path
    from urllib.parse import urlsplit
    pw = pytest.importorskip("playwright.sync_api")
    pc, _, site, _ = env
    # sacks taken (stat 64) are a rule we do not project
    site.raw["league"]["settings"]["scoringSettings"]["scoringItems"].append({"statId": 64, "points": -1.0, "pointsOverrides": {}})
    assert pc.post("/api/leagues/connect", json=BODY).status_code == 200
    assert pc.put("/api/leagues/777/team", json={"team_id": 1}).status_code == 200

    def serve(route):
        u = urlsplit(route.request.url)
        r = pc.request(route.request.method, u.path + (f"?{u.query}" if u.query else ""), content=route.request.post_data)
        route.fulfill(status=r.status_code, body=r.content, content_type=r.headers.get("content-type", ""))
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except pw.Error as e:
            pytest.skip(f"no browser: {e}")
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.route("**/*", serve)
        page.goto(f"http://localhost:8000/{name}")
        note = page.locator("#lgnotes details")
        note.wait_for()
        assert note.locator("summary").inner_text() == "Scoring"
        assert not note.locator("div").is_visible()
        assert note.bounding_box()["y"] >= page.locator(table).bounding_box()["y"] + page.locator(table).bounding_box()["height"]
        note.locator("summary").click()
        assert "sacked (-1" in note.locator("div").inner_text()
        browser.close()
