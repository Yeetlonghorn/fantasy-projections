"""RotoWire NBA player props + game lines (ticket #4).

Props page embeds one `data: [...]` JSON array per market table plus an all-market overview table; every row
carries all books (`{book}_{mkt}` line, `{book}_{mkt}Over/Under` prices). Game lines come from the
games-by-market JSON (2 rows per game, one per team). Both endpoints return the current slate (no params).
Raw responses are saved gzip-compressed under data/raw/rotowire_nba/, overwritten per game day; every response is also
kept there under history/ (fp.ingest.price_history).
Keep rule (nba-plan): a game that has tipped never loses rows; only untipped games are replaced, except that a
player whose props vanish from a game still on the page keeps his rows with props.pulled_at set (#7).

CLI: python -m fp.ingest.nba_rotowire [--props FILE --games FILE]
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set

import requests

from fp import nba_db
from fp.ingest import price_history
from fp.ingest.sites import ONE_REQUEST
from fp.names import search_name
from fp.nba_teams import norm_team

BASE = "https://www.rotowire.com"
PROPS_URL = BASE + "/betting/nba/player-props.php"
GAMES_URL = BASE + "/betting/nba/tables/nba-games-by-market.php"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "rotowire_nba"

MARKET_MAP = {
    "pts": "pts", "reb": "reb", "ast": "ast", "threes": "fg3m", "stl": "stl", "blk": "blk", "turnovers": "tov",
    "ptsrebast": "pts_reb_ast", "ptsreb": "pts_reb", "ptsast": "pts_ast", "rebast": "reb_ast", "stlblk": "stl_blk",
}
_KEY = re.compile(r"^([a-z0-9]+)_([a-z]+?)(Over|Under)?$")
_ML_KEY = re.compile(r"^([a-z0-9]+)_moneyline$")
_DEC = json.JSONDecoder()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _price(v):
    f = _num(v)
    return None if f is None else int(round(f))


# ---- network / files -------------------------------------------------------------------------

def _get(url: str) -> str:
    with ONE_REQUEST["rotowire"]:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    code = getattr(r, "status_code", 200)
    if code in (403, 429):
        raise RuntimeError(
            "RotoWire blocked automated access (HTTP %d); import saved pages with python -m "
            "fp.ingest.nba_rotowire --props FILE --games FILE (ADR 0006)" % code)
    r.raise_for_status()
    return r.text


def _save_raw(name: str, text: str) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / name).write_bytes(gzip.compress(text.encode("utf-8")))


def _read(path) -> str:
    b = Path(path).read_bytes()
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return b.decode("utf-8")


# ---- parsing ---------------------------------------------------------------------------------

def parse_games(rows: List[dict]) -> Dict[str, dict]:
    """RotoWire gameID -> {game_id, game_day, away, home}."""
    out = {}  # type: Dict[str, dict]
    for r in rows:
        gid = r.get("gameID")
        if not gid or str(gid) in out:
            continue
        if r.get("homeAway") not in ("away", "home"):
            continue
        d = str(r.get("gameDate") or "")[:10]
        a, h = (r.get("abbr"), r.get("oppAbbr")) if r["homeAway"] == "away" else (r.get("oppAbbr"), r.get("abbr"))
        away, home = norm_team(a), norm_team(h)
        if not d or not away or not home:
            continue
        out[str(gid)] = {"game_id": "%s_%s_%s" % (d, away, home), "game_day": d, "away": away, "home": home}
    return out


def _by_game(rows: List[dict]) -> Dict[str, dict]:
    g = {}  # type: Dict[str, dict]
    for r in rows:
        g.setdefault(str(r.get("gameID")), {})[r.get("homeAway")] = r
    return g


def _books(row: dict) -> List[str]:
    return sorted({m.group(1) for k in row for m in [_ML_KEY.match(k)] if m} - {"best"})


def _pair(a: dict, h: dict):
    away, home = norm_team(a.get("abbr")), norm_team(h.get("abbr"))
    day = str(a.get("gameDate") or h.get("gameDate") or "")[:10]
    if not away or not home or not day:
        return None
    return "%s_%s_%s" % (day, away, home), away, home


def parse_game_lines(rows: List[dict], fetched_at: str) -> List[tuple]:
    out = []
    for g in _by_game(rows).values():
        a, h = g.get("away"), g.get("home")
        if not a or not h:
            continue
        p = _pair(a, h)
        if not p:
            continue
        gid = p[0]
        for b in sorted(set(_books(a)) | set(_books(h))):
            spread, total = _num(h.get(b + "_spread")), _num(a.get(b + "_ou")) or _num(h.get(b + "_ou"))
            hml, aml = _price(h.get(b + "_moneyline")), _price(a.get(b + "_moneyline"))
            if spread is None and total is None and hml is None and aml is None:
                continue
            out.append((gid, b, fetched_at, spread, _price(h.get(b + "_spreadML")), _price(a.get(b + "_spreadML")),
                        total, _price(a.get(b + "_ouML")), _price(h.get(b + "_ouML")), hml, aml))
    return out


def parse_team_totals(rows: List[dict], fetched_at: str) -> List[tuple]:
    out = []
    for g in _by_game(rows).values():
        a, h = g.get("away"), g.get("home")
        if not a or not h:
            continue
        p = _pair(a, h)
        if not p:
            continue
        for r, team in ((a, p[1]), (h, p[2])):
            for b in _books(r):
                line = _num(r.get(b + "_teamTotalOver"))
                if line is None:
                    continue
                out.append((p[0], team, b, fetched_at, line,
                            _price(r.get(b + "_teamTotalOverML")), _price(r.get(b + "_teamTotalUnderML"))))
    return out


def parse_props(html: str, games: Dict[str, dict], fallback_day: str, fetched_at: str) -> List[tuple]:
    """Rows (fetched_at, game_day, game_id, player_id, source_id, raw_name, team, market, book, line, over, under)."""
    out, seen, bad = [], set(), 0
    for m in re.finditer(r"data:\s*\[", html):
        try:
            arr, _ = _DEC.raw_decode(html[m.end() - 1:])
        except ValueError:
            bad += 1
            continue
        if bad:
            continue
        for r in arr:
            if not isinstance(r, dict) or not r.get("name") or not r.get("team"):
                continue
            team = norm_team(r["team"])
            g = games.get(str(r.get("gameID")))
            if g:
                gid, day = g["game_id"], g["game_day"]
            else:
                opp_raw = r.get("opp") or ""
                opp = norm_team(opp_raw.lstrip("@").strip())
                if not team or not opp:
                    continue
                away, home = (team, opp) if opp_raw.startswith("@") else (opp, team)
                day = fallback_day
                gid = "%s_%s_%s" % (day, away, home)
            sid = str(r["playerID"]) if r.get("playerID") not in (None, "") else None
            for key, val in r.items():
                km = _KEY.match(key)
                if not km or km.group(3):
                    continue
                book, mk = km.group(1), km.group(2)
                market = MARKET_MAP.get(mk)
                if not market:
                    continue
                line = _num(val)
                over, under = _price(r.get("%s_%sOver" % (book, mk))), _price(r.get("%s_%sUnder" % (book, mk)))
                if line is None or (over is None and under is None):
                    continue
                k = (sid or r["name"], market, book, line)
                if k in seen:
                    continue
                seen.add(k)
                out.append((fetched_at, day, gid, None, sid, r["name"], team, market, book, line, over, under))
    if bad:
        raise ValueError("RotoWire props page: %d market tables could not be read" % bad)
    return out


# ---- storage (per-game keep rule) ------------------------------------------------------------

def _utc(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def _tipped_games(con, old_ids, new_ids, now: Optional[datetime]) -> Set[str]:
    """Tipped = games.tip_utc <= now; with no tip in `games`, tipped = had rows before but absent from new data."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    tipped = set()  # type: Set[str]
    for gid in old_ids:
        if gid is None:
            continue
        r = con.execute("SELECT tip_utc FROM games WHERE game_id=?", (gid,)).fetchone()
        tip = _utc(r[0]) if r else None
        if tip is not None:
            if tip <= now:
                tipped.add(gid)
        elif gid not in new_ids:
            tipped.add(gid)
    # a game with a past tip that has no old rows still must not receive new rows
    for gid in new_ids:
        if gid in tipped or gid is None:
            continue
        r = con.execute("SELECT tip_utc FROM games WHERE game_id=?", (gid,)).fetchone()
        tip = _utc(r[0]) if r else None
        if tip is not None and tip <= now:
            tipped.add(gid)
    return tipped


def _delete_untipped(con, table: str, where: str, args: tuple, tipped: Set[str]) -> None:
    keep = sorted(tipped)
    sql = "DELETE FROM %s WHERE %s" % (table, where)
    if keep:
        sql += " AND (game_id IS NULL OR game_id NOT IN (%s))" % ",".join("?" * len(keep))
    con.execute(sql, args + tuple(keep))


def store_props(con, rows: list, game_days: List[str], now: Optional[datetime] = None) -> int:
    """Replace the props of the given game days for games that have not tipped. Returns rows inserted.
    Pulled rule (#7): in an untipped game that still has rows in this fetch, a player who had rows and has none in the new fetch keeps his old
    rows, with pulled_at = this fetch's time where it is still NULL (the first pull time stays). A game missing
    entirely from the fetch (or with no game_id) is replaced as before: its rows are deleted."""
    days = sorted(set(game_days))
    if not days:
        return 0
    where, args = "game_day IN (%s)" % ",".join("?" * len(days)), tuple(days)
    old = {r[0] for r in con.execute("SELECT DISTINCT game_id FROM props WHERE " + where, args)}
    tipped = _tipped_games(con, old, {r[2] for r in rows}, now)
    rows = [r for r in rows if r[2] not in tipped]
    pulled_at = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    present = {(r[2], r[4] or "%s|%s" % (r[5], r[6])) for r in rows}
    live = {r[2] for r in rows}  # games with at least one row in this fetch
    keep = []  # rowids of pulled players' old rows
    for rid, gid, sid, name, team in con.execute(
            "SELECT rowid, game_id, source_id, raw_name, team FROM props WHERE " + where, args).fetchall():
        if gid not in tipped and gid in live and (gid, sid or "%s|%s" % (name, team)) not in present:
            keep.append(rid)
    with con:
        con.execute("CREATE TEMP TABLE IF NOT EXISTS _pulled(rid INTEGER PRIMARY KEY)")
        con.execute("DELETE FROM _pulled")
        con.executemany("INSERT INTO _pulled (rid) VALUES (?)", [(i,) for i in keep])
        _delete_untipped(con, "props", where + " AND rowid NOT IN (SELECT rid FROM _pulled)", args, tipped)
        con.execute("UPDATE props SET pulled_at=? WHERE pulled_at IS NULL AND rowid IN (SELECT rid FROM _pulled)",
                    (pulled_at,))
        con.execute("DROP TABLE _pulled")
        con.executemany(
            "INSERT INTO props (fetched_at, game_day, game_id, player_id, source_id, raw_name, team, market,"
            " book, line, over_price, under_price) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def store_lines(con, lines: list, totals: list, game_ids_scope, now: Optional[datetime] = None) -> int:
    """Same per-game rule for game_lines and team_totals over the games in scope.
    Returns (game_lines inserted, team_totals inserted), counted after dropping tipped games."""
    scope = sorted(set(game_ids_scope))
    if not scope:
        return (0, 0)
    where, args = "game_id IN (%s)" % ",".join("?" * len(scope)), tuple(scope)
    counts = []
    with con:
        for table, trows in (("game_lines", lines), ("team_totals", totals)):
            old = {r[0] for r in con.execute("SELECT DISTINCT game_id FROM %s WHERE %s" % (table, where), args)}
            tipped = _tipped_games(con, old, {r[0] for r in trows}, now)
            trows = [r for r in trows if r[0] not in tipped]
            _delete_untipped(con, table, where, args, tipped)
            if table == "game_lines":
                con.executemany(
                    "INSERT INTO game_lines (game_id, book, fetched_at, spread_home, spread_home_price,"
                    " spread_away_price, total, over_price, under_price, home_ml, away_ml)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)", trows)
            else:
                con.executemany(
                    "INSERT INTO team_totals (game_id, team, book, fetched_at, line, over_price, under_price)"
                    " VALUES (?,?,?,?,?,?,?)", trows)
            counts.append(len(trows))
    return (counts[0], counts[1])


# ---- player matching -------------------------------------------------------------------------

def match_players(con, game_day: str) -> int:
    """Fill props.player_id for the day. Order: alias ('rotowire', playerID); same search_name and team;
    the one player with that search_name. Saves the alias. Returns rows newly matched."""
    where = "game_day=? AND player_id IS NULL"
    before = con.execute("SELECT COUNT(*) FROM props WHERE " + where, (game_day,)).fetchone()[0]
    if not before:
        return 0
    by_name = {}  # type: Dict[str, list]
    for pid, sn, team in con.execute("SELECT player_id, search_name, team FROM players"):
        by_name.setdefault(sn, []).append((pid, team))
    aliases = {k: v for k, v in con.execute(
        "SELECT source_key, player_id FROM player_aliases WHERE source='rotowire'")}
    new, seen = [], set()
    for sid, name, team in con.execute(
            "SELECT DISTINCT source_id, raw_name, team FROM props WHERE " + where, (game_day,)).fetchall():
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
            "UPDATE props SET player_id=(SELECT player_id FROM player_aliases WHERE source='rotowire'"
            " AND source_key=props.source_id) WHERE " + where + " AND EXISTS (SELECT 1 FROM player_aliases"
            " WHERE source='rotowire' AND source_key=props.source_id)", (game_day,))
        # rows without a RotoWire id: match by name (no alias row, nothing to key it on)
        for name, team in con.execute(
                "SELECT DISTINCT raw_name, team FROM props WHERE " + where +
                " AND (source_id IS NULL OR source_id='')", (game_day,)).fetchall():
            cands = by_name.get(search_name(name), [])
            same = [p for p, t in cands if t == team]
            pick = same[0] if len(same) == 1 else (cands[0][0] if len(cands) == 1 else None)
            if pick:
                con.execute("UPDATE props SET player_id=? WHERE " + where + " AND raw_name=? AND team IS ?"
                            " AND (source_id IS NULL OR source_id='')", (pick, game_day, name, team))
    return before - con.execute("SELECT COUNT(*) FROM props WHERE " + where, (game_day,)).fetchone()[0]


def unmatched(con, game_day: str) -> List[dict]:
    return [{"name": r[0], "team": r[1], "rows": r[2]} for r in con.execute(
        "SELECT raw_name, team, COUNT(*) AS n FROM props WHERE game_day=? AND player_id IS NULL"
        " GROUP BY raw_name, team ORDER BY n DESC, raw_name", (game_day,))]


# ---- drivers ---------------------------------------------------------------------------------

def _ingest(con, props_html: str, games_rows: List[dict], fallback_day: str, now: Optional[datetime]) -> dict:
    fetched = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    games = parse_games(games_rows)
    props = parse_props(props_html, games, fallback_day, fetched)
    lines = parse_game_lines(games_rows, fetched)
    totals = parse_team_totals(games_rows, fetched)
    days = {r[1] for r in props} | {g["game_day"] for g in games.values()}
    scope = {g["game_id"] for g in games.values()} | {r[0] for r in lines} | {r[0] for r in totals}
    n_props = store_props(con, props, sorted(days), now) if props else 0
    n_lines, n_totals = store_lines(con, lines, totals, sorted(scope), now) if (lines or totals) else (0, 0)
    matched = sum(match_players(con, d) for d in sorted(days))
    un = [u for d in sorted(days) for u in unmatched(con, d)]
    return {"props": n_props, "game_lines": n_lines, "team_totals": n_totals, "matched": matched,
            "unmatched": un, "slate_days": sorted({g["game_day"] for g in games.values()})}


def _game_day(rows: List[dict], asked: str) -> str:
    for r in rows:
        d = str(r.get("gameDate") or "")[:10]
        if d:
            return d
    return asked


def download(asked: str) -> tuple:
    """(props page, games rows, slate day); asked = the day to use when the games carry no date."""
    games_text = _get(GAMES_URL)
    try:
        rows = json.loads(games_text)
    except ValueError:
        price_history.keep(RAW, asked, "games", games_text)
        raise
    day = _game_day(rows, asked)  # slate date: names the raw files only
    price_history.keep(RAW, day, "games", games_text)
    props_html = _get(PROPS_URL)
    price_history.keep(RAW, day, "props", props_html)
    _save_raw("games_%s.json.gz" % day, games_text)
    _save_raw("props_%s.html.gz" % day, props_html)
    return props_html, rows, day


def save(con, got: tuple, game_day: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    props_html, rows, day = got
    return _ingest(con, props_html, rows, game_day or day, now)


def fetch(con, game_day: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    asked = game_day or (nba_db.default_game_day(con) or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    return save(con, download(asked), game_day, now)


def import_files(con, props_path, games_path, now: Optional[datetime] = None) -> dict:
    games_text, props_html = _read(games_path), _read(props_path)
    rows = json.loads(games_text)
    day = _game_day(rows, (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d"))
    price_history.keep(RAW, day, "games", games_text)
    price_history.keep(RAW, day, "props", props_html)
    return _ingest(con, props_html, rows, day, now)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--props")
    ap.add_argument("--games")
    a = ap.parse_args()
    con = nba_db.connect()
    if bool(a.props) != bool(a.games):
        ap.error("--props and --games go together")
    out = import_files(con, a.props, a.games) if a.props else fetch(con)
    un = out.pop("unmatched")
    print({k: v for k, v in out.items()}, "unmatched:", len(un))
    for u in un[:30]:
        print("  unmatched:", u["name"], u["team"], u["rows"])


if __name__ == "__main__":
    main()
