@echo off
REM Opens the dashboard at http://localhost:8501
REM --server.address 0.0.0.0 lets a phone on the same Wi-Fi reach it too.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No .venv found. Run: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
  exit /b 1
)
".venv\Scripts\python.exe" -m streamlit run dashboard\app.py --server.address 0.0.0.0 --server.headless true
