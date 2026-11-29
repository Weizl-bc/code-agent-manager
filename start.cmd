@echo off
rem ============================================================
rem  code-agent-manager dev launcher (single terminal)
rem  backend : uvicorn app.main:app  (default 0.0.0.0:8000)
rem  frontend: vite dev             (default 127.0.0.1:8010, strictPort)
rem            proxy /api -> backend
rem
rem  Uses `start /b` to run both services IN THIS TERMINAL and
rem  prints their logs here. Press Ctrl+C to stop both.
rem
rem  Port guarding (survives forced-kill too):
rem    1) guarded ports (CAM_PORT + 8010) are recorded in
rem       .dev-ports.txt BEFORE services start, so even a forced kill
rem       (hard kill / taskkill of this script) leaves a record.
rem    2) next launch reads the record and force-kills whatever still
rem       listens on those ports, then starts fresh.
rem    3) graceful exit: Ctrl+C broadcasts to the console group; on
rem       plain Exit path we also diff current listeners against the
rem       pre-launch baseline (BASEFILE) and kill only ports we started.
rem       A 3s settle delay covers the async `start /b` window so a
rem       freshly-awning vite cannot be missed.
rem
rem  Optional env vars: CAM_HOST  CAM_PORT  CAM_BACKEND_URL
rem  Usage: set CAM_PORT=9000 ^&^& start.cmd
rem ============================================================
setlocal

if not defined CAM_HOST set "CAM_HOST=0.0.0.0"
if not defined CAM_PORT set "CAM_PORT=8000"
if not defined CAM_BACKEND_URL set "CAM_BACKEND_URL=http://127.0.0.1:%CAM_PORT%"

set "BE=%~dp0backend"
set "FRONT=%~dp0frontend"
set "PY=%BE%\.venv\Scripts\python.exe"

rem guarded ports (backend + frontend 8010)
set "GUARD_PORTS=%CAM_PORT% 8010"
set "PORTFILE=%~dp0.dev-ports.txt"
rem pre-launch PID baseline for guarded ports; on exit we kill only
rem ports that appeared AFTER this (never touch concurrently-running
rem instances that were already here when we started)
set "BASEFILE=%TEMP%\_cam_base_pids.txt"

rem ------------------------------------------------------------
rem  1) Clean up leftovers from a previous forced kill.
rem     If the script was hard-killed, its trap never ran and the
rem     port record file says what to kill. Force-kill any process
rem     still listening there, then start fresh.
rem ------------------------------------------------------------
if exist "%PORTFILE%" (
  echo [Clean] leftover port records from last run found, releasing...
  for /f "usebackq delims=" %%p in ("%PORTFILE%") do (
    for /f "tokens=5" %%a in ('netstat -ano ^| findstr /c:":%%p " ^| findstr "LISTENING"') do (
      >nul 2>nul taskkill /F /PID %%a && echo   [Clean] released port %%p ^(PID %%a^)
    )
  )
  del "%PORTFILE%"
)

rem ------------------------------------------------------------
rem  2) Record guarded ports BEFORE starting (see header step 1).
rem ------------------------------------------------------------
> "%PORTFILE%" echo %CAM_PORT%
>>"%PORTFILE%" echo 8010

rem 2.5) snapshot PIDs already listening on guarded ports (baseline)
> "%BASEFILE%" echo.
for %%p in (%GUARD_PORTS%) do for /f "tokens=5" %%a in ('netstat -ano ^| findstr /c:":%%p " ^| findstr "LISTENING"') do >>"%BASEFILE%" echo %%a

if not exist "%PY%" (
  echo [ERROR] backend venv not found: %PY%
  echo   Create it in backend/ first:
  echo     cd backend
  echo     py -m venv .venv ^&^& .venv\Scripts\pip install -e .
  pause
  exit /b 1
)

if not exist "%FRONT%\package.json" (
  echo [ERROR] frontend project not found: %FRONT%
  pause
  exit /b 1
)

where npm >nul 2>nul
if errorlevel 1 (
  echo [ERROR] npm not found. Install Node.js first.
  pause
  exit /b 1
)

if not exist "%FRONT%\node_modules" (
  echo [INFO] node_modules missing, running npm install...
  pushd "%FRONT%"
  call npm install
  popd
  if errorlevel 1 (
    echo [ERROR] npm install failed.
    pause
    exit /b 1
  )
)

rem NOTE: keep the LONG paths here. Do NOT convert to 8.3 short paths (%%~sI):
rem   vite's fs.allow check on Windows unconditionally denies any file path that
rem   contains '~', so launching with a short cwd 403s every request
rem   (request url "D:/.../CODE-A~1/.../index.html" is outside of Vite serving
rem   allow list). `start /d` sets each child's cwd without nested-quote issues
rem   on paths with spaces.

echo ============================================================
echo   Both services started in THIS terminal, logs below.
echo   Press Ctrl+C to stop them.
echo   [backend ] http://127.0.0.1:%CAM_PORT%   ^(CAM_HOST=%CAM_HOST%^)
echo   [frontend] http://127.0.0.1:8010         ^(strictPort, proxy /api -^> %CAM_BACKEND_URL%^)
echo ============================================================

rem backend: run uvicorn from backend/ (app.main needs that cwd)
start "" /b /d "%BE%" cmd /c ""%PY%" -m uvicorn app.main:app --host %CAM_HOST% --port %CAM_PORT%"

rem frontend: run vite from frontend/, pass proxy target via env var
start "" /b /d "%FRONT%" cmd /c "set CAM_BACKEND_URL=%CAM_BACKEND_URL% && npm run dev"

rem Keep the terminal alive for user-chosen exit (or Ctrl+C).
echo.
echo   Press Ctrl+C to stop now, or press any key to stop both...
pause >nul
echo [Stop] cleaning up frontend/backend processes...
rem give the async `start /b` children up to ~3s to finish binding their
rem sockets so the diff below cannot miss a freshly-started listener
>nul 2>nul ping 127.0.0.1 -n 4
call :exit_cleanup
del "%PORTFILE%" >nul 2>nul
del "%BASEFILE%" >nul 2>nul
endlocal
exit /b

rem ------------------------------------------------------------
rem  Sub: exit cleanup - kill only listeners that are NEW since
rem  launch (baseline in BASEFILE); never kill pre-existing ones
rem ------------------------------------------------------------
:exit_cleanup
for %%p in (%GUARD_PORTS%) do (
  for /f "tokens=5" %%a in ('netstat -ano ^| findstr /c:":%%p " ^| findstr "LISTENING"') do (
    findstr /b /x "%%a" "%BASEFILE%" >nul 2>nul || (
      >nul 2>nul taskkill /F /PID %%a && echo   [Clean] stopped PID %%a launched by this script ^(port %%p^)
    )
  )
)
exit /b