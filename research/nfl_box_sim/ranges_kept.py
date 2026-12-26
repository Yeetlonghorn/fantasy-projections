"""Does every player's volume in the whole games of a run spread as far as his own range says? Also what does not fit.

python research/nfl_box_sim/ranges_kept.py DB      (a copy of fp.db; its newest run with whole games)
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fp.model import nfl_box_sim  # noqa: E402
from fp.model.simulate import volume_and_shape  # noqa: E402

N = 20000


def main(path: str) -> None:
    con = sqlite3.connect(path)
    ratio, few, over = {}, [], []
    for (blob,) in con.execute("SELECT inputs FROM box_sim_inputs WHERE run_id=(SELECT MAX(run_id) FROM box_sim_inputs)").fetchall():
        teams, res = nfl_box_sim.redraw(blob, N)
        for t, rows, side in zip(teams, res["players"], res["teams"]):
            over.append(float((sum(d["targets"] for d in rows) > side["pass_att"]).mean()))
            for p, d in zip(t["players"], rows):
                for group, stat, least in (("pass", "pass_att", 10), ("rush", "rush_att", 4), ("rec", "rec", 2)):
                    m = float(p["means"].get(stat) or 0.0)
                    if m > 0.05:
                        size = volume_and_shape(p["ranges"], group, m)[0]
                        ratio.setdefault((group, m >= least), []).append(d[stat].std() / np.sqrt(m + m * m / size) - 1)
                for stat, touch in (("rec_tds", "rec"), ("rush_tds", "rush_att")):
                    want = float(p["means"].get(stat) or 0.0)
                    if want - d[stat].mean() > 0.03:
                        few.append("%s %s %.2f projected, %.2f simulated, %s %.2f" % (p["player_id"], stat, want, d[stat].mean(), touch, p["means"].get(touch) or 0))
    print("Spread of a player's volume against his own range, in % (0 = the same)")
    for (group, big), x in sorted(ratio.items()):
        x = 100 * np.array(x)
        print("  %-5s %-22s n %3d  median %+.1f  middle 90%% %+.1f to %+.1f  all %+.1f to %+.1f" % (
            group, "real roles" if big else "fewer than 10 / 4 / 2", len(x), np.median(x), *np.percentile(x, [5, 95]), x.min(), x.max()))
    print("Touchdowns that do not fit a player's touches:", few or "none")
    print("Share of games with more targets than attempts, by team: %.0f%% to %.0f%%, median %.0f%%" % tuple(100 * np.percentile(over, [0, 100, 50])))


if __name__ == "__main__":
    main(sys.argv[1])
