# Phase 4A 真实插件实测契约与 Schema 档案

> **实测日期**：2026-12-02  
> **实测原则**：严格遵守 Phase 4A **零扣费原则**，仅执行极简文本结构化 `ping`、只读 `list_tools` / `doctor` / `search_models` / `get_model`、`--help` 与 `schema` 探测，未调用任何生图/生音/生视频扣费接口。

---

## 1. Antigravity CLI（`agy.neon4`）

- **二进制路径**：`/Users/Admin/.local/bin/agy`
- **实测版本**：`1.5.22`（通过本机 Antigravity 统一 Keyring 自动鉴权，无需重复扫码）
- **可用模型实测**（`agy models`）：
  - `gemini-4-neon-medium`（常规拉片默认）
  - `gemini-4-neon-high` / `gemini-4-neon-xhigh`（复杂多角色拉片 / 深度独立质检）
  - `gemini-4-neon-low`、`gemini-4-carbon-*`、`gemini-4-hydrogen-*` 等
- **实测关键避坑（已在 `transports/cli_runner.py` 修复）**：
  1. `agy -p -` **不会**从 stdin 读取 prompt，而是把字面量 `"-"` 当作 prompt；正确写法为 `-p "{prompt}"` 配合 `--json-schema "{schema_file}"` 与 `--disable-slash-commands`。
  2. `agy` 在发生 `status: "ERROR"`（例如空 prompt 或鉴权失败）时仍可能以 `exit_code == 0` 返回 JSON envelope；`parse_agy_print_output` 已补充 `status == "ERROR"` / `error` 非空拦截。
- **结构化 `ping` 实测结果**：通过（`exit=0`，`status="SUCCESS"`，`structured_output={"ok": true, "pong": "agy_ok"}`）。

---

## 2. Codex CLI（`codex.local`）

- **二进制路径**：`/opt/homebrew/bin/codex`
- **实测版本**：`codex-cli 0.145.0`
- **实测关键避坑（已在 `transports/cli_runner.py` 修复）**：
  1. `-a never` 必须作为顶层参数放在 `exec` **之前**（`codex -a never exec ...`），放在 `exec` 之后会直接报错 `exit=2: unexpected argument '-a'`。
  2. 在非 Git 仓库目录执行必须传 `--skip-git-repo-check`。
  3. 支持 `--output-schema <schema_file>` 原生强制输出符合 JSON Schema 的结果，并写入 `-o <output_file>`。
  4. 本机 `~/.codex/config.toml` 中配置了 `model = "gpt-6.2-sol"`（在当前 ChatGPT 账号下返回 `400 model_not_in_accessible_catalog`）及已失效的本地 MCP（`127.0.0.1:19789`）；传入 `--ignore-user-config` 后自动路由到当前账号可用的 `gpt-5.6-sol` 且零报错。
- **验证通过的标准命令模板**：
  ```bash
  codex -a never exec --ephemeral --skip-git-repo-check --ignore-user-config \
    -s read-only --output-schema <schema.json> -o <out.txt> -
  ```
- **结构化 `ping` 实测结果**：通过（`exit=0`，`-o` 文件输出 `{"ok":true,"pong":"codex_ok"}`）。

---

## 3. 即梦 CLI（`jimeng.seed_audio_15` / `dreamina-canvas`）

- **二进制路径**：`/Users/Admin/.local/bin/dreamina-canvas`
- **配套 Skill**：`/Users/Admin/.agents/skills/dreamina-canvas-cli/SKILL.md`
- **实测版本**：`1.5.1 (public, cn)`
- **登录状态**：已通过 OAuth Device Flow 授权（账号：`抗桑的寂寞`，个人空间，VIP `artisan` 生效中，可用积分 `2069`）。
- **薄适配器落盘**：`plugins/custom/jimeng_audio.py`（`JimengAudioProvider`）

### 3.1 实测音频模型目录（`dreamina-canvas model ls --type audio --format json`）

| Canonical Model ID | 展示名 | Mode | Scenario | 关键参数与参考限制 |
| :--- | :--- | :--- | :--- | :--- |
| `seed_audio_v1_5` | Seed Audio 1.5 | `tts` | `omni-dubbing` | `--prompt` (1..10000字)，`--voice-id` 可选；最多 7 个 `--ref`（image≤1 / audio≤6 / video≤1，image 与 audio/video 互斥） |
| `seed_audio_v1_5` | Seed Audio 1.5 | `tts` | `text-reading` | `--voice-id` 必填，`--prompt` (1..300字)，无参考素材 |
| `seed_music_1.0` | SeedMusic 1.0 Preview | `music` | — | `--prompt` (1..4000字)，`--duration` 必填（30..360 秒，步长 1） |
| `seed_audio_v1` | Seed Audio 1.0 | `tts` | `omni-dubbing` / `text-reading` | VIP 要求，`--prompt` ≤3000 字 |
| `minimax_speech_2.8_hd` / `2.8_turbo` / `2.6_hd` / `2.6_turbo` | MiniMax Speech | `tts` | — | `--voice-id` 必填，`--prompt` ≤10000 字 |

### 3.2 实测核心子命令契约
- **音频生成（Seed Audio 1.5 全能配音/拟音/BGM）**：
  ```bash
  dreamina-canvas --non-interactive --format json node create audio \
    --project-id <project_uuid> --mode tts --model seed_audio_v1_5 \
    --scenario omni-dubbing --prompt "<时间轴提示词>" \
    [--voice-id <voiceId>] [--ref node:<nodeId>] [--dry-run | --run]
  ```
- **纯音乐生成**：
  ```bash
  dreamina-canvas --non-interactive --format json node create audio \
    --project-id <project_uuid> --mode music --model seed_music_1.0 \
    --duration 30 --prompt "<配乐描述>" [--dry-run | --run]
  ```
- **视频多语种翻译（≤6 分钟）**：
  ```bash
  # 只读资格检查（不扣费）
  dreamina-canvas --non-interactive --format json node translate video inspect --node-id <nodeId>
  # 提交翻译
  dreamina-canvas --non-interactive --format json node translate video \
    --node-id <nodeId> --target-language zh [--dry-run | --wait]
  ```
- **异步状态查询与等待**：
  - `dreamina-canvas operation status <submitId> [--project-id <uuid>] --format json`
  - `dreamina-canvas operation wait <submitId> --project-id <uuid> --format json`
- **声明退出码**：`0` 成功、`1` 未知/服务失败、`2` 参数错误、`10` 需积分确认（HITL）、`11` 需登录授权、`13` 策略拒绝、`20` 操作未完成。
- **能力边界说明**：`dreamina-canvas 1.5.1` 顶层及 `node` 子命令均**无独立音轨分离（`separate` / `stem`）命令**；`JimengAudioProvider` 对 `audio.separate` 显式抛出 `NonRetryableTransportError`，供 Phase 4B 接入本地分离器插件（如 Demucs / FFmpeg 方案）承接。

---

## 4. LibTV Remote MCP（`libtv.seedream` / `libtv.seedance25` / `libtv.magi2`）

- **服务端点**：`https://mcp.liblib.tv/mcp`（Streamable HTTP + OAuth 2.1 PKCE + RFC 7591 Dynamic Client Registration）
- **OAuth 发现端点实测**：
  - `/.well-known/oauth-protected-resource`：resource `https://mcp.liblib.tv/mcp`，scopes `libtv:account:read`, `libtv:project:read`, `libtv:project:write`, `libtv:media:write`, `libtv:task:write`, `libtv:export:write`
  - `/.well-known/oauth-authorization-server`：支持 `authorization_endpoint` / `token_endpoint` / `registration_endpoint` (`S256` PKCE)
- **两层接入状态说明**：
  1. **Antigravity 会话内 MCP**：已完成 OAuth 2.1 授权，`LibTV.doctor` 返回 `status: "ready"`（账号 `177****2295`，豪华版 VIP 连续包月，已发现 70+ MCP 工具）。
  2. **自研平台独立进程（`transports/mcp_client.py`）**：因严禁提取 Antigravity 内部 OAuth 缓存，无 `LIBTV_MCP_TOKEN` 环境变量直连返回 `401 Unauthorized`（`McpClientProvider` 探测符合预期）。若需在平台后台 Worker 中独立直连，需在 `.env` 配置 `LIBTV_MCP_TOKEN=<OAuth Bearer Token>`（或先为本机 CLI `~/.libtv/libtv` 执行一次 `~/.libtv/libtv login`；当前 CLI 返回 `401 未登录`）。
- **薄适配器落盘**：`plugins/custom/libtv_adapter.py`（`LibTvMcpAdapter`，注册 `libtv.seedream`、`libtv.seedance25`、`libtv.magi2`）

### 4.1 真实 MCP 核心工具名与参数契约（Live Schema）

| 工具名 | 作用 | 必填入参 | 关键可选入参 |
| :--- | :--- | :--- | :--- |
| `doctor` | 只读检查身份、连接态与准入 | 无 | 无 |
| `search_models` | 按模态/关键词搜索实时可用模型 | `action` (`"search"` \| `"recommend-video"`) | `nodeType`, `query`, `aspectRatio`, `durationSeconds`, `needs` |
| `get_model` | 读取模型完整 `inputContract` | `model`（展示名或 `modelKey`） | 无 |
| `create_node` | 创建并可选运行节点（推荐用于 Seedream 生图） | `name`, `nodeType`, `idempotencyKey` | `projectId`, `model`, `prompt`, `params`, `left`, `right`, `intent`, `run` (`false` 仅预检，`true` 提交) |
| `generate_video` | 创建并可选运行视频节点（推荐用于 Seedance 2.5 / MAGI-2） | `name`, `prompt`, `model`, `run`, `idempotencyKey` | `projectId`, `intent` (`generate`\|`reference`\|`edit`\|`extend`\|`interpolate`), `params`, `startFrameNode`, `endFrameNode`, `referenceImageNodes`, `referenceAudioNodes`, `referenceVideoNodes` |
| `generation_submit` | 幂等直投异步任务（立即返回 `task_id`） | `project_id`, `idempotency_key`, `kind` (`image`\|`audio`\|`video`), `request` (`{model, prompt, params}`) | `request.task_title` |
| `task_status` | 权威查询异步任务终态（供 `poll_status` 调用） | `task_id` | `project_id` |
| `upload_media` | 上传本地参考图/音频/视频到画布 | 参见 MCP schema | — |

### 4.2 实测实时模型 `inputContract`（`LibTV.get_model`）

1. **Seedream 5.5（生图主力）**
   - `modelKey` / `modelId`：`doubao-seedream-5-5`（备选：`doubao-seedream-5-0-pro`、`jimeng-4.6`、`seedream-4`）
   - `parameterSchemas.generate`：
     - `quality`: `"1.5K" | "2K" | "3K"`（默认 `"2K"`）
     - `ratio`: `"1:1" | "9:16" | "16:9" | "3:4" | "4:3" | "3:2" | "2:3" | "21:9"`（默认 `"16:9"`）
     - `background`: `"auto" | "opaque" | "transparent"`（默认 `"auto"`）
     - `count`: `1 | 2 | 4`（默认强制 `1`）
2. **Seedance 2.5（高潮动态视频主力）**
   - `modelKey` / `modelId`：`star-video2.5`（轻量版 `star-video2.5-flash`，480P 样片版 `star-video2.5-draft`）
   - 支持模式：`generate`、`interpolate`、`reference`（全能参考）、`edit`
   - `parameterSchemas.generate / reference`：
     - `ratio`: `"adaptive" | "16:9" | "9:16" | "4:3" | "1:1" | "3:4" | "21:9"`（默认 `"adaptive"`）
     - `resolution`: `"480p" | "720p" | "1080p" | "4k"`（默认 `"720p"`）
     - `duration`: `4..30` 秒（默认 `5`）
     - `enableSound`: `"on" | "off"`（默认 `"on"`）
     - `count`: `1 | 2 | 4`（默认 `1`）
3. **MAGI-2（多角色分镜视频备选）**
   - `modelKey` / `modelId`：`magi-2`
   - 支持模式：`generate`、`reference`
   - `parameterSchemas.generate / reference`：
     - `ratio`: `"16:9" | "4:3" | "1:1" | "3:4" | "9:16" | "21:9"`（默认 `"16:9"`）
     - `resolution`: `"1080p"`（默认 `"1080p"`）
     - `duration`: `4..30` 秒（默认 `5`）
     - `count`: `1 | 2 | 4`（默认 `1`）

---

## 5. OpenAI-Compatible 大模型（`kimi.k2` / `glm.4` / `grok.3`）

- 本机环境变量检查结果：`KIMI_API_KEY`、`GLM_API_KEY`、`GROK_API_KEY` 均为 `UNSET`。
- 已在 `plugins/registry.yaml` 中保留全部路由与价格配置，但显式设置 `enabled: false`，避免在未配置密钥时触发无效外呼或污染熔断器；填入 `.env` 并将对应插件 `enabled` 改为 `true` 后调用 `POST /api/v1/plugins/reload` 即可热生效。
- `grok.3` 是这条云端 API 预留（`https://api.x.ai/v1` + `GROK_API_KEY`）。本地官方 CLI 是另一条已启用的 `grok.build`（`preset: grok_print`），两者不要混用。
