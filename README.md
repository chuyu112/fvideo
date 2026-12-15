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

文案模型可以在 Codex、AG 反重力、Grok Build 之间热切换。左侧文案仍由 `ContextCompiler` 编译，不绑在某一家模型上。

拾花集批次按选题、口播文案、视频提示词的顺序生成。每条选题一完成就出现在量产队列，后续文案和提示词会更新到同一条任务。

右侧导演台是独立的 Pi 对话进程（`director/`，`@earendil-works/pi-coding-agent` 1.8.0），不跟 Studio 后台同生共死。平时它只聊天，不读左侧文件。只有模型判断这是一项任务时，才通过 `127.0.0.1:18765` 联系左侧一次：查询、改设置，或派一批拾花集成片。单次图片、视频、音频是导演台自己的工具。花钱的操作先在右侧出确认卡。说明见 `docs/导演台_Pi独立进程.md`。

## 快速启动

1. 新机器先跑 `bash scripts/setup_new_mac.sh`。安装 Node.js 22 或更新版本后，双击根目录的 `FVideo.app`，或在终端执行 `open FVideo.app`。App 会拉起 Studio 后台，也会拉起右侧导演台。导演台也可以单独执行 `bash scripts/start_director.sh`。
2. 顶部如果出现「登录视觉引擎」「登录即梦」「登录 Flova」或「登录 Grok」，点一下，在浏览器里完成官方授权。Grok 也可以在终端执行 `grok login`；没有浏览器就用 `grok login --device-auth`。
3. 左侧锁定 **主人公·花花**、**门头**、**大厅** 和 **参考音频**。
4. 勾选地区，选画幅和时长，选文案导演模型，点 **「一键出文案」** 或 **「一键出文案生视频」**。

## 跨电脑使用制作台历史

安装含历史同步功能的版本后，执行 `git pull --ff-only`，再打开 FVideo 或刷新制作台。首次使用新版界面按下方说明构建应用。后台会读取[已推送的历史](archive/fvideo_history/README.md)，补齐缺少的批次。本机任务、登录信息和原片保持不变。重复拉取不会重复添加相同任务。

- 在历史卡片查看或复制文案、提示词，点「下载字幕」保存 ASS 或 SRT。无本地视频也能使用。
- 点「重新生成」复制到本机，核对穿搭、参考图、时长与本机报价后，再手动点「生成视频」。旧稿可能包含以前的短开头或站位要求，未修改时可以原样复用，改稿后按现行规则复核。
- 原片保留在生成它的电脑上。只有点「另存 1080P」才转码，导出无字幕底片，独立保留字幕。已经另存的文件再次点击可直接在 Finder 中定位。

在产生新任务的电脑上，推送前运行 `.venv-platform/bin/python scripts/export_studio_history.py` 预览增量。加 `--write` 会更新本机任务清单、素材映射和字幕。检查缺失素材列表，将要共享的参考素材放在仓库素材库并纳入 Git 跟踪后重新导出。将 `archive/fvideo_history` 的变更和所需素材一起提交、推送，其他电脑下次拉取就能看到。未提交的本机内容不会自行上传，禁止提交账号密钥和本地数据库。

## 在另一台 Mac 上使用素材

在另一台 Mac 上检出包含本次改动的分支，货品图、配套分镜、门头和展厅会随 Git 一起下载。首次安装运行 `bash scripts/setup_new_mac.sh`。已有环境更新代码后，退出旧版 App，运行 `bash scripts/build_macos_app.sh`，再打开仓库根目录的 FVideo.app。

运行 `.venv-platform/bin/python scripts/verify_reference_assets.py` 可核对 200 张货品图、每张图的分镜和 13 个地区的当前场景。程序按文案从图库选 2～3 张图用于制片。货品图与两份索引存放在 `assets_library/product_showcase_reference_200/`。

在「参考资产与花花衣柜」中点「货品图库」右侧的「查看图库」，即可查看 200 张制片用图。输入款式、颜色或编号（如 `ps_001`）搜索。点缩略图打开大图，用左右方向键切换，按 Esc 返回图库。浏览不会修改制片选图。

在「地区配图」里点门头或展厅下的「更换」，可导入多张备选，或从共用图库选择。点「设为当前」后，新任务会使用选中的图。同一地区的门头和展厅可以分开恢复默认。后续新导入的图片和选择保存在当前机器，跨机器共享时需要一起提交图片和 `assets_library/region_packs.json`。

[展厅文案与视频提示词模块](showroom_copy/README.md)可独立运行。它基于[锦蝉营销案例](docs/锦蝉母题/INDEX.md)整理文案和镜头两套骨架。App 的原有文案按钮仍使用原工作流。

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

# 导演台（右侧对话框）。需要 Node.js 22+。脚本会在缺依赖时安装，并保证只有一个进程。
bash scripts/start_director.sh
bash scripts/cleanup_director.sh
```
