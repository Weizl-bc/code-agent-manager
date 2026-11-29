#!/usr/bin/env bash
# code-agent-manager 一键停止 (强杀占用前后端端口的进程)
#   后端  : CAM_PORT (默认 8000, uvicorn)
#   前端  : 8010      (vite strictPort)
#
#   用途: 当 dev 终端被关闭/强杀, start.sh 的 trap 没机会跑, 前后端残留时,
#         手动跑这个把占着端口的进程杀掉. 没有进程在跑时也安全 (只报"无占用").
#
#   按"端口"定位真实监听 PID 再强杀, 不按进程名: 直接杀 node/python 会误伤
#   编辑器、语言服务器或其它无关程序. 真正的服务进程就是握着监听 socket 的
#   那个, 用 netstat/lsof 找到它的 PID 定点杀. 监听者一死, 外面的 cmd/npm
#   外壳 (都在 wait 子进程) 会自行退出, 不留孤儿.
#
#   可选环境变量: CAM_PORT (需与启动时一致)
#   用法: CAM_PORT=9000 ./stop.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORTFILE="$ROOT/.dev-ports.txt"
CAM_PORT="${CAM_PORT:-8000}"

# 平台适配: Windows/Git Bash 用 taskkill; Linux/macOS/WSL 用 kill
is_win() { command -v taskkill >/dev/null 2>&1 && [ -n "${MSYSTEM:-}" ]; }
kill_pid() {
  if is_win; then taskkill //F //PID "$1" >/dev/null 2>&1 || true
  else kill -9 "$1" 2>/dev/null || true; fi
}

# 按端口取 LISTENING 的真实 PID
pids_on_port() { # $1=port
  local port="$1"
  if is_win; then
    # Windows netstat -ano: $2=本地地址(0.0.0.0:8000) $4=状态 $NF=PID
    netstat -ano 2>/dev/null | awk -v re=":${port}$" '$2 ~ re && $4=="LISTENING" {print $NF}' | sort -u
  elif command -v lsof >/dev/null 2>&1; then
    lsof -ti tcp:"$port" -sTCP:LISTEN 2>/dev/null | sort -u
  elif command -v ss >/dev/null 2>&1; then
    ss -tlnpH 2>/dev/null | awk -v re=":${port} " '$0 ~ re {print $NF}' | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u
  else
    echo "" >&2
    return 0
  fi
}

# 端口集合: 后端 + 前端 8010, 再并入 .dev-ports.txt 里的记录
# (上次用自定义 CAM_PORT 启动且被强杀时, 记录文件里才是真实端口)
PORTS=("$CAM_PORT" "8010")
if [ -f "$PORTFILE" ]; then
  while IFS= read -r p; do
    [ -z "$p" ] && continue
    PORTS+=("$p")
  done < "$PORTFILE"
fi

killed=0
seen=""
for port in "${PORTS[@]}"; do
  # 去重: 同一端口可能在记录文件里与默认值重复
  case " $seen " in *" $port "*) continue;; esac
  seen="$seen $port"

  pids="$(pids_on_port "$port")"
  if [ -z "$pids" ]; then
    echo "  [停止] 端口 $port - 无进程监听"
    continue
  fi
  for pid in $pids; do
    kill_pid "$pid"
    echo "  [停止] 已杀 PID $pid (端口 $port)"
    killed=1
  done
done

# 清掉残留端口记录, 下次启动不必再按它清理
rm -f "$PORTFILE"

if [ "$killed" -eq 0 ]; then
  echo "无需停止: $CAM_PORT / 8010 上没有进程在跑."
else
  echo "完成: 前后端已停止."
fi