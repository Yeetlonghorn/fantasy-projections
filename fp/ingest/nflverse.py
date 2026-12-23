"""nflverse weekly player/team stats + snap counts. CLI: python -m fp.ingest.nflverse --seasons 2025 2026

A refresh loads only what changed. `nflverse_loads` records which file versions each part of a season (player rows,
snaps, team rows) was built from; a part is rebuilt when one of its files, or the code that builds the rows, differs.
"""
from __future__ import annotations
import argparse
import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from fp import markets, names, teams
from fp.db import connect
from fp.markets import DK_BONUSES, SCORING
from fp.names import search_name
from fp.teams import norm_team

BASE = "https://github.com/nflverse/nflverse-data/releases/download"
GAMES_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
SEASON_TYPES = {"REG", "POST"}
# nflverse defensive positions -> fantasy IDP positions (K and offense pass through unchanged)
POS_MAP = {
    "LB": "LB", "ILB": "LB", "OLB": "LB", "MLB": "LB",
    "CB": "DB", "S": "DB", "FS": "DB", "SS": "DB", "SAF": "DB", "DB": "DB",
    "DL": "DL", "DE": "DL", "DT": "DL", "NT": "DL",
}


def _download(get, url: str, name: str, etag: str | None = None) -> requests.Response | None:
    """GET a file and save it under data/raw. None if the site has no such file; a 304 (still `etag`) saves nothing."""
    headers = {"User-Agent": "Mozilla/5.0"}
    if etag:
        headers["If-None-Match"] = etag
    r = get(url, headers=headers, timeout=30, allow_redirects=True)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    if r.status_code != 304:
        RAW.mkdir(parents=True, exist_ok=True)
        (RAW / name).write_bytes(r.content)
    return r


def _csv(url: str, name: str) -> pd.DataFrame | None:
    """The whole file, always downloaded. For the model fits (fp.model.*_fit)."""
    r = _download(requests.get, url, name)
    return None if r is None else pd.read_csv(io.BytesIO(r.content), low_memory=False)


# Fingerprint of every module that decides what a row looks like: editing one of them reloads all rows once.
CODE = hashlib.sha256("".join(Path(f).read_text(encoding="utf-8") for f in (
    __file__, markets.__file__, names.__file__, teams.__file__)).encode()).hexdigest()


class _File:
    """One nflverse file. check() asks the site for its version; frame() has the content of that version."""

    def __init__(self, con, http: requests.Session, url: str, name: str):
        self.con, self.http, self.url, self.name = con, http, url, name
        r = con.execute("SELECT etag, sha256 FROM nflverse_loads WHERE file=? AND etag IS NOT NULL AND sha256 IS NOT NULL "
                        "ORDER BY loaded_at DESC LIMIT 1", (name,)).fetchone()
        self.etag, self.sha = (r["etag"], r["sha256"]) if r else (None, None)
        self._body, self._frame = None, None

    def check(self) -> bool:
        """Download the file unless the site says it is still the version loaded before. False if there is no such file."""
        return self._get(self.etag)

    def _get(self, etag: str | None) -> bool:
        """Request the file; a full download also updates its tag in nflverse_loads where this content is loaded."""
        r = _download(self.http.get, self.url, self.name, etag)
        if r is None:
            self.etag = self.sha = None
            return False
        if r.status_code == 304:
            return True
        self._body, self.etag, self.sha = r.content, r.headers.get("ETag"), hashlib.sha256(r.content).hexdigest()
        with self.con:  # the same content uploaded again: remember its new tag
            self.con.execute("UPDATE nflverse_loads SET etag=? WHERE file=? AND sha256=?", (self.etag, self.name, self.sha))
        return True

    def frame(self) -> pd.DataFrame | None:
        if self.sha is None:
            return None
        if self._frame is None:
            if self._body is None:  # unchanged: use the saved copy if it is this version
                saved = RAW / self.name
                body = saved.read_bytes() if saved.exists() else b""
                if hashlib.sha256(body).hexdigest() == self.sha:
                    self._body = body
                elif not self._get(None):
                    return None
            self._frame = pd.read_csv(io.BytesIO(self._body), low_memory=False)
        return self._frame


_PART_TABLE = {"player": "player_week_stats", "snaps": "player_week_stats", "team": "team_week_stats"}


def _is_loaded(con, part: str, season: int, files: list[_File]) -> bool:
    """True if the part's rows are in the database, built from these file versions by the current code."""
    if not con.execute(f"SELECT 1 FROM {_PART_TABLE[part]} WHERE season=? LIMIT 1", (season,)).fetchone():
        return False
    have = {(r["file"], r["sha256"], r["code"]) for r in
            con.execute("SELECT file, sha256, code FROM nflverse_loads WHERE part=? AND season=?", (part, season))}
    return have == {(f.name, f.sha, CODE) for f in files}


def _save_load(con, part: str, season: int, files: list[_File]) -> None:
    """Record what the part was built from. Call it in the transaction that writes the rows, after building them."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    con.execute("DELETE FROM nflverse_loads WHERE part=? AND season=?", (part, season))
    con.executemany("INSERT INTO nflverse_loads (part, season, file, etag, sha256, code, loaded_at) VALUES(?,?,?,?,?,?,?)",
                    [(part, season, f.name, f.etag, f.sha, CODE, now) for f in files])


def dk_points(s: dict) -> float:
    pts = sum(SCORING["dk"].get(k, 0) * (s.get(k) or 0) for k in SCORING["dk"])
    for k, (thr, bonus) in DK_BONUSES.items():
        if (s.get(k) or 0) >= thr:
            pts += bonus
    return round(pts, 2)


def _n(v):
    return None if pd.isna(v) else float(v)


def kick_stats(g) -> dict:
    """Kicking columns from nflverse fields. g(k) returns a float (0 if missing)."""
    return {
        "fg_att": g("fg_att"), "fg_made": g("fg_made"),
        "fg_made_0_39": g("fg_made_0_19") + g("fg_made_20_29") + g("fg_made_30_39"),
        "fg_made_40_49": g("fg_made_40_49"),
        "fg_made_50p": g("fg_made_50_59") + g("fg_made_60_"),
        "fg_missed": g("fg_missed"),
        "xp_att": g("pat_att"), "xp_made": g("pat_made"), "xp_missed": g("pat_missed"),
    }


def tackle_stats(g) -> dict:
    """Combined tackles = solo + assisted (def_tackle_assists). NOT def_tackles_with_assist: that counts the
    subset of solo tackles on which a teammate also got an assist, so adding it would double count."""
    solo, ast = g("def_tackles_solo"), g("def_tackle_assists")
    return {"tackles_solo": solo, "tackle_assists": ast, "tackles": solo + ast}


KICK_COLS = ["fg_att", "fg_made", "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "fg_missed", "xp_att", "xp_made", "xp_missed"]
TACKLE_COLS = ["tackles_solo", "tackle_assists", "tackles"]
PLAYER_COLS = ("season,week,gsis_id,player_id,name,position,team,opp,pass_att,pass_cmp,pass_yds,pass_tds,pass_int,"
               "rush_att,rush_yds,rush_tds,targets,rec,rec_yds,rec_tds,fumbles_lost,two_pt,target_share,air_yards_share,"
               "offense_snaps,offense_pct,dk_pts," + ",".join(KICK_COLS + TACKLE_COLS) + ",def_sacks")


def player_rows(df: pd.DataFrame) -> list[tuple]:
    out = []
    df = df[df["season_type"].isin(SEASON_TYPES) & df["player_id"].notna()]
    for r in df.to_dict("records"):
        g = lambda k: 0.0 if pd.isna(r.get(k)) else float(r.get(k))
        s = {
            "pass_yds": g("passing_yards"), "pass_tds": g("passing_tds"), "pass_int": g("passing_interceptions"),
            "rush_yds": g("rushing_yards"), "rush_tds": g("rushing_tds"),
            "rec": g("receptions"), "rec_yds": g("receiving_yards"), "rec_tds": g("receiving_tds"),
            "fumbles_lost": g("sack_fumbles_lost") + g("rushing_fumbles_lost") + g("receiving_fumbles_lost"),
            "two_pt": g("passing_2pt_conversions") + g("rushing_2pt_conversions") + g("receiving_2pt_conversions"),
        }
        pos = POS_MAP.get(r.get("position"), r.get("position"))
        kick = kick_stats(g) if pos == "K" else {c: None for c in KICK_COLS}
        tk = tackle_stats(g)
        out.append((
            int(r["season"]), int(r["week"]), r["player_id"], None, r.get("player_display_name") or r.get("player_name"),
            pos, norm_team(r.get("team")), norm_team(r.get("opponent_team")),
            g("attempts"), g("completions"), s["pass_yds"], s["pass_tds"], s["pass_int"],
            g("carries"), s["rush_yds"], s["rush_tds"],
            g("targets"), s["rec"], s["rec_yds"], s["rec_tds"], s["fumbles_lost"], s["two_pt"],
            _n(r.get("target_share")), _n(r.get("air_yards_share")), None, None, dk_points(s),
            *[kick[c] for c in KICK_COLS], *[tk[c] for c in TACKLE_COLS], g("def_sacks"),
        ))
    return out


def dst_tds(g) -> float:
    """Every non-offensive TD: nflverse's def_tds counts only some of them (2025: 28 of 74).
    def_tds + fumble_recovery_tds + special_teams_tds reconciles with final scores on all 2025-26 team-games."""
    return g("def_tds") + g("fumble_recovery_tds") + g("special_teams_tds")


def team_rows(df: pd.DataFrame, games: pd.DataFrame | None, tackles: dict | None = None) -> list[tuple]:
    pts = {}
    if games is not None:
        for g in games.dropna(subset=["home_score", "away_score"]).to_dict("records"):
            pts[(int(g["season"]), int(g["week"]), norm_team(g["home_team"]))] = (g["home_score"], g["away_score"])
            pts[(int(g["season"]), int(g["week"]), norm_team(g["away_team"]))] = (g["away_score"], g["home_score"])
    out = []
    for r in df[df["season_type"].isin(SEASON_TYPES)].to_dict("records"):
        t = norm_team(r["team"])
        k = (int(r["season"]), int(r["week"]), t)
        pf, pa = pts.get(k, (None, None))
        g = lambda c: 0.0 if pd.isna(r.get(c)) else float(r.get(c))
        out.append((k[0], k[1], t, norm_team(r.get("opponent_team")), pf, pa, g("attempts"), g("carries"),
                    g("attempts") + g("carries") + g("sacks_suffered"), g("def_sacks"), g("def_interceptions"),
                    g("fumble_recovery_opp"), dst_tds(g),
                    g("fg_att"), g("fg_made"), g("pat_att"), g("pat_made"),
                    (tackles or {}).get(k, tackle_stats(g)["tackles"])))
    return out


def team_tackles(pdf: pd.DataFrame) -> dict:
    """(season, week, team) -> sum of its defenders' combined tackles (solo + assists)."""
    d = pdf[pdf["season_type"].isin(SEASON_TYPES)].copy()
    d["_t"] = d["def_tackles_solo"].fillna(0) + d["def_tackle_assists"].fillna(0)
    d["_team"] = d["team"].map(norm_team)
    return {(int(a), int(b), c): float(v) for (a, b, c), v in d.groupby(["season", "week", "_team"])["_t"].sum().items()}


def apply_snaps(con, snaps: pd.DataFrame, season: int) -> int:
    """Snap counts have no gsis id: match on (season, week, team, search_name) to player_week_stats.
    Everyone with an offensive snap also goes to offense_snaps, with or without a stat row.
    Writes inside the caller's transaction, so the snaps and the record of them are saved together."""
    snaps = snaps[snaps["game_type"].isin(SEASON_TYPES)]
    # Rows kept from the last load: a player no longer in the file has no snaps. First, because this write also locks
    # the database: another process cannot replace the player rows between the match below and the update.
    con.execute("UPDATE player_week_stats SET offense_snaps=NULL, offense_pct=NULL, defense_snaps=NULL, defense_pct=NULL "
                "WHERE season=? AND COALESCE(offense_snaps, offense_pct, defense_snaps, defense_pct) IS NOT NULL", (season,))
    idx = {}
    for r in con.execute("SELECT week, team, name, gsis_id FROM player_week_stats WHERE season=?", (season,)):
        idx[(r["week"], r["team"], search_name(r["name"] or ""))] = r["gsis_id"]
    has_def = "defense_snaps" in snaps.columns
    upd, played = [], []
    for r in snaps.to_dict("records"):
        key = (int(r["week"]), norm_team(r["team"]), search_name(str(r["player"])))
        if (_n(r["offense_snaps"]) or 0) > 0:
            played.append((season,) + key + (float(r["offense_snaps"]),))
        gsis = idx.get(key)
        if gsis:
            upd.append((_n(r["offense_snaps"]), _n(r["offense_pct"]),
                        _n(r["defense_snaps"]) if has_def else None, _n(r["defense_pct"]) if has_def else None,
                        season, int(r["week"]), gsis))
    con.executemany("UPDATE player_week_stats SET offense_snaps=?, offense_pct=?, defense_snaps=?, defense_pct=? "
                    "WHERE season=? AND week=? AND gsis_id=?", upd)
    con.execute("DELETE FROM offense_snaps WHERE season=?", (season,))
    con.executemany("INSERT OR REPLACE INTO offense_snaps (season, week, team, search_name, snaps) VALUES (?,?,?,?,?)", played)
    return len(upd)


def fetch_weekly(con, seasons: list[int]) -> int:
    """Load what changed since this database's last load. Returns the player rows it now holds for these seasons."""
    with requests.Session() as http:  # one session: opening a connection costs far more than a 304
        games = _File(con, http, GAMES_URL, "nflverse_games.csv")
        games.check()
        for s in seasons:
            player = _File(con, http, f"{BASE}/stats_player/stats_player_week_{s}.csv", f"stats_player_week_{s}.csv")
            team = _File(con, http, f"{BASE}/stats_team/stats_team_week_{s}.csv", f"stats_team_week_{s}.csv")
            snaps = _File(con, http, f"{BASE}/snap_counts/snap_counts_{s}.csv", f"snap_counts_{s}.csv")
            if not player.check():
                print(f"nflverse: no player stats for {s}")
                continue
            if not _is_loaded(con, "player", s, [player]):
                rows = player_rows(player.frame())
                with con:
                    con.execute("DELETE FROM player_week_stats WHERE season=?", (s,))
                    con.executemany("INSERT OR REPLACE INTO player_week_stats (" + PLAYER_COLS + ") VALUES(" + ",".join("?" * len(PLAYER_COLS.split(","))) + ")", rows)
                    _save_load(con, "player", s, [player])
                    con.execute("DELETE FROM nflverse_loads WHERE part='snaps' AND season=?", (s,))  # the new rows have none
                print(f"nflverse: loaded {s} player rows")
            team_files = [team, games, player]  # scores come from games, tackles from player
            if team.check() and not _is_loaded(con, "team", s, team_files):
                trows = team_rows(team.frame(), games.frame(), team_tackles(player.frame()))
                with con:
                    con.execute("DELETE FROM team_week_stats WHERE season=?", (s,))
                    con.executemany("INSERT OR REPLACE INTO team_week_stats (season,week,team,opp,points_for,points_against,pass_att,rush_att,plays,sacks,def_int,fumbles_rec,def_tds,fg_att,fg_made,xp_att,xp_made,def_tackles) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", trows)
                    _save_load(con, "team", s, team_files)
                print(f"nflverse: loaded {s} team rows")
            try:
                if snaps.check() and not _is_loaded(con, "snaps", s, [snaps]):
                    sdf = snaps.frame()
                    with con:
                        apply_snaps(con, sdf, s)
                        _save_load(con, "snaps", s, [snaps])
                    print(f"nflverse: loaded {s} snap counts")
            except Exception as e:  # snaps are optional
                print(f"nflverse: snap counts skipped for {s}: {e}")
    marks = ",".join("?" * len(seasons))
    return con.execute(f"SELECT COUNT(*) FROM player_week_stats WHERE season IN ({marks})", list(seasons)).fetchone()[0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", type=int, nargs="+", default=[2025, 2026])
    a = ap.parse_args()
    c = connect()
    print("player_week_stats rows:", fetch_weekly(c, a.seasons))
    for r in c.execute("SELECT season, COUNT(*) n FROM player_week_stats GROUP BY season"):
        print(" ", r["season"], r["n"])
