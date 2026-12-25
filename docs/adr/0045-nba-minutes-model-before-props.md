# NBA minutes before props are up: a model fitted on every player

Sportsbooks post player props late. Until they do, our own minutes decide the projections, and those came from the fill (ADR 0031, 0032), which was fitted only on players without props. With every prop hidden on Dec 10 to 22, 2026, the fill missed the minutes of players who later got props by 4.54 on average. The minutes read from the props missed by 3.92. The Owner asked on 2026-12-25 to put the research's better model on the site for that time.

## Decisions
- **When.** The model is used for a team while fewer than 5 of its players have a prop on a single stat. A team with 5 or more is calculated exactly as before.
- **What.** 450 small decision trees, fitted on every player-game of 2023-24 to 2025-26 with 60 facts known before the game: his past minutes and starts, who is out, the depth of the team, fouls, blowouts, the opponent. Players with props keep the minutes their props imply. The model's minutes for the others are moved together until the team adds up to 241.5. A player it cannot score keeps the fill's number.
- **Two sets of trees.** Until a team's lineup is confirmed the site uses trees fitted without knowing the starters or the late scratches ("morning"). After that it uses trees fitted with them ("tip-off"). The plan was one set, and a second only if the first lost more than half of the research's lineup gain in the morning. It did: see the evidence.
- **No new package on the site.** The trees are plain number files read with numpy. LightGBM is needed only to fit them again.
- **It can be switched off.** Setting `early_minutes`; `None` is the old method. A run stored without the setting is calculated again the old way. The old method stays scored every day beside the new one (backtest variants `props_off_early` and `props_off_fill`).
- **The chance to play stays as it is** (ADR 0032). Taken from the model's minutes it was no better on past seasons (log loss 0.2670 against 0.2665).
- **The 1.5x flag compares with the model's number** for these players, and "Spot starter" is not shown, because the fill's starter rule is not used.
- **Points.** The Owner decided that for these teams no minutes move to match the team's points. One factor per team changes the points and threes of players without props instead. ADR 0044 is that step, and this change feeds it. Both went on `main` together.

## Below the usual bar
ADR 0017 asks for 10 scored game days before a default changes. There are none for this model: every number below comes from past days played again. The Owner knows the evidence is thinner and asked for this build on 2026-12-25.

## Evidence
Ranges are 95%, with days or slates drawn again.

Real days, Dec 10 to 22, 2026 (13 days, 184 teams), through the site's own code with props hidden. No tree was fitted on these days.

| Average minutes miss | Players | Fill | Model | Market |
|---|---|---|---|---|
| Players who later had props | 1,311 | 4.54 | 4.02 (0.45 to 0.58 better) | 3.92 |
| Players who never had props | 1,112 | 4.58 | 4.42 | |

Against the props, our own minutes were 0.62 worse (0.42 to 0.82). They are now 0.10 worse (-0.08 to 0.29), which could be level.

Average DraftKings points miss over everyone, 2,442 player-games, with only each team's top players' props visible and the points fit still on:

| Players with props per team | Fill | Model | Better by |
|---|---|---|---|
| 0 | 6.646 | 6.437 | 0.13 to 0.28 |
| 2 | 6.482 | 6.323 | 0.10 to 0.21 |
| 4 | 6.400 | 6.282 | 0.07 to 0.17 |

Together with ADR 0044 (no minutes moved, points and threes scaled), same players, first with its unfinished code:

| Players with props per team | Fill today | Model, as built | Model, tip-off trees only | Research |
|---|---|---|---|---|
| 0 | 6.646 | 6.391 | 6.360 | 6.366 |
| 2 | 6.482 | 6.332 | 6.312 | 6.313 |
| 4 | 6.400 | 6.287 | 6.271 | 6.273 |

With the tip-off trees only, the site matches the research. Using the morning trees where a lineup was not confirmed costs 0.02 to 0.03 on these days. Run again on 2026-12-25 with both finished and the smaller one-sided cut of ADR 0039: 6.391, 6.333 and 6.290 for the model as built, against 6.646, 6.483 and 6.402 for the old way (0.17 to 0.32, 0.09 to 0.20 and 0.05 to 0.17 better).

Lineups on 489 past slates, projected as they would be in the morning, average real points of the best lineup:

| | Points | Against the fill |
|---|---|---|
| Fill | 219.9 | |
| Tip-off trees only | 222.7 | +2.8 (-0.9 to 6.5) |
| Morning trees | 231.6 | +11.7 (7.4 to 15.9) |

The tip-off trees alone lose about three quarters of the gain, so the morning trees were added.

On our own stored runs of those 13 days, props hidden, the two sets are too close to tell apart. Both beat the fill:

| Before the first game | Fill | Tip-off trees | Morning trees |
|---|---|---|---|
| 8 hours or more | 5.30 | 5.03 | 5.22 |
| 3 hours | 5.07 | 4.75 | 4.98 |
| 1 hour | 4.93 | 4.60 | 4.84 |

That is the average miss, where the tip-off trees are ahead. Big misses count more in the squared error, and there the morning trees are ahead 8 hours out (7.24 against 7.27) and behind later (6.77 against 6.70 at 3 hours). RotoWire's expected starters were right 91% of the time 8 hours out, and past seasons have no such lineups, so the past-slate test makes mornings look harder than they are. If scored days show the tip-off trees ahead before lineups are confirmed, use them all day.

## Limits
- **Mostly mornings.** In our stored runs, 39% of teams had fewer than 5 players with props 10 hours or more before the first game, 3% between 3 and 10 hours, and none in the last 3 hours. With props up, nothing changes.
- **Past salaries are a stand-in.** The 489 past slates have no DraftKings salaries, so they were made from the players' averages. The +11.7 is not a promise.
- **Real slates do not show a gain yet.** On 11 real slates the new lineups scored 2.7 points lower (-18.3 to 12.7). That is too few to tell.
- **Players with props on a team that has 1 to 4 of them** miss by a little more at 2 visible players (5.55 to 5.68 minutes), because the old points fit moved their minutes in that test. ADR 0044 stops that.

## Fitting it again
`python -m fp.model.nba_early_minutes_fit --name <date>` writes two new files and never overwrites old ones. Set `early_minutes.model` to the new name. Old runs keep reading the file they were made with, so do not delete it. `--check` prints the miss on each season left out.
