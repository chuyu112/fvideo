from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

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
    poll_meta: dict[str, Any] | None = None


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
    """支持最多 100 条任务并发调度、异步 POLLING 释放协程与人工审批暂停。"""

    def __init__(self, store: StateStore, executor: GuardedExecutor, max_active_runs: int = 100) -> None:
        self.store = store
        self.executor = executor
        self.graphs: dict[str, WorkflowGraph] = {}
        self._run_sem = asyncio.Semaphore(max_active_runs)
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}

    def register_graph(self, graph: WorkflowGraph) -> None:
        self.graphs[graph.name] = graph

    def submit_background(self, run_id: str) -> asyncio.Task[Any]:
        existing = self._active_tasks.get(run_id)
        if existing and not existing.done():
            return existing
        task = asyncio.create_task(self._drive_run(run_id))
        self._active_tasks[run_id] = task
        task.add_done_callback(lambda _: self._active_tasks.pop(run_id, None))
        return task

    async def wait_all(self) -> None:
        while self._active_tasks:
            tasks = list(self._active_tasks.values())
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _drive_run(self, run_id: str) -> None:
        async with self._run_sem:
            record = await self.store.get_run(run_id)
            if not record:
                return
            if record.get("workflow") == "shihuaji" and record["state"].get("history_imported"):
                return
            graph = self.graphs[record["workflow"]]
            ctx = ExecutionContext(
                run_id=run_id,
                workflow=record["workflow"],
                state=record["state"],
                budget=record["budget"],
                store=self.store,
                executor=self.executor,
                poll_meta=record.get("poll_meta"),
            )
            current = record["current_node"]
            await self.store.update_run(
                run_id,
                status=RunStatus.RUNNING,
                current_node=current,
                state=ctx.state,
                budget=ctx.budget,
                poll_meta=ctx.poll_meta,
            )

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
                            run_id,
                            "node_error",
                            node_name=current,
                            detail={"attempt": attempt, "error": last_err},
                        )

                if outcome is None:
                    ctx.state["last_error"] = {"node": current, "error": last_err}
                    await self.store.update_run(
                        run_id,
                        status=RunStatus.ESCALATED,
                        current_node=current,
                        state=ctx.state,
                        budget=ctx.budget,
                    )
                    await self.store.emit_trace(
                        run_id,
                        "run_escalated",
                        node_name=current,
                        detail={"error": last_err},
                    )
                    return

                # 情况 A：需要人工审批 -> 落盘挂起，释放并发槽
                if outcome.pause_for_approval:
                    await self.store.create_approval(
                        run_id,
                        current,
                        outcome.approval_reason,
                        outcome.approval_payload,
                    )
                    await self.store.update_run(
                        run_id,
                        status=RunStatus.WAITING_APPROVAL,
                        current_node=outcome.next_node,
                        state=ctx.state,
                        budget=ctx.budget,
                    )
                    return

                # 情况 B：异步耗时任务 -> 进入 POLLING，立刻释放协程，由 Watchdog 唤醒
                if outcome.pending_poll:
                    ctx.poll_meta = outcome.poll_meta
                    await self.store.update_run(
                        run_id,
                        status=RunStatus.POLLING,
                        current_node=current,
                        state=ctx.state,
                        budget=ctx.budget,
                        poll_meta=outcome.poll_meta,
                    )
                    return

                ctx.poll_meta = None
                current = outcome.next_node
                await self.store.update_run(
                    run_id,
                    status=RunStatus.RUNNING,
                    current_node=current,
                    state=ctx.state,
                    budget=ctx.budget,
                    poll_meta=None,
                )

            await self.store.update_run(
                run_id,
                status=RunStatus.DONE,
                current_node=None,
                state=ctx.state,
                budget=ctx.budget,
                poll_meta=None,
            )
            await self.store.emit_trace(run_id, "run_completed")
