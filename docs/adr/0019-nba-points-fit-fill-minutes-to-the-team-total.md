# NBA points fit: fill-player minutes fitted so team points equal the team total

**Replaced by ADR 0044 (2026-12-25).** This fit still applies to stored runs from before it, and when the setting `props_locked` is off.

Before this, `nba_minutes.points_scale` multiplied only the fill players' pts and 3PM, closing half the gap to the team's implied points and clipped at 0.85-1.15x. The prop side usually ran over the team total: 280 of 1,234 team rows had a points flag, 198 of them at the 0.85 floor (Miami on 2026-12-12, run 76: 111.2 implied, about 121 projected, wanted 0.71x).

The Owner decided (2026-12-12):

1. **Full pull.** The team total is one of the most accurate market numbers, so a team's projected points equal its implied points whenever the limits allow. Flags are fine.
2. **Prop players vs fill players**, not starters vs bench. Players with a single-stat prop keep their market stats. Fill players (no single-stat prop) get per-minute rate x minutes. A starter without props is a fill player; a reserve with props is a prop player.
3. **The adjustment is to minutes, not to rates.** The per-minute rates that turn props into implied minutes have error, so the split of minutes between prop and fill players is the uncertain part, and the team total pins it down. Fill minutes go up or down; a fill player's whole stat line moves with his minutes. Prop players' market stats stay; only their minutes move (so their un-propped stats, rate x minutes, move too).
4. **By position.** Each group (G, F, C; a multi-position player counts a share in each, as in the team fill) keeps its share: the minutes a group's fill players lose go to that group's prop players, spread by minutes x share of the group, and the other way round.
5. **The team total's market mean** (`nba_team`: de-vigged, line shifted by 12 x z under a normal) is used as it is (`team_minutes.implied_points`).
6. **Limits.** 48 minutes per player is hard. Any player fitted over the setting `minutes_warning` (default **40**) is flagged by name ("Jalen Brunson fitted to 40.5 min (warning above 40)"); the fit is not stopped.

## How it solves
`nba_minutes.fit_points` searches the fill players' total minutes F by bisection. For a trial F the fill is placed exactly as the team fill places it (position need from the team mix, recent minutes, caps 1.5x/40, spill), with left = F. Each group's change in fill minutes vs the fill before the fit goes the other way to that group's prop players, never past 48 or under 0; what a group cannot take spills to every prop player with room. The team sum stays at 241.5. Team points = the prop players' pts props (fixed) + pts rate x minutes for everyone else (prop players without a pts prop are in the solve). F runs from the most the prop players can absorb (their room to 48, or F = 0) to the most they can give (the fill caps, or prop minutes 0).

Flags (team_minutes.flag, parts joined by "; "):
- `points fit short by X points: prop players alone project P, over the I team total`: F = 0 and still over.
- `points fit short by X points: prop players at the 48-minute limit, over the I team total`.
- `points fit short by X points: fill players at their minutes caps, under the I team total`.
- `<name> fitted to M min (warning above W)`: only a player the fit raised (one already over before the fit, and not raised, is not flagged).
- `points fit could not place N minutes on the prop players`.
A miss under 0.5 points is not flagged. No team total: today's fill, no fit.

## Consequences
- `team_minutes.points_scale` is repurposed under the fit: fitted fill minutes / the fill before the fit (0.42 = fill players lost 58% of their minutes). Older runs keep the old meaning (factor on fill pts/3PM). No new column. `market_minutes` = the prop players' minutes after the fit.
- Settings `points_fit` (true) and `minutes_warning` (40), editable with `PUT /api/nba/settings`. A run's stored settings without `points_fit` (runs before this) re-run with the old points scaling, so `rerun` still reproduces them; backtest variant `points_fit` turns the fit on for them.
- The old scaling's clip flag no longer reports a float hair past the clip ("clipped at 1.15x (wanted 1.15x)").
- Replay on the 2 replayable game days (2026-12-10, 12-11; 28 teams, 398 paired players), `points_fit` vs `rerun`: DK MAE 6.16 -> 5.95 (better on both days), fill players' DK MAE 4.89 -> 4.48, prop players' DK unchanged (7.32). Minutes MAE 4.48 -> 4.49: fill players 4.93 -> 4.78 (bias +0.5 -> -1.0), prop players 4.03 -> 4.22 (bias -0.4 -> +1.0). Teams flagged 9 -> 4 of 28: the old clip on 9; the fit reached every total, 4 warnings (players over 40), none at 48 or short. Two days is not proof (ADR 0017's 10-day rule); the variant keeps scoring in the refresh. (These numbers predate the review fixes: the warning now names only players the fit raised, and the search no longer assumes points rise with fill minutes. Not re-run.)
- Calibration on those days: implied points vs actual team points, mean -0.1 (MAE 10.8). The pts negative binomial (size 20) puts the mean 0.37 points above the line per player; actuals came in 0.12 above the line, so the mean ran 0.25 high per player (203 players, about +2.3 per team). Inside the noise (about +-0.45 per player) for now; worth re-checking once more days are scored.
- What it cannot fix: minutes that move from a prop player to fill players change no market points, so on a team whose props run high the fit cuts fill minutes hard (MIA 12-12: fill 37.7 -> 15.9 min) and gives them to prop players, whose DK points barely move.
