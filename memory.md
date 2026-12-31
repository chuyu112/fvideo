# FVideo 项目记忆

## 2026-12-27 视频任务刷新

在「视频任务」旁点击「刷新任务」或按 ⌘R 拉取最新列表。切回空闲窗口时刷新，来自 kkcircle 的任务通过 Studio 事件补入当前窗口。刷新仅读取列表，保留所选任务和本地草稿。不要通过新开窗口、重提生成或重发来检查进度。

## 2026-12-07 拾花集台湾口播

- 开头称「台灣的姊姊」。涨价题举「便當又漲了」这样的日常例子，直接讲同预算能买到更透的翡翠。
- 口播先讲货品卖点，去掉「妳在網路上挑好」「線上下單」之类的购买指令。收口用「留言『畫冊』，我私訊傳給妳」。

## 2026-12-05 仓库基线

- `agents.md` 保存执行规范，`agent.md` 保存微内核架构蓝图。当前实现以源码为准。
- macOS 工作台使用 SwiftUI，通过 `macos/Sources/FVideoApp/EngineBridge.swift` 连接本地 FastAPI 控制面。当前工作台入口是 `server/studio_api.py`，由 `kernel/` 调度。旧 README 和 `docs/HANDOFF.md` 中的 Pi Agent、Google ADK 与 Phase 4 待启动记录属于历史架构。
- `workflows/__init__.py` 注册拾花集量产（`shihuaji`）、重配 BGM/音效（`bgm`）、中文翻配（`dub`）和视频广播剧（`drama`）。外部工具适配在 `plugins/custom/`，FFmpeg 媒体处理和交付检查在 `transports/media_pool.py`。
- 共享参考和衣橱在 `assets_library/`，本地成片在 `workspace/fvideo_app/outputs/`，运行时记忆在 `data/memory/`。
- 本机已有 `FVideo.app`、`.venv-platform/bin/python`（Python 3.12）、`ffmpeg`、`ffprobe`、Codex、`agy`、即梦、LibTV 和 Flova CLI。2026-12-05 的目录检查未验证账号授权或真实生成。

## 2026-12-27 视频任务播放和状态

视频任务按钮统一显示「播放」。任务左上角显示状态，正常成片为「已完成」，字幕版异常或应有的字幕成片缺失、为空时显示「字幕版未完整」。底片异常单独标示。Swift 33 项测试通过，已签名构建并重新打开，核对了正常卡片的按钮和状态。

## 2026-12-29 Fcircle 任务编号同步

视频任务列表和详情按 Fcircle 原任务、批次、日期、地区与成片 SHA-256 匹配私有转存回执。已核验时显示相册通道和机身号，其余保留来源编号，未改动生成记录、文件名和发布结果。刷新已有窗口核对即可。
