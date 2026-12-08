# Code must run on Python 3.9

The Owner's Mac runs system Python 3.9, and an f-string syntax error once broke start-up there. Every module uses from __future__ import annotations, pydantic models use Optional/List (evaluated at runtime), and tests run on 3.9 as well as current Python.
