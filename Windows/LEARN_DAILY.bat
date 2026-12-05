@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PY="
where py >nul 2>nul && (py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set "PY=py -3")
if not defined PY where python >nul 2>nul && (python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set "PY=python")
if not defined PY (
  echo Python 3.11 or newer was not found. Run INSTALL_AND_START.bat first.
  pause
  exit /b 1
)
%PY% Windows\windows_tools.py learn-daily

pause
exit /b
