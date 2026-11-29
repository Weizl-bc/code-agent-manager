@echo off
rem ============================================================
rem  free-ports.cmd — 释放被占用的端口 (默认 8000 + 8010)
rem
rem  用于上一轮 start.cmd 被硬杀(关窗口/taskkill脚本)留下孤儿
rem  python.exe / node.exe 仍占着端口时, 下次启动报
rem  "Port 8010 is already in use" / "Errno 10048 ... bind"。
rem  双击即可清理, 或传参自定义:
rem      free-ports.cmd 8000 8010 9000
rem
rem  只杀 LISTENING 在指定端口上的进程; 不动其它端口。
rem ============================================================
setlocal enabledelayedexpansion

if "%~1"=="" (
  set "PORTS=8000 8010"
) else (
  set "PORTS=%*"
)

echo ============================================================
echo   free-ports: 释放占用端口  [ %PORTS% ]
echo ============================================================

set /a KILLED=0
for %%p in (%PORTS%) do (
  set "FOUND=0"
  for /f "tokens=5" %%a in ('netstat -ano ^| findstr /c:":%%p " ^| findstr "LISTENING"') do (
    set "FOUND=1"
    >nul 2>nul taskkill /F /PID %%a
    if !errorlevel! equ 0 (
      echo   [OK]   端口 %%p  -^>  已终止 PID %%a
      set /a KILLED+=1
    ) else (
      echo   [WARN] 端口 %%p  -^>  PID %%a 终止失败^(可能已退出^)
    )
  )
  if "!FOUND!"=="0" echo   [Idle] 端口 %%p  空闲
)

echo ------------------------------------------------------------
echo   完成: 共清理 !KILLED! 个进程
echo ============================================================
endlocal
exit /b 0
