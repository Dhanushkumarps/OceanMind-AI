@echo off
REM One-click launcher for Windows. Keeps pip temp files inside this folder (avoids "No space left on device" on C:).
cd /d "%~dp0"
if not exist .tmp mkdir .tmp
set TMP=%~dp0.tmp
set TEMP=%~dp0.tmp
if not exist .venv ( python -m venv .venv || ( echo Python 3.10+ is required & pause & exit /b 1 ) )
call .venv\Scripts\activate
python -c "import fastapi, pandas, sklearn, httpx" 2>nul || pip install --no-cache-dir -r requirements.txt
python run.py
pause
