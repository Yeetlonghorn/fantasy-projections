"""ADR 0018: implied-minutes stat weights fitted on box scores (fp.model.nba_minutes_weights)."""
from __future__ import annotations

import numpy as np
import pytest

from fp import nba_db
from fp.model import nba_minutes_weights as mw

S = len(nba_db.STATS)


def _data(n=4000, seed=0):
    """Synthetic rows: our rate misses by 5% for points, 30% for blocks (others 15%), independent; no window
    noise. Inverse-variance weights should trust points far more than blocks."""
    rng = np.random.default_rng(seed)
    sd = np.full(S, 0.15)
    sd[nba_db.STATS.index("pts")] = 0.05
    sd[nba_db.STATS.index("blk")] = 0.30
    rho = 1.0 + rng.normal(0.0, 1.0, (n, S)) * sd
    return {"M": np.full(n, 30.0), "R": np.ones((n, S)), "C": np.ones((n, S)), "RHO": rho,
            "N": np.zeros((n, S, S)), "season": np.repeat([2025, 2026], n // 2), "pid": np.arange(n) % 50}


def test_fit_trusts_the_stats_whose_rates_hold_up():
    w = mw.fit(_data())
    pts, blk = w[nba_db.STATS.index("pts")], w[nba_db.STATS.index("blk")]
    assert pts == pytest.approx(1.0) and blk < 0.1      # inverse variance: (0.05 / 0.30)^2 = 0.03


def test_noise_correction_takes_out_window_counting_noise():
    """Blocks' window noise added to rho and declared in N: the fit should not punish blocks for it."""
    d = _data()
    j = nba_db.STATS.index("blk")
    rng = np.random.default_rng(1)
    d["RHO"][:, j] += rng.normal(0.0, 0.5, len(d["M"]))
    d["N"][:, j, j] = 0.25
    clean = mw.fit(_data())[j]
    assert mw.fit(d)[j] == pytest.approx(clean, abs=0.03)


def test_row_loss_is_squared_minutes_error_without_noise():
    d = _data(n=2)
    w = np.ones(S)
    want = (30.0 * (d["RHO"].mean(axis=1) - 1.0)) ** 2
    assert mw.row_loss(d, w) == pytest.approx(want)


def test_tune_on_box_scores_stores_a_row(tmp_path):
    con = nba_db.connect(tmp_path / "nba.db")
    con.execute("INSERT INTO players (player_id, full_name, search_name, position, team) VALUES "
                "('A','A','a','PG','NYK')")
    rng = np.random.default_rng(2)
    for i in range(30):
        day = "2026-11-%02d" % (i + 1) if i < 30 else None
        gid = "g%d" % i
        con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, season, season_type, status) "
                    "VALUES (?,?,?,?,?,?,?)", (gid, day, "NYK", "BOS", 2027, 2, "final"))
        st = rng.poisson([20, 5, 6, 2, 1, 1, 2])
        con.execute("INSERT INTO box_scores (game_id, espn_player_id, player_id, name, team, starter, played, "
                    "minutes, pts, reb, ast, fg3m, stl, blk, tov, fgm, ftm) VALUES (?,?,?,?,?,1,1,30,?,?,?,?,?,?,?,?,?)",
                    (gid, "1", "A", "A", "NYK") + tuple(int(x) for x in st) + (int(st[0] // 2), 0))
    con.commit()
    out = mw.tune(con)
    r = mw.latest(con)
    assert r["tuned_at"] == out["tuned_at"] and r["results"]["rows"] > 0
    assert set(r["results"]["fitted"]) == set(nba_db.STATS)
    con.close()
