"""Actual EV (ADR 0033): what the Owner's entries in a finished contest were worth before the games, against the
lineups the field really entered.

The opponents are every other entry in the uploaded full results file (ADR 0026), so the real ownership, and which
players were drafted together, is in it exactly; no simulated field is needed. The players' points are drawn as for
Cash % (fp.dfs.cash): each player's saved simulated DK points from the last projection before his own game started,
players of one real game moving together. The actual scores are never used.

Share of a prize per simulated night, with g entries ahead, e others tied and k places paid: (k - g) / (e + 1),
between 0 and 1, as DraftKings splits tied places. EV = prize x that share's average - entry fee.

Only contests where every paid place wins the same: DraftKings' files hold the prize pool and the places paid, not
the prize of each place, so a GPP cannot be worked out from them.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import timedelta
from typing import Dict, List, Optional, Sequence

import numpy as np

from fp import contests
from fp.dfs import cash, cash_eval, ownership, ownership_tuning
from fp.model.simulate import unpack_quantiles
from fp.names import search_name

# A run from before simulated numbers were saved is simulated again from its stat means. If the result is further than
# this many DK points from the mean or Ceiling the site showed, the rebuild is wrong and is refused.
MAX_REBUILD_GAP = 1.5


# --------------------------------------------------------------------------- the simulation (pure)
def prize_shares(draws: np.ndarray, lineups: Sequence[Sequence[int]], mine: Sequence[int], paid: int) -> np.ndarray:
    """[mine]: average share of one prize. draws [players + 1, n], the last row all 0 for an empty spot; lineups: row
    numbers in draws, one lineup per entry of the contest; mine: which entries to judge, each against all others."""
    size = max(len(lu) for lu in lineups)
    empty = draws.shape[0] - 1
    idx = np.array([sorted(list(lu) + [empty] * (size - len(lu))) for lu in lineups])
    mine = np.asarray(mine, dtype=int)
    entries, n = len(lineups), draws.shape[1]
    total = np.zeros(len(mine))
    for a in range(0, n, 200):      # in blocks: a big field times every night does not fit in memory
        block = draws[:, a:a + 200]
        score = np.zeros((entries, block.shape[1]))
        for spot in range(size):    # one fixed order, so two identical lineups score exactly the same
            score += block[idx[:, spot]]
        order = np.sort(score, axis=0)
        for s in range(block.shape[1]):
            me = score[mine, s]
            hi = np.searchsorted(order[:, s], me, side="right")
            tied = hi - np.searchsorted(order[:, s], me, side="left")       # himself included
            total += np.clip((paid - (entries - hi)) / tied, 0.0, 1.0)
    return total / n


# --------------------------------------------------------------------------- from the databases
def final_run(con, sl: dict) -> Optional[int]:
    """The run holding every player's last projection before his own game: started games are copied unchanged into
    later runs (ADR 0005), so it is the last run before the slate's last start. None = no projections before lock."""
    second = timedelta(seconds=1)
    if ownership.run_at(con, sl, sl["lock"] - second) is None:
        return None
    return ownership.run_at(con, sl, sl["starts"][-1] - second)


def _rebuild(con, sl: dict, run_id: int) -> Dict[str, dict]:
    """{player_id: {q, saved, rebuilt}} for a run without saved simulated numbers."""
    if sl["sport"] == "nfl":
        return cash_eval.rebuilt_nfl(con, run_id, *sl["key"])     # a frozen player's stat means are copied along
    out: Dict[str, dict] = {}
    source = defaultdict(set)
    for r in con.execute("SELECT player_id, COALESCE(frozen_run_id, run_id) AS src FROM fp_projections"
                         " WHERE run_id=? AND scoring='dk'", (run_id,)):
        source[r["src"]].add(r["player_id"])
    for src, ids in source.items():
        try:
            got = cash_eval.rebuilt_nba(con, src, sl["key"][0])
        except ValueError:
            raise ValueError("This slate's projections were saved without the simulated numbers this needs.")
        out.update({pid: p for pid, p in got.items() if pid in ids})
    return out


def load_players(con, sl: dict, run_id: int) -> tuple:
    """(the slate's players for the simulation, True when the simulated numbers had to be rebuilt)."""
    players = cash.load_players(con, sl["sport"], sl["gid"], run_id)
    if sl["sport"] == "nfl":     # the injuries table only knows today's statuses, not those of a past week
        for p in players:
            p["out"] = False
    need = [p for p in players if p["q"] is None and p["proj"] is not None and not p["out"]]
    if not need:
        return players, False
    got = _rebuild(con, sl, run_id)
    used = False
    for p in need:
        g = got.get(p["player_id"])
        if g is None or g["q"] is None:
            continue
        gaps = [abs(a - b) for a, b in zip(g["saved"], g["rebuilt"])]      # mean, Ceiling
        if max(gaps[:1] if g["tagged"] else gaps) > MAX_REBUILD_GAP:       # a tagged player's saved Ceiling has his
                                                                           # chance to sit in it, ours is if he plays
            raise ValueError("This slate's projections were saved without the simulated numbers this needs.")
        p["q"], used = g["q"], True
    return players, used


def field_lineups(entries: List[dict], sport: str, players: List[dict]) -> List[List[int]]:
    """Each entry's lineup as positions in players. A name two players share goes to the one who fits the slot."""
    by_name = defaultdict(list)
    for i, p in enumerate(players):
        by_name[search_name(p["name"])].append(i)
    out = []
    for e in entries:
        lu = []
        for slot, name in contests.parse_lineup(e["lineup"], sport):
            have = by_name.get(search_name(name))
            if not have:
                raise ValueError("%s is not on the saved salary slate." % name)
            lu.append(next((i for i in have if slot in players[i]["roster_positions"].split("/")), have[0]))
        out.append(lu)
    return out


def work_out(fcon, con, key: str, n: int = cash.N_SIMS, everyone: bool = False) -> dict:
    """The actual EV of the Owner's entries in one contest; ValueError with a plain reason when it can't be done.
    fcon = fp.db (the contests), con = the sport's database. everyone: judge every entry (for checking the method).
    {entries {entry_key: {cash 0-1, ev $}}, prize, break_even, field, draft_group_id, run_id, rebuilt, missing}."""
    info = contests.ev_contest(fcon, key)
    if info["problem"]:
        raise ValueError(info["problem"])
    sport, paid = info["sport"], info["paid"]
    entries = [dict(r) for r in fcon.execute("SELECT entry_key, lineup FROM dk_contest_standings WHERE contest_key=?"
                                             " ORDER BY entry_key", (key,))]
    if len(entries) != info["entries"]:
        raise ValueError("The results file has %d of the contest's %d entries." % (len(entries), info["entries"]))
    real = ownership_tuning.actual_ownership(fcon, key)
    gid = ownership_tuning.match_slate(con, sport, info["date"], real)
    sl = ownership.slate(con, sport, gid) if gid is not None else None
    if sl is None:
        raise ValueError("No saved salary slate matches this contest.")
    run_id = final_run(con, sl)
    if run_id is None:
        raise ValueError("No projections were saved before this slate started.")
    players, rebuilt = load_players(con, sl, run_id)
    lineups = field_lineups(entries, sport, players)
    mine = [i for i, e in enumerate(entries) if everyone or e["entry_key"] in info["fees"]]
    if not mine:
        raise ValueError("None of your entries are in the results file.")
    if not any(p["q"] is not None for p in players):
        raise ValueError("This slate's projections were saved without the simulated numbers this needs.")
    draws, _ = cash.slate_draws(sport, players, (gid, run_id), n)
    share = prize_shares(draws, lineups, mine, paid)
    prize = info["prize"]
    drafted = {i for lu in lineups for i in lu}
    missing = [{"name": players[i]["name"], "own": round(real.get(search_name(players[i]["name"]), 0.0), 1)}
               for i in drafted if players[i]["q"] is None or players[i]["out"]]
    fee = info["fee"]
    return {"entries": {entries[i]["entry_key"]: {
                "cash": round(float(s), 4),
                "ev": round(float(prize * s - info["fees"].get(entries[i]["entry_key"], fee)), 4)}
                for i, s in zip(mine, share)},
            "prize": round(prize, 2), "break_even": round(fee / prize, 4), "field": len(entries),
            "draft_group_id": gid, "run_id": run_id, "rebuilt": rebuilt,
            "missing": sorted(missing, key=lambda m: (-m["own"], m["name"]))}


def update(fcon, con, key: str) -> dict:
    """Work it out and save it; the same contest and projections always give the same numbers."""
    got = work_out(fcon, con, key)
    contests.save_ev(fcon, key, got)
    return got
