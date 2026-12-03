---
name: drama_style
description: 有声小说转视频广播剧的剧本拆镜、先声后画、全局资产复用与 Hero Shot 配额控本规范（流水线 A）
tags: [drama, storyboard, audio-first, ken-burns, hero-shot]
---

# 有声小说转视频广播剧制作规范（流水线 A）

## 1. 核心控成本与先声后画原则
- **85%～90% 画面走静帧 + 本地代码 Ken Burns 动效**，仅前 3 秒钩子与核心高潮冲突使用动态视频生成（`hero_shot: true`）。
- **配额硬红线**：默认每集 `hero_shot: true` 严禁超过 **3 个**，且提交高成本动态视频前**必须经过人工审批断点**。
- **严格先声后画**：先按 2–4 分钟场次生成人声与音效，用 `ffprobe` 测出精确毫秒时长后再反算并锁定每个分镜起止时间，杜绝音画错位。

## 2. 全局资产复用规范
- 所有角色定妆照（`assets.characters`）、核心场景底图（`assets.scenes`）、关键道具（`assets.props`）优先查结构化资产库 `structured_facts`，命中且本地文件存在则零费用复用，保证跨集脸部与场景一致。

## 3. 混音与交付标准
- 侧链闪避混音（人声出现时 BGM 自动压低约 `-12dB`）+ `-14 LUFS` 响度标准化。
- 交付前必须通过确定性 `gate_check`（音画误差 `<= 0.5s`、无 `>3.0s` 异常静音、`-16 ~ -12 LUFS`、`True Peak <= -1.0 dBTP`）。
