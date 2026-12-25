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
ChatGPT.app 里当前的 Codex CLI 默认要人工批准。`exec` 是非交互的，会直接失败。调用里加上 `--config 'approvals_reviewer="auto_review"'`，并保持 `-s read-only`。不要改用户的 `~/.codex/config.toml`。
```bash
"/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex" \
  -a never exec --ephemeral --skip-git-repo-check --ignore-user-config \
  --config 'approvals_reviewer="auto_review"' -s read-only \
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

- **二进制路径**：`/Users/Admin/.local/bin/dreamina-canvas`
- **版本**：`dreamina-canvas 1.5.1 (c252fd2a, public, cn)`
- **配套 Skill 路径**：`/Users/Admin/.agents/skills/dreamina-canvas-cli/SKILL.md`
- **FVideo 微内核插件**：`plugins/custom/jimeng_audio.py`（注册名 `jimeng.seed_audio_15`，`plugins/registry.yaml` 中已设为 `audio.generate` / `audio.dub` 第一优先路由）
- **控制面 API**：
  - `GET /api/v1/studio/bootstrap`：返回 `tools.jimeng` 安装/登录态、`audio_providers` 与 `audio_routing_modes`
  - `POST /api/v1/studio/jimeng/login`：触发官方设备码授权（`auth login` → `auth wait`）
  - `POST /api/v1/studio/audio/produce`：对任意本地视频执行 5-Stage `fvideo × 即梦 CLI (Seed Audio 1.5)` 商业音频流水线（`dual_pass` / `bgm_only` / `single_pass` / `full_dub`）
  - `POST /api/v1/studio/batches/{run_id}/jobs/{job_id}/seed-audio`：对批次内单条视频执行 `dual_pass` / `bgm_only` / `single_pass` / `full_dub` 或单轨重配
- **当前认证状态**：待用户完成网页/扫码授权（在终端运行 `dreamina-canvas auth login` 或点击 FVideo Studio 顶部「登录即梦」按钮）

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

- 本机安装了 macOS arm64 版 `1.2.1`，程序在 `~/.libtv/libtv`，`~/.local/bin/libtv` 指向该文件。Codex 已识别用户级 Skill `~/.agents/skills/libtv-cli/SKILL.md`。
- 网页登录用 `libtv login web --open`。单独运行 `libtv login` 仅显示帮助。用 `libtv account info` 检查活跃账号，用 `libtv workspace list` 确认能访问工作区。
- 实测 `libtv model search -t image` 和 `libtv model search -t video` 可获取可见模型列表。创建节点时传 `-s "model=<modelName>"`，查询参数时用 `libtv model <modelKey>`。以下为 1.2.1 查询结果，执行前以在线规格为准。
  - 生图用 `libtv node create <名称> -p <画布UUID> -t image --prompt <提示词>`。Seedream 5.5（`doubao-seedream-5-5`）支持 `-s "model=Seedream 5.5" -s modeType=image2image -s ratio=9:16 -s quality=2K -s count=1`，可接 0–10 张图片。
  - 视频用 `libtv node create <名称> -p <画布UUID> -t video --prompt <提示词>`。Seedance 2.6（`star-video2.6`）支持 `-s "model=Seedance 2.6" -s modeType=mixed2video -s ratio=9:16 -s resolution=720p -s duration=5 -s count=1 -s enableSound=on`，可重复添加 `--left <参考节点>`。时长 4–30 秒，分辨率有 `720p`、`1080p`、`4k`。480p 交付需先确认生成档位，再在本地缩放。
  - 以上创建命令不触发生成。付费前先查缓存。视频另需确认镜头、检查配额。仅在检查通过后调用一次 `libtv node <节点ID> -p <画布UUID> --run`。
- **已验证支持图+音频全能参考 (`mixed2video`) 的视频模型（实测 `libtv model <key>`）**：
  - `Seedance 2.6 Flash`（`star-video2.6-flash`）为普通视频和 TVC 新任务的默认模型，默认 `480p`，支持 `480p/720p/1080p`，时长 `4–30s`，`count=1|2|4`。2026 年 12 月 24 日画布无参考视频报价为 480P 26 秒原价 234 积分，八折后 187 积分。只保存每秒 9 积分的基础价。运行 `.venv-platform/bin/python -B -m scripts.check_libtv_offers` 可只读核查优惠并对比上次记录。普通优惠、需视频参考的条件优惠和 CLI 不适用的活动分开列出。活动变化以重新查询为准。
  - `Seedance 2.5`（`star-video2.5`）：比例 `Auto(adaptive)/16:9/9:16/4:3/1:1/3:4/21:9`，清晰度 `480p/720p/1080p/4k`，时长 `4–30s`，`enableSound=on|off`，`count=1|2|4`，`enablePortraitCheck=1|0`
  - `Seedance 2.5 Flash`（`star-video2.5-flash`）：比例同上，清晰度 `480p/720p`，时长 `4–30s`，`enableSound=on|off`，`count=1|2|4`，`enablePortraitCheck=1|0`
  - `Seedance 2.5（样片模式）`（`star-video2.5-draft`）：比例同上，清晰度 `480p`，时长 `4–30s`，`enableSound=on|off`，`count=1|2|4`，`enablePortraitCheck=1|0`
  - `MAGI-2`（`magi-2`）：比例 `16:9/9:16/4:3/1:1/3:4/21:9`（无 Auto），清晰度 `1080p`，时长 `4–30s`，`count=1|2|4`（无 `enableSound` / `enablePortraitCheck` 参数）
  - `Wan 3.0`（`wanx3.0`）：比例 `Auto/16:9/9:16/4:3/1:1/3:4`，清晰度 `480P/720P/1080P`，时长 `2–30s`，`enableSound=on|off`，`count=1|2|4`
- **实测常用命令**：
  ```bash
  # 登录与检查账号状态
  ~/.libtv/libtv account info
  ~/.libtv/libtv login web --open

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

### 视频完成后自动取回

`node --run` 负责提交、等待结果和把下载地址写回画布。FVideo 等它正常退出后立即下载。不要给这一步设置固定秒数的外部超时，也不要看到任务号就结束进程。提前终止会让画布一直显示生成中，即使云端已有成片。

下载和状态查询仍有独立超时。排查中断任务时，先从对应任务目录的 `libtv_work/ckpt_*.json` 核对画布和节点，再用 `libtv node <nodeId> -p <projectId>` 查询。已提交的节点不要再执行 `--run`。确认完成后只下载原节点。

FVideo 优先使用 `LIBTV_BIN`，其次使用后台虚拟环境的 `bin/libtv`，未安装时沿用用户目录的 CLI。1.1.1 直接下载。1.2.1 要求 `--watermark`，程序按官方 `account info` 返回的当前会员状态传参，由服务端核验。

---

## 4. 早期 Pi / ADK 命令（当前 App 不走这里）

当前桌面端走微内核控制面，不调用 Pi Agent 或 Google ADK。下面两组命令只作早期记录，日常开发用 `scripts/start_microkernel_daemon.py` 和 `bash scripts/build_macos_app.sh`。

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


---

## Flova CLI (`flova`) 视频创作 Agent 平台

- **实测二进制路径**：`/Users/Admin/.local/bin/flova`（已升级至 `v0.0.17`，`ffprobe 9.0.1` 已就绪）
- **官方 Skill 软链**：`/Users/Admin/.agents/skills/flova -> /Users/Admin/.flova`（保留 `$HOME/.flova` 为唯一真源）
- **官方登录授权**：
  ```bash
  flova auth login            # 浏览器授权登录
  flova auth status           # 查看本地配置与 profile
  flova account user          # 验证真实登录态与会员/升级链接
  ```
- **微内核插件与路由**：
  - 自定义插件：[plugins/custom/flova_cli.py](file:///Users/Admin/Documents/fvideo/plugins/custom/flova_cli.py)（Provider ID：`flova.cli`）
  - 路由挂载：[plugins/registry.yaml](file:///Users/Admin/Documents/fvideo/plugins/registry.yaml)（已注册到 `video.generate` 与 `image.generate` 路由链）
- **Studio 控制面接口**：
  - `GET /api/v1/studio/bootstrap`：返回 `tools.flova` 登录态与 `video_providers` 中的 `flova.cli`
  - `POST /api/v1/studio/flova/login`：唤起浏览器登录授权
  - `GET /api/v1/studio/flova/projects`：读取 Flova 项目列表
  - `POST /api/v1/studio/flova/run`：后台异步提交 Flova 创作任务（零前端 CPU 阻塞，SSE 推送 `flova_done`）
  - `GET /api/v1/studio/flova/jobs/active`：查询后台 Flova 运行状态

---

## 5. Grok Build CLI (`grok`)

本机探针：Linux 上官方安装脚本装到的是 `grok 1.0.104 (c886b8920efa)`，路径 `~/.grok/bin/grok`。所有者 Mac 上同一 commit 的二进制显示为 `grok 2.0.13`，并有 `~/.local/bin/grok` 软链。两边的 `--help` 一致。**没有 `--no-auto-update`。**

| 项 | 实测 |
| :--- | :--- |
| 二进制查找顺序 | `FVIDEO_GROK_BIN`，然后 `~/.grok/bin/grok`，然后 `~/.local/bin/grok`，再 PATH |
| 版本 | `grok --version` → `grok 1.0.104 (c886b8920efa)` |
| 单次无头 | `-p` / `--single`。不带 prompt 时从 stdin 读；空 stdin 直接失败：`grok: -p -: prompt is empty`（exit 1，不进入登录） |
| 长提示词 | stdin，或 `--prompt-file <PATH>`。命令行上的 prompt 不会再拼接 stdin |
| 输出 | `--output-format json`（另有 `plain` / `streaming-json` / `streaming-messages-json` / `stream-json`） |
| 结构化 | `--json-schema` 这个 flag 存在，但已登录的 Cursor 托管会话会拒绝它。`grok.build` 不传这个参数，把 JSON Schema 写进提示词，再由微内核 `jsonschema` 校验 |
| 模型 | `-m` / `--model`。未登录 `grok models` 仍 exit 0，默认 `grok-4.6`，列出 `grok-4.6`、`grok-4.5` |
| 推理档 | `--reasoning-effort`（别名 `--effort`）。文档写明 `low` / `medium` / `high` / `xhigh` |
| 护栏 | 可以查资料、用工具。文案预设 `--max-turns 8`（`plugins/registry.yaml` 的 `max_turns` 可改）。轮次用完还没写出答案时，再发一次 `--tools '' --max-turns 1` 只要最终 JSON。推理档按界面所选原样传递，包括 `xhigh`。单次超时 3600 秒 |
| 登录 | `grok login`；无浏览器用 `grok login --device-auth`（别名 `--device-code`）。没有 `grok auth` 子命令 |
| 登录态探针 | `grok models`。未登录 stdout 含 `You are not authenticated.`，不读 `~/.grok` 凭证 |

未登录时这条命令（stdin 非空）exit 1，stdout 是一行 JSON，stderr 是同文的 `Error:`：

```bash
printf 'Reply with ONLY valid JSON: {"ok": true}' | grok \
  --output-format json --max-turns 1 --no-memory --no-subagents --no-plan \
  --disable-web-search --permission-mode dontAsk \
  --reasoning-effort high -m grok-4.6 -p
```

```json
{"type":"error","message":"Not signed in. To authenticate without a browser, run:\n  grok login --device-code\n\nAlternatively, set the XAI_API_KEY environment variable or run `grok login` on a machine with a browser."}
```

`plugins/registry.yaml` 里 `grok.build` 用上面这组 flag（reasoning 按请求插到 `-p` 前面，不传 `--json-schema`）。`llm.structured` / `llm.chat` 仍然以 `codex.local` 开头，`grok.build` 在 `agy.neon4` 之后。`grok.3` 仍是关闭的云端 OpenAI 兼容预留。

### 已登录实测（Mac mini，`grok login` 显示 `Signed in`）

带 `--json-schema` 的同一条命令被拒绝。stdout 是一行 JSON，stderr 是同文的 `Error:`。不要为此改去登出或改配 `XAI_API_KEY`。

```json
{"type":"error","message":"outputSchema (--json-schema) does not apply to Cursor-managed inference, which cannot hold a reply to a JSON Schema; to use it, configure a custom model endpoint, or unset CURSOR_API_KEY, run `grok logout`, set XAI_API_KEY and relaunch","cwd":"/Users/Admin"}
```

### 已登录成功包络（同一台 Mac，不带 `--json-schema`）

`grok-4.6`，约 4.5 秒，`subtype` 为 `success`。答案不在 `structured_output` 里，而是 `result` 和 `text` 中的 JSON 字符串 `"{\"ok\": true}"`。终端在 JSON 后面还会打一行 `Finishing session…`（解析时丢掉）。这条命令是在家目录跑的，所以 `usage.input_tokens` 到了 16430；应用里纯文本会改到空临时目录，不会把用户主目录读进去。

```json
{
  "text": "{\"ok\": true}",
  "stopReason": "end_turn",
  "type": "result",
  "subtype": "success",
  "is_error": false,
  "result": "{\"ok\": true}",
  "session_id": "bd44508e-1591-499e-bbf8-44ba396a8f68"
}
```

解析器取出 `result`，再 `json.loads`，得到 `{"ok": true}`。

### 还需要登录后核对

- `grok models` 在已登录账号下是否多出 `grok-4.7` 或其他 slug。同一二进制的帮助里出现过 `grok-4.7`，未登录清单里没有，所以下拉框先放了 `grok-4.6`（默认）、`grok-4.5`、`grok-4.7`。
- 长文案（拾花集导演提示词）在空目录里是否仍返回同样的 `result` 字符串，以及 `--permission-mode dontAsk` 会不会写文件。这次短探针没有写盘。
