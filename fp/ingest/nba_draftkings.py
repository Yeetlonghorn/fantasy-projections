"""DK NBA salaries and slates (#9): CSV parser, lobby slate picker, keep rule, matching, manual CSV import."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import re
import sys
import time  # noqa: F401  (fetch pacing; tests patch dk.time.sleep)
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

import requests  # noqa: F401  (fetch; tests patch dk.requests.get)

from fp.ingest.draftkings import _parse_export
from fp.ids import _tokens
from fp.names import search_name
from fp.nba_teams import norm_team

LOBBY = "https://www.draftkings.com/lobby/getcontests?sport=NBA"
CSV_URL = "https://www.draftkings.com/lineup/getavailableplayerscsv"
BLOCKED_MSG = ("DraftKings blocked the automatic NBA salary download (HTTP 403). Export the salary CSV from a "
               "DraftKings NBA contest and use 'Import DK salaries' on the Rankings page.")
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
ET = ZoneInfo("America/New_York")
CLASSIC = 70  # DK NBA Classic ContestTypeId
_INFO = re.compile(r"(\w+)@(\w+)\s+(\d\d/\d\d/\d{4})\s+(\d\d:\d\d[AP]M)")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_csv(text: str) -> List[dict]:
    """Rows of a DK NBA salary CSV (plain download or lineup-template layout). ValueError if not a DK file."""
    rows = []
    for r in _parse_export(text.lstrip("\ufeff")):
        team = norm_team(r.get("TeamAbbrev", "")) or r.get("TeamAbbrev", "")
        opp = game_id = game_day = tip = None
        m = _INFO.search(r.get("Game Info") or "")
        if m:
            away = norm_team(m.group(1)) or m.group(1).upper()
            home = norm_team(m.group(2)) or m.group(2).upper()
            tipdt = datetime.strptime(m.group(3) + " " + m.group(4), "%m/%d/%Y %I:%M%p").replace(tzinfo=ET)
            game_day = tipdt.date().isoformat()
            tip = _iso(tipdt)
            game_id = "%s_%s_%s" % (game_day, away, home)
            opp = home if team == away else away
        avg = r.get("AvgPointsPerGame")
        rows.append({
            "dk_player_id": int(r["ID"]), "name": r.get("Name") or r.get("Name + ID", ""),
            "position": r.get("Position", ""), "roster_positions": r.get("Roster Position", ""),
            "salary": int(r["Salary"]), "team": team, "opp": opp, "game_id": game_id,
            "game_day": game_day, "tip_utc": tip,
            "dk_avg_pts": float(avg) if avg else None, "dk_status": r.get("Status") or ""})
    return rows


def classic_groups(lobby: dict, game_day) -> List[dict]:
    """Classic draft groups whose ET start date is game_day (a 'YYYY-MM-DD' string or a date)."""
    day = game_day if isinstance(game_day, str) else game_day.isoformat()
    out = []
    for g in lobby.get("DraftGroups", []):
        if g.get("ContestTypeId") != CLASSIC or (g.get("StartDateEst") or "")[:10] != day:
            continue
        label = re.sub(r"[\s()]", "", g.get("ContestStartTimeSuffix") or "") or "Main"
        out.append({"draft_group_id": g["DraftGroupId"], "label": label, "games": g.get("GameCount"),
                    "start_utc": (g.get("StartDate") or "")[:19] + "Z"})
    return sorted(out, key=lambda g: (g["start_utc"], g["draft_group_id"]))


def store_slate(con, draft_group_id: int, label: str, source: str, rows: List[dict],
                now: Optional[datetime] = None) -> int:
    """Replace a slate's salaries unless it already has rows and its first game has tipped (keep rule)."""
    now = now or datetime.now(timezone.utc)
    have = con.execute("SELECT MIN(tip_utc) FROM dk_salaries WHERE draft_group_id=?", (draft_group_id,)).fetchone()
    exists = con.execute("SELECT COUNT(*) FROM dk_salaries WHERE draft_group_id=?", (draft_group_id,)).fetchone()[0]
    if exists and have[0] and have[0] <= _iso(now):
        return 0
    if not rows:
        return 0
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    days = Counter(r["game_day"] for r in rows if r["game_day"])
    game_day = days.most_common(1)[0][0] if days else now.astimezone(ET).date().isoformat()
    tips = [r["tip_utc"] for r in rows if r["tip_utc"]]
    games = len({r["game_id"] for r in rows if r["game_id"]})
    with con:
        con.execute("DELETE FROM dk_salaries WHERE draft_group_id=?", (draft_group_id,))
        con.executemany(
            "INSERT INTO dk_salaries (draft_group_id, dk_player_id, player_id, name, position, roster_positions,"
            " salary, team, opp, game_id, game_day, tip_utc, dk_avg_pts, dk_status, fetched_at)"
            " VALUES (?,?,NULL,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(draft_group_id, r["dk_player_id"], r["name"], r["position"], r["roster_positions"], r["salary"],
              r["team"], r["opp"], r["game_id"], r["game_day"], r["tip_utc"], r["dk_avg_pts"], r["dk_status"],
              stamp) for r in rows])
        con.execute(
            "INSERT INTO dk_slates (draft_group_id, game_day, label, source, games, start_utc, fetched_at)"
            " VALUES (?,?,?,?,?,?,?) ON CONFLICT(draft_group_id) DO UPDATE SET game_day=excluded.game_day,"
            " label=excluded.label, source=excluded.source, games=excluded.games,"
            " start_utc=excluded.start_utc, fetched_at=excluded.fetched_at",
            (draft_group_id, game_day, label, source, games, min(tips) if tips else None, stamp))
    return len(rows)


def match_players(con, game_day: Optional[str] = None) -> int:
    """Fill dk_salaries.player_id for the day (None = every stored day, so names a past slate could not match are
    picked up once they can be): alias ('dk', 'search_name|TEAM'); same name and team; the one player with that
    name; else DK's other first name for him (_other_first_name). No alias rows are written.
    Returns rows newly matched."""
    where, args = ("game_day=? AND ", (game_day,)) if game_day else ("", ())
    todo = con.execute("SELECT draft_group_id, dk_player_id, name, team FROM dk_salaries"
                       " WHERE " + where + "player_id IS NULL", args).fetchall()
    if not todo:
        return 0
    by_name = {}  # type: dict
    by_team = {}  # type: dict
    for pid, name, sn, team in con.execute("SELECT player_id, full_name, search_name, team FROM players"):
        by_name.setdefault(sn, []).append((pid, team))
        by_team.setdefault(team, []).append((pid, name))
    aliases = {k: v for k, v in con.execute("SELECT source_key, player_id FROM player_aliases WHERE source='dk'")}
    taken = {}  # type: dict  # draft group -> player ids its DK rows already have
    for gid, pid in con.execute("SELECT draft_group_id, player_id FROM dk_salaries WHERE player_id IS NOT NULL"):
        taken.setdefault(gid, set()).add(pid)
    picks, left = [], []
    for gid, dkid, name, team in todo:
        sn = search_name(name)
        pick = aliases.get("%s|%s" % (sn, team))
        if not pick:
            cands = by_name.get(sn, [])
            same = [p for p, t in cands if t == team]
            pick = same[0] if len(same) == 1 else (cands[0][0] if len(cands) == 1 else None)
        if pick:
            picks.append((pick, gid, dkid))
            taken.setdefault(gid, set()).add(pick)
        elif sn not in by_name:
            left.append((gid, dkid, name, team))
    for gid, dkid, name, team in left:   # after every exact match, so nobody's own row can be taken
        free = [(p, n) for p, n in by_team.get(team, []) if p not in taken.get(gid, set())]
        pick = _other_first_name(name, free)
        if pick:
            picks.append((pick, gid, dkid))
            taken.setdefault(gid, set()).add(pick)
    with con:
        con.executemany("UPDATE dk_salaries SET player_id=? WHERE draft_group_id=? AND dk_player_id=?", picks)
    return len(picks)


def _other_first_name(name: str, teammates: List[tuple]) -> Optional[str]:
    """DK and Sleeper sometimes use different first names ('Alexandre Sarr' / 'Alex Sarr', 'EJ' / 'Elijah'
    Harkless, 'Gregory' / 'GG' Jackson). The one free player on the same team with the same last name and first
    initial, else None. teammates = [(player_id, full_name)] not yet matched on that slate."""
    toks = _tokens(name)
    if len(toks) < 2:
        return None
    hits = []
    for pid, full in teammates:
        t = _tokens(full)
        if len(t) >= 2 and t[1:] == toks[1:] and t[0][0] == toks[0][0]:
            hits.append(pid)
    return hits[0] if len(hits) == 1 else None


def _slate_day(con, gid: int) -> str:
    return con.execute("SELECT game_day FROM dk_slates WHERE draft_group_id=?", (gid,)).fetchone()[0]


def unmatched(con, game_day: str) -> List[dict]:
    return [{"name": r[0], "team": r[1]} for r in con.execute(
        "SELECT name, team, MAX(salary) AS s FROM dk_salaries WHERE game_day=? AND player_id IS NULL"
        " GROUP BY name, team ORDER BY s DESC, name", (game_day,))]


def import_salary_csv(con, csv_text: str, label: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Load a DK-exported salary CSV. Same player set as a stored slate -> that slate; else a synthetic
    negative draft group id hashed from the sorted player ids."""
    rows = parse_csv(csv_text)
    if not rows:
        raise ValueError("no player rows found in the salary CSV")
    if not any(r["game_day"] for r in rows):
        raise ValueError("no game dates found in the salary CSV (Game Info column)")
    ids = sorted(r["dk_player_id"] for r in rows)
    stored = {}  # type: dict
    for gid, dkid in con.execute("SELECT draft_group_id, dk_player_id FROM dk_salaries"):
        stored.setdefault(gid, set()).add(dkid)
    same = [g for g, s in stored.items() if s == set(ids)]
    games = len({r["game_id"] for r in rows if r["game_id"]})
    if same:
        gid = sorted(same)[0]
        lab, source = con.execute("SELECT label, source FROM dk_slates WHERE draft_group_id=?", (gid,)).fetchone()
    else:
        gid = -(int(hashlib.sha1(",".join(map(str, ids)).encode()).hexdigest()[:8], 16) % (2 ** 31 - 1) + 1)
        lab, source = label or "Imported (%d games)" % games, "import"
    stored_n = store_slate(con, gid, lab, source, rows, now=now)
    match_players(con, _slate_day(con, gid))
    d = RAW / "dk_nba"
    d.mkdir(parents=True, exist_ok=True)
    (d / ("import_%d.csv" % abs(gid))).write_text(csv_text, encoding="utf-8")
    s = con.execute("SELECT game_day, label FROM dk_slates WHERE draft_group_id=?", (gid,)).fetchone()
    matched = con.execute("SELECT COUNT(*) FROM dk_salaries WHERE draft_group_id=? AND player_id IS NOT NULL",
                          (gid,)).fetchone()[0]
    return {"draft_group_id": gid, "game_day": s[0], "label": s[1], "rows": len(rows), "games": games,
            "matched": matched, "kept": stored_n == 0}


# --- fetch (Swish)
class DraftKingsBlocked(RuntimeError):
    pass


def _get(url: str, params: Optional[dict] = None):
    r = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    if r.status_code in (403, 429):
        raise DraftKingsBlocked(BLOCKED_MSG)  # ADR 0006: respect the block, no retries
    r.raise_for_status()
    return r


def fetch(con, game_day: str, now: Optional[datetime] = None, pace: float = 1.0) -> dict:
    """Lobby -> every Classic slate of the game day -> salary CSVs -> stored and matched."""
    now = now or datetime.now(timezone.utc)
    d = RAW / "dk_nba"
    d.mkdir(parents=True, exist_ok=True)
    lr = _get(LOBBY)
    with gzip.open(d / ("lobby_%s.json.gz" % game_day.replace("-", "")), "wb") as f:
        f.write(lr.content)
    slates, rows_n, kept, skipped, first = 0, 0, [], [], True
    try:
        for g in classic_groups(lr.json(), game_day):
            gid = g["draft_group_id"]
            have = con.execute("SELECT MIN(tip_utc) FROM dk_salaries WHERE draft_group_id=?", (gid,)).fetchone()[0]
            known = con.execute("SELECT 1 FROM dk_slates WHERE draft_group_id=?", (gid,)).fetchone()
            if known and have and have <= _iso(now):
                kept.append(gid)
                slates += 1
                continue
            if not first:
                time.sleep(pace)
            first = False
            cr = _get(CSV_URL, {"contestTypeId": CLASSIC, "draftGroupId": gid})
            (d / ("dk_%d.csv" % gid)).write_bytes(cr.content)
            try:
                rows = parse_csv(cr.text)
            except ValueError:  # not a DK CSV (e.g. an HTML page served with 200)
                rows = []
            if not rows:
                skipped.append(gid)
                continue
            twin = _import_twin(con, gid, rows)
            if twin is not None:
                tip = con.execute("SELECT MIN(tip_utc) FROM dk_salaries WHERE draft_group_id=?", (twin,)).fetchone()[0]
                if tip and tip <= _iso(now):  # locked import stays; its lobby twin is not stored
                    kept.append(gid)
                    slates += 1
                    continue
                with con:
                    con.execute("DELETE FROM dk_salaries WHERE draft_group_id=?", (twin,))
                    con.execute("DELETE FROM dk_slates WHERE draft_group_id=?", (twin,))
            rows_n += store_slate(con, gid, g["label"], "lobby", rows, now=now)
            slates += 1
    finally:
        matched = match_players(con)  # also after a block: slates stored so far get matched
    return {"slates": slates, "rows": rows_n, "kept": kept, "skipped": skipped, "matched": matched,
            "unmatched": len(unmatched(con, game_day))}


def _import_twin(con, gid: int, rows: List[dict]) -> Optional[int]:
    """Id of a manually imported slate (negative id) holding exactly these players, else None."""
    ids = {r["dk_player_id"] for r in rows}
    stored = {}  # type: dict
    for g, dkid in con.execute("SELECT draft_group_id, dk_player_id FROM dk_salaries WHERE draft_group_id<0"):
        stored.setdefault(g, set()).add(dkid)
    same = sorted(g for g, v in stored.items() if v == ids)
    return same[0] if same else None


def main(argv=None) -> int:
    from fp import nba_db
    ap = argparse.ArgumentParser(description="DK NBA salaries and slates")
    ap.add_argument("--game-day")
    ap.add_argument("--import", dest="import_file")
    ap.add_argument("--label")
    a = ap.parse_args(argv)
    con = nba_db.connect()
    try:
        if a.import_file:
            print(import_salary_csv(con, Path(a.import_file).read_text(encoding="utf-8-sig"), a.label))
        else:
            print(fetch(con, a.game_day or nba_db.default_game_day(con)))
    except DraftKingsBlocked as e:
        print(e)
        return 1
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
