#!/usr/bin/env bash
# 停掉导演台进程和它占用的端口。不删除会话目录，对话还在。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${FVIDEO_DIRECTOR_PORT:-18766}"
SESSION_DIR="${FVIDEO_DIRECTOR_SESSION_DIR:-$ROOT/workspace/fvideo_app/director_pi}"
PID_FILE="$SESSION_DIR/director.pid"
LOCK_DIR="$SESSION_DIR/lock"

if [[ "${1:-}" == "--if-unhealthy" ]]; then
  if curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
    exit 0
  fi
fi

pids=()
if [[ -f "$PID_FILE" ]]; then
  pid="$(tr -cd '0-9' <"$PID_FILE" || true)"
  if [[ -n "$pid" ]]; then
    pids+=("$pid")
  fi
fi
if [[ -f "$LOCK_DIR/pid" ]]; then
  pid="$(tr -cd '0-9' <"$LOCK_DIR/pid" || true)"
  if [[ -n "$pid" ]]; then
    pids+=("$pid")
  fi
fi
if command -v lsof >/dev/null 2>&1; then
  while IFS= read -r pid; do
    [[ -n "$pid" ]] && pids+=("$pid")
  done < <(lsof -ti "tcp:${PORT}" -sTCP:LISTEN 2>/dev/null || true)
fi

for pid in "${pids[@]:-}"; do
  [[ -z "${pid:-}" ]] && continue
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    sleep 0.2
    kill -9 "$pid" 2>/dev/null || true
  fi
done

rm -rf "$LOCK_DIR"
rm -f "$PID_FILE"
echo "已清理导演台进程（会话文件仍留在 ${SESSION_DIR}）"
