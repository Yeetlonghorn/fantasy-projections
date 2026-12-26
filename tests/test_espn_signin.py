"""Signing in to ESPN from the phone: who may, and a real browser going through a made-up sign-in page."""
from __future__ import annotations

import http.server
import json
import threading
import time

import pytest

from fp.league import espn, signin
from tests import fake_espn
from tests.test_api_league import env  # noqa: F401 - the same site, PC and phone

TAIL = {"Tailscale-User-Login": "a@b.c", "X-Forwarded-For": "100.64.0.9", "Host": "pc.tail1234.ts.net"}
URL = "/api/leagues/signin"


class FakeSession(signin.Session):
    def start(self):
        self.state = "open"


@pytest.fixture()
def fake(monkeypatch):
    monkeypatch.setattr(signin, "Session", FakeSession)
    monkeypatch.setattr(signin, "_current", None)


def test_only_the_pc_and_tailscale_devices_may_sign_in(env, fake):  # noqa: F811
    pc, phone, _, _ = env
    ok = {"league": "777"}
    assert phone.post(URL, json=ok).status_code == 403                       # the home network
    assert phone.post(URL, json=ok, headers=TAIL).status_code == 403         # and it can't pretend
    for bad in ({"Tailscale-User-Login": ""}, {"Host": "evil.example"}, {"Origin": "https://evil.example"}):
        assert pc.post(URL, json=ok, headers={**TAIL, **bad}).status_code == 403
    assert signin._current is None
    assert pc.post(URL, json=ok, headers={**TAIL, "Origin": "https://pc.tail1234.ts.net"}).status_code == 200
    assert pc.post(URL, json=ok).status_code == 200
    got = pc.get("/api/leagues", headers=TAIL).json()
    assert got["can_sign_in"] is True and got["can_connect"] is False
    assert phone.get("/api/leagues").json()["can_sign_in"] is False
    assert pc.post("/api/leagues/connect", json=ok, headers=TAIL).status_code == 403     # cookies: still the PC only


@pytest.mark.parametrize("address", ["100.64.0.9", "fd7a:115c:a1e0::9"])
def test_a_tailscale_device_may_sign_in_behind_the_real_servers_proxy_handling(env, fake, address):  # noqa: F811
    """uvicorn replaces the proxy's address (127.0.0.1) with the visitor's before our check sees it."""
    from fastapi.testclient import TestClient
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    from fp.api.app import app
    served = ProxyHeadersMiddleware(app)
    proxy = TestClient(served, client=("127.0.0.1", 5000))
    home = TestClient(served, client=("192.168.1.77", 5000))
    h = {**TAIL, "X-Forwarded-For": address, "X-Forwarded-Proto": "https", "Origin": "https://pc.tail1234.ts.net"}
    assert home.post(URL, json={"league": "777"}, headers=h).status_code == 403          # it can't pretend
    for bad in ({"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "192.168.1.77"}, {"Tailscale-User-Login": ""}):
        assert proxy.post(URL, json={"league": "777"}, headers={**h, **bad}).status_code == 403
    assert signin._current is None
    assert proxy.post(URL, json={"league": "777"}, headers=h).status_code == 200
    got = proxy.get("/api/leagues", headers=h).json()
    assert got["can_sign_in"] is True and got["can_connect"] is False
    assert proxy.post("/api/leagues/connect", json={"league": "777"}, headers=h).status_code == 403
    if address.startswith("100."):
        assert proxy.get("/api/snapshot", headers=h).status_code == 403                  # still the home network only


def test_the_token_is_needed_and_a_new_sign_in_ends_the_old_one(env, fake):  # noqa: F811
    pc, _, _, _ = env
    one = {"X-Sign-In": pc.post(URL, json={"league": "777"}).json()["token"]}
    assert pc.get(URL).status_code == 404 and pc.get(URL, headers=one).json()["state"] == "open"
    assert pc.get(URL, headers=one).headers["cache-control"] == "no-store"
    old = signin._current
    two = {"X-Sign-In": pc.post(URL, json={"league": "777"}).json()["token"]}
    assert old._stop.is_set() and pc.get(URL, headers=one).status_code == 404
    assert pc.delete(URL, headers=two).status_code == 200 and signin._current._stop.is_set()


def test_bad_input_is_refused_without_repeating_it(env, fake):  # noqa: F811
    pc, _, _, _ = env
    assert pc.post(URL, json={"league": "my league"}).status_code == 400
    assert pc.post(URL, json=["777"]).status_code == 400
    h = {"X-Sign-In": pc.post(URL, json={"league": "777"}).json()["token"]}
    for body in ({"kind": "text", "text": "hunter2" * 100}, {"kind": "tap", "x": -1, "y": 2},
                 {"kind": "tap", "x": "1", "y": 2}, {"kind": "key", "key": "F12"}, {"kind": "goto", "url": "hunter2"},
                 {"kind": "scroll", "dy": 1e9}, {}):
        r = pc.post(URL + "/input", json=body, headers=h)
        assert r.status_code == 400 and "hunter2" not in r.text
    r = pc.post(URL + "/input", content='{"kind": "text", "text": "hunter2"', headers=h)
    assert r.status_code == 400 and "hunter2" not in r.text


# ---- a real browser on a made-up sign-in page
PASSWORD = "correct-horse-9"
PAGE = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><body style="margin:0">
<form method=post action=/login><input name=u style="position:absolute;left:20px;top:20px;width:300px;height:40px">
<input name=p type=password style="position:absolute;left:20px;top:80px;width:300px;height:40px">
<button style="position:absolute;left:20px;top:140px;width:300px;height:40px">Log In</button></form>"""


@pytest.fixture()
def login_site(monkeypatch):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            signin._launch(p).close()
    except Exception:  # noqa: BLE001
        pytest.skip("no Playwright with a browser")
    posts = []

    class H(http.server.BaseHTTPRequestHandler):
        def _page(self, *cookies):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            for c in cookies:
                self.send_header("Set-Cookie", c)
            self.end_headers()
            self.wfile.write(PAGE.encode())

        def do_GET(self):
            self._page(*([] if self.headers.get("Cookie") else ["SWID=visitor"]))

        def do_POST(self):
            posts.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
            good = f"p={PASSWORD}" in posts[-1]
            self._page(*([f"espn_s2={fake_espn.S2}; HttpOnly", f"SWID={fake_espn.SWID}"] if good else []))

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    root = f"http://127.0.0.1:{srv.server_port}/"
    monkeypatch.setattr(signin, "LOGIN_URL", root + "login")
    monkeypatch.setattr(signin, "COOKIE_URL", root)
    monkeypatch.setattr(signin, "FORM_HOSTS", ("127.0.0.1",))
    monkeypatch.setattr(signin, "_current", None)
    yield posts
    if signin._current:
        signin._current.close()
        signin._current._thread.join(20)
    srv.shutdown()


def test_signing_in_from_the_phone_connects_the_league(env, login_site, capfd):  # noqa: F811
    pc, _, _, tmp = env
    h = {**TAIL, "X-Sign-In": pc.post(URL, json={"league": "777"}, headers=TAIL).json()["token"]}
    seen = []

    def wait(ok):
        end = time.monotonic() + 40
        while time.monotonic() < end:
            r = pc.get(URL, headers=h)
            seen.append(r.text)
            if ok(r.json()):
                return r.json()
            time.sleep(0.1)
        raise AssertionError(r.json()["state"])

    def send(**event):
        assert pc.post(URL + "/input", json=event, headers=h).status_code == 200
    assert wait(lambda v: v["picture"])["n"] >= 1
    send(kind="tap", x=100, y=40)
    wait(lambda v: v["typing"] == "text")
    send(kind="text", text="typo")
    send(kind="text", text="someone")                    # replaces what was there
    send(kind="tap", x=100, y=100)
    wait(lambda v: v["typing"] == "password")
    send(kind="text", text="wrong")
    send(kind="tap", x=100, y=160)
    end = time.monotonic() + 20
    while not login_site and time.monotonic() < end:
        time.sleep(0.1)
    assert login_site == ["u=someone&p=wrong"] and not espn.sign_in_path().exists()
    wait(lambda v: v["typing"] == "")                    # the page came back empty
    send(kind="tap", x=100, y=100)
    wait(lambda v: v["typing"] == "password")
    send(kind="text", text=PASSWORD)
    send(kind="key", key="Enter")
    assert wait(lambda v: v["state"] in signin.OVER)["state"] == "done"
    assert pc.get("/api/leagues").json()["leagues"][0]["league_id"] == "777"
    assert json.loads(espn.sign_in_path().read_text())["espn_s2"] == fake_espn.S2
    out = capfd.readouterr()
    files = b"".join(p.read_bytes() for p in tmp.rglob("*") if p.is_file())
    assert PASSWORD.encode() not in files
    for secret in (PASSWORD, fake_espn.S2, fake_espn.SWID):
        assert secret not in out.out + out.err + "".join(seen)


def test_a_league_that_cannot_be_read_is_said_and_nothing_is_saved(env, login_site):  # noqa: F811
    pc, _, site, _ = env
    site.down = espn.requests.ConnectionError("x")
    h = {"X-Sign-In": pc.post(URL, json={"league": "777"}).json()["token"]}
    s = signin._current
    end = time.monotonic() + 40
    while pc.get(URL, headers=h).json()["state"] != "open" and time.monotonic() < end:
        time.sleep(0.1)
    for e in ({"kind": "tap", "x": 100, "y": 100}, {"kind": "text", "text": PASSWORD}, {"kind": "key", "key": "Enter"}):
        s.send(e)
    s._thread.join(40)
    v = s.view(0)
    assert v["state"] == "failed" and "could not be reached" in v["message"] and v["picture"] is None
    assert not espn.sign_in_path().exists()
