@echo off
rem ============================================================
rem  code-agent-manager dev stopper
rem  Force-kills whatever still LISTENs on the backend port
rem  (CAM_PORT, default 8000) and the frontend port (8010), plus
rem  any ports recorded in .dev-ports.txt from a prior run.
rem
rem  Use this when the dev terminal was closed / hard-killed and
rem  start.cmd's own cleanup never ran. Safe to run when nothing
rem  is up (it just reports "nothing listening").
rem
rem  We kill by PORT, not by process name: targeting node.exe /
rem  python.exe would risk killing your editor, language servers
rem  or other unrelated apps. The real server is the process that
rem  owns the listening socket, so we find it via netstat and kill
rem  that PID. Killing the listener lets its cmd/npm wrapper exit
rem  on its own (cmd /c and npm both wait on their child).
rem
rem  Optional env var: CAM_PORT (must match the one start.cmd used)
rem  Usage: set CAM_PORT=9000 ^&^& stop.cmd
rem ============================================================
setlocal enabledelayedexpansion

if not defined CAM_PORT set "CAM_PORT=8000"

set "ROOT=%~dp0"
set "PORTFILE=%ROOT%.dev-ports.txt"

rem Ports to release: backend + frontend 8010, plus any recorded
rem in .dev-ports.txt (covers a prior run that used a custom CAM_PORT
rem and was force-killed before it could clean up).
set "PORTS=%CAM_PORT% 8010"
if exist "%PORTFILE%" (
  for /f "usebackq delims=" %%p in ("%PORTFILE%") do (
    set "line=%%p"
    if not "!line!"=="" set "PORTS=!PORTS! !line!"
  )
)

set "KILLED=0"
for %%p in (%PORTS%) do (
  set "found=0"
  for /f "tokens=5" %%a in ('netstat -ano ^| findstr /c:":%%p " ^| findstr "LISTENING"') do (
    >nul 2>nul taskkill /F /PID %%a && (
      echo   [Stop] killed PID %%a on port %%p
      set "found=1"
    )
  )
  if "!found!"=="0" echo   [Stop] port %%p - nothing listening
  if "!found!"=="1" set "KILLED=1"
)

rem Drop the leftover port record so the next start.cmd doesn't redo this.
if exist "%PORTFILE%" del "%PORTFILE%" >nul 2>nul

if "!KILLED!"=="0" (
  echo All clear: nothing was running on %CAM_PORT% / 8010.
) else (
  echo Done: frontend and backend stopped.
)
endlocal
exit /b 0