@echo off
REM Stops whatever is listening on the ClipPilot port (8765) and shows what it stopped.
setlocal
set "PORT=8765"
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue; if (-not $c) { 'Nothing is using port %PORT%.' } else { foreach ($p in ($c | Select-Object -ExpandProperty OwningProcess -Unique)) { $n = (Get-Process -Id $p -ErrorAction SilentlyContinue).ProcessName; Stop-Process -Id $p -Force; \"Stopped $n (process $p).\" } }"
echo.
pause
