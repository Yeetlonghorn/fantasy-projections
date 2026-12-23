"""RotoWire NFL player props + game lines.

Props page embeds one `data: [...]` JSON array per market; every row carries ALL books
(`{book}_{mkt}` = line, `{book}_{mkt}Over/Under` = prices; anytd: `{book}_anytd` is the yes price).
The `book=` URL param does not change the data, so one fetch gets every book.
Game lines come from /betting/nfl/tables/nfl-games-by-market.php?week=N (2 rows per game, one per team).
Raw responses are saved under data/raw/rotowire/, overwritten per week; every response is also kept there under
history/ (fp.ingest.price_history).

CLI: python -m fp.ingest.rotowire --season 2026 --week 13
"""
from __future__ import annotations
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests

from fp.db import connect
from fp.ingest import price_history
from fp.ingest.sites import ONE_REQUEST
from fp.teams import norm_team

BASE = "https://www.rotowire.com"
PROPS_URL = BASE + "/betting/nfl/player-props.php"
GAMES_URL = BASE + "/betting/nfl/tables/nfl-games-by-market.php"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "rotowire"

# RotoWire market suffix -> canonical market. Others (first/last TD, longrush...) ignored.
MARKET_MAP = {
    "anytd": "anytime_td", "comp": "pass_cmp", "passatt": "pass_att", "passyds": "pass_yds",
    "passtd": "pass_tds", "intsthrown": "pass_int", "recs": "rec", "recyds": "rec_yds",
    "rushyds": "rush_yds", "rushrec": "rush_rec_yds",
    # kickers / IDP (O/U style). RotoWire keys: fgm, xpm, kickpts, tackle (solo+assist), solo, assist.
    "fgm": "fg_made", "xpm": "xp_made", "kickpts": "kicking_pts",
    "tackle": "tackles", "solo": "tackles_solo", "assist": "tackle_assists",
    # defender sacks (DST sacks, ADR 0022). FanDuel/DK also quote a yes-only "to record a sack" as line 0.25.
    "sack": "def_sacks",
}
# Markets stored here but not (yet) in fp.markets.MARKETS (CEO-approved extras).
EXTRA_MARKETS = ["tackles_solo", "tackle_assists", "def_sacks"]
_KEY = re.compile(r"^([a-z0-9]+)_([a-z]+?)(Over|Under)?$")
_DEC = json.JSONDecoder()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def period(season: int, week: int) -> str:
    """The week's folder in the price history."""
    return f"{season}_{week:02d}"


def _get(url: str, name: str, **params) -> str:
    with ONE_REQUEST["rotowire"]:
        r = requests.get(url, params=params or None, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / name).write_bytes(r.content)
    return r.text


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _price(v):
    f = _num(v)
    return None if f is None else int(round(f))


def parse_props(html: str, season: int, week: int, fetched_at: str) -> list[tuple]:
    """Return rows for the props table (without duplicates)."""
    out, seen = [], set()
    for m in re.finditer(r"data:\s*\[", html):
        try:
            arr, _ = _DEC.raw_decode(html[m.end() - 1:])
        except ValueError:
            continue
        for r in arr:
            if not isinstance(r, dict) or not r.get("name") or not r.get("team"):
                continue
            team = norm_team(r["team"])
            opp_raw = r.get("opp") or ""
            opp = norm_team(opp_raw.lstrip("@").strip())
            gid = None
            if team and opp:
                away, home = (team, opp) if opp_raw.startswith("@") else (opp, team)
                gid = f"{season}_{week:02d}_{away}_{home}"
            for key, val in r.items():
                km = _KEY.match(key)
                if not km or km.group(3):
                    continue
                book, mk = km.group(1), km.group(2)
                market = MARKET_MAP.get(mk)
                if not market or val is None:
                    continue
                if market == "anytime_td":
                    line, over, under = 0.5, _price(val), _price(r.get(f"{book}_{mk}Under"))
                    if over is None:
                        continue
                else:
                    line = _num(val)
                    over, under = _price(r.get(f"{book}_{mk}Over")), _price(r.get(f"{book}_{mk}Under"))
                    if line is None or (over is None and under is None):
                        continue
                    if market == "def_sacks" and line < 0.5:  # yes-only "records a sack": P(>= 1) = over 0.5
                        line = 0.5
                k = (r["name"], team, market, book, line)
                if k in seen:
                    continue
                seen.add(k)
                out.append((fetched_at, season, week, gid, None, r["name"], team, market, book, line, over, under))
    return out


def parse_game_lines(rows: list[dict], season: int, week: int, fetched_at: str) -> list[tuple]:
    """rows: RotoWire games-by-market JSON (two rows per game: homeAway 'away'/'home')."""
    games: dict[str, dict] = {}
    for r in rows:
        games.setdefault(r["gameID"], {})[r.get("homeAway")] = r
    out, seen = [], set()
    for g in games.values():
        a, h = g.get("away"), g.get("home")
        if not a or not h:
            continue
        away, home = norm_team(a["abbr"]), norm_team(h["abbr"])
        if not away or not home:
            continue
        gid = f"{season}_{week:02d}_{away}_{home}"
        books = {m.group(1) for k in h if (m := re.match(r"^([a-z0-9]+)_moneyline$", k))} - {"best"}
        for b in sorted(books):
            vals = dict(
                spread_home=_num(h.get(f"{b}_spread")), sph=_price(h.get(f"{b}_spreadML")),
                spa=_price(a.get(f"{b}_spreadML")),
                total=_num(a.get(f"{b}_ou")) or _num(h.get(f"{b}_ou")),
                # away row carries the Over price, home row the Under price
                over=_price(a.get(f"{b}_ouML")), under=_price(h.get(f"{b}_ouML")),
                hml=_price(h.get(f"{b}_moneyline")), aml=_price(a.get(f"{b}_moneyline")),
            )
            if all(v is None for v in (vals["spread_home"], vals["total"], vals["hml"], vals["aml"])):
                continue
            if (gid, b) in seen:
                continue
            seen.add((gid, b))
            out.append((gid, b, fetched_at, vals["spread_home"], vals["sph"], vals["spa"],
                        vals["total"], vals["over"], vals["under"], vals["hml"], vals["aml"]))
    return out


def parse_team_totals(rows: list[dict], season: int, week: int, fetched_at: str) -> list[tuple]:
    """Per-team total points lines from the games-by-market JSON (one row per team per book)."""
    games: dict[str, dict] = {}
    for r in rows:
        games.setdefault(r["gameID"], {})[r.get("homeAway")] = r
    out = []
    for g in games.values():
        a, h = g.get("away"), g.get("home")
        if not a or not h:
            continue
        away, home = norm_team(a["abbr"]), norm_team(h["abbr"])
        if not away or not home:
            continue
        gid = f"{season}_{week:02d}_{away}_{home}"
        for r, team in ((a, away), (h, home)):
            books = {m.group(1) for k in r if (m := re.match(r"^([a-z0-9]+)_moneyline$", k))} - {"best"}
            for b in sorted(books):
                line = _num(r.get(f"{b}_teamTotalOver"))
                if line is None:
                    continue
                out.append((gid, team, b, fetched_at, line,
                            _price(r.get(f"{b}_teamTotalOverML")), _price(r.get(f"{b}_teamTotalUnderML"))))
    return out


def _utc(v) -> Optional[datetime]:
    """Parse an ISO-8601 string to an aware UTC datetime (naive = UTC); None if empty/unparseable."""
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def _started_games(con, old_ids, new_ids, now: Optional[datetime]) -> set:
    """Game ids whose rows must be kept. Started = games.kickoff_utc <= now; if the game has no
    kickoff in `games`, started = it had rows before but is absent from the new RotoWire data."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    started = set()
    for gid in old_ids:
        if gid is None:
            continue
        r = con.execute("SELECT kickoff_utc FROM games WHERE game_id=?", (gid,)).fetchone()
        ko = _utc(r[0]) if r else None
        if ko is not None:
            if ko <= now:
                started.add(gid)
        elif gid not in new_ids:
            started.add(gid)
    return started


def _delete_unstarted(con, table: str, where: str, args: tuple, started: set) -> None:
    keep = sorted(started)
    sql = f"DELETE FROM {table} WHERE {where}"
    if keep:
        sql += " AND (game_id IS NULL OR game_id NOT IN (%s))" % ",".join("?" * len(keep))
    con.execute(sql, args + tuple(keep))


def store_props(con, rows: list, season: int, week: int, now: Optional[datetime] = None) -> int:
    """Replace this week's props for games that have not started; started games keep their rows."""
    where, args = "season=? AND week=?", (season, week)
    old = {r[0] for r in con.execute(f"SELECT DISTINCT game_id FROM props WHERE {where}", args)}
    started = _started_games(con, old, {r[3] for r in rows}, now)
    rows = [r for r in rows if r[3] not in started]
    with con:
        _delete_unstarted(con, "props", where, args, started)
        con.executemany(
            "INSERT INTO props (fetched_at, season, week, game_id, player_id, raw_name, team, market,"
            " book, line, over_price, under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def store_game_lines(con, rows: list, totals: list, season: int, week: int,
                     now: Optional[datetime] = None) -> int:
    """Same per-game rule for game_lines and team_totals."""
    where, args = "game_id LIKE ?", (f"{season}_{week:02d}_%",)
    new = {r[0] for r in rows}
    with con:
        for table, trows in (("game_lines", rows), ("team_totals", totals)):
            old = {r[0] for r in con.execute(f"SELECT DISTINCT game_id FROM {table} WHERE {where}", args)}
            started = _started_games(con, old, new, now)
            _delete_unstarted(con, table, where, args, started)
            trows = [r for r in trows if r[0] not in started]
            if table == "game_lines":
                con.executemany(
                    "INSERT INTO game_lines (game_id, book, fetched_at, spread_home, spread_home_price,"
                    " spread_away_price, total, over_price, under_price, home_ml, away_ml)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)", trows)
            else:
                con.executemany(
                    "INSERT INTO team_totals (game_id, team, book, fetched_at, line, over_price, under_price)"
                    " VALUES (?,?,?,?,?,?,?)", trows)
            if table == "game_lines":
                n = len(trows)
    return n


def download_props(season: int, week: int) -> list:
    html = _get(PROPS_URL, f"pp_w{week}.html")
    price_history.keep(RAW, period(season, week), "props", html)
    return parse_props(html, season, week, _now())


def save_props(con, rows: list, season: int, week: int, now: Optional[datetime] = None) -> int:
    """store_props, except that an empty page leaves the stored props alone."""
    return store_props(con, rows, season, week, now) if rows else 0


def fetch_props(con, season: int, week: int, now: Optional[datetime] = None) -> int:
    return save_props(con, download_props(season, week), season, week, now)


def parse_games_page(data: list[dict], season: int, week: int, fetched_at: str) -> tuple:
    """(game_lines rows, team_totals rows); no totals are read from a page without game lines."""
    rows = parse_game_lines(data, season, week, fetched_at)
    return rows, parse_team_totals(data, season, week, fetched_at) if rows else []


def download_game_lines(season: int, week: int) -> tuple:
    """(game_lines rows, team_totals rows)"""
    text = _get(GAMES_URL, f"games_w{week}.json", week=week)
    price_history.keep(RAW, period(season, week), "games", text)
    return parse_games_page(json.loads(text), season, week, _now())


def save_game_lines(con, got: tuple, season: int, week: int, now: Optional[datetime] = None) -> int:
    """store_game_lines, except that an empty table leaves the stored lines alone."""
    rows, totals = got
    return store_game_lines(con, rows, totals, season, week, now) if rows else 0


def fetch_game_lines(con, season: int, week: int, now: Optional[datetime] = None) -> int:
    return save_game_lines(con, download_game_lines(season, week), season, week, now)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--week", type=int, required=True)
    a = ap.parse_args()
    con = connect()
    print("props rows:", fetch_props(con, a.season, a.week))
    print("game_lines rows:", fetch_game_lines(con, a.season, a.week))


if __name__ == "__main__":
    main()
