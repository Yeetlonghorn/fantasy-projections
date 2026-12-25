"""Scores the Owner's uploaded double-ups for the scorecard (fp.scorecard, ADR 0033): our simulated field and Cash %
against the real field.

Only what was known before lock is used: the last projection run before lock, with the simulated numbers it saved, and
the last ownership whose projections were read before lock, with its lineups (as on the site, those are simulated again
when that last run ruled one of their players out). TUNED = the first ten contests: the ownership settings were
fitted on them (ADR 0030) and nothing was saved before their lock yet, so everything is worked out again from their
last run before lock (fp.dfs.cash_eval). They are shown as tuning and never count. An NFL player ruled Out before lock
is played as active: past injuries are not stored.

Every entry of the results file gets three numbers: Cash % against our field (what the site would have said), Cash %
against the real field (every entry against all the others in the same simulated games, no random opponents), and
whether it cashed. A multi entry double-up's ownership is scored on the multi entry numbers saved before lock (before
ADR 0040 there were none: then on the double-up numbers the site showed), its Cash % always on the single entry field,
which is what Cash % plays against. Contest results live in fp.db for both sports, and so do these rows.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from fp import scorecard
from fp.dfs import cash, cash_eval, field, ownership
from fp.dfs import ownership_tuning as tuning
from fp.dfs.settings import DOUBLE_UP, steepness
from fp.names import search_name

TUNED = frozenset(("198612516", "198649597", "198675548", "198784129", "198787995", "198793929", "198813326", "198815765",
                   "198848986", "198967781"))
MIN_ENTRIES = 50
MIN_READ = 0.9              # share of the entries whose lineup we must be able to read
POPULAR = 10.0              # percent owned, in our field or the real one
GIVEN = (0.55, 0.65)        # "lineups given 60%"
METHOD = 1                  # raise it when the scoring changes: every contest is then scored again


class CannotScore(ValueError):
    """The plain reason a contest gets no numbers."""


# --------------------------------------------------------------------------- pure
def against_each_other(scores: np.ndarray, entries: int, paid: int) -> np.ndarray:
    """scores [entries we have, simulated games] -> each entry's Cash % against all the others. The few entries whose
    lineup we could not read are taken to be like the rest."""
    f, n = scores.shape
    k = (entries - 1) / (f - 1)
    ranked = np.sort(scores, axis=0)
    won = np.empty(scores.shape)
    for s in range(n):
        lo = np.searchsorted(ranked[:, s], scores[:, s], side="left")
        hi = np.searchsorted(ranked[:, s], scores[:, s], side="right")
        won[:, s] = np.clip((paid - (f - hi) * k) / ((hi - lo - 1) * k + 1), 0.0, 1.0)
    return won.mean(axis=1)


def field_points(lineups: List[List[int]], players: List[dict]) -> float:
    """Average projected points of a field's lineups (its strength); a player who is out or has no projection adds 0."""
    pts = {p["dk_player_id"]: 0.0 if p["out"] else p["proj"] or 0.0 for p in players}
    return float(np.mean([sum(pts.get(d, 0.0) for d in lu) for lu in lineups]))


def measure(sport: str, players: List[dict], simulated: List[dict], entries: List[dict], our_field: List[List[int]], own: Dict[int, float],
            base: Dict[int, float], actual: Dict[str, float], contest: dict, seed: Tuple[int, int],
            cash_field: Optional[List[List[int]]] = None) -> Dict[str, scorecard.Row]:
    """One contest's rows. simulated = the players the simulated games are drawn for. cash_field = the field Cash % was
    played against, when it is not the contest type's own (our_field). Each contest weighs the same in a measure, except the lineups given 60%, which are counted."""
    ids = [e["ids"] for e in entries]
    cashed = np.array([e["cashed"] for e in entries], dtype=float)
    said = lambda s: np.array([x["cash"] for x in cash.simulate(sport, simulated, ids, cash_field or our_field, contest, seed=s)["lineups"]])  # noqa: E731
    ours, again = said(seed), said(tuple(seed) + (1,))
    scores, _rng = cash.slate_scores(sport, simulated, [ids], seed)
    real = against_each_other(scores[0], int(contest["entries"]), int(contest["paid"]))
    brier = float(((ours - cashed) ** 2).mean())
    guess = float(((contest["paid"] / contest["entries"] - cashed) ** 2).mean())

    real_own = field.ownership(ids)
    field_own = field.ownership(our_field)
    popular = [d for d in set(real_own) | set(field_own) if max(real_own.get(d, 0.0), field_own.get(d, 0.0)) >= POPULAR]
    target = tuning.scored_players(players, actual)
    given = (ours >= GIVEN[0]) & (ours < GIVEN[1])
    rows = {
        "own.cash_err": (100 * float(abs(ours - real).mean()), 1.0, len(ids)),
        "own.strength": (abs(field_points(our_field, players) - field_points(ids, players)), 1.0, len(ids)),
        "own.popular": (tuning.average_miss(field_own, [(d, real_own.get(d, 0.0)) for d in popular]), 1.0, len(popular)),
        "own.popular_luck": (tuning.sampling_miss([(d, real_own.get(d, 0.0)) for d in popular], len(ids)), 1.0, len(popular)),
        "own.beats": (tuning.average_miss(base, target) - tuning.average_miss(own, target), 1.0, len(target)),
        "cash.better": (guess - brier, guess, len(ids)),
        "cash.draws": (100 * float(abs(ours - again).mean()), 1.0, len(ids))}
    if given.any():
        rows["cash.given60"] = (float(cashed[given].sum()), float(given.sum()), int(given.sum()))
    return {k: r for k, r in rows.items() if np.isfinite(r[0]) and r[1] > 0}    # nobody 10%+ owned: no such row


# --------------------------------------------------------------------------- what the site had before lock
def _rebuilt(con, c: dict, sl: dict, run_id: int) -> dict:
    if c["sport"] == "nba":
        day = con.execute("SELECT game_day FROM projection_runs WHERE run_id=?", (run_id,)).fetchone()[0]
        proj = cash_eval.rebuilt_nba(con, run_id, day)
    else:
        proj = cash_eval.rebuilt_nfl(con, run_id, *sl["key"])
    players = cash_eval.slate_players(con, c["sport"], c["gid"], proj)
    lineups = field.simulate(c["sport"], players, ownership.settings_for(c["sport"], sl["games"]), ownership.N_LINEUPS,
                             seed=c["gid"])
    own = field.ownership(lineups)
    return {"players": players, "simulated": [p for p in players if p["proj"] is not None], "field": lineups,
            "seed": (c["gid"], 0),
            "own": {p["dk_player_id"]: own.get(p["dk_player_id"], 0.0) for p in players if ownership.has_projection(p)},
            "base": field.baseline(c["sport"], players, steepness(DOUBLE_UP, c["sport"]))}


def _saved_field(con, c: dict, before: dict, players: List[dict], run_id: int) -> List[List[int]]:
    """The lineups of a saved update; simulated again with the settings it was saved with when the last run before lock
    ruled one of their players out, as cash.field_for does."""
    lineups, out = before["lineups"], {p["dk_player_id"] for p in players if p["out"]}
    if run_id != before["run_id"] and any(d in out for lu in lineups for d in lu):
        lineups = field.simulate(c["sport"], ownership.load_players(con, c["sport"], c["gid"], run_id),
                                 before["settings"], ownership.N_LINEUPS, seed=c["gid"])
    return lineups


def _saved(con, c: dict, sl: dict, run_id: int) -> dict:
    single = ownership.at_lock(con, c["sport"], c["gid"])
    before = (ownership.at_lock(con, c["sport"], c["gid"], c["kind"]) if c["kind"] != DOUBLE_UP else None) or single
    if before is None or single is None:
        raise CannotScore("no ownership was saved before lock")
    if not before["lineups"] or not single["lineups"]:
        raise CannotScore("the lineups simulated before lock were not kept")
    players = cash.load_players(con, c["sport"], c["gid"], run_id)
    if not any(p["q"] is not None for p in players):
        raise CannotScore("no simulated scores were saved before lock")
    ours = _saved_field(con, c, before, players, run_id)
    return dict(before, field=ours, players=players, simulated=players, seed=(c["gid"], run_id),
                cash_field=ours if before is single else _saved_field(con, c, single, players, run_id))


def score(fcon, con, c: dict) -> Tuple[Dict[str, scorecard.Row], Dict[str, Any]]:
    """One contest from ownership_tuning.contests -> (rows, info for the page). con = its sport's database."""
    e = fcon.execute("SELECT contest_entries, places_paid, entry_fee, prize_pool FROM dk_entries WHERE contest_key=?"
                     " LIMIT 1", (c["contest_key"],)).fetchone()
    if not (e["contest_entries"] and e["places_paid"] and e["entry_fee"] and e["prize_pool"]):
        raise CannotScore("the entry history has no size, places paid, fee or prize for it")
    contest = {"entries": e["contest_entries"], "paid": e["places_paid"], "fee": e["entry_fee"],
               "prize": e["prize_pool"] / e["places_paid"]}
    sl = ownership.slate(con, c["sport"], c["gid"])
    run_id = ownership.run_at(con, sl, sl["lock"] - timedelta(seconds=1))
    if run_id is None:
        raise CannotScore("no projections were saved before lock")
    had = (_rebuilt if c["contest_key"] in TUNED else _saved)(con, c, sl, run_id)
    if c["sport"] == "nfl":     # today's injury list is not what was known before that lock
        for p in had["players"]:
            p["out"] = False
    entries = cash_eval.entries_of(fcon, c, had["players"])
    if len(entries) < max(2, MIN_READ * c["entries"]):
        raise CannotScore("only %d of its %d lineups match the slate's players" % (len(entries), c["entries"]))
    rows = measure(c["sport"], had["players"], had["simulated"], entries, had["field"], had["own"], had["base"], c["actual"], contest,
                   had["seed"], had.get("cash_field"))
    unknown = [[p["name"], round(c["actual"].get(search_name(p["name"]), 0.0))] for p in had["players"]
               if p["proj"] is None and c["actual"].get(search_name(p["name"]), 0.0) >= POPULAR]
    games = sorted({p["game_id"] for p in had["players"] if p["game_id"]})
    return rows, {"gid": c["gid"], "games": games, "run_id": run_id, "read": len(entries), "no_projection": sorted(unknown, key=lambda x: -x[1])}


# --------------------------------------------------------------------------- every upload
def _source(fcon, key: str) -> list:
    """What a contest's score depends on; it is scored again when this changes (a new upload, or its entry history)."""
    r = fcon.execute("SELECT imported_at, n_entries FROM dk_contest_results WHERE contest_key=?", (key,)).fetchone()
    e = fcon.execute("SELECT contest_name, contest_date, game_type, contest_entries, places_paid, entry_fee, prize_pool"
                     " FROM dk_entries WHERE contest_key=? ORDER BY entry_key LIMIT 1", (key,)).fetchone()
    return [METHOD, list(r), list(e) if e else None]


def due(fcon, ncon) -> List[str]:
    """Uploaded NFL and NBA contests that are not scored yet, whose files changed since, or whose missing salary slate
    is there now."""
    have = {r[0]: json.loads(r[1]) for r in fcon.execute("SELECT slate, info FROM scorecard_slates WHERE kind='contest'")}
    keys = [r[0] for r in fcon.execute("SELECT contest_key FROM dk_contest_results WHERE sport IN ('nfl','nba')"
                                       " ORDER BY contest_key")]
    return [k for k in keys if k not in have or have[k]["source"] != _source(fcon, k)
            or (have[k]["why"] == "not scored: " + tuning.NO_SLATE and tuning.contest(fcon, ncon, k)[0])]


def score_due(fcon, ncon, now: Optional[datetime] = None, log: Callable = print) -> List[str]:
    """Score every contest due. One that can't be scored is stored with its reason, and tried again when its files
    change."""
    done = []
    for key in due(fcon, ncon):
        r = fcon.execute("SELECT r.sport, r.n_entries, MIN(e.contest_name) AS name, MIN(e.contest_date) AS date"
                         " FROM dk_contest_results r LEFT JOIN dk_entries e ON e.contest_key=r.contest_key"
                         " WHERE r.contest_key=?", (key,)).fetchone()
        info: Dict[str, Any] = {"source": _source(fcon, key), "name": r["name"], "entries": r["n_entries"],
                                "tuning": key in TUNED, "why": None}
        rows: Dict[str, scorecard.Row] = {}
        try:
            c, why = tuning.contest(fcon, ncon, key)
            if c is None:
                raise CannotScore(why)
            rows, more = score(fcon, ncon if c["sport"] == "nba" else fcon, c)
            info.update(more)
            if key in TUNED:
                info["why"] = "tuning, doesn't count"
            elif r["n_entries"] < MIN_ENTRIES:
                info["why"] = "under %d entries, doesn't count" % MIN_ENTRIES
        except CannotScore as e:
            info["why"] = "not scored: %s" % e
        except Exception as e:  # one odd contest must not stop the others
            log("[FAIL] scorecard, contest %s: %r" % (key, e))
            rows = {}
            info.update(source=None, why="not scored: something went wrong, it is tried again")
        try:
            scorecard.save(fcon, r["sport"], "contest", key, r["date"] or "", rows, info, counted=info["why"] is None, now=now)
            done.append(key)
        except Exception as e:  # e.g. the database was busy: tried again next time
            log("[FAIL] scorecard, saving contest %s: %r" % (key, e))
    return done
