# 170 张翡翠货品图清洗（去字幕/水印/特效/贴图）× 生成 4:3 高清参考图（Flova CLI + Seedream 5.5）· GPT 6.2 Sol 执行指导书

> **文档定位**：本指导书面向 **GPT 6.2 Sol（`codex`）** 直接实施开发与分阶段执行。
> **核心目标**：使用官方 **Flova CLI（`flova`）** 调用 **Seedream 5.5（`ImageToImage`）**，将本地已人工审定的 **170 张翡翠货品实拍图**逐张完成**深度清洗（彻底去除字幕、水印、特效、贴图）+ 零变形横向自然扩图**，统一产出 **170 张 `4:3` 横版 2K 纯净参考图**备用，并建立幂等缓存、断点续跑、自动化质检与左右对比人工验收闭环。

---

## 0. 严守红线（开工前必读，违反即停）

1. **原图目录 100% 只读不动**：
   - [assets_library/product_showcase_approved_170/](file:///Users/liukangkang/Documents/fvideo/assets_library/product_showcase_approved_170) 中的 170 张原图**严禁修改、覆盖、重命名或删除**。
2. **所有图片产物绝不上传 GitHub（`图片不上传github`）**：
   - 输出目录固定为：`assets_library/product_showcase_cleaned_4x3_170/`
   - 运行态工作区（上传信封、manifest、QA 日志、恢复记录）固定为：`workspace/showcase_clean_4x3/`（已被 `.gitignore` 中 `workspace/*` 忽略）。
   - **第一步必须先在 [.gitignore](file:///Users/liukangkang/Documents/fvideo/.gitignore) 中追加 `assets_library/product_showcase_cleaned_4x3_170/`**，严禁把任何 `.jpg/.png/.webp` 提交进 Git。
3. **微内核冻结（`GEMINI.md`）**：
   - 严禁改动 `kernel/` 下任何文件；所有新增代码限定在 `scripts/`、`tests/`，按需复用 [plugins/custom/flova_cli.py](file:///Users/liukangkang/Documents/fvideo/plugins/custom/flova_cli.py)。
4. **合规调用与隐私安全**：
   - 只能通过官方 `flova` 二进制（`~/.local/bin/flova`）子进程执行；严禁读取、打印或复制 `~/.flova/credentials.yaml` 或任何 API Token。
   - **严禁将 signed URL（`resource_url` / `download_url` / `export_url`）写入任何持久化日志、`manifest.json`、Markdown 文档或对话回复**；落盘只存本地路径与 `project_id` / `stream_chat_id` / `resource_id`。
5. **严格遵守 Flova CLI 官方运行时契约（`~/.flova/SKILL.md` & `~/.flova/references/runtime-contract.md`）**：
   - 使用默认聚合 `flova run` 阻塞等待终态 JSON 信封，**严禁传 `--no-wait`**、严禁自写 `status` 轮询死循环、严禁使用 `2>&1` 合并 stdout 与 stderr（会破坏 stdout 单行 JSON 信封）。
   - **同一 `project_id` 严禁并发执行多个 `flova run`**（必然报 `agent_busy`）。
   - 遇到 `blocking=true` 的 `pending_actions`（例如 `batch_task_limit` 扣费确认）或 `insufficient_credits` / `membership_required` / `401 UNAUTHORIZED`，**立即暂停并上报人工**，严禁猜测或伪造 `resume_message_id`/`action_id`/`option_id`。
   - 发生超时或进程中断时，**严禁直接重发扣双份积分**，必须先走 `flova run current <project_id>` / `flova run status` / `flova run result` 恢复观测。
6. **先试点门控 + 幂等缓存 + 有界重试（`AGENTS.md`）**：
   - **必须先跑 6 张试点图（Pilot Batch）**并由人工目视确认**模型真为 Seedream 5.5、去字/去水印干净、4:3 无拉伸变形、单张真实积分消耗**后，才允许启动全量 170 张生成！
   - 强制 SHA-256 幂等缓存；单张图失败/质检不通过最多重试 **2 次**，超限标为 `escalated` 上报人工。

---

## 1. 已核实的输入资产与本机 Flova 环境事实

### 1.1 输入图片与配套纯净元数据
- **只读原图目录**：`assets_library/product_showcase_approved_170/`（共 **170 张 `.jpg`**，总大小 `17.24 MB`）
  - 像素分布：`576×1024`（146 张）、`720×1280`（20 张）、`576×1008`（3 张）、`576×768`（1 张，`ps_054`）
  - 命名格式：`ps_001_num02_<中文标题>.jpg` .. `ps_170_num200_<中文标题>.jpg`
- **1:1 配套结构化元数据**：[assets_library/product_showcase_prompts.json](file:///Users/liukangkang/Documents/fvideo/assets_library/product_showcase_prompts.json)
  - 顶层 `prompts` 数组共 170 条，每条已含纯净无水印描述字段：
    - `id`（`ps_001`..`ps_170`）、`source_num`、`approved_image`（仓库相对路径）
    - `category`（4 大类：`macro_single` 36 张 / `full_tray_array` 93 张 / `hand_body_wearing` 21 张 / `unboxing_verify_crowd` 20 张）
    - `title_zh`、`sub_type`、`jadeite_categories`、`jadeite_colors`、`surface_and_lighting`
  - **关键利用点**：清洗提示词应引用每张图的 `title_zh`、`jadeite_categories`、`jadeite_colors`、`surface_and_lighting` 作为被字幕/贴图遮挡区域的**材质与光照修复锚点**；**切勿把 `camera_movement`（运镜指令）带入静态图编辑提示词**，防止误导 Flova 去生成视频。
- **6 张重点特殊图清单（代码必须显式分支处理）**：
  - **含实体鉴定证书/文字卡片（3 张）**：`ps_039`（num43）、`ps_042`（num46）、`ps_063`（num71）
  - **多宫格分屏/套装拼接（3 张）**：`ps_045`（num50 三分屏）、`ps_124`（num144 墨翠三件套分屏）、`ps_125`（num145 白冰三件套分屏）
  - **唯一非 9:16 原图（1 张）**：`ps_054`（num59，`576×768`，3:4 竖版）

### 1.2 本机 Flova CLI 实测状态与关键核查点
- **二进制路径**：`/Users/liukangkang/.local/bin/flova`（复用 `plugins/custom/flova_cli.py` 的 `resolve_flova_binary()`）
- **现有封装**：[plugins/custom/flova_cli.py](file:///Users/liukangkang/Documents/fvideo/plugins/custom/flova_cli.py) 已实现：
  - `check_flova_auth()`、`FlovaCLIProvider.create_project()`、`upload_file()`（按文件 SHA-256 缓存上传信封）、`run_agent()`、`download_url_to_path()`、`download_resource()`、`_collect_artifacts()` 及完整错误分类（`membership_required` / `insufficient_credits` / `agent_busy` / `401`）。
- **本机实测注意点（Step 0 必须先核对！）**：
  1. **版本提示**：本机当前 `flova version` 为 `v0.0.10`，官方最新为 `v0.0.17`；本地旧版 `~/.flova/references/model-knowledge.md` 中 `ImageToImage` 仅列到 `Seedream 5.0 Pro`。
     - 开工前先运行 `flova version` 和 `flova account user`；若本地仍为旧版，先询问用户是否执行 `flova update` 升级并重读更新后的 `~/.flova/references/model-knowledge.md`。
  2. **Seedream 5.5 实际生效核验（防静默降级）**：
     - Flova 是 **Agent 对话式项目制 CLI**，模型名（`Seedream 5.5`）、画幅（`4:3`）、分辨率（`2K`）都在 `--content` 中声明。
     - **试点第一张（`ps_001`）跑完后，必须检查 `assistant_messages` 文本与产物信息**：确认 Flova 实际调用的是 `Seedream 5.5`；若 Flova 当前账号/后端尚未开放 `Seedream 5.5` 并提示/回退到 `Seedream 5.0 Pro` 或其他模型，**必须暂停并向用户明确汇报**，由用户拍板是否接受回退或切换渠道，绝不静默跑完 170 张。
  3. **积分余额预警**：
     - 实测账户余额约 `2437` 积分（月卡到期日 `2026-12-11`）。
     - **试点 6 张前后必须各调一次 `flova account user` 读取 `data.credits_balance`**，自动计算：`单张实测积分 = (跑前余额 - 跑后余额) / 实际出图张数`，推算 170 张（+ 15% 重试冗余）所需总积分并与当前余额比对，在试点报告中醒目汇报！

---

## 2. 批处理架构设计：分片项目 × 单图单轮（杜绝串图、漏图与上下文爆炸）

不要把 170 张图全部塞进 1 个 Flova 项目（170 轮对话会拖慢 Agent 且无法并发），也**绝对不要**在 1 次 `flova run` 里同时传 10 张图让 Flova 批量出图（极易合并拼图、漏图、触发 `batch_task_limit` 阻断，且返回的 `resource_id` 列表无法 100% 保证与 `ps_NNN` 一一对齐）。

采用**「分片项目 + 单图单轮 `flova run`」**标准架构：

| 维度 | 设计规格 | 原因与保障 |
| :--- | :--- | :--- |
| **项目分片** | 试点阶段单独 1 个项目：`FVideo-货品图4x3清洗-Pilot6`<br>全量阶段按每 **10 张/项目**切分为 **17 个项目**：<br>`FVideo-货品图4x3清洗-B01 (ps_001-ps_010)` .. `B17 (ps_161-ps_170)` | 每个项目最多 10 轮，上下文清爽稳定；Flova Web 后台整洁有序，随时可点 `project_url` 复查。 |
| **每轮粒度** | **严格 1 张原图 = 1 次 `flova upload` + 1 次 `flova run`** | 100% 锁定 `ps_NNN -> resource_id -> 本地输出文件` 严格 1:1 映射，绝不串图、漏图。 |
| **项目内并发** | 同一 `project_id` 内**严格串行**（同时只能有 1 个 `flova run`） | 遵守 Flova 单项目串行约束，彻底避免 `agent_busy`。 |
| **跨项目并发** | 默认 `--workers 2`（稳定后最高 `3`，低于 `registry.yaml` 的 `flova.cli: 4`） | 不同 worker 独占不同分片 `project_id`，兼顾效率与平台限流安全。 |
| **预览下载控制** | 批处理脚本传 `--no-progress-previews` | 避免默认往临时目录乱下预览图；改为从最终权威 JSON 信封 `assistant_messages[].artifacts` 中提取正式 `resource_id` 下载高清原图。 |
| **产物归属校验** | 记录本轮前该项目的既有 `resource_id` 集合，本轮只认**新增且 `media_type=="image"` 且 `status=="success"`** 的正式 artifact（若返回多张则取最后一张有效 `4:3` 图并记告警） | 避免误把上一轮的图片当成本轮产物。 |

### 单张图的精确 CLI 执行序列（均经官方命令手册核实）

```bash
# 1. 创建分片项目（每 10 张只创建 1 次，project_id 持久化写入 manifest.json）
flova project create \
  --name "FVideo-货品图4x3清洗-B01 (ps_001-ps_010)" \
  --description "Seedream 5.5 去字幕去水印去特效去贴图 + 4:3 参考图清洗"

# 2. 上传单张原图（按原图 SHA-256 缓存信封，不重复上传）
flova upload "assets_library/product_showcase_approved_170/ps_001_num02_....jpg" \
  --timeout 600 \
  > "workspace/showcase_clean_4x3/uploads/upload_ps_001_<sha12>.json"

# 3. 执行单图清洗（严格分离 stdout/stderr，不用 --no-wait，不用 2>&1）
flova run "$PROJECT_ID" \
  --content "$PROMPT" \
  --file-from "workspace/showcase_clean_4x3/uploads/upload_ps_001_<sha12>.json" \
  --no-progress-previews \
  --timeout 600 \
  > "workspace/showcase_clean_4x3/runs/run_ps_001_attempt1.stdout.json" \
  2> "workspace/showcase_clean_4x3/runs/run_ps_001_attempt1.stderr.log"

# 4. 下载高清正式图（优先使用信封内 artifact.resource_url，缺失则查 flova resource info）
#    注意：仅在内存中解析下载，绝不把 signed URL 写入 manifest/log！
flova resource info "$PROJECT_ID" "$RESOURCE_ID"

# 5. 若发生本地超时/进程中断：恢复同一后端 run，严禁盲目重发！
flova run current "$PROJECT_ID"
flova run status "$PROJECT_ID" --stream-chat-id "$STREAM_CHAT_ID"
flova run result "$PROJECT_ID" --stream-chat-id "$STREAM_CHAT_ID"
```

> **重要实现提醒**：[plugins/custom/flova_cli.py](file:///Users/liukangkang/Documents/fvideo/plugins/custom/flova_cli.py) 中的 `FlovaCLIProvider.run_agent()` 当前默认不传 `--no-progress-previews` 且不返回 `pending_actions` 处理分支。开发批处理脚本时，可以**复用 `resolve_flova_binary`、`parse_flova_envelope`、`check_flova_auth`、`upload_file`、`download_url_to_path`、`download_resource`**，并针对批处理显式补齐：
> 1. 传递 `--no-progress-previews`；
> 2. 从 `stderr` 实时捕获 `stream_chat_id=...` 落盘到 `manifest.json`（便于断电恢复）；
> 3. 检查终态信封 `data.pending_actions` 中是否存在 `blocking == True`，若存在则立即标 `WAITING_USER` 停止当前分片并完整打印 `action_id / message / payload / options` 上报人工。

---

## 3. 提示词组装规范：4 项彻底清除 × `9:16 -> 4:3` 零变形自然扩图

### 3.1 核心难点与防翻车铁律
原图绝大多数为 **`9:16` 竖屏**（宽高比 `0.5625`），目标为 **`4:3` 横版**（宽高比 `1.3333`），横向视场扩大约 **2.37 倍**。若提示词写得笼统，模型极易犯 3 种致命错误：
1. **横向拉扁变形**：把正圆翡翠手镯压成扁椭圆（珠宝大忌！）；
2. **粗暴上下裁切**：直接裁成 4:3 导致吊坠、珠链或满盘顶部/底部被切掉一半；
3. **残字/乱码/脑补新字**：擦不干净原有字幕，或在扩图边缘乱画新标签、新价格牌、竞品文字。

### 3.2 标准 Prompt 模板（每张图由代码动态生成，总长严格控制在 450–900 字符）

```text
【执行指令与工具边界】
请严格仅对本次上传的 1 张参考图执行单张静态图片编辑（ImageToImage），明确使用 Seedream 5.5 模型，输出且仅输出 1 张 4:3 横版、2K 分辨率的纯净写实商业摄影参考图。严禁生成视频、音频、分镜、时间线、多图拼贴或额外文字卡片。

【一、彻底清除全部非实景叠加物（零残留）】
1. 去字幕：彻底清除画面底部、中部、顶部的全部简体中文、繁体中文、英文及双语字幕、描边大字、花字与半透明/黑色字幕底条。
2. 去水印：彻底清除画面角落及任意位置的平台水印、账号名、Logo、竞品店招文字（包含但不限于“锦蝉珠宝”及一切中文/英文店名、商标）。
3. 去特效：彻底清除所有后期特效、人工闪光星芒、发光粒子、光圈高亮、指示箭头、圆圈标注线与动态模糊边框。
4. 去贴图：彻底清除所有促销贴纸、价格标签、折扣数字、对勾/叉号、品质角标徽章与信息弹窗卡片。
全图严禁保留或新生成任何文字、数字、字母、二维码、印章、水印、Logo 或装饰边框。

【二、主体 100% 高保真锁定 + 9:16 转 4:3 自然横向扩图】
1. 严禁横向拉伸或压扁变形：所有翡翠手镯、蛋面、平安扣、雕件、耳饰与托盘必须严格保持原图的真实几何比例、造型雕工、颜色分布、种水通透度、棉絮纹理与金属镶嵌细节，绝不换款、绝不增删主货品、绝不过度磨皮或产生塑料 AI 感。
2. 严禁裁切核心货品：完整保留原图主体翡翠饰品与摆放结构，采用自然横向扩图（Horizontal Outpainting）将画面向左右两侧平滑无缝延展至 4:3 横版构图，上下仅作轻微构图整理。
3. 自然无缝补全：被字幕/贴图遮挡区域及左右新延展区域，严格延续原图真实的展托绒布、台面、玻璃展柜、浅景深柔焦背景、暖白柜灯光影方向与色温；左右扩展区域保持干净克制、自然落焦虚化，不凭空添置杂物或无关摆件。

【三、本图实景材质与主体锚点（来自人工审定档案，供遮挡区精准修补）】
- 画面主题：{title_zh}
- 核心翡翠品类：{", ".join(jadeite_categories)}
- 真实色泽与种水：{", ".join(jadeite_colors)}
- 真实底面与光照：{surface_and_lighting}

【四、本类目专项要求】
{category_and_special_rules}
```

### 3.3 4 大类 + 特殊图的 `{category_and_special_rules}` 动态分支

1. **`macro_single`（单品微距，36 张）**：
   - `主体翡翠饰品稳居画面中轴视觉中心，保持微距锐利焦平面；向左右自然延展同材质绒布展托/首饰台面与柔焦展柜光斑，突出天然翡翠温润光泽与弧面高光。`
2. **`full_tray_array`（满盘阵列，93 张）**：
   - `原图托盘内全部翡翠饰品的排列密度与相对位置严格不变；左右横向延展展柜玻璃台面、同色系绒盘边缘与自然虚化的相邻展陈散景，延展区切勿生成畸形杂乱的饰品。`
3. **`hand_body_wearing`（真人实戴，21 张）**：
   - `严格锁定原图手部/指尖/手腕/颈部/耳畔的佩戴姿态、单手单镯规则与真实自然肤质，绝不畸变手指数量，绝不凭空多戴手镯或戒指；左右自然延展珠宝展厅暖光浅景深虚化背景。`
4. **`unboxing_verify_crowd`（开盒验真挑货，20 张）**：
   - `保留原图白手套、绒盒、台灯或看货实拍的真实质感与氛围，向左右自然延展桌面与柔焦背景。`
5. **鉴定证书特殊图追加（`id in {"ps_039", "ps_042", "ps_063"}`）**：
   - `【证书文字清零规则】画面中若出现实体鉴定证书或卡片，必须将其表面全部文字、编号、二维码、红章与机构名称完全抹除或自然柔焦虚化为空白纸面，绝不允许残留任何可辨识字符、乱码或竞品字样。`
6. **多宫格分屏特殊图追加（`id in {"ps_045", "ps_124", "ps_125"}`）**：
   - `【去分屏拼缝规则】原图为多格分屏拼图，请彻底去除所有白色/黑色分屏边框、分割线与文字标注，将原图中的该套翡翠核心单品自然整合为一张无缝统一的 4:3 商业微距同框陈列实拍图（同一深色细绒台面、统一顶侧柔和柜光），完整忠实还原每件翡翠的原有款形、颜色与种水。`

---

## 4. 需要落盘的工程文件清单

### 4.1 更新 `.gitignore`
在 [.gitignore](file:///Users/liukangkang/Documents/fvideo/.gitignore) 的产品图忽略区新增一行：
```gitignore
assets_library/product_showcase_cleaned_4x3_170/
```

### 4.2 主批处理脚本：`scripts/clean_showcase_images_flova.py`
要求采用 Python 3.11+（运行环境 `.venv-platform/bin/python`），支持以下 CLI 参数与工程护栏：

```bash
# 1. 零扣费 Dry-run（核对 170 张路径、Prompt 长度、分片规划、缓存键）
.venv-platform/bin/python scripts/clean_showcase_images_flova.py --mode all --dry-run

# 2. 试点 6 张（含 4 大类 + 证书图 + 分屏图 + 3:4 特殊图，默认 1 并发稳跑）
.venv-platform/bin/python scripts/clean_showcase_images_flova.py --mode pilot --workers 1

# 3. 人工批准试点后：全量清洗 170 张（自动跳过试点已通过缓存，2 个分片项目并发）
.venv-platform/bin/python scripts/clean_showcase_images_flova.py --mode all --workers 2 --enable-vlm-qa

# 4. 仅重洗人工标记或质检不通过的指定图（例如 ps_039,ps_045）
.venv-platform/bin/python scripts/clean_showcase_images_flova.py --mode ids --ids ps_039,ps_045 --force-rerun

# 5. 仅恢复上次中断处于 running 状态的任务（零重复扣费）
.venv-platform/bin/python scripts/clean_showcase_images_flova.py --recover-only
```

**脚本内部必须具备的 7 个确定性组件**：
1. **默认试点集（6 张高代表性覆盖）**：
   - `DEFAULT_PILOT_IDS = ["ps_001", "ps_013", "ps_031", "ps_039", "ps_045", "ps_054"]`
   - 覆盖：`macro_single (720×1280)`、`full_tray_array (576×1024)`、`hand_body_wearing (576×1024)`、`unboxing+证书 (720×1280)`、`三分屏去拼缝 (576×1024)`、`唯一 3:4 原图 (576×768)`。
2. **前置健康与余额探针**：
   - 启动前调用 `check_flova_auth()` + `flova account user`，校验已登录、记录 `credits_before`；
   - 校验原图目录存在且恰好 170 张文件；校验 `.gitignore` 已包含 `assets_library/product_showcase_cleaned_4x3_170/`。
3. **SHA-256 幂等缓存 & 断点状态文件 `workspace/showcase_clean_4x3/manifest.json`**：
   - `cache_key = sha256(src_sha256 | model | ratio | resolution | prompt_version | prompt_text)`
   - 若 `manifest.json` 中对应条目 `status == "done"`、匹配 `cache_key`（除非传 `--force-rerun`）、目标文件存在且 `size > 50 KB` 且通过宽高比检查 → **直接跳过，零扣费**。
   - 每次写入使用 `.tmp` + `os.replace()` 原子落盘，并发写使用 `asyncio.Lock`。
   - **脱敏约束**：`manifest.json` 只保存 `id`、`source_image`、`output_path`、`cache_key`、`status`、`attempts`、`project_id`、`project_url`、`stream_chat_id`、`resource_id`、`width`、`height`、`aspect_ratio`、`file_bytes`、`model_note`、`qa_result`、`error`、`updated_at` — **绝不存任何 signed URL**。
4. **确定性技术门禁（下载后立刻校验，零 Token 成本）**：
   - 文件大小 `>= 50 * 1024` 字节；
   - 通过 `ffprobe` 或 Pillow/PNG-JPEG 头解析得到真实 `(width, height)`；
   - 宽高比 `ratio = width / height` 必须落在 **`[1.28, 1.38]`**（严格 `4:3 = 1.3333 ± 4%`）；若 Flova 误出 `9:16` 竖图或 `1:1` 方图，直接判失败并在下一次重试中追加强纠偏句（`【纠偏】上一版画幅比例错误，本次必须严格输出 4:3 横版构图，宽大于高！`）；
   - 长边像素 `width >= 1200`（保证高清参考图质量，拒绝低清缩略图）；
   - 统一落盘命名：`assets_library/product_showcase_cleaned_4x3_170/<原图stem>_4x3.<ext>`（优先保存无损 `.png` 或高质量 `.jpg`，建议保持模型原清晰度扩展名或统一 `.jpg` quality=95；两者任选一并保持全库一致，推荐 **统一 `.jpg`（Pillow `quality=95, subsampling=0`）或保留 `.png`**，并在文档记录清晰）。
5. **可选独立视觉质检（`--enable-vlm-qa`，严格对齐 `AGENTS.md` Independent Reviewer）**：
   - 新开干净无历史 `agy -p` 进程（`--model gemini-4-neon-medium --output-format json --json-schema '<严格Schema>' --print-timeout 180s`），同时传入原图与清洗后的 `4:3` 图，校验三项硬条件（`exit_code == 0`、`denied_actions == []`、`structured_output` 通过 Schema）。
   - 质检输出严格字段：
     ```json
     {
       "verdict": "pass | fail | uncertain",
       "score": 8.8,
       "has_residual_text_or_watermark": false,
       "has_sticker_or_effect": false,
       "is_stretched_or_deformed": false,
       "subject_preserved": true,
       "blocking_issues": [],
       "recommended_fix_hint": ""
     }
     ```
   - 若 `verdict == "fail"` 且 `attempts < max_retries`（默认 `max_retries = 2`），将 `blocking_issues` + `recommended_fix_hint` 注入强化重试 Prompt 重洗 **1 次**；若 2 次仍未通过，标为 `escalated` 进入人工复核清单，**绝不死循环烧积分**。
6. **实时中断恢复（`--recover-only` & 启动自动检查）**：
   - 启动对某分片项目前，先检查 `manifest.json` 里该项目是否有残留 `status == "running"` 条目；若有，先运行 `flova run current <project_id>` / `flova run result`，把已完成的云端图回收下来，绝不重复提交。
7. **积分与进度汇总报告**：
   - 运行结束调用 `flova account user` 读取 `credits_after`，打印清晰统计表：`done / skipped_cache / qa_retried / escalated / waiting_user`、总耗时、本次真实消耗积分、单张均耗积分、剩余余额是否足够覆盖剩余图片。

### 4.3 左右对比人工验收 Web 工具：`scripts/review_cleaned_4x3_tool.py`
- 参照本仓库已验证好用的 [scripts/review_50_tool.py](file:///Users/liukangkang/Documents/fvideo/scripts/review_50_tool.py) 编写一个轻量单文件本地 HTTP 审图页：
  - **监听端口 `18770`**（注意：`18769` 正被 200 图审图工具占用，严禁冲突！）；
  - 页面左右并排对照展示：**左栏：原图（`9:16`）** vs **右栏：Seedream 5.5 清洗图（`4:3`）**；顶部显示 `ps_NNN`、标题、原/新像素尺寸、QA 得分与 `blocking_issues`；
  - 极速快捷键：`Y` = 通过（`PASS`）、`R` = 标记需重洗（`REDO`，支持勾选常见原因：`残留字幕/文字`、`残留水印/Logo`、`残留特效/贴纸`、`手镯/货品变形`、`扩图不自然`、`主体缺失`）、`← / →` 切图；
  - 审核结果实时原子保存至 `workspace/showcase_clean_4x3/review_decisions.json`，顶部提供一键导出待重洗 `--ids` 命令字符串！

### 4.4 验收后回写元数据：`assets_library/product_showcase_prompts.json`
- **仅在人工审图确认后**，提供子命令（如 `--sync-prompts-json`）将所有验收通过的 `4:3` 图相对路径回写到 [assets_library/product_showcase_prompts.json](file:///Users/liukangkang/Documents/fvideo/assets_library/product_showcase_prompts.json)：
  - 顶层追加：`"cleaned_4x3_images_dir": "assets_library/product_showcase_cleaned_4x3_170"`、`"cleaned_4x3_count": <N>`；
  - 每条 `prompts[i]` 追加：`"cleaned_4x3_image": "assets_library/product_showcase_cleaned_4x3_170/<filename>"`、`cleaned_4x3_size: "<W>x<H>"`；
  - 保持现有 `approved_image`、`t2v_prompt_zh`、`t2v_prompt_en` 字段 **100% 不变**，确保 [workflows/product_showcase_library.py](file:///Users/liukangkang/Documents/fvideo/workflows/product_showcase_library.py) 与现有全量测试零回归！

### 4.5 单元测试：`tests/test_clean_showcase_images_flova.py`
纯离线 mock（**零网络调用、零扣费**），必须覆盖以下 8 个断言：
1. Prompt 组装器对 4 大类 + 证书图（`ps_039`）+ 分屏图（`ps_045`）均生成合规指令（含 `Seedream 5.5`、`4:3`、`2K`、去字幕/水印/特效/贴图、禁视频围栏、长度 `< 1500`、不含 `camera_movement`）；
2. SHA-256 缓存命中且输出文件完整时自动跳过调用；
3. `4:3` 宽高比与最小宽度门禁正确拒收 `9:16` 误出图并触发纠偏重试；
4. 单张失败达 `max_retries=2` 自动标 `escalated` 并停止，绝不第 3 次扣费；
5. 遇到 `blocking=true` 的 `pending_actions` 或 `insufficient_credits` 立即中断上报；
6. 同一分片项目内严格串行、不同分片项目受信号量限流；
7. `manifest.json` 落盘内容正则扫描不含任何 `http(s)://` signed URL 或 `token=`；
8. 原图目录 `assets_library/product_showcase_approved_170/` 在全流程只读无修改。

---

## 5. 分阶段执行顺序与人工审批门控（严格按序推进）

### Phase 0：环境与模型可用性体检（零扣费）
1. 执行 `flova version`、`flova auth status`、`flova account user`，记录当前版本、登录态与起始积分余额；
2. 若版本 `< v0.0.17`，提醒用户是否先运行 `flova update` 并重读更新后的 `~/.flova/references/model-knowledge.md` 核对 `Seedream 5.5` 写法；
3. 核查 `.gitignore` 是否已忽略 `assets_library/product_showcase_cleaned_4x3_170/`，确认 `assets_library/product_showcase_approved_170/` 有 170 张原图。

### Phase 1：脚本落盘 + 单元测试 + Dry-Run（零扣费）
1. 更新 `.gitignore`；
2. 编写 `scripts/clean_showcase_images_flova.py`、`scripts/review_cleaned_4x3_tool.py` 与 `tests/test_clean_showcase_images_flova.py`；
3. 运行验证门禁：
   ```bash
   .venv-platform/bin/ruff check scripts/clean_showcase_images_flova.py scripts/review_cleaned_4x3_tool.py tests/test_clean_showcase_images_flova.py
   .venv-platform/bin/pytest -q tests/test_clean_showcase_images_flova.py tests/test_product_showcase_library.py
   .venv-platform/bin/python scripts/clean_showcase_images_flova.py --mode all --dry-run
   ```
4. 确认 `git diff --stat kernel/` 为空。

### Phase 2：6 张试点生成 + 人工目视验收门控（**必须暂停等用户确认！**）
1. 先只跑第 1 张（`--mode ids --ids ps_001`）验证 Flova 实际调用的确实是 **Seedream 5.5** 且成功产出清晰的 **`4:3`** 纯净图（若模型被降级或不支持，立刻停下汇报用户）；
2. 第 1 张确认无误后，跑完其余 5 张试点图（`--mode pilot --workers 1`），启动 `http://127.0.0.1:18770` 左右对比审图页；
3. 向用户汇报试点结果，必须包含：
   - 6 张图的原/新分辨率、宽高比、是否完全去除了字幕/水印/特效/贴图；
   - 实测调用模型名（是否确为 Seedream 5.5）与 Flova 项目链接 `project_url`；
   - **实测单张积分消耗 & 剩余 164 张预估总积分 vs 当前账户余额**；
   - `http://127.0.0.1:18770` 审图链接。
4. **暂停执行，等待用户明确回复“试点通过，开始全量 170 张”或提出提示词微调意见。**

### Phase 3：全量 170 张分片批跑 + 质检返工 + 路径回写
1. 获批后按 17 个分片项目、默认 `--workers 2` 启动全量清洗（自动跳过试点已缓存的 6 张）；
2. 跑完后自动输出总结报告（成功数 / QA 自动重试成功数 / `escalated` 失败数 / 实际总耗积分 / 剩余余额）；
3. 引导用户在 `http://127.0.0.1:18770` 快速过一遍对比图，对极少数标 `REDO` 的图片用 `--mode ids --ids ... --force-rerun` 精准返工；
4. 全部验收完毕后运行 `--sync-prompts-json` 回写 `cleaned_4x3_image` 路径至 `assets_library/product_showcase_prompts.json`，再次跑全量 `pytest` + `git status` 确认**零图片文件进入 Git 暂存区**。

---

## 6. 给 GPT 6.2 Sol 的一键开跑指令（直接复制发送即可）

> 请完整阅读 [docs/GPT_Sol_Flova_Seedream55_170张货品图去字幕去水印转4比3参考图_执行指导书.md](file:///Users/liukangkang/Documents/fvideo/docs/GPT_Sol_Flova_Seedream55_170张货品图去字幕去水印转4比3参考图_执行指导书.md) 以及 `AGENTS.md`、`GEMINI.md`、`~/.flova/SKILL.md`。
>
> 请严格按指导书的 **Phase 0 → Phase 1 → Phase 2** 推进：
> 1. 绝不改动 `assets_library/product_showcase_approved_170/` 原图和 `kernel/` 目录，先把 `assets_library/product_showcase_cleaned_4x3_170/` 加入 `.gitignore`（图片绝不进 Git）。
> 2. 检查本机 `flova` 版本、登录态和积分余额，完成 `scripts/clean_showcase_images_flova.py`、`scripts/review_cleaned_4x3_tool.py`（端口 `18770`）和离线单测 `tests/test_clean_showcase_images_flova.py`，跑通 `ruff`、`pytest` 和 `--dry-run`。
> 3. 先用 **Flova CLI + Seedream 5.5** 跑通 **6 张试点图（`ps_001, ps_013, ps_031, ps_039, ps_045, ps_054`）**，核实是否确实调用了 Seedream 5.5、去字幕/水印/特效/贴图是否干净、输出是否为零拉伸变形的 `4:3`（2K）参考图，并精确核算单张积分与全量 170 张预估积分。
> 4. **跑完 6 张试点并拉起 `http://127.0.0.1:18770` 左右对比审图页后立即暂停向我汇报，等我确认后再跑全量 170 张。**
