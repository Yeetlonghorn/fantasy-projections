"""Sleeper player universe + injury statuses. CLI: python -m fp.ingest.sleeper"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

from fp.db import connect
from fp.ingest.sites import ONE_REQUEST
from fp.names import search_name
from fp.teams import norm_team

URL = "https://api.sleeper.app/v1/players/nfl"
RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
POSITIONS = {"QB", "RB", "WR", "TE", "K", "DEF"}
# Sleeper defensive positions -> fantasy IDP positions
IDP_MAP = {
    "LB": "LB", "ILB": "LB", "OLB": "LB", "MLB": "LB",
    "CB": "DB", "S": "DB", "FS": "DB", "SS": "DB", "DB": "DB",
    "DL": "DL", "DE": "DL", "DT": "DL",
}
FANTASY_POS = POSITIONS | set(IDP_MAP.values())


def map_position(p: dict) -> str | None:
    """Fantasy position for a Sleeper player, or None to skip. Offense/K/DEF keep their position; IDP positions are
    collapsed to LB/DB/DL. Offense/K wins over IDP (Travis Hunter: position DB, fantasy_positions WR/DB -> WR)."""
    pos = p.get("position")
    fps = p.get("fantasy_positions") or []
    if pos in POSITIONS:
        return pos
    # FB / two-way players: prefer an offensive fantasy position
    off = next((x for x in fps if x in POSITIONS - {"DEF"}), None)
    if off:
        return off
    for x in [pos, *fps]:
        if x in IDP_MAP:
            return IDP_MAP[x]
    return None


def _get(url: str, name: str):
    with ONE_REQUEST["sleeper"]:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / name).write_bytes(r.content)
    return r.json()


def load_players(con, data: dict) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows, inj = [], []
    for pid, p in data.items():
        pos = map_position(p)
        if pos is None:
            continue
        if p.get("position") not in POSITIONS and not p.get("team"):
            continue
        team = norm_team(p.get("team"))
        if pos == "DEF":
            name = f"{p.get('first_name', '')} {p.get('last_name', '')}".strip() or pid
            pid = norm_team(pid) or pid
            team = norm_team(pid) or team
            status = "Active"
        else:
            name = p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
            status = p.get("status")
        if not name:
            continue
        rows.append((
            str(p.get("player_id") or pid) if pos != "DEF" else pid, name, search_name(name), pos, team,
            p.get("gsis_id"), str(p["espn_id"]) if p.get("espn_id") else None, status, now,
        ))
        if p.get("injury_status"):
            inj.append((rows[-1][0], name, team, p["injury_status"], p.get("injury_notes") or p.get("injury_body_part"),
                        "sleeper", now, p.get("news_updated")))
    with con:
        con.executemany(
            """INSERT INTO players(player_id,full_name,search_name,position,team,gsis_id,espn_id,status,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(player_id) DO UPDATE SET full_name=excluded.full_name, search_name=excluded.search_name,
               position=excluded.position, team=excluded.team, gsis_id=excluded.gsis_id, espn_id=excluded.espn_id,
               status=excluded.status, updated_at=excluded.updated_at""", rows)
        con.execute("DELETE FROM injuries WHERE source='sleeper'")
        con.executemany("INSERT INTO injuries(player_id,raw_name,team,status,detail,source,updated_at,news_updated) "
                        "VALUES(?,?,?,?,?,?,?,?)", inj)
    return len(rows)


def download_players() -> dict:
    return _get(URL, "sleeper_players.json")


def fetch_players(con) -> int:
    return load_players(con, download_players())


if __name__ == "__main__":
    c = connect()
    n = fetch_players(c)
    n_inj = c.execute("SELECT COUNT(*) FROM injuries WHERE source='sleeper'").fetchone()[0]
    print(f"players upserted: {n}; sleeper injuries: {n_inj}")
