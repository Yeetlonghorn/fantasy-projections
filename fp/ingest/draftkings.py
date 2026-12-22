"""DraftKings slates + salaries. CLI: python -m fp.ingest.draftkings [--slates] [--draft-group ID]"""
from __future__ import annotations
import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import requests

from fp.db import connect
from fp.ingest.sites import ONE_REQUEST
from fp.teams import norm_team

LOBBY = "https://www.draftkings.com/lobby/getcontests?sport=NFL"
CSV_URL = "https://www.draftkings.com/lineup/getavailableplayerscsv"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
ET = ZoneInfo("America/New_York")
CLASSIC = 21
_INFO = re.compile(r"(\w+)@(\w+)\s+(\d\d/\d\d/\d{4})\s+(\d\d:\d\d[AP]M)")


def _get(url, name, **params):
    with ONE_REQUEST["draftkings"]:
        r = requests.get(url, params=params or None, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / name).write_bytes(r.content)
    return r


BLOCKED_MSG = ("DraftKings blocked the automatic salary download. Export the salary CSV from your "
               "DraftKings contest and use 'Import DK salaries' on the Optimizer page.")


def _is_403(e: Exception) -> bool:
    return getattr(getattr(e, "response", None), "status_code", None) == 403


def _lobby_cache() -> Path:
    return RAW / "draftkings" / "lobby.json"


def _read_cache() -> dict:
    try:
        return json.loads(_lobby_cache().read_text())
    except (OSError, ValueError):
        return {"DraftGroups": []}


def _classic_groups() -> list:
    """Classic groups currently in the lobby. Also merged into data/raw/draftkings/lobby.json
    (keyed by DraftGroupId) so labels survive after DK drops a finished slate."""
    data = _get(LOBBY, "dk_lobby.json").json()
    groups = [g for g in data.get("DraftGroups", []) if g.get("ContestTypeId") == CLASSIC]
    merged = {g["DraftGroupId"]: g for g in _read_cache().get("DraftGroups", [])}
    merged.update({g["DraftGroupId"]: g for g in groups})
    _lobby_cache().parent.mkdir(parents=True, exist_ok=True)
    _lobby_cache().write_text(json.dumps({"DraftGroups": list(merged.values())}))
    return groups


def _label_for(g: dict) -> str:
    suffix = (g.get("ContestStartTimeSuffix") or "").strip().strip("()").strip()
    n = g.get("GameCount")
    cnt = f"{n} games" if n != 1 else "1 game"
    if not suffix:
        return f"Main ({cnt})"
    if suffix.lower() == "primetime":
        return f"Primetime (SNF\u2013MNF, {cnt})" if n == 2 else f"Primetime ({cnt})"
    return f"{suffix.replace('-', chr(0x2013))} ({cnt})"


def list_slates() -> list:
    out = []
    for g in _classic_groups():
        out.append({
            "draft_group_id": g["DraftGroupId"], "games": g.get("GameCount"),
            "start_est": g.get("StartDateEst"), "tag": g.get("DraftGroupTag"),
            "suffix": (g.get("ContestStartTimeSuffix") or "").strip(),
            "label": _label_for(g),
        })
    return sorted(out, key=lambda s: s["start_est"] or "")


def _labels_path() -> Path:
    return RAW / "draftkings" / "imported_labels.json"


def _read_labels() -> dict:
    try:
        return json.loads(_labels_path().read_text())
    except (OSError, ValueError):
        return {}


def slate_label(draft_group_id: int, con=None) -> str:
    """Human label: imported label, else cached lobby JSON; falls back to 'N games, starts <time>' from dk_salaries."""
    imported = _read_labels().get(str(draft_group_id))
    if imported:
        return imported
    for g in _read_cache().get("DraftGroups", []):
        if g.get("DraftGroupId") == draft_group_id:
            return _label_for(g)
    if con is not None:
        n, ko = con.execute("SELECT COUNT(DISTINCT game_id), MIN(kickoff_utc) FROM dk_salaries WHERE draft_group_id=?",
                            (draft_group_id,)).fetchone()
        if n:
            when = datetime.fromisoformat(ko).astimezone(ET).strftime("%a %b %d %I:%M%p ET") if ko else "?"
            return f"{n} games, starts {when}"
    return f"draft group {draft_group_id}"


def pick_main(groups: list) -> Optional[int]:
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


def parse_csv(text: str, week: int, season: Optional[int] = None) -> list:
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


SUPER_BOWL_WEEK = 22  # playoff weeks go on from the regular season: 19 = wild card


def _nfl_week(kickoff_utc: str) -> tuple:
    """Season/week from a kickoff, using 2026 week 1 = Thu Sep 10 2026 (NFL weeks run Tue-Mon). The week off before
    the Super Bowl has no number of its own: both weeks are SUPER_BOWL_WEEK."""
    d = datetime.fromisoformat(kickoff_utc).astimezone(ET).date()
    season, start = (2026, date(2026, 9, 8)) if d >= date(2026, 9, 8) else (2025, date(2025, 9, 2))  # Tuesday before week 1
    week = (d - start).days // 7 + 1
    return season, SUPER_BOWL_WEEK if week == SUPER_BOWL_WEEK + 1 else week


def _week_window(season: int, week: int) -> tuple:
    """(Tuesday, Monday) dates of an NFL week, mirroring _nfl_week."""
    base = date(2026, 9, 8) if season >= 2026 else date(2025, 9, 2)
    start = base + timedelta(days=7 * (week - 1))
    return start, start + timedelta(days=13 if week == SUPER_BOWL_WEEK else 6)


def _get_csv(gid: int) -> str:
    text = _get(CSV_URL, f"dk_{gid}.csv", contestTypeId=CLASSIC, draftGroupId=gid).content.decode("utf-8-sig")
    return text


def _store(con, gid: int, rows: list, now: Optional[datetime] = None) -> int:
    now = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    with con:
        con.execute("DELETE FROM dk_salaries WHERE draft_group_id=?", (gid,))
        con.executemany(
            """INSERT INTO dk_salaries (draft_group_id,dk_player_id,player_id,name,position,roster_positions,salary,
               team,opp,game_id,game_info,kickoff_utc,dk_avg_pts,fetched_at) VALUES (?,?,NULL,?,?,?,?,?,?,?,?,?,?,?)""",
            [(gid, r["dk_player_id"], r["name"], r["position"], r["roster_positions"], r["salary"], r["team"],
              r["opp"], r["game_id"], r["game_info"], r["kickoff_utc"], r["dk_avg_pts"], now) for r in rows])
    return len(rows)


def _week_rows(text: str, season: int, week: int) -> list:
    """Rows of a CSV whose game falls in (season, week); each row's game week comes from its own kickoff."""
    out = []
    for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        if not r.get("ID"):
            continue
        _, _, _, ko = parse_game_info(r.get("Game Info"), norm_team(r["TeamAbbrev"]))
        if ko and _nfl_week(ko) == (season, week):
            out.append(r)
    if not out:
        return []
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(out[0].keys()))
    w.writeheader()
    w.writerows(out)
    return parse_csv(buf.getvalue(), week, season)


def download_week_slates(season: int, week: int) -> dict:
    """Salaries of every classic draft group whose games are in this NFL week (Tue-Mon); empty CSVs and other-week
    groups are skipped. {"slates": [(draft_group_id, rows)], "blocked": bool, "error": exception or None}: when it
    stops partway, the slates it already has are returned so they can still be stored."""
    lo, hi = _week_window(season, week)
    got = {"slates": [], "blocked": False, "error": None}
    try:
        groups = _classic_groups()
    except Exception as e:  # 403 or any other failure: respect the block, do not retry or evade
        print(BLOCKED_MSG + f" ({type(e).__name__}: {e})" if not _is_403(e) else BLOCKED_MSG)
        got["blocked"] = True
        return got
    try:
        for g in groups:
            gid = g["DraftGroupId"]
            start = (g.get("StartDateEst") or "")[:10]
            if start and not (lo.isoformat() <= start <= hi.isoformat()):
                print(f"[dk] skip {gid}: starts {start}, outside week {week}")
                continue
            try:
                text = _get_csv(gid)
            except Exception as e:
                print(BLOCKED_MSG + f" ({type(e).__name__}: {e})" if not _is_403(e) else BLOCKED_MSG)
                got["blocked"] = True
                break
            rows = _week_rows(text, season, week)
            if not rows:
                print(f"[dk] skip {gid} ({_label_for(g)}): no games in week {week} (empty CSV or other week)")
                continue
            got["slates"].append((gid, rows))
    except Exception as e:  # raised by save_week_slates, after the slates before it are stored
        got["error"] = e
    return got


def save_week_slates(con, got: dict, now: Optional[datetime] = None) -> dict:
    """Store download_week_slates' result. Returns {draft_group_id: rows}, or {} after a block. Groups no longer
    in the lobby keep their existing rows."""
    res = {gid: _store(con, gid, rows, now) for gid, rows in got["slates"]}
    if got["error"] is not None:
        raise got["error"]
    return {} if got["blocked"] else res


def fetch_week_slates(con, season: int, week: int) -> dict:
    return save_week_slates(con, download_week_slates(season, week))


def download_salaries(draft_group_id: Optional[int] = None) -> tuple:
    """(draft_group_id, rows) of one explicit draft group (or the main slate); the week is taken from its first
    game. rows is None for an empty CSV."""
    gid = draft_group_id or find_main_slate()
    text = _get_csv(gid)
    first = next(csv.DictReader(io.StringIO(text)), None)
    if not first:
        print(f"[dk] draft group {gid}: empty salary CSV, skipped")
        return gid, None
    _, _, _, ko = parse_game_info(first["Game Info"], norm_team(first["TeamAbbrev"]))
    season, week = _nfl_week(ko)
    return gid, parse_csv(text, week, season)


def save_salaries(con, got: tuple, now: Optional[datetime] = None) -> int:
    gid, rows = got
    return 0 if rows is None else _store(con, gid, rows, now)


def fetch_salaries(con, draft_group_id: Optional[int] = None) -> int:
    return save_salaries(con, download_salaries(draft_group_id))


def _parse_export(csv_text: str) -> list:
    """Rows (dicts keyed by header) of the player table. Finds the header row containing 'Name + ID'
    and its column offset, so the DK lineup-template layout (table to the right) works too."""
    rows = list(csv.reader(io.StringIO(csv_text.lstrip("\ufeff"))))
    for i, row in enumerate(rows):
        cells = [c.strip().lstrip("\ufeff") for c in row]
        if "Name + ID" in cells:
            off = cells.index("Name + ID")
            if off and cells[off - 1] == "Position":  # Position is the first table column
                off -= 1
            header = cells[off:]
            while header and not header[-1]:
                header.pop()
            out = []
            for r in rows[i + 1:]:
                vals = [c.strip() for c in r[off:off + len(header)]]
                d = dict(zip(header, vals))
                if d.get("ID", "").isdigit() and d.get("Salary"):
                    out.append(d)
            return out
    raise ValueError("not a DraftKings salary CSV: no 'Name + ID' header row found")


def import_salary_csv(con, csv_text: str, label: Optional[str] = None) -> dict:
    """Load a DKSalaries.csv exported from DraftKings. The draft group id is synthetic (negative, hashed
    from the sorted player ids) so re-importing the same file replaces the same slate."""
    parsed = _parse_export(csv_text)
    if not parsed:
        raise ValueError("no player rows found in the salary CSV")
    ids = sorted(int(r["ID"]) for r in parsed)
    gid = -(int(hashlib.sha1(",".join(map(str, ids)).encode()).hexdigest()[:8], 16) % (2 ** 31 - 1) + 1)
    first = next((r for r in parsed if _INFO.search(r.get("Game Info") or "")), None)
    if first:
        _, _, _, ko = parse_game_info(first["Game Info"], norm_team(first["TeamAbbrev"]))
        season, week = _nfl_week(ko)
    else:
        season, week = 2026, 1
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(parsed[0].keys()), extrasaction="ignore")
    w.writeheader()
    w.writerows(parsed)
    rows = parse_csv(buf.getvalue(), week, season)
    _store(con, gid, rows)
    games = len({r["game_id"] for r in rows if r["game_id"]})
    if not label:
        kos = [r["kickoff_utc"] for r in rows if r["kickoff_utc"]]
        when = datetime.fromisoformat(min(kos)).astimezone(ET).strftime("%a %b %d %I:%M%p ET") if kos else "?"
        label = f"Imported: {games} games, starts {when}"
    labels = _read_labels()
    labels[str(gid)] = label
    _labels_path().parent.mkdir(parents=True, exist_ok=True)
    _labels_path().write_text(json.dumps(labels))
    try:
        from fp.ids import resolve_all
        resolve_all(con)
    except Exception as e:
        print(f"[dk] id resolution after import failed: {e}")
    return {"draft_group_id": gid, "rows": len(rows), "games": games, "label": label}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--slates", action="store_true")
    ap.add_argument("--draft-group", type=int)
    a = ap.parse_args()
    if a.slates:
        for s in list_slates():
            print(s)
    elif not a.draft_group:
        from fp.pipeline import current_week
        print(fetch_week_slates(connect(), *current_week()))
    else:
        gid = a.draft_group or find_main_slate()
        print(f"draft group {gid}: {fetch_salaries(connect(), gid)} salary rows")
