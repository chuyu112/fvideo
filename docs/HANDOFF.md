# FVideo & 自研多模态 Agent 微内核平台 — 换机交接文档

> 生成时间：2026-12-02  
> 原机路径：`/Users/liukangkang/Documents/fvideo`（macOS Apple Silicon arm64，非 Git 仓库）  
> 文档用途：用于无损迁移至新 Mac，并让新 Mac 上的 Agent 直接从 **Phase 4** 无缝续接，无需重读历史对话。

---

## 1. 仓库全景与当前完成进度

本目录目前包含**两条清晰分离的开发线**与一份规范文件，互不干扰：

### 主线 A：自研多模态 Agent 微内核平台（权威蓝图：`agent.md`）
**当前进度：Phase 1 + Phase 2 + Phase 3 全部完成并验收全绿，停在 Phase 4 入口。**

| 阶段 | 核心目录 / 文件 | 验收状态 |
| :--- | :--- | :--- |
| **Phase 1：冻结微内核** | `pyproject.toml`、`kernel/`（`models.py` / `store.py` / `context.py` / `memory.py` / `skills.py` / `router.py` / `guard.py` / `graph.py` / `reviewer.py` / `heartbeat.py`） | ✅ `tests/test_phase1_kernel.py` **6/6 PASSED**（含 100 并发 `POLLING` 压测 + 微内核零厂商硬编码静态检查） |
| **Phase 2：4 套传输底座 + 控制面** | `transports/`（`base.py` / `openai_compat.py` / `mcp_client.py` / `cli_runner.py` / `media_pool.py` / `custom_loader.py` / `registry_loader.py`）、`plugins/registry.yaml`、`server/`（`app.py` / `worker.py` / `edge_agent.py`）、`Dockerfile`、`docker-compose.yml` | ✅ `tests/test_phase2_transports_server.py` **5/5 PASSED**（含本地 Stdio/Streamable HTTP Mock MCP、CLI 防僵尸进程组清理、真实 `ffmpeg` 合成视频 `ebur128`/`silencedetect`/`gate_check`、FastAPI REST+SSE+明文密钥拦截） |
| **Phase 3：双层 Eval + 心跳与异步记忆** | `evals/`（`models.py` / `evaluators.py` / `runner.py` / `cases/standard_suite.yaml`）、`kernel/heartbeat.py`（零 Token 看门狗增强）、`kernel/memory.py`（`AsyncMemoryDistiller`）、`server/app.py`（lifespan 挂载与优雅关闭） | ✅ `tests/test_phase3_evals_heartbeat.py` **5/5 PASSED**；`evals/runner.py --trials 3` **30/30 通过（`RELEASE GATE: PASSED`）** |
| **Phase 4：真实插件挂载与业务流水线** | `workflows/`（当前空目录，待落地 `bgm_graph.py` / `dub_graph.py` / `drama_graph.py`）、`skills/`（待放入业务 `SKILL.md`） | ⏳ **下一步待启动** |

- **全量回归门禁实测**：`16 passed in 9.28s`，`ruff check` 零报错。
- **开发铁律（新机继续严格遵守）**：
  1. `kernel/` 严禁出现任何具体厂商或多媒体平台硬编码（`test_kernel_freeze_rule_no_vendor_hardcoding` 自动守门）。
  2. 保持 `tests/test_phase1_kernel.py`、`tests/test_phase2_transports_server.py`、`tests/test_phase3_evals_heartbeat.py` 回归全绿。
  3. `plugins/registry.yaml` 严禁写入明文 API Key / Token，一律通过 `*_env` 读取环境变量。
  4. 合规红线：CLI 传输层仅调用官方原版二进制，严禁提取 OAuth 凭证或搭建反代。

### 支线 B：FVideo Studio 原生 Mac App（文档：`README.md`）
**当前进度：已开发、单测通过并成功编译打包出原生 `FVideo.app`。**
- 架构：**Pi Agent**（`pi_agent/pi_director_harness.mjs`，负责对话与多轮上下文）× **Google ADK**（`backend/adk_production_workflow.py` + `backend/fvideo_engine.py`，负责四参考锁定与多地区批量生产）× **原生 SwiftUI**（`macos/Sources/FVideoApp/`，由 `scripts/build_macos_app.sh` 打包）。
- 测试：`tests/test_fvideo_harness.py`（5/5 通过）。
- 已知单处路径兜底：`macos/Sources/FVideoApp/EngineBridge.swift:87` 有 fallback 路径 `/Users/liukangkang/Documents/fvideo`；只要 `FVideo.app` 放在项目根目录运行会自动定位，不受新 Mac 用户名影响（如将 `.app` 移到 `/Applications` 运行，设置环境变量 `FVIDEO_ROOT` 或改该行即可）。

### 规范与辅助文档
- `agents.md` 与 `gemini.md`：`gemini.md -> agents.md` 为相对软链接（单份维护）。
- `docs/cli_commands.md`：记录实测 CLI 命令格式（内含旧机二进制路径参考，新机装好后可按需微调）。

---

## 2. 换机打包与迁移（旧 Mac 操作）

> **注意**：当前目录未初始化 Git，且包含约 **580 MB** 可在新机一键重建的本地依赖/编译缓存（`.venv` 72M、`.venv-platform` 119M、`pi_agent/node_modules` 106M、`macos/.build` 280M、`FVideo.app`），**不要直接整目录拷贝**。

### 2.1 在旧 Mac 执行轻量打包（产物约几百 KB）
在旧 Mac 终端运行（保留 `gemini.md -> agents.md` 软链，排除所有大体积缓存与虚拟环境）：

```bash
cd /Users/liukangkang/Documents
tar -czvf ~/Desktop/fvideo-handoff-20261202.tar.gz \
  --exclude='fvideo/.venv' \
  --exclude='fvideo/.venv-platform' \
  --exclude='fvideo/pi_agent/node_modules' \
  --exclude='fvideo/macos/.build' \
  --exclude='fvideo/FVideo.app' \
  --exclude='fvideo/.pytest_cache' \
  --exclude='fvideo/.ruff_cache' \
  --exclude='fvideo/agent_platform.egg-info' \
  --exclude='fvideo/**/__pycache__' \
  --exclude='fvideo/workspace/fvideo_app/pi_session.json' \
  --exclude='fvideo/data/*.db*' \
  fvideo
```

### 2.2 严禁拷贝的文件（新机重新登录/配置）
- ❌ `~/.libtv/credentials.json`（旧机已 401 过期，新机重新登录）
- ❌ 即梦 CLI 本地登录凭据（旧机未完成登录，新机重新扫码授权）
- ❌ `agy` / `codex` 本地 OAuth 凭据（新机走官方交互登录）
- ❌ 任何 `.env` 中的明文 API Key（新机写入新 Shell 环境变量）

---

## 3. 新 Mac 一键环境恢复清单

假设新 Mac 解压到 `~/Documents/fvideo`（也可放任意路径）：

### Step 1：解压并核对软链
```bash
mkdir -p ~/Documents && cd ~/Documents
tar -xzvf /path/to/fvideo-handoff-20261202.tar.gz
cd ~/Documents/fvideo
ls -la agents.md gemini.md   # 应看到 gemini.md -> agents.md
```

### Step 2：安装系统基础工具
确保以下工具在 `PATH` 中可用：
- `uv`（管理 Python 3.12 / 3.10 虚拟环境）
- `ffmpeg` & `ffprobe`（须包含 `ebur128`、`loudnorm`、`silencedetect`、`sidechaincompress`、`zoompan`、`subtitles` 滤镜）
- `node` / `npm`（仅支线 B `pi_agent` 需要）
- `xcode-select --install`（仅重新编译 `FVideo.app` 需要）
- `agy`（官方安装并在终端登录一次）
- `codex`（可选，Phase 4 若启用 `codex.local` 路由时安装）

```bash
# macOS (Homebrew 示例)
brew install uv ffmpeg node
```

### Step 3：恢复主线 A（Agent 微内核平台，Python 3.12）并验证全绿
```bash
cd ~/Documents/fvideo
uv venv .venv-platform --python 3.12
uv pip install --python .venv-platform/bin/python -e ".[dev,mcp,postgres]"

# 1. 代码规范检查（预期：All checks passed!）
.venv-platform/bin/ruff check kernel transports server evals \
  tests/mock_providers.py tests/test_phase1_kernel.py \
  tests/test_phase2_transports_server.py tests/test_phase3_evals_heartbeat.py

# 2. 全量 Phase 1 + 2 + 3 回归测试（预期：16 passed）
.venv-platform/bin/pytest \
  tests/test_phase1_kernel.py \
  tests/test_phase2_transports_server.py \
  tests/test_phase3_evals_heartbeat.py -vv

# 3. 离线双层 Eval 门禁实跑（预期：30/30，RELEASE GATE: PASSED）
.venv-platform/bin/python evals/runner.py --trials 3 --format table
```

### Step 4：（可选）恢复支线 B（FVideo Studio Mac App）
```bash
cd ~/Documents/fvideo
uv venv .venv --python 3.10
uv pip install --python .venv/bin/python google-adk
(cd pi_agent && npm ci)
.venv/bin/python -m unittest discover -s tests -p "test_fvideo_harness.py" -v
bash scripts/build_macos_app.sh
open FVideo.app
```

### Step 5：安装并授权外部真实工具（进入 Phase 4 前必做）
1. **即梦 CLI（`dreamina-canvas`，负责 Seed Audio 1.5 配音/翻配/音效）**：
   ```bash
   curl -fsSL https://jimeng.jianying.com/canvas-cli/install.sh | bash
   dreamina-canvas auth login
   dreamina-canvas auth account --format json
   dreamina-canvas model ls --type audio --format json
   ```
   *(装完后配套 Skill 位于 `~/.agents/skills/dreamina-canvas-cli/SKILL.md`)*
2. **LibTV（生图 Seedream / 生视频 Seedance 2.5 & Wan 3.0）**：
   - **若用 LibTV CLI**：安装 `~/.libtv/libtv` 后执行 `~/.libtv/libtv login` 并用 `~/.libtv/libtv account info` 校验登录态。
   - **若用 LibTV Remote MCP**：在 `~/.gemini/config/mcp_config.json` 的 `mcpServers` 中加入：
     ```json
     "LibTV": {
       "url": "https://mcp.liblib.tv/mcp"
     }
     ```
     保存重载后完成 LibTV 账户授权。
3. **配置 OpenAI 兼容模型与控制面环境变量（按需写入 `~/.zshrc`）**：
   ```bash
   export KIMI_API_KEY="..."
   export GLM_API_KEY="..."
   export GROK_API_KEY="..."
   export LIBTV_MCP_TOKEN="..."      # 如使用带 Bearer 鉴权的 MCP
   export EDGE_AUTH_TOKEN="..."      # 如使用远程 Edge Worker
   export ALERT_WEBHOOK_URL="..."    # 可选：Watchdog 告警 Webhook
   ```

---

## 4. 新 Mac 续接 Phase 4：直接复制给新机 Agent 的开工 Prompt

在新 Mac 打开本目录并确认 Step 3 测试全绿、Step 5 外部工具授权完成后，直接将下方提示词发给新机 Agent 即可无缝续跑：

```text
请先阅读根目录的 HANDOFF.md、agent.md 和 docs/cli_commands.md。
本项目已完成自研多模态 Agent 微内核平台的 Phase 1（微内核）、Phase 2（4套传输底座+FastAPI控制面）、Phase 3（双层Eval引擎+双层心跳+异步记忆），16 项 pytest 与 ruff check 全绿。

请先在当前新 Mac 上执行一次环境自检（不要调用任何扣费接口）：
1. 运行 .venv-platform/bin/pytest tests/test_phase1_kernel.py tests/test_phase2_transports_server.py tests/test_phase3_evals_heartbeat.py -vv 和 ruff check 确认底座回归全绿；
2. 检查本机 agy、dreamina-canvas（auth account & model ls --type audio）、libtv（account info 或 LibTV Remote MCP）以及已配置的环境变量（仅检查是否已设置，不打印密钥值），更新 docs/cli_commands.md；
3. 汇报体检结果后，严格遵守 kernel/ 冻结铁律，按 agent.md Phase 4 计划逐个挂载真实插件并落地第一条真实视频流水线（建议从最短链路 workflows/bgm_graph.py 开始）。
```

---

## 5. 建议顺手做的事（新 Mac 上）
迁到新 Mac 解压验证通过后，强烈建议在项目根目录执行一次 `git init`，把 `.venv*`、`node_modules`、`macos/.build`、`FVideo.app`、`data/`、`workspace/` 写进 `.gitignore` 并提交一个 `phase3-baseline` 基线提交，方便 Phase 4 迭代回滚。
