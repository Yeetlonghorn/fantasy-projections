"""Usage model: fills the stats markets don't cover and makes each team add up.

Per team:
  1. Team totals (team.py), overridden by the starting QB's markets where they exist
     (pass_att / pass_cmp / pass_yds / pass_tds / pass_int). Team targets = 0.94 * pass_att.
  2. Each active player gets a raw target share and carry share from his last <= 6 games
     (weights 0.85^i, shrunk toward a position replacement share with 0.6 pseudo-games). Players with no
     history get the replacement share (cut 90% if DK has salaries for the team but not for him, 75% if
     the team has no DK salaries at all).
     Out / IR / Doubtful / PUP / Suspended -> 0, Questionable -> x0.85 (an Out left over from last week -> x1
     until there is news, fp.injuries); shares are re-normalized over the
     active roster, which redistributes the missing volume. Backup QBs get nothing.
  3. Players with a volume market (rec / rec_yds -> targets, rush_att / rush_yds -> carries) claim
     volume = market / efficiency. Everyone else splits the residual (team volume - claimed) in
     proportion to share, with the scale clipped to [0.5, 1.6] so one bad prop can't zero out a team.
  4. rec, rec_yds, rush_yds, rec_tds, rush_tds: market players use their market (or market volume x
     efficiency); non-market players' raw (volume x shrunk efficiency) is scaled to the team residual
     (clip [0.75, 1.33] for rec/yards, [0.6, 1.6] for TDs; model catches capped at 92% of targets).
     anytime_td lambda is split into rush/rec TDs by volume x TD-rate. Finally each team's rush-TD and
     rec-TD groups are re-leveled halfway toward the team expectation (QB pass_tds market / implied
     points), keeping the props' relative split (on real week-13 data props summed ~15-20% high).
  5. Passing reconciliation: receivers' rec_yds / rec / rec_tds and the QB's pass_yds / pass_cmp /
     pass_tds meet at a 50/50 blend; receivers scaled proportionally, QB set to the team number.
  6. Small base rates: fumbles_lost per touch, two_pt (QB 0.04, others 0.07 x TD share).
Every output value carries source 'market' (driven by the player's own props) or 'model'.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict

from fp.markets import PROJECTED_STATS

OUT_STATUSES = {"out", "ir", "doubtful", "pup", "suspended", "injured reserve", "physically unable to perform",
                "nfi", "covid-19", "reserve/covid-19"}
QUESTIONABLE_FACTOR = 0.85
DECAY = 0.85
N_GAMES = 6
TARGETS_PER_ATT = 0.94
# clip ranges for scaling non-market players to the team residual
VOL_CLIP = (0.5, 1.6)    # targets, carries
EFF_CLIP = (0.75, 1.33)  # receptions, yards (efficiency-level disagreements, keep tight)
TD_CLIP = (0.6, 1.6)     # touchdowns
TD_LEVEL_TEAM_W = 0.5    # weight of the team expectation when re-leveling a team's player TDs
RECONCILE_QB_W = 0.5     # QB vs pass-catchers weight when reconciling team passing (reconcile_passing)

# replacement shares when there is no history
REP_TGT = {"WR": 0.06, "TE": 0.05, "RB": 0.04, "QB": 0.0}
REP_CAR = {"RB": 0.12, "QB": 0.08, "WR": 0.01, "TE": 0.005}
# efficiency priors: (value, pseudo-volume for shrinkage)
CATCH = {"WR": 0.64, "TE": 0.71, "RB": 0.78, "QB": 0.5}
YPT = {"WR": 8.3, "TE": 7.3, "RB": 5.8, "QB": 5.0}
YPC = {"RB": 4.3, "QB": 5.2, "WR": 6.5, "TE": 3.5}
REC_TD = {"WR": 0.045, "TE": 0.055, "RB": 0.03, "QB": 0.0}
RUSH_TD = {"RB": 0.032, "QB": 0.05, "WR": 0.02, "TE": 0.05}
FUM_PER_TOUCH = {"QB": 0.0035, "RB": 0.003, "WR": 0.004, "TE": 0.004}


# player_week_stats columns the history is built from; fp.model.project checks exactly these before reusing it
VOLUME_COLUMNS = ("targets", "rec", "rec_yds", "rec_tds", "rush_att", "rush_yds", "rush_tds", "pass_att", "pass_cmp",
                  "pass_yds", "pass_tds", "pass_int", "fumbles_lost", "two_pt")


def availability(status: str | None) -> float:
    s = (status or "").strip().lower()
    if s in OUT_STATUSES:
        return 0.0
    if s.startswith("q"):
        return QUESTIONABLE_FACTOR
    return 1.0


def load_history(con: sqlite3.Connection, season: int, week: int, gsis_map: dict[str, str]) -> dict[str, dict]:
    """player_id -> recency-weighted usage summary over his last N_GAMES (current week excluded). A database error is
    raised, never returned as "no history": the result is kept for later runs (fp.model.reuse)."""
    rows = con.execute(
        f"""SELECT season, week, team, gsis_id, player_id, {", ".join(VOLUME_COLUMNS)}
            FROM player_week_stats WHERE (season=? AND week<?) OR season=?
            ORDER BY season DESC, week DESC""", (season, week, season - 1)).fetchall()
    team_tot = defaultdict(lambda: [0.0, 0.0])
    per_player = defaultdict(list)
    for r in rows:
        k = (r["season"], r["week"], r["team"])
        team_tot[k][0] += r["targets"] or 0
        team_tot[k][1] += r["rush_att"] or 0
        pid = r["player_id"] or gsis_map.get(r["gsis_id"])
        if pid and len(per_player[pid]) < N_GAMES:
            per_player[pid].append(r)
    keys = VOLUME_COLUMNS
    out = {}
    for pid, rs in per_player.items():
        h = {k: 0.0 for k in keys}
        w_sum = tw_t = tw_c = 0.0
        for i, r in enumerate(rs):
            w = DECAY ** i
            w_sum += w
            for k in keys:
                h[k] += w * (r[k] or 0)
            tt, tc = team_tot[(r["season"], r["week"], r["team"])]
            tw_t += w * tt
            tw_c += w * tc
        h["w"] = w_sum
        h["games"] = len(rs)
        h["tgt_share"] = h["targets"] / tw_t if tw_t > 0 else 0.0
        h["car_share"] = h["rush_att"] / tw_c if tw_c > 0 else 0.0
        out[pid] = h  # volume sums are weighted; ratios between them are weighted rates
    return out


def _shrunk(num: float, den: float, prior: float, k: float) -> float:
    return (num + prior * k) / (den + k)


def efficiencies(pos: str, h: dict | None) -> dict:
    h = h or {}
    p = pos if pos in CATCH else "WR"
    t, c = h.get("targets", 0.0), h.get("rush_att", 0.0)
    rec = h.get("rec", 0.0)
    e = {
        "cr": _shrunk(rec, t, CATCH[p], 30),
        "ypt": _shrunk(h.get("rec_yds", 0.0), t, YPT[p], 40),
        "ypc": _shrunk(h.get("rush_yds", 0.0), c, YPC[p], 50),
        "rec_td": _shrunk(h.get("rec_tds", 0.0), t, REC_TD[p], 120),
        "rush_td": _shrunk(h.get("rush_tds", 0.0), c, RUSH_TD[p], 120),
    }
    if not h:  # replacement level
        for k in ("ypt", "ypc", "rec_td", "rush_td"):
            e[k] *= 0.9
    return e


def _fill(total: float, fixed: dict, raw: dict, lo: float = 0.5, hi: float = 2.0) -> dict:
    """Scale the non-market raw values so fixed + scaled == total (scale clipped to [lo, hi])."""
    raw_sum = sum(raw.values())
    if raw_sum <= 0:
        return dict(raw)
    resid = total - sum(fixed.values())
    s = min(max(resid / raw_sum, lo), hi)
    return {k: v * s for k, v in raw.items()}


def team_totals_with_qb(ctx: dict, qb_mkt: dict, qb_hist: dict | None) -> dict:
    """Team passing/rushing totals: QB markets override the implied-points model."""
    T = {k: ctx[k] for k in ("pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int", "rush_att", "rush_yds",
                             "rush_tds", "off_td")}
    h = qb_hist or {}
    att_h = h.get("pass_att", 0.0)
    # QB-specific efficiency (shrunk, 150 pseudo-attempts) scales the league-model rates
    cmp_rate = _shrunk(h.get("pass_cmp", 0.0), att_h, 0.655, 150)
    ypa_mult = _shrunk(h.get("pass_yds", 0.0), att_h, 6.9, 150) / 6.9
    td_mult = _shrunk(h.get("pass_tds", 0.0), att_h, 0.045, 250) / 0.045
    int_rate = _shrunk(h.get("pass_int", 0.0), att_h, 0.022, 250)
    m = {k: v[0] for k, v in qb_mkt.items()}
    if "pass_att" in m:
        T["pass_att"] = m["pass_att"]
    elif "pass_cmp" in m:
        T["pass_att"] = m["pass_cmp"] / cmp_rate
    T["pass_cmp"] = m.get("pass_cmp", T["pass_att"] * cmp_rate)
    T["pass_yds"] = m.get("pass_yds", T["pass_yds"] * ypa_mult * T["pass_att"] / ctx["pass_att"])
    T["pass_int"] = m.get("pass_int", T["pass_att"] * int_rate)
    if "pass_tds" in m:
        T["pass_tds"] = m["pass_tds"]
        T["rush_tds"] = max(0.25, ctx["off_td"] - m["pass_tds"])
    else:
        T["pass_tds"] = ctx["pass_tds"] * min(max(td_mult, 0.7), 1.3)
        T["rush_tds"] = max(0.25, ctx["off_td"] - T["pass_tds"])
    T["targets"] = TARGETS_PER_ATT * T["pass_att"]
    return T


def allocate_team(ctx: dict, roster: list[dict], market: dict) -> tuple[dict, dict]:
    """roster: [{pid, pos, avail, on_dk, hist}]; market: {pid: {stat: (mean, n_books)}}.
    Returns ({pid: {stat: {mean, source, n_books}}}, team_totals)."""
    team_has_dk = any(p.get("on_dk") for p in roster)
    active = [p for p in roster if p["avail"] > 0 and p["pos"] in ("QB", "RB", "WR", "TE")]

    # starting QB: has passing props > DK salary > recent pass attempts
    qbs = [p for p in active if p["pos"] == "QB"]
    def qb_key(p):
        mk = market.get(p["pid"], {})
        return (("pass_yds" in mk) or ("pass_att" in mk) or ("pass_tds" in mk), p.get("salary") or 0,
                (p.get("hist") or {}).get("pass_att", 0.0))
    starter = max(qbs, key=qb_key)["pid"] if qbs else None
    starter_p = next((p for p in qbs if p["pid"] == starter), None)
    T = team_totals_with_qb(ctx, market.get(starter, {}) if starter else {},
                            starter_p.get("hist") if starter_p else None)

    out: dict[str, dict] = {}
    pool = [p for p in active if p["pos"] != "QB" or p["pid"] == starter]
    eff, s_t, s_c = {}, {}, {}
    for p in pool:
        h = p.get("hist")
        pos = p["pos"]
        # no-history players: DK listing is the best evidence of a real role. Off DK on a DK team -> 10%;
        # on a team without DK data (late games), Sleeper roster noise (retired/stale) -> 25%.
        dk_cut = 1.0 if p.get("on_dk") else (0.1 if team_has_dk else 0.25)
        if h and h.get("w", 0) > 0:
            n = h["w"]
            st = (n * h["tgt_share"] + 0.6 * REP_TGT.get(pos, 0.03)) / (n + 0.6)
            sc = (n * h["car_share"] + 0.6 * REP_CAR.get(pos, 0.01)) / (n + 0.6)
        else:
            st, sc = REP_TGT.get(pos, 0.03) * dk_cut, REP_CAR.get(pos, 0.01) * dk_cut
        if pos == "QB":
            st = 0.0
        s_t[p["pid"]] = st * p["avail"]
        s_c[p["pid"]] = sc * p["avail"]
        eff[p["pid"]] = efficiencies(pos, h)
    for s in (s_t, s_c):
        tot = sum(s.values())
        if tot > 0:
            for k in s:
                s[k] /= tot

    mk = {p["pid"]: {k: v for k, v in market.get(p["pid"], {}).items()} for p in pool}
    src = {p["pid"]: {} for p in pool}  # stat -> n_books when market-driven

    def m(pid, stat):
        v = mk[pid].get(stat)
        return v[0] if v else None

    def nb(pid, *stats):
        return max([mk[pid][s][1] for s in stats if s in mk[pid]] or [0])

    # derived combo markets
    for p in pool:
        pid = p["pid"]
        rr = m(pid, "rush_rec_yds")
        if rr is not None:
            if m(pid, "rush_yds") is not None and m(pid, "rec_yds") is None:
                mk[pid]["rec_yds"] = (max(0.0, rr - m(pid, "rush_yds")), nb(pid, "rush_rec_yds"))
            elif m(pid, "rec_yds") is not None and m(pid, "rush_yds") is None:
                mk[pid]["rush_yds"] = (max(0.0, rr - m(pid, "rec_yds")), nb(pid, "rush_rec_yds"))
        pr = m(pid, "pass_rush_yds")
        if pr is not None and m(pid, "pass_yds") is not None and m(pid, "rush_yds") is None:
            mk[pid]["rush_yds"] = (max(0.0, pr - m(pid, "pass_yds")), nb(pid, "pass_rush_yds"))

    # --- volume ---
    tgt_fixed, car_fixed = {}, {}
    for p in pool:
        pid, e = p["pid"], eff[p["pid"]]
        if m(pid, "rec") is not None:
            tgt_fixed[pid] = m(pid, "rec") / e["cr"]
        elif m(pid, "rec_yds") is not None:
            tgt_fixed[pid] = m(pid, "rec_yds") / e["ypt"]
        if m(pid, "rush_att") is not None:
            car_fixed[pid] = m(pid, "rush_att")
        elif m(pid, "rush_yds") is not None:
            car_fixed[pid] = m(pid, "rush_yds") / max(e["ypc"], 1.0)
        rr = m(pid, "rush_rec_yds")
        if rr is not None and pid not in tgt_fixed and pid not in car_fixed:
            t0, c0 = s_t[pid] * T["targets"], s_c[pid] * T["rush_att"]
            y0 = t0 * e["ypt"] + c0 * e["ypc"]
            if y0 > 0:
                f = rr / y0
                tgt_fixed[pid], car_fixed[pid] = t0 * f, c0 * f
                mk[pid]["rec_yds"] = (t0 * f * e["ypt"], nb(pid, "rush_rec_yds"))
                mk[pid]["rush_yds"] = (c0 * f * e["ypc"], nb(pid, "rush_rec_yds"))
    tgt = {**_fill(T["targets"], tgt_fixed, {p["pid"]: s_t[p["pid"]] * T["targets"] for p in pool
                                             if p["pid"] not in tgt_fixed}, *VOL_CLIP), **tgt_fixed}
    car = {**_fill(T["rush_att"], car_fixed, {p["pid"]: s_c[p["pid"]] * T["rush_att"] for p in pool
                                              if p["pid"] not in car_fixed}, *VOL_CLIP), **car_fixed}
    for pid in tgt_fixed:
        src[pid]["targets"] = nb(pid, "rec", "rec_yds", "rush_rec_yds")
    for pid in car_fixed:
        src[pid]["rush_att"] = nb(pid, "rush_att", "rush_yds", "rush_rec_yds")

    def split(stat, total, raw_fn, fixed_fn, lo=0.5, hi=2.0):
        fixed, raw = {}, {}
        for p in pool:
            pid = p["pid"]
            fv = fixed_fn(pid)
            if fv is not None:
                fixed[pid] = fv[0]
                src[pid][stat] = fv[1]
            else:
                raw[pid] = raw_fn(pid)
        return {**_fill(total, fixed, raw, lo, hi), **fixed}

    def direct_or_vol(stat, vol_stat, vol_fixed, eff_key):
        def f(pid):
            if m(pid, stat) is not None:
                return (m(pid, stat), nb(pid, stat))
            if pid in vol_fixed:
                vol = tgt if vol_stat == "targets" else car
                return (vol[pid] * eff[pid][eff_key], src[pid].get(vol_stat, 0))
            return None
        return f

    rec = split("rec", T["pass_cmp"], lambda pid: tgt[pid] * eff[pid]["cr"],
                direct_or_vol("rec", "targets", tgt_fixed, "cr"), *EFF_CLIP)
    for pid in rec:  # physical consistency for model players: catches <= 92% of targets
        if "rec" not in src[pid]:
            rec[pid] = min(rec[pid], 0.92 * tgt[pid])
    rec_yds = split("rec_yds", T["pass_yds"], lambda pid: tgt[pid] * eff[pid]["ypt"],
                    direct_or_vol("rec_yds", "targets", tgt_fixed, "ypt"), *EFF_CLIP)
    team_rush_yds = sum(car[pid] * eff[pid]["ypc"] for pid in car)  # volume x player ypc ...
    team_rush_yds = 0.5 * team_rush_yds + 0.5 * T["rush_yds"]       # ... blended with the league model
    rush_yds = split("rush_yds", team_rush_yds, lambda pid: car[pid] * eff[pid]["ypc"],
                     direct_or_vol("rush_yds", "rush_att", car_fixed, "ypc"), *EFF_CLIP)

    # --- touchdowns ---
    raw_rtd = {pid: car[pid] * eff[pid]["rush_td"] for pid in car}
    raw_ttd = {pid: tgt[pid] * eff[pid]["rec_td"] for pid in tgt}

    def td_fixed(kind):
        def f(pid):
            direct = m(pid, kind)
            if direct is not None:
                return (direct, nb(pid, kind))
            any_td = m(pid, "anytime_td")
            if any_td is None:
                return None
            other = "rec_tds" if kind == "rush_tds" else "rush_tds"
            if m(pid, other) is not None:
                return (max(0.0, any_td - m(pid, other)), nb(pid, "anytime_td"))
            r, t = raw_rtd.get(pid, 0.0), raw_ttd.get(pid, 0.0)
            share = (r if kind == "rush_tds" else t) / (r + t) if r + t > 0 else (
                0.5 if p_pos[pid] == "RB" else (1.0 if (kind == "rush_tds") == (p_pos[pid] == "QB") else 0.0))
            return (any_td * share, nb(pid, "anytime_td"))
        return f

    p_pos = {p["pid"]: p["pos"] for p in pool}
    rush_tds = split("rush_tds", T["rush_tds"], lambda pid: raw_rtd[pid], td_fixed("rush_tds"), *TD_CLIP)
    rec_tds = split("rec_tds", T["pass_tds"], lambda pid: raw_ttd[pid], td_fixed("rec_tds"), *TD_CLIP)

    # Team TD level: player TD props (esp. yes-only anytime_td) sum to more TDs than the team-total market
    # implies (over-shading + under-removed hold). Keep the props' split between players but set each
    # group's level halfway between the props' sum and the team expectation.
    for grp, tgt_total in ((rush_tds, T["rush_tds"]), (rec_tds, T["pass_tds"])):
        tot = sum(grp.values())
        if tot > 0:
            f = (TD_LEVEL_TEAM_W * tgt_total + (1 - TD_LEVEL_TEAM_W) * tot) / tot
            for pid in grp:
                grp[pid] *= f
    off_td = sum(rush_tds.values()) + sum(rec_tds.values())
    for p in roster:
        pid, pos = p["pid"], p["pos"]
        stats = {s: {"mean": 0.0, "source": "model", "n_books": 0} for s in PROJECTED_STATS}
        out[pid] = stats
        if pid not in tgt:
            continue
        vals = {"targets": tgt[pid], "rec": rec[pid], "rec_yds": rec_yds[pid], "rec_tds": rec_tds[pid],
                "rush_att": car[pid], "rush_yds": rush_yds[pid], "rush_tds": rush_tds[pid]}
        if pid == starter:
            for k in ("pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int"):
                vals[k] = T[k]
                if k in mk[pid]:
                    src[pid][k] = nb(pid, k)
                else:  # e.g. Questionable starter whose passing props are off the board
                    vals[k] *= p["avail"]
        touches = vals["rush_att"] + vals["rec"] + vals.get("pass_att", 0.0)
        vals["fumbles_lost"] = FUM_PER_TOUCH.get(pos, 0.004) * touches
        my_td = vals["rush_tds"] + vals["rec_tds"]
        vals["two_pt"] = (0.04 if pid == starter else 0.0) + (0.07 * my_td / off_td if off_td > 0 else 0.0)
        for k, v in vals.items():
            stats[k] = {"mean": max(0.0, float(v)), "source": "market" if k in src[pid] else "model",
                        "n_books": src[pid].get(k, 0) or 0}
    if starter in out:
        reconcile_passing(out, starter)
    T["starter_qb"] = starter
    return out, T


def reconcile_passing(out: dict, qb: str, qb_weight: float = RECONCILE_QB_W) -> None:
    """Make the passing game add up: sum(rec_yds) == QB pass_yds, sum(rec) == pass_cmp,
    sum(rec_tds) == pass_tds. Receiver props run high relative to the QB's (gamma uplift on receiving
    yards, over-shaded overs, catch rates vs completion %), so both sides meet at a fixed blend
    qb_weight*QB + (1-qb_weight)*receivers (default 50/50). Every pass-catcher is scaled by the same factor
    (shares kept) and the QB is set to the team number. Sources / n_books are unchanged."""
    for rk, pk in (("rec_yds", "pass_yds"), ("rec", "pass_cmp"), ("rec_tds", "pass_tds")):
        qb_v = out[qb][pk]["mean"]
        rec_sum = sum(st[rk]["mean"] for st in out.values())
        if qb_v <= 0 or rec_sum <= 0:
            continue
        team_v = qb_weight * qb_v + (1 - qb_weight) * rec_sum
        f = team_v / rec_sum
        for st in out.values():
            st[rk]["mean"] *= f
        out[qb][pk]["mean"] = team_v
    for st in out.values():  # keep catches physically below targets after scaling
        if st["targets"]["mean"] > 0:
            st["rec"]["mean"] = min(st["rec"]["mean"], 0.98 * st["targets"]["mean"])


def recent_player_rows(con: sqlite3.Connection, season: int, week: int, gsis_map: dict[str, str],
                       positions: tuple[str, ...] | None = None, n: int = N_GAMES,
                       columns: tuple[str, ...] = ()) -> tuple[dict, list]:
    """({player_id: [row dicts, most recent first, <= n]}, all row dicts) from player_week_stats for the
    current season before `week` and the previous season. columns: what the rows need besides who and position
    (none = all). A database error is raised, as in load_history."""
    what = ", ".join(dict.fromkeys(("gsis_id", "player_id", "position") + tuple(columns))) if columns else "*"
    rows = con.execute(
        f"""SELECT {what} FROM player_week_stats WHERE (season=? AND week<?) OR season=?
            ORDER BY season DESC, week DESC""", (season, week, season - 1)).fetchall()
    per, alls = defaultdict(list), []
    for r in rows:
        d = dict(r)
        alls.append(d)
        if positions and (d.get("position") or "") not in positions:
            continue
        pid = d.get("player_id") or gsis_map.get(d.get("gsis_id"))
        if pid and len(per[pid]) < n:
            per[pid].append(d)
    return dict(per), alls
