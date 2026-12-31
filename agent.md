# 自研多模态 Agent 微内核平台：架构规格与核心代码蓝图

> **给执行开发 Agent（`agy`）的总指令**
> 本文件是本项目的唯一权威架构蓝图（Single Source of Truth）。你负责按第 7 节的分阶段计划，将本蓝图落地为一个**生产级、纯 Python 3.11+、服务端可部署、插件全解耦**的 Agent 微内核平台。
>
> **开发铁律（严格遵守）：**
> 1. **微内核冻结原则**：`kernel/` 目录严禁写入任何具体模型厂商（Kimi/GLM/Grok/Codex/Neon）或具体多媒体平台（LibTV/即梦/Flova）的硬编码逻辑，所有外部能力一律通过 `Capability` 协议与 `Transport` 插件接入。
> 2. **合规红线**：CLI 传输层只允许调用原版官方二进制（如 `agy -p`、`codex exec`、即梦 CLI）；严禁提取任何 OAuth 凭证或构建第三方模型反代。
> 3. **Harness 自举**：每完成一个阶段，必须编写并运行 `pytest` 单元测试与离线回归评测，全部通过后才能推进下一阶段；禁止通过弱化断言或跳过测试来“骗过”验收。
> 4. **先微内核、后插件、最后业务**：本蓝图阶段 1~3 聚焦搭好微内核、控制面与通用传输底座；具体插件（LibTV/即梦/Flova/Kimi/GLM/Grok）与三条媒体流水线作为外围扩展在阶段 4 挂载。

---

## 1. 系统设计目标与全景架构

### 1.1 六大核心架构目标
1. **100% 对齐 Agent Harness 规范**：内置四层包裹——**Learn**（有界记忆 + 渐进式 Skill 加载）、**Guard**（JSON Schema 校验 + SHA-256 幂等缓存 + 预算配额硬拦截 + 动作白名单 + 人工审批挂起）、**Review**（全新无历史上下文独立质检）、**Score**（全链路 Trace 审计 + 轨迹/结果双层 Eval）。
2. **100 条视频高并发不崩盘**：采用“异步非阻塞挂起（`POLLING`）+ 三级并发隔离（任务槽 100 / 插件级令牌桶限流 / 本地 FFmpeg 计算池）”，配合 PostgreSQL `FOR UPDATE SKIP LOCKED` 队列机制（本地开发可一键切 SQLite-WAL）。
3. **多任务零上下文污染 + 换模型无缝接续**：绝不依赖厂商服务端 Session；所有历史以厂商无关的 `CanonicalMessage` 落库，每次请求由 `ContextCompiler` 按当前选定模型动态编译上下文，支持同一会话随时在 Codex / Neon / Kimi / GLM / Grok 间热切。
4. **万物皆插件 + 运行时热切换与熔断**：以抽象能力（`llm.structured`, `vision.analyze`, `image.generate`, `video.generate`, `audio.generate` 等）解耦业务与厂商；路由配置支持文件监听或 API 原子热更新，在途步骤钉住旧快照，下步立即生效；单插件连续失败自动熔断并降级至备用链。
5. **类 Hermes Agent 的长期记忆与双层心跳**：
   - 有界精选长期记忆（`USER.md` + `MEMORY.md` 字数封顶、会话启动冻结快照、显式 `memory` 工具 + SQL 结构化资产库 + 全文历史检索）。
   - 双层心跳：**会话空闲心跳**（忙时跳过、错拍合并、无事返回 `[SILENT]`、支持活跃窗口）+ **服务端零 Token 数据库看门狗**（定期扫描卡死任务/待审批/熔断恢复，仅命中阈值才唤醒 LLM 或推 Webhook）。
6. **API-First 服务端部署 + 混合边缘算力**：内置 FastAPI 控制面（REST + SSE 实时流），天然承接未来 Web 控制台与监控面板；支持 Docker 一键上云，并预留 `Edge Worker` 反向通道以安全挂载依赖本机登录态的桌面 CLI。

### 1.2 分层架构图

```text
          [ CLI 客户端 ]       [ 未来 Web 控制台 / 监控面板 ]       [ 告警 Webhook ]
                 └──────────────────────────┬──────────────────────────────┘
                                            ▼ (REST + SSE / WebSocket)
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                       Control Plane (FastAPI + asyncio 服务端)                          │
│  ┌──────────────────┐   ┌───────────────────────┐   ┌───────────────────────────────┐  │
│  │ ContextCompiler  │   │  Async Graph Engine   │   │  Dual Heartbeat & Watchdog    │  │
│  │ (标准事件流转译   │   │ (100并发/POLLING挂起/  │   │ (会话空闲心跳 + 零费DB巡检)    │  │
│  │  跨模型无缝接续)  │   │  断点续跑/审批暂停)    │   └───────────────────────────────┘  │
│  └────────┬─────────┘   └───────────┬───────────┘                                      │
│           │                         │                                                  │
│  ┌────────▼─────────────────────────▼───────────────────────────────────────────────┐  │
│  │  Harness Guard & Review (Schema校验 / SHA-256幂等缓存 / 配额硬控 / 独立质检 / Trace) │  │
│  └──────────────────────────────────┬───────────────────────────────────────────────┘  │
│                                     ▼                                                  │
│  ┌──────────────────────────────────────────────────────────────────────────────────┐  │
│  │  Capability Router & Plugin Registry (原子热切换 / 令牌桶限流 / 熔断自动降级)      │  │
│  └───────────┬──────────────────┬──────────────────┬──────────────────┬─────────────┘  │
└──────────────┼──────────────────┼──────────────────┼──────────────────┼────────────────┘
               ▼                  ▼                  ▼                  ▼
       [OpenAI-Compat]      [MCP Client]       [CLI / Edge]       [Custom / Media]
       Kimi / GLM /         LibTV MCP /        Server CLI 或      Flova 私有接口 /
       Grok / 未来LLM       第三方MCP          Mac Edge Worker    受限并发 FFmpeg 池

  存储层: PostgreSQL (生产) / SQLite-WAL (本地开发) + 本地盘/S3对象存储 + USER.md / MEMORY.md
```

---

## 2. 标准仓库目录结构

```text
agent-platform/
├── pyproject.toml                # 依赖管理与 pytest/ruff 配置
├── docker-compose.yml            # 服务端生产编排（API + Worker + Postgres + Redis）
├── Dockerfile
├── kernel/                       # 【冻结微内核】不含任何业务与具体厂商代码
│   ├── __init__.py
│   ├── models.py                 # Pydantic 强类型契约：消息、能力、运行态、审批、评审
│   ├── store.py                  # 存储抽象 + SQLite-WAL / PostgreSQL 实现
│   ├── context.py                # ContextCompiler：零污染隔离 + 跨模型上下文编译
│   ├── memory.py                 # Hermes 式有界记忆 + memory 工具 + session_search
│   ├── skills.py                 # SKILL.md 渐进式三段加载器（Discovery/Activate/Exec）
│   ├── router.py                 # Capability Router：热重载、令牌桶、熔断降级
│   ├── guard.py                  # Harness 拦截链：Schema、SHA-256缓存、配额、Trace
│   ├── graph.py                  # 异步图引擎：100并发、POLLING、审批挂起、有界重试<=2
│   ├── reviewer.py               # 独立干净上下文评审器
│   └── heartbeat.py              # 双层心跳：Session Idle Heartbeat + DB Watchdog
├── transports/                   # 【4套通用插件底座】写一次兼容全生态
│   ├── base.py                   # Provider 抽象基类
│   ├── openai_compat.py          # 兼容 Kimi / GLM / Grok / DeepSeek 等 OpenAI 协议
│   ├── mcp_client.py             # 标准 MCP Client（Streamable HTTP & stdio）
│   ├── cli_runner.py             # 子进程 CLI 与 Remote Edge Worker 代理
│   └── custom_loader.py          # 动态扫描 plugins/custom/ 目录加载私有插件
├── plugins/
│   ├── registry.yaml             # 声明式能力路由、限流与备用降级链（支持热重载）
│   └── custom/                   # 后续按需放置 Flova / 私有接口插件
├── server/
│   ├── app.py                    # FastAPI Control Plane（REST + SSE 实时监控）
│   ├── worker.py                 # 独立后台队列消费者与 Watchdog 启动入口
│   └── edge_agent.py             # 可选：部署在 Mac 上的边缘 CLI 执行代理
├── workflows/                    # 【外围业务】后续挂载小说广播剧/外语翻配/重配BGM
├── skills/                       # 【外围技能】通用 SKILL.md 技能目录
├── evals/                        # 【Harness 评分层】离线结果+轨迹回归评测框架
│   ├── runner.py
│   └── cases/
└── tests/                        # 单元测试与集成测试
```

---

## 3. 数据库 Schema（PostgreSQL 生产版，SQLite-WAL 兼容）

核心 8 张表支撑 100 并发状态机、跨模型对话、幂等缓存、人工审批、全链路可观测性与结构化资产记忆：

```sql
-- 1. 工作流运行实例表（100并发核心状态与队列）
CREATE TABLE IF NOT EXISTS runs (
    run_id          TEXT PRIMARY KEY,
    workflow        TEXT NOT NULL,
    workflow_ver    TEXT NOT NULL DEFAULT 'v1',
    status          TEXT NOT NULL, -- QUEUED | RUNNING | POLLING | WAITING_APPROVAL | DONE | ESCALATED | CANCELLED
    current_node    TEXT,
    priority        INTEGER NOT NULL DEFAULT 50,
    state_json      TEXT NOT NULL DEFAULT '{}',
    budget_json     TEXT NOT NULL DEFAULT '{}',
    poll_meta_json  TEXT,          -- 异步生成任务(如生视频)的 external_task_id 与下次轮询时间
    locked_by       TEXT,          -- 分布式 Worker 锁标识
    locked_at       TEXT,
    last_heartbeat  TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_status_prio ON runs(status, priority DESC, updated_at ASC);

-- 2. 会话表（与具体模型解耦，支持随时换模型）
CREATE TABLE IF NOT EXISTS sessions (
    session_id      TEXT PRIMARY KEY,
    title           TEXT,
    active_model    TEXT NOT NULL, -- 当前路由逻辑名，如 "llm.primary" 或 "kimi.k2"
    frozen_memory   TEXT NOT NULL DEFAULT '', -- 会话启动时冻结的 USER+MEMORY 快照
    summary_text    TEXT NOT NULL DEFAULT '', -- 早期轮次滚动摘要
    active_skills   TEXT NOT NULL DEFAULT '[]',
    last_user_at    TEXT,
    last_beat_at    TEXT,
    is_busy         INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- 3. 标准化跨模型对话事件流（Canonical Transcript）
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL,
    run_id          TEXT,
    role            TEXT NOT NULL, -- system | user | assistant | tool
    content         TEXT NOT NULL,
    tool_calls_json TEXT,
    tool_call_id    TEXT,
    artifacts_json  TEXT,          -- 关联产物文件 URI 列表
    provider_used   TEXT,          -- 本轮实际执行的模型标识
    token_usage     TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id ASC);

-- 4. SHA-256 幂等缓存表（防重跑烧积分）
CREATE TABLE IF NOT EXISTS artifact_cache (
    cache_key       TEXT PRIMARY KEY,
    capability      TEXT NOT NULL,
    provider        TEXT NOT NULL,
    result_json     TEXT NOT NULL,
    artifact_uri    TEXT,
    cost_usd        REAL NOT NULL DEFAULT 0.0,
    created_at      TEXT NOT NULL
);

-- 5. 人工审批队列（高风险操作/高成本视频生成/记忆修改）
CREATE TABLE IF NOT EXISTS approvals (
    approval_id     TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    node_name       TEXT NOT NULL,
    reason          TEXT NOT NULL,
    payload_json    TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | APPROVED | REJECTED
    decision_note   TEXT,
    created_at      TEXT NOT NULL,
    decided_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, created_at ASC);

-- 6. 全链路可观测性事件流（供 SSE 监控面板与 Eval 轨迹评测消费）
CREATE TABLE IF NOT EXISTS traces (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL,
    session_id      TEXT,
    node_name       TEXT,
    event_type      TEXT NOT NULL, -- run_started | route_selected | cache_hit | tool_completed | review_done | circuit_open ...
    provider        TEXT,
    latency_ms      INTEGER,
    cost_usd        REAL DEFAULT 0.0,
    detail_json     TEXT NOT NULL DEFAULT '{}',
    ts              TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traces_run ON traces(run_id, id ASC);

-- 7. 结构化事实与媒体资产库（跨任务复用角色图/音色/场景）
CREATE TABLE IF NOT EXISTS structured_facts (
    namespace       TEXT NOT NULL, -- 如 "assets.characters" | "assets.voices" | "project.meta"
    fact_key        TEXT NOT NULL,
    value_json      TEXT NOT NULL,
    source_run_id   TEXT,
    confidence      REAL NOT NULL DEFAULT 1.0,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (namespace, fact_key)
);

-- 8. 语义记忆审计记录（配合有界 USER.md / MEMORY.md 使用）
CREATE TABLE IF NOT EXISTS memory_audit (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    target_file     TEXT NOT NULL, -- USER.md | MEMORY.md
    action          TEXT NOT NULL, -- add | patch | remove
    diff_summary    TEXT NOT NULL,
    source_session  TEXT,
    ts              TEXT NOT NULL
);
```

---

## 4. 微内核核心代码（可直接落盘）

以下核心代码按 Python 3.11+ 编写，使用 `pydantic>=2.6`、`fastapi`、`pyyaml`、`aiosqlite`（生产切 `asyncpg`）。`agy` 开发时可直接照此落盘并补全对应单元测试。

### 4.1 `pyproject.toml`

```toml
[project]
name = "agent-platform"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.30.0",
    "pydantic>=2.8.0",
    "pyyaml>=6.0.2",
    "httpx>=0.27.0",
    "aiosqlite>=0.20.0",
    "jsonschema>=4.23.0",
]

[project.optional-dependencies]
postgres = ["asyncpg>=0.29.0"]
mcp = ["mcp>=1.2.0"]
dev = ["pytest>=8.3.0", "pytest-asyncio>=0.24.0", "ruff>=0.6.0"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

---

### 4.2 `kernel/models.py`（核心数据契约）

```python
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    POLLING = "POLLING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    DONE = "DONE"
    ESCALATED = "ESCALATED"
    CANCELLED = "CANCELLED"


class CapabilityType(str, Enum):
    LLM_CHAT = "llm.chat"
    LLM_STRUCTURED = "llm.structured"
    VISION_ANALYZE = "vision.analyze"
    IMAGE_GENERATE = "image.generate"
    VIDEO_GENERATE = "video.generate"
    AUDIO_GENERATE = "audio.generate"
    AUDIO_DUB = "audio.dub"
    AUDIO_SEPARATE = "audio.separate"
    MEDIA_PROCESS = "media.process"


class CanonicalMessage(BaseModel):
    """厂商无关的标准化消息结构，保证跨模型切换零上下文丢失。"""
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    artifacts: list[str] = Field(default_factory=list)
    provider_used: str | None = None
    created_at: str = Field(default_factory=utc_now)


class CapabilityRequest(BaseModel):
    capability: CapabilityType
    run_id: str
    node_name: str
    payload: dict[str, Any]
    input_files: list[str] = Field(default_factory=list)
    output_schema: dict[str, Any] | None = None
    preferred_provider: str | None = None  # 允许显式覆写默认路由
    idempotent: bool = True
    artifact_path_field: str | None = None  # 缓存命中时需校验磁盘文件非空的字段名
    quota_bucket: str | None = None         # 如 "hero_video_shots"
    quota_cost: int = 1
    timeout_sec: int = 300


class CapabilityResult(BaseModel):
    status: Literal["completed", "pending_poll"] = "completed"
    provider: str
    data: dict[str, Any] = Field(default_factory=dict)
    artifact_uri: str | None = None
    external_task_id: str | None = None     # 异步生视频/生图任务 ID
    poll_after_sec: int = 10
    cost_usd: float = 0.0
    usage: dict[str, Any] = Field(default_factory=dict)
    cached: bool = False


class ReviewVerdict(BaseModel):
    """独立质检器（Independent Reviewer）强制输出契约。"""
    verdict: Literal["pass", "fail", "uncertain"]
    score: float = Field(ge=0.0, le=10.0)
    blocking_issues: list[str] = Field(default_factory=list)
    non_blocking_issues: list[str] = Field(default_factory=list)
    evidence_checked: list[str] = Field(default_factory=list)
    recommended_next_step: Literal["accept", "revise", "human_review"]


class NodeOutcome(BaseModel):
    next_node: str | None = None
    pause_for_approval: bool = False
    approval_reason: str = ""
    approval_payload: dict[str, Any] = Field(default_factory=dict)
    pending_poll: bool = False
    poll_meta: dict[str, Any] = Field(default_factory=dict)
```

---

### 4.3 `kernel/store.py`（异步存储层：本地 SQLite-WAL 与生产 Postgres 契约）

```python
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, AsyncIterator
import aiosqlite
from kernel.models import CanonicalMessage, RunStatus, utc_now


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    workflow TEXT NOT NULL,
    workflow_ver TEXT NOT NULL DEFAULT 'v1',
    status TEXT NOT NULL,
    current_node TEXT,
    priority INTEGER NOT NULL DEFAULT 50,
    state_json TEXT NOT NULL DEFAULT '{}',
    budget_json TEXT NOT NULL DEFAULT '{}',
    poll_meta_json TEXT,
    locked_by TEXT,
    locked_at TEXT,
    last_heartbeat TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status, priority DESC, updated_at ASC);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    title TEXT,
    active_model TEXT NOT NULL,
    frozen_memory TEXT NOT NULL DEFAULT '',
    summary_text TEXT NOT NULL DEFAULT '',
    active_skills TEXT NOT NULL DEFAULT '[]',
    last_user_at TEXT,
    last_beat_at TEXT,
    is_busy INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    run_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    tool_calls_json TEXT,
    tool_call_id TEXT,
    artifacts_json TEXT,
    provider_used TEXT,
    token_usage TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id ASC);

CREATE TABLE IF NOT EXISTS artifact_cache (
    cache_key TEXT PRIMARY KEY,
    capability TEXT NOT NULL,
    provider TEXT NOT NULL,
    result_json TEXT NOT NULL,
    artifact_uri TEXT,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    decision_note TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    session_id TEXT,
    node_name TEXT,
    event_type TEXT NOT NULL,
    provider TEXT,
    latency_ms INTEGER,
    cost_usd REAL DEFAULT 0.0,
    detail_json TEXT NOT NULL DEFAULT '{}',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traces_run ON traces(run_id, id ASC);

CREATE TABLE IF NOT EXISTS structured_facts (
    namespace TEXT NOT NULL,
    fact_key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source_run_id TEXT,
    confidence REAL NOT NULL DEFAULT 1.0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (namespace, fact_key)
);
"""


class EventBus:
    """进程内 SSE 广播总线（多实例部署时可替换为 Redis Pub/Sub）。"""
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def publish(self, event: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        try:
            while True:
                yield await q.get()
        finally:
            self._subscribers.discard(q)


class StateStore:
    """
    本地开发/中小并发默认走 SQLite-WAL；
    生产 100 并发服务器部署时，同接口派生 PostgresStore，并用
    `SELECT ... FOR UPDATE SKIP LOCKED` 替换 claim_next_run。
    """
    def __init__(self, db_path: str | Path = "data/platform.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.events = EventBus()
        self._write_lock = asyncio.Lock()

    async def init(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA_SQL)
            await db.commit()

    async def create_run(
        self,
        workflow: str,
        entry_node: str,
        initial_state: dict[str, Any],
        budget: dict[str, Any] | None = None,
        priority: int = 50,
        run_id: str | None = None,
    ) -> str:
        rid = run_id or f"run_{uuid.uuid4().hex[:12]}"
        now = utc_now()
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO runs (run_id, workflow, status, current_node, priority,
                                  state_json, budget_json, last_heartbeat, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid, workflow, RunStatus.QUEUED.value, entry_node, priority,
                    json.dumps(initial_state, ensure_ascii=False),
                    json.dumps(budget or {}, ensure_ascii=False),
                    now, now, now,
                ),
            )
            await db.commit()
        await self.emit_trace(rid, "run_queued", detail={"workflow": workflow, "entry_node": entry_node})
        return rid

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
            row = await cur.fetchone()
        if not row:
            return None
        return {
            "run_id": row["run_id"],
            "workflow": row["workflow"],
            "status": row["status"],
            "current_node": row["current_node"],
            "priority": row["priority"],
            "state": json.loads(row["state_json"]),
            "budget": json.loads(row["budget_json"]),
            "poll_meta": json.loads(row["poll_meta_json"]) if row["poll_meta_json"] else None,
            "last_heartbeat": row["last_heartbeat"],
            "updated_at": row["updated_at"],
        }

    async def update_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        current_node: str | None,
        state: dict[str, Any],
        budget: dict[str, Any] | None = None,
        poll_meta: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now()
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                UPDATE runs
                SET status = ?, current_node = ?, state_json = ?,
                    budget_json = COALESCE(?, budget_json),
                    poll_meta_json = ?, last_heartbeat = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (
                    status.value,
                    current_node,
                    json.dumps(state, ensure_ascii=False),
                    json.dumps(budget, ensure_ascii=False) if budget is not None else None,
                    json.dumps(poll_meta, ensure_ascii=False) if poll_meta is not None else None,
                    now, now, run_id,
                ),
            )
            await db.commit()

    async def list_runs(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if status:
                cur = await db.execute(
                    "SELECT run_id, workflow, status, current_node, priority, updated_at "
                    "FROM runs WHERE status = ? ORDER BY priority DESC, updated_at DESC LIMIT ?",
                    (status, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT run_id, workflow, status, current_node, priority, updated_at "
                    "FROM runs ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    # ---------- 缓存 ----------
    async def get_cache(self, cache_key: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM artifact_cache WHERE cache_key = ?", (cache_key,))
            row = await cur.fetchone()
        if not row:
            return None
        return {
            "provider": row["provider"],
            "result": json.loads(row["result_json"]),
            "artifact_uri": row["artifact_uri"],
            "cost_usd": row["cost_usd"],
        }

    async def set_cache(
        self,
        cache_key: str,
        capability: str,
        provider: str,
        result: dict[str, Any],
        artifact_uri: str | None = None,
        cost_usd: float = 0.0,
    ) -> None:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO artifact_cache
                (cache_key, capability, provider, result_json, artifact_uri, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cache_key, capability, provider, json.dumps(result, ensure_ascii=False),
                 artifact_uri, cost_usd, utc_now()),
            )
            await db.commit()

    # ---------- 审批 ----------
    async def create_approval(
        self, run_id: str, node_name: str, reason: str, payload: dict[str, Any]
    ) -> str:
        aid = f"apr_{uuid.uuid4().hex[:10]}"
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO approvals (approval_id, run_id, node_name, reason, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (aid, run_id, node_name, reason, json.dumps(payload, ensure_ascii=False), utc_now()),
            )
            await db.commit()
        await self.emit_trace(run_id, "approval_requested", node_name=node_name, detail={"approval_id": aid, "reason": reason})
        return aid

    async def resolve_approval(self, approval_id: str, approved: bool, note: str = "") -> dict[str, Any] | None:
        status = "APPROVED" if approved else "REJECTED"
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,))
            row = await cur.fetchone()
            if not row:
                return None
            await db.execute(
                "UPDATE approvals SET status = ?, decision_note = ?, decided_at = ? WHERE approval_id = ?",
                (status, note, utc_now(), approval_id),
            )
            await db.commit()
        res = dict(row)
        res["status"] = status
        await self.emit_trace(res["run_id"], "approval_received", node_name=res["node_name"], detail={"approved": approved, "note": note})
        return res

    # ---------- 跨模型会话 ----------
    async def upsert_session(self, session_id: str, active_model: str, frozen_memory: str = "") -> None:
        now = utc_now()
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO sessions (session_id, active_model, frozen_memory, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET active_model=excluded.active_model, updated_at=excluded.updated_at
                """,
                (session_id, active_model, frozen_memory, now, now),
            )
            await db.commit()

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
            row = await cur.fetchone()
        return dict(row) if row else None

    async def append_message(self, session_id: str, msg: CanonicalMessage, run_id: str | None = None) -> None:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO messages (session_id, run_id, role, content, tool_calls_json,
                                      tool_call_id, artifacts_json, provider_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id, run_id, msg.role, msg.content,
                    json.dumps(msg.tool_calls, ensure_ascii=False) if msg.tool_calls else None,
                    msg.tool_call_id,
                    json.dumps(msg.artifacts, ensure_ascii=False),
                    msg.provider_used, msg.created_at,
                ),
            )
            await db.execute("UPDATE sessions SET last_user_at = ?, updated_at = ? WHERE session_id = ?",
                             (utc_now(), utc_now(), session_id))
            await db.commit()

    async def get_recent_messages(self, session_id: str, limit: int = 20) -> list[CanonicalMessage]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            )
            rows = list(reversed(await cur.fetchall()))
        return [
            CanonicalMessage(
                role=r["role"],
                content=r["content"],
                tool_calls=json.loads(r["tool_calls_json"]) if r["tool_calls_json"] else None,
                tool_call_id=r["tool_call_id"],
                artifacts=json.loads(r["artifacts_json"]) if r["artifacts_json"] else [],
                provider_used=r["provider_used"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    # ---------- 事实与可观测性 ----------
    async def put_fact(self, namespace: str, key: str, value: dict[str, Any], run_id: str | None = None) -> None:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO structured_facts (namespace, fact_key, value_json, source_run_id, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (namespace, key, json.dumps(value, ensure_ascii=False), run_id, utc_now()),
            )
            await db.commit()

    async def get_fact(self, namespace: str, key: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT value_json FROM structured_facts WHERE namespace = ? AND fact_key = ?",
                (namespace, key),
            )
            row = await cur.fetchone()
        return json.loads(row[0]) if row else None

    async def emit_trace(
        self,
        run_id: str,
        event_type: str,
        *,
        session_id: str | None = None,
        node_name: str | None = None,
        provider: str | None = None,
        latency_ms: int | None = None,
        cost_usd: float = 0.0,
        detail: dict[str, Any] | None = None,
    ) -> None:
        ts = utc_now()
        payload = {
            "run_id": run_id,
            "session_id": session_id,
            "node_name": node_name,
            "event_type": event_type,
            "provider": provider,
            "latency_ms": latency_ms,
            "cost_usd": cost_usd,
            "detail": detail or {},
            "ts": ts,
        }
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO traces (run_id, session_id, node_name, event_type, provider,
                                    latency_ms, cost_usd, detail_json, ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, session_id, node_name, event_type, provider, latency_ms, cost_usd,
                 json.dumps(detail or {}, ensure_ascii=False), ts),
            )
            await db.commit()
        self.events.publish(payload)
```

---

### 4.4 `kernel/memory.py`（类 Hermes 有界精选长期记忆 + 历史检索）

```python
from __future__ import annotations

from pathlib import Path
from typing import Literal
import aiosqlite


class MemoryLimitError(ValueError):
    pass


class CuratedMemoryManager:
    """
    类 Hermes Agent 有界长期记忆：
    - USER.md   : 用户画像、审美偏好、常用设备与约束（上限 1800 字符）
    - MEMORY.md : 环境事实、踩坑记录、跨项目通用经验（上限 2800 字符）
    会话启动时生成只读快照注入 System Prompt，运行中改写不影响当次前缀缓存命中。
    """
    LIMITS = {"USER.md": 1800, "MEMORY.md": 2800}

    def __init__(self, memory_dir: str | Path = "data/memory", db_path: str | Path = "data/platform.db") -> None:
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path)
        for fname in self.LIMITS:
            p = self.memory_dir / fname
            if not p.exists():
                p.write_text("", encoding="utf-8")

    def read_file(self, target: Literal["USER.md", "MEMORY.md"]) -> str:
        return (self.memory_dir / target).read_text(encoding="utf-8").strip()

    def build_frozen_snapshot(self) -> str:
        user_txt = self.read_file("USER.md")
        mem_txt = self.read_file("MEMORY.md")
        blocks: list[str] = []
        if user_txt:
            blocks.append(f"<user_profile>\n{user_txt}\n</user_profile>")
        if mem_txt:
            blocks.append(f"<long_term_memory>\n{mem_txt}\n</long_term_memory>")
        return "\n\n".join(blocks)

    def apply_edit(
        self,
        target: Literal["USER.md", "MEMORY.md"],
        action: Literal["add", "patch", "remove"],
        content: str,
        old_substring: str | None = None,
    ) -> dict[str, int | str]:
        """暴露给 Agent 的显式 memory 工具：超限时强制要求先合并精简。"""
        current = self.read_file(target)
        limit = self.LIMITS[target]

        if action == "add":
            updated = (current + "\n- " + content.strip()).strip() if current else f"- {content.strip()}"
        elif action == "patch":
            if not old_substring or old_substring not in current:
                raise ValueError(f"未在 {target} 中找到待替换片段")
            updated = current.replace(old_substring, content.strip(), 1)
        elif action == "remove":
            if content not in current:
                raise ValueError(f"未在 {target} 中找到待删除条目")
            updated = "\n".join(line for line in current.splitlines() if content not in line).strip()
        else:
            raise ValueError(f"未知操作: {action}")

        if len(updated) > limit:
            raise MemoryLimitError(
                f"{target} 字数超限 ({len(updated)}/{limit})，请先合并或删除过时条目后再写入。"
            )

        (self.memory_dir / target).write_text(updated + ("\n" if updated else ""), encoding="utf-8")
        return {"file": target, "chars": len(updated), "limit": limit}

    async def session_search(self, keyword: str, limit: int = 8) -> list[dict[str, str]]:
        """跨历史会话关键词召回，补足有界记忆未收录的细节决策。"""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT session_id, role, content, created_at
                FROM messages
                WHERE content LIKE ?
                ORDER BY id DESC LIMIT ?
                """,
                (f"%{keyword}%", limit),
            )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]
```

---

### 4.5 `kernel/context.py`（跨模型无缝接续上下文编译器）

```python
from __future__ import annotations

import json
from typing import Any
from kernel.models import CanonicalMessage


class ContextCompiler:
    """
    将数据库中的厂商无关事件流，按目标模型动态编译为干净、零污染的 Prompt 序列。
    更换底层模型（如 Codex -> Kimi -> Neon -> Grok）时，始终保证上下文完整连贯。
    """
    def __init__(self, max_recent_messages: int = 16, max_chars_budget: int = 48_000) -> None:
        self.max_recent_messages = max_recent_messages
        self.max_chars_budget = max_chars_budget

    def compile(
        self,
        *,
        base_system_prompt: str,
        frozen_memory: str,
        active_skill_docs: list[str],
        structured_task_state: dict[str, Any] | None,
        rolling_summary: str,
        recent_messages: list[CanonicalMessage],
    ) -> list[dict[str, Any]]:
        sys_parts = [base_system_prompt.strip()]
        if frozen_memory:
            sys_parts.append(frozen_memory)
        if active_skill_docs:
            sys_parts.append("<loaded_skills>\n" + "\n---\n".join(active_skill_docs) + "\n</loaded_skills>")
        if structured_task_state:
            # 确定性任务状态显式注入，绝不靠聊天记录去猜任务进度
            state_str = json.dumps(structured_task_state, ensure_ascii=False, indent=2)
            sys_parts.append(f"<current_task_state>\n{state_str}\n</current_task_state>")
        if rolling_summary:
            sys_parts.append(f"<earlier_conversation_summary>\n{rolling_summary}\n</earlier_conversation_summary>")

        compiled: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(sys_parts)}]

        selected = recent_messages[-self.max_recent_messages:]
        used_chars = len(compiled[0]["content"])

        kept_tail: list[dict[str, Any]] = []
        for msg in reversed(selected):
            text = msg.content
            if msg.artifacts:
                text += f"\n[Artifacts: {', '.join(msg.artifacts)}]"
            if used_chars + len(text) > self.max_chars_budget and kept_tail:
                break
            entry: dict[str, Any] = {"role": msg.role, "content": text}
            if msg.tool_calls:
                entry["tool_calls"] = msg.tool_calls
            if msg.tool_call_id:
                entry["tool_call_id"] = msg.tool_call_id
            kept_tail.append(entry)
            used_chars += len(text)

        compiled.extend(reversed(kept_tail))
        return compiled
```

---

### 4.6 `kernel/router.py`（插件热切换 + 令牌桶限流 + 自动熔断降级）

```python
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import yaml
from transports.base import BaseProvider


@dataclass
class CircuitBreaker:
    failure_threshold: int = 3
    cooldown_sec: float = 60.0
    failures: int = 0
    opened_at: float | None = None

    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.monotonic() - self.opened_at >= self.cooldown_sec:
            # 冷却期结束进入半开探测
            self.opened_at = None
            self.failures = 0
            return False
        return True

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> bool:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()
            return True
        return False


@dataclass
class RouterSnapshot:
    version: int
    routes: dict[str, list[str]]               # capability -> [provider_a, provider_b]
    concurrency_limits: dict[str, int]         # provider_name -> max_concurrent_requests
    providers: dict[str, BaseProvider] = field(default_factory=dict)


class CapabilityRouter:
    """
    核心插件路由器：
    1. 原子热切换：修改 registry.yaml 或调用 API 更新路由后，仅替换快照指针；
       在途请求继续使用旧快照，下一节点立刻切到新插件，全程零重启。
    2. 插件级并发限流：不同平台独立 Semaphore（如 LibTV 限 10、即梦限 10、Kimi 限 20）。
    3. 熔断降级：单插件连错 3 次自动跳过，切到备用链路。
    """
    def __init__(self, registry_path: str | Path = "plugins/registry.yaml") -> None:
        self.registry_path = Path(registry_path)
        self._snapshot = RouterSnapshot(version=0, routes={}, concurrency_limits={}, providers={})
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._breakers: dict[str, CircuitBreaker] = {}
        self._provider_registry: dict[str, BaseProvider] = {}

    def register_provider(self, name: str, provider: BaseProvider, max_concurrency: int = 10) -> None:
        self._provider_registry[name] = provider
        self._semaphores.setdefault(name, asyncio.Semaphore(max_concurrency))
        self._breakers.setdefault(name, CircuitBreaker())

    def reload_from_yaml(self) -> int:
        raw = yaml.safe_load(self.registry_path.read_text(encoding="utf-8")) or {}
        routes: dict[str, list[str]] = raw.get("routes", {})
        limits: dict[str, int] = raw.get("concurrency_limits", {})
        for name, lim in limits.items():
            self._semaphores[name] = asyncio.Semaphore(int(lim))
            self._breakers.setdefault(name, CircuitBreaker())

        new_ver = self._snapshot.version + 1
        self._snapshot = RouterSnapshot(
            version=new_ver,
            routes=routes,
            concurrency_limits=limits,
            providers=dict(self._provider_registry),
        )
        return new_ver

    def update_route_hot(self, capability: str, provider_chain: list[str]) -> int:
        """供 Web 控制台 API 实时热切插件链，无需重启服务。"""
        routes = dict(self._snapshot.routes)
        routes[capability] = provider_chain
        new_ver = self._snapshot.version + 1
        self._snapshot = RouterSnapshot(
            version=new_ver,
            routes=routes,
            concurrency_limits=dict(self._snapshot.concurrency_limits),
            providers=dict(self._provider_registry),
        )
        return new_ver

    def get_status(self) -> dict[str, Any]:
        snap = self._snapshot
        return {
            "version": snap.version,
            "routes": snap.routes,
            "providers": {
                name: {
                    "circuit_open": self._breakers[name].is_open(),
                    "failures": self._breakers[name].failures,
                    "limit": snap.concurrency_limits.get(name, 10),
                }
                for name in snap.providers
            },
        }

    def resolve_chain(self, capability: str, preferred: str | None = None) -> tuple[RouterSnapshot, list[str]]:
        snap = self._snapshot
        chain = list(snap.routes.get(capability, []))
        if preferred and preferred in snap.providers:
            chain = [preferred] + [p for p in chain if p != preferred]
        if not chain:
            raise LookupError(f"能力 {capability} 未配置任何可用插件路由")
        return snap, chain

    def get_semaphore(self, provider_name: str) -> asyncio.Semaphore:
        return self._semaphores.setdefault(provider_name, asyncio.Semaphore(10))

    def get_breaker(self, provider_name: str) -> CircuitBreaker:
        return self._breakers.setdefault(provider_name, CircuitBreaker())
```

---

### 4.7 `kernel/guard.py`（Harness 确定性护栏中间件）

```python
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any
from jsonschema import validate as jsonschema_validate
from kernel.models import CapabilityRequest, CapabilityResult
from kernel.router import CapabilityRouter
from kernel.store import StateStore


class QuotaExceededError(RuntimeError):
    pass


class GuardedExecutor:
    """
    所有对外模型/工具调用必须穿过此拦截链：
    配额硬拦截 -> SHA-256幂等缓存 -> 路由器熔断与并发限流 -> 输出Schema强校验 -> Trace审计
    """
    def __init__(self, store: StateStore, router: CapabilityRouter) -> None:
        self.store = store
        self.router = router

    @staticmethod
    def compute_cache_key(req: CapabilityRequest) -> str:
        h = hashlib.sha256()
        h.update(req.capability.value.encode("utf-8"))
        h.update((req.preferred_provider or "auto").encode("utf-8"))
        h.update(json.dumps(req.payload, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        for fp in sorted(req.input_files):
            p = Path(fp)
            if p.exists() and p.is_file():
                h.update(p.read_bytes())
        return h.hexdigest()

    async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any]) -> CapabilityResult:
        # 1. 幂等缓存查重（命中直接零费用返回）
        cache_key = self.compute_cache_key(req) if req.idempotent else None
        if cache_key:
            cached = await self.store.get_cache(cache_key)
            if cached:
                valid_file = True
                if req.artifact_path_field:
                    uri = cached["result"].get(req.artifact_path_field) or cached.get("artifact_uri")
                    valid_file = bool(uri and Path(uri).exists() and Path(uri).stat().st_size > 0)
                if valid_file:
                    await self.store.emit_trace(
                        req.run_id, "cache_hit", node_name=req.node_name,
                        provider=cached["provider"], detail={"cache_key": cache_key[:12]},
                    )
                    return CapabilityResult(
                        status="completed",
                        provider=cached["provider"],
                        data=cached["result"],
                        artifact_uri=cached.get("artifact_uri"),
                        cost_usd=0.0,
                        cached=True,
                    )

        # 2. 配额硬拦截（仅在未命中缓存、即将真正消耗算力时扣减）
        if req.quota_bucket:
            limits = budget_state.setdefault("limits", {})
            used = budget_state.setdefault("used", {})
            max_allowed = limits.get(req.quota_bucket)
            cur = int(used.get(req.quota_bucket, 0))
            if max_allowed is not None and cur + req.quota_cost > int(max_allowed):
                await self.store.emit_trace(
                    req.run_id, "quota_blocked", node_name=req.node_name,
                    detail={"bucket": req.quota_bucket, "used": cur, "limit": max_allowed},
                )
                raise QuotaExceededError(f"配额超限: {req.quota_bucket} ({cur}/{max_allowed})")

        # 3. 路由解析 + 熔断降级链执行
        snap, chain = self.router.resolve_chain(req.capability.value, req.preferred_provider)
        errors: list[str] = []

        for provider_name in chain:
            breaker = self.router.get_breaker(provider_name)
            if breaker.is_open():
                errors.append(f"{provider_name}: circuit_open")
                continue

            provider = snap.providers.get(provider_name)
            if not provider:
                errors.append(f"{provider_name}: not_registered")
                continue

            sem = self.router.get_semaphore(provider_name)
            t0 = time.monotonic()
            try:
                async with sem:
                    result = await provider.invoke(req)

                # 4. 确定性输出 Schema 强校验
                if result.status == "completed" and req.output_schema:
                    jsonschema_validate(instance=result.data, schema=req.output_schema)

                breaker.record_success()
                latency_ms = int((time.monotonic() - t0) * 1000)

                if req.quota_bucket:
                    used = budget_state.setdefault("used", {})
                    used[req.quota_bucket] = int(used.get(req.quota_bucket, 0)) + req.quota_cost

                if cache_key and result.status == "completed":
                    await self.store.set_cache(
                        cache_key, req.capability.value, provider_name,
                        result.data, result.artifact_uri, result.cost_usd,
                    )

                await self.store.emit_trace(
                    req.run_id, "tool_completed", node_name=req.node_name,
                    provider=provider_name, latency_ms=latency_ms, cost_usd=result.cost_usd,
                    detail={"status": result.status, "router_ver": snap.version},
                )
                return result
            except Exception as exc:
                tripped = breaker.record_failure()
                errors.append(f"{provider_name}: {type(exc).__name__}({exc})")
                await self.store.emit_trace(
                    req.run_id, "provider_failed", node_name=req.node_name,
                    provider=provider_name, detail={"error": str(exc), "circuit_tripped": tripped},
                )

        raise RuntimeError(f"能力 {req.capability.value} 全部候选插件失败: {'; '.join(errors)}")
```

---

### 4.8 `kernel/graph.py`（100 并发异步图引擎 + 挂起唤醒 + 有界重试）

```python
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from kernel.guard import GuardedExecutor, QuotaExceededError
from kernel.models import NodeOutcome, RunStatus
from kernel.store import StateStore


@dataclass
class ExecutionContext:
    run_id: str
    workflow: str
    state: dict[str, Any]
    budget: dict[str, Any]
    store: StateStore
    executor: GuardedExecutor


NodeHandler = Callable[[ExecutionContext], Awaitable[NodeOutcome]]


class WorkflowGraph:
    def __init__(self, name: str, entry_node: str, max_retries: int = 2) -> None:
        self.name = name
        self.entry_node = entry_node
        self.max_retries = max_retries
        self.nodes: dict[str, NodeHandler] = {}

    def node(self, name: str) -> Callable[[NodeHandler], NodeHandler]:
        def decorator(fn: NodeHandler) -> NodeHandler:
            self.nodes[name] = fn
            return fn
        return decorator


class GraphScheduler:
    """支持最多 100 条视频任务并发调度、异步 POLLING 释放协程与人工审批暂停。"""
    def __init__(self, store: StateStore, executor: GuardedExecutor, max_active_runs: int = 100) -> None:
        self.store = store
        self.executor = executor
        self.graphs: dict[str, WorkflowGraph] = {}
        self._run_sem = asyncio.Semaphore(max_active_runs)
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}

    def register_graph(self, graph: WorkflowGraph) -> None:
        self.graphs[graph.name] = graph

    def submit_background(self, run_id: str) -> None:
        if run_id in self._active_tasks and not self._active_tasks[run_id].done():
            return
        task = asyncio.create_task(self._drive_run(run_id))
        self._active_tasks[run_id] = task
        task.add_done_callback(lambda _: self._active_tasks.pop(run_id, None))

    async def _drive_run(self, run_id: str) -> None:
        async with self._run_sem:
            record = await self.store.get_run(run_id)
            if not record:
                return
            graph = self.graphs[record["workflow"]]
            ctx = ExecutionContext(
                run_id=run_id,
                workflow=record["workflow"],
                state=record["state"],
                budget=record["budget"],
                store=self.store,
                executor=self.executor,
            )
            current = record["current_node"]
            await self.store.update_run(run_id, status=RunStatus.RUNNING, current_node=current,
                                        state=ctx.state, budget=ctx.budget)

            while current is not None:
                handler = graph.nodes[current]
                outcome: NodeOutcome | None = None
                last_err: str | None = None

                for attempt in range(1, graph.max_retries + 1):
                    await self.store.emit_trace(run_id, "node_start", node_name=current, detail={"attempt": attempt})
                    try:
                        outcome = await handler(ctx)
                        break
                    except QuotaExceededError as exc:
                        last_err = str(exc)
                        break  # 预算/配额超限禁止重试，直接升级人工
                    except Exception as exc:
                        last_err = f"{type(exc).__name__}: {exc}"
                        await self.store.emit_trace(
                            run_id, "node_error", node_name=current,
                            detail={"attempt": attempt, "error": last_err},
                        )

                if outcome is None:
                    ctx.state["last_error"] = {"node": current, "error": last_err}
                    await self.store.update_run(run_id, status=RunStatus.ESCALATED, current_node=current,
                                                state=ctx.state, budget=ctx.budget)
                    await self.store.emit_trace(run_id, "run_escalated", node_name=current, detail={"error": last_err})
                    return

                # 情况 A：需要人工审批 -> 落盘挂起，释放并发槽
                if outcome.pause_for_approval:
                    await self.store.create_approval(run_id, current, outcome.approval_reason, outcome.approval_payload)
                    await self.store.update_run(run_id, status=RunStatus.WAITING_APPROVAL,
                                                current_node=outcome.next_node, state=ctx.state, budget=ctx.budget)
                    return

                # 情况 B：异步耗时任务(如生视频) -> 进入 POLLING，立刻释放协程，由 Watchdog 唤醒
                if outcome.pending_poll:
                    await self.store.update_run(run_id, status=RunStatus.POLLING, current_node=current,
                                                state=ctx.state, budget=ctx.budget, poll_meta=outcome.poll_meta)
                    return

                current = outcome.next_node
                await self.store.update_run(run_id, status=RunStatus.RUNNING, current_node=current,
                                            state=ctx.state, budget=ctx.budget)

            await self.store.update_run(run_id, status=RunStatus.DONE, current_node=None,
                                        state=ctx.state, budget=ctx.budget)
            await self.store.emit_trace(run_id, "run_completed")
```

---

### 4.9 `kernel/reviewer.py`（独立干净上下文质检器）

```python
from __future__ import annotations

from typing import Any
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType, ReviewVerdict

REVIEW_SCHEMA = ReviewVerdict.model_json_schema()


class IndependentReviewer:
    """
    严格遵守 Harness Layer 3：
    绝不复用生成者上下文，强制发起全新隔离请求，按量表产出阻塞缺陷。
    """
    def __init__(self, executor: GuardedExecutor) -> None:
        self.executor = executor

    async def review(
        self,
        *,
        run_id: str,
        node_name: str,
        task_goal: str,
        acceptance_criteria: list[str],
        artifact_files: list[str],
        evidence_summary: dict[str, Any],
        budget_state: dict[str, Any],
        preferred_provider: str | None = None,
    ) -> ReviewVerdict:
        prompt = (
            "你是独立质检评审员。你未参与产物生成，禁止为上游结果辩护，也禁止静默修补缺陷。\n"
            f"原始目标：{task_goal}\n"
            f"验收标准：{acceptance_criteria}\n"
            f"上游证据摘要：{evidence_summary}\n"
            "请逐条核对验收标准并严格按 JSON Schema 返回评审结论。"
        )
        cap = CapabilityType.VISION_ANALYZE if artifact_files else CapabilityType.LLM_STRUCTURED
        req = CapabilityRequest(
            capability=cap,
            run_id=run_id,
            node_name=f"{node_name}.review",
            payload={"prompt": prompt, "fresh_context": True},
            input_files=artifact_files,
            output_schema=REVIEW_SCHEMA,
            preferred_provider=preferred_provider,
            idempotent=False,
        )
        res = await self.executor.execute(req, budget_state)
        return ReviewVerdict.model_validate(res.data)
```

---

### 4.10 `kernel/heartbeat.py`（双层心跳：会话空闲心跳 + 服务端零 Token 看门狗）

```python
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Callable, Awaitable
from kernel.graph import GraphScheduler
from kernel.models import RunStatus
from kernel.store import StateStore


class DualHeartbeatService:
    """
    双层心跳引擎：
    1. Daemon Watchdog（每 30 秒，0 Token 消耗）：
       - 巡检 QUEUED 任务派发
       - 巡检 POLLING 中的异步生视频任务是否完成并唤醒
       - 告警卡死超过 10 分钟的 RUNNING 任务与积压审批
    2. Session Idle Heartbeat（类 Hermes，最低间隔 60 秒）：
       - 仅在活跃时段窗口且会话空闲时触发
       - 若无事项需汇报则模型返回 [SILENT] 静默吞掉，绝不打扰用户
    """
    def __init__(
        self,
        store: StateStore,
        scheduler: GraphScheduler,
        poll_checker: Callable[[dict], Awaitable[bool]],
        alert_hook: Callable[[str, dict], Awaitable[None]],
        watchdog_interval_sec: int = 30,
        stale_threshold_sec: int = 600,
    ) -> None:
        self.store = store
        self.scheduler = scheduler
        self.poll_checker = poll_checker
        self.alert_hook = alert_hook
        self.watchdog_interval_sec = watchdog_interval_sec
        self.stale_threshold_sec = stale_threshold_sec
        self._stop = asyncio.Event()

    async def start(self) -> None:
        while not self._stop.is_set():
            try:
                await self._watchdog_tick()
            except Exception as exc:
                await self.alert_hook("watchdog_error", {"error": str(exc)})
            await asyncio.sleep(self.watchdog_interval_sec)

    def stop(self) -> None:
        self._stop.set()

    async def _watchdog_tick(self) -> None:
        # 1. 拉起排队中的任务（最多补齐 100 并发槽）
        queued = await self.store.list_runs(status=RunStatus.QUEUED.value, limit=100)
        for item in queued:
            self.scheduler.submit_background(item["run_id"])

        # 2. 巡检异步轮询中的视频/音频外部任务
        polling = await self.store.list_runs(status=RunStatus.POLLING.value, limit=100)
        for item in polling:
            full = await self.store.get_run(item["run_id"])
            if full and full.get("poll_meta"):
                ready = await self.poll_checker(full)
                if ready:
                    self.scheduler.submit_background(full["run_id"])

        # 3. 零 Token 卡死检测
        running = await self.store.list_runs(status=RunStatus.RUNNING.value, limit=100)
        now = datetime.now(timezone.utc)
        for item in running:
            updated = datetime.fromisoformat(item["updated_at"])
            if (now - updated).total_seconds() > self.stale_threshold_sec:
                await self.alert_hook("stale_run_detected", {
                    "run_id": item["run_id"],
                    "node": item["current_node"],
                    "silent_sec": int((now - updated).total_seconds()),
                })
```

---

## 5. 通用传输底座、热切配置与服务端控制面

### 5.1 `transports/base.py`（所有插件的唯一抽象接口）

```python
from __future__ import annotations

from abc import ABC, abstractmethod
from kernel.models import CapabilityRequest, CapabilityResult


class BaseProvider(ABC):
    """
    4 类通用底座均继承此接口：
    - OpenAICompatProvider : 通吃 Kimi / GLM / Grok / DeepSeek 等
    - McpClientProvider    : 通吃 LibTV Remote MCP 及标准 MCP Server
    - CliSubprocessProvider: 通吃本地/Edge 的 agy -p / codex exec / 即梦 CLI
    - CustomHttpProvider   : 接 Flova 等自定义平台
    """
    name: str

    @abstractmethod
    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        raise NotImplementedError

    async def poll_status(self, external_task_id: str) -> CapabilityResult | None:
        """异步任务（如生视频）状态查询钩子，默认同步工具无需覆写。"""
        return None
```

### 5.2 `plugins/registry.yaml`（声明式热切换配置）

```yaml
# 修改本文件后调用 POST /api/v1/plugins/reload 即可原子热更新，不中断在途任务
routes:
  llm.structured:
    - codex.local
    - kimi.k2
    - glm.4
  llm.chat:
    - kimi.k2
    - grok.3
    - codex.local
  vision.analyze:
    - agy.neon4
  image.generate:
    - libtv.seedream
    - flova.image
  video.generate:
    - libtv.seedance25
    - libtv.magi2
  audio.generate:
    - jimeng.seed_audio_15
  audio.dub:
    - jimeng.seed_audio_15
  audio.separate:
    - jimeng.seed_audio_15

concurrency_limits:
  codex.local: 4
  agy.neon4: 4
  kimi.k2: 20
  glm.4: 20
  grok.3: 15
  libtv.seedream: 10
  libtv.seedance25: 5
  jimeng.seed_audio_15: 8
```

### 5.3 `server/app.py`（预留 Web 控制台与监控面板的 FastAPI 控制面）

```python
from __future__ import annotations

import json
from typing import Any
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from kernel.graph import GraphScheduler
from kernel.guard import GuardedExecutor
from kernel.memory import CuratedMemoryManager
from kernel.models import RunStatus
from kernel.router import CapabilityRouter
from kernel.store import StateStore

app = FastAPI(title="Self-Hosted Agent Control Plane", version="0.1.0")

store = StateStore()
router = CapabilityRouter()
executor = GuardedExecutor(store, router)
scheduler = GraphScheduler(store, executor, max_active_runs=100)
memory = CuratedMemoryManager()


class SubmitRunReq(BaseModel):
    workflow: str
    initial_state: dict[str, Any]
    budget: dict[str, Any] = {"limits": {"hero_video_shots": 3}}
    priority: int = 50


class ApprovalDecisionReq(BaseModel):
    approved: bool
    note: str = ""


class HotRouteReq(BaseModel):
    capability: str
    provider_chain: list[str]


class SwitchModelReq(BaseModel):
    active_model: str


@app.on_event("startup")
async def on_startup() -> None:
    await store.init()
    if router.registry_path.exists():
        router.reload_from_yaml()


@app.get("/api/v1/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "router": router.get_status()}


@app.post("/api/v1/runs")
async def submit_run(req: SubmitRunReq) -> dict[str, str]:
    if req.workflow not in scheduler.graphs:
        raise HTTPException(404, f"未注册的工作流: {req.workflow}")
    graph = scheduler.graphs[req.workflow]
    run_id = await store.create_run(
        req.workflow, graph.entry_node, req.initial_state, req.budget, req.priority
    )
    scheduler.submit_background(run_id)
    return {"run_id": run_id, "status": "QUEUED"}


@app.get("/api/v1/runs")
async def list_runs(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    return await store.list_runs(status=status, limit=limit)


@app.get("/api/v1/runs/{run_id}")
async def get_run(run_id: str) -> dict[str, Any]:
    rec = await store.get_run(run_id)
    if not rec:
        raise HTTPException(404, "run_id 不存在")
    return rec


@app.post("/api/v1/approvals/{approval_id}")
async def decide_approval(approval_id: str, req: ApprovalDecisionReq) -> dict[str, Any]:
    res = await store.resolve_approval(approval_id, req.approved, req.note)
    if not res:
        raise HTTPException(404, "approval_id 不存在")
    run_id = res["run_id"]
    rec = await store.get_run(run_id)
    if rec and req.approved:
        scheduler.submit_background(run_id)
    elif rec and not req.approved:
        await store.update_run(run_id, status=RunStatus.CANCELLED, current_node=rec["current_node"],
                               state=rec["state"], budget=rec["budget"])
    return res


@app.post("/api/v1/plugins/reload")
async def reload_plugins() -> dict[str, Any]:
    ver = router.reload_from_yaml()
    return {"reloaded": True, "router_version": ver}


@app.patch("/api/v1/plugins/routing")
async def patch_routing(req: HotRouteReq) -> dict[str, Any]:
    ver = router.update_route_hot(req.capability, req.provider_chain)
    return {"router_version": ver, "routes": router.get_status()["routes"]}


@app.patch("/api/v1/sessions/{session_id}/model")
async def switch_session_model(session_id: str, req: SwitchModelReq) -> dict[str, str]:
    """跨模型对话无缝热切换接口。"""
    sess = await store.get_session(session_id)
    frozen = sess["frozen_memory"] if sess else memory.build_frozen_snapshot()
    await store.upsert_session(session_id, req.active_model, frozen)
    return {"session_id": session_id, "active_model": req.active_model}


@app.get("/api/v1/events/stream")
async def stream_events() -> StreamingResponse:
    """Web 监控面板实时日志与进度流（SSE）。"""
    async def event_gen():
        async for ev in store.events.subscribe():
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(event_gen(), media_type="text/event-stream")
```

### 5.4 `docker-compose.yml`（服务端生产编排骨架）

```yaml
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: agent_platform
      POSTGRES_USER: agent
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-changeme}
    volumes:
      - pg_data:/var/lib/postgresql/data
    restart: unless-stopped

  api:
    build: .
    command: uvicorn server.app:app --host 0.0.0.0 --port 8080
    environment:
      DATABASE_URL: postgresql://agent:${POSTGRES_PASSWORD:-changeme}@postgres:5432/agent_platform
      MEDIA_MAX_WORKERS: "4"
    volumes:
      - ./plugins:/app/plugins
      - ./skills:/app/skills
      - ./data:/app/data
    ports:
      - "8080:8080"
    depends_on:
      - postgres
    restart: unless-stopped

volumes:
  pg_data:
```

---

## 6. 远程边缘算力协议（解决桌面 CLI 上服务器的混合部署）

若核心服务部署在 Linux 服务器，但部分 CLI（如 `agy -p`、`codex exec` 或桌面扫码版工具）运行在家用 Mac 上：
- `transports/cli_runner.py` 需同时支持两种执行模式：
  1. `mode: local`：直接 `asyncio.create_subprocess_exec` 在本机运行。
  2. `mode: edge`：将命令参数、输入文件临时下载链接与 Schema 通过带鉴权 Token 的 WebSocket 发给 Mac 上常驻的 `server/edge_agent.py`，执行完回传标准 JSON 与产物。
- **对上层完全透明**：`CapabilityRouter` 和业务工作流无需关心插件跑在服务器还是 Mac Edge 上，未来切换全云端 API 只需改一行 `plugins/registry.yaml`。

---

## 7. 给 `agy` 的分阶段开发与验收计划

开发必须严格按以下 4 个阶段推进，**每阶段必须全部通过 `pytest` 并输出验收报告后再进入下一阶段**：

### Phase 1：微内核落盘与 Harness 自测（零外部 API 依赖）
- **交付内容**：
  - 按第 2、4 节创建 `pyproject.toml` 与完整 `kernel/` 模块（补齐 `kernel/skills.py` 三段渐进式加载器）。
  - 编写 Mock Provider（模拟成功、超时、Schema 错误、异步 `POLLING`、持续报错触发熔断）。
- **必须通过的 `pytest` 验收项**：
  1. **100 并发压测**：使用 Mock Provider 并发提交 100 条包含 `POLLING` 挂起与唤醒的图任务，全部达到 `DONE`，零数据库锁死、零任务上下文交叉污染。
  2. **幂等缓存与配额门控**：相同参数重跑第 2 次 100% 命中缓存（Mock 调用次数为 1）；超出 `hero_video_shots` 上限时立刻抛出 `QuotaExceededError` 且不重试。
  3. **审批断点与有界重试**：节点暂停进入 `WAITING_APPROVAL`，审批后无缝从下一节点恢复；节点连续失败 2 次自动标为 `ESCALATED` 停止。
  4. **热切与熔断**：主插件连错 3 次自动熔断并切到备用插件；运行时调用 `update_route_hot` 热切路由后立即生效。
  5. **跨模型上下文编译与有界记忆**：验证 `ContextCompiler` 输出规范与 `USER.md`/`MEMORY.md` 超限拦截、`session_search` 召回正常。

### Phase 2：4 套通用传输底座与控制面 API
- **交付内容**：
  - 实现 `transports/openai_compat.py`（支持 Kimi/GLM/Grok 统一配置与流式/结构化输出）。
  - 实现 `transports/mcp_client.py`（支持 Streamable HTTP 与 stdio MCP 工具发现与调用）。
  - 实现 `transports/cli_runner.py`（内置 `agy -p` 防坑校验：`exit_code==0` + `denied_actions==[]` + `structured_output!=null`，以及 `codex exec --ephemeral -s read-only -a never`）。
  - 实现 `transports/custom_loader.py`（自动扫描 `plugins/custom/` 目录）。
  - 完善 `server/app.py`、`server/worker.py` 与 `kernel/store.py` 的 `PostgresStore`（基于 `asyncpg` + `FOR UPDATE SKIP LOCKED`）。
- **验收标准**：通过 FastAPI `TestClient` 测通全部 REST 与 SSE 接口；Docker Compose 在本地可拉起健康检查通过。

### Phase 3：离线 Eval 评测框架与双层心跳集成
- **交付内容**：
  - 实现 `evals/runner.py`：支持基于固定用例集同时校验**最终结果（Outcome）**与**工具调用轨迹（Trajectory）**，并输出多次重复运行的通过率、平均耗时与成本报告。
  - 将 `DualHeartbeatService` 接入 `server/worker.py`，实现会话空闲心跳（含 `[SILENT]` 过滤与活跃时段窗口）和数据库看门狗 Webhook 告警。
- **验收标准**：`evals/runner.py` 在 10 条标准 Mock 回归用例（含正常、越界、故障降级、审批拒绝、提示词注入拦截）上达到 100% 通过率。

### Phase 4：按需挂载真实插件与业务工作流（独立外围扩展）
- **交付内容**（由用户确认插件清单后逐个挂载，不修改 `kernel/`）：
  - 挂载 Kimi / GLM / Grok（纯 `plugins/registry.yaml` 配置）
  - 挂载 LibTV Remote MCP（`https://mcp.liblib.tv/mcp`）
  - 挂载即梦 CLI（Seed Audio 1.5）、Flova 自定义插件、本地 FFmpeg 进程池与交付体检门
  - 落地三条业务流水线：`workflows/bgm_graph.py` $\rightarrow$ `workflows/dub_graph.py` $\rightarrow$ `workflows/drama_graph.py`
Fcircle 闭环任务的 Studio 列表和详情用 task_origin(..., display=True) 读取已核验相册归属。生成、导出命名与历史来源始终使用原任务。禁止用当前 USB 通道或地区猜测旧片归属。
