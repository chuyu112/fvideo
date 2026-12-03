from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import aiosqlite

from kernel.models import CanonicalMessage, CapabilityRequest, CapabilityType

if TYPE_CHECKING:
    from kernel.guard import GuardedExecutor
    from kernel.store import StateStore


class MemoryLimitError(ValueError):
    pass


MEMORY_DISTILL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["edits"],
    "properties": {
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["target", "action", "content"],
                "properties": {
                    "target": {"type": "string", "enum": ["USER.md", "MEMORY.md"]},
                    "action": {"type": "string", "enum": ["add", "patch", "remove"]},
                    "content": {"type": "string"},
                    "old_substring": {"type": "string"},
                },
            },
        }
    },
}


class CuratedMemoryManager:
    """
    有界精选长期记忆管理器：
    - USER.md   : 用户画像、偏好与约束（上限 1800 字符）
    - MEMORY.md : 环境事实、经验教训与跨项目约定（上限 2800 字符）
    会话启动时生成只读快照注入 System Prompt，运行中改写不影响当次前缀缓存命中。
    """

    LIMITS: ClassVar[dict[str, int]] = {"USER.md": 1800, "MEMORY.md": 2800}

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
        async with aiosqlite.connect(self.db_path, timeout=30.0) as db:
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


class AsyncMemoryDistiller:
    """
    对话后后台异步长期记忆提炼器：
    - 绝不阻塞主对话返回路径（create_task 后台异步执行）
    - 严格遵守 USER.md / MEMORY.md 字数上限（超限自动拦截并记录 Trace，不破坏原文件）
    - 支持 write_approval 开关：开启后写入审批队列，仅人工批准后才落盘
    """

    def __init__(
        self,
        memory: CuratedMemoryManager,
        store: StateStore,
        executor: GuardedExecutor,
        *,
        write_approval: bool = False,
        preferred_provider: str | None = None,
    ) -> None:
        self.memory = memory
        self.store = store
        self.executor = executor
        self.write_approval = write_approval
        self.preferred_provider = preferred_provider
        self._tasks: set[asyncio.Task[dict[str, Any]]] = set()

    def schedule_distillation(
        self,
        session_id: str,
        messages: list[CanonicalMessage],
        *,
        write_approval: bool | None = None,
    ) -> asyncio.Task[dict[str, Any]]:
        task = asyncio.create_task(
            self.distill_session(session_id, messages, write_approval=write_approval)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait_all(self) -> None:
        while self._tasks:
            pending = list(self._tasks)
            await asyncio.gather(*pending, return_exceptions=True)

    async def apply_edits(self, session_id: str, edits: list[dict[str, Any]]) -> dict[str, Any]:
        applied = 0
        blocked: list[str] = []
        run_tag = f"mem_{session_id}"

        for edit in edits:
            target = edit["target"]
            action = edit["action"]
            content = str(edit["content"])
            old_sub = edit.get("old_substring")
            try:
                self.memory.apply_edit(target, action, content, old_substring=old_sub)
                applied += 1
                await self.store.record_memory_audit(
                    target_file=target,
                    action=action,
                    diff_summary=content[:120],
                    source_session=session_id,
                )
                await self.store.emit_trace(
                    run_tag,
                    "memory_updated",
                    session_id=session_id,
                    node_name="memory.distill",
                    detail={"target": target, "action": action},
                )
            except (MemoryLimitError, ValueError) as exc:
                blocked.append(str(exc))
                await self.store.emit_trace(
                    run_tag,
                    "memory_limit_blocked",
                    session_id=session_id,
                    node_name="memory.distill",
                    detail={"target": target, "error": str(exc)},
                )
        return {"applied": applied, "blocked": blocked}

    async def distill_session(
        self,
        session_id: str,
        messages: list[CanonicalMessage],
        *,
        write_approval: bool | None = None,
    ) -> dict[str, Any]:
        need_approval = self.write_approval if write_approval is None else write_approval
        run_tag = f"mem_{session_id}"
        transcript = "\n".join(f"[{m.role}] {m.content}" for m in messages[-8:])
        prompt = (
            "请从以下最近对话中提炼值得跨会话长期保留的用户偏好（USER.md）或通用环境经验（MEMORY.md）。"
            "若无长期价值信息则返回空数组 edits=[]。\n\n"
            f"<current_memory>\n{self.memory.build_frozen_snapshot()}\n</current_memory>\n\n"
            f"<recent_dialogue>\n{transcript}\n</recent_dialogue>"
        )
        req = CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id=run_tag,
            node_name="memory.distill",
            payload={"prompt": prompt},
            output_schema=MEMORY_DISTILL_SCHEMA,
            preferred_provider=self.preferred_provider,
            idempotent=False,
        )
        try:
            res = await self.executor.execute(req, budget_state={})
        except Exception as exc:
            await self.store.emit_trace(
                run_tag,
                "memory_distill_failed",
                session_id=session_id,
                node_name="memory.distill",
                detail={"error": str(exc)},
            )
            return {"status": "failed", "error": str(exc)}

        edits: list[dict[str, Any]] = list(res.data.get("edits") or [])
        if not edits:
            return {"status": "noop", "applied": 0}

        if need_approval:
            approval_id = await self.store.create_approval(
                run_id=run_tag,
                node_name="memory.distill",
                reason=f"会话 {session_id} 提炼出 {len(edits)} 条长期记忆待写入确认",
                payload={"session_id": session_id, "edits": edits},
            )
            return {"status": "waiting_approval", "approval_id": approval_id, "edits": edits}

        outcome = await self.apply_edits(session_id, edits)
        return {"status": "completed", **outcome}
