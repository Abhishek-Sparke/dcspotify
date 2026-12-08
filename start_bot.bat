@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Creating .venv...
    python -m venv .venv
    .venv\Scripts\pip.exe install -r requirements.txt
)
echo Starting dcspotify 24/7 supervisor...
".venv\Scripts\python.exe" run_24_7.py
pause
