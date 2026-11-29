#!/usr/bin/env bash
# code-agent-manager 一键启动 (在当前位置同时跑前后端, 日志共用同一终端)
#   后端  : uvicorn app.main:app   (默认 CAM_HOST=0.0.0.0 CAM_PORT=8000)
#   前端  : vite dev              (默认 http://127.0.0.1:8010, strictPort
#                                  代理 /api -> 后端)
#
#   停止: 在本终端按 Ctrl+C. 控制台会把 CTRL_C 广播给终端内所有进程;
#         脚本再按"启动时新增的真实 PID"补杀, 不误伤并发中别的实例.
#
#   强制退出兜底: 若脚本被强杀 (关闭终端窗口 / taskkill / kill -9),
#         trap 清理不会执行, 前后端进程会残留. 因此:
#         · 每次启动时把本次实际监听的端口写入 .dev-ports.txt;
#         · 下一次启动前先按记录文件强杀残留进程, 保证端口净空.
#
#   可选环境变量: CAM_HOST / CAM_PORT / CAM_BACKEND_URL
#   用法: CAM_PORT=9000 ./start.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BE="$ROOT/backend"
FRONT="$ROOT/frontend"
PY="$BE/.venv/Scripts/python.exe"          # Windows / Git Bash
[[ -f "$PY" ]] || PY="$BE/.venv/bin/python" # WSL / Linux / macOS

CAM_HOST="${CAM_HOST:-0.0.0.0}"
CAM_PORT="${CAM_PORT:-8000}"
CAM_BACKEND_URL="${CAM_BACKEND_URL:-http://127.0.0.1:${CAM_PORT}}"
PORTS_RE=":(${CAM_PORT}|8010)$"
PORTFILE="$ROOT/.dev-ports.txt"

# ---------- 预检查 ----------
[ -x "$PY" ] || { echo "[错误] 未找到后端虚拟环境: $PY"; echo "  请先在 backend/ 下创建: py -m venv .venv && .venv\\Scripts\\pip install -e ."; exit 1; }
[ -f "$ROOT/frontend/package.json" ] || { echo "[错误] 未找到前端工程: $FRONT"; exit 1; }
command -v npm >/dev/null 2>&1 || { echo "[错误] 未找到 npm, 请先安装 Node.js"; exit 1; }
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "[提示] 前端依赖未安装, 正在 npm install..."
  ( cd "$FRONT" && npm install )
fi

# ---------- 清理上次强制退出留下的残留 (读 .dev-ports.txt) ----------
kill_pid() { # $1=pid, 按平台强杀
  if command -v taskkill >/dev/null 2>&1 && [ -n "${MSYSTEM:-}" ]; then
    taskkill //F //PID "$1" >/dev/null 2>&1 || true
  else
    kill -9 "$1" 2>/dev/null || true
  fi
}

if [ -f "$PORTFILE" ]; then
  echo "[清理] 发现上次退出未能清理的端口记录, 正在释放残留进程..."
  while IFS= read -r p; do
    [ -z "$p" ] && continue
    local_pid="$(netstat -ano 2>/dev/null | awk -v re=":${p} " '$0 ~ re && $4=="LISTENING" {print $NF}' | sort -u || true)"
    for pid in $local_pid; do
      kill_pid "$pid"
      echo "    已释放端口 $p (PID $pid)"
    done
  done < "$PORTFILE"
  rm -f "$PORTFILE"
fi

# ---------- 记录启动前的端口占用基线 (停服时不误杀并发中的其它实例) ----------
BASE_PIDS="$(netstat -ano 2>/dev/null | awk -v re="$PORTS_RE" 'NR==1{next} $2 ~ re && $4=="LISTENING" {print $NF}' | sort -u)" || BASE_PIDS=""

PIDS=()   # 外壳 (MSYS/Linux) pid, 用 kill 信号
WPIDS=()  # 由 netstat 捕获的真实监听 pid (清理时强杀)
APORTS=() # 本次实际监听端口 (写入记录文件, 供下次清理)

backend() {
  cd "$BE"
  exec "$PY" -m uvicorn app.main:app --host "$CAM_HOST" --port "$CAM_PORT"
}
frontend() {
  cd "$FRONT"
  export CAM_BACKEND_URL="$CAM_BACKEND_URL"
  exec npm run dev
}

# 轮询 netstat 记下"本次新增"的监听 pid (vite 1~2s 内才绑上端口)
capture_listeners() {
  for _ in $(seq 1 12); do
    cur="$(netstat -ano 2>/dev/null | awk -v re="$PORTS_RE" 'NR==1{next} $2 ~ re && $4=="LISTENING" {print $NF}' | sort -u || true)"
    for p in $cur; do
      case " $BASE_PIDS " in *" $p "*) ;; *) \
        case " ${WPIDS[*]:-} " in *" $p "*) ;; *) WPIDS+=("$p")
          ap="$(netstat -ano 2>/dev/null | awk -v pid="$p" '$5==pid && $4=="LISTENING" {port=$2; sub(/^.*:/,"",port); print port}' | sort -u || true)"
          for q in $ap; do
            case " ${APORTS[*]:-} " in *" $q "*) ;; *) APORTS+=("$q");; esac
          done
        ;; esac;;
      esac
    done
    [ "${#WPIDS[@]}" -ge 2 ] && break
    sleep 1
  done
  # 端口记录: 强制退出/强杀时本文件即是下次启动的清理依据
  : > "$PORTFILE"
  for q in "${APORTS[@]:-}"; do echo "$q" >> "$PORTFILE"; done
  [ -s "$PORTFILE" ] || echo "无新增端口 (前后端可能未成功监听)" >&2
}

cleanup() {
  [ -n "${CLEANED:-}" ] && return
  CLEANED=1
  echo
  echo "[停止] 结束前后端进程..."
  # 1) 优雅: 先给外壳发信号 (uvicorn 收到 TERM 会走正常关停)
  for pid in "${PIDS[@]:-}"; do kill "$pid" 2>/dev/null || true; done
  sleep 1
  # 2) 补杀: Windows/Git Bash 下 vite 是独立子进程, 按住 PID 定向强杀;
  #    Linux/macOS 无 taskkill, 直接 kill.
  kill_known() {
    for wpid in "${WPIDS[@]:-}"; do kill_pid "$wpid"; done
  }
  kill_known
  wait 2>/dev/null || true
  # 3) 端口释放检查: 全部释放则删除记录文件; 仍有残留则保留供下次启动清理
  left="$(netstat -ano 2>/dev/null | awk -v re="$PORTS_RE" 'NR==1{next} $2 ~ re && $4=="LISTENING" {print $NF}' | sort -u || true)"
  if [ -n "$left" ]; then
    echo "[提示] 仍有端口被占用 (PID: $left), 已保留 $PORTFILE, 下次启动会自动释放"
  else
    rm -f "$PORTFILE"
  fi
}
trap cleanup EXIT INT TERM

# ---------- 启动 ----------
echo "[后端] http://127.0.0.1:${CAM_PORT}   (CAM_HOST=${CAM_HOST})"
echo "[前端] http://127.0.0.1:8010           (strictPort, 代理 /api -> ${CAM_BACKEND_URL})"
echo "前后端已启动, 在本终端按 Ctrl+C 停止..."
echo

backend &      PIDS+=($!)
frontend &     PIDS+=($!)
capture_listeners
wait