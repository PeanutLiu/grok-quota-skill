@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
py -3 -V >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -V >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python not found.
  pause
  exit /b 1
)
%PY% scripts\install.py --remove
echo.
pause
