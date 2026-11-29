@echo off
rem GUI launcher helper: install deps if missing, then vite dev (cwd = frontend)
if not exist node_modules call npm install
call npm run dev
