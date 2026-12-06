# fantasy-projections

Personal NFL fantasy projections built from betting markets, plus a DraftKings lineup optimizer.

- **Rankings**: Standard / Half-PPR / PPR / DraftKings with floor (p10), ceiling (p90) and market share.
- **Optimizer**: DraftKings classic, QB stacks, bring-backs, locks/excludes, exposures, many lineups, upload CSV.

![rankings](docs/rankings_wk13.png)

## Setup (once)
```bash
git clone https://github.com/Yeetlonghorn/fantasy-projections && cd fantasy-projections
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt fastapi uvicorn
```

## Every week
```bash
python scripts/run_week.py --season 2026 --week 13 --serve
```
Then open http://localhost:8000. That pulls Sleeper players/injuries, nflverse history, ESPN schedule,
DraftKings salaries, RotoWire props + lines from 10 books, matches IDs, projects, and starts the site.

Close to lock, refresh odds/injuries only (fast):
```bash
python scripts/run_week.py --season 2026 --week 13 --odds-only --serve
```

## Using the optimizer
Optimizer tab → pick slate → set lineups / stack / exposure → Optimize → **Download DK CSV** →
DraftKings: Lineups → Upload Lineups (CSV) for your contest.

## How projections work
1. Props from every book are de-vigged and converted to expected stats (Poisson / negative binomial / gamma).
2. Books are averaged into a consensus, sharp books (Circa) weighted higher.
3. Team totals give each team's implied points and volume; a usage model (recent target/carry shares)
   fills players and stats without props, so each team's totals add up.
4. 5,000 simulations per player give floor / median / ceiling and DK bonuses.

See `docs/ORG.md` for the agent team structure and `docs/QA_REPORT.md` for the latest audit.
