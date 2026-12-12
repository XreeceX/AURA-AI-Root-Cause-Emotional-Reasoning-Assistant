@echo off
rem Double-click to start AURA and open the dashboard.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up AURA, this takes a few minutes...
  python run.py
) else (
  ".venv\Scripts\python.exe" run.py
)
pause
