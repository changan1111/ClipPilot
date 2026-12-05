@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PY="
where py >nul 2>nul && (py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set "PY=py -3")
if not defined PY where python >nul 2>nul && (python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set "PY=python")
if not defined PY goto :nopy
%PY% Windows\windows_tools.py manage-users

pause
exit /b

:nopy
echo.
echo Python 3.11 or newer was not found on this computer.
where winget >nul 2>nul
if %errorlevel%==0 (
  echo Installing Python with winget ...
  winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
  echo.
  echo Python is installed. Close this window and double-click this file again.
) else (
  echo Install Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then double-click this file again.
)
echo.
pause
exit /b 1
