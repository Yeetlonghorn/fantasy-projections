"""The scorecard (ADR 0033): label rules, ranges by slate, places in the spread, the NBA day scorer and its API."""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

from fp import nba_db, scorecard, scorecard_job
from fp.model import nba_scorecard
from fp.scorecard import Goal, estimate, level_of, next_step, part_inside, place, progress
from tests.test_api_nba_rerun import (  # noqa: F401  (fixtures)
    DAY, TIP1, _edit, _finish, _run, _score_live, _seed, _today, at, client, nba)

MOST = Goal("m", "minutes", "Miss", "max", (4.2, 4.0, 3.9), "min")
NEAR = Goal("b", "minutes", "Bias", "within", (0.5, 0.3, 0.15), "min")
BAND = Goal("r", "ranges", "Inside", "band", ((75, 85), (77, 83), (78, 82)), target=80)


# ------------------------------------------------------------------ labels
@pytest.mark.parametrize("goal, value, rng, slates, level", [
    (MOST, 3.8, (3.7, 3.85), 9, "Not enough data"),
    (MOST, 3.8, (3.7, 3.85), 10, "Met"),
    (MOST, 3.8, (3.7, 3.95), 10, "Pro"),        # at Met, but its range is not
    (MOST, 4.0, (3.9, 4.1), 10, "Pro"),         # a limit counts as reached
    (MOST, 4.1, (3.7, 4.5), 10, "Solid"),
    (MOST, 4.21, (3.7, 4.5), 10, "Not yet"),
    (NEAR, -0.4, (-0.6, -0.1), 13, "Solid"),    # too low counts the same as too high
    (NEAR, 0.0, (-0.2, 0.1), 13, "Pro"),
    (BAND, 80.0, (78.5, 81.5), 13, "Met"),
    (BAND, 80.0, (77.5, 81.5), 13, "Pro"),
    (BAND, 86.0, (84, 88), 13, "Not yet"),
    (BAND, None, None, 0, "Not enough data")])
def test_level(goal, value, rng, slates, level):
    assert level_of(goal, value, rng, slates) == level


def test_progress_puts_the_levels_at_a_third_two_thirds_and_the_end():
    assert [round(progress(MOST, x), 3) for x in (4.2, 4.0, 3.9, 3.0, 9.0)] == [0.333, 0.667, 1.0, 1.0, 0.0]
    assert progress(BAND, 75) == progress(BAND, 85) == pytest.approx(1 / 3)
    assert progress(NEAR, -0.3) == pytest.approx(2 / 3)


def test_next_step_says_how_far_and_what_met_still_needs():
    assert next_step(MOST, 4.5, "Not yet") == "0.30 min better to reach Solid"
    assert next_step(BAND, 87.0, "Not yet") == "2.0 points better to reach Solid"
    assert next_step(MOST, 3.8, "Pro") == "The number is at Met. Its whole 95% range must be inside Met too."
    assert next_step(MOST, 3.8, "Met") is None


def test_the_range_goes_by_slate_not_by_player():
    """100 players a night with the same luck are 10 results, not 1,000."""
    rows = [(100.0 * (i % 2), 100.0, 100) for i in range(10)]
    e = estimate(rows)
    assert e["value"] == 50 and e["n"] == 1000 and e["slates"] == 10
    lo, hi = e["range"]
    assert lo <= 20 and hi >= 80
    assert estimate(rows) == e                          # the same range every time the page opens
    assert estimate(rows[:4])["range"] is None


# ------------------------------------------------------------------ places in the spread
def test_ties_are_shared_evenly():
    spread = np.array([0.0] * 30 + list(range(1, 71)))
    at_zero = place(spread, 0)
    assert at_zero == (0.0, 0.3)
    assert part_inside(at_zero, 0, 0.1) == pytest.approx(1 / 3)
    assert part_inside(at_zero, 0.1, 0.9) == pytest.approx(2 / 3)


def test_results_from_the_spread_itself_land_10_percent_in_every_tenth():
    spread = np.sort(np.random.default_rng(1).gamma(4, 7, 400).round())
    bars = [np.mean([part_inside(place(spread, x), i / 10, (i + 1) / 10) for x in spread]) for i in range(10)]
    assert bars == pytest.approx([0.1] * 10, abs=1e-9)


def test_a_result_off_the_spread_is_at_its_end():
    spread = np.arange(10, 110)
    assert part_inside(place(spread, 5), 0, 0.02) == 1
    assert part_inside(place(spread, 500), 0.98, 1) == 1


def test_the_spread_score_rewards_right_and_narrow():
    rng = np.random.default_rng(0)
    real = rng.normal(30, 5, 300)
    score = lambda mid, sd: np.mean([scorecard.spread_score(np.random.default_rng(1).normal(mid, sd, 400), x) for x in real])  # noqa: E731
    right = score(30, 5)
    assert right < score(30, 15) and right < score(30, 1) and right < score(38, 5)


# ------------------------------------------------------------------ the page's numbers
def _days(con, n, **measures):
    for i in range(n):
        day = "2026-12-%02d" % (10 + i)
        scorecard.save(con, "nba", "day", day, day, {k.replace("__", "."): v for k, v in measures.items()}, {})


def test_an_area_shows_its_lowest_level(client, nba):
    con = nba_db.connect(nba)
    _days(con, 12, min__miss=(380.0, 100.0, 100), min__off_gap=(210.0, 100.0, 100))
    con.close()
    d = client.get("/api/scorecard", params={"sport": "nba"}).json()
    assert (d["slates"], d["first"], d["last"], d["running"]) == (12, "2026-12-10", "2026-12-21", False)
    area = next(a for a in d["areas"] if a["key"] == "minutes")
    got = {m["key"]: m for m in area["measures"]}
    assert got["min.miss"]["level"] == "Met" and got["min.miss"]["text"] == "3.80 min"
    assert got["min.off_gap"]["level"] == "Solid" and area["level"] == "Solid"
    assert got["min.bias"]["level"] == "Not enough data" and area["no_data"] == 3
    assert got["min.miss"]["set_on"] == "2026-12-23"


def test_the_worst_group_is_judged_and_small_groups_are_not(nba):
    con = nba_db.connect(nba)
    _days(con, 10, groups__props__PG=(32.0, 40.0, 40), groups__props__C=(29.6, 40.0, 40), groups__props__SF=(1.0, 20.0, 20))
    m = next(m for a in scorecard.summary(con, "nba")["areas"] for m in a["measures"] if m["key"] == "groups.props")
    con.close()
    assert m["value"] == pytest.approx(74.0) and m["level"] == "Solid"
    assert [(p["label"], p["worst"]) for p in m["parts"]] == [("C", True), ("PG", False)]


def test_met_needs_the_range_of_every_part(nba):
    con = nba_db.connect(nba)
    for i in range(10):
        day = "2026-12-%02d" % (10 + i)
        scorecard.save(con, "nba", "day", day, day, {
            "groups.props.C": (31.0, 40.0, 40), "groups.props.PG": (40.0 if i % 2 else 24.0, 40.0, 40)}, {})
    m = next(m for a in scorecard.summary(con, "nba")["areas"] for m in a["measures"] if m["key"] == "groups.props")
    con.close()
    assert m["text"] == "77.5%" and m["range"] == [77.5, 77.5] and m["level"] == "Pro"


def test_a_spread_that_does_not_beat_the_simple_one_holds_the_card_at_not_yet(nba):
    con = nba_db.connect(nba)
    _days(con, 10, spread__props__inside=(80.0, 100.0, 100), score__props=(-1.0, 100.0, 100))
    area = next(a for a in scorecard.summary(con, "nba")["areas"] if a["key"] == "ranges")
    con.close()
    assert next(m for m in area["measures"] if m["key"] == "spread.props.inside")["level"] == "Met"
    assert area["level"] == "Not yet"


def test_the_api_is_empty_without_scored_days_and_rejects_other_sports(client):
    d = client.get("/api/scorecard", params={"sport": "nba"}).json()
    assert d["slates"] == 0 and all(a["level"] == "Not enough data" for a in d["areas"])
    assert client.get("/api/scorecard", params={"sport": "nfl"}).json()["contests"] == []
    assert client.get("/api/scorecard", params={"sport": "mlb"}).status_code == 400


# ------------------------------------------------------------------ scoring a day
def _tables(con):
    """Every row of every table but the scorecard's own."""
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'scorecard_%'")]
    assert {"projection_runs", "fp_projections", "stat_projections", "backtest_rows", "dk_quantiles"} <= set(names)
    return {t: [tuple(r) for r in con.execute("SELECT * FROM " + t)] for t in names}


def _finished_day(nba):
    _seed(nba, tip1=TIP1)
    _run(nba, at(12))
    _finish(nba)
    _score_live(nba)


def test_a_day_is_scored_once_and_changes_no_projection(nba):
    _finished_day(nba)
    con = nba_db.connect(nba)
    before = _tables(con)
    assert nba_scorecard.due(con) == [DAY]
    assert nba_scorecard.score_due(con, now=dt.datetime(2026, 12, 12, tzinfo=dt.timezone.utc)) == [DAY]
    assert nba_scorecard.due(con) == []
    assert _tables(con) == before and before["fp_projections"]
    rows = {r["measure"]: (r["num"], r["den"], r["n"]) for r in con.execute("SELECT * FROM scorecard_rows")}
    live = {r["player_id"]: r for r in con.execute("SELECT * FROM backtest_rows WHERE variant='live'")}
    con.close()
    # minutes: only players whose minutes come from full props, against the 30 real minutes everyone got
    props = [r for r in live.values() if r["minutes_source"] == "props"]
    assert props
    assert rows["min.miss"][2] == len(props)
    # rates are measured against the size of the market's own miss
    assert rows["rate.pts"][1] > 0
    # each place in the spread adds up to one whole player
    assert sum(rows["tenth.props.%d" % i][0] for i in range(10)) == pytest.approx(rows["tenth.props.0"][1])
    s = [rows["spread.props." + k][0] for k in ("under", "inside", "over")]
    assert sum(s) == pytest.approx(rows["spread.props.inside"][1])
    assert rows["total.game"][1] == 2                  # two games


def test_a_day_is_scored_again_when_its_source_run_changes(nba):
    _finished_day(nba)
    con = nba_db.connect(nba)
    nba_scorecard.score_due(con)
    con.execute("UPDATE scorecard_slates SET info=replace(info, '\"runs\"', '\"old\"')")
    con.commit()
    assert nba_scorecard.due(con) == [DAY]
    con.close()


def test_a_late_stat_correction_scores_the_day_again(nba):
    _finished_day(nba)
    con = nba_db.connect(nba)
    nba_scorecard.score_due(con)
    con.execute("UPDATE box_scores SET reb=reb+1 WHERE game_id LIKE ? AND player_id='S1'", (DAY + "%",))
    con.commit()
    assert nba_scorecard.due(con) == [DAY]
    con.close()


def test_a_result_that_cannot_be_matched_is_left_out_not_counted_as_zero(nba):
    _finished_day(nba)
    con = nba_db.connect(nba)
    n = lambda: {k: v[2] for k, v in nba_scorecard.measure_day(con, DAY)[0].items()}  # noqa: E731
    before = n()
    con.execute("UPDATE box_scores SET player_id=NULL, name='Somebody Else' WHERE game_id LIKE ? AND player_id='N6'", (DAY + "%",))
    con.commit()
    after = n()
    con.close()
    # X1 (did not play, no box row) is on the same team, so he may be the unmatched man: both are left out
    assert after["spread.fill.inside"] == before["spread.fill.inside"] - 2
    assert after["min.miss"] == before["min.miss"]


def test_one_broken_day_does_not_stop_the_others(nba, monkeypatch):
    con = nba_db.connect(nba)
    monkeypatch.setattr(nba_scorecard, "due", lambda con: ["2026-12-12", "2026-12-11"])

    def measure(con, day):
        if day == "2026-12-12":
            raise ValueError("odd")
        return {}, {}
    monkeypatch.setattr(nba_scorecard, "measure_day", measure)
    log = []
    assert nba_scorecard.score_due(con, log=log.append) == ["2026-12-11"]
    assert "2026-12-12" in log[0]
    assert scorecard.summary(con, "nba")["slates"] == 0      # nothing could be projected again: it doesn't count
    con.close()


def test_the_props_off_test_hides_every_prop(client, nba):
    from tests.test_api_nba_rerun import _rows, _score
    _finished_day(nba)
    _score(nba, ["rerun", "props_off"])
    _, on = _rows(client, "rerun")
    _, off = _rows(client, "props_off")
    assert set(on) == set(off)
    assert any(r["minutes_source"].startswith("props") for r in on.values())
    assert not any(r["minutes_source"].startswith("props") for r in off.values())


# ------------------------------------------------------------------ the background job
def test_the_job_runs_once_more_when_asked_meanwhile_and_survives_a_failure(monkeypatch):
    import threading
    go, runs = threading.Event(), []

    def run(sport):
        runs.append(sport)
        go.wait(5)
        raise RuntimeError("odd")
    monkeypatch.setattr(scorecard_job, "_run", run)
    assert scorecard_job.start("nba") and not scorecard_job.start("nba") and not scorecard_job.start("nba")
    assert scorecard_job.running("nba") and not scorecard_job.running("nfl")
    go.set()
    for t in threading.enumerate():
        if t.name == "scorecard-nba":
            t.join(5)
    assert runs == ["nba", "nba"] and not scorecard_job.running("nba")


def test_only_a_full_nba_refresh_starts_it(monkeypatch):
    from fp import pipeline
    from fp.api import app
    from fp.dfs import ownership_job
    started = []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: True)
    monkeypatch.setattr(ownership_job, "start", lambda *a, **k: True)
    monkeypatch.setattr(scorecard_job, "start", lambda sport: started.append(sport))
    app._refresh(sport="nba", short=True)
    assert started == []
    app._refresh(sport="nba")
    assert started == ["nba"]


def test_days_before_adr_0039_are_scored_with_the_new_cut_and_later_days_with_their_own(nba, monkeypatch):
    """The scorecard compares each run's stats with prices cleaned the way that run cleaned them."""
    from tests.test_api_nba_rerun import _over_only_day
    _over_only_day(nba)
    con = nba_db.connect(nba)
    cuts = lambda: {json.loads(s)["one_sided_hold"] for s in nba_scorecard.measure_day(con, DAY)[1]["settings"]}  # noqa: E731
    assert cuts() == {0.08}
    monkeypatch.setattr(nba_scorecard, "BACKFILL_UNTIL", "2026-12-01")
    assert cuts() == {0.045, 0.08}
    con.close()
