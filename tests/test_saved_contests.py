"""Saved contests: entered once in the optimizer's Settings, then chosen before Optimize (NFL and NBA)."""
from __future__ import annotations

import json

import pytest

from tests.test_api import client as nfl  # noqa: F401  (seeded NFL site)
from tests.test_team_page import browser  # noqa: F401  (Chromium, skipped when missing)

URL = "/api/saved_contests"
DU = {"sport": "nfl", "name": "", "type": "double_up", "entries": 124, "paid": 54, "fee": 1, "prize": 2, "multi": False}


@pytest.fixture()
def site(nfl):  # noqa: F811
    def wipe():
        for sport in ("nfl", "nba"):
            for c in nfl.get(URL, params={"sport": sport}).json():
                nfl.delete(f"{URL}/{c['id']}")
    wipe()
    yield nfl
    wipe()


def _list(c, sport="nfl"):
    return c.get(URL, params={"sport": sport}).json()


def test_add_change_delete(site):
    got = site.post(URL, json=DU).json()
    assert {k: got[k] for k in DU} == DU
    assert _list(site) == [got] and _list(site, "nba") == []
    new = site.post(URL, json={**got, "name": " Sunday ", "entries": 200, "multi": True}).json()
    assert (new["id"], new["name"], new["entries"], new["multi"]) == (got["id"], "Sunday", 200, True)
    assert _list(site) == [new]
    assert site.post(URL, json={**new, "sport": "nba"}).status_code == 422     # the other sport's contest is not changed
    assert site.delete(f"{URL}/{got['id']}").json() == {"deleted": True}
    assert site.delete(f"{URL}/{got['id']}").json() == {"deleted": False}
    assert site.post(URL, json=new).status_code == 422 and _list(site) == []


@pytest.mark.parametrize("bad", [{"entries": 1}, {"paid": 0}, {"paid": 124}, {"fee": 0}, {"prize": 0}, {"type": "gpp"}])
def test_impossible_contests_are_refused(site, bad):
    assert site.post(URL, json={**DU, **bad}).status_code == 422
    assert _list(site) == []


@pytest.mark.parametrize("size", [{"width": 1280, "height": 900}, {"width": 390, "height": 844}])
def test_the_contest_is_set_before_optimizing_for_ev(browser, site, size):  # noqa: F811
    sent, errors = [], []

    def answer(route):
        url = route.request.url.replace("http://localhost:8000", "")
        if url == "/api/optimize":
            sent.append(json.loads(route.request.post_data))
            return route.fulfill(status=422, json={"detail": "stopped by the test"})
        r = site.request(route.request.method, url, content=route.request.post_data,
                         headers={"content-type": "application/json"})
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "")})

    page = browser.new_page(viewport=size)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", answer)
    page.goto("http://localhost:8000/optimizer.html")
    page.wait_for_selector("#contest [data-a=add]")
    page.wait_for_selector("#tbody tr")
    assert not page.is_visible(".ctform") and not page.is_visible("#cash")     # nothing to fill in until asked

    page.select_option("#goal", "ev")
    page.click("#go")                                                        # EV without a contest: opens the form
    assert "Save a contest first" in page.inner_text("#err") and sent == []
    page.fill("[data-f=entries]", "124")
    page.fill("[data-f=fee]", "1")
    assert page.input_value("[data-f=paid]") == "54" and page.input_value("[data-f=prize]") == "2"
    page.click("#go")
    assert "Save or cancel" in page.inner_text("#err") and sent == []
    page.click(".ctsave")
    page.wait_for_selector("[data-pick]")
    assert not page.is_visible(".ctform") and "124 entries, 54 paid, $1 to win $2" in page.inner_text("#contest")
    page.click("#go")
    page.wait_for_function("document.getElementById('err').innerText.includes('stopped by the test')")
    assert sent[0]["contest"] == {"entries": 124, "paid": 54, "fee": 1, "prize": 2, "multi": False}

    page.reload()                                                            # saved: there on the next visit
    page.wait_for_selector("[data-pick]")
    assert "124 entries" in page.inner_text("#contest")
    page.click("[data-a=edit]")
    page.fill("[data-f=paid]", "60")
    assert page.input_value("[data-f=type]") == "custom"
    page.select_option("[data-f=multi]", "1")
    page.click(".ctsave")
    page.wait_for_function("document.getElementById('contest').innerText.includes('60 paid')")
    assert _list(site)[0]["paid"] == 60 and _list(site)[0]["multi"] is True
    page.click("[data-a=edit]")
    page.click("[data-a=del]")
    page.click("[data-a=del]")
    page.wait_for_function("document.getElementById('contest').innerText.includes('No contest saved')")
    assert _list(site) == [] and errors == []
    page.close()
