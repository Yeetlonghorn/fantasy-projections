import numpy as np
from data import load
d,_=load()
reg=d.tmin==240
print("oreb share of reb", (d.groupby("g3").oreb.sum()/d.groupby("g3").reb.sum()).round(3).to_dict())
tg=d.groupby(["season","game","team"]).agg(**{c:(c,"sum") for c in ["f2m","f2a","fg3m","fg3a","ftm","fta","oreb","dreb","ast","stl","blk","tov","pts"]},tmin=("tmin","first"),home=("home_team","first"),hs=("home_score","first"),aw=("away_score","first")).reset_index()
o=tg.merge(tg,on="game",suffixes=("","_o")); o=o[o.team!=o.team_o]
X=np.column_stack([o.f2m,o.fg3m]); print("ast on 2pm,3pm",np.linalg.lstsq(X,o.ast,rcond=None)[0])
mf=o.f2a-o.f2m+o.fg3a-o.fg3m; mft=o.fta-o.ftm
print("oreb per miss",o.oreb.sum()/mf.sum(),"dreb/opp miss",o.dreb.sum()/mf.sum(),"ft pct",o.ftm.sum()/o.fta.sum(),"2p",o.f2m.sum()/o.f2a.sum(),"3p",o.fg3m.sum()/o.fg3a.sum())
print("blk/opp missed2",o.blk.sum()/(o.f2a-o.f2m).sum(),"stl/tov",o.stl.sum()/o.tov.sum())
# leftovers of team totals against both teams' season averages
o["poss"]=(o.f2a+o.fg3a+.44*o.fta-o.oreb+o.tov)*240/o.tmin
r=o[o.tmin==240].copy()
def left(c):
    lg=r.groupby("season")[c].transform("mean")
    a=(r.groupby(["season","team"])[c].transform("sum")-r[c])/(r.groupby(["season","team"])[c].transform("size")-1)
    al=(r.groupby(["season","team_o"])[c].transform("sum")-r[c])/(r.groupby(["season","team_o"])[c].transform("size")-1)
    return r[c]-(a+al-lg)
z=r.assign(**{"L_"+c:left(c) for c in ["poss","pts","f2m","fg3m","ftm","oreb","dreb","ast","stl","blk","tov"]})
j=z.merge(z,on="game",suffixes=("_x","_y")); j=j[j.team_x!=j.team_y]
for c in ["poss","pts","f2m","fg3m","ftm","oreb","dreb","ast","stl","blk","tov"]:
    s=z["L_"+c]; print(c,"mean %.1f left sd %.2f var/mean %.2f corr opp %.3f"%(z[c].mean(),s.std(),s.var()/z[c].mean(),j["L_"+c+"_x"].corr(j["L_"+c+"_y"])))
print("margin left sd",(j.L_pts_x-j.L_pts_y).std(),"total",(j.L_pts_x+j.L_pts_y).std())
print("OT share",(o.tmin>240).mean(),"reg margin |1|,|2|,|3| shares",[(abs(r.pts-r.pts_o)==k).mean().round(3) for k in range(1,8)])
import sqlite3,pandas as pd
from data import DB
c=sqlite3.connect(DB,uri=True)
b=pd.read_sql("select b.played,b.espn_player_id p,g.season s,abs(g.home_score-g.away_score) m,g.game_day d,b.game_id,b.team from box_scores b join games g using(game_id) where g.season_type=2 order by d",c)
b["rate"]=b.groupby(["p","s"]).played.transform("mean")
for lo,hi in((.3,.5),(.5,.7),(.7,.9)):
    k=b[(b.rate>=lo)&(b.rate<hi)]; print("play chance by margin",lo,k.groupby(pd.cut(k.m,[0,6,12,20,30,80])).played.mean().round(3).tolist())
