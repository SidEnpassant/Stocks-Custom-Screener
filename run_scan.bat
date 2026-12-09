@echo off
REM Evening scan: download the day, store it, classify it (BUILD_SPEC section 13).
REM Exit code 2 means NSE has not published today file yet; the scheduler retries.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No .venv found. Run: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
  exit /b 1
)
".venv\Scripts\python.exe" -m scanner.daily %*
exit /b %errorlevel%
