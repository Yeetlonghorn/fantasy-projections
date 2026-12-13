"""nflverse weekly player/team stats + snap counts. CLI: python -m fp.ingest.nflverse --seasons 2025 2026"""
from __future__ import annotations
import argparse
import io
from pathlib import Path

import pandas as pd
import requests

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


def _csv(url: str, name: str) -> pd.DataFrame | None:
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30, allow_redirects=True)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / name).write_bytes(r.content)
    return pd.read_csv(io.BytesIO(r.content), low_memory=False)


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
    """Snap counts have no gsis id: match on (season, week, team, search_name) to player_week_stats."""
    snaps = snaps[snaps["game_type"].isin(SEASON_TYPES)]
    idx = {}
    for r in con.execute("SELECT week, team, name, gsis_id FROM player_week_stats WHERE season=?", (season,)):
        idx[(r["week"], r["team"], search_name(r["name"] or ""))] = r["gsis_id"]
    has_def = "defense_snaps" in snaps.columns
    upd = []
    for r in snaps.to_dict("records"):
        gsis = idx.get((int(r["week"]), norm_team(r["team"]), search_name(str(r["player"]))))
        if gsis:
            upd.append((_n(r["offense_snaps"]), _n(r["offense_pct"]),
                        _n(r["defense_snaps"]) if has_def else None, _n(r["defense_pct"]) if has_def else None,
                        season, int(r["week"]), gsis))
    with con:
        con.executemany("UPDATE player_week_stats SET offense_snaps=?, offense_pct=?, defense_snaps=?, defense_pct=? "
                        "WHERE season=? AND week=? AND gsis_id=?", upd)
    return len(upd)


def fetch_weekly(con, seasons: list[int]) -> int:
    games = _csv(GAMES_URL, "nflverse_games.csv")
    total = 0
    for s in seasons:
        pdf = _csv(f"{BASE}/stats_player/stats_player_week_{s}.csv", f"stats_player_week_{s}.csv")
        if pdf is None:
            print(f"nflverse: no player stats for {s}")
            continue
        rows = player_rows(pdf)
        with con:
            con.execute("DELETE FROM player_week_stats WHERE season=?", (s,))
            con.executemany("INSERT OR REPLACE INTO player_week_stats (" + PLAYER_COLS + ") VALUES(" + ",".join("?" * len(PLAYER_COLS.split(","))) + ")", rows)
        total += len(rows)
        tdf = _csv(f"{BASE}/stats_team/stats_team_week_{s}.csv", f"stats_team_week_{s}.csv")
        if tdf is not None:
            trows = team_rows(tdf, games, team_tackles(pdf))
            with con:
                con.execute("DELETE FROM team_week_stats WHERE season=?", (s,))
                con.executemany("INSERT OR REPLACE INTO team_week_stats (season,week,team,opp,points_for,points_against,pass_att,rush_att,plays,sacks,def_int,fumbles_rec,def_tds,fg_att,fg_made,xp_att,xp_made,def_tackles) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", trows)
        try:
            sdf = _csv(f"{BASE}/snap_counts/snap_counts_{s}.csv", f"snap_counts_{s}.csv")
            if sdf is not None:
                apply_snaps(con, sdf, s)
        except Exception as e:  # snaps are optional
            print(f"nflverse: snap counts skipped for {s}: {e}")
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", type=int, nargs="+", default=[2025, 2026])
    a = ap.parse_args()
    c = connect()
    print("player_week_stats rows:", fetch_weekly(c, a.seasons))
    for r in c.execute("SELECT season, COUNT(*) n FROM player_week_stats GROUP BY season"):
        print(" ", r["season"], r["n"])
