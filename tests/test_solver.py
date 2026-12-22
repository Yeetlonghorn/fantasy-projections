from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

from fp import solver

ROOT = Path(__file__).resolve().parent.parent


def in_thread(fn):
    out = []

    def work():
        try:
            out.append(fn())
        except Exception as e:
            out.append(e)
    t = threading.Thread(target=work)
    t.start()
    t.join(60)
    return out[0]


def test_every_other_thread_solves_in_the_one_that_never_ends(monkeypatch):
    seen = []
    monkeypatch.setattr(solver.optimize, "milp", lambda c: seen.append(threading.current_thread().name) or c)
    assert [in_thread(lambda: solver.milp(i)) for i in range(3)] == [0, 1, 2]
    assert seen == ["solver"] * 3
    assert solver.milp(9) == 9 and seen[-1] == threading.main_thread().name


def test_an_error_reaches_the_caller_and_the_next_solve_still_works():
    assert isinstance(in_thread(lambda: solver.linprog([1.0], method="nonsense")), ValueError)
    assert in_thread(lambda: solver.linprog([1.0], bounds=[(2, 5)])).x == pytest.approx([2.0])


def test_nothing_uses_scipys_solvers_directly():
    direct = [p.name for p in (ROOT / "fp").rglob("*.py") if p.name != "solver.py"
              for line in p.read_text(encoding="utf-8").splitlines()
              if "import" in line and "scipy.optimize" in line and ("milp" in line or "linprog" in line)]
    assert direct == []


def test_solving_in_threads_that_end_does_not_freeze_the_process():
    """The real thing, in a process of its own: froze within a few threads before fp.solver existed (Windows)."""
    code = ("import threading, numpy as np\n"
            "from scipy.optimize import LinearConstraint, Bounds\n"
            "from fp.solver import milp\n"
            "c = -np.random.default_rng(0).random(30)\n"
            "def solve():\n"
            "    r = milp(c, constraints=LinearConstraint(np.ones((1, 30)), 8, 8), integrality=np.ones(30), bounds=Bounds(0, 1))\n"
            "    assert r.status == 0\n"
            "for _ in range(25):\n"
            "    t = threading.Thread(target=solve); t.start(); t.join()\n"
            "print('finished')\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=120, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    assert r.returncode == 0 and "finished" in r.stdout, r.stdout
