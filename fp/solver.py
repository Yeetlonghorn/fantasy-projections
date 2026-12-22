"""SciPy's optimizers milp and linprog, always run in a thread that never ends. Use these, not scipy.optimize's.

Their solver (HiGHS) can lock up the whole process on Windows when a thread that has used it ends: the ending thread
spins forever and no new thread can start. The web server ends its idle request threads, so solving in one of them could
freeze the site. Calls from the main thread run directly; all others take turns in one permanent thread."""
from __future__ import annotations

import queue
import threading
from concurrent.futures import Future
from typing import Any, Callable, Optional

from scipy import optimize

_jobs: "queue.SimpleQueue[tuple]" = queue.SimpleQueue()
_lock = threading.Lock()
_thread: Optional[threading.Thread] = None


def _work() -> None:
    while True:
        fn, args, kw, done = _jobs.get()
        try:
            done.set_result(fn(*args, **kw))
        except BaseException as e:  # handed to the caller; this thread must never end
            done.set_exception(e)


def _call(fn: Callable, *args: Any, **kw: Any) -> Any:
    global _thread
    if threading.current_thread() in (threading.main_thread(), _thread):
        return fn(*args, **kw)
    with _lock:
        if _thread is None:
            _thread = threading.Thread(target=_work, daemon=True, name="solver")
            _thread.start()
    done: Future = Future()
    _jobs.put((fn, args, kw, done))
    return done.result()


def milp(*args: Any, **kw: Any) -> Any:
    return _call(optimize.milp, *args, **kw)


def linprog(*args: Any, **kw: Any) -> Any:
    return _call(optimize.linprog, *args, **kw)
