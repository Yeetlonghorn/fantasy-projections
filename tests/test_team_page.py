"""web/team.js in a real browser, with the site answering through FastAPI's test client."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from fp import db
from fp.model.project import run_projections
from tests import fake_espn
from tests.fixtures_quant import SEASON, WEEK
from tests.test_api_league import BODY, env  # noqa: F401 - fixture


@pytest.fixture()
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except pw.Error:
            pytest.skip("no Chromium for Playwright")
        yield b
        b.close()


def test_an_opponents_starter_without_props_is_named_as_starting_at_0(browser, env):  # noqa: F811
    """ADR 0042 and 0047 together: his 0 lifts my chance, so the page has to say where that comes from."""
    pc, _, site, _ = env
    third = fake_espn.entry(9, "Buf WR3", "WR", "BUF", 4)
    sits = fake_espn.entry(32, "Kc TE1", "TE", "KC", 20)
    site.raw = fake_espn.answer(mine=[e for e in fake_espn.MINE if e["playerId"] != 9], others=fake_espn.OTHERS + [third, sits], waivers=[])
    assert pc.post("/api/leagues/connect", json=BODY).status_code == 200
    con = db.connect(db.DB_PATH)
    con.execute("UPDATE props SET fetched_at=? WHERE fetched_at>'2026-12-06'", (datetime.now(timezone.utc).isoformat(),))
    con.commit()
    run_projections(con, SEASON, WEEK, no_props_hours=1000)
    con.close()

    def answer(route):
        url = route.request.url.replace("http://localhost:8000", "")
        r = pc.request(route.request.method, url, content=route.request.post_data)
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "")})

    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", answer)
    page.goto("http://localhost:8000/team.html")
    page.wait_for_selector("#versus h2")
    text = page.inner_text("#versus")
    assert "Win chance" in text and "first lock" not in text and "simulated weeks" not in text   # both taken off (Owner, 2026-12-26)
    bench = page.locator("[aria-label='Both benches'] li")
    rows = [bench.nth(i).inner_text() for i in range(bench.count())]
    assert len(rows) == 4 and [("IR" in r) for r in rows] == [False, False, False, True]      # three on my bench, one on IR
    assert "Kc TEone KC TE" in rows[0] and "Nobody Known" in rows[2]                                   # no projection: last
    assert "Kc TEone" not in page.inner_text("[aria-label='Both lineups']")
    assert "The Rivals has Buf WRthree starting at 0" in text and "no props, projected as not playing" in text
    assert "Nobody Known" in page.inner_text("#lgmiss") and "optimal" not in page.inner_text("body").lower()
    page.goto("http://localhost:8000/")
    page.wait_for_selector("tr.lg-mine")
    page.wait_for_function("document.getElementById('lgmiss').innerText.includes('Nobody Known')")
    assert "optimal" not in page.inner_text("body").lower()
    assert errors == []


def test_the_player_list_is_only_on_rankings(browser, env):  # noqa: F811
    """Owner, 2026-12-25: My team has no player list; the list, its filter and the scoring note stay on Rankings."""
    pc = env[0]
    assert pc.post("/api/leagues/connect", json=BODY).status_code == 200

    def answer(route):
        url = route.request.url.replace("http://localhost:8000", "")
        r = pc.request(route.request.method, url, content=route.request.post_data)
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "")})

    for size in ({"width": 1280, "height": 900}, {"width": 390, "height": 844}):
        page = browser.new_page(viewport=size)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", answer)
        page.goto("http://localhost:8000/team.html")
        page.wait_for_selector("#moved *")
        assert page.inner_text("#moved") and page.is_visible("#lgsync")
        assert page.inner_text("#chart") and page.locator("#chart table").count() == 0 and "Total points in your" not in page.inner_text("#chart")
        assert not page.is_visible("#lgfilter") and page.locator("#tbody, #pills, #q, #lgnotes").count() == 0
        page.click('#range [data-k="week"]')
        assert page.get_attribute('#range [data-k="week"]', "aria-pressed") == "true"
        page.goto("http://localhost:8000/")
        phone = size["width"] == 390                  # there the filter is a menu in the row of buttons (rankings_top.js)
        page.wait_for_selector("[aria-label=Players]" if phone else "#lgfilter")
        assert "which we don't project" in page.text_content("#lgnotes")   # closed under "Scoring"
        if phone:
            page.select_option("[aria-label=Players]", "mine")
        else:
            page.click('#lgfilter [data-k="mine"]')
        assert "on" in page.get_attribute('#lgfilter [data-k="mine"]', "class")
        assert errors == []
        page.close()


def test_a_finished_game_moves_the_chart_and_who_moved_it(browser, env):  # noqa: F811
    """Owner, 2026-12-26: once a game is over the player's real points count in the chart, as in the matchup's total."""
    pc, _, site, _ = env
    assert pc.post("/api/leagues/connect", json=BODY).status_code == 200
    con = db.connect(db.DB_PATH)
    con.execute("UPDATE games SET status='final' WHERE home_team='PHI'")
    con.execute("UPDATE projection_runs SET created_at=?", ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),))
    con.commit()
    site.raw = fake_espn.answer(mine=[fake_espn.played(e, 40.5) if e["playerId"] == 8 else e for e in fake_espn.MINE])
    assert pc.post("/api/leagues/777/sync").json()["last_error"] is None

    def answer(route):
        url = route.request.url.replace("http://localhost:8000", "")
        r = pc.request(route.request.method, url, content=route.request.post_data)
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "")})

    def moved(name):
        return page.locator("#moved div", has_text=name).locator("strong").inner_text()
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", answer)
    page.goto("http://localhost:8000/team.html")
    page.wait_for_selector("#moved div")
    week = pc.get(f"/api/leagues/777/week?season={SEASON}&week={WEEK}").json()
    te = next(p for p in week["lineup"]["players"] if p["key"] == 8)
    assert te["final"] == 40.5 and moved("Phi TEone") == f"+{40.5 - te['points']:.1f}" and moved("Kc QBone") == "0.0"
    assert page.inner_text("#head").startswith(f"Your team is up {40.5 - te['points']:.1f}")
    assert "Now: Phi TEone" in page.inner_text("#chart")
    # the next update comes after that sync: the same step, now at the update
    run_projections(con, SEASON, WEEK)
    con.close()
    page.reload()
    page.wait_for_selector("#moved div")
    assert "Now" not in page.inner_text("#chart") and "Phi TEone" in page.inner_text(".tmj")
    page.evaluate("document.querySelector('.tmplot').dispatchEvent(new PointerEvent('pointermove', {clientX: 5000}))")
    week = pc.get(f"/api/leagues/777/week?season={SEASON}&week={WEEK}").json()
    assert page.inner_text(".tmtip").endswith(f": {week['matchup']['mine']['total']:.1f}")
    assert errors == []
