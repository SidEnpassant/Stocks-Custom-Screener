@echo off
REM Records NSE intraday snapshots while the market is open (09:15-15:30 IST, Mon-Fri).
REM Leave this running during the session; it sleeps between samples and stops asking
REM NSE for data outside session hours. Ctrl+C to stop.
REM One sample only (to test it works): run_intraday.bat --once
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No .venv found. Run: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
  exit /b 1
)
".venv\Scripts\python.exe" -m scanner.intraday %*
