"""Signing in to ESPN from the Owner's phone (ADR 0041).

ESPN has no sign-in for other sites, so the PC opens ESPN's own sign-in page in a browser without a window, and the
phone shows pictures of it and sends the Owner's taps and typing. Once ESPN has set its two cookies, `finish` gets
them and the browser closes. The Owner signs in, never the site: nothing is filled in, kept or logged here, and a check
that asks for a human is left to the Owner. The browser starts empty and leaves nothing behind.
"""
from __future__ import annotations

import base64
import queue
import secrets
import threading
import time
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit

from fp.league import espn

LOGIN_URL = "https://www.espn.com/login"
LEAGUE_URL = "https://fantasy.espn.com/football/league?leagueId={league_id}"
COOKIE_URL = "https://fantasy.espn.com/"
FORM_HOSTS = ("www.espn.com", "fantasy.espn.com", "cdn.registerdisney.go.com")
WIDTH, HEIGHT = 390, 740
MINUTES = 10
KEYS = ("Enter", "Tab", "Backspace")
OVER = ("done", "failed")
NO_BROWSER = "The PC could not open ESPN's sign-in page (it needs Playwright and Chrome or Edge, and a connection)."

_FOCUS = """() => { const e = document.activeElement;
  return document.hasFocus() && e && e.tagName === "INPUT" ? (e.type === "password" ? "password" : "text") : ""; }"""


class Session:
    """One sign-in. The browser lives in its own thread; the other methods may be called from any thread."""

    def __init__(self, league_id: str, finish: Callable[[espn.SignIn], None]):
        self.token = secrets.token_urlsafe(24)
        self.league_id, self._finish = league_id, finish
        self.state, self.message = "starting", ""        # starting, open, connecting, done, failed
        self._events: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=100)
        self._stop = threading.Event()
        self._picture, self._n, self._typing = b"", 0, ""
        self._seen = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="espn-sign-in", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stop.set()

    def view(self, n: int) -> Dict[str, Any]:
        """What the phone shows. picture is None when picture number n is still the newest."""
        self._seen = time.monotonic()
        new = self.state == "open" and self._n != n
        return {"state": self.state, "message": self.message, "league_id": self.league_id, "n": self._n,
                "typing": self._typing, "width": WIDTH, "height": HEIGHT,
                "picture": base64.b64encode(self._picture).decode() if new else None}

    def send(self, event: Dict[str, Any]) -> None:
        """{kind: tap, x, y} | {kind: text, text} (replaces the field's text) | {kind: key, key} | {kind: scroll, dy}.
        Raises ValueError, without the text in it."""
        kind = event.get("kind")
        number = (int, float)
        ok = (kind == "tap" and all(isinstance(event.get(k), number) for k in "xy")
              and 0 <= event["x"] <= WIDTH and 0 <= event["y"] <= HEIGHT
              or kind == "text" and isinstance(event.get("text"), str) and len(event["text"]) <= 500
              or kind == "key" and event.get("key") in KEYS
              or kind == "scroll" and isinstance(event.get("dy"), number) and abs(event["dy"]) <= 2000)
        if not ok:
            raise ValueError("unknown input")
        try:
            self._events.put_nowait(event)
        except queue.Full:
            raise ValueError("too much input at once") from None

    # ---- the browser's thread
    def _end(self, state: str, message: str = "") -> None:
        self._picture, self._typing = b"", ""
        self.message, self.state = message, state

    def _run(self) -> None:
        try:
            got = self._browse()
        except Exception as e:  # noqa: BLE001 - its text could hold what was typed: only the kind is told
            self._end("failed", NO_BROWSER if self.state == "starting" else
                      f"The browser on the PC stopped ({type(e).__name__}). Start again.")
            return
        if got is None:
            self._end("failed", "Closed." if self._stop.is_set() else
                      f"The sign-in was not finished within {MINUTES} minutes. Start again.")
            return
        self._end("connecting")
        try:
            self._finish(got)
        except espn.LeagueError as e:
            self._end("failed", str(e))
        except Exception as e:  # noqa: BLE001
            self._end("failed", f"ESPN accepted the sign-in, but the league could not be stored ({type(e).__name__}).")
        else:
            self._end("done")

    def _browse(self) -> Optional[espn.SignIn]:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = _launch(p)
            try:
                context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT},
                                              is_mobile=True, has_touch=True, accept_downloads=False)
                page = context.new_page()
                page.goto(LOGIN_URL, timeout=60000, wait_until="domcontentloaded")
                return self._watch(context, page)
            finally:
                browser.close()

    def _watch(self, context: Any, page: Any) -> Optional[espn.SignIn]:
        end, before, left_at, sent_on = time.monotonic() + MINUTES * 60, None, None, False
        while not self._stop.is_set() and time.monotonic() < end:
            acted = self._act(page)
            for extra in context.pages[1:]:              # the phone can show one page
                extra.close()
            got = _cookies(context)
            if got and got == before:                    # seen twice: ESPN has finished setting both
                return got
            before = got
            # ESPN leaves its sign-in page when it accepts one; the league page then sets what is still missing
            if "/login" in page.url:
                left_at = None
            elif left_at is None:
                left_at = time.monotonic()
            elif not got and not sent_on and time.monotonic() - left_at > 6:
                sent_on = True
                page.goto(LEAGUE_URL.format(league_id=self.league_id), timeout=60000, wait_until="domcontentloaded")
            if acted or time.monotonic() - self._seen < 5:      # no pictures while the phone is not looking
                self._look(page)
            page.wait_for_timeout(300)
        return None

    def _act(self, page: Any) -> bool:
        acted = False
        while True:
            try:
                e = self._events.get_nowait()
            except queue.Empty:
                return acted
            acted = True
            if e["kind"] == "tap":
                page.touchscreen.tap(e["x"], e["y"])
            elif e["kind"] == "text":
                page.keyboard.press("ControlOrMeta+A")
                page.keyboard.press("Backspace")
                page.keyboard.type(e["text"])
            elif e["kind"] == "key":
                page.keyboard.press(e["key"])
            else:
                page.mouse.wheel(0, e["dy"])
            page.wait_for_timeout(100)

    def _look(self, page: Any) -> None:
        typing = ""
        for f in page.frames:
            if urlsplit(f.url).hostname in FORM_HOSTS:
                try:
                    typing = f.evaluate(_FOCUS) or typing
                except Exception:  # noqa: BLE001 - the frame went away while loading
                    pass
        try:
            picture = page.screenshot(type="jpeg", quality=60, timeout=10000)
        except Exception:  # noqa: BLE001 - in the middle of loading: the next round has one
            return
        self._typing = typing
        if picture != self._picture:
            self._picture, self._n = picture, self._n + 1
        self.state = "open"


def _launch(p: Any) -> Any:
    """The PC's own Chrome or Edge, else Playwright's Chromium."""
    for channel in ("chrome", "msedge", None):
        try:
            return p.chromium.launch(channel=channel, headless=True)
        except Exception:  # noqa: BLE001 - not installed
            if channel is None:
                raise


def _cookies(context: Any) -> Optional[espn.SignIn]:
    c = {k["name"].lower(): k["value"] for k in context.cookies(COOKIE_URL)}
    try:
        return espn.clean_sign_in(c.get("espn_s2", ""), c.get("swid", ""))
    except espn.LeagueError:                             # SWID alone: ESPN gives every visitor one
        return None


# --------------------------------------------------------------------------- one at a time
_current: Optional[Session] = None
_lock = threading.Lock()


def begin(league_id: str, finish: Callable[[espn.SignIn], None]) -> Session:
    """A new sign-in; one that was still open is closed."""
    global _current
    with _lock:
        if _current:
            _current.close()
        _current = Session(league_id, finish)
        _current.start()
        return _current


def find(token: str) -> Optional[Session]:
    s = _current
    return s if s and secrets.compare_digest(s.token.encode(), token.encode()) else None
