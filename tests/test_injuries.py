"""Out left over from last week counts as Questionable and projects as playing until there is news (ADR 0028)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fp import db, injuries
from fp.ingest.sleeper import load_players
from fp.model.project import run_projections
from tests.fixtures_quant import make_fixture_db

SEASON, WEEK = 2026, 13


@pytest.fixture()
def fx(tmp_path):
    con = make_fixture_db(tmp_path / "quant.db")
    yield con
    con.close()


def _ms(start, hours):
    return (start.timestamp() + hours * 3600) * 1000


def _out_player(con):
    return con.execute("SELECT player_id FROM injuries WHERE raw_name='Phi WR2'").fetchone()[0]


def _dk(con, run_id):
    return {r[0]: r[1] for r in con.execute(
        "SELECT player_id, mean FROM fp_projections WHERE run_id=? AND scoring='dk'", (run_id,))}


@pytest.mark.parametrize("kickoff,want", [
    ("2026-12-18T01:15:00+00:00", "2026-12-15T09:00:00+00:00"),   # Thursday night ET
    ("2026-12-20T18:00:00Z", "2026-12-15T09:00:00+00:00"),        # a week that starts on Sunday
    ("2026-12-16T01:00:00+00:00", "2026-12-15T09:00:00+00:00"),   # Tuesday night game
    ("2026-12-15T01:15:00+00:00", "2026-12-08T09:00:00+00:00"),   # Monday night ET is Tuesday in UTC
])
def test_week_start_is_the_tuesday_before_the_first_game(tmp_path, kickoff, want):
    con = db.connect(tmp_path / "w.db")
    assert injuries.week_start(con, 2026, 15) is None
    con.execute("INSERT INTO games (game_id,season,week,kickoff_utc,away_team,home_team) VALUES ('g',2026,15,?,'A','B')",
                (kickoff,))
    assert injuries.week_start(con, 2026, 15) == datetime.fromisoformat(want).astimezone(timezone.utc)
    con.close()


def test_leftover_out_projects_as_playing_until_news(fx):
    pid, start = _out_player(fx), injuries.week_start(fx, SEASON, WEEK)

    def project(status, hours):
        fx.execute("UPDATE injuries SET status=?, news_updated=? WHERE player_id=?", (status, _ms(start, hours), pid))
        fx.commit()
        return injuries.week_statuses(fx, SEASON, WEEK)[pid], _dk(fx, run_projections(fx, SEASON, WEEK))[pid]

    st, carried = project("Out", -20)
    assert (st["status"], st["carried_out"]) == ("Questionable", True)
    fx.execute("DELETE FROM injuries WHERE player_id=?", (pid,))
    healthy = _dk(fx, run_projections(fx, SEASON, WEEK))[pid]
    assert carried == pytest.approx(healthy) and healthy > 1      # exactly a healthy player's number, no discount

    fx.execute("INSERT INTO injuries (player_id,raw_name,team,status,source,updated_at) VALUES (?,'Phi WR2','PHI','Out','sleeper','x')",
               (pid,))
    st, ruled_out = project("Out", 30)                             # news this week, still Out
    assert (st["status"], st["carried_out"], ruled_out) == ("Out", False, 0)
    st, quest = project("Questionable", 30)                        # upgraded: the normal Questionable discount
    assert st["carried_out"] is False and 0 < quest < healthy


@pytest.mark.parametrize("status", ["IR", "PUP", "Doubtful", "Suspended"])
def test_other_statuses_are_never_carried(fx, status):
    pid, start = _out_player(fx), injuries.week_start(fx, SEASON, WEEK)
    fx.execute("UPDATE injuries SET status=?, news_updated=? WHERE player_id=?", (status, _ms(start, -20), pid))
    assert injuries.week_statuses(fx, SEASON, WEEK)[pid] == {"status": status, "detail": "Hamstring", "carried_out": False}


def test_out_on_an_inactive_roster_or_without_news_time_stays_out(fx):
    pid, start = _out_player(fx), injuries.week_start(fx, SEASON, WEEK)
    assert injuries.week_statuses(fx, SEASON, WEEK)[pid]["status"] == "Out"  # no news time stored
    fx.execute("UPDATE injuries SET news_updated=? WHERE player_id=?", (_ms(start, -20), pid))
    fx.execute("UPDATE players SET status='Injured Reserve' WHERE player_id=?", (pid,))
    assert injuries.week_statuses(fx, SEASON, WEEK)[pid]["status"] == "Out"


def test_sleeper_news_time_is_stored_and_old_databases_migrate(tmp_path):
    path = tmp_path / "old.db"
    con = db.connect(path)
    con.execute("ALTER TABLE injuries DROP COLUMN news_updated")
    con.commit()
    con.close()
    con = db.connect(path)
    load_players(con, {"1": {"player_id": "1", "full_name": "A B", "position": "WR", "team": "SF", "status": "Active",
                             "injury_status": "Out", "news_updated": 1797879357967}})
    assert con.execute("SELECT news_updated FROM injuries").fetchone()[0] == 1797879357967
    con.close()
