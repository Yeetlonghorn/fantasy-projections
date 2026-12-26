# Glossary

Fantasy projections and DFS for one Owner, built with AI agents.

## Projections

**Market-based projection**:
A player's expected stats derived first from betting prices; a model fills only what the markets don't price.
_Avoid_: odds projection, Vegas projection

**De-vig**:
Removing the bookmaker's margin from a pair of prices to get fair probabilities.
_Avoid_: no-vig, juice removal

**One-sided price**:
A price for a prop that the book offers on one side only, in practice the over (most NBA steals and blocks). There is no pair to de-vig, so an assumed book cut is removed: 8% for NBA player props (ADR 0039), 7% for NFL anytime touchdowns and sacks, 4.5% for the rest.

**Sharp book**:
A sportsbook whose prices are most accurate (Circa); weighted higher in the consensus.

**Consensus**:
The weighted average of all books' de-vigged estimates for one player stat.

**Team total**:
A book's line on one team's points; the source of a team's implied points and volume.
_Avoid_: implied total (use "implied points" for the derived number)

**Usage fill**:
Model-projected stats for players or stats with no props, scaled so a team's totals add up.

**Implied minutes**:
The NBA minutes a player's prop lines imply: each prop's mean divided by the player's per-minute rate for that stat, combined across props, weighted by how well our rate for that stat holds up (setting `implied_weights`, fitted on box scores, ADR 0018) and by its expected count.
For a player with props, his projected minutes are his implied minutes (capped at 48), not blended with recent minutes (ADR 0015).
_Avoid_: market minutes (that's the team's sum of them)

**Per-minute rate**:
A player's NBA stat per minute played from box-score history before the game day. Each stat has its own *rate settings* (ADR 0016): recent games count more (a half-life in games), older seasons less (season decay), and the rate is pulled toward his position's average by some minutes' worth (shrinkage: a thin history leans on the position, a veteran barely moves). A player with no history gets his position's average rate.

**Recent minutes**:
The average minutes of a player's last few NBA games played (setting, default 5); the table's Minutes column until implied minutes arrive. Shown for players with props, but not part of their projected minutes.
_Avoid_: projected minutes

**Status** (NBA):
Whether a player is expected to play on a game day: from his entry on RotoWire's lineups page, else his Sleeper injury status. OUT and Doubtful mean 0 minutes; Questionable, GTD, DTD and Probable leave his minutes and DK points as they are and put his chance to sit into Floor, Median and Ceiling.
_Avoid_: injury status (that's Sleeper's own field, one of the two sources)

**Questionable share** (NBA):
The part of a Questionable, GTD or DTD player's DK points the Optimizer counts until he is a confirmed starter or his tag is gone: 63% (ADR 0046). Shown on Rankings as "63% to play". His projection does not change.
_Avoid_: play chance (a player without props entering the game if he is active)

**Leftover Out** (NFL):
An Out from last week's game with no news since the new week started. Shown as Questionable and projected as if he plays (ADR 0028).

**No props** (NFL, "NO PROPS" on the page):
A running back, receiver or tight end without a prop from any book in the last 12 hours before kickoff, while his team's props are up. Projected as not playing: 0 points (ADR 0047). Not an injury status.
_Avoid_: out, inactive

**Team fill** (NBA):
The minutes a team's prop players leave of 240 + expected overtime (241.5), given to its players without props by their chance to play and what they play if they do, a small fitted share of it by position group (G, F, C) (ADR 0031, 0032). No cap but 48; a fill player past 1.5x his baseline is flagged. A team goes over 241.5 only when its prop players' minutes do, and is flagged.

**Minutes before props** (NBA):
The minutes of players without props while fewer than 5 of their team's players have one: from a model fitted on every player's past games, moved together so the team adds up to 241.5 (ADR 0045). With 5 or more prop players the team fill decides.
_Avoid_: early minutes (only the setting's name)

**Fill baseline** (NBA):
The minutes a player without props is expected to play with today's teammates available: his minutes in the team's earlier games this season, recent games and games with the same players out counting most, only in today's role (starter or bench), benched games as 0. Every number in it is fitted on box scores.
_Avoid_: team-recent minutes (the plain last-10-games average, still shown, and the baseline of runs before 2026-12-21)

**Chance to play** (NBA, "Play %" on the page):
The chance that a player without props enters the game at all, given that he is active (ADR 0032). It comes from his fill minutes and whether he starts. An injury tag's chance that he sits is a separate number and applies on top, to Floor, Median and Ceiling only.
_Avoid_: play probability (RotoWire's injury class)

**Minutes if he plays** (NBA, "If plays" on the page):
The minutes a player without props averages in the games he enters. Chance to play x minutes if he plays = his projected minutes, the number behind DK points and the optimizer (which counts part of them for a Questionable player, see *Questionable share*).

**Points fit** (NBA):
Replaced by the *bench match* on 2026-12-25; used by older runs and when `props_locked` is off. Fill players' minutes moved up or down so the team's projected points equal its implied points (ADR 0019): the minutes a position group's fill players lose go to that group's prop players and the other way round, never past 48; prop players' market stats stay. A player fitted over the minutes warning (setting, default 40) is flagged by name; a team the limits stop short is flagged with the gap in points.
_Avoid_: points scale (the older half-way scaling of fill points, runs before 2026-12-12)

**Locked props** (NBA):
Prop players keep the minutes their props imply, whatever the team total says (ADR 0044, setting `props_locked`).
_Avoid_: lock (an Optimizer player lock)

**Bench match** (NBA):
How a team meets its team total with *locked props*: one factor on the points and threes of its players without props, starters included. No minutes move. On a team with at least 5 prop players their minutes are first split again toward the men who usually play, at most 20 each (24 for a starter) unless everybody is at his limit. A team that still misses its total is flagged.
_Avoid_: points fit (moves minutes, prop players' too)

**OUT minutes**:
An OUT player's recent minutes with his team. They are not handed out directly: his teammates' fill baselines lean on the games he missed, so whoever played more then gets more.

**Pulled props**:
A player's props that disappeared from the books before tip-off; his last props are kept, so the projection does not change, and the page warns.

**Market share**:
The fraction of a player's projected points that came from market data (0–1).

**Run**:
One execution of the projection engine for an NFL week or an NBA game day; every projection belongs to a run.

**Week**:
An NFL season week (postseason continues the count). NFL only.

**Game day**:
One US-Eastern calendar date of NBA games; the NBA unit for runs, slates and the date picker.
_Avoid_: week, for NBA

**Sport**:
NFL or NBA, picked with the header toggle (remembered in the browser). Each sport has its own database, pipeline lock, status and Refresh; the page shows one sport at a time.

**Freeze**:
Once a game starts (NFL kickoff, NBA tip-off), its players' projections stop changing; later runs copy them from the last run before the start (the *frozen run*).

**Floor / Median / Ceiling**:
The 10th, 50th and 90th percentile of a player's simulated DK points: a bad night, a typical night, a great night. NFL: from the whole game simulation. NBA: from the whole box score simulation; for a player without props they include the games he never enters, so under a 50% chance to play his Median is 0.
_Avoid_: p10/p50/p90 on the page

**Player range**:
How far one player's minutes or stat usually lands from what is expected of him: his own past misses blended with his position's and everyone's, in proportions fitted on past seasons (ADR 0029). The price solver and the simulation use the same one, so at his market mean half of the simulated games land over a line priced 50/50 (NFL passing and receiving move a little afterwards, when a team's numbers are made to add up). NBA points are the exception: the average is solved from the price without the range, and the simulated games around it are his threes, twos and free throws added up, mixed as in his past games, so slightly fewer than half land over such a line (ADR 0038). Floor and Ceiling come out of it.
_Avoid_: volatility, consistency rating

**Whole box score simulation** (NBA):
Many simulated games per matchup, each a complete box score: both teams' possessions and scores, 240 minutes a team shared by the players, then every stat, so assists come from teammates' baskets, rebounds from misses and steals from turnovers. Every player's averages stay the projected ones. Gives Floor, Median and Ceiling, the double-double bonus, and the nights behind Cash % (ADR 0043).
_Avoid_: correlation model

**Whole game simulation** (NFL):
Many simulated games per matchup with both teams in them: the scores first, then the touchdowns that make them, then who threw, caught and ran. The receivers' catches, yards and touchdowns add up to the quarterback's. Every player's average stats stay the projected ones. Gives Floor, Median and Ceiling, the yardage bonuses, the ESPN win chance, and the nights behind Cash % (ADR 0048).
_Avoid_: correlation model, game script model

**Minutes-first simulation** (NBA, runs before Dec 25, 2026):
Many simulated games per player, each player by himself: minutes are drawn first, then each stat given those minutes (so a short night lowers every stat together), with DK double-double/triple-double bonuses scored on each draw. Gives DK points (mean incl. expected bonus) and Floor/Median/Ceiling.

**Game window**:
An NFL kickoff group used to filter views: TNF, Fri, Sat, Sun morning, Sun early, Sun late, SNF, MNF.

## DFS

**Slate**:
A set of games DraftKings offers contests on (Main, Primetime SNF–MNF, etc.); identified by a *draft group*.
_Avoid_: contest (a contest is one tournament on a slate)

**Cash / GPP**:
Cash: ~half the field wins a flat prize. GPP: a large tournament with top-heavy payouts.
_Avoid_: tournament (say GPP), 50/50 (a kind of cash)

**Double-up**:
A kind of cash contest: slightly under half the field wins, each about twice the entry fee.
_Avoid_: 50/50 (its near twin: half the field wins a bit less than twice the fee)

**Rake**:
DraftKings' fee taken from every contest; an edge must beat it to be +EV.

**Cash %**:
A lineup's simulated chance of finishing in a contest's paid places, against the simulated field of that kind of contest (single or multi entry). For double-ups and 50/50s only.
_Avoid_: win percentage, win rate (could mean finishing 1st)

**Saved contest**:
A double-up or 50/50 the user entered once in the optimizer's Settings (entries, places paid, fee, prize, entries allowed). The chosen one is what EV, Cash % and the entry plan are worked out for.
_Avoid_: uploaded contest (a finished one, on the Contests page)

**EV** (in the optimizer):
A lineup's expected profit per entry in the chosen saved contest: prize x Cash % - entry fee. For double-ups and 50/50s only. "Optimize for EV" builds the lineups where it is highest (ADR 0049).
_Avoid_: actual EV (that's for finished contests, against the lineups really entered)

**Actual EV**:
What an entry in a finished contest was worth before the games: its simulated prize against every lineup really entered (so the real ownership), minus the entry fee (ADR 0034). It uses our projections, never the actual scores.
_Avoid_: actual profit (that's what was won)

**Break-even**:
The Cash % at which a contest's prizes exactly cover its entry fee: 50% for a double-up paying 2x, about 56% for a 50/50 paying 1.8x.

**Entry plan**:
How many times to play each built lineup in a double-up or 50/50 (ADR 0036). *Single entry*: the best lineup once, or skip. *Multi entry*: decided by the bankroll or by the user's own choice.
_Avoid_: portfolio, allocation

**Bankroll**:
The money the user has set aside for DraftKings. Typed in by the user, never guessed.

**Stake setting**:
How much of the bankroll growth rule's stake an entry plan uses: Cautious (a quarter), Balanced (half, the default) or Aggressive (all).

**Typical swing**:
How far a night's profit usually lands from the expected profit: the standard deviation over the simulated nights.
_Avoid_: variance (on the page), risk

**Even split**:
The same number of entries spread equally over all the built lineups that may be entered; the comparison row for an entry plan.

**Exposure**:
The share of the Owner's generated lineups that contain a player.

**Exposure sum**:
For one lineup, the sum of its players' exposures within the generated set: how much it overlaps the rest of the set.
_Avoid_: lineup ownership (that's cumulative ownership)

**Exclude team**:
An optimizer setting (NBA): no player of that team appears in any generated lineup.

**Classic (NBA)**:
DraftKings' main NBA lineup format: 8 slots PG, SG, SF, PF, C, G (PG/SG), F (SF/PF), UTIL (any), $50,000 cap, players from at least two games. A player may fill any slot in his DK roster positions.

**Ownership**:
The share of one contest's whole field that drafts a player. It depends on the contest type: a double-up field crowds onto the same players more than a GPP field. *Projected* comes from the field simulation, one set per contest type, and means single entry double-up ownership unless labeled otherwise; *actual* is DraftKings' "% Drafted" after lock. A player's projected ownership stops changing when his game starts; players still to play keep updating with late news.
_Avoid_: exposure (that's our own lineups)

**Contest type** (ownership):
Which field ownership is projected for: double-up single entry; double-up multi entry (ADR 0040); GPP single entry / 3-max; GPP up to 20 entries each; GPP up to 150 entries each (ADR 0035). GPP numbers are a guess until fitted on uploaded results.

**Single entry / multi entry** (contest):
Whether one user may enter a contest once or several times. Read from DraftKings' contest name, else from the full results: somebody entering twice means multi entry; nobody doing so is only a guess at single entry. Double-ups of each kind have their own projected ownership (ADR 0040).

**Small / big slate**:
Small = 5 games or fewer. Each has its own field settings (ADR 0030).

**Average miss**:
How far projected ownership is from actual, in percentage points: the mean gap over everyone who had a projection at lock or was drafted. Most of those players are near 0% on both sides, so it looks small; read it against the baseline's on the same slate.

**Baseline** (ownership):
The simple ownership guess the field simulation must beat: projected points above the usual for a player's salary, turned into percentages.
_Avoid_: fill baseline (NBA minutes, see Team fill)

**Cumulative ownership**:
The sum of a lineup's players' ownership; measures how chalky the lineup is.

**Field simulation**:
Generating many lineups with player projections redrawn from their ranges to imitate the contest field; the source of projected ownership.

**Chalk / Leverage**:
Chalk: heavily owned players. Leverage: being underweight chalk or overweight low-owned players where the math says it pays.

**Stack / Bring-back**:
Stack: a QB with his own receivers. Bring-back: a player from the opposing team in the same lineup. Both are optional settings.

**Lock / Slot lock**:
A *lock* puts a player in every lineup the Optimizer builds; a *slot lock* also pins him to one roster slot he can play (NFL: his position or FLEX; NBA: any DraftKings slot he is listed for, e.g. UTIL). The *Locked players* tab on the Optimizer shows the slots with the locked players in them (unpinned ones shown where they fit, marked "any"), plus salary used and left.

**Locked lineup**:
A finished lineup the Owner saved from the Optimizer (Lock on its card), kept per slate on the server in the *Locked lineups* tab. Its Late swap button locks its players whose games have started in their slots and leaves the rest open.
_Avoid_: locked lineup for the board of locked players (say locked players)

**Late swap**:
Building lineups from the *swap time* on: in the Optimizer (NFL and NBA), players from games that start before it are left out unless the Owner locks them (lock the ones already in the lineup); the rest is optimized as usual. Planning tool: the Owner makes the swap on DraftKings by hand.

**Swap time**:
The start time picked in the Optimizer's Swap time menu (NBA tip-offs, NFL kickoffs; on NBA it replaced the team-exclude bar); it pretends the clock is at that time. The first one = the whole slate. Defaults to the next one still to come.
_Avoid_: lock time (DraftKings' term for the slate's first tip-off)

**Not proven yet**:
Label for any edge or calibration measured on fewer than ~8–10 slates. NBA daily backtest: under 10 scored game days.

**Daily backtest (NBA)**:
Each finished game day scored against its box scores, using only the projections frozen before each game's tip: minutes and DK points error and bias, and how often the actual DK points fell between Floor and Ceiling (coverage, target 80%). Stored per game day and *variant* ('live' = what the site showed; other variants are *re-runs*).

**Re-run (NBA backtest variant)**:
A past game day projected again from what the site had before each tip (kept props and lines, each player's team, status and position as the run saw them, the run's settings) with one setting changed, never shown on the Rankings page. 'rerun' = the same settings: it must equal 'live' (the reproduction check). Other variants are compared player by player with 'rerun', not with 'live'. A game whose odds were updated after the last run before tip, or a run that lacked box scores stored later, is *not reproducible* and left out.

**Rate fit (NBA)**:
Per-stat rate settings fitted on past box scores alone: each player-game's stats predicted as per-minute rate × the minutes he actually played, rates from games before that day only, each season scored by settings fitted on the other seasons. Evidence for the Owner; it never changes the settings.
_Avoid_: season-weight tuning (the single season-weight list it replaced)

**Level (Solid / Pro / Met)**:
How good a measure on the scorecard is (ADR 0033). *Solid*: good enough to rely on, with known weak spots. *Pro*: what to expect from a serious paid service. *Met*: the strict final standard, given only when the whole 95% range is inside it (measures counted as "so many of 10" have no range and go by the count). Below Solid is "Not yet"; under 10 slates is "Not enough data".
_Avoid_: Vegas level, Close (a rejected label)

**Scorecard**:
The "How close are we?" section at the top of the Backtest page: every measure with its number, 95% range, level and what is still needed for the next one.

**Props-off test**:
A past slate projected again with every player prop hidden and team totals still on, compared with the closing prices and the results. It shows how good our own minutes and rates are; players with props otherwise get theirs from the sportsbooks.

**Volume (NFL)**:
A player's chances: pass attempts, carries and targets. The NFL counterpart of NBA minutes; *rates* are yards, catches and touchdowns per chance.

**Closing price / market minutes**:
Our last stored price before a game starts. *Market minutes* = the minutes those prices imply for a player.

**Place in the spread**:
Where a real result landed among the simulated ones, 0% to 100%. If the simulated spreads are right, every tenth holds 10% of real results.

**Field strength**:
The average projected points of a field's lineups. The scorecard compares the simulated field's with the real field's; a simulated field that is too strong makes Cash % too low.

**Skill (vs DK average)**:
1 − our DK-points error ÷ the error of DraftKings' own average points on the same players. Above 0 = better than that naive baseline.

**Out-of-sample**:
Judging a strategy on slates it was not tuned on.

## League

**League**:
One of the Owner's season-long fantasy leagues on ESPN, with its own rosters, lineup slots and scoring rules. NFL only for now.
_Avoid_: contest, slate (those are DraftKings)

**My player / Taken / Available**:
Where a player stands in the chosen league: on the Owner's fantasy team, on another fantasy team, or on none (a free agent or on waivers).
_Avoid_: owned, ownership (that's the share of a DraftKings field)

**League scoring**:
The league's own scoring rules as read from ESPN, applied to our projected stats. A rule for something we do not project is named on the page, never estimated.

**Optimal lineup**:
The legal lineup from the Owner's own roster with the most projected points in league scoring for the week. Players whose games have started stay where they are. It never suggests available players. Saved with each sync, not shown on the pages.
_Avoid_: best lineup by win chance (it goes by points); lineup, alone, for DraftKings lineups

**Your team** (My team page):
The players in the Owner's current ESPN starting lineup. Its total at an earlier update is those same players' points at that update, not the lineup the Owner had then.

**Matchup**:
The Owner's fantasy team against this week's opponent in the league. It can last more than one NFL week (often the playoffs); points of its earlier weeks count.
_Avoid_: game (that's an NFL or NBA game)

**Win chance**:
The share of simulated weeks in which the Owner's ESPN lineup ends above the opponent's, both as set at the last sync (ADR 0042). In a matchup with weeks still to come it is the chance to lead after this week.
_Avoid_: win rate (sounds like a past record), Cash % (that's DraftKings)

**League sync**:
Reading a league's rosters, lineups and scoring rules from ESPN. It only reads; the Owner makes every move on ESPN.

## Working on the project

**Owner**:
The user: approves features, data sources, method changes, priorities and releases.

**Blocked question**:
A question raised instead of guessing about data, numbers or the projection method; work on that part stops until the Owner answers.
_Avoid_: best guess

**Status file**:
`docs/status/<area>.md`: an area's rules and current Status, the memory that outlives sessions.