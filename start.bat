@echo off
title Fantasy Projections
cd /d "%~dp0"
echo Getting latest code...
git pull --quiet
echo Installing/updating packages...
py -m pip install --quiet --disable-pip-version-check -r requirements.txt
start "" cmd /c "timeout /t 45 >nul & start http://localhost:8000"
py scripts\run_week.py --serve --host 0.0.0.0
pause
