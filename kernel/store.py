from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

from kernel.models import CanonicalMessage, RunStatus, utc_now

_UNSET: Any = object()


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA busy_timeout=30000;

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
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, created_at ASC);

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

CREATE TABLE IF NOT EXISTS memory_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_file TEXT NOT NULL,
    action TEXT NOT NULL,
    diff_summary TEXT NOT NULL,
    source_session TEXT,
    ts TEXT NOT NULL
);
"""


class EventBus:
    """进程内 SSE 广播总线（多实例部署时可替换为分布式 Pub/Sub）。"""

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
    生产高并发服务器部署时，同接口派生 PostgresStore，并用
    `SELECT ... FOR UPDATE SKIP LOCKED` 替换 claim_next_run。
    """

    def __init__(self, db_path: str | Path = "data/platform.db", timeout: float = 30.0) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.events = EventBus()
        self._write_lock = asyncio.Lock()

    def _connect(self) -> aiosqlite.Connection:
        return aiosqlite.connect(self.db_path, timeout=self.timeout)

    async def init(self) -> None:
        async with self._write_lock, self._connect() as db:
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
        *,
        planned_only: bool = False,
    ) -> str:
        rid = run_id or f"run_{uuid.uuid4().hex[:12]}"
        now = utc_now()
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT INTO runs (run_id, workflow, status, current_node, priority,
                                  state_json, budget_json, last_heartbeat, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    workflow,
                    RunStatus.DONE.value if planned_only else RunStatus.QUEUED.value,
                    None if planned_only else entry_node,
                    priority,
                    json.dumps(initial_state, ensure_ascii=False),
                    json.dumps(budget or {}, ensure_ascii=False),
                    now,
                    now,
                    now,
                ),
            )
            await db.commit()
        await self.emit_trace(rid, "plan_ready" if planned_only else "run_queued",
                              detail={"workflow": workflow, "entry_node": entry_node})
        return rid

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
            row = await cur.fetchone()
        if not row:
            return None
        return self._decode_run(row)

    @asynccontextmanager
    async def edit_run_state(
        self,
        run_id: str,
        *,
        fact_namespace: str | None = None,
        before_commit: Callable[[], None] | None = None,
    ) -> AsyncIterator[tuple[dict | None, dict | None]]:
        """Read, validate and mutate one run under a single SQLite write transaction.

        With a namespace only the run's fact is writable, leaving imported runs
        intact. Keep the body short and do all media processing before entering.
        """
        async with self._write_lock, self._connect() as db:
            db.row_factory = aiosqlite.Row
            # The asyncio lock does not serialize other processes or store instances.
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
            row = await cursor.fetchone()
            if row is None:
                yield None, None
                return
            record = self._decode_run(row)
            fact = None
            if fact_namespace is not None:
                cursor = await db.execute(
                    "SELECT value_json FROM structured_facts WHERE namespace = ? AND fact_key = ?",
                    (fact_namespace, run_id),
                )
                existing = await cursor.fetchone()
                fact = json.loads(existing["value_json"]) if existing else {}

            yield record, fact

            now = utc_now()
            if fact_namespace is None:
                await db.execute(
                    "UPDATE runs SET state_json = ?, last_heartbeat = ?, updated_at = ? WHERE run_id = ?",
                    (json.dumps(record["state"], ensure_ascii=False), now, now, run_id),
                )
                record.update(last_heartbeat=now, updated_at=now)
            else:
                await db.execute(
                    """INSERT INTO structured_facts (namespace, fact_key, value_json, updated_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT (namespace, fact_key) DO UPDATE
                       SET value_json = excluded.value_json, updated_at = excluded.updated_at""",
                    (fact_namespace, run_id, json.dumps(fact, ensure_ascii=False), now),
                )
            # Cancellation of an aiosqlite await cannot stop an enqueued COMMIT.
            if before_commit is not None:
                before_commit()
            await db.commit()

    @staticmethod
    def _decode_run(row: aiosqlite.Row) -> dict[str, Any]:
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

    async def workflow_page(
        self, workflow: str, *, limit: int, offset: int = 0, hidden_flag: str | None = None,
    ) -> list[dict[str, Any]]:
        """Page visible records in stable creation order, irrespective of progress updates."""
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT * FROM runs WHERE workflow = ?
                AND COALESCE(json_extract(state_json, ?), 0) = 0
                ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?
                """,
                (workflow, f"$.{hidden_flag}" if hidden_flag else None, limit, offset),
            )
            return [self._decode_run(row) | {"created_at": row["created_at"]} for row in await cur.fetchall()]

    async def update_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        current_node: str | None,
        state: dict[str, Any],
        budget: dict[str, Any] | None = None,
        poll_meta: Any = _UNSET,
    ) -> None:
        now = utc_now()
        async with self._write_lock, self._connect() as db:
            if poll_meta is _UNSET:
                await db.execute(
                    """
                    UPDATE runs
                    SET status = ?, current_node = ?, state_json = ?,
                        budget_json = COALESCE(?, budget_json),
                        last_heartbeat = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (
                        status.value,
                        current_node,
                        json.dumps(state, ensure_ascii=False),
                        json.dumps(budget, ensure_ascii=False) if budget is not None else None,
                        now,
                        now,
                        run_id,
                    ),
                )
            else:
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
                        now,
                        now,
                        run_id,
                    ),
                )
            await db.commit()

    async def list_runs(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if status:
                cur = await db.execute(
                    "SELECT run_id, workflow, status, current_node, priority, created_at, updated_at "
                    "FROM runs WHERE status = ? ORDER BY priority DESC, updated_at DESC LIMIT ?",
                    (status, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT run_id, workflow, status, current_node, priority, created_at, updated_at "
                    "FROM runs ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def delete_run(self, run_id: str) -> bool:
        async with self._write_lock, self._connect() as db:
            cur = await db.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
            await db.execute("DELETE FROM traces WHERE run_id = ?", (run_id,))
            await db.execute("DELETE FROM approvals WHERE run_id = ?", (run_id,))
            await db.commit()
            return (cur.rowcount or 0) > 0

    # ---------- 缓存 ----------
    async def get_cache(self, cache_key: str) -> dict[str, Any] | None:
        async with self._connect() as db:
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
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO artifact_cache
                (cache_key, capability, provider, result_json, artifact_uri, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cache_key,
                    capability,
                    provider,
                    json.dumps(result, ensure_ascii=False),
                    artifact_uri,
                    cost_usd,
                    utc_now(),
                ),
            )
            await db.commit()

    # ---------- 审批 ----------
    async def create_approval(
        self, run_id: str, node_name: str, reason: str, payload: dict[str, Any]
    ) -> str:
        aid = f"apr_{uuid.uuid4().hex[:10]}"
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT INTO approvals (approval_id, run_id, node_name, reason, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (aid, run_id, node_name, reason, json.dumps(payload, ensure_ascii=False), utc_now()),
            )
            await db.commit()
        await self.emit_trace(
            run_id,
            "approval_requested",
            node_name=node_name,
            detail={"approval_id": aid, "reason": reason},
        )
        return aid

    async def list_approvals(self, status: str | None = "PENDING", limit: int = 100) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if status:
                cur = await db.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY created_at ASC LIMIT ?",
                    (status, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def resolve_approval(self, approval_id: str, approved: bool, note: str = "") -> dict[str, Any] | None:
        status = "APPROVED" if approved else "REJECTED"
        async with self._write_lock, self._connect() as db:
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
        await self.emit_trace(
            res["run_id"],
            "approval_received",
            node_name=res["node_name"],
            detail={"approved": approved, "note": note},
        )
        return res

    # ---------- 跨模型会话 ----------
    async def upsert_session(self, session_id: str, active_model: str, frozen_memory: str = "") -> None:
        now = utc_now()
        async with self._write_lock, self._connect() as db:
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
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
            row = await cur.fetchone()
        return dict(row) if row else None

    async def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,))
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def set_session_busy(self, session_id: str, busy: bool) -> None:
        async with self._write_lock, self._connect() as db:
            await db.execute(
                "UPDATE sessions SET is_busy = ?, updated_at = ? WHERE session_id = ?",
                (1 if busy else 0, utc_now(), session_id),
            )
            await db.commit()

    async def mark_session_beat(self, session_id: str, beat_at: str | None = None) -> None:
        now = beat_at or utc_now()
        async with self._write_lock, self._connect() as db:
            await db.execute(
                "UPDATE sessions SET last_beat_at = ?, updated_at = ? WHERE session_id = ?",
                (now, now, session_id),
            )
            await db.commit()

    async def append_message(self, session_id: str, msg: CanonicalMessage, run_id: str | None = None) -> None:
        now = utc_now()
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT INTO messages (session_id, run_id, role, content, tool_calls_json,
                                      tool_call_id, artifacts_json, provider_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    run_id,
                    msg.role,
                    msg.content,
                    json.dumps(msg.tool_calls, ensure_ascii=False) if msg.tool_calls else None,
                    msg.tool_call_id,
                    json.dumps(msg.artifacts, ensure_ascii=False),
                    msg.provider_used,
                    msg.created_at,
                ),
            )
            await db.execute(
                "UPDATE sessions SET last_user_at = ?, updated_at = ? WHERE session_id = ?",
                (now, now, session_id),
            )
            await db.commit()

    async def get_recent_messages(self, session_id: str, limit: int = 20) -> list[CanonicalMessage]:
        async with self._connect() as db:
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

    # ---------- 事实、记忆审计与可观测性 ----------
    async def put_fact(self, namespace: str, key: str, value: dict[str, Any], run_id: str | None = None) -> None:
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO structured_facts (namespace, fact_key, value_json, source_run_id, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (namespace, key, json.dumps(value, ensure_ascii=False), run_id, utc_now()),
            )
            await db.commit()

    async def get_fact(self, namespace: str, key: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            cur = await db.execute(
                "SELECT value_json FROM structured_facts WHERE namespace = ? AND fact_key = ?",
                (namespace, key),
            )
            row = await cur.fetchone()
        return json.loads(row[0]) if row else None

    async def record_memory_audit(
        self, target_file: str, action: str, diff_summary: str, source_session: str | None = None
    ) -> None:
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT INTO memory_audit (target_file, action, diff_summary, source_session, ts)
                VALUES (?, ?, ?, ?, ?)
                """,
                (target_file, action, diff_summary, source_session, utc_now()),
            )
            await db.commit()

    async def list_memory_audits(self, limit: int = 100) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM memory_audit ORDER BY id ASC LIMIT ?",
                (limit,),
            )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def get_traces(self, run_id: str, limit: int = 200) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM traces WHERE run_id = ? ORDER BY id ASC LIMIT ?",
                (run_id, limit),
            )
            rows = await cur.fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["detail"] = json.loads(item.pop("detail_json"))
            result.append(item)
        return result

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
        async with self._write_lock, self._connect() as db:
            await db.execute(
                """
                INSERT INTO traces (run_id, session_id, node_name, event_type, provider,
                                    latency_ms, cost_usd, detail_json, ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    session_id,
                    node_name,
                    event_type,
                    provider,
                    latency_ms,
                    cost_usd,
                    json.dumps(detail or {}, ensure_ascii=False),
                    ts,
                ),
            )
            await db.commit()
        self.events.publish(payload)
