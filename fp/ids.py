"""Cross-source player id resolution. Everything maps onto the Sleeper player_id.

resolve(con, source, name, team, position, source_id) -> player_id | None
resolve_all(con) -> {table: {total, matched, rate, unmatched: [...]}}
"""
from __future__ import annotations
import re
import unicodedata

from fp.names import search_name
from fp.teams import norm_team

_SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v"}
_POS = {"DST": "DEF", "D/ST": "DEF", "D": "DEF", "PK": "K", "FB": "RB", "HB": "RB",
        # IDP: collapse to fantasy positions
        "ILB": "LB", "OLB": "LB", "MLB": "LB",
        "CB": "DB", "S": "DB", "FS": "DB", "SS": "DB", "SAF": "DB",
        "DE": "DL", "DT": "DL", "NT": "DL"}
_STAT_POS = ("QB", "RB", "WR", "TE", "K", "FB", "LB", "DB", "DL")

# Whole-name nicknames (search_name -> search_name as stored in players).
NICKNAMES = {
    "hollywoodbrown": "marquisebrown",
    "tankdell": "nathanieldell",
    "gabedavis": "gabrieldavis",
    "chigokonkwo": "chigoziemokonkwo",
    "cdlamb": "ceedeelamb",
    "bamknight": "zonovanknight",
}
# First-name equivalents (tried in both directions).
FIRST = {
    "mike": "michael", "mitch": "mitchell", "chris": "christopher", "matt": "matthew", "josh": "joshua",
    "joe": "joseph", "dan": "daniel", "danny": "daniel", "ben": "benjamin", "nick": "nicholas",
    "will": "william", "zach": "zachary", "tony": "anthony", "cam": "cameron", "gabe": "gabriel",
    "jeff": "jeffrey", "tim": "timothy", "jim": "james", "jimmy": "james", "tom": "thomas",
    "rob": "robert", "bobby": "robert", "kenny": "kenneth", "ken": "kenneth", "ced": "cedric",
    "mo": "maurice", "chig": "chigoziem", "alex": "alexander", "andy": "andrew", "drew": "andrew",
    "sam": "samuel", "jake": "jacob", "teddy": "theodore", "ty": "tyrone", 
    "pat": "patrick", "rick": "richard",
    "dave": "david", "steve": "steven", "greg": "gregory", "jon": "jonathan", "jonny": "jonathan",
}
_FIRST_REV = {}
for _k, _v in FIRST.items():
    _FIRST_REV.setdefault(_v, []).append(_k)


def _tokens(name: str) -> list[str]:
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    n = n.replace(".", "").replace("'", "").replace("-", " ")
    toks = [t for t in re.sub(r"[^a-z ]", " ", n).split() if t not in _SUFFIX]
    return toks


def surname(name: str) -> str:
    """'Zonovan Knight Jr.' -> 'knight'; '' without one."""
    return (_tokens(name or "") or [""])[-1]


def _norm_pos(pos):
    if not pos:
        return None
    p = pos.strip().upper()
    return _POS.get(p, p)


def _variants(name: str) -> list[str]:
    """Search keys to try, most literal first."""
    toks = _tokens(name)
    if not toks:
        return []
    keys = ["".join(toks)]
    first, rest = toks[0], "".join(toks[1:])
    alts = []
    if first in FIRST:
        alts.append(FIRST[first])
    alts += _FIRST_REV.get(first, [])
    keys += [a + rest for a in alts]
    # nickname table applies to any variant
    for k in list(keys):
        if k in NICKNAMES:
            keys.append(NICKNAMES[k])
    return list(dict.fromkeys(keys))


def _exists(con, pid) -> bool:
    return con.execute("SELECT 1 FROM players WHERE player_id=?", (pid,)).fetchone() is not None


def _pick(cands, team, pos):
    """cands: rows of players. Return the single best player_id or None if ambiguous."""
    if not cands:
        return None

    def score(c):
        s = 0
        if team and c["team"] == team:
            s += 4
        if pos and c["position"] == pos:
            s += 2
        if c["team"]:
            s += 1
        if (c["status"] or "") == "Active":
            s += 1
        return s

    ranked = sorted(cands, key=score, reverse=True)
    if len(ranked) == 1:
        c = ranked[0]
        # lone candidate: reject only when position AND team both disagree
        if pos and c["position"] != pos and not (team and c["team"] == team):
            return None
        return c["player_id"]
    top, second = score(ranked[0]), score(ranked[1])
    if top > second and (ranked[0]["team"] == team or (pos and ranked[0]["position"] == pos)):
        return ranked[0]["player_id"]
    return None


def _by_search(con, key):
    return con.execute("SELECT * FROM players WHERE search_name=?", (key,)).fetchall()


def _resolve_def(con, name, team):
    if team and _exists(con, team):
        return team
    toks = _tokens(name or "")
    if toks:
        r = con.execute("SELECT player_id FROM players WHERE position='DEF' AND (search_name=? OR search_name LIKE ?)",
                        ("".join(toks), "%" + toks[-1])).fetchall()
        if len(r) == 1:
            return r[0][0]
    return None


def _cache_get(con, source, key):
    r = con.execute("SELECT player_id FROM player_aliases WHERE source=? AND source_key=?", (source, key)).fetchone()
    if r and _exists(con, r[0]):
        return r[0]
    return None


def _cache_put(con, source, key, pid):
    con.execute("INSERT OR REPLACE INTO player_aliases(source, source_key, player_id) VALUES(?,?,?)", (source, key, pid))


def resolve(con, source, name, team=None, position=None, source_id=None):
    team = norm_team(team) if team else None
    pos = _norm_pos(position)
    sid = str(source_id) if source_id not in (None, "") else None

    # 1. direct ids
    if sid:
        pid = _cache_get(con, source, sid)
        if not pid:
            col = {"nflverse": "gsis_id", "espn": "espn_id", "sleeper": "player_id"}.get(source)
            if col:
                r = con.execute(f"SELECT player_id FROM players WHERE {col}=?", (sid,)).fetchone()
                pid = r[0] if r else None
        if pid:
            return pid

    # 2. defenses
    if pos == "DEF":
        pid = _resolve_def(con, name, team)
        if pid:
            return pid

    sn = search_name(name or "")
    if not sn:
        return None
    key = f"{sn}|{team or ''}"
    pid = _cache_get(con, source, key)
    if pid:
        return pid

    pid = _match_name(con, name, team, pos)
    if pid:
        with con:
            _cache_put(con, source, key, pid)
            if sid:
                _cache_put(con, source, sid, pid)
    return pid


def _match_name(con, name, team, pos):
    variants = _variants(name)
    # exact (and nickname) search_name match
    for k in variants:
        pid = _pick(_by_search(con, k), team, pos)
        if pid:
            return pid
    # team + last name fallback
    toks = _tokens(name)
    if team and len(toks) >= 2:
        last, first = toks[-1], toks[0]
        cands = []
        for c in con.execute("SELECT * FROM players WHERE team=?", (team,)):
            ct = _tokens(c["full_name"])
            if ct and ct[-1] == last and (not pos or c["position"] == pos):
                cands.append((c, ct[0]))
        if len(cands) == 1:
            c, cf = cands[0]
            if cf[0] == first[0] or cf.startswith(first) or first.startswith(cf) or pos:
                return c["player_id"]
        elif len(cands) > 1:
            sub = [c for c, cf in cands if cf[0] == first[0]]
            if len(sub) == 1:
                return sub[0]["player_id"]
    return None


def _summ(total, unmatched):
    n = sum(unmatched.values())
    return {"total": total, "matched": total - n, "rate": round((total - n) / total, 4) if total else None,
            "unmatched": [f"{k} x{v}" if v > 1 else k for k, v in sorted(unmatched.items(), key=lambda kv: -kv[1])]}


def resolve_all(con) -> dict:
    out = {}

    # props (rotowire etc.)
    un = {}
    total = con.execute("SELECT COUNT(*) FROM props").fetchone()[0]
    rows = con.execute("SELECT DISTINCT raw_name, team FROM props WHERE player_id IS NULL").fetchall()
    with con:
        for r in rows:
            pid = resolve(con, "rotowire", r["raw_name"], r["team"])
            if pid:
                con.execute("UPDATE props SET player_id=? WHERE player_id IS NULL AND raw_name=? AND team IS ?",
                            (pid, r["raw_name"], r["team"]))
    for r in con.execute("SELECT raw_name, team, COUNT(*) n FROM props WHERE player_id IS NULL GROUP BY 1,2"):
        un[f"{r['raw_name']} ({r['team']})"] = r["n"]
    out["props"] = _summ(total, un)

    # DK salaries
    un = {}
    total = con.execute("SELECT COUNT(*) FROM dk_salaries").fetchone()[0]
    rows = con.execute("SELECT DISTINCT name, team, position FROM dk_salaries WHERE player_id IS NULL").fetchall()
    with con:
        for r in rows:
            pid = resolve(con, "draftkings", r["name"], r["team"], r["position"])
            if pid:
                con.execute("UPDATE dk_salaries SET player_id=? WHERE player_id IS NULL AND name=? AND team=? AND position=?",
                            (pid, r["name"], r["team"], r["position"]))
    for r in con.execute("SELECT name, team, position, salary FROM dk_salaries WHERE player_id IS NULL ORDER BY salary DESC"):
        un[f"{r['name']} ({r['team']} {r['position']} ${r['salary']})"] = 1
    out["dk_salaries"] = _summ(total, un)

    # injuries
    un = {}
    total = con.execute("SELECT COUNT(*) FROM injuries").fetchone()[0]
    rows = con.execute("SELECT DISTINCT source, raw_name, team FROM injuries WHERE player_id IS NULL").fetchall()
    with con:
        for r in rows:
            pid = resolve(con, r["source"], r["raw_name"], r["team"])
            if pid:
                con.execute("UPDATE injuries SET player_id=? WHERE player_id IS NULL AND source=? AND raw_name=? AND team IS ?",
                            (pid, r["source"], r["raw_name"], r["team"]))
    for r in con.execute("SELECT raw_name, team, COUNT(*) n FROM injuries WHERE player_id IS NULL GROUP BY 1,2"):
        un[f"{r['raw_name']} ({r['team']})"] = r["n"]
    out["injuries"] = _summ(total, un)

    # nflverse weekly stats: gsis_id join first, then name fallback for fantasy positions
    with con:
        con.execute("""UPDATE player_week_stats SET player_id=(SELECT p.player_id FROM players p
                       WHERE p.gsis_id=player_week_stats.gsis_id LIMIT 1) WHERE player_id IS NULL""")
    rows = con.execute(f"""SELECT DISTINCT gsis_id, name, team, position FROM player_week_stats
                          WHERE player_id IS NULL AND position IN ({",".join(repr(x) for x in _STAT_POS)})""").fetchall()
    with con:
        for r in rows:
            pid = resolve(con, "nflverse", r["name"], r["team"], r["position"], source_id=r["gsis_id"])
            if pid:
                con.execute("UPDATE player_week_stats SET player_id=? WHERE player_id IS NULL AND gsis_id=?", (pid, r["gsis_id"]))
    # rate is over fantasy positions only (OL/P/etc. are not in `players`)
    fp_pos = f"position IN ({','.join(repr(x) for x in _STAT_POS)})"
    total = con.execute(f"SELECT COUNT(*) FROM player_week_stats WHERE {fp_pos}").fetchone()[0]
    un = {}
    for r in con.execute(f"""SELECT name, team, position, COUNT(*) n, SUM(COALESCE(rush_att,0)+COALESCE(targets,0)+COALESCE(pass_att,0)) u
                            FROM player_week_stats WHERE player_id IS NULL AND {fp_pos} GROUP BY gsis_id ORDER BY u DESC"""):
        un[f"{r['name']} ({r['team']} {r['position']})"] = r["n"]
    out["player_week_stats"] = _summ(total, un)
    return out


if __name__ == "__main__":
    from fp.db import connect
    res = resolve_all(connect())
    for t, s in res.items():
        print(f"{t}: {s['matched']}/{s['total']} ({s['rate']})")
        for u in s["unmatched"][:40]:
            print("   unmatched:", u)
