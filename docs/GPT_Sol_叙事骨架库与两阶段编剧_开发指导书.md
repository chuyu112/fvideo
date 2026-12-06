# 15 套「前客后代」叙事骨架库（衣柜式调度）× 思维驱动两阶段编剧 · GPT Sol 开发指导书（v2.0）

> **文档定位**：本指导书面向 **GPT Sol（Codex）** 实施开发。核心目标是将拾花集文案引擎从“固定模板填空”彻底升级为**「思维驱动的 15 套前客后代叙事骨架库 + 衣柜式随机/顺序调度 + 历史防重记忆 + 两阶段编剧/分镜解耦引擎」**。
>
> **必读配套文件**：
> - 权威骨架数据源：[assets_library/skeletons.json](file:///Users/liukangkang/Documents/fvideo/assets_library/skeletons.json)（已落盘 `v2.0`，含 5 大家族 × 15 套骨架 `S01–S15`、7 种转身手法、思维协议与变化轴）
> - 战略设计总览：[docs/拾花集_15套前客后代叙事骨架与思维引擎设计.md](file:///Users/liukangkang/Documents/fvideo/docs/拾花集_15套前客后代叙事骨架与思维引擎设计.md)
>
> **严守红线（`GEMINI.md`）**：
> 1. **微内核冻结**：`kernel/` 目录严禁写入任何业务/骨架/厂商硬编码，所有改动限制在 `assets_library/`、`workflows/`、`server/`、`director/`、`macos/`、`skills/`、`tests/`。
> 2. **零回归**：原有 `direct_load_taiwan_template`（24 条母版直出）、`wardrobe` 花花衣柜、独立 Pi 导演台、单/多选生视频与后期精修必须 100% 保持兼容。
> 3. **macOS 编译约束**：视图状态统一放在 `AppViewModel`（`@Published`），不破坏 Command Line Tools（`MacOSX26.5.sdk` 自动回退），编译走 `bash scripts/build_macos_app.sh`。

---

## 1. 核心架构哲学（必须准确实现，绝不退化成模板填空）

1. **骨架是思维逻辑，不是句子模板**：
   - `assets_library/skeletons.json`（`v2.0`）刻意不提供可照抄的例句，而是给每套骨架定义 `mechanism`（心理机制）、`guestLogic`（动机/张力/证据/情绪弧）、`pivotLogic`（转身理由与手法）、`spokespersonLogic`（主承诺/信任杠杆/CTA意图）和 `generatorQuestions`（启发式发问）。
   - **Stage 1 编剧必须“先想后写”**：先推理输出结构化 `creative_brief`（人物、场景、诱因、张力、具体证据、情绪弧、转身理由、主承诺、信任杠杆、CTA意图、本地线索），再据此写出三段式口播。
2. **「前客后代」双半场结构（`guest_then_spokesperson`）**：
   - **前半段（`guest_copy`，占口播发声时长 45%–55%，30s 视频约前 15s）**：纯客人视角，只讲自己的发现经历与亲眼证据，绝不推销、不自称花花、不出现 `留言/评论/画册/报价/我发你/我们`。
   - **转身句（`pivot_line`，8–24 字）**：用 7 种 `pivotDevices` 之一给出“因为亲历验证过，所以我替拾花集珠宝说话”的正当转身。
   - **后半段（`spokesperson_copy`，占口播发声时长 45%–55%，30s 视频约后 15s）**：转身为拾花集珠宝代言人（我 / 花花），给出 1 个主承诺 + 1–2 个信任杠杆（含缅甸源头翡翠/源头翡翠）+ 1 个明确行动指令 + 品牌 Slogan。
   - **品牌始终是拾花集珠宝**（全片至少出现 2 次，含结尾 Slogan；客人段是否提前露出由骨架 `brandRevealPolicy`: `early | pivot | either` 决定）。
3. **衣柜式调度 + 跨批新鲜度记忆**：
   - 骨架池像 **花花衣柜（`assets_library/wardrobe.json`）** 一样独立管理：支持 **随机抽签（`random`）** 与 **自定义顺序（`sequential`）**，支持启用/停用、上下调序、指定「下套用这套」、随时追加 `S16+`（零代码改动）。
   - 新增持久化历史记忆 `workspace/fvideo_app/skeleton_history.jsonl`：每次生成成功写入 `creative_brief` 摘要，下次再抽到同一骨架时注入最近历史，要求 `persona / scene / trigger` 至少两项全新，彻底消除“跑多了变重样”。

---

## 2. 后端改动清单

### 2.1 `workflows/shihuaji_assets.py`：骨架加载、多样化调度器与历史记忆

1. **加载与标准化**（镜像 `wardrobe` 模式）：
   - `load_skeleton_library(workspace_dir: Path | None = None) -> dict[str, Any]`
     - 优先读取 `workspace/fvideo_app/skeletons.json`（若存在且合法），否则读取仓库默认 `assets_library/skeletons.json`。
   - `save_skeleton_library(payload: dict[str, Any], workspace_dir: Path | None = None) -> dict[str, Any]`
     - 原子写入本地工作区与 `assets_library/skeletons.json`（校验字段完整性与 `id` 唯一性）。
   - `normalize_skeleton_mode(mode: str | None) -> str`（`random` / `sequential`，默认 `random`）。
   - `normalize_skeleton_items(raw_skeletons: list[Any] | None, *, only_enabled: bool = True) -> list[dict[str, Any]]`。

2. **多维约束抽签调度器 `select_skeletons_for_batch(...)`**：
   ```python
   def select_skeletons_for_batch(
       skeletons: list[dict[str, Any]],
       count: int,
       mode: str = "random",
       *,
       start_index: int = 0,
       region_id: str = "",
       last_used_family: str = "",
       last_used_pivot: str = "",
       rng: random.Random | None = None,
   ) -> tuple[list[dict[str, Any]], int]:
   ```
   - **`sequential` 模式**：按已启用列表顺序从 `start_index` 循环抽取 `count` 条，返回 `(picked, (start_index + count) % len(enabled))`；若遇到 `marketFit.avoid` 包含当前 `region_id` 且仍有其他可用骨架，仅在备注提示适配（尊重用户显式排定的顺序）。
   - **`random` 模式（满足 `batchDiversity` 5 条约束）**：
     1. 先过滤掉 `region_id in sk.get("marketFit", {}).get("avoid", [])`（如 `th/tw/hk` 自动跳过 `S09`），若过滤后为空则回退全部启用项；
     2. 均衡洗牌：**同批不重复骨架**（池子足够时）；
     3. **相邻两条不能来自同一家族（`family`: A/B/C/D/E）**；
     4. **允许超级代号的骨架（`allowSuperCodename == True`）单批占比 ≤ 30%**（例如 3 条最多 1 条，10 条最多 3 条）；
     5. 为每条分配一个具体的 `assigned_pivot_device`（从骨架 `pivotLogic.preferredDevices` 中挑选，且**相邻两条转身手法不重复**）；若骨架带 `params.focusCategory`（如 `S15`），轮换/随机指定具体 `focus_category`（如 `飘花手镯` / `平安扣` / `蛋面戒指` / `观音佛公雕件`）。

3. **新鲜度历史记忆 `SkeletonHistoryStore`**（读写 `workspace/fvideo_app/skeleton_history.jsonl`）：
   - `append_skeleton_history(record: dict[str, Any], workspace_dir: Path | None = None) -> None`
     - 记录：`skeleton_id`, `family`, `pivot_device`, `region`, `persona`, `scene`, `trigger`, `evidence`, `opening_first16`, `created_at`。
   - `load_recent_skeleton_history(skeleton_id: str, *, limit: int = 8, workspace_dir: Path | None = None) -> list[dict[str, Any]]`
     - 取同一骨架最近 N 条历史 `creative_brief` 摘要，传入 Stage 1 作为「已用过的切口（禁止撞车）」。

### 2.2 两阶段生成 Prompt 与结构化 Schema（`workflows/shihuaji_assets.py`）

保留旧 `build_shihuaji_director_prompt` 兼容，新增以下核心函数：

1. **Stage 1 · `build_stage1_copywriter_prompt(...)`（纯思维编剧，零视觉分镜噪声）**
   - **输入**：`profile`、`skeleton`（单条抽中骨架 + `assigned_pivot_device` + 可选 `focus_category`）、`library_meta`（`structure` / `thinkingProtocol` / `variationAxes` / `trustLevers` / `ctaIntents` / `forbiddenClauses`）、`recent_history`（同骨架最近历史切口）、`batch_used_briefs`（同批已生成条目的 `persona + scene + opening_first16`）、`duration` / `auto_duration` / `min_duration`、`brand_brief`、`revision_feedback`。
   - **严格减法**：**严禁把任何分镜视觉规则（手镯 50–62mm、平安扣 20–38mm、无凹槽、光学融合、镜头秒数表等）塞进 Stage 1**！
   - **核心指令**：
     - 完整遵循 `thinkingProtocol` 7 步：先回答本骨架 `generatorQuestions` 构造全新的 `creative_brief`，确保 `persona / scene / trigger` 与 `recent_history` 和 `batch_used_briefs` 至少两项完全不同；
     - 严格切分三段输出：`guest_copy`（纯客人发现经历，占总发声字数 `45%–55%`）、`pivot_line`（`8–24` 字，使用指定 `assigned_pivot_device` 自然转身）、`spokesperson_copy`（拾花集珠宝代言人承诺 + 信任保障 + 单一 CTA + 品牌 Slogan）；
     - 仅当 `skeleton["allowSuperCodename"] == True` 时注入本市场代号池（最多用 1 个）；为 `False` 时禁止出现 `翡翠界XXX` 代号；
     - 货源红线只陈述 1 次简洁事实：`自然说「缅甸源头翡翠」或「源头翡翠」（严禁广东源头/四会源头），不要机械复读固定句式`；
     - 品牌露出遵循 `brandRevealPolicy`（`pivot` 策略时，客人段故意不提品牌名，留到 `pivot_line` 揭晓「拾花集珠宝」）；
     - 严格遵守地区文字体系（香港地道繁体粤语、台湾繁体日常口语、新加坡/马来/北美等当地货币与口语）、无阿拉伯数字、无问号/质疑句、禁混称「玉」。
   - **Stage 1 强制 JSON Schema**：
     ```json
     {
       "creative_brief": {
         "persona": "...",
         "scene": "...",
         "trigger": "...",
         "tension": "...",
         "evidence": "...",
         "emotion_arc": "...",
         "turning_reason": "...",
         "promise": "...",
         "trust_levers": ["..."],
         "cta_intent": "brochure",
         "local_cues": ["..."]
       },
       "title": "10-18字标题",
       "hook": "前3秒抓停钩子（取自 guest_copy 开头）",
       "guest_copy": "前半段纯客人视角口播",
       "pivot_line": "8-24字身份转身句",
       "spokesperson_copy": "后半段代言人承诺+CTA+品牌Slogan",
       "copywriting": "完整拼接后的全篇口播（= guest_copy + pivot_line + spokesperson_copy）",
       "duration": 26,
       "cta_keyword": "留言口令"
     }
     ```

2. **Stage 1 确定性门禁 `validate_stage1_copy(...)`**（只守结构和红线，绝不校验固定词！）：
   - **三段完整与拼接一致**：`guest_copy`、`pivot_line`、`spokesperson_copy` 均非空，且三段拼接与 `copywriting` 一致（若模型微差，代码可自动以三段拼接归一化 `copywriting`）；
   - **前客后代占比校验**：`guest_spoken_chars / total_spoken_chars` 落在 `0.40 ~ 0.60`（宽松容忍 5% 边界，引导目标 `0.45 ~ 0.55`），`pivot_line` 纯发声字数落在 `8 ~ 26` 字；
   - **客人段纯净度硬拦截**：`guest_copy` 中严禁出现 `guestSegmentForbiddenSignals`（`花花 / 留言 / 评论 / 我发你 / 发你 / 带你挑 / 画册 / 报价 / 我们 / 咱们 / 我家`）；
   - **品牌露出校验**：
     - 全篇 `拾花集`（简/繁）出现次数 `>= 2`（含结尾 Slogan）；
     - 若 `brandRevealPolicy == "pivot"`，则 `guest_copy` 中不应提前出现 `拾花集`，而在 `pivot_line` 或 `spokesperson_copy` 中揭晓；
   - **红线黑名单**：严禁 `forbiddenClauses`（`广东源头 / 廣東源頭 / 四会源头 / 四會源頭 / 顺手要了份画册 / 一件件挑出来的 / 严苛把关 / 欢迎莅临` 等）、严禁问号与质疑词、严禁混称「玉」、严禁阿拉伯数字、香港必含地道粤语口语特征、未授权骨架严禁出现 `翡翠界` 超级代号；
   - **同批与历史去重**：与 `batch_used_briefs` 比对 `opening_first16`（bigram Jaccard `>= 0.55` 或前 8 字雷同即打回）及 `persona + scene` 雷同校验。

3. **Stage 2 · `build_stage2_storyboard_prompt(...)`（吃定稿三段口播 → 生成 2.1 分镜 `video_prompt`）**
   - **输入**：`profile`、定稿三段口播（`guest_copy` / `pivot_line` / `spokesperson_copy` / `duration`）、`skeleton`（`name` / `visualSplit` / `params.focusCategory`）、`model_name`、`ratio`、`is_three_ref`、`revision_feedback`。
   - **精确时间轴切分（关键！）**：
     - 由确定性 Python 代码按三段发声字数比例计算出精确切点秒数 `guest_end_sec`、`pivot_end_sec`、`speak_end_sec`（例如 26s 视频：`0–12.0s` 客人段 → `12.0–13.5s` 转身镜头 → `13.5–24.0s` 代言段 → `24.0–26.0s` 闭唇微笑定格）；
     - 注入 `visualSplit` 指导：
       - `0 ~ guest_end_sec`：客人视角（手持跟拍/过肩看柜/同框顾客/上手端详）；
       - `guest_end_sec ~ pivot_end_sec`：约 1–1.5 秒转身镜头（花花停步转身或抬头正面看镜头，念出 `pivot_line`）；
       - `pivot_end_sec ~ duration`：代言人中近景正面讲述 + 手持实体画册/礼盒 + 指向留言区定格；
     - 完整保留 2.1 全部视觉、品类尺寸/色系/零穿模、香港粤语跨语种音色锁、`拾花集里，拾美好` 0.1–0.2s 短停顿规则。
   - **Stage 2 校验**：确认 `video_prompt` 完整包含所有参考标签与台词，且不触碰 2.1 视觉禁词。

### 2.3 `workflows/shihuaji.py`：两阶段流水线编排

1. `plan_copywriting` 节点：
   - 命中 `direct_load_taiwan_template`：保持原零 LLM 路径不动。
   - 正常批次创作：
     1. 调用 `select_skeletons_for_batch(...)` 为每个待生成 `job` 分配骨架（`skeleton_id`, `skeleton_name`, `skeleton_short_tag`, `skeleton_family`, `pivot_device`, `focus_category`）；
     2. **Stage 1（串行跑或按地区分组串行累积 `batch_used_briefs`，确保同批绝不撞车）**：调用主控选定 LLM → `validate_stage1_copy`（失败带 `issues` 重试最多 2 次）→ 成功后立刻写入 `skeleton_history.jsonl` 并持久化阶段结果到 SQLite；
     3. **Stage 2（可并发 `asyncio.Semaphore(3)`）**：将所有过审三段口播并行转成 2.1 `video_prompt` → 校验（最多重试 2 次）；
     4. 每个 `job` 落盘以下新字段（向后兼容旧批次）：
        - `skeleton_id`、`skeleton_name`、`skeleton_short_tag`、`skeleton_family`、`pivot_device`
        - `creative_brief`（dict）
        - `guest_copy`、`pivot_line`、`spokesperson_copy`
        - `copywriting`（三段完整拼接，兼容所有既有 UI 与后期字幕流程）
        - `video_prompt`
     5. 若 `skeleton_mode == "sequential"`，把更新后的 `nextSequentialIndex` 写回响应/工作区状态。
   - SSE 事件细分播报：`Stage 1 思考简报与口播（S04·内行指路）` → `Stage 2 导演分镜（前客→转身→代言）`。

### 2.4 `server/studio_api.py`、`server/director_tasks.py` 与 `director/src/tools.mjs`

1. `GET /api/v1/studio/bootstrap`：增加返回 `"skeleton_library": load_skeleton_library(...)`。
2. `GET /api/v1/studio/skeletons` & `PUT /api/v1/studio/skeletons`：读写骨架池配置（模式、排序、开关、自定义新增/编辑 `S16+`）。
3. `POST /api/v1/studio/batches`：支持 `skeleton_mode`、`skeleton_start_index`、`skeleton_pool`、`two_stage_copy: bool = True`。
4. `POST /api/v1/studio/batches/{run_id}/jobs/{job_id}/regenerate-copy`：
   - 请求体：`{"skeleton_id": "S10", "only_stage2": false}`（`skeleton_id` 留空则自动抽取一套不同于当前骨架的新骨架；`only_stage2=true` 时允许用户手改口播后**只重跑 Stage 2 分镜**，不重抽文案！）。
5. `server/director_tasks.py` & `director/src/tools.mjs`：
   - `ALLOWED_OVERRIDE_KEYS` 加入 `"skeleton_mode"`、`"skeleton_start_index"`；
   - Pi 导演台 `propose_dispatch` 支持可选 `skeleton_mode`（`random` / `sequential`），未指定沿用 `left_panel_defaults.json`。

---

## 3. macOS SwiftUI 前端改动清单（1:1 镜像「花花衣柜」）

1. **`macos/Sources/FVideoApp/Models.swift`**：
   - 新增 `SkeletonMode`（`.random`「随机抽签」/ `.sequential`「顺序轮换」）。
   - 新增 `NarrativeSkeleton: Identifiable, Codable, Equatable, Hashable`（映射 `skeletons.json` 字段，含 `family`、`mechanism`、`guestLogic`、`pivotLogic`、`spokespersonLogic`、`generatorQuestions`、`allowSuperCodename`、`enabled`）。
   - `BatchJob` 新增可选字段：`skeletonId`、`skeletonName`、`skeletonShortTag`、`skeletonFamily`、`pivotDevice`、`guestCopy`、`pivotLine`、`spokespersonCopy`。
2. **`macos/Sources/FVideoApp/EngineBridge.swift`**：
   - 新增 `@Published var narrativeSkeletons: [NarrativeSkeleton] = []`、`@Published var skeletonMode: SkeletonMode = .random`、`@Published var skeletonNextIndex: Int = 0`、`@Published var showSkeletonManager: Bool = false`。
   - 读写 `assets_library/skeletons.json` / `GET+PUT /api/v1/studio/skeletons`，同步写入 `left_panel_defaults.json`。
   - 操作方法：`setSkeletonMode`、`setSkeletonStartIndex`、`toggleSkeletonEnabled`、`moveSkeleton`、`addCustomSkeleton`、`updateSkeleton`、`deleteCustomSkeleton`、`regenerateJobWithSkeleton(jobId:skeletonId:onlyStage2:)`。
3. **新增 `macos/Sources/FVideoApp/SkeletonPanel.swift`**（挂在左侧工作台，结构镜像 `WardrobePanelCard` + `WardrobeManagerSheet`）：
   - **左侧紧凑卡片**：
     - 标题行：`🎬 叙事骨架库` + `15 套启用` 徽章 + `管理` / `+新增`
     - 模式切换：`随机抽签` / `顺序轮换` segmented picker + `下套#N`（顺序模式）
     - 横向胶囊条按家族配色显示启用中的骨架（如 `A·S01 紧迫赶场`、`B·S04 内行指路`…），点击打开管理弹窗
   - **管理弹窗 `SkeletonManagerSheet`**：
     - 按 5 大家族（A亲历 / B背书 / C缺口 / D情感 / E理性）清晰展示全部骨架；
     - 支持勾选启用/停用、↑/↓ 调整顺序、「下条用这套」、展开编辑骨架的心理机制/客人逻辑/转身理由/发问清单、以及「+ 新增骨架」随时扩充 `S16+`。
4. **`macos/Sources/FVideoApp/BatchQueueView.swift`**：
   - 任务卡片顶部在花花穿搭胶囊旁新增骨架胶囊（如 `🎬 B·S04 内行指路`），点开菜单可直接给该条「换骨架重写」或「手改口播后仅重出分镜」；
   - 展开文案编辑区时，清晰标示「上半场·客人段 / 转身句 / 下半场·代言段」分段预览（同时保持完整 `copywriting` 可直接编辑）。

---

## 4. 验收测试清单（GPT Sol 必须全部跑通）

1. **新增完整单元测试 `tests/test_narrative_skeletons.py`**：
   - 校验 `assets_library/skeletons.json`（`v2.0`）15 套骨架全部合法、`id` 唯一、5 大家族各 3 套、无 `openingExamples` 可抄例句、全员 `guest_then_spokesperson`；
   - `select_skeletons_for_batch` 测试：
     - `sequential` 正确循环并推进 `next_index`；
     - `random` 跑 50 轮：同批无重复骨架、相邻两条无同家族、相邻两条无同转身手法、允许超级代号的骨架占比 `<= 30%`、`th/tw/hk` 自动跳过 `S09`；
     - 动态追加自定义 `S16` 无需改代码即可被抽签；
   - `SkeletonHistoryStore` 测试：写入历史简报并正确读取最近 N 条注入 Stage 1；
   - `build_stage1_copywriter_prompt` 测试：不含 `50–62mm` / `20–38mm` / `无凹槽` 等分镜噪声；`allowSuperCodename=False` 时不注入超级代号池；包含 `generatorQuestions` 与 `recent_history`；
   - `validate_stage1_copy` 门禁测试：
     - 客人段含 `留言 / 花花 / 画册 / 报价 / 我们` → 精准拦截；
     - 客人段占比严重失衡（如 15% 或 85%）→ 精准拦截；
     - `brandRevealPolicy == "pivot"` 时客人段提前泄露 `拾花集` → 精准拦截；
     - 含 `广东源头 / 四会源头 / 顺手要了份画册 / 一件件挑出来的` 或未授权超级代号或同批撞开头 → 精准拦截；
     - 合法的「前客后代」三段式口播 → 放行；
   - 两阶段端到端（Mock LLM）：Stage 1 输出 `creative_brief` + 三段口播 → Stage 2 输出含「客人段 → 1秒转身镜头 → 代言段」切点的 `video_prompt`，`job` 落盘完整骨架与分段元数据；
   - `POST /api/v1/studio/batches/{run_id}/jobs/{job_id}/regenerate-copy`（换骨架重写 + `only_stage2=true` 只重出分镜）均通过。
2. **原有回归全部通过**：
   - `.venv-platform/bin/ruff check .`
   - `.venv-platform/bin/pytest tests/test_phase1_kernel.py tests/test_director_tasks.py tests/test_phase4c_studio_microkernel.py tests/test_narrative_skeletons.py -q`
   - `node --test --test-concurrency=1 director/test/director.test.mjs`
3. **macOS 编译验证**（交付后由本机主 Agent 实机验收）：
   - `bash scripts/build_macos_app.sh` 零报错产出 `FVideo.app`。
