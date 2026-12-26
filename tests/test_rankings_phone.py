"""web/rankings_top.js in a real browser: the phone layout of Rankings, and the wide page getting its controls back."""
from __future__ import annotations

import pytest

from tests.test_api_league import BODY, env  # noqa: F401 - fixture
from tests.test_team_page import browser  # noqa: F401 - fixture

PROJ_FITS = """() => { const th = document.querySelector('#thead th[data-k=proj]').getBoundingClientRect();
  return th.right <= document.querySelector('.tw').getBoundingClientRect().right }"""


@pytest.fixture()
def rankings(browser, env):  # noqa: F811
    pc = env[0]
    assert pc.post("/api/leagues/connect", json=BODY).status_code == 200

    def answer(route):
        url = route.request.url.replace("http://localhost:8000", "")
        r = pc.request(route.request.method, url, content=route.request.post_data)
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "")})

    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", answer)
    page.goto("http://localhost:8000/")
    page.wait_for_selector("#tbody tr")
    page.wait_for_selector("[aria-label=Players]")
    yield page
    assert errors == []


def test_phone_buttons_drive_the_rankings(rankings):
    page = rankings
    count = page.locator("#tbody tr").count
    everyone = count()
    assert not page.is_visible("#lgfilter")   # its menu is in the row of buttons
    assert page.is_visible("header nav") and page.is_visible("header .sport")   # the site header stays on top
    assert not page.is_visible('#pills [data-k="IDP"]') and page.evaluate(PROJ_FITS)
    assert page.evaluate("document.documentElement.scrollWidth") == 390

    label = lambda: page.inner_text("[data-c=players] b")   # noqa: E731
    page.click("[aria-label=Players]")
    page.click('.rkm [data-k="mine"]')
    mine = count()
    assert 0 < mine < everyone and label() == "My players"
    page.click('.rkm [data-k="available"]')   # the menu is still open
    assert mine < count() <= everyone and label() == "2 groups"
    assert page.evaluate("document.documentElement.scrollWidth") == 390
    page.keyboard.press("Escape")
    assert not page.is_visible(".rkm")
    page.click("[aria-label=Players]")
    page.click('.rkm [data-k=""]')
    assert count() == everyone and label() == "All players"
    page.click("header h1")
    assert not page.is_visible(".rkm")

    page.click("[aria-label=Search]")
    page.fill("#q", "no such player")
    assert count() == 0
    page.click('[aria-label="Close search"]')
    assert count() == everyone and not page.is_visible("#q")

    page.select_option("[aria-label=Scoring]", "std")
    page.wait_for_function("document.querySelector('#tabs .on').dataset.k === 'std'")
    assert page.inner_text("[data-c=scoring] b") == "Standard"
    table, refresh = page.locator(".tw").bounding_box(), page.locator("#refresh").bounding_box()
    assert refresh["y"] > table["y"] + table["height"]


def test_several_player_groups_at_once(rankings):
    page = rankings
    page.set_viewport_size({"width": 1360, "height": 900})
    page.wait_for_selector("#lgfilter")
    page.click('#pills [data-k="ALL"]')
    count = page.locator("#tbody tr").count
    kinds = ["mine", "available", "taken"]
    pick = lambda k: page.click(f'#lgfilter [data-k="{k}"]')   # noqa: E731
    on = lambda: page.eval_on_selector_all("#lgfilter .on", "bs => bs.map(b => b.dataset.k)")   # noqa: E731
    everyone, each = count(), {}
    for k in kinds:
        pick(k)
        each[k] = count()
        assert on() == [k] and page.locator(f"#tbody tr.lg-{k}").count() == each[k]
        pick(k)                                    # a second click takes it off again
        assert on() == [""] and count() == everyone
    assert min(each.values()) > 0 and sum(each.values()) == everyone
    pick("mine")
    pick("available")
    assert on() == ["mine", "available"] and count() == each["mine"] + each["available"]
    pick("taken")                                  # all three is everyone
    assert on() == [""] and count() == everyone
    pick("mine")
    pick("taken")
    pick("")
    assert on() == [""] and count() == everyone


def test_players_missing_from_the_numbers_are_named_under_the_table_on_a_phone(rankings):
    page = rankings
    table, missing = page.locator(".tw").bounding_box(), page.locator("#lgmiss").bounding_box()
    assert "Nobody Known" in page.inner_text("#lgmiss") and missing["y"] >= table["y"] + table["height"]
    page.set_viewport_size({"width": 1360, "height": 900})
    page.wait_for_function("!document.querySelector('.rkt')")
    assert page.locator("#lgmiss").bounding_box()["y"] < page.locator(".tw").bounding_box()["y"]


def test_a_wide_window_gets_every_control_back(rankings):
    page = rankings
    page.select_option("[aria-label=Scoring]", "std")
    page.set_viewport_size({"width": 1360, "height": 900})
    page.wait_for_function("!document.querySelector('.rkt')")
    for sel in ("header #week", "header #games", "header .refresh", "#rkbar #pills", "#rkbar #q", "#rkbar #info", "main #lgbar"):
        assert page.is_visible(sel), sel
    assert page.is_visible('#pills [data-k="IDP"]') and page.is_visible("#lgfilter") and page.inner_text("#thead th").startswith("Rank")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_selector(".rkt #pills")
