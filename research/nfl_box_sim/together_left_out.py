"""Today's correlations (fp.model.together) fitted without each season, so they are judged on games they never saw."""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fp.model import together_fit as f  # noqa: E402

df = f.nfl_games()
z, pairs = f.normal_scores(df), f.Pairs(df)
labels, inv = pairs.keys(f.role_of("nfl", df, "role"))
product = z[pairs.a] * z[pairs.b]
out = {int(s): f.fit_table(labels, inv, product, pairs.season != s) for s in set(df["season"])}
out["all"] = f.fit_table(labels, inv, product, np.ones(len(inv), bool))
Path(__file__).with_name("together_left_out.pkl").write_bytes(pickle.dumps(out))
