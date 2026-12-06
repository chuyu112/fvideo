#!/usr/bin/env bash
# 启动独立的导演台进程。已经健康时直接返回，不会再起一个。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${FVIDEO_DIRECTOR_PORT:-18766}"
SESSION_DIR="${FVIDEO_DIRECTOR_SESSION_DIR:-$ROOT/workspace/fvideo_app/director_pi}"
LOG_FILE="${FVIDEO_DIRECTOR_LOG:-$ROOT/workspace/fvideo_app/director.log}"
PID_FILE="$SESSION_DIR/director.pid"
HEALTH_URL="http://127.0.0.1:${PORT}/health"

export PATH="${HOME}/.grok/bin:${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:${PATH:-/usr/bin:/bin}"

mkdir -p "$SESSION_DIR" "$ROOT/archive/pi_legacy" "$(dirname "$LOG_FILE")"

archive_legacy() {
  local name src dest
  for name in pi_session.json pi_chat_payload.json; do
    src="$ROOT/workspace/fvideo_app/$name"
    if [[ -f "$src" ]]; then
      dest="$ROOT/archive/pi_legacy/${name}.$(date +%Y%m%d%H%M%S).bak"
      mv "$src" "$dest"
      echo "已归档旧文件 $src -> $dest"
    fi
  done
}

health_ok() {
  curl -fsS --max-time 2 "$HEALTH_URL" >/dev/null 2>&1
}

archive_legacy

if health_ok; then
  echo "导演台已在运行：${HEALTH_URL}"
  exit 0
fi

bash "$ROOT/scripts/cleanup_director.sh" --if-unhealthy

if [[ ! -d "$ROOT/director/node_modules/@earendil-works/pi-coding-agent" ]]; then
  npm install --prefix "$ROOT/director" --no-audit --no-fund
fi

if ! command -v node >/dev/null 2>&1; then
  echo "没有找到 node。导演台需要 Node.js 22 或更新版本。" >&2
  exit 1
fi

if command -v setsid >/dev/null 2>&1; then
  setsid node "$ROOT/director/src/server.mjs" \
    --root "$ROOT" \
    --port "$PORT" \
    --session-dir "$SESSION_DIR" \
    >>"$LOG_FILE" 2>&1 < /dev/null &
  echo $! >"$PID_FILE"
else
  PYTHON_BIN="${FVIDEO_PYTHON:-$ROOT/.venv-platform/bin/python}"
  if [[ ! -x "$PYTHON_BIN" ]]; then
    PYTHON_BIN="$(command -v python3 || true)"
  fi
  if [[ -n "$PYTHON_BIN" ]]; then
    "$PYTHON_BIN" - "$LOG_FILE" "$PID_FILE" "$(command -v node)" "$ROOT/director/src/server.mjs" "$ROOT" "$PORT" "$SESSION_DIR" <<'PY'
import subprocess, sys
log_file, pid_file, node_bin, script, root, port, session_dir = sys.argv[1:8]
with open(log_file, "ab") as log_fp:
    proc = subprocess.Popen(
        [node_bin, script, "--root", root, "--port", port, "--session-dir", session_dir],
        stdin=subprocess.DEVNULL,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
with open(pid_file, "w", encoding="utf-8") as fp:
    fp.write(f"{proc.pid}\n")
PY
  else
    nohup node "$ROOT/director/src/server.mjs" \
      --root "$ROOT" \
      --port "$PORT" \
      --session-dir "$SESSION_DIR" \
      >>"$LOG_FILE" 2>&1 < /dev/null &
    echo $! >"$PID_FILE"
  fi
fi

for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if health_ok; then
    echo "导演台已启动：${HEALTH_URL}"
    exit 0
  fi
  sleep 0.25
done

echo "导演台没有在预期时间内就绪，请查看 $LOG_FILE" >&2
exit 1
