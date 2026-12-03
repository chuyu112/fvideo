# FVideo Studio (macOS)

面向出海多地区短视频批量生产的原生 macOS 应用（SwiftUI），采用 **双 Agent Harness 分层架构**：

- **Pi Agent (`@earendil-works/pi-agent-core`)**：负责右侧对话框、多轮上下文记忆、卖点策划、口播润色，以及通过类型化 Pi Tools 同步工作台配置或下发量产指令。
- **Google ADK (`google-adk 2.11.0`)**：负责确定性批量生产工作流（`SequentialAgent → ParallelAgent → LoopAgent → BatchProduction`）：
  1. `ReferenceLockAgent`：校验并锁定 4 份参考素材（**主人公花花、门头、大厅、参考音频**），自动用 `ffprobe`/`ffmpeg` 校验音频并无损裁切超长音频至 LibTV 2–30 秒规范。
  2. `RegionDirectorParallelAgent`：按所选地区（台湾、新加坡、香港、加拿大、澳大利亚、美国、马来西亚、英国及自定义地区）并行生成本地化口播文案与全能参考提示词。
  3. `CopyQualityGateAgent`（内置在 ADK `LoopAgent` 中，最多 2 轮）：确定性校验语速字数密度与 `图片1/图片2/图片3/音频1` 四参考绑定，不通过自动打回修正。
  4. `LibtvBatchProductionAgent`：先查本地 SHA-256 防重缓存（命中直接复用不扣费），未命中则单批次共享 LibTV 项目、4 份参考仅上传一次，并发调用 LibTV `mixed2video`（Seedance 2.5 / Seedance 2.5 Flash / Wan 3.0）生视频并带防重复扣费恢复机制，最后自动执行 FFmpeg 交付体检。

## 快速启动

1. **直接打开 Mac 应用**：
   双击根目录下的 `FVideo.app`（或在终端执行 `open FVideo.app`）。
2. **如顶部显示橙色「登录 LibTV」按钮**：
   点击该按钮在浏览器中完成一次 LibTV 授权登录即可。
3. **锁定 4 份参考素材**：
   在左侧拖拽或点击上传 **主人公·花花**、**门头**、**大厅** 与 **参考音频**（自动持久锁定）。
4. **一键批量出片**：
   勾选目标地区（可多选或自定义）、选择 `9:16` / `16:9` 与 `5s / 10s / 15s`，点击 **「一键批量导演 & 生视频」**，或在右侧 **Pi Agent 对话框** 聊完卖点后直接让它唤起 Google ADK 批量生产。

## 开发与测试命令

```bash
# 重新编译并打包 FVideo.app
bash scripts/build_macos_app.sh

# 运行 Google ADK + Pi Agent + Cache + LibTV + FFmpeg 端到端单测
.venv/bin/python -m unittest discover -s tests -v
```
