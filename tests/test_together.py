"""Players of one game moving together (fp.model.together, ADR 0029)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from fp.model import together, together_fit

FITTED = {"team": {"QB|WR1": 0.5, "WR1|WR2": -0.1}, "opp": {"QB|QB": 0.3, "DST|QB": -0.4}}
NBA = {"team": {"C1|C1": -0.4, "C1|F1": 0.0}, "opp": {}}


def P(pos, team="KC", game="g1", proj=10.0):
    return {"game_id": game, "team": team, "position": pos, "proj": proj}


def draws(n, sims=20000, seed=1):
    return np.random.default_rng(seed).gamma(2.0, 6.0, (n, sims)).round(1)


def corr(a):
    ranks = np.argsort(np.argsort(a, axis=1), axis=1)
    return np.corrcoef(ranks)


def test_every_player_keeps_exactly_his_own_numbers():
    d = draws(3)
    d[2, :15000] = 0.0
    out = together.move_together("nfl", [P("QB"), P("WR"), P("TE")], d)
    assert np.array_equal(np.sort(out, axis=1), np.sort(d, axis=1))


def test_the_same_game_moves_together_and_other_games_do_not():
    pl = [P("QB", proj=20), P("WR", proj=15), P("QB", "BUF", proj=20), P("QB", "SF", "g2", 20), {"team": "KC", "position": "WR"}]
    r = corr(together.move_together("nfl", pl, draws(5), fitted=FITTED))
    spearman = lambda x: 6 / np.pi * np.arcsin(x / 2)  # noqa: E731 - of a normal pair with correlation x
    assert r[0, 1] == pytest.approx(spearman(0.5), abs=0.03)
    assert r[0, 2] == pytest.approx(spearman(0.3), abs=0.03)
    assert np.abs(r[3, :3]).max() < 0.03 and np.abs(r[4, :4]).max() < 0.03


def test_players_who_mostly_score_zero_are_not_tied_together_by_their_order():
    d = np.zeros((2, 20000))
    d[:, -2000:] = 10.0                     # both score in the same simulated games before
    out = together.move_together("nfl", [P("RB"), P("TE")], d, fitted={"team": {}, "opp": {}})
    assert ((out[0] > 0) & (out[1] > 0)).mean() == pytest.approx(0.01, abs=0.004)


def test_same_seed_same_result():
    a, b, c = [together.move_together("nfl", [P("QB"), P("WR")], draws(2), seed=s, fitted=FITTED) for s in (3, 3, 4)]
    assert np.array_equal(a, b) and not np.array_equal(a, c)


def test_nfl_roles_follow_the_projections_within_a_team():
    pl = [P("WR", proj=8), P("WR", proj=15), P("WR", proj=2), P("WR", proj=5), P("WR", proj=1), P("WR", "BUF", proj=2), P("K"), P("DST")]
    assert together.roles("nfl", pl) == [{"WR2": 1.0}, {"WR1": 1.0}, {"WR4": 1.0}, {"WR3": 1.0}, {"WR4": 1.0},
                                         {"WR1": 1.0}, {},
                                         {"DST": 1.0}]


def test_an_nba_player_at_two_positions_is_part_each():
    sh = together.roles("nba", [P("PF/C"), P("C"), P(None)])
    r = together.correlation(sh, ["BOS"] * 3, NBA)
    assert r[0, 1] == pytest.approx(-0.2) and sh[0] == {"F1": 0.5, "C1": 0.5} and sh[2] == {} and r[0, 2] == 0


def test_nba_top_three_of_each_team_are_apart():
    pl = [P("C", proj=20 + i) for i in range(5)] + [P("PG", "NYK", proj=1)]
    assert [list(s)[0] for s in together.roles("nba", pl)] == ["C2", "C2", "C1", "C1", "C1", "G1"]


def test_an_impossible_set_of_correlations_is_repaired():
    r = np.full((4, 4), -0.5)
    np.fill_diagonal(r, 1.0)
    fixed = together.nearest_valid(r)
    assert np.linalg.eigvalsh(fixed).min() > 0 and np.allclose(np.diag(fixed), 1.0) and fixed[0, 1] < -0.3


@pytest.mark.parametrize("sport,positions", [("nfl", ["QB", "RB", "RB", "RB", "WR", "WR", "WR", "WR", "TE", "TE", "DST"]),
                                             ("nba", ["PG", "SF", "C", "SG", "PF", "C"])])
def test_the_shipped_numbers_work_for_a_full_game(sport, positions):
    pl = [P(p, t, proj=20 - i) for t in ("A", "B") for i, p in enumerate(positions)]
    table = together.params()[sport]
    names = {r for sh in together.roles(sport, pl) for r in sh}
    pairs = {"|".join(sorted((a, b))) for a in names for b in names}
    assert pairs <= set(table["opp"]) and all(abs(v) < 0.6 for t in table.values() for v in t.values())
    r = together.correlation(together.roles(sport, pl), [p["team"] for p in pl], table)
    assert np.linalg.eigvalsh(r).min() > 0.05
    if sport == "nfl":
        assert table["team"]["QB|WR1"] > 0.2 and table["opp"]["DST|QB"] < -0.2 and "QB|QB" not in table["team"]


def made_up_games(rho, n=900, seed=2):
    rng, rows = np.random.default_rng(seed), []
    for g in range(n):
        q = rng.standard_normal()
        w = rho * q + np.sqrt(1 - rho ** 2) * rng.standard_normal()
        for pos, z in (("QB", q), ("WR", w)):
            rows.append((2020 + g % 3, "g%d" % g, "A", pos, "A" + pos, 15 + 5 * z, 15.0 + rng.normal(0, 0.1), rng.normal()))
    return pd.DataFrame(rows, columns=["season", "game", "team", "position", "player", "dk", "expected", "x1"])


def test_the_fit_finds_a_planted_correlation_and_uses_it():
    res = together_fit.judge("nfl", made_up_games(0.5))
    assert res["report"]["chosen"] == "one" and res["table"]["team"]["ANY|ANY"] == pytest.approx(0.5, abs=0.07)


def test_the_fit_uses_nothing_when_players_move_alone():
    res = together_fit.judge("nfl", made_up_games(0.0))
    assert res["report"]["chosen"] is None and res["table"] == {"team": {}, "opp": {}}


def test_a_backup_qb_moves_alone():
    pl = [P("QB", proj=2), P("QB", proj=20), P("WR")]
    assert together.roles("nfl", pl) == [{}, {"QB": 1.0}, {"WR1": 1.0}]


def test_surrounding_average_leaves_the_game_itself_out():
    df = pd.DataFrame({"player": ["a"] * 4 + ["b"], "season": [2025] * 5, "dk": [1.0, 2.0, 30.0, 4.0, 9.0]})
    got = together_fit.surrounding(df, "dk", 1, 1)
    assert list(got[:4]) == [2.0, 15.5, 3.0, 30.0] and np.isnan(got[4])


def test_nba_teammates_out_does_not_depend_on_how_many_bench_players_came_in(tmp_path):
    """A blowout brings in the bench. What was known before the game must read the same as in a close one."""
    from fp import nba_db
    con = nba_db.connect(tmp_path / "nba.db")
    for g in range(12):
        gid = "g%02d" % g
        con.execute("INSERT INTO games (game_id, game_day, away_team, home_team, status, away_score, home_score, season,"
                    " season_type) VALUES (?,?,?,?,?,?,?,?,?)",
                    (gid, "2025-11-%02d" % (g + 1), "BOS", "NYK", "final", 100, 101 + g, 2026, 2))
        for team in ("BOS", "NYK"):
            for i in range(12 if g % 2 else 9):
                con.execute("INSERT INTO box_scores (game_id, espn_player_id, name, team, espn_position, starter, played, minutes,"
                            " pts, reb, ast, fg3m, stl, blk, tov) VALUES (?,?,?,?,?,1,1,?,?,3,2,1,1,0,1)",
                            (gid, team + str(i), team + str(i), team, "G", 30.0 if i < 8 else 5.0, 20 + g % 3))
    con.commit()
    df = together_fit.nba_games(con)
    assert len(df) and df["x3"].nunique() == 1 and df["x4"].nunique() == 1
