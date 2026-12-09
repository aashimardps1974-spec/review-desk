@echo off
cd /d "%~dp0"
if not exist .env (
  copy .env.example .env >nul
  echo Created .env. Open it, paste your OPENAI_API_KEY, save, then run this again.
  notepad .env
  pause
  exit /b
)
start "" http://127.0.0.1:8000
python server.py
pause
