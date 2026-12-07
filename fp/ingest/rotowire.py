"""RotoWire NFL player props + game lines.

Props page embeds one `data: [...]` JSON array per market; every row carries ALL books
(`{book}_{mkt}` = line, `{book}_{mkt}Over/Under` = prices; anytd: `{book}_anytd` is the yes price).
The `book=` URL param does not change the data, so one fetch gets every book.
Game lines come from /betting/nfl/tables/nfl-games-by-market.php?week=N (2 rows per game, one per team).

CLI: python -m fp.ingest.rotowire --season 2026 --week 13
"""
from __future__ import annotations
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

from fp.db import connect
from fp.teams import norm_team

BASE = "https://www.rotowire.com"
PROPS_URL = BASE + "/betting/nfl/player-props.php"
GAMES_URL = BASE + "/betting/nfl/tables/nfl-games-by-market.php"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "rotowire"

# RotoWire market suffix -> canonical market. Others (first/last TD, sacks, longrush...) ignored.
MARKET_MAP = {
    "anytd": "anytime_td", "comp": "pass_cmp", "passatt": "pass_att", "passyds": "pass_yds",
    "passtd": "pass_tds", "intsthrown": "pass_int", "recs": "rec", "recyds": "rec_yds",
    "rushyds": "rush_yds", "rushrec": "rush_rec_yds",
    # kickers / IDP (O/U style). RotoWire keys: fgm, xpm, kickpts, tackle (solo+assist), solo, assist.
    "fgm": "fg_made", "xpm": "xp_made", "kickpts": "kicking_pts",
    "tackle": "tackles", "solo": "tackles_solo", "assist": "tackle_assists",
}
# Markets stored here but not (yet) in fp.markets.MARKETS (CEO-approved extras).
EXTRA_MARKETS = ["tackles_solo", "tackle_assists"]
_KEY = re.compile(r"^([a-z0-9]+)_([a-z]+?)(Over|Under)?$")
_DEC = json.JSONDecoder()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get(url: str, name: str, **params) -> str:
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


def fetch_props(con, season: int, week: int) -> int:
    html = _get(PROPS_URL, f"pp_w{week}.html")
    rows = parse_props(html, season, week, _now())
    if not rows:
        return 0
    with con:
        con.execute("DELETE FROM props WHERE season=? AND week=?", (season, week))
        con.executemany("INSERT INTO props VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def fetch_game_lines(con, season: int, week: int) -> int:
    _get(GAMES_URL, f"games_w{week}.json", week=week)
    data = json.loads((RAW / f"games_w{week}.json").read_text())
    rows = parse_game_lines(data, season, week, _now())
    if not rows:
        return 0
    with con:
        con.execute("DELETE FROM game_lines WHERE game_id LIKE ?", (f"{season}_{week:02d}_%",))
        con.executemany("INSERT INTO game_lines VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        tt = parse_team_totals(data, season, week, rows[0][2])
        con.execute("DELETE FROM team_totals WHERE game_id LIKE ?", (f"{season}_{week:02d}_%",))
        con.executemany("INSERT INTO team_totals VALUES (?,?,?,?,?,?,?)", tt)
    return len(rows)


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
