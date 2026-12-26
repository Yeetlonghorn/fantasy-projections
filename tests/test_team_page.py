"""web/team.js in a real browser, with the site answering through FastAPI's test client."""
from __future__ import annotations

from datetime import datetime, timezone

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
    site.raw = fake_espn.answer(mine=[e for e in fake_espn.MINE if e["playerId"] != 9], others=fake_espn.OTHERS + [third])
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
    assert "to your first lock" in text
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
        assert not page.is_visible("#lgfilter") and page.locator("#tbody, #pills, #q, #lgnotes").count() == 0
        page.click('#range [data-k="week"]')
        assert page.get_attribute('#range [data-k="week"]', "aria-pressed") == "true"
        page.goto("http://localhost:8000/")
        phone = size["width"] == 390                  # there the filter is a menu in the row of buttons (rankings_top.js)
        page.wait_for_selector("[aria-label=Players]" if phone else "#lgfilter")
        assert "which we don't project" in page.text_content("#lgnotes")   # closed under "Scoring"
        if phone:
            page.click("[aria-label=Players]")
            page.click('.rkm [data-k="mine"]')
        else:
            page.click('#lgfilter [data-k="mine"]')
        assert "on" in page.get_attribute('#lgfilter [data-k="mine"]', "class")
        assert errors == []
        page.close()
