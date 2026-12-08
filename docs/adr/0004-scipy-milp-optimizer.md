# Optimizer uses SciPy milp (HiGHS), not PuLP

PuLP had no working solver in our environments; SciPy's milp ships HiGHS inside the wheel, so pip install is enough on Windows, Mac and Linux.
