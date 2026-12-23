"""nflverse refresh: only what changed is downloaded and rebuilt, and the tables always match a full rebuild."""
from __future__ import annotations
import hashlib

import pytest
import requests

from fp.db import connect
from fp.ingest import nflverse

SEASONS = [2025, 2026]
GAMES = "games.csv"
P_HEAD = "season,week,season_type,player_id,player_display_name,position,team,opponent_team,receptions,def_tackles_solo,def_tackle_assists"
T_HEAD = "season,week,season_type,team,opponent_team,attempts,carries,sacks_suffered,def_sacks"
S_HEAD = "season,week,game_type,player,team,offense_snaps,offense_pct,defense_snaps,defense_pct"


def pfile(s):
    return f"stats_player_week_{s}.csv"


def tfile(s):
    return f"stats_team_week_{s}.csv"


def sfile(s):
    return f"snap_counts_{s}.csv"


class Site:
    """Stands in for GitHub: files with ETags, 304 for If-None-Match, 404 for unknown files, 500 on request."""

    def __init__(self):
        self.files, self.etags, self.broken, self.calls = {}, {}, set(), []
        self.put(GAMES, "season,week,home_team,away_team,home_score,away_score\n2025,1,HOU,KC,20,17\n2026,1,HOU,KC,10,7\n")
        for s in SEASONS:
            self.put(pfile(s), f"{P_HEAD}\n{s},1,REG,00-1,Wide Out,WR,HOU,KC,5,0,0\n{s},1,REG,00-2,Line Backer,LB,HOU,KC,0,6,3\n")
            self.put(tfile(s), f"{T_HEAD}\n{s},1,REG,HOU,KC,30,25,2,3\n{s},1,REG,KC,HOU,35,20,1,2\n")
            self.put(sfile(s), f"{S_HEAD}\n{s},1,REG,Wide Out,HOU,50,0.8,0,0\n{s},1,REG,Line Backer,HOU,0,0,60,1.0\n")

    def put(self, name, text, etag=None):
        self.files[name] = text.encode()
        self.etags[name] = etag or '"%s"' % hashlib.md5(text.encode()).hexdigest()

    def edit(self, name, old, new):
        text = self.files[name].decode()
        assert old in text
        self.put(name, text.replace(old, new))

    def get(self, url, headers=None, timeout=None, **k):
        assert headers["User-Agent"] == "Mozilla/5.0" and timeout == 30
        name = url.split("/")[-1]
        r = requests.Response()
        r.url = url
        if name in self.broken:
            r.status_code, r._content = 500, b""
        elif name not in self.files:
            r.status_code, r._content = 404, b""
        else:
            same = headers.get("If-None-Match") == self.etags[name]
            r.status_code, r._content = (304, b"") if same else (200, self.files[name])
            if self.etags[name] != "none":
                r.headers["ETag"] = self.etags[name]
        self.calls.append((name, r.status_code))
        return r

    def bodies(self):
        """Files downloaded in full since the last call."""
        out = sorted(n for n, code in self.calls if code == 200)
        self.calls = []
        return out


@pytest.fixture
def site(monkeypatch, tmp_path):
    s = Site()
    monkeypatch.setattr(requests.Session, "get", lambda self, url, **k: s.get(url, **k))
    monkeypatch.setattr(nflverse, "RAW", tmp_path / "raw")
    return s


@pytest.fixture
def con(site, tmp_path):
    """A database after one full refresh, every player matched. Its player_id values are lost by a rebuild."""
    c = connect(tmp_path / "live.db")
    assert nflverse.fetch_weekly(c, SEASONS) == 4
    match_ids(c)
    site.bodies()
    return c


def match_ids(c):
    with c:
        c.execute("UPDATE player_week_stats SET player_id='p' || gsis_id")


def kept(c, season):
    """True if the season's player rows were kept (ids intact), False if all were rebuilt."""
    ids = {r[0] is not None for r in c.execute("SELECT player_id FROM player_week_stats WHERE season=?", (season,))}
    assert len(ids) == 1
    return ids.pop()


def tables(c):
    cols = [r[1] for r in c.execute("PRAGMA table_info(player_week_stats)") if r[1] != "player_id"]
    return ([tuple(r) for r in c.execute(f"SELECT {','.join(cols)} FROM player_week_stats ORDER BY season, week, gsis_id")],
            [tuple(r) for r in c.execute("SELECT * FROM team_week_stats ORDER BY season, week, team")],
            [tuple(r) for r in c.execute("SELECT * FROM offense_snaps ORDER BY season, week, team, search_name")])


def test_offense_snaps_keep_players_without_a_stat_row(site, con):
    site.edit(sfile(2026), "2026,1,REG,Line Backer", "2026,1,REG,Block Only,HOU,33,0.5,0,0\n2026,1,REG,Line Backer")
    nflverse.fetch_weekly(con, SEASONS)
    rows = [tuple(r) for r in con.execute("SELECT season, week, team, search_name, snaps FROM offense_snaps WHERE season=2026"
                                          " ORDER BY search_name")]
    assert rows == [(2026, 1, "HOU", "blockonly", 33.0), (2026, 1, "HOU", "wideout", 50.0)]     # no defenders


def assert_like_full_rebuild(c, tmp_path, seasons=SEASONS):
    fresh = connect(tmp_path / "fresh.db")
    nflverse.fetch_weekly(fresh, seasons)
    assert tables(c) == tables(fresh)


def test_first_load_fills_players_snaps_scores_and_tackles(con):
    r = con.execute("SELECT rec, offense_snaps FROM player_week_stats WHERE season=2026 AND gsis_id='00-1'").fetchone()
    assert tuple(r) == (5, 50)
    r = con.execute("SELECT points_for, points_against, def_tackles FROM team_week_stats WHERE season=2026 AND team='HOU'").fetchone()
    assert tuple(r) == (10, 7, 9)


def test_nothing_changed_downloads_nothing_and_writes_nothing(site, con):
    before = con.total_changes
    assert nflverse.fetch_weekly(con, SEASONS) == 4      # rows held, for the log line
    assert len(site.calls) == 7 and {code for _, code in site.calls} == {304}
    assert con.total_changes == before
    assert kept(con, 2025) and kept(con, 2026)


def test_player_change_reloads_that_season_with_snaps_and_team_tackles(site, con, tmp_path):
    site.edit(pfile(2026), "KC,0,6,3", "KC,0,7,3")
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == [pfile(2026)]                # snaps, team stats and scores come from the saved copies
    assert kept(con, 2025) and not kept(con, 2026)
    assert con.execute("SELECT offense_snaps FROM player_week_stats WHERE season=2026 AND gsis_id='00-1'").fetchone()[0] == 50
    assert con.execute("SELECT def_tackles FROM team_week_stats WHERE season=2026 AND team='HOU'").fetchone()[0] == 10
    assert_like_full_rebuild(con, tmp_path)


def test_team_change_keeps_player_rows(site, con, tmp_path):
    site.edit(tfile(2025), "KC,30,25", "KC,31,25")
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == [tfile(2025)]
    assert kept(con, 2025) and kept(con, 2026)
    assert_like_full_rebuild(con, tmp_path)


def test_games_change_keeps_player_rows(site, con, tmp_path):
    site.edit(GAMES, "10,7", "13,7")
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == [GAMES]
    assert kept(con, 2025) and kept(con, 2026)
    assert con.execute("SELECT points_for FROM team_week_stats WHERE season=2026 AND team='HOU'").fetchone()[0] == 13
    assert_like_full_rebuild(con, tmp_path)


def test_snaps_change_keeps_player_rows_and_clears_dropped_snaps(site, con, tmp_path):
    site.put(sfile(2026), f"{S_HEAD}\n2026,1,REG,Line Backer,HOU,0,0,61,1.0\n")     # Wide Out is gone from the file
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == [sfile(2026)]
    assert kept(con, 2025) and kept(con, 2026)
    assert con.execute("SELECT offense_snaps FROM player_week_stats WHERE season=2026 AND gsis_id='00-1'").fetchone()[0] is None
    assert_like_full_rebuild(con, tmp_path)


def test_new_season_loads_beside_the_kept_ones(site, con, tmp_path):
    seasons = SEASONS + [2027]
    assert nflverse.fetch_weekly(con, seasons) == 4      # not published yet
    for f in (pfile, tfile, sfile):
        site.put(f(2027), site.files[f(2026)].decode().replace("2026,", "2027,"))
    site.bodies()
    assert nflverse.fetch_weekly(con, seasons) == 6
    assert site.bodies() == sorted([pfile(2027), tfile(2027), sfile(2027)])
    assert kept(con, 2025) and kept(con, 2026)
    assert_like_full_rebuild(con, tmp_path, seasons)


@pytest.mark.parametrize("damage", ["missing", "different"])
def test_saved_copy_that_does_not_match_is_downloaded_again(site, con, tmp_path, damage):
    for f in nflverse.RAW.glob("*.csv"):
        f.unlink() if damage == "missing" else f.write_text("another version\n")
    site.edit(GAMES, "10,7", "13,7")
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == sorted([GAMES] + [f(s) for f in (pfile, tfile) for s in SEASONS])
    assert kept(con, 2025) and kept(con, 2026)
    assert_like_full_rebuild(con, tmp_path)


def test_another_database_beside_the_same_raw_folder_loads_everything(site, con, tmp_path):
    other = connect(tmp_path / "other.db")
    assert nflverse.fetch_weekly(other, SEASONS) == 4
    assert len(site.bodies()) == 7
    assert tables(other) == tables(con)


@pytest.mark.parametrize("table", ["player_week_stats", "team_week_stats"])
def test_empty_season_is_loaded_whatever_the_tag_says(site, con, tmp_path, table):
    with con:
        con.execute(f"DELETE FROM {table} WHERE season=2026")
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == []
    assert kept(con, 2025)
    assert_like_full_rebuild(con, tmp_path)


def test_changed_row_building_code_reloads_everything(site, con, monkeypatch, tmp_path):
    monkeypatch.setattr(nflverse, "CODE", "edited")
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == []
    assert not kept(con, 2025) and not kept(con, 2026)
    assert_like_full_rebuild(con, tmp_path)
    match_ids(con)
    nflverse.fetch_weekly(con, SEASONS)
    assert kept(con, 2025) and kept(con, 2026)


@pytest.mark.parametrize("fn", ["player_rows", "team_rows", "apply_snaps"])
def test_failed_load_is_retried_next_refresh(site, con, monkeypatch, tmp_path, fn):
    for f in (pfile, tfile, sfile):
        site.put(f(2026), site.files[f(2026)].decode().replace("50,0.8", "51,0.8").replace("KC,5,", "KC,6,").replace("KC,30,", "KC,32,"))

    def boom(*a, **k):
        raise ValueError("boom")
    with monkeypatch.context() as m:
        m.setattr(nflverse, fn, boom)
        try:
            nflverse.fetch_weekly(con, SEASONS)
        except ValueError:
            assert fn != "apply_snaps"                   # snaps are optional: the refresh goes on without them
    nflverse.fetch_weekly(con, SEASONS)
    assert_like_full_rebuild(con, tmp_path)


def test_failed_insert_keeps_the_old_rows_and_is_retried(site, con, monkeypatch, tmp_path):
    before = tables(con)
    site.edit(pfile(2026), "KC,5,0,0", "KC,6,0,0")
    with monkeypatch.context() as m:
        m.setattr(nflverse, "player_rows", lambda df: [(1, 2)])       # wrong width: fails after the DELETE
        with pytest.raises(Exception):
            nflverse.fetch_weekly(con, SEASONS)
    assert tables(con) == before
    nflverse.fetch_weekly(con, SEASONS)
    assert_like_full_rebuild(con, tmp_path)


def test_download_error_after_the_player_rows_is_retried(site, con, tmp_path):
    site.edit(pfile(2026), "KC,0,6,3", "KC,0,7,3")
    site.broken = {tfile(2026), sfile(2026)}
    with pytest.raises(requests.HTTPError):
        nflverse.fetch_weekly(con, SEASONS)
    site.broken = set()
    nflverse.fetch_weekly(con, SEASONS)
    assert_like_full_rebuild(con, tmp_path)


def test_snaps_and_their_record_are_saved_together(site, con, monkeypatch, tmp_path):
    """Another process may reload the player rows at any commit; a record saved apart from its snaps would hide that."""
    site.edit(sfile(2026), "50,0.8", "51,0.8")
    save = nflverse._save_load

    def check(c, part, season, files):
        assert c.in_transaction
        if part == "snaps":
            raise RuntimeError("stopped before the record")
        save(c, part, season, files)
    with monkeypatch.context() as m:
        m.setattr(nflverse, "_save_load", check)
        nflverse.fetch_weekly(con, SEASONS)
    assert con.execute("SELECT offense_snaps FROM player_week_stats WHERE season=2026 AND gsis_id='00-1'").fetchone()[0] == 50
    nflverse.fetch_weekly(con, SEASONS)
    assert_like_full_rebuild(con, tmp_path)


def test_same_content_uploaded_again_rewrites_nothing(site, con):
    site.put(pfile(2026), site.files[pfile(2026)].decode(), etag='"new-upload"')
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == [pfile(2026)]
    assert kept(con, 2026)
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == []                           # the new tag was remembered


def test_file_without_a_tag_is_downloaded_but_not_rebuilt(site, con):
    site.edit(pfile(2026), "KC,5,0,0", "KC,6,0,0")
    site.etags[pfile(2026)] = "none"
    nflverse.fetch_weekly(con, SEASONS)
    match_ids(con)
    site.bodies()
    nflverse.fetch_weekly(con, SEASONS)
    assert site.bodies() == [pfile(2026)]
    assert kept(con, 2026)
