#!/usr/bin/env bash
set -euo pipefail

# One-command setup for a brand-new Mac after `git clone https://github.com/chuyu112/fvideo.git`
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

echo "==> [1/4] Checking Python 3.11+ & FFmpeg..."
PYTHON_BIN="$(command -v python3.12 || command -v python3.11 || command -v python3)"
if [ -z "${PYTHON_BIN:-}" ]; then
  echo "ERROR: python3 (3.11+) not found. Install via: brew install python@3.12"
  exit 1
fi
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "INFO: ffmpeg/ffprobe not found. Install via: brew install ffmpeg"
fi

echo "==> [2/4] Setting up .venv-platform & installing dependencies..."
if [ ! -d ".venv-platform" ]; then
  "$PYTHON_BIN" -m venv .venv-platform
fi
.venv-platform/bin/python -m pip install --upgrade pip >/dev/null
.venv-platform/bin/python -m pip install -e ".[dev,mcp]"

echo "==> [3/4] Checking optional CLI plugins (Flova / Jimeng / Codex / Grok)..."
command -v flova >/dev/null 2>&1 && echo "  - flova: $(flova version 2>/dev/null | head -c 120)" || echo "  - flova: not installed (curl -fsSL https://cli.flova.ai/install-cn.sh | sh)"
command -v dreamina-canvas >/dev/null 2>&1 && echo "  - dreamina-canvas: installed" || echo "  - dreamina-canvas: not installed (curl -fsSL https://jimeng.jianying.com/canvas-cli/install.sh | bash)"
command -v codex >/dev/null 2>&1 && echo "  - codex: $(codex --version 2>/dev/null || echo installed)" || echo "  - codex: not installed"
GROK_BIN="${FVIDEO_GROK_BIN:-}"
if [ -z "$GROK_BIN" ]; then
  if [ -x "$HOME/.grok/bin/grok" ]; then GROK_BIN="$HOME/.grok/bin/grok"
  elif [ -x "$HOME/.local/bin/grok" ]; then GROK_BIN="$HOME/.local/bin/grok"
  elif command -v grok >/dev/null 2>&1; then GROK_BIN="$(command -v grok)"
  fi
fi
if [ -n "${GROK_BIN:-}" ]; then
  echo "  - grok: $("$GROK_BIN" --version 2>/dev/null || echo installed)（登录：grok login；无浏览器用 grok login --device-auth）"
else
  echo "  - grok: not installed (curl -fsSL https://x.ai/cli/install.sh | bash)"
fi

echo "==> [4/4] Building native macOS FVideo.app (assets_library/ auto-loaded)..."
bash "$ROOT_DIR/scripts/build_macos_app.sh"

echo ""
.venv-platform/bin/python scripts/verify_reference_assets.py || echo "请核对当前分支的 assets_library 目录，补齐后再制片。"
echo "Run: open \"$ROOT_DIR/FVideo.app\""
