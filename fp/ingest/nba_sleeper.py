"""Sleeper NBA players. CLI: python -m fp.ingest.nba_sleeper"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import requests

from fp import nba_db
from fp.ingest.sites import ONE_REQUEST
from fp.names import search_name
from fp.nba_teams import norm_team

URL = "https://api.sleeper.app/v1/players/nba"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
_POS = ["PG", "SG", "SF", "PF", "C"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_players(data: dict) -> list[tuple]:
    """Rows (player_id, full_name, search_name, position, team, status, injury_status) for rostered, non-DEF players."""
    out = []
    for key, p in data.items():
        team = norm_team(p.get("team"))
        if not team or p.get("position") == "DEF":
            continue
        name = p.get("full_name") or " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x)
        if not name:
            continue
        fp_ = p.get("fantasy_positions") or [p.get("position")]
        pos = "/".join(x for x in _POS if x in fp_) or None
        out.append((str(p.get("player_id") or key), name, search_name(name), pos, team, p.get("status"),
                    p.get("injury_status") or None))
    return out


def load_players(con, data: dict) -> int:
    rows = parse_players(data)
    now = _now()
    if not rows:
        raise ValueError("Sleeper NBA payload had no rostered players")
    ids = [r[0] for r in rows]
    with con:
        rostered = con.execute("SELECT COUNT(*) FROM players WHERE team IS NOT NULL").fetchone()[0]
        con.executemany(
            "INSERT INTO players(player_id, full_name, search_name, position, team, status, injury_status, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(player_id) DO UPDATE SET full_name=excluded.full_name, "
            "search_name=excluded.search_name, position=excluded.position, team=excluded.team, "
            "status=excluded.status, injury_status=excluded.injury_status, updated_at=excluded.updated_at",
            [r + (now,) for r in rows])
        if len(rows) * 2 < rostered:  # suspiciously short payload: upsert only, do not un-roster
            return len(rows)
        con.execute("CREATE TEMP TABLE IF NOT EXISTS _keep(player_id TEXT PRIMARY KEY)")
        con.execute("DELETE FROM _keep")
        con.executemany("INSERT OR IGNORE INTO _keep(player_id) VALUES(?)", [(i,) for i in ids])
        con.execute("UPDATE players SET team=NULL, updated_at=? WHERE team IS NOT NULL "
                    "AND player_id NOT IN (SELECT player_id FROM _keep)", (now,))
        con.execute("DROP TABLE _keep")
    return len(rows)


def fetch_players(con) -> int:
    with ONE_REQUEST["sleeper"]:
        r = requests.get(URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / "nba_sleeper_players.json").write_bytes(r.content)
    return load_players(con, r.json())


if __name__ == "__main__":
    print("players:", fetch_players(nba_db.connect()))
