"""RotoWire NBA starting lineups and injury tags (ticket #7).

One page (https://www.rotowire.com/basketball/nba-lineups.php) shows today's games: per team a card with the five
starters, then a "MAY NOT PLAY" list; each player carries an injury tag (Out, OFS, Doubt, Ques, Prob) and a play
probability class. Tomorrow's page is for RotoWire subscribers only and is never requested. The page's own day
(its "Starting lineups for <date>" title) names the rows and the raw file.
Raw pages are saved gzip-compressed under data/raw/rotowire_nba/lineups_{day}.html.gz.
Keep rule (same as props): a re-fetch replaces the rows of games that have not tipped; tipped games keep their last
pre-tip rows forever, and a first fetch after tip stores nothing for that game.

CLI: python -m fp.ingest.nba_lineups [--file FILE]
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

from fp import nba_db
from fp.ingest import nba_rotowire as rw
from fp.ingest.sites import ONE_REQUEST
from fp.names import search_name
from fp.nba_status import today_et
from fp.nba_teams import norm_team

URL = "https://www.rotowire.com/basketball/nba-lineups.php"
_TITLE = re.compile(r"Starting lineups for\s+([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})")
_PCT = re.compile(r"is-pct-play-(\d+)")
_SID = re.compile(r"(\d+)/?$")


def _cls(tag) -> List[str]:
    return tag.get("class") or []


def _day(text: str) -> Optional[str]:
    m = _TITLE.search(text)
    if not m:
        return None
    try:
        return datetime.strptime("%s %s %s" % m.groups(), "%B %d %Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _status(li) -> Optional[str]:
    for c in _cls(li):
        if c.startswith("is-"):
            return "confirmed" if c == "is-confirmed" else c[3:].lower()
    return None


def _team_rows(ul, team: str, opp: str, home: bool) -> List[dict]:
    lineup = None  # type: Optional[str]
    seen = {}  # type: Dict[str, dict]
    starters = True
    for li in ul.find_all("li", recursive=False):
        c = _cls(li)
        if "lineup__status" in c:
            lineup = _status(li)
        elif "lineup__title" in c:
            starters = False
        elif "lineup__player" in c:
            a = li.find("a")
            if a is None:
                continue
            m = _SID.search(a.get("href") or "")
            name = (a.get("title") or a.get_text()).strip()
            if not m or not name:
                continue
            pos = li.find(class_="lineup__pos")
            inj = li.find(class_="lineup__inj")
            pm = _PCT.search(" ".join(c))
            row = {"team": team, "opp": opp, "home": home, "raw_name": name, "source_id": m.group(1),
                   "position": pos.get_text(strip=True) if pos else None, "starter": 1 if starters else 0,
                   "lineup": lineup, "injury": (inj.get_text(strip=True) or None) if inj else None,
                   "play_pct": int(pm.group(1)) if pm else None}
            old = seen.get(row["source_id"])
            if old is None:
                seen[row["source_id"]] = row
            else:  # starter also in the may-not-play list: one row, starter if any, the non-empty tag
                old["starter"] = max(old["starter"], row["starter"])
                if not old["injury"]:
                    old["injury"] = row["injury"]
                    old["play_pct"] = row["play_pct"]
    for r in seen.values():
        r["lineup"] = lineup if r["lineup"] is None else r["lineup"]
    return list(seen.values())


def parse_lineups(html: str) -> Tuple[Optional[str], List[dict]]:
    """(game_day 'YYYY-MM-DD' or None, rows). Rows: team, opp, home, raw_name, source_id, position, starter,
    lineup, injury, play_pct."""
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(class_="lineups") is None:
        raise ValueError("RotoWire lineups page: layout not recognized")
    day = _day(soup.get_text(" ", strip=True))
    rows = []  # type: List[dict]
    for g in soup.find_all("div", class_="lineup"):
        c = _cls(g)
        if "is-nba" not in c or "is-tools" in c or "is-ad" in c:
            continue
        abbr = [norm_team(a.get_text(strip=True)) for a in g.find_all(class_="lineup__abbr")]
        visit, home = g.find("ul", class_="is-visit"), g.find("ul", class_="is-home")
        if len(abbr) < 2 or not abbr[0] or not abbr[1] or visit is None or home is None:
            continue
        rows += _team_rows(visit, abbr[0], abbr[1], False)
        rows += _team_rows(home, abbr[1], abbr[0], True)
    return day, rows


# ---- storage (per-game keep rule) ------------------------------------------------------------

_COLS = ("fetched_at, game_day, game_id, team, player_id, source_id, raw_name, position, starter, lineup, injury,"
         " play_pct")


def store_lineups(con, game_day: str, rows: List[dict], now: Optional[datetime] = None) -> int:
    """Replace the day's lineups for games that have not tipped. Returns rows inserted."""
    fetched = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    out = []
    for r in rows:
        away, home = (r["opp"], r["team"]) if r["home"] else (r["team"], r["opp"])
        out.append((fetched, game_day, "%s_%s_%s" % (game_day, away, home), r["team"], None, r["source_id"],
                    r["raw_name"], r["position"], r["starter"], r["lineup"], r["injury"], r["play_pct"]))
    where, args = "game_day=?", (game_day,)
    old = {x[0] for x in con.execute("SELECT DISTINCT game_id FROM lineups WHERE " + where, args)}
    tipped = rw._tipped_games(con, old, {x[2] for x in out}, now)
    out = [x for x in out if x[2] not in tipped]
    with con:
        rw._delete_untipped(con, "lineups", where, args, tipped)
        con.executemany("INSERT INTO lineups (%s) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)" % _COLS, out)
    return len(out)


# ---- player matching -------------------------------------------------------------------------

def match_players(con, game_day: str) -> int:
    """Fill lineups.player_id for the day. Order: alias ('rotowire', id; shared with props); same search_name and
    team; the one player with that search_name. Saves the alias. Returns rows newly matched."""
    where = "game_day=? AND player_id IS NULL"
    before = con.execute("SELECT COUNT(*) FROM lineups WHERE " + where, (game_day,)).fetchone()[0]
    if not before:
        return 0
    by_name = {}  # type: Dict[str, list]
    for pid, sn, team in con.execute("SELECT player_id, search_name, team FROM players"):
        by_name.setdefault(sn, []).append((pid, team))
    aliases = {k: v for k, v in con.execute("SELECT source_key, player_id FROM player_aliases WHERE source='rotowire'")}
    new, seen = [], set()
    for sid, name, team in con.execute(
            "SELECT DISTINCT source_id, raw_name, team FROM lineups WHERE " + where, (game_day,)).fetchall():
        if not sid or sid in aliases or sid in seen:
            continue
        cands = by_name.get(search_name(name), [])
        same = [p for p, t in cands if t == team]
        pick = same[0] if len(same) == 1 else (cands[0][0] if len(cands) == 1 else None)
        if pick:
            seen.add(sid)
            new.append(("rotowire", sid, pick))
    with con:
        con.executemany("INSERT OR IGNORE INTO player_aliases (source, source_key, player_id) VALUES (?,?,?)", new)
        con.execute(
            "UPDATE lineups SET player_id=(SELECT player_id FROM player_aliases WHERE source='rotowire'"
            " AND source_key=lineups.source_id) WHERE " + where + " AND EXISTS (SELECT 1 FROM player_aliases"
            " WHERE source='rotowire' AND source_key=lineups.source_id)", (game_day,))
    return before - con.execute("SELECT COUNT(*) FROM lineups WHERE " + where, (game_day,)).fetchone()[0]


def unmatched(con, game_day: str) -> List[dict]:
    return [{"name": r[0], "team": r[1], "rows": r[2]} for r in con.execute(
        "SELECT raw_name, team, COUNT(*) AS n FROM lineups WHERE game_day=? AND player_id IS NULL"
        " GROUP BY raw_name, team ORDER BY n DESC, raw_name", (game_day,))]


# ---- drivers ---------------------------------------------------------------------------------

def out_players(con, game_day: str) -> List[dict]:
    """Stored rows tagged Out or OFS for the day (team, raw_name, injury)."""
    return [{"team": r[0], "raw_name": r[1], "injury": r[2]} for r in con.execute(
        "SELECT team, raw_name, injury FROM lineups WHERE game_day=? AND lower(injury) IN ('out', 'ofs')"
        " ORDER BY game_id, team, rowid", (game_day,))]


def save(con, html: str, asked: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Parse and store one lineups page."""
    day, rows = parse_lineups(html)
    if not day:  # never guess the day: nothing is stored
        return {"day": None, "rows": 0, "matched": 0, "unmatched": [], "out": 0,
                "note": "RotoWire lineups page day could not be read; nothing stored"}
    n = store_lineups(con, day, rows, now)
    matched = match_players(con, day)
    out = {"day": day, "rows": n, "matched": matched, "unmatched": unmatched(con, day),
           "out": len(out_players(con, day))}
    if asked and asked != day:
        out["note"] = "RotoWire's lineups page is for %s, not %s" % (day, asked)
    return out


def _page_day(html: str) -> Optional[str]:
    return _day(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))


def download() -> str:
    """GET today's lineups page (the only page requested; tomorrow's is subscriber-only)."""
    with ONE_REQUEST["rotowire"]:
        r = requests.get(URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    code = getattr(r, "status_code", 200)
    if code in (403, 429):
        raise RuntimeError(
            "RotoWire blocked automated access (HTTP %d); import a saved page with python -m "
            "fp.ingest.nba_lineups --file FILE (ADR 0006)" % code)
    r.raise_for_status()
    html = r.text
    rw._save_raw("lineups_%s.html.gz" % (_page_day(html) or today_et()),
                 html)
    return html


def fetch(con, game_day: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    return save(con, download(), game_day, now)


def import_file(con, path, now: Optional[datetime] = None) -> dict:
    return save(con, rw._read(path), None, now)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file")
    a = ap.parse_args()
    con = nba_db.connect()
    out = import_file(con, a.file) if a.file else fetch(con)
    un = out.pop("unmatched")
    outs = out_players(con, out["day"])
    print(out, "unmatched:", len(un))
    for u in un[:30]:
        print("  unmatched:", u["name"], u["team"], u["rows"])
    for r in outs:
        print("  out:", r["team"], r["raw_name"], r["injury"])


if __name__ == "__main__":
    main()
