# fantasy-projections

Personal NFL fantasy projections built from betting markets, plus a DraftKings lineup optimizer.

- **Rankings**: Standard / Half-PPR / PPR / DraftKings with floor (p10), ceiling (p90) and market share.
- **Optimizer**: DraftKings classic, QB stacks, bring-backs, locks/excludes, exposures, many lineups, upload CSV.

![rankings](docs/rankings_wk13.png)

## Setup (once, Windows)
```powershell
winget install --id Git.Git -e
winget install --id Python.Python.3.12 -e
# close and reopen PowerShell, then:
cd ~
git clone https://github.com/Yeetlonghorn/fantasy-projections
```

## Run it
Double-click **`start.bat`** in the folder. Your browser opens http://localhost:8000 once data has loaded (~45s).
The current week is detected automatically, odds refresh on their own (NFL at 6 AM, then hourly and every 30 minutes near kickoff on game days; NBA hourly from noon on game days, or from 6 AM when the first tip is before 3 PM; extra refreshes just before each game), and the **Refresh data** button pulls
the latest right away (use it before lock).

To open it from your phone anywhere, see [docs/TAILSCALE.md](docs/TAILSCALE.md).

Command line (any OS): `python scripts/run_week.py --serve` (`--season/--week` to pick a week, `--refresh-minutes 0` to turn off auto-refresh).

## Using the optimizer
Optimizer tab → pick slate → set lineups / stack / exposure → Optimize → **Download DK CSV** →
DraftKings: Lineups → Upload Lineups (CSV) for your contest.

## How projections work
1. Props from every book are de-vigged and converted to expected stats (Poisson / negative binomial / gamma).
2. Books are averaged into a consensus, sharp books (Circa) weighted higher.
3. Team totals give each team's implied points and volume; a usage model (recent target/carry shares)
   fills players and stats without props, so each team's totals add up.
4. 5,000 simulations per player give floor / median / ceiling and DK bonuses.

See `docs/backlog.md` for what's next, and `docs/QA_REPORT.md` for the latest audit.
