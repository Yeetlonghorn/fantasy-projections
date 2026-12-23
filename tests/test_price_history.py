"""Every RotoWire response is kept, and replaying the copies gives the market averages the site had then. No network."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from fp import db, ids, nba_db
from fp.ingest import nba_rotowire, price_history, rotowire
from fp.model import nba_props, props

FIX = Path(__file__).parent / "fixtures"
NBA_HTML = (FIX / "nba" / "rotowire_props_snippet.html").read_text()
NBA_GAMES = json.loads((FIX / "nba" / "rotowire_games_snippet.json").read_text())
NFL_HTML = (FIX / "rotowire" / "props_snippet.html").read_text()
NFL_GAMES = (FIX / "rotowire" / "games_snippet.json").read_text()
DAY = "2026-12-10"
T0 = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


class Resp:
    status_code = 200

    def __init__(self, text):
        self.text, self.content = text, text.encode("utf-8")

    def raise_for_status(self):
        pass


@pytest.fixture()
def site(monkeypatch, tmp_path):
    """What RotoWire answers, by URL; keep() stamps its copies with the clock."""
    monkeypatch.setattr(nba_rotowire, "RAW", tmp_path / "rotowire_nba")
    monkeypatch.setattr(rotowire, "RAW", tmp_path / "rotowire")
    pages = {nba_rotowire.PROPS_URL: NBA_HTML, nba_rotowire.GAMES_URL: json.dumps(NBA_GAMES),
             rotowire.PROPS_URL: NFL_HTML, rotowire.GAMES_URL: NFL_GAMES}
    monkeypatch.setattr(requests, "get", lambda url, **k: Resp(pages[url]))
    clock = {"now": T0}
    real = price_history.keep
    monkeypatch.setattr(price_history, "keep", lambda raw, period, kind, text: real(raw, period, kind, text, clock["now"]))
    return pages, clock


def _nba(tmp_path):
    con = nba_db.connect(tmp_path / "nba.db")
    with con:
        for i, (name, team) in enumerate([("Shai Gilgeous-Alexander", "OKC"), ("Jalen Brunson", "NYK")]):
            con.execute("INSERT INTO players (player_id, full_name, search_name, team) VALUES (?,?,?,?)",
                        ("p%d" % i, name, nba_rotowire.search_name(name), team))
    return con


def _prices(con, table):
    return sorted(str(tuple(r)) for r in con.execute(
        "SELECT * FROM %s" % table))


def test_every_response_gets_its_own_copy(site):
    _, clock = site
    for _ in range(3):
        nba_rotowire.download(DAY)
        rotowire.download_props(2026, 13)
        rotowire.download_game_lines(2026, 13)
        clock["now"] += timedelta(minutes=5)
    got = price_history.copies(nba_rotowire.RAW, DAY)
    assert [c.kind for c in got] == ["games", "props"] * 3
    assert got[1].at == T0 and got[1].text() == NBA_HTML and json.loads(got[0].text()) == NBA_GAMES
    nfl = price_history.copies(rotowire.RAW, "2026_13")
    assert len(nfl) == 6 and nfl[0].text() == NFL_GAMES and nfl[1].text() == NFL_HTML
    assert len(price_history.copies(nba_rotowire.RAW, DAY, upto=T0)) == 2


def test_a_copy_that_cannot_be_saved_does_not_stop_the_refresh(site, tmp_path, capsys):
    nba_rotowire.RAW.mkdir(parents=True)
    (nba_rotowire.RAW / "history").write_text("a file where the folder should be")
    html, _, day = nba_rotowire.download(DAY)
    assert html == NBA_HTML and day == DAY and "[FAIL] price history" in capsys.readouterr().out


def test_half_a_copy_is_never_left_behind(site, monkeypatch, capsys):
    monkeypatch.setattr(price_history.os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
    nba_rotowire.download(DAY)
    assert price_history.copies(nba_rotowire.RAW, DAY) == [] and "[FAIL]" in capsys.readouterr().out


def test_an_odds_response_that_cannot_be_read_is_kept_too(site):
    pages, _ = site
    pages[nba_rotowire.GAMES_URL] = "<html>down</html>"
    with pytest.raises(ValueError):
        nba_rotowire.download(DAY)
    assert [c.text() for c in price_history.copies(nba_rotowire.RAW, DAY)] == ["<html>down</html>"]


def test_pages_imported_by_hand_are_kept(site, tmp_path):
    (tmp_path / "p.html").write_text(NBA_HTML)
    (tmp_path / "g.json").write_text(json.dumps(NBA_GAMES))
    con = _nba(tmp_path)
    nba_rotowire.import_files(con, tmp_path / "p.html", tmp_path / "g.json", now=T0)
    assert nba_props.consensus(price_history.replay_nba(con, DAY), DAY) == nba_props.consensus(con, DAY) != {}


def test_replay_skips_a_copy_the_refresh_could_not_use(site, tmp_path, capsys):
    pages, clock = site
    con = _nba(tmp_path)
    nba_rotowire.save(con, nba_rotowire.download(DAY), now=clock["now"])
    clock["now"] += timedelta(hours=1)
    pages[nba_rotowire.PROPS_URL] = "<script>data: [{broken</script>"
    with pytest.raises(ValueError):
        nba_rotowire.save(con, nba_rotowire.download(DAY), now=clock["now"])
    nfl = db.connect(tmp_path / "fp.db")
    pages[rotowire.GAMES_URL] = "not json"
    with pytest.raises(ValueError):
        rotowire.fetch_game_lines(nfl, 2026, 13)
    cut = price_history.copies(nba_rotowire.RAW, DAY)[-1].path
    cut.with_name("props_20261210T170000.000000Z.html.gz").write_bytes(cut.read_bytes()[:12])
    assert nba_props.consensus(price_history.replay_nba(con, DAY), DAY) == nba_props.consensus(con, DAY)
    price_history.replay_nfl(nfl, 2026, 13)
    assert capsys.readouterr().out.count("[skip] price history") == 3


def test_replaying_nba_copies_gives_the_market_averages_of_that_moment(site, tmp_path):
    pages, clock = site
    con = _nba(tmp_path)
    nba_rotowire.save(con, nba_rotowire.download(DAY), now=clock["now"])
    first, lines = nba_props.consensus(con, DAY), _prices(con, "game_lines")
    assert ("p0", "pts") in first
    clock["now"] += timedelta(hours=2)
    pages[nba_rotowire.PROPS_URL] = NBA_HTML.replace('"30.5"', '"33.5"')
    assert pages[nba_rotowire.PROPS_URL] != NBA_HTML
    nba_rotowire.save(con, nba_rotowire.download(DAY), now=clock["now"])
    later = nba_props.consensus(con, DAY)
    assert later != first       # the site's own copy of the first prices is gone

    old = price_history.replay_nba(con, DAY, upto=T0)
    assert nba_props.consensus(old, DAY) == first
    assert _prices(old, "game_lines") == lines
    new = price_history.replay_nba(con, DAY)
    assert nba_props.consensus(new, DAY) == later
    for t in ("props", "game_lines", "team_totals"):
        assert _prices(new, t) == _prices(con, t)


def test_replay_keeps_pulled_players_and_started_games(site, tmp_path):
    pages, clock = site
    con = _nba(tmp_path)
    with con:       # OKC at PHX tips before the second refresh
        con.execute("INSERT INTO games (game_id, game_day, tip_utc, away_team, home_team, status) VALUES (?,?,?,?,?,?)",
                    ("2026-12-10_OKC_PHX", DAY, "2026-12-10T16:00:00Z", "OKC", "PHX", "scheduled"))
    nba_rotowire.save(con, nba_rotowire.download(DAY), now=clock["now"])
    clock["now"] += timedelta(hours=2)
    pages[nba_rotowire.PROPS_URL] = NBA_HTML.replace('"30.5"', '"33.5"').replace("Jalen Brunson", "Someone Else")
    nba_rotowire.save(con, nba_rotowire.download(DAY), now=clock["now"])
    new = price_history.replay_nba(con, DAY)
    assert _prices(new, "props") == _prices(con, "props")


def test_replaying_nfl_copies_gives_the_market_averages_of_that_moment(site, tmp_path, monkeypatch):
    pages, clock = site
    monkeypatch.setattr(rotowire, "_now", lambda: clock["now"].isoformat(timespec="seconds"))
    con = db.connect(tmp_path / "fp.db")
    names = {(r[5], r[6]) for r in rotowire.parse_props(NFL_HTML, 2026, 13, "t")}
    with con:
        for i, (name, team) in enumerate(sorted(names)):
            con.execute("INSERT INTO players (player_id, full_name, search_name, position, team) VALUES (?,?,?,?,?)",
                        ("p%d" % i, name, nba_rotowire.search_name(name), "WR", team))

    def refresh():
        rotowire.fetch_props(con, 2026, 13, now=clock["now"])
        rotowire.fetch_game_lines(con, 2026, 13, now=clock["now"])
        ids.resolve_all(con)
        return props.market_consensus(con, 2026, 13), _prices(con, "game_lines"), _prices(con, "team_totals")
    first = refresh()
    assert first[0]
    clock["now"] += timedelta(hours=2)
    pages[rotowire.PROPS_URL] = NFL_HTML.replace("0.5", "1.5").replace("5.5", "9.5")
    pages[rotowire.GAMES_URL] = NFL_GAMES.replace("53.5", "50.5")
    assert refresh() != first
    old = price_history.replay_nfl(con, 2026, 13, upto=T0)
    assert (props.market_consensus(old, 2026, 13), _prices(old, "game_lines"), _prices(old, "team_totals")) == first
