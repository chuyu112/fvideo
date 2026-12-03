# 本地实测 CLI 命令与 MCP 工具参考

> 本文档记录在当前 macOS 环境实测验证可用的工具路径、版本与命令格式。严禁在未查缓存的情况下调用任何扣费接口。

---

## 1. 基础运行时与协同 CLI（已验证）

| 工具 | 实测路径 | 版本 | 状态与说明 |
| :--- | :--- | :--- | :--- |
| `python3` (Homebrew / `.venv`) | `/opt/homebrew/bin/python3.12` | `3.12.13` | 项目 `.venv`（ADK `2.15.1`）与 `.venv-platform` 均基于此版本 |
| `ffmpeg` / `ffprobe` | `/opt/homebrew/bin/ffmpeg` | `9.0.1` | 可用；含 `ebur128` / `loudnorm` / `sidechaincompress` / `silencedetect` 等完整滤镜 |
| `codex` (ChatGPT 内置新版 · 首选) | `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex` | `0.171.0-alpha.13.2` | **FVideo 默认主力 LLM**；原生支持 `gpt-6.2-sol`、`gpt-6.2-astra` 等及 `model_reasoning_effort="xhigh"`（`low/medium/high/xhigh/max/ultra`） |
| `codex` (Homebrew 备用) | `/opt/homebrew/bin/codex` | `0.145.0` | 旧版仅支持 `gpt-5.6-sol`，`find_codex_bin()` 会自动优先选用上方新版 |
| `agy` | `/Users/Admin/.local/bin/agy` | `1.5.22` | 可用（自动备选）；支持 `gemini-4-neon-high` / `gemini-4-neon-medium` |

### `codex` 结构化调用模板（`gpt-6.2-sol` + `xhigh`）
```bash
"/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex" \
  -a never exec --ephemeral --skip-git-repo-check --ignore-user-config -s read-only \
  -m gpt-6.2-sol -c 'model_reasoning_effort="xhigh"' \
  --output-schema <schema.json> -o <out.json> -
```

### `agy -p` 标准调用模板（只读分析 / 独立质检）
```bash
agy -p "<明确的任务与文件路径，声明仅作只读分析，不执行任何 shell 命令>" \
  --model gemini-4-neon-medium \
  --output-format json \
  --json-schema '<严格JSON Schema>' \
  --print-timeout 300s
```

---

## 2. 即梦 CLI (`dreamina-canvas`)

- **二进制路径**：`/Users/liukangkang/.local/bin/dreamina-canvas`
- **版本**：`dreamina-canvas 1.5.1 (c252fd2a, public, cn)`
- **配套 Skill 路径**：`/Users/liukangkang/.agents/skills/dreamina-canvas-cli/SKILL.md`
- **当前认证状态**：待用户完成网页/扫码授权

### 2.1 认证与环境查询（只读，不扣费）
```bash
# 查看会话简报
dreamina-canvas briefing --format json

# 检查当前登录账号、会员与权益
dreamina-canvas auth account --format json

# 发起设备授权（默认打开浏览器；加 --no-browser 仅输出链接）
dreamina-canvas auth login --non-interactive --format json

# 等待设备授权完成（传入 auth login 返回的 data.challenge.deviceCode）
dreamina-canvas auth wait --device-code '<deviceCode>' --timeout 5m --format json

# 查看当前画布 / 新建并绑定画布
dreamina-canvas canvas current --format json
dreamina-canvas canvas create '<画布名>' --use --non-interactive --format json
```

### 2.2 模型、音色与素材上传/下载（不扣费）
```bash
# 查询音频模型目录（待登录后补全实测 canonical model ID）
dreamina-canvas model ls --type audio --format json

# 查询指定模型可用音色
dreamina-canvas voice ls --model '<model>' --format json

# 上传本地视频/音频素材到目标画布（本地预检可先加 --dry-run）
dreamina-canvas resource upload --project-id '<projectId>' --file '<本地路径>' --format json

# 下载已生成产物或字幕附件
dreamina-canvas resource download '<resourceId>' --project-id '<projectId>' --output '<本地文件路径>' --format json
dreamina-canvas resource download '<resourceId>' --project-id '<projectId>' --attachment subtitle --output '<字幕路径>' --format json
```

### 2.3 音频生成 / 视频翻译（CLI Schema 已确认，具体模型 ID 待登录后验证补全）
```bash
# 1) 全能配音 / 朗读 / 音乐生成（先保存草稿不加 --run，确认后加 --run；或单步 --run 后用 operation wait 等待）
dreamina-canvas node create audio \
  --project-id '<projectId>' \
  --mode tts \
  --model '<canonical_audio_model>' \
  --scenario omni-dubbing \
  --voice-id '<voiceId>' \
  --ref 'node:<videoOrAudioNodeId>' \
  --prompt '<配音或音效时间轴描述>' \
  --format json

# 音乐生成
dreamina-canvas node create audio \
  --project-id '<projectId>' \
  --mode music \
  --model '<canonical_music_model>' \
  --duration 30 \
  --prompt '<配乐描述>' \
  --format json

# 2) 视频多语种翻译（最长 6 分钟）
# 先只读检查资格与支持语种（不扣费）
dreamina-canvas node translate video inspect --node-id '<sourceVideoNodeId>' --format json
# 提交翻译并等待完成
dreamina-canvas node translate video \
  --node-id '<sourceVideoNodeId>' \
  --target-language zh \
  --wait \
  --format json

# 3) 等待异步生成操作完成
dreamina-canvas operation wait '<submitId>' --project-id '<projectId>' --format json
```

> **待登录后验证项**：
> - `model ls --type audio` 返回的 Seed Audio 1.5 准确 canonical model ID、支持场景（`text-reading` / `omni-dubbing` 等）及 `music` 模型列表；
> - CLI 当前 `1.5.1` 顶层命令列表中无独立 `separate/stem` 子命令，登录后将核查音频模型规格是否原生支持分轨输出，或是否需在流水线中补充本地方案。

---

## 3. LibTV CLI (`~/.libtv/libtv`)（生图 / 全能参考生视频）

- **二进制路径**：`/Users/Admin/.libtv/libtv`（版本 `1.1.1`，网页登录命令：`~/.libtv/libtv login web --open`）
- **已验证支持图+音频全能参考 (`mixed2video`) 的视频模型（实测 `libtv model <key>`）**：
  - `Seedance 2.5`（`star-video2.5`）：比例 `Auto(adaptive)/16:9/9:16/4:3/1:1/3:4/21:9`，清晰度 `480p/720p/1080p/4k`，时长 `4–30s`，`enableSound=on|off`，`count=1|2|4`，`enablePortraitCheck=1|0`
  - `Seedance 2.5 Flash`（`star-video2.5-flash`）：比例同上，清晰度 `480p/720p`，时长 `4–30s`，`enableSound=on|off`，`count=1|2|4`，`enablePortraitCheck=1|0`
  - `Seedance 2.5（样片模式）`（`star-video2.5-draft`）：比例同上，清晰度 `480p`，时长 `4–30s`，`enableSound=on|off`，`count=1|2|4`，`enablePortraitCheck=1|0`
  - `MAGI-2`（`magi-2`）：比例 `16:9/9:16/4:3/1:1/3:4/21:9`（无 Auto），清晰度 `1080p`，时长 `4–30s`，`count=1|2|4`（无 `enableSound` / `enablePortraitCheck` 参数）
  - `Wan 3.0`（`wanx3.0`）：比例 `Auto/16:9/9:16/4:3/1:1/3:4`，清晰度 `480P/720P/1080P`，时长 `2–30s`，`enableSound=on|off`，`count=1|2|4`
- **实测常用命令**：
  ```bash
  # 登录与检查账号状态
  ~/.libtv/libtv account info
  ~/.libtv/libtv login

  # 查询视频模型与完整规格（只读）
  ~/.libtv/libtv model search -t video
  ~/.libtv/libtv model star-video2.5

  # 新建项目 & 上传 4 份参考素材（图片 / 音频）
  ~/.libtv/libtv project create "FVideo 批量项目"
  ~/.libtv/libtv upload "参考1-主人公花花" -p <projectId> -f <img1> -t image
  ~/.libtv/libtv upload "参考4-参考音频" -p <projectId> -f <audio> -t audio

  # 创建全能参考视频节点并运行（注意 -s model= 必须传 modelName 而非 modelKey）
  ~/.libtv/libtv node create "FVideo-台湾" -p <projectId> -t video \
    --prompt "<提示词>" \
    -s "model=Seedance 2.5" -s modeType=mixed2video -s resolution=720p \
    -s ratio=9:16 -s duration=10 -s count=1 -s enableSound=on \
    --left <node1> --left <node2> --left <node3> --left <node4>
  ~/.libtv/libtv node <videoNodeId> -p <projectId> --run
  ```

---

## 4. FVideo Mac App 双框架 Harness 命令

- **Google ADK 量产引擎**（`.venv` 内已安装 `google-adk 2.11.0`）：
  ```bash
  .venv/bin/python backend/fvideo_engine.py env-check
  .venv/bin/python backend/fvideo_engine.py plan-and-run --config <config.json>
  ```
- **Pi Agent 对话与上下文引擎**（`pi_agent/` 内已安装 `@earendil-works/pi-agent-core@1.5.0`）：
  ```bash
  node pi_agent/pi_director_harness.mjs history
  node pi_agent/pi_director_harness.mjs chat --payload <payload.json>
  node pi_agent/pi_director_harness.mjs reset
  ```
- **编译原生 Mac App (`FVideo.app`)**：
  ```bash
  bash scripts/build_macos_app.sh
  open FVideo.app
  ```

