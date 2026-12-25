"""DraftKings contest history: the Owner's uploaded files, saved for analysis, and profit/loss (ADR 0026).

Two DraftKings files, both downloaded by the Owner from draftkings.com (no login automation, ADR 0006):
- Entry history ("Download Entry History", My Contests > History): one row per Owner entry with entry fee and
  winnings, every sport. This is the only source of profit/loss.
- Full contest results ("contest-standings-<contest id>.csv", export on a finished contest): every entry in the
  field with rank, points and lineup, plus a players table with actual ownership (%Drafted) and DK points.

Columns are found by header name (case, spaces and punctuation ignored), so small DK layout changes still load.
Both imports are idempotent: an entry history row replaces the same entry_key; a results file replaces that
contest's saved standings and players.
"""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fp import db

SLOTS = {
    "nba": ("PG", "SG", "SF", "PF", "C", "G", "F", "UTIL", "CPT"),
    "nfl": ("QB", "RB", "WR", "TE", "FLEX", "DST", "CPT"),
}
_NFL_ONLY = {"QB", "RB", "WR", "TE", "DST"}
_NBA_ONLY = {"PG", "SG", "SF", "PF", "C", "G", "F"}

HISTORY_COLS = {
    "sport": "sport", "gametype": "game_type", "entrykey": "entry_key", "entryid": "entry_key",
    "entry": "contest_name", "contestname": "contest_name", "contestkey": "contest_key", "contestid": "contest_key",
    "contestdateest": "contest_date", "contestdate": "contest_date", "place": "place", "points": "points",
    "winningsnonticket": "winnings_cash", "winnings": "winnings_cash", "winningsticket": "winnings_ticket",
    "contestentries": "contest_entries", "entryfee": "entry_fee", "prizepool": "prize_pool",
    "placespaid": "places_paid",
}
HISTORY_REQUIRED = ("entry_key", "sport", "entry_fee", "winnings_cash")

RESULTS_COLS = {
    "rank": "rank", "entryid": "entry_key", "entryname": "entry_name", "points": "points", "lineup": "lineup",
    "player": "player", "rosterposition": "roster_position", "drafted": "pct_drafted", "fpts": "fpts",
}
RESULTS_REQUIRED = ("rank", "entry_key", "entry_name", "points", "lineup")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def _num(s) -> Optional[float]:
    """'$1,234.50' / '45.32%' / '(5.00)' / '' -> float or None."""
    if s is None:
        return None
    t = str(s).strip()
    if not t or t in ("-", "--"):
        return None
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-")
    t = re.sub(r"[^0-9.]", "", t)
    if not t or t == ".":
        return None
    v = float(t)
    return -v if neg else v


def _int(s) -> Optional[int]:
    v = _num(s)
    return int(v) if v is not None else None


def _header_map(header: List[str], names: Dict[str, str]) -> Dict[str, int]:
    """Our field name -> column index (first match wins)."""
    out: Dict[str, int] = {}
    for i, h in enumerate(header):
        f = names.get(_norm(h))
        if f and f not in out:
            out[f] = i
    return out


def _rows(text: str) -> List[List[str]]:
    return list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))


def _missing(cols: Dict[str, int], required, header: List[str], what: str) -> None:
    miss = [c for c in required if c not in cols]
    if miss:
        raise ValueError("This doesn't look like a DraftKings %s file: missing column(s) %s. Columns found: %s"
                         % (what, ", ".join(miss), ", ".join(h for h in header if h) or "none"))


def username_of(entry_name: str) -> str:
    """'someone (3/20)' -> 'someone'."""
    return re.sub(r"\s*\(\d+/\d+\)\s*$", "", entry_name or "").strip()


# --------------------------------------------------------------------------- entry history
def parse_history(text: str) -> List[dict]:
    rows = _rows(text)
    if not rows:
        raise ValueError("empty file")
    header = rows[0]
    cols = _header_map(header, HISTORY_COLS)
    _missing(cols, HISTORY_REQUIRED, header, "entry history")

    def g(r, f):
        i = cols.get(f)
        return r[i].strip() if i is not None and i < len(r) else ""

    out = []
    for r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        key = g(r, "entry_key")
        if not key:
            continue
        out.append({
            "entry_key": key,
            "contest_key": g(r, "contest_key") or None,
            "sport": g(r, "sport").lower() or "unknown",
            "game_type": g(r, "game_type") or None,
            "contest_name": g(r, "contest_name") or None,
            "contest_date": g(r, "contest_date") or None,
            "place": _int(g(r, "place")),
            "points": _num(g(r, "points")),
            "winnings_cash": _num(g(r, "winnings_cash")) or 0.0,
            "winnings_ticket": _num(g(r, "winnings_ticket")) or 0.0,
            "entry_fee": _num(g(r, "entry_fee")) or 0.0,
            "contest_entries": _int(g(r, "contest_entries")),
            "prize_pool": _num(g(r, "prize_pool")),
            "places_paid": _int(g(r, "places_paid")),
        })
    if not out:
        raise ValueError("The entry history file has no entries.")
    return out


_ENTRY_FIELDS = ("entry_key", "contest_key", "sport", "game_type", "contest_name", "contest_date", "place",
                 "points", "winnings_cash", "winnings_ticket", "entry_fee", "contest_entries", "prize_pool",
                 "places_paid")


def import_history(con: sqlite3.Connection, text: str, raw_dir: Optional[Path] = None) -> dict:
    rows = parse_history(text)
    keys = [r["entry_key"] for r in rows]
    have = set()
    for i in range(0, len(keys), 500):
        part = keys[i:i + 500]
        have |= {x[0] for x in con.execute(
            "SELECT entry_key FROM dk_entries WHERE entry_key IN (%s)" % ",".join("?" * len(part)), part)}
    now = _now()
    cols = _ENTRY_FIELDS + ("imported_at",)
    con.executemany(
        "INSERT OR REPLACE INTO dk_entries (%s) VALUES (%s)" % (", ".join(cols), ", ".join("?" * len(cols))),
        [tuple(r[c] for c in _ENTRY_FIELDS) + (now,) for r in rows])
    con.commit()
    _save_raw(raw_dir, "entry-history-%s.csv" % now.replace(":", "").replace("-", ""), text)
    sports: Dict[str, int] = {}
    for r in rows:
        sports[r["sport"]] = sports.get(r["sport"], 0) + 1
    return {"entries": len(rows), "new": len(set(keys) - have), "updated": len(set(keys) & have),
            "sports": sports}


# --------------------------------------------------------------------------- full contest results
def detect_sport(tokens: List[str]) -> Optional[str]:
    t = set(tokens)
    if t & _NFL_ONLY and not t & _NBA_ONLY:
        return "nfl"
    if t & _NBA_ONLY and not t & _NFL_ONLY:
        return "nba"
    if not t & (_NFL_ONLY | _NBA_ONLY):   # Showdown: CPT + FLEX (NFL) or CPT + UTIL (NBA)
        if "FLEX" in t and "UTIL" not in t:
            return "nfl"
        if "UTIL" in t and "FLEX" not in t:
            return "nba"
    return None


def parse_lineup(lineup: str, sport: str) -> List[Tuple[str, str]]:
    """'C Nikola Jokic F LeBron James ...' -> [('C', 'Nikola Jokic'), ('F', 'LeBron James'), ...]."""
    slots = set(SLOTS.get(sport, ()))
    out: List[Tuple[str, List[str]]] = []
    for tok in (lineup or "").split():
        if tok in slots:
            out.append((tok, []))
        elif out:
            out[-1][1].append(tok)
    return [(s, " ".join(n)) for s, n in out if n]


def parse_results(text: str) -> dict:
    rows = _rows(text)
    if not rows:
        raise ValueError("empty file")
    header = rows[0]
    cols = _header_map(header, RESULTS_COLS)
    _missing(cols, RESULTS_REQUIRED, header, "contest results")

    def g(r, f):
        i = cols.get(f)
        return r[i].strip() if i is not None and i < len(r) else ""

    standings, players, tokens = [], {}, []
    for r in rows[1:]:
        key = g(r, "entry_key")
        if key:
            lineup = g(r, "lineup")
            if len(tokens) < 20000:
                tokens.extend(lineup.split())
            standings.append({"entry_key": key, "rank": _int(g(r, "rank")), "entry_name": g(r, "entry_name"),
                              "username": username_of(g(r, "entry_name")), "points": _num(g(r, "points")),
                              "lineup": lineup})
        name = g(r, "player")
        if name:
            pos = g(r, "roster_position")
            players[(name, pos)] = {"name": name, "roster_position": pos, "pct_drafted": _num(g(r, "pct_drafted")),
                                    "fpts": _num(g(r, "fpts"))}
            tokens.extend(p for p in pos.split("/") if p)
    if not standings:
        raise ValueError("The contest results file has no entries.")
    return {"standings": standings, "players": list(players.values()), "sport": detect_sport(tokens)}


def contest_key_from_name(file_name: Optional[str]) -> Optional[str]:
    m = re.search(r"(\d{6,})", file_name or "")
    return m.group(1) if m else None


def import_results(con: sqlite3.Connection, text: str, file_name: Optional[str] = None,
                   contest_key: Optional[str] = None, sport_hint: Optional[str] = None,
                   raw_dir: Optional[Path] = None) -> dict:
    res = parse_results(text)
    key = (contest_key or "").strip() or contest_key_from_name(file_name)
    if not key:   # the Owner's own entries, known from the entry history, say which contest this is
        ids = [s["entry_key"] for s in res["standings"]]
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            r = con.execute("SELECT contest_key FROM dk_entries WHERE contest_key IS NOT NULL AND entry_key IN (%s)"
                            " LIMIT 1" % ",".join("?" * len(part)), part).fetchone()
            if r:
                key = r[0]
                break
    if not key:
        raise ValueError("Couldn't tell which contest this is. Upload the file with its original name "
                         "(contest-standings-<number>.csv), upload your entry history first, or type the contest ID.")
    sport = res["sport"]
    if not sport:
        r = con.execute("SELECT sport FROM dk_entries WHERE contest_key=? LIMIT 1", (key,)).fetchone()
        sport = r[0] if r else None
    sport = sport or (sport_hint or "").lower() or None
    if not sport:
        raise ValueError("Couldn't tell if this contest is NFL or NBA. Pick the sport in the filter and upload it "
                         "again.")
    replaced = con.execute("SELECT 1 FROM dk_contest_results WHERE contest_key=?", (key,)).fetchone() is not None
    con.execute("DELETE FROM dk_contest_standings WHERE contest_key=?", (key,))
    con.execute("DELETE FROM dk_contest_players WHERE contest_key=?", (key,))
    con.execute("DELETE FROM contest_ev WHERE contest_key=?", (key,))      # worked out from the old file
    con.executemany(
        "INSERT OR REPLACE INTO dk_contest_standings (contest_key, entry_key, rank, entry_name, username, points, "
        "lineup) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(key, s["entry_key"], s["rank"], s["entry_name"], s["username"], s["points"], s["lineup"])
         for s in res["standings"]])
    con.executemany(
        "INSERT OR REPLACE INTO dk_contest_players (contest_key, name, roster_position, pct_drafted, fpts) "
        "VALUES (?, ?, ?, ?, ?)",
        [(key, p["name"], p["roster_position"], p["pct_drafted"], p["fpts"]) for p in res["players"]])
    raw = _save_raw(raw_dir, "contest-standings-%s.csv" % key, text)
    con.execute(
        "INSERT OR REPLACE INTO dk_contest_results (contest_key, sport, file_name, raw_path, n_entries, imported_at) "
        "VALUES (?, ?, ?, ?, ?, ?)", (key, sport, file_name, str(raw) if raw else None, len(res["standings"]), _now()))
    con.commit()
    user = get_username(con)
    mine = sum(1 for s in res["standings"] if user and s["username"].lower() == user.lower())
    return {"contest_key": key, "sport": sport, "entries": len(res["standings"]), "players": len(res["players"]),
            "mine": mine, "replaced": replaced, "deleted": key in deleted_ids(con)}


def _save_raw(raw_dir: Optional[Path], name: str, text: str) -> Optional[Path]:
    d = Path(raw_dir) if raw_dir else Path(db.DB_PATH).parent / "raw" / "dk_contests"
    try:
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_text(text, encoding="utf-8")
        return p
    except OSError:
        return None


# --------------------------------------------------------------------------- settings
def get_username(con: sqlite3.Connection) -> str:
    r = con.execute("SELECT value FROM app_settings WHERE key='dk_username'").fetchone()
    return (r[0] or "") if r else ""


def set_username(con: sqlite3.Connection, name: str) -> str:
    name = (name or "").strip()
    con.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('dk_username', ?)", (name,))
    con.commit()
    return name


# --------------------------------------------------------------------------- single or multi entry
_MAX_TAG = re.compile(r"(\d+)[ -]?(?:entry|entries)[ -]max|\b(\d+)-max\b", re.I)


def named_limit(name: Optional[str]) -> Optional[int]:
    """Lineups each user may enter, from DraftKings' contest name ("Single Entry", "[20 Entry Max]"); None = not in it."""
    if "single entry" in (name or "").lower():
        return 1
    tag = _MAX_TAG.search(name or "")
    return int(tag.group(1) or tag.group(2)) if tag else None


def most_entries(con: sqlite3.Connection, key: Optional[str] = None) -> Dict[str, int]:
    """{contest: the most lineups one user entered}, from the uploaded full results (all of them, or one contest's)."""
    return {r[0]: r[1] for r in con.execute(
        "SELECT contest_key, MAX(n) FROM (SELECT contest_key, COUNT(*) AS n FROM dk_contest_standings"
        " WHERE username IS NOT NULL AND username<>''" + (" AND contest_key=?" if key else "") +
        " GROUP BY contest_key, username) GROUP BY contest_key", (key,) if key else ())}


def entry_limit(name: Optional[str], most: Optional[int]) -> Optional[dict]:
    """Single or multi entry: {multi, limit (None = not known), most, guess}; None = can't tell yet. The name decides;
    without a tag in it, the uploaded results do. Someone entering twice proves multi entry. Nobody entering twice
    does not prove single entry, so that is a guess."""
    limit = named_limit(name)
    if limit is None and not most:
        return None
    return {"multi": (limit or most) > 1, "limit": limit, "most": most, "guess": limit is None and most == 1}


# --------------------------------------------------------------------------- actual EV (fp.dfs.contest_ev, ADR 0034)
EV_METHOD = 1       # raise it when the calculation changes: saved numbers of an older method are worked out again
_FLAT = re.compile(r"double[\s-]*up|50\s*[/-]\s*50", re.I)
NEEDS_PAYOUTS = "DraftKings' files don't say what each place of this contest pays. Open the contest and add its payouts."
_PLACES = r"(\d[\d,]*)(?:st|nd|rd|th)?(?:\s*(?:-|to)\s*(\d[\d,]*)(?:st|nd|rd|th)?)?"
_PRIZE = r"\$?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)"


def parse_payouts(text: str) -> List[list]:
    """The payouts as typed or pasted from DraftKings, one row per line: "1st $100", "2nd - 5th $20", "6-10 5". A place
    and its prize may also be on two lines. -> [[first place, last place, dollars each], ...] covering 1st to the last
    paid place without gaps; ValueError with a plain reason otherwise."""
    rows, places = [], None         # places: a line with only places, waiting for its prize
    num = lambda s: float(s.replace(",", ""))  # noqa: E731
    for line in (text or "").splitlines():
        t = re.sub(r"[\u2010-\u2015\u2212]", "-", line).strip().lower()
        if not t or re.fullmatch(r"(places?|positions?|ranks?|prizes?|payouts?|\s)+", t):       # empty, or a heading
            continue
        prize = re.fullmatch(_PRIZE, t) if places else None
        if prize is None:
            if places:
                raise ValueError('No prize after "%s".' % places[2])
            whole = re.fullmatch(_PLACES + r"(?:\s*[:=]\s*|\s+|\s*-\s*(?=\$)|(?=\$))" + _PRIZE, t)
            only = None if whole else re.fullmatch(_PLACES, t)
            if not whole and not only:
                raise ValueError('Couldn\'t read "%s". Write each line like "1st $100" or "2nd - 5th $20", with a '
                                 "ticket as its dollar value." % line.strip())
            m = whole or only
            first = int(num(m.group(1)))
            places = (first, int(num(m.group(2))) if m.group(2) else first, line.strip())
            if only:
                continue
            prize = whole
        rows.append([places[0], places[1], num(prize.group(prize.lastindex))])
        places = None
    if places:
        raise ValueError('No prize after "%s".' % places[2])
    if not rows:
        raise ValueError("No payouts given.")
    rows.sort()
    expect, last = 1, None
    for a, b, d in rows:
        if a != expect or b < a or b > 1000000:
            raise ValueError("The places must run from 1st to the last paid place, each one once. Check place %d." % expect)
        if d <= 0 or (last is not None and d > last):
            raise ValueError("Place %d pays $%s: every prize must be more than $0 and no more than the place above it."
                             % (a, format(d, ",.2f")))
        expect, last = b + 1, d
    return rows


def check_payouts(rows: List[list], pool: Optional[float], paid: Optional[int]) -> None:
    """Typing mistakes: the payouts must have the entry history's places paid and add up to its prize pool."""
    places, total = rows[-1][1], sum((b - a + 1) * d for a, b, d in rows)
    if paid and places != paid:
        raise ValueError("These payouts pay %s places, DraftKings says %s." % (format(places, ","), format(paid, ",")))
    if pool and abs(total - pool) > min(0.5, 0.01 * pool):
        raise ValueError("These payouts add up to $%s, DraftKings' prize pool is $%s. Count a ticket as its dollar value."
                         % (format(total, ",.2f"), format(pool, ",.2f")))


def saved_payouts(con: sqlite3.Connection) -> Dict[str, List[list]]:
    return {r[0]: json.loads(r[1]) for r in con.execute("SELECT contest_key, payouts FROM dk_contest_payouts")}


def save_payouts(con: sqlite3.Connection, key: str, text: str) -> List[list]:
    """Save what the Owner typed; empty text removes it. The saved EV was worked out without it, so it goes."""
    e = con.execute("SELECT prize_pool, places_paid FROM dk_entries WHERE contest_key=? ORDER BY entry_key",
                    (key,)).fetchone()
    if e is None:
        raise ValueError("Upload your entry history first: this contest is not in it.")
    rows: List[list] = []
    if (text or "").strip():
        rows = parse_payouts(text)
        check_payouts(rows, e["prize_pool"], e["places_paid"])
        con.execute("INSERT OR REPLACE INTO dk_contest_payouts (contest_key, payouts, saved_at) VALUES (?, ?, ?)",
                    (key, json.dumps(rows), _now()))
    else:
        con.execute("DELETE FROM dk_contest_payouts WHERE contest_key=?", (key,))
    con.execute("DELETE FROM contest_ev WHERE contest_key=?", (key,))
    con.commit()
    return rows


def _like_payouts(con: sqlite3.Connection, key: str) -> Optional[List[list]]:
    """The payouts saved last for another contest with this one's name, prize pool and places paid: DraftKings runs the
    same contest every slate. Only a suggestion, the Owner still saves it."""
    r = con.execute(
        "SELECT p.payouts FROM dk_contest_payouts p JOIN dk_entries o ON o.contest_key=p.contest_key "
        "JOIN dk_entries e ON e.contest_name=o.contest_name AND e.prize_pool=o.prize_pool AND "
        "e.places_paid=o.places_paid AND e.sport=o.sport WHERE e.contest_key=? AND p.contest_key<>? "
        "ORDER BY p.saved_at DESC LIMIT 1", (key, key)).fetchone()
    return json.loads(r[0]) if r else None


def ev_problem(sport: str, game_type: Optional[str], name: Optional[str], paid: Optional[int], fee: Optional[float],
               pool: Optional[float], typed: bool = False) -> Optional[str]:
    """Why a contest's actual EV can't be worked out from what we know about it; None = it can. typed: the Owner
    added what each place pays."""
    if sport not in ("nfl", "nba") or (game_type or "Classic") != "Classic":
        return "Only NFL and NBA Classic contests."
    if not fee:
        return "The entry history has no entry fee for this contest."
    if not typed and not ((_FLAT.search(name or "") or paid == 1) and paid and pool):
        return NEEDS_PAYOUTS
    return None


def ev_contest(con: sqlite3.Connection, key: str) -> dict:
    """What the EV calculation needs from the uploads: {sport, date, entries, fee, prizes [dollars of 1st, 2nd, ...],
    typed (the Owner added the prizes), fees {the Owner's entry_key: fee}, problem}."""
    res = con.execute("SELECT sport, n_entries FROM dk_contest_results WHERE contest_key=?", (key,)).fetchone()
    ents = con.execute("SELECT * FROM dk_entries WHERE contest_key=? ORDER BY entry_key", (key,)).fetchall()
    if not res:
        return {"problem": "Upload this contest's full results first."}
    if not ents:
        return {"problem": "Upload your entry history first: the results file has no fee or prizes."}
    e = ents[0]
    rows = saved_payouts(con).get(key)
    problem = ev_problem(res["sport"], e["game_type"], e["contest_name"], e["places_paid"], e["entry_fee"],
                         e["prize_pool"], rows is not None)
    if problem:
        prizes = None
    elif rows:
        prizes = [d for a, b, d in rows for _ in range(a, b + 1)]
    else:
        prizes = [e["prize_pool"] / e["places_paid"]] * e["places_paid"]
    return {"problem": problem, "sport": res["sport"], "date": e["contest_date"],
            "entries": e["contest_entries"] or res["n_entries"], "fee": e["entry_fee"],
            "prizes": prizes, "typed": rows is not None,
            "fees": {r["entry_key"]: r["entry_fee"] or 0.0 for r in ents}}


def save_ev(con: sqlite3.Connection, key: str, detail: dict) -> None:
    con.execute("INSERT OR REPLACE INTO contest_ev (contest_key, method, created_at, detail) VALUES (?, ?, ?, ?)",
                (key, EV_METHOD, _now(), json.dumps(detail)))
    con.commit()


def saved_ev(con: sqlite3.Connection, key: Optional[str] = None) -> Dict[str, dict]:
    """{contest_key: saved EV}, of one contest or all of them."""
    q, args = "SELECT contest_key, detail FROM contest_ev WHERE method=?", [EV_METHOD]
    if key is not None:
        q, args = q + " AND contest_key=?", args + [key]
    return {r[0]: json.loads(r[1]) for r in con.execute(q, args)}


# --------------------------------------------------------------------------- profit / loss
def _totals(rows: List[sqlite3.Row]) -> dict:
    fees = sum(r["entry_fee"] or 0 for r in rows)
    cash = sum(r["winnings_cash"] or 0 for r in rows)
    tick = sum(r["winnings_ticket"] or 0 for r in rows)
    won = cash + tick
    cashed = sum(1 for r in rows if (r["winnings_cash"] or 0) + (r["winnings_ticket"] or 0) > 0)
    return {"entries": len(rows), "contests": len({r["contest_key"] or r["entry_key"] for r in rows}),
            "fees": round(fees, 2), "winnings": round(won, 2), "tickets": round(tick, 2),
            "profit": round(won - fees, 2), "roi": round((won - fees) / fees, 4) if fees else None,
            "cashed": cashed, "cash_rate": round(cashed / len(rows), 4) if rows else None}


def _cid(r: sqlite3.Row) -> str:
    """Id of the contest an entry belongs to (the entry's own key when DK gave no contest key)."""
    return r["contest_key"] or r["entry_key"]


def deleted_ids(con: sqlite3.Connection) -> Dict[str, str]:
    """Contest id -> when the Owner deleted it."""
    return {r[0]: r[1] for r in con.execute("SELECT contest_id, deleted_at FROM dk_deleted_contests")}


def delete(con: sqlite3.Connection, ids: List[str]) -> int:
    """Leave these contests out of every total and list, also after the history is uploaded again. Returns how many
    were newly deleted; unknown ids are ignored. Saved rows stay so restore() can undo it."""
    known = {_cid(r) for r in con.execute("SELECT contest_key, entry_key FROM dk_entries")}
    known |= {r[0] for r in con.execute("SELECT contest_key FROM dk_contest_results")}
    todo = (set(ids) & known) - set(deleted_ids(con))
    now = _now()
    con.executemany("INSERT INTO dk_deleted_contests (contest_id, deleted_at) VALUES (?, ?)",
                    [(i, now) for i in sorted(todo)])
    con.commit()
    return len(todo)


def restore(con: sqlite3.Connection, ids: List[str]) -> int:
    """Undo delete(). Returns how many contests came back."""
    todo = set(ids) & set(deleted_ids(con))
    con.executemany("DELETE FROM dk_deleted_contests WHERE contest_id=?", [(i,) for i in sorted(todo)])
    con.commit()
    return len(todo)


def summary(con: sqlite3.Connection, sports: Optional[List[str]] = None, game_type: Optional[str] = None,
            date_from: Optional[str] = None, date_to: Optional[str] = None, search: Optional[str] = None,
            has_results: Optional[bool] = None) -> dict:
    """Profit/loss and contest list. Every filter is optional and applies to the totals, chart and groups alike.

    sports: e.g. ["nfl", "nba"], None = every sport. game_type: exact DK type ("Unknown" = none given).
    date_from / date_to: 'YYYY-MM-DD', both included. search: text in the contest name or id, any case.
    has_results: only contests with (True) or without (False) uploaded full results.
    Deleted contests are never counted; they are listed under "deleted" whatever the filters."""
    results = {r["contest_key"]: r for r in con.execute("SELECT * FROM dk_contest_results")}
    user = get_username(con).lower()
    gone = deleted_ids(con)
    evs, typed, most = saved_ev(con), saved_payouts(con), most_entries(con)
    needle = (search or "").strip().lower()
    everything = con.execute("SELECT * FROM dk_entries ORDER BY contest_date, entry_key").fetchall()
    live = [r for r in everything if _cid(r) not in gone]

    def keep(r) -> bool:
        day = (r["contest_date"] or "")[:10]
        return ((sports is None or r["sport"] in sports)
                and (not game_type or (r["game_type"] or "Unknown") == game_type)
                and (not date_from or day >= date_from)
                and (not date_to or (day != "" and day <= date_to))
                and (not needle or needle in (r["contest_name"] or "").lower() or needle in _cid(r).lower())
                and (has_results is None or (r["contest_key"] in results) == has_results))

    rows = [r for r in live if keep(r)]

    contests: Dict[str, dict] = {}
    for r in rows:
        c = contests.setdefault(_cid(r), {"id": _cid(r), "contest_key": r["contest_key"], "sport": r["sport"],
                                          "name": r["contest_name"], "date": r["contest_date"],
                                          "game_type": r["game_type"], "field": r["contest_entries"],
                                          "places_paid": r["places_paid"], "_rows": []})
        c["_rows"].append(r)
    out_contests = []
    for c in contests.values():
        rs = c.pop("_rows")
        t = _totals(rs)
        places = [r["place"] for r in rs if r["place"]]
        c.update({"entries": t["entries"], "fees": t["fees"], "winnings": t["winnings"], "profit": t["profit"],
                  "best_place": min(places) if places else None,
                  "has_results": c["contest_key"] in results,
                  "entry_limit": entry_limit(c["name"], most.get(c["contest_key"]))})
        ev, r0 = evs.get(c["contest_key"]), rs[0]
        mine = [ev["entries"][r["entry_key"]] for r in rs if r["entry_key"] in ev["entries"]] if ev else []
        c["ev"] = round(sum(x["ev"] for x in mine), 2) if mine else None
        c["ev_problem"] = None if mine or not c["has_results"] else ev_problem(
            r0["sport"], r0["game_type"], r0["contest_name"], r0["places_paid"], r0["entry_fee"], r0["prize_pool"],
            c["contest_key"] in typed)
        c["needs_payouts"] = c["ev_problem"] == NEEDS_PAYOUTS
        c["typed_payouts"] = c["contest_key"] in typed
        out_contests.append(c)
    out_contests.sort(key=lambda c: (c["date"] or "", c["id"]), reverse=True)

    judged = [c for c in out_contests if c["ev"] is not None]
    slates: Dict[str, set] = {}
    for c in judged:
        if not c["typed_payouts"]:       # contests that start together share their games
            slates.setdefault(c["sport"], set()).add(c["date"])

    def ev_sum(cs: List[dict]) -> Optional[dict]:
        return {"contests": len(cs), "ev": round(sum(c["ev"] for c in cs), 2),
                "profit": round(sum(c["profit"] for c in cs), 2),
                "fees": round(sum(c["fees"] for c in cs), 2)} if cs else None
    # Contests with typed payouts hang on rare big wins: their own total, so they never hide in the double-ups' one
    ev_total = {"flat": ev_sum([c for c in judged if not c["typed_payouts"]]),
                "typed": ev_sum([c for c in judged if c["typed_payouts"]]),
                "slates": {k: len(v) for k, v in sorted(slates.items())}} if judged else None

    def group(keyf):
        g: Dict[str, list] = {}
        for r in rows:
            g.setdefault(keyf(r), []).append(r)
        return [dict(_totals(v), key=k) for k, v in sorted(g.items())]

    series, run = [], 0.0
    for c in reversed(out_contests):
        run += c["profit"]
        series.append({"date": (c["date"] or "")[:10], "profit": round(run, 2)})

    # Uploaded results with no entry-history rows (P/L unknown until the history is uploaded). They have no type or
    # date, so those filters leave them out.
    known = {r["contest_key"] for r in everything if r["contest_key"]}
    orphans = []
    for k, r in results.items():
        if (k in known or k in gone or (sports is not None and r["sport"] not in sports)
                or game_type or date_from or date_to or has_results is False
                or (needle and needle not in k.lower() and needle not in (r["file_name"] or "").lower())):
            continue
        mine = con.execute("SELECT COUNT(*), MIN(rank) FROM dk_contest_standings WHERE contest_key=? "
                           "AND LOWER(username)=?", (k, user)).fetchone() if user else (0, None)
        orphans.append({"id": k, "contest_key": k, "sport": r["sport"], "file_name": r["file_name"],
                        "field": r["n_entries"], "entry_limit": entry_limit(None, most.get(k)), "mine": mine[0], "best_place": mine[1],
                        "imported_at": r["imported_at"]})

    gone_rows: Dict[str, list] = {}
    for r in everything:
        if _cid(r) in gone:
            gone_rows.setdefault(_cid(r), []).append(r)
    deleted = []
    for i, when in sorted(gone.items(), key=lambda x: (x[1], x[0]), reverse=True):
        rs, res = gone_rows.get(i), results.get(i)
        deleted.append({"id": i, "deleted_at": when,
                        "sport": rs[0]["sport"] if rs else (res["sport"] if res else None),
                        "name": rs[0]["contest_name"] if rs else (res["file_name"] if res else None),
                        "date": rs[0]["contest_date"] if rs else None,
                        "entries": len(rs) if rs else 0, "profit": _totals(rs)["profit"] if rs else None})

    by_sport: Dict[str, list] = {}
    for r in live:
        by_sport.setdefault(r["sport"], []).append(r)
    return {"username": get_username(con), "totals": _totals(rows), "contests": out_contests,
            "ev": ev_total,      # over the contests listed whose actual EV is worked out
            "by_sport": group(lambda r: r["sport"]),
            "by_game_type": group(lambda r: r["game_type"] or "Unknown"),
            "by_month": group(lambda r: (r["contest_date"] or "")[:7] or "Unknown"),
            "series": series, "results_only": orphans, "deleted": deleted,
            # not filtered: what the filters can offer, and each sport's whole record
            "game_types": sorted({r["game_type"] or "Unknown" for r in live}),
            "all_sports": {k: _totals(v) for k, v in sorted(by_sport.items())}}


def contest(con: sqlite3.Connection, key: str) -> dict:
    res = con.execute("SELECT * FROM dk_contest_results WHERE contest_key=?", (key,)).fetchone()
    ents = con.execute("SELECT * FROM dk_entries WHERE contest_key=? ORDER BY place", (key,)).fetchall()
    if not res and not ents:
        raise KeyError(key)
    sport = res["sport"] if res else ents[0]["sport"]
    e0 = ents[0] if ents else None
    out = {"contest_key": key, "sport": sport, "name": e0["contest_name"] if e0 else None,
           "date": e0["contest_date"] if e0 else None, "game_type": e0["game_type"] if e0 else None,
           "places_paid": e0["places_paid"] if e0 else None, "prize_pool": e0["prize_pool"] if e0 else None,
           "pl": _totals(ents) if ents else None, "has_results": res is not None,
           "field": (res["n_entries"] if res else None) or (e0["contest_entries"] if e0 else None),
           "file_name": res["file_name"] if res else None, "imported_at": res["imported_at"] if res else None}
    if not res:
        return out
    top = con.execute("SELECT MAX(points), AVG(points) FROM dk_contest_standings WHERE contest_key=?", (key,)).fetchone()
    out["winning_score"], out["avg_score"] = top[0], (round(top[1], 2) if top[1] is not None else None)
    out["min_cash_score"] = None
    if out["places_paid"] and res["n_entries"] and out["places_paid"] < res["n_entries"]:
        r = con.execute("SELECT MIN(points) FROM dk_contest_standings WHERE contest_key=? AND rank<=?",
                        (key, out["places_paid"])).fetchone()
        out["min_cash_score"] = r[0]
    # DraftKings lists a player once per slot he was used in (RB and FLEX): his ownership is the sum
    players = {p["name"]: p for p in con.execute(
        "SELECT name, GROUP_CONCAT(roster_position, '/') AS roster_position, SUM(pct_drafted) AS pct_drafted, "
        "MAX(fpts) AS fpts FROM dk_contest_players WHERE contest_key=? GROUP BY name "
        "ORDER BY SUM(pct_drafted) DESC, name", (key,))}
    out["top_owned"] = [dict(p) for p in list(players.values())[:20]]
    user = get_username(con).lower()
    mine_keys = {e["entry_key"] for e in ents}
    winnings = {e["entry_key"]: (e["winnings_cash"] or 0) + (e["winnings_ticket"] or 0) for e in ents}
    field = res["n_entries"] or 0
    mine = []
    for s in con.execute("SELECT * FROM dk_contest_standings WHERE contest_key=? ORDER BY rank", (key,)):
        if s["entry_key"] in mine_keys or (user and (s["username"] or "").lower() == user):
            lineup = []
            for slot, name in parse_lineup(s["lineup"], sport):
                p = players.get(name)
                lineup.append({"slot": slot, "name": name, "pct_drafted": p["pct_drafted"] if p else None,
                               "fpts": p["fpts"] if p else None})
            own = [x["pct_drafted"] for x in lineup if x["pct_drafted"] is not None]
            mine.append({"entry_key": s["entry_key"], "entry_name": s["entry_name"], "rank": s["rank"],
                         "points": s["points"], "winnings": winnings.get(s["entry_key"]),
                         "top_pct": round(100.0 * s["rank"] / field, 2) if field and s["rank"] else None,
                         "total_own": round(sum(own), 1) if own else None, "lineup": lineup,
                         "lineup_raw": s["lineup"]})
    out["mine"] = mine
    out["payouts"] = saved_payouts(con).get(key)
    out["needs_payouts"] = bool(e0) and ev_problem(sport, e0["game_type"], e0["contest_name"], e0["places_paid"],
                                                   e0["entry_fee"], e0["prize_pool"], False) == NEEDS_PAYOUTS
    out["payouts_like"] = _like_payouts(con, key) if out["needs_payouts"] and not out["payouts"] else None
    ev = saved_ev(con, key).get(key)
    out["ev"] = {k: v for k, v in ev.items() if k != "entries"} if ev else None
    for m in mine:
        m["ev"] = ev["entries"].get(m["entry_key"]) if ev else None      # {cash 0-1, ev $}
    return out
