"""Downloading from different sites at the same time, never twice at once from one site.

ONE_REQUEST holds one lock per site. Every request to one of these sites is made inside its lock, so the steps of a
refresh, and an NFL and an NBA refresh running together, still send that site one request at a time. (nflverse has no
lock: only the NFL refresh uses it, one file after another.)

Download runs one download on another thread. It never touches a database: the refresh stores what came back on its
own thread, one source after another.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

ONE_REQUEST = {site: threading.Lock() for site in ("draftkings", "espn", "rotowire", "sleeper")}


class Download:
    """fn(*args), run by in_background(). seconds = how long it took; at = when it finished (UTC)."""

    def __init__(self, fn: Callable, *args):
        self._fn, self._args = fn, args
        self._done = threading.Event()
        self._result: Any = None
        self._error: Optional[BaseException] = None
        self.seconds = 0.0
        self.at: Optional[datetime] = None

    def run(self) -> None:
        t = time.time()
        try:
            self._result = self._fn(*self._args)
        except BaseException as e:  # raised again by get(), in the step that needs the data
            self._error = e
        finally:
            self.seconds, self.at = time.time() - t, datetime.now(timezone.utc)
            self._done.set()

    def wait(self) -> None:
        self._done.wait()

    def get(self):
        """The result once it is in; raises what the download raised."""
        self.wait()
        if self._error is not None:
            raise self._error
        return self._result


def in_background(*downloads: Download) -> threading.Thread:
    """Run one site's downloads one after another on a new thread. A failed one does not stop the next."""
    def work():
        for d in downloads:
            d.run()
    th = threading.Thread(target=work, daemon=True)
    th.start()
    return th
