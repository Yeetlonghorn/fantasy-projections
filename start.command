#!/bin/bash
# Mac launcher: double-click in Finder. Updates code, installs packages, starts the site.
cd "$(dirname "$0")"
echo "Getting latest code..."
git pull --quiet
if [ ! -d .venv ]; then
  echo "First run: creating Python environment..."
  python3 -m venv .venv || { echo "Python 3 not found. Install it from python.org, then try again."; read -n 1; exit 1; }
fi
source .venv/bin/activate
echo "Installing/updating packages..."
pip install --quiet --disable-pip-version-check -r requirements.txt
( sleep 45; open http://localhost:8000 ) &
python scripts/run_week.py --serve
read -n 1 -p "Press any key to close..."
