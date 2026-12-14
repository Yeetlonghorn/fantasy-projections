@echo off
rem Run by the "Fantasy Projections Server" scheduled task (scripts\install_always_on.ps1)
rem at boot as SYSTEM, so the PC server is up whoever is logged in, or nobody.
rem Same steps as start.bat; restarts the server if it ever stops.
rem %1 = full path of python.exe (SYSTEM has no "py" on its PATH).
setlocal
cd /d "%~dp0.."
set "PY=%~1"
if "%PY%"=="" set "PY=py"
set "LOG=data\server-task.log"

:loop
echo [%date% %time%] starting > "%LOG%"
rem The checkout belongs to the Owner's account: tell git that is fine for SYSTEM.
git -c safe.directory=* pull --quiet >> "%LOG%" 2>&1
"%PY%" -m pip install --quiet --disable-pip-version-check -r requirements.txt >> "%LOG%" 2>&1
"%PY%" scripts\run_week.py --serve --host 0.0.0.0 >> "%LOG%" 2>&1
echo [%date% %time%] server stopped, restarting in 60s >> "%LOG%"
timeout /t 60 /nobreak >nul
goto loop
