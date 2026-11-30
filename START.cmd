@echo off
cd /d "%~dp0"
if not exist monitor.py (
    echo Bitte die ZIP-Datei zuerst vollstaendig entpacken und START.cmd im entpackten Ordner oeffnen.
    pause
    exit /b 1
)
py -B monitor.py --browser %*
set "airrex_exit=%errorlevel%"
pause
exit /b %airrex_exit%
