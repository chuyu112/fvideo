#!/bin/zsh
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS:/usr/local/bin:/opt/homebrew/bin:$PATH"
base='http://127.0.0.1:18796'
check_video_lab_service() {
  /usr/bin/curl -fs --max-time 2 "$base/api/health" | /usr/bin/grep -q 'jade-lab-v1'
}
if ! check_video_lab_service; then
  /usr/bin/nohup /usr/bin/python3 jade_lab/server.py >> jade_lab/data/service.log 2>&1 < /dev/null &
  for count in {1..40}; do
    if check_video_lab_service; then break; fi
    /bin/sleep .25
  done
fi
if check_video_lab_service; then
  /usr/bin/open "$base/"
else
  echo '启动失败，请检查 jade_lab/data/service.log 和本机端口 18796。'
  exit 1
fi
