@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
py -3 -V >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -V >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python not found. Install it from https://www.python.org/downloads/
  pause
  exit /b 1
)
echo Endpoint for the bot: http://127.0.0.1:8787/quota
echo Keep this window open while the bot is asking. Ctrl+C to stop.
echo.
%PY% scripts\serve.py --port 8787
pause
