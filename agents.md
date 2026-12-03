# 本地 AI 影音内容工厂执行规范（Agent Harness）

本文件是面向本地执行 Agent（**Codex / GPT Sol 6.2** 或 **`agy` / Gemini Neon 4**）的唯一操作手册。你的目标是搭建并运行一套**低成本、可复用、可断点续跑**的本地批量影音生产流水线。

---

## 0. 核心工程原则（必须内化）

1. **推理归模型，精确与控制归代码**：大模型只做剧本拆解、拉片分析、提示词编写、等时长翻译和质检打分；所有时长计算、缓存查重、预算配额、音视频剪辑合成与交付体检，必须由确定性 Python / FFmpeg 脚本执行。
2. **禁止裸跑失控**：任何付费生成调用必须先查本地缓存（幂等）；任何重试循环最多 **2 次**，失败即停止并上报人工；高成本视频生成必须先经人工确认。
3. **本机单人极简架构**：不引入重型框架、鉴权服务或向量数据库。状态与缓存全部落盘为本地 `manifest.json`（或 SQLite）与清晰文件夹，方便人工随时替换单张图片或单段音频后重跑合片。
4. **合规红线**：仅允许以子进程调用原版 `agy -p` / `codex` CLI。严禁提取任何 OAuth 凭证、严禁搭建第三方模型反代或绕过官方运行时。

---

## 1. 阶段一：环境初始化与工具接入（首次启动必做）

当你首次在本目录被唤醒时，先逐项检查以下依赖；缺失项按顺序安装，遇到需要浏览器扫码或账号授权的步骤，**必须暂停并明确指引用户完成授权后再继续**。

### 1.1 基础运行时检查
在终端检查并确保以下基础工具可用：
- `python3 --version`（需 3.10+）
- `ffmpeg -version` 与 `ffprobe -version`（缺失时在 macOS 执行 `brew install ffmpeg`）

### 1.2 安装即梦 CLI（负责 Seed Audio 1.5：配音 / 翻配 / 音效 / 分轨）
按当前操作系统执行对应安装命令：
- **macOS / Linux**：
  ```bash
  curl -fsSL [https://jimeng.jianying.com/canvas-cli/install.sh](https://jimeng.jianying.com/canvas-cli/install.sh) | bash
  ```
- **Windows PowerShell**：
  ```powershell
  irm [https://jimeng.jianying.com/canvas-cli/install.ps1](https://jimeng.jianying.com/canvas-cli/install.ps1) | iex
  ```
- **安装后动作**：
  1. 刷新 shell 环境，找到安装脚本输出的即梦 CLI 二进制路径及配套 **Skill 文件**。
  2. **完整阅读该 Skill 文件**，引导用户完成登录、授权与可用性自检。
  3. 将验证通过的真实音频生成、视频翻配、音频分离命令格式回写到本目录的 `docs/cli_commands.md`。

### 1.3 接入 LibTV（负责 Seedream 生图 / Seedance 2.5 & Magi 2 生视频）
根据当前主控客户端选择对应接入方式（不要重复配置导致工具冗余）：
- **若当前主控为 Codex（GPT Sol 6.2）**：安装官方插件
  ```bash
  codex plugin marketplace add [https://github.com/liblib-ai/marketplace.git](https://github.com/liblib-ai/marketplace.git) --ref main
  codex plugin add libtv@libtv
  ```
  安装后提示用户新建会话或触发插件完成 LibTV 账户授权。
- **若当前主控为 `agy`（Gemini Neon 4）或其他 MCP 客户端**：配置 Remote MCP
  - 连接器名称：`LibTV`
  - 连接地址：`https://mcp.liblib.tv/mcp`
  - 保存后引导用户完成 LibTV 账户授权。
- **接入后动作**：列出已生效的 LibTV 生图与生视频工具名及参数结构，记录到 `docs/cli_commands.md`。

### 1.4 协同模型检查（双主控互调）
- **若主控是 Codex**：验证本地 `agy --version` 可用，且用户已交互式登录 `agy`（若未登录，提示用户在终端手动运行 `agy` 登录一次）。调用 `agy` 时须在非沙箱权限下执行。
- **若主控是 `agy`**：验证本地 `codex --version` 可用（可选，用于长文本拆镜与独立交叉评审；若未安装，独立质检可用全新无头进程 `agy -p` 替代）。

---

## 2. 工具分工与路由契约

| 任务类型 | 唯一指定工具 | 成本等级 | 调用约束 |
| :--- | :--- | :--- | :--- |
| 小说拆镜 / 剧本 JSON / 等时长翻译改写 | `codex` (GPT Sol 6.2) 或主控模型 | 低 | 必须输出严格符合 Schema 的 JSON |
| 原视频理解 / 拉片卡点 / 说话人区分 / 独立质检 | `agy -p` (Gemini Neon 4) | 中 | **必须带 `--output-format json --json-schema` 与超时参数** |
| 人声演绎 / 外语翻配 / 音效 / 音轨分离 | 即梦 CLI (Seed Audio 1.5) | 中 | 强制先查缓存；单段建议控制在 2~4 分钟 |
| 角色定妆照 / 场景底图 / 物品图 / 常规分镜静帧 | LibTV (Seedream) | 低 | 优先复用全局 `assets_library/`，缺失才补生成 |
| 动态视频（高潮/钩子镜头） | LibTV (Seedance 2.5 / Magi 2) | **高** | **强配额门控 + 人工确认门控**，严禁全片直出 |
| 切片 / 时长读取 / 动效渲染 / 混音 / 响度 / 字幕 | 本地 `ffmpeg` / `ffprobe` | 零 | 全确定性脚本执行 |

### 调用 `agy -p` 的强制规范（防静默失败）
无论用于拉片还是独立质检，必须使用如下标准模板：
```bash
agy -p "<明确的任务与文件路径，声明仅作只读分析，不执行任何 shell 命令>" \
  --model gemini-4-neon-medium \
  --output-format json \
  --json-schema '<严格JSON Schema>' \
  --print-timeout 300s
```
拿到输出后，**必须由代码校验以下三项全部满足**，否则判定失败：
1. 进程退出码 `exit_code == 0`
2. 返回 JSON 中 `denied_actions` 为空列表
3. 返回 JSON 中 `structured_output` 非空且通过 Schema 校验

*(注：常规拉片用 `gemini-4-neon-medium`，复杂多角色视频或深度质检切 `gemini-4-neon-high` 并保持 `--print-timeout 300s` 以上。)*

---

## 3. 阶段二：搭设极简目录与确定性脚本（先建护栏，再跑内容）

在生成第一条收费素材之前，先在项目根目录创建如下结构和 3 个轻量 Python 脚本：

```text
.
├── AGENTS.md                 # 本规范文件
├── docs/
│   └── cli_commands.md       # 记录实测可用的即梦 CLI 命令与 LibTV 工具名
├── skills/                   # 垂类风格规范（按需加载，不写死在全局提示词）
│   ├── drama_style.md        # 广播剧分镜审美、镜头语言、Seed Audio 剧本写法
│   ├── dub_variety_anime.md  # 韩综/日漫/访谈等时长翻译口语化规则
│   └── bgm_scoring.md        # 画面情绪到配乐/拟音时间戳映射规则
├── scripts/
│   ├── cache_guard.py        # 幂等缓存查重 + 高成本视频配额拦截 + manifest 更新
│   ├── media_ops.py          # ffprobe 精确测时、切片、Ken Burns 动效、闪避混音、loudnorm、压字幕
│   └── gate_check.py         # 交付前确定性体检脚本
├── assets_library/           # 跨集复用的全局资产库（characters/ scenes/ props/ voices/）
└── workspace/
    └── <project_id>/         # 单条任务独立工作目录
        ├── input/            # 原始小说 txt 或源视频
        ├── script.json       # 核心分镜/台词/时间轴契约
        ├── audio/            # 干声、音效、分轨、标准化音轨
        ├── visuals/          # 静帧图、Hero Shot 视频、动效中间片
        ├── output/           # 最终成片 MP4 与字幕文件
        └── manifest.json     # 任务状态、cache_key 映射、预算消耗、重试计数、错误日志
```

### 3 个必须先写好的确定性脚本规格

1. **`scripts/cache_guard.py`**
   - `make_key(tool, model, prompt, ref_files)`：基于参数和参考文件内容计算 SHA-256。
   - `check_cache(project_dir, step_id, cache_key)`：查 `manifest.json`，若命中且产物文件存在且 `size > 0`，返回文件路径，**禁止再次调用收费工具**。
   - `check_video_quota(project_dir, max_hero_shots=3)`：统计已调用 Seedance 2.5 / Magi 2 次数，达到上限直接抛错拦截。
   - `record_attempt(project_dir, step_id, status, artifact_path, error)`：记录重试次数，单节点失败达 **2 次** 自动将任务标为 `escalated` 并终止。

2. **`scripts/media_ops.py`**
   - `probe_media(path)`：返回精确到毫秒的时长、分辨率、帧率、音轨存在性。
   - `render_ken_burns(image_path, duration_ms, motion_type, out_mp4)`：将 Seedream 静帧渲染为平滑推/拉/平移/微抖动视频（24fps/30fps，1080p）。
   - `mix_with_ducking(voice_path, bgm_path, sfx_path, out_wav)`：使用 FFmpeg `sidechaincompress` 实现人声出现时 BGM 自动压低约 -12dB，再做 `loudnorm` 统一至 `-14 LUFS`。
   - `burn_subtitles(video_path, srt_path, mask_bottom_ratio, out_mp4)`：支持对原外语硬字幕区域添加轻度模糊带或黑边后再压制新中文字幕。

3. **`scripts/gate_check.py`**
   任何成片交付前必须运行并全部通过（任一项失败即打回）：
   - 成片存在有效视频轨与音频轨，文件大小 > 0；
   - 音画总时长误差 `<= 0.5 秒`；
   - 使用 FFmpeg `silencedetect` 检查，成片中无超过 `3.0 秒` 的异常完全静音段；
   - 使用 FFmpeg `ebur128` 检查，集成响度在 `-16 LUFS` 至 `-12 LUFS` 之间，True Peak `<= -1.0 dBTP`。

---

## 4. 阶段三：三大核心流水线标准作业程序（SOP）

### 流水线 A：有声小说 $\rightarrow$ 视频广播剧（功能 1）
**核心目标**：低成本批量出片——85%～90% 画面走静帧+代码动效，仅高潮/钩子镜头用视频生成；严格**先声后画**。

1. **剧本与资产拆解**：
   - 读取 `input/*.txt`，拆解为 `script.json`，包含：`characters`（外貌描述 + 音色设定）、`scenes`（场景底图描述）、`props`（关键道具）、按场次划分的 `segments`（每段 2~4 分钟，防止长音频后半段偏移），每段内含逐句台词、情绪、拟音/BGM 指令、分镜画面提示词，以及 `hero_shot: true/false` 标记。
   - **配额硬限制**：默认每集 `hero_shot: true` 严禁超过 **3 个**（优先分配给前 3 秒钩子和最高潮冲突），除非用户在指令中显式指定数量。
2. **全局资产查重与补全**：
   - 遍历角色、场景、物品，先查 `assets_library/` 是否已有同名定妆图/参考音色；缺失项调用 **LibTV (Seedream)** 生成并存入全局库，保证跨章节人物脸部与场景一致。
3. **音频先行（定死时间轴）**：
   - 按场次调用 **即梦 CLI (Seed Audio 1.5)** 生成对白、拟音与环境音（传入对应角色参考音色保持一致性），并执行**音频分轨**（拆出人声、音效、配乐）。
   - 调用 `media_ops.py` 的 `probe_media` 读取每段音轨精确毫秒时长，反算并锁定每个分镜画面的精确起止时间，写回 `script.json`。
4. **画面生成（分级控成本）**：
   - **普通分镜**：查缓存 $\rightarrow$ 调用 **LibTV (Seedream)** 生成分镜静帧（引用角色定妆照保持一致性） $\rightarrow$ 交由 `media_ops.py` 渲染 Ken Burns 动效。
   - **`hero_shot` 镜头**：**先暂停并向用户展示待生成动态视频的镜头清单、提示词与预计数量，获得用户明确确认后**，再调用 **LibTV (Seedance 2.5 / Magi 2)**。
5. **人工检查点（默认开启）**：
   - 所有静帧和音轨就绪后暂停，输出本地预览清单。用户如对某张图或某句配音不满意，可直接覆盖对应文件后指示“继续合片”，Agent 跳过已缓存步骤直接进入第 6 步。
6. **混音合片与体检**：
   - 调用 `media_ops.py` 完成音画拼接、BGM 侧链闪避（-12dB）、响度统一（-14 LUFS）及字幕压制 $\rightarrow$ 运行 `gate_check.py` 通过后交付。

---

### 流水线 B：外语视频（韩综 / 日语对话 / 英文访谈 / 日漫）$\rightarrow$ 中文翻配（功能 2）
**核心目标**：保留原片笑声、音效和角色神韵，杜绝中文译文过长导致机关枪语速或音画错位。

1. **探针与切片**：
   - `probe_media` 获取原片规格；按静音间隙或镜头切换将长视频切为 **30~90 秒**片段（避开长段口型漂移及单次时长上限）。
2. **音轨预分离（关键防毁片步骤）**：
   - 先用 **即梦 CLI (Seed Audio 1.5 音频分离)** 将每个切片拆分为：`原人声轨` + `背景环境/笑声/BGM 轨`。**韩综与日漫严禁丢弃原背景笑声与音效轨。**
3. **拉片与说话人分析**：
   - 调用 **`agy -p` (Gemini Neon 4)** 分析切片，输出严格 JSON：每句对白的 `start_sec`、`end_sec`、`duration_sec`、`speaker_id`、`emotion`、`original_text` 及画面上下文。
4. **等时长约束中译（代码强校验）**：
   - 将原句结合语境改写为地道中文口语（韩综重综艺感、日漫重台词情绪、访谈重自然度）。
   - **硬校验公式**：由 Python 检查每句 `len(中文纯字数) / duration_sec` 是否落在 **`3.5 ~ 4.8` 字/秒**（极短叹词除外）。超标句子自动打回重写（最多 2 次）。
5. **按题材路由翻配**：
   - **单/双人清晰英文访谈或安静日语对话**：优先走 **即梦 CLI (Seed Audio 1.5 视频翻译)** 直出保音色中配。
   - **韩综（多人叠音/强花字）或日漫（强情绪戏感）**：走 **即梦 CLI (Seed Audio 1.5 全能配音)**，喂入原角色干声片段做音色参考、按时间戳剧本重配中文人声，再与第 2 步保留的`原背景/笑声/BGM 轨`进行混音。
6. **字幕处理与无缝拼接**：
   - 检测原片底部是否有外语硬字幕；若有，按用户偏好启用底部轻度模糊带或黑边遮罩，再压制新中文字幕 $\rightarrow$ 拼接所有切片 $\rightarrow$ 运行 `gate_check.py`。

---

### 流水线 C：旧视频分析 $\rightarrow$ 提示词 $\rightarrow$ 重配 BGM / 音效（功能 3，推荐首测 MVP）
**核心目标**：最短链路跑通整套本地工具链，用于二创提质或旧片翻新。

1. **原声处理**：用 `media_ops.py` 剥离旧片原音轨（或按需求仅保留旧片人声、丢弃原配乐）。
2. **视觉与节奏拉片**：调用 **`agy -p` (Gemini Neon 4)** 看原片，输出带精确时间戳的 JSON：镜头切点（cuts）、关键物理动作/拟音点（foley events）、情绪曲线（tension/mood curve）及建议音乐风格。
3. **剧本化提示词组装**：将 JSON 映射为 Seed Audio 1.5 偏好的时间轴提示词，显式写明各时间段的音效卡点及“人声处音乐压低、空镜处音乐推高”。
4. **生成与分轨**：调用 **即梦 CLI (Seed Audio 1.5)**（优先传视频参考）生成音频并分轨。若复杂片段中配乐底噪明显，保留其拟音/环境轨，提示用户是否单独替换纯 BGM 轨。
5. **独立质检（Independent Reviewer）**：
   - 先合成临时预览片，**新开一个干净上下文的 `agy -p` 进程**（绝不携带生成历史）同时看画听音，按客观量表打分：卡点是否准确、是否有违和底噪/突兀截断、情绪是否匹配。
   - 若 `verdict == "fail"`，读取 `blocking_issues` 调整提示词重跑（最多 **2 次**）；超过 2 次直接上报人工。
6. **响度统一与交付**：`media_ops.py` 做响度标准化并封装终版 MP4 $\rightarrow$ 运行 `gate_check.py`。

---

## 5. 核心状态与数据契约（简化模板）

### `manifest.json` 最小结构
```json
{
  "project_id": "20261201_demo_01",
  "workflow": "bgm | dub | drama",
  "status": "running | waiting_approval | done | escalated",
  "budget": {
    "max_hero_shots": 3,
    "used_hero_shots": 0
  },
  "cache": {
    "<sha256_cache_key>": {
      "step": "gen_char_01",
      "tool": "libtv.seedream",
      "artifact": "assets_library/characters/hero_a.png",
      "created_at": "2026-12-01T20:00:00Z"
    }
  },
  "attempts": {
    "step_bgm_gen": 1
  },
  "errors": []
}
```

### 独立质检（Independent Reviewer）输出契约
```json
{
  "verdict": "pass | fail | uncertain",
  "score": 8.5,
  "blocking_issues": [],
  "non_blocking_issues": [],
  "recommended_next_step": "accept | revise | human_review"
}
```

---

## 6. Agent 标准开工顺序（收到用户指令后照此执行）

当你收到用户要求“按 `AGENTS.md` 启动或搭建环境”时，严格按以下 4 步推进，**每完成一步向用户汇报简洁结果后再进入下一步**：

1. **Step 1（环境体检与工具装机）**：执行阶段一检查，安装缺失的 `ffmpeg`、即梦 CLI（读其 Skill）及 LibTV 插件/MCP；遇登录授权停下来等用户操作；把实测命令写入 `docs/cli_commands.md`。
2. **Step 2（脚手架与刹车片落盘）**：创建完整目录结构，编写并单元测试 `scripts/cache_guard.py`、`scripts/media_ops.py`、`scripts/gate_check.py` 以及 3 个初始 `skills/*.md` 模板。
3. **Step 3（最小闭环烟雾测试）**：向用户要一段 **15～30 秒的本地测试视频**，先跑通链路最短的 **流水线 C（功能 3：拉片重配 BGM/音效）**，验证 `agy -p`、即梦 CLI、缓存命中、独立质检和 `gate_check.py` 全程无报错。
4. **Step 4（扩展业务）**：烟雾测试通过后，按用户当前最急需的内容，依次投入流水线 B（外语翻配）和流水线 A（小说广播剧）批量生产。