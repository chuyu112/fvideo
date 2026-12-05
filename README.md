# FVideo Studio (macOS)

面向出海多地区短视频批量生产的原生 macOS 应用（SwiftUI）。桌面端是工作台，生产跑在本机 FastAPI Studio 控制面上，由自研微内核调度。

## 架构

- **SwiftUI 工作台**（`macos/Sources/FVideoApp/`）：锁定参考素材、选地区和模型、看批次进度。`EngineBridge` 访问本机 `http://127.0.0.1:18765`。打开 App 时如果后台版本对不上，会自动拉起 `scripts/start_microkernel_daemon.py`。
- **Studio 控制面**（`server/app.py`、`server/studio_api.py`）：健康检查、登录、批次、文案对话和 SSE。接口版本写在 `STUDIO_API_BUILD`，和 App 里的 `requiredBackendBuild` 对齐。
- **微内核**（`kernel/`）：路由、护栏、图调度、`ContextCompiler` 和有界记忆。这个目录不写厂商名。
- **工作流**（`workflows/`）：`shihuaji` 走拾花集 2.1（锁参考、按地区写口播、确定性质检、再生视频）。另外还有 `bgm`、`dub`、`drama`。
- **模型路由**（`plugins/registry.yaml`）：
  - `llm.structured` 和 `llm.chat` 的第一位始终是 `codex.local`（本机官方 `codex`）。
  - 后面是 `agy.*`（本机官方 `agy`），再是 `grok.build`（本机官方 `grok`）。左上角可以显式选中 Grok，对应 `preferred_provider="grok.build"`。
  - `grok.3` 是另一条还关着的云端接口（`https://api.x.ai/v1`，`GROK_API_KEY`）。它不是本地 CLI。`kimi.k2`、`glm.4` 也是没配密钥就关闭的云端预留。
- **媒体插件**（`plugins/custom/`）：LibTV 生图/生视频、即梦 Seed Audio、Flova CLI，再加上本地 FFmpeg 池。

文案模型可以在 Codex、AG 反重力、Grok Build 之间热切换。对话上下文由 `ContextCompiler` 编译，不绑在某一家模型上。

Pi Agent 和 Google ADK 现在都没有接进这条链路。以后如果要做长会话的工具审批，再单独评估 Grok 的 `grok agent stdio`。当前文案、拉片和质检用一次性 `grok -p` 就够。

## 快速启动

1. 新机器先跑 `bash scripts/setup_new_mac.sh`。之后双击根目录的 `FVideo.app`，或在终端执行 `open FVideo.app`。
2. 顶部如果出现「登录视觉引擎」「登录即梦」「登录 Flova」或「登录 Grok」，点一下，在浏览器里完成官方授权。Grok 也可以在终端执行 `grok login`；没有浏览器就用 `grok login --device-auth`。
3. 左侧锁定 **主人公·花花**、**门头**、**大厅** 和 **参考音频**。
4. 勾选地区，选画幅和时长，选文案导演模型，点 **「一键出文案」** 或 **「一键出文案生视频」**。

## 开发与测试

```bash
# 重新编译并打包 FVideo.app（需要 macOS）
bash scripts/build_macos_app.sh

# Python 环境（脚本会建 .venv-platform）
.venv-platform/bin/python -m pip install -e ".[dev,mcp]"

# 规范检查
.venv-platform/bin/ruff check transports plugins/custom workflows server tests/test_phase4a_plugin_wiring.py tests/test_phase4f_grok_build.py

# 微内核、插件接线、Studio、即梦、Flova、Grok
.venv-platform/bin/pytest \
  tests/test_phase1_kernel.py \
  tests/test_phase4a_plugin_wiring.py \
  tests/test_phase4c_studio_microkernel.py \
  tests/test_phase4d_jimeng_seed_audio.py \
  tests/test_phase4e_flova_cli.py \
  tests/test_phase4f_grok_build.py \
  -k "not test_unified_microkernel_studio_api_end_to_end" -vv

# 接口版本变了之后，换掉正在跑的本机守护进程
.venv-platform/bin/python scripts/start_microkernel_daemon.py --replace-existing
```
