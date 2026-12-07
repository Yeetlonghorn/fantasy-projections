"""DraftKings slates + salaries. CLI: python -m fp.ingest.draftkings [--slates] [--draft-group ID]"""
from __future__ import annotations
import argparse
import csv
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from fp.db import connect
from fp.teams import norm_team

LOBBY = "https://www.draftkings.com/lobby/getcontests?sport=NFL"
CSV_URL = "https://www.draftkings.com/lineup/getavailableplayerscsv"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
ET = ZoneInfo("America/New_York")
CLASSIC = 21
_INFO = re.compile(r"(\w+)@(\w+)\s+(\d\d/\d\d/\d{4})\s+(\d\d:\d\d[AP]M)")


def _get(url, name, **params):
    r = requests.get(url, params=params or None, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / name).write_bytes(r.content)
    return r


def _classic_groups() -> list[dict]:
    data = _get(LOBBY, "dk_lobby.json").json()
    return [g for g in data.get("DraftGroups", []) if g.get("ContestTypeId") == CLASSIC]


def list_slates() -> list[dict]:
    out = []
    for g in _classic_groups():
        out.append({
            "draft_group_id": g["DraftGroupId"], "games": g.get("GameCount"),
            "start_est": g.get("StartDateEst"), "tag": g.get("DraftGroupTag"),
            "suffix": (g.get("ContestStartTimeSuffix") or "").strip(),
            "label": f"{(g.get('StartDateEst') or '')[:16]} {(g.get('ContestStartTimeSuffix') or '').strip()} ({g.get('GameCount')} games)".strip(),
        })
    return sorted(out, key=lambda s: s["start_est"] or "")


def pick_main(groups: list[dict]) -> int | None:
    """Featured classic group with no suffix; among those, the earliest slate with the most games."""
    cands = [g for g in groups if not (g.get("ContestStartTimeSuffix") or "").strip()
             and g.get("DraftGroupTag") == "Featured"]
    if not cands:
        cands = [g for g in groups if not (g.get("ContestStartTimeSuffix") or "").strip()]
    if not cands:
        return None
    now = datetime.now(ET).replace(tzinfo=None).isoformat()
    upcoming = [g for g in cands if (g.get("StartDateEst") or "") >= now[:10]] or cands
    best = min(upcoming, key=lambda g: ((g.get("StartDateEst") or "")[:10], -(g.get("GameCount") or 0)))
    return best["DraftGroupId"]


def find_main_slate() -> int:
    gid = pick_main(_classic_groups())
    if gid is None:
        raise RuntimeError("no main classic slate found in DK lobby")
    return gid


def parse_game_info(info: str, team: str, season: int | None = None):
    """'DET@ATL 12/06/2026 01:00PM ET' -> (opp, away, home, kickoff_utc) for `team`."""
    m = _INFO.search(info or "")
    if not m:
        return None, None, None, None
    away, home = norm_team(m.group(1)), norm_team(m.group(2))
    ko = datetime.strptime(f"{m.group(3)} {m.group(4)}", "%m/%d/%Y %I:%M%p").replace(tzinfo=ET)
    opp = home if team == away else away
    return opp, away, home, ko.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_csv(text: str, week: int, season: int | None = None) -> list[dict]:
    rows = []
    for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        if not r.get("ID"):
            continue
        team = norm_team(r["TeamAbbrev"])
        opp, away, home, ko = parse_game_info(r.get("Game Info"), team)
        yr = int(_INFO.search(r["Game Info"]).group(3)[-4:]) if opp else season
        rows.append({
            "dk_player_id": int(r["ID"]), "name": r["Name"], "position": r["Position"],
            "roster_positions": r["Roster Position"], "salary": int(r["Salary"]), "team": team or r["TeamAbbrev"],
            "opp": opp, "game_id": f"{season or yr}_{week:02d}_{away}_{home}" if opp else None,
            "game_info": r.get("Game Info"), "kickoff_utc": ko,
            "dk_avg_pts": float(r["AvgPointsPerGame"]) if r.get("AvgPointsPerGame") else None,
        })
    return rows


def _nfl_week(kickoff_utc: str) -> tuple[int, int]:
    """Season/week from a kickoff, using 2026 week 1 = Thu Sep 10 2026 (NFL weeks run Tue-Mon)."""
    from datetime import date
    d = datetime.fromisoformat(kickoff_utc).astimezone(ET).date()
    start = date(2026, 9, 8)  # Tuesday before week 1
    if d >= start:
        return 2026, (d - start).days // 7 + 1
    start = date(2025, 9, 2)
    return 2025, (d - start).days // 7 + 1


def fetch_salaries(con, draft_group_id: int | None = None) -> int:
    gid = draft_group_id or find_main_slate()
    text = _get(CSV_URL, f"dk_{gid}.csv", contestTypeId=CLASSIC, draftGroupId=gid).content.decode("utf-8-sig")
    first = next(csv.DictReader(io.StringIO(text)), None)
    if not first:
        raise RuntimeError(f"empty DK salary CSV for draft group {gid}")
    _, _, _, ko = parse_game_info(first["Game Info"], norm_team(first["TeamAbbrev"]))
    season, week = _nfl_week(ko)
    rows = parse_csv(text, week, season)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with con:
        con.execute("DELETE FROM dk_salaries WHERE draft_group_id=?", (gid,))
        con.executemany(
            """INSERT INTO dk_salaries(draft_group_id,dk_player_id,player_id,name,position,roster_positions,salary,
               team,opp,game_id,game_info,kickoff_utc,dk_avg_pts,fetched_at) VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,?,?)""",
            [(gid, r["dk_player_id"], r["name"], r["position"], r["roster_positions"], r["salary"], r["team"],
              r["opp"], r["game_id"], r["game_info"], r["kickoff_utc"], r["dk_avg_pts"], now) for r in rows])
    return len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--slates", action="store_true")
    ap.add_argument("--draft-group", type=int)
    a = ap.parse_args()
    if a.slates:
        for s in list_slates():
            print(s)
    else:
        gid = a.draft_group or find_main_slate()
        print(f"draft group {gid}: {fetch_salaries(connect(), gid)} salary rows")
