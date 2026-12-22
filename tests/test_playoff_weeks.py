"""NFL playoff weeks: the site counts 19 (wild card) to 22 (Super Bowl); ESPN and the calendar count differently."""
from __future__ import annotations

import datetime as dt
import json

import pytest
import requests

from fp import db, pipeline
from fp.ingest import draftkings, espn


def event(away, home, date):
    return {"id": away + home, "date": date, "status": {"type": {"state": "pre", "name": "STATUS_SCHEDULED"}},
            "competitions": [{"competitors": [{"homeAway": "away", "team": {"abbreviation": away}},
                                              {"homeAway": "home", "team": {"abbreviation": home}}]}]}


@pytest.fixture()
def site(monkeypatch, tmp_path):
    """ESPN by (seasontype, week); asked = the requests made."""
    weeks, asked = {}, []

    def get(url, params=None, **k):
        key = (params["seasontype"], params["week"])
        asked.append(key)
        r = requests.Response()
        r.status_code, r._content = 200, json.dumps({"events": weeks.get(key, [])}).encode()
        return r
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(espn, "RAW", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fp.db")
    return weeks, asked


def ids(rows):
    return [r[0] for r in rows]


def test_the_regular_season_request_is_unchanged(site):
    weeks, asked = site
    weeks[(2, 18)] = [event("DET", "ATL", "2027-01-10T18:00Z")]
    assert ids(espn.download_schedule(2026, 18)) == ["2026_18_DET_ATL"] and asked == [(2, 18)]


@pytest.mark.parametrize("week,number", [(19, 1), (20, 2), (21, 3)])
def test_playoff_weeks_ask_for_espns_own_playoff_week(site, week, number):
    weeks, asked = site
    weeks[(3, number)] = [event("LAR", "CAR", "2027-01-16T21:30Z"), event("TBD", "TBD", "2027-01-17T05:00Z")]
    assert ids(espn.download_schedule(2026, week)) == ["2026_%d_LAR_CAR" % week]     # the TBD game is left out
    assert asked == [(3, number)]


@pytest.mark.parametrize("weeks4,weeks5", [
    ([event("NFC", "AFC", "2026-02-04T01:00Z")], [event("SEA", "NE", "2026-02-08T23:30Z")]),     # 2024 and 2025
    ([event("SEA", "NE", "2027-02-14T23:30Z")], []),                                             # 2026 as of December
])
def test_the_super_bowl_is_found_on_either_side_of_the_pro_bowl(site, weeks4, weeks5):
    weeks, _ = site
    weeks[(3, 4)], weeks[(3, 5)] = weeks4, weeks5
    assert ids(espn.download_schedule(2026, 22)) == ["2026_22_SEA_NE"]


def test_a_playoff_day_gets_the_game_day_refreshes(site):
    weeks, _ = site
    weeks[(3, 1)] = [event("LAR", "CAR", "2027-01-16T21:30Z")]
    con = db.connect()
    espn.fetch_schedule(con, 2026, 19)
    con.close()
    utc = dt.timezone.utc
    games = pipeline._game_starts("nfl", dt.datetime(2027, 1, 16, 12, tzinfo=utc), utc)
    assert games == {dt.date(2027, 1, 16): [dt.datetime(2027, 1, 16, 21, 30, tzinfo=utc)]}


@pytest.mark.parametrize("kickoff,want", [
    ("2027-01-10T18:00:00+00:00", (2026, 18)), ("2027-01-16T21:30:00+00:00", (2026, 19)),
    ("2027-01-24T20:00:00+00:00", (2026, 20)), ("2027-01-31T20:00:00+00:00", (2026, 21)),
    ("2027-02-14T23:30:00+00:00", (2026, 22)), ("2026-02-08T23:30:00+00:00", (2025, 22))])
def test_draftkings_weeks_count_the_super_bowl_as_22(kickoff, want):
    assert draftkings._nfl_week(kickoff) == want
    lo, hi = draftkings._week_window(*want)
    assert lo <= dt.datetime.fromisoformat(kickoff).astimezone(draftkings.ET).date() <= hi
