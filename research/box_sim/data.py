"""Past games as arrays: [game, team side, player slot]. Expected rate = his season without this game (shrunk to his position)."""
from __future__ import annotations
import sqlite3, sys
import numpy as np, pandas as pd
from fp.nba_db import DB_PATH
DB = "file:%s?mode=ro" % DB_PATH.resolve().as_posix()      # run from a folder whose data/nba.db is the real one
RAW = ["fgm","fga","fg3m","fg3a","ftm","fta","oreb","dreb","ast","stl","blk","tov","pf"]
SLOTS = 15
def load():
    con = sqlite3.connect(DB, uri=True)
    d = pd.read_sql("SELECT g.season, g.game_day, b.game_id game, b.team, b.espn_player_id player, b.espn_position pos, b.starter, b.minutes, b.pts, "
        + ",".join("b."+c for c in RAW) + ", g.home_team, g.home_score, g.away_score, t.minutes tmin FROM box_scores b JOIN games g USING(game_id)"
        " JOIN team_box_scores t ON t.game_id=b.game_id AND t.team=b.team WHERE b.played=1 AND b.minutes>0 AND g.season_type IN (2,3,5) ORDER BY g.game_day,b.game_id,b.team,b.minutes DESC", con)
    d["g3"] = d.pos.fillna("F").str[-1].where(lambda s: s.isin(["G","F","C"]), "F")
    d["f2m"], d["f2a"] = d.fgm-d.fg3m, d.fga-d.fg3a
    d["reb"] = d.oreb+d.dreb
    cols = ["f2m","f2a","fg3m","fg3a","ftm","fta","oreb","dreb","ast","stl","blk","tov"]
    by = d.groupby(["player","season"])
    M = by.minutes.transform("sum")-d.minutes
    k = 150.0
    for c in cols:
        pr = d.groupby(["season","g3"])[c].transform("sum")/d.groupby(["season","g3"]).minutes.transform("sum")
        d["r_"+c] = (by[c].transform("sum")-d[c]+k*pr)/(M+k)
    d["exp_min"] = M/np.maximum(by.minutes.transform("size")-1,1)
    d["ngames"] = by.minutes.transform("size")
    return d.reset_index(drop=True), cols
if __name__ == "__main__":
    d, cols = load(); print(len(d), d.game.nunique())
    tg = d.groupby(["season","game","team"]).agg(**{c:(c,"sum") for c in cols+["pts","minutes"]}, tmin=("tmin","first")).reset_index()
    tg["poss"] = tg.f2a+tg.fg3a+.44*tg.fta-tg.oreb+tg.tov
    tg["plays"]=tg.poss+tg.oreb
    r=tg[tg.tmin==240]
    print(r.describe().loc[["mean","std"]].round(2).T)
    a=r.groupby("game").nth(0).set_index("game"); b=r.groupby("game").nth(1).set_index("game")
    j=a.join(b,rsuffix="_o",how="inner")
    for c in ["poss","plays","pts","f2a","fg3a","fta","tov","dreb","oreb"]: print(c, round(j[c].corr(j[c+"_o"]),3))
    print("OT share", (tg.tmin>240).mean())
    print("reb rate: dreb / opp missed fg", (r.dreb.sum()/(j.f2a_o-j.f2m_o+j.fg3a_o-j.fg3m_o).sum()/2))
