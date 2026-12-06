# CopyBrain：前端纯获客自进化内容 Agent 微内核规格书（v1.4）

> **核心定位（前端第一性原理）**：
> - **我们是前端，唯一目的 = 获客（让客户联系到我们：评论留暗号 / 私信 / 加私域 / 留资 / 进店）**。
> - **前端绝不抢后端的活**：深度建信、翡翠教育、品牌沉淀、成交转化全由后端（私域接待 + 主播直播 + 线下接待）完成。
> - **前端不设多余门槛**：哪怕刷到的人对品牌没感觉、不是特别信任、是翡翠纯小白、只是图便宜/尝鲜/好奇/想白看画册或报价，**都不要紧——只要愿意联系到我们就赢了**！
> - **「道」与「术」彻底分层**：
>   - **道（唯一不变的目标函数）**：① 在公域里把人停下来 ② 给一个足够强且低阻力的理由让对方现在就联系我们（好奇、图便宜、尝鲜、领画册、问地址、看现货、凑热闹皆可）③ 用真实「联系到我们的线索数（`leads`）」做自然选择，持续迭代。
>   - **术（全部可插拔、可学习、可淘汰）**：15s 视觉冲击、30s 口播（如老彭前客后代、张圆圆报价流）、60s 故事、纯高端货运镜、白领画册/小礼物诱饵、小白尝鲜门槛——**一切形式与话术皆为实验品，谁拿到的真实联系多、获客成本低，就放大谁**！
>
> **工程纪律（对齐 `GEMINI.md`）**：
> 1. **复用并尊重微内核冻结**：`kernel/` 不写任何业务或厂商硬编码；`CopyBrain` 作为独立业务域包 `copy_brain/` 运行，直接复用 `kernel/` 的 `CapabilityRouter`、`GuardedExecutor`、`DualHeartbeatService`、`IndependentReviewer` 与 `transports/`。
> 2. **确定性归因 + 大模型推理分工**：获客数/千次曝光获客率归一化、贝叶斯平滑、多臂老虎机探索权重、哈希去重、合规底线拦截全部由 Python 确定性代码完成；看片拆解、自主创作、反思提炼由大模型完成。
> 3. **软策略与心法自进化，合规底线永锁死**：Agent 可自主淘汰旧术、吸收新形态与新诱饵、更新 `PLAYBOOK.md`，但 `brand_guardrails.yaml`（品牌名「拾花集珠宝」、缅甸源头翡翠/源头翡翠口径、禁混称玉、平台投流合规底线）对 Agent **严格只读**。

---

## 1. 全景闭环架构

```text
┌─────────────────────────────┐         ┌──────────────────────────────────┐
│  参考视频输入源（双源去重）     │         │  已发布视频数据回流（双通道）       │
│  • 本地监听文件夹 inbox_refs/ │         │  • CSV / Excel / Google Sheets   │
│  • Google Drive 定时同步源   │         │  • FVideo UI 单条直接录入/粘贴     │
└──────────────┬──────────────┘         └────────────────┬─────────────────┘
               ▼ (SHA-256 零费巡检)                       ▼ (copy_id 关联)
┌─────────────────────────────┐         ┌──────────────────────────────────┐
│ ① 多模态拉片拆解器            │         │ ⑤ 确定性数据归因与胜率引擎 (Code)  │
│ vision.analyze (agy -p)     │         │ • 同平台×同地区分位归一化           │
│ 输出抽象《爆款基因卡》         │         │ • 分指标归因: 3s留存/完播/点赞/评论 │
│ （只提机制逻辑，严禁存原句）    │         │ • 75%高胜率利用 + 25%强制探索权重  │
└──────────────┬──────────────┘         └────────────────┬─────────────────┘
               │                                         │
               ▼                                         ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                     ② CopyBrain 长期进化大脑（SQLite + 文件）              │
│  • cb_viral_patterns（参考视频抽象基因库）                                 │
│  • cb_copies（已产出文案 + 血统基因 + 创作假说 hypothesis + copy_id）       │
│  • cb_metrics（真实播放/3s留存/完播/点赞/评论/收藏/询盘）                   │
│  • PLAYBOOK.md（有界精选文案心法 ≤ 4,000字，版本化快照支持一键回滚）         │
│  • brand_guardrails.yaml（只读不可自改的品牌红线）                          │
└──────────────┬─────────────────────────────────────────▲─────────────────┘
               │                                         │
               ▼ (自主决策工具调用循环)                    │ (前期审批 / 后期自动)
┌─────────────────────────────┐         ┌────────────────┴─────────────────┐
│ ③ 自主意识编剧 Agent         │         │ ④ 定时反思进化器 (Reflection)     │
│ 自己查数据→翻基因库→避重→立假说│         │ 对比「创作假说」vs「真实流量结果」  │
│ →自主选模型自由写稿→底线护栏  │         │ 产出 EvolutionProposal 进化提案    │
└──────────────┬──────────────┘         └──────────────────────────────────┘
               ▼ (携带唯一 copy_id)
      进入 FVideo Stage 2 分镜与生视频 → 发布 → 数据回流形成永动闭环
```

---

## 2. 目录与独立数据表设计

### 2.1 目录结构（独立模块，可单独运行，也可挂载到 FVideo 控制面）

```text
copy_brain/
├── __init__.py
├── config.py               # 路径、看门狗周期、探索配额(0.25)、evolution_mode(approval|hybrid|auto)
├── models.py               # Pydantic 契约：ViralPatternCard, CopyDraft, CopyMetrics, EvolutionProposal
├── store.py                # SQLite-WAL (data/copy_brain.db)：6张核心表 + 版本化 PLAYBOOK 管理
├── guardrails.py           # 只读品牌红线校验（加载 brand_guardrails.yaml，Agent 不可修改）
├── sources/
│   ├── base.py             # ReferenceSource 抽象协议
│   ├── local_folder.py     # 本地目录监听（按子目录自动打地区标签，如 inbox_refs/新加坡/）
│   └── gdrive_sync.py      # Google Drive 云端同步器（支持 rclone / 官方 Drive API，无明文凭证）
├── deconstructor.py        # 调 vision.analyze (agy -p) 拉片拆解，产出抽象 ViralPatternCard
├── attribution.py          # 确定性分位归因、贝叶斯平滑、Thompson Sampling 权重、CSV/XLSX 导入
├── writer_agent.py         # 自主意识编剧 Agent（有界 Tool-Use 循环 + 假说记录 + 独立评审）
├── reflection.py           # 定期复盘反思器 + 进化提案生成 + 审批/自动应用/一键回滚
├── scheduler.py            # 零 Token 定时看门狗（扫新视频 / 检查反思触发阈值 / 同步 Drive）
└── api.py                  # FastAPI Router (/api/v1/copy-brain/*)，挂载至 server/app.py

workspace/copy_brain/
├── inbox_refs/             # 用户直接扔参考视频的本地目录（支持按地区建子目录）
│   └── gdrive_mirror/      # Google Drive 自动同步落盘目录
├── metrics_inbox/          # 扔进来的 CSV / Excel 数据表归档
├── brand_guardrails.yaml   # 【只读】品牌与合规硬底线
├── PLAYBOOK.md             # 【自进化】当前生效的精选文案心法（上限 4,000 字）
└── playbook_versions/      # 每次进化的历史快照（v0001.md, v0002.md... 支持一键回滚）
```

### 2.2 SQLite 核心 6 张表（`data/copy_brain.db`）

1. **`cb_reference_videos`**：`file_hash (PK)`, `source_type (local|gdrive)`, `source_uri`, `region_hint`, `duration_sec`, `status (NEW|ANALYZING|DONE|FAILED)`, `created_at`
2. **`cb_viral_patterns`**：`pattern_id (PK)`, `file_hash`, `region_hint`, `content_format`（内容形态：口播/故事/纯运镜高端货展示/对话等，开放归纳）, `duration_bucket`（`<=15s | 16-30s | 31-60s | >60s`）, `attention_mechanism`（如何筛人抓停）, `narrative_tactic`（采用的“术”/结构形式）, `trust_threshold_device`（如何快速建立足以触发咨询的基础信任）, `inquiry_trigger`（靠什么钩子/未完信息驱动客户留言或私信咨询）, `has_comment_section (0|1)`（是否录有评论区）, `comment_proof_grade (S|A|B|C|NONE)`（外部获客实证等级）, `comment_geo_signals_json`（评论区验证出的真实地区/语种特征）, `comment_voc_questions_json`（从评论区提取的当地真实客户高频发问与口吻）, `comment_cta_compliance`（观众是否真的照打暗号或直接问价/问地址）, `abstract_principles_json`, `times_used`, `avg_lead_score`, `created_at`
3. **`cb_copies`**：`copy_id (PK)`, `region`, `platform_target`, `goal`（默认 `lead_acquisition` 获客优先）, `content_format`（自由选择的形态与时长，不焊死 30s 口播）, `title`, `copywriting`（或极简字幕/旁白）, `structure_beats_json`（按本条所选形态与打法自然划分的节拍）, `duration_sec`, `hypothesis`, `explore_mode (0|1)`, `lineage_json`（记录 `content_format`、`tactic_id` / `seed_skeleton_id` / `"freeform"`、`attention_mechanism`、`trust_threshold_device`、`inquiry_trigger`、`inspired_by_pattern_ids`、`model_used`、`playbook_version`）, `fvideo_run_id`, `fvideo_job_id`, `created_at`
4. **`cb_metrics`**：`id (PK)`, `copy_id`, `platform`, `region`, `published_at`, `recorded_at`, `leads`（**核心北极星**：有效咨询/私信/加私域/留资数）, `qualified_comments`（高意向问价/留暗号/留城市评论数）, `views`, `watch_3s_rate`, `completion_rate`, `avg_watch_sec`, `likes`, `comments`, `saves`, `shares`, `source (ui|csv|sheets)`, `raw_json`
5. **`cb_attribution_scores`**：`copy_id (PK)`, `cohort_key (platform:region)`, `lead_efficiency_score`（**主评分**：获客数与千次曝光获客率）, `traffic_scale_score`（曝光放大力 + 3s留存/完播）, `engagement_fuel_score`（点赞/收藏/转发推流燃料）, `composite_score`, `archetype_flag`（自动打标：`super_converter` 中播高咨 | `viral_winner` 高播高咨 | `empty_views` 高播低咨虚火 | `underperformer`）, `computed_at`
6. **`cb_evolution_proposals`**：`proposal_id (PK)`, `mode_at_creation`, `status (PENDING|APPROVED|REJECTED|APPLIED|ROLLED_BACK)`, `playbook_version_before`, `playbook_version_after`, `evidence_summary`, `playbook_diff_md`, `weight_changes_json`, `new_skeleton_candidates_json`, `created_at`, `decided_at`

---

## 3. 五大核心子系统详细契约

### 3.1 双源参考视频零费巡检（Local + Google Drive）
- **支持「单视频 / 分屏录屏 / 视频+评论区截图包」三种喂料形态**：
  - 单个参考视频（可尾部滑评论区或桌面左右分屏录屏）；
  - 同名文件组或子文件夹（如 `ref_01.mp4` + `ref_01_comment_1.png` + `ref_01_comment_2.png`），自动聚合成一个参考案例送入多模态拆解。
- **本地源**：默认扫描 `workspace/copy_brain/inbox_refs/`（`.mp4/.mov/.m4v/.webm/.png/.jpg`）；若文件放在子目录如 `inbox_refs/台湾/`，自动打标 `region_hint="台湾"`。
- **云端 Google Drive 源**：
  - 优先支持 `rclone` 同步命令（`FVIDEO_GDRIVE_REMOTE=gdrive:copy_refs`，零凭证代码侵入，用户只需本机 `rclone config` 授权一次）；
  - 同时预留 Google Drive API 只读拉取接口（通过环境变量 `FVIDEO_GDRIVE_FOLDER_ID` + 官方 OAuth/Service Account 凭证文件路径），拉取后统一落入 `inbox_refs/gdrive_mirror/`。
- **零 Token 幂等去重**：计算每个视频文件 SHA-256，命中 `cb_reference_videos` 直接跳过；仅新文件入队拆解，定时巡检本身 0 Token 消耗。

### 3.2 多模态拉片拆解（正文“道与术” + 录屏评论区「结果验真」双段拆解）
- 调用微内核能力 `vision.analyze`（`agy -p` + `--output-format json --json-schema`）。
- 自动识别参考视频是否包含**录屏滑评论区片段**，做双段开放式拆解：
  1. **正文段（不预设固定套路，追问获客第一性问题）**：
     - `content_format` & `duration_bucket`：内容形态与时长（口播/故事/纯运镜高端货展示/对话等）；
     - `attention_mechanism`：前 3 秒凭什么打断陌生人滑动？
     - `narrative_tactic`：整条片子用了什么具体的“术”？
     - `trust_threshold_device`：用了什么低成本信任信号让陌生人敢开口？
     - `inquiry_trigger`：靠什么诱饵、好奇缺口或低阻力动作让人立刻留言/私信？
     - `transferable_principles`：2–4 条完全剥离原作者品牌与台词后的可迁移规律。
  2. **评论区实证段（录屏评论区或配套评论截图直接充当「外部获客结果验真」）**：
     - `has_comment_section` & `comment_proof_grade`：识别评论区可见的 **点赞/转发/收藏/评论计数**、**剔除带「作者」标识的商家回复后统计真实独立询盘人数（`unique_inquirer_count`）与有效评赞比**、**评论者 IP 属地命中目标地区比例（如「中国台湾」IP 占比）**，以及真实暗号/询盘留言（如极简 `1`、`+1那裏`、问地址/问价），并观察真实留言人群画像（性别/地区，不自我设限为纯女性），自动评定外部获客实证等级：
       - **`S`**：高评赞比或大量目标地区 IP 真实留暗号/询盘（实证拿到结果的标杆，初始探索优先级最高）；
       - **`A`**：有明确目标地区询盘互动；
       - **`B`**：点赞多但多为泛互动/非目标地区路人评论；
       - **`C`**：无有效询盘证据或水军/吐槽为主（自动降权，不盲目模仿！）。
     - `comment_geo_signals`：优先读取平台显示的 **IP 属地** + 评论区语种/城市名，核验实际吸到的客群是否精准命中目标市场；
     - `comment_voc_questions`（**真实客户原声库 VoC**）：提取当地用户最常问的问题与用词（如「怎麼買」「PM」「台北哪裡」「幾百塊有嗎」），直接作为后续文案设计前 3 秒钩子与低阻力 CTA 的金矿！
     - `comment_cta_compliance`：核验观众是真按视频口令打字，还是直接问价/问位置，帮助优化更顺手的联系动作。
- **防抄袭硬约束**：写入 `cb_viral_patterns` 时不存储竞品正文逐字稿给编剧消费，写作 Agent 只消费抽象机制 + 真实客户评论原声需求。

### 3.3 有“自我意识”的自主创作循环（Writer Agent）
接到创作请求（`region`、`platform`、`count`、`goal: balanced|traffic|engagement|leads`、`preferred_llm`）时，不把任何单一“术”写死在 Prompt 里，而是启动**有界自主工具调用循环（最多 6 步）**：

Agent 可自主调用的 6 个只读/决策工具：
1. `read_playbook_and_guardrails()`：读取当前自进化心法 `PLAYBOOK.md` 与只读红线 `brand_guardrails.yaml`。
2. `query_attribution_leaderboard(region, platform, goal)`：查询代码算出的最新胜率榜（哪些注意力机制、信任机制、互动触发器、叙事打法最能拉高评论/收藏/完播，哪些已疲劳低迷）。
3. `search_viral_patterns(region, unused_first=True, limit=10)`：从最新拆解的参考视频基因库里挑选新“术”与灵感（尤其为 25% 探索名额找跨界/前沿新思路）。
4. `get_recent_copies(region, limit=15)`：检查最近产出的文案血统与切口，避免同质化。
5. `browse_strategy_seeds(region)`：浏览当前策略种子池（老彭流「前客后代」15 套骨架仅作为**初始种子之一**放在里面，和后续从参考视频沉淀出的新打法完全平等；Agent 可选用，也可完全跳过并自由发明新打法 `tactic_id="freeform"`）。
6. `finalize_drafts(drafts)`：提交本批文案，每条**强制附带**：
   - `hypothesis`（创作假说：为什么我觉得这条能达成目标，便于事后数据验证！）
   - `explore_mode`（`false` = 押注已验证高分打法，`true` = 主动探索新参考灵感/新“术”）
   - `copywriting` + `structure_beats`（按本条所选打法自然切分节拍，不强制绑定单一结构）
   - `lineage`（用了什么注意力/信任/情绪/互动机制、借鉴了哪条 `pattern_id`、采用了哪个策略种子或 `freeform`）

提交后自动过两道关：
- **确定性只读红线校验**（`guardrails.py`）：只守不可动摇的品牌与合规底线（品牌固定拾花集珠宝、货源只认缅甸源头翡翠/源头翡翠、禁广东/四会源头、禁混称玉、禁阿拉伯数字、香港纯正粤语、合规风控词）——**绝不锁死任何具体叙事套路**。
- **独立上下文评审**（`kernel/reviewer.py`）：全新无历史上下文按「道」的 4 个维度打分（停滑力、真实可信度、情绪张力、评论/收藏欲），不通过最多重写 2 次。

### 3.4 双通道数据回流 + 确定性归因评分
- **双通道录入**：
  1. **批量导入**（`POST /api/v1/copy-brain/metrics/import`）：支持 CSV / XLSX（或 Google Sheets 导出 CSV / 定时拉取链接），支持按 `copy_id` 精确匹配，也支持按 `title` / 导出文件名模糊匹配并给出待确认列表。
  2. **FVideo UI 单条录入**（`POST /api/v1/copy-brain/metrics`）：在 FVideo 历史批次的每条视频卡片旁直接填「曝光、3秒留存、完播、点赞、评论、收藏、私信数」，一键回写到对应 `copy_id`。
- **代码确定性归因（纯获客导向，不迷信无咨询的虚高赞播）**：
  - 按 `(platform, region)` 分组计算百分位，配合贝叶斯先验收缩（防止极小样本误导）：
    - **`lead_efficiency_score`（权重 70% · 绝对核心）**：联系到我们的有效线索数 `leads`（绝对量 + 千次曝光获客率 `leads / (views / 1000)`）+ 高意向评论率 `qualified_comments / views`（当暂未回填 `leads` 时，临时以 `comments` + `saves` 代理，回填 `leads` 后立即覆盖重算）；
    - **`traffic_scale_score`（权重 20% · 放大器）**：`log(views)` 组内分位、`watch_3s_rate`、`completion_rate`；
    - **`engagement_fuel_score`（权重 10% · 推流燃料）**：`like_rate`、`save_rate`、`share_rate`。
  - **自动四象限诊断（给 Reflection 反思器的铁证据）**：
    - `viral_winner`（高曝光 + 高获客）：核心标杆，放大复用其基因；
    - `super_converter`（中/低曝光 + 高千次获客率）：**极高价值！说明咨询钩子极强，只需优化前 3 秒抓停或直接投流放大**；
    - `empty_views`（高曝光/高赞 + 低咨询）：**警惕虚火！** 反思为什么只看不问（如话讲太满没留咨询缺口、泛娱乐吸引了非买家人群）；
    - `underperformer`（双低）：降权淘汰。
  - 反算每个 `content_format` / `pattern_id` / `tactic_id` / `inquiry_trigger` 的动态探索-利用权重，强制锁定 **≥ 25% 探索配额**（持续测试新形态、新时长、新拆解灵感）。

### 3.5 分阶段进化治理（前期 B 审批 → 后期 C 自动）
每次满足触发条件（例如新增归因数据 ≥ 5 条，或每周定时复盘，或用户手动点击「立即复盘进化」），独立反思 Agent 对比**「每条文案创作前的假说」vs「真实数据表现」**，生成 `EvolutionProposal`：
- **1. `PLAYBOOK.md` 进化补丁**：提炼已证实的新规律、淘汰已证伪的旧经验，严格控长 `<= 4,000` 字（高信噪比，绝不堆成垃圾山）。
- **2. 策略与基因权重调整**：提升高评论/高收藏机制权重，降权疲劳打法。
- **3. 新骨架晋升提案**：若某个来自参考视频的 `freeform` 新打法连续 ≥ 2 条跑出前 25% 成绩，提议晋升入 `assets_library/skeletons.json`（`S16+`）。

三种可随时热切的治理模式（`config.evolution_mode`）：
| 模式 | 适用阶段 | 生效方式 | 安全保障 |
| :--- | :--- | :--- | :--- |
| **`approval`（前期默认）** | 冷启动 / 前 30–50 条视频 | 所有进化提案挂起在审批队列，UI 展示数据证据 + `PLAYBOOK.md` Diff，用户点「批准」才生效 | 100% 人工把关 |
| **`hybrid`（中期过渡）** | 数据稳定后 | 策略权重自动更新；修改 `PLAYBOOK.md` 或新增骨架仍走人工审批 | 提效兼控风险 |
| **`auto`（后期开启）** | 样本充足（≥ 30 条归因数据） | 通过只读 `brand_guardrails` 校验且达最小样本门槛后自动生效，并推复盘摘要 | 每次变更自动存档 `playbook_versions/vNNNN.md`，支持一键回滚任意版本 |

---

## 4. 分阶段实施路线（每阶段独立可测、可上线）

### Phase 1：参考源巡检 + 拉片基因库 + 数据回流归因（地基闭环）
- 搭建 `copy_brain/` 包、`data/copy_brain.db` 6 张表与只读 `brand_guardrails.yaml`。
- 实现 `LocalFolderSource` + `GoogleDriveSource`（`rclone` / API）+ 零费 SHA-256 看门狗。
- 实现 `deconstructor.py`（调 `agy -p` 产 `ViralPatternCard`）。
- 实现 `attribution.py`（单条录入 + CSV/XLSX 批量导入 + 确定性分位归因评分）与 `/api/v1/copy-brain/*` 接口。
- 单元测试：mock 多模态拉片、双源去重、CSV 导入与贝叶斯分位归因全绿。

### Phase 2：自主意识编剧 Agent + 半自动进化审批（核心大脑上线）
- 实现 `writer_agent.py`（6 工具自主决策循环 + 创作假说落库 + 75/25 利用探索 + 只读红线 + 独立评审）。
- 实现 `reflection.py`（假说验证复盘 + `EvolutionProposal` 生成 + `approval` 审批流 + `PLAYBOOK.md` 版本快照与一键回滚）。
- 单元测试：验证 Agent 能自主查数据与参考基因、不照抄原句、数据差时反思提出降权/修订提案、批准后版本号递增且可回滚。

### Phase 3：FVideo 控制面与 macOS App 深度联调
- `workflows/shihuaji.py` 支持选择「CopyBrain 自主编剧模式」，把生成的 `copy_id` 贯穿到分镜、视频生成与历史批次卡片。
- FVideo macOS 界面新增轻量「文案大脑」面板/弹窗：
  - 查看新拆解的参考视频基因卡 & 手动触发拉片；
  - 每条已生成视频旁直接录入播放/点赞/评论/收藏，或一键导入 CSV 表格；
  - 审批进化提案卡（查看 Diff + 数据依据，一键批准/驳回/回滚）；
  - 一键切换进化模式（`审批 / 半自动 / 全自动`）。

### Phase 4：后期全自动进化（模式 C）
- 开启 `hybrid` / `auto` 模式 + Google Sheets 定时自动拉取数据 + 表现突出的新打法自动提议晋升进 `assets_library/skeletons.json`（`S16+`）+ 多大模型按实际数据表现动态调权。
