from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from copy_brain.api import build_copy_brain_router
from copy_brain.config import CopyBrainConfig
from copy_brain.scheduler import CopyBrainScheduler
from copy_brain.seed_snapshot import import_patterns_snapshot_if_empty
from copy_brain.store import CopyBrainStore
from kernel.context import ContextCompiler
from kernel.graph import GraphScheduler
from kernel.guard import GuardedExecutor
from kernel.heartbeat import DualHeartbeatService
from kernel.memory import AsyncMemoryDistiller, CuratedMemoryManager
from kernel.models import CanonicalMessage, CapabilityRequest, CapabilityType, RunStatus
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from plugins.custom.libtv_cli import find_libtv_checkpoints
from server.build_info import compute_backend_build
from server.director_tasks import release_director_queue
from server.studio_api import build_studio_router
from server.studio_history import sync_studio_history
from server.worker import default_poll_checker, webhook_alert_hook
from transports.base import NonRetryableTransportError, TransportError
from transports.registry_loader import sync_router_from_registry
from workflows import register_all_workflows

STUDIO_API_BUILD = compute_backend_build()


_RESTART_INTERRUPT_MESSAGE = "后台已重启，这次生成被中断。请重新出文案。"
_VIDEO_RESTART_INTERRUPT_MESSAGE = "后台已重启，本次视频生成已中断。请点击「重试」继续（若 LibTV 云端已生成将自动拉回）。"
_POLLING_MISSING_META_MESSAGE = "后台重启恢复失败：POLLING 任务缺少远端任务标识（provider/external_task_id），无法继续轮询。"


def _has_resumable_poll_meta(full: dict[str, Any]) -> bool:
    poll_meta = full.get("poll_meta")
    if not isinstance(poll_meta, dict):
        return False
    provider = str(poll_meta.get("provider") or "").strip()
    ext_id = str(poll_meta.get("external_task_id") or "").strip()
    return bool(provider and ext_id and full.get("current_node"))


def _libtv_work_dir_for_state(state: dict[str, Any]) -> Path | None:
    work_dir_raw = str(state.get("work_dir") or "").strip()
    outputs_dir_raw = str(state.get("outputs_dir") or "").strip()
    if state.get("task_index") and work_dir_raw:
        return Path(work_dir_raw) / "libtv_work"
    if outputs_dir_raw:
        return Path(outputs_dir_raw).parent / "libtv_work"
    if work_dir_raw:
        return Path(work_dir_raw) / "libtv_work"
    return None


def _find_recoverable_libtv_job_ids(full: dict[str, Any], *, from_escalated: bool) -> list[str]:
    if full.get("workflow") != "shihuaji":
        return []
    state = full.get("state") or {}
    project_id = str(state.get("libtv_project_id") or "").strip()
    if not project_id:
        return []
    libtv_work = _libtv_work_dir_for_state(state)
    if not find_libtv_checkpoints(libtv_work, project_id=project_id):
        return []
    recoverable: list[str] = []
    for job in state.get("jobs") or []:
        if not isinstance(job, dict):
            continue
        jid = str(job.get("id") or "").strip()
        if not jid or not str(job.get("video_prompt") or "").strip():
            continue
        out_path = str(job.get("output_path") or "").strip()
        if job.get("status") == "done" and out_path and Path(out_path).is_file():
            continue
        st = str(job.get("status") or "")
        err = str(job.get("error") or "")
        if from_escalated:
            if st == "failed" and err.startswith("后台已重启"):
                recoverable.append(jid)
        elif st in {"pending", "running", "queued", "polling"}:
            recoverable.append(jid)
    return recoverable


async def _resume_libtv_recovery_run(
    runtime: ControlPlaneRuntime,
    full: dict[str, Any],
    recoverable_ids: list[str],
) -> None:
    run_id = str(full["run_id"])
    state = dict(full.get("state") or {})
    target_set = set(recoverable_ids)
    jobs: list[dict[str, Any]] = []
    for job in state.get("jobs") or []:
        item = dict(job) if isinstance(job, dict) else {}
        if str(item.get("id") or "").strip() in target_set:
            item["status"] = "pending"
            item["error"] = None
            item["detail"] = "后台重启后检测到 LibTV 云端已提交节点，正在自动拉回成片（不重复扣费）…"
        jobs.append(item)
    state["jobs"] = jobs
    state["plan_only"] = False
    state["batch_status"] = "running"
    state["last_error"] = None
    state["only_job_ids"] = recoverable_ids
    if len(recoverable_ids) == 1:
        state["only_job_id"] = recoverable_ids[0]
    else:
        state.pop("only_job_id", None)
    await runtime.store.update_run(
        run_id,
        status=RunStatus.QUEUED,
        current_node="produce_videos",
        state=state,
        budget=full.get("budget"),
    )
    runtime.scheduler.submit_background(run_id)


async def _interrupt_runs_after_restart(runtime: ControlPlaneRuntime) -> None:
    # 1. POLLING runs with valid remote task metadata stay in POLLING so the
    #    watchdog/poll_checker can pick up finished cloud results with 0 re-submissions.
    for rec in await runtime.store.list_runs(status=RunStatus.POLLING.value, limit=100):
        full = await runtime.store.get_run(str(rec["run_id"]))
        if not full:
            continue
        if _has_resumable_poll_meta(full):
            await runtime.store.emit_trace(
                str(full["run_id"]),
                "polling_preserved_after_restart",
                node_name=full.get("current_node"),
                provider=str((full.get("poll_meta") or {}).get("provider") or ""),
                detail={"external_task_id": (full.get("poll_meta") or {}).get("external_task_id")},
            )
            continue
        state = dict(full.get("state") or {})
        state["batch_status"] = "failed"
        state["last_error"] = {
            "error": _POLLING_MISSING_META_MESSAGE,
            "node": full.get("current_node"),
            "poll_meta": full.get("poll_meta"),
        }
        await runtime.store.update_run(
            str(rec["run_id"]),
            status=RunStatus.ESCALATED,
            current_node=full.get("current_node"),
            state=state,
            budget=full.get("budget"),
            poll_meta=full.get("poll_meta"),
        )

    # 2. In-flight QUEUED / RUNNING runs: auto-recover LibTV checkpointed video runs,
    #    otherwise mark interrupted cleanly (preserving any existing poll_meta).
    for status in (RunStatus.QUEUED.value, RunStatus.RUNNING.value):
        for rec in await runtime.store.list_runs(status=status, limit=100):
            full = await runtime.store.get_run(str(rec["run_id"]))
            if not full:
                continue
            recoverable_ids = _find_recoverable_libtv_job_ids(full, from_escalated=False)
            if recoverable_ids:
                await _resume_libtv_recovery_run(runtime, full, recoverable_ids)
                continue
            state = dict(full.get("state") or {})
            interrupt_msg = (
                _VIDEO_RESTART_INTERRUPT_MESSAGE
                if full.get("current_node") == "produce_videos"
                else _RESTART_INTERRUPT_MESSAGE
            )
            jobs = []
            changed_jobs = False
            for job in state.get("jobs") or []:
                item = dict(job) if isinstance(job, dict) else {"status": "failed", "error": interrupt_msg}
                if item.get("status") in {"pending", "running", "queued", "polling"}:
                    item["status"] = "failed"
                    item["error"] = interrupt_msg
                    changed_jobs = True
                jobs.append(item)
            if changed_jobs or jobs:
                state["jobs"] = jobs
            state["batch_status"] = "failed"
            state["last_error"] = {"error": interrupt_msg, "node": full.get("current_node")}
            await runtime.store.update_run(
                str(rec["run_id"]),
                status=RunStatus.ESCALATED,
                current_node=full.get("current_node"),
                state=state,
                budget=full.get("budget"),
            )

    # 3. Also auto-recover runs that were previously marked ESCALATED by an earlier
    #    restart while their LibTV cloud checkpoint files are still waiting on disk.
    for rec in await runtime.store.list_runs(status=RunStatus.ESCALATED.value, limit=100):
        full = await runtime.store.get_run(str(rec["run_id"]))
        if not full:
            continue
        recoverable_ids = _find_recoverable_libtv_job_ids(full, from_escalated=True)
        if recoverable_ids:
            await _resume_libtv_recovery_run(runtime, full, recoverable_ids)


@dataclass
class ControlPlaneRuntime:
    store: StateStore
    router: CapabilityRouter
    executor: GuardedExecutor
    scheduler: GraphScheduler
    memory: CuratedMemoryManager
    memory_distiller: AsyncMemoryDistiller
    context_compiler: ContextCompiler
    heartbeat: DualHeartbeatService
    custom_plugins_dir: Path | None = None
    heartbeat_task: asyncio.Task[None] | None = field(default=None, repr=False)
    copy_brain_scheduler: CopyBrainScheduler | None = field(default=None, repr=False)
    copy_brain_scheduler_task: asyncio.Task[None] | None = field(default=None, repr=False)


class SubmitRunReq(BaseModel):
    workflow: str
    initial_state: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=lambda: {"limits": {"hero_video_shots": 3}})
    priority: int = 50


class BatchSubmitRunReq(BaseModel):
    workflow: str
    items: list[dict[str, Any]] = Field(min_length=1, max_length=200)
    budget: dict[str, Any] = Field(default_factory=lambda: {"limits": {"hero_video_shots": 3}})
    priority: int = 50


class ApprovalDecisionReq(BaseModel):
    approved: bool
    note: str = ""


class HotRouteReq(BaseModel):
    capability: str
    provider_chain: list[str] = Field(min_length=1)


class SwitchModelReq(BaseModel):
    active_model: str


class SessionMessageReq(BaseModel):
    content: str = Field(min_length=1)
    distill_memory: bool = True
    write_approval: bool | None = None


def create_control_plane_app(
    *,
    db_path: str | Path = "data/platform.db",
    registry_path: str | Path = "plugins/registry.yaml",
    memory_dir: str | Path = "data/memory",
    custom_plugins_dir: str | Path | None = "plugins/custom",
    skills_dir: str | Path = "skills",
    register_builtin_workflows: bool = True,
    max_active_runs: int = 100,
    enable_heartbeat: bool = True,
    enable_copy_brain_scheduler: bool = False,
    watchdog_interval_sec: float = 30.0,
    stale_threshold_sec: float = 600.0,
    polling_timeout_sec: float = 1800.0,
    approval_timeout_sec: float = 3600.0,
    memory_write_approval: bool = False,
    alert_hook: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
    poll_checker: Callable[[dict[str, Any]], Awaitable[Any]] | None = None,
) -> FastAPI:
    store = StateStore(db_path=db_path)
    router = CapabilityRouter(registry_path=registry_path)
    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=max_active_runs)
    if register_builtin_workflows:
        register_all_workflows(scheduler, skills_dir=skills_dir)
    memory = CuratedMemoryManager(memory_dir=memory_dir, db_path=db_path)
    memory_distiller = AsyncMemoryDistiller(
        memory=memory,
        store=store,
        executor=executor,
        write_approval=memory_write_approval,
    )
    context_compiler = ContextCompiler()
    custom_dir_path = Path(custom_plugins_dir) if custom_plugins_dir else None

    effective_alert_hook = alert_hook or webhook_alert_hook
    effective_poll_checker = poll_checker or (lambda rec: default_poll_checker(router, rec))

    heartbeat = DualHeartbeatService(
        store=store,
        scheduler=scheduler,
        poll_checker=effective_poll_checker,
        alert_hook=effective_alert_hook,
        watchdog_interval_sec=watchdog_interval_sec,
        stale_threshold_sec=stale_threshold_sec,
        polling_timeout_sec=polling_timeout_sec,
        approval_timeout_sec=approval_timeout_sec,
        router=router,
    )

    runtime = ControlPlaneRuntime(
        store=store,
        router=router,
        executor=executor,
        scheduler=scheduler,
        memory=memory,
        memory_distiller=memory_distiller,
        context_compiler=context_compiler,
        heartbeat=heartbeat,
        custom_plugins_dir=custom_dir_path,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await runtime.store.init()
        await sync_studio_history(runtime.store)
        if runtime.router.registry_path.exists():
            sync_router_from_registry(runtime.router, custom_dir=runtime.custom_plugins_dir)
        if enable_heartbeat:
            runtime.heartbeat_task = asyncio.create_task(
                runtime.heartbeat.start(),
                name="control_plane_dual_heartbeat",
            )
        if enable_copy_brain_scheduler:
            cb_cfg: CopyBrainConfig = getattr(_app.state, "copy_brain_config", None) or CopyBrainConfig()
            cb_store: CopyBrainStore = getattr(_app.state, "copy_brain_store", None) or CopyBrainStore(cb_cfg)
            await cb_store.init()
            await import_patterns_snapshot_if_empty(cb_store)
            _app.state.copy_brain_config = cb_cfg
            _app.state.copy_brain_store = cb_store
            _app.state._copy_brain_inited = True
            cb_scheduler = CopyBrainScheduler(cb_store, runtime.executor, cb_cfg)
            runtime.copy_brain_scheduler = cb_scheduler
            runtime.copy_brain_scheduler_task = asyncio.create_task(
                cb_scheduler.start(),
                name="copy_brain_scheduler",
            )

        async def _director_queue_pump() -> None:
            while True:
                await asyncio.sleep(2.0)
                try:
                    await release_director_queue(runtime)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue

        director_queue_task = asyncio.create_task(_director_queue_pump(), name="director_queue_pump")
        # A restart kills the in-flight process. Mark those runs interrupted so the
        # app stops showing "生成中" instead of resuming a dead job.
        await _interrupt_runs_after_restart(runtime)
        try:
            yield
        finally:
            director_queue_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await director_queue_task
            if runtime.copy_brain_scheduler_task is not None:
                if runtime.copy_brain_scheduler is not None:
                    runtime.copy_brain_scheduler.stop()
                runtime.copy_brain_scheduler_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runtime.copy_brain_scheduler_task
                runtime.copy_brain_scheduler_task = None
            if runtime.heartbeat_task is not None:
                runtime.heartbeat.stop()
                runtime.heartbeat_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runtime.heartbeat_task
                runtime.heartbeat_task = None
            await runtime.memory_distiller.wait_all()
            await runtime.scheduler.wait_all()

    api = FastAPI(title="Self-Hosted Agent Control Plane", version="0.1.0", lifespan=lifespan)
    api.state.runtime = runtime

    def _rt(request: Request) -> ControlPlaneRuntime:
        return request.app.state.runtime

    @api.get("/api/v1/health")
    async def health(request: Request) -> dict[str, Any]:
        rt = _rt(request)
        hb_alive = rt.heartbeat_task is not None and not rt.heartbeat_task.done()
        return {
            "status": "ok",
            "api_build": STUDIO_API_BUILD,
            "pid": os.getpid(),
            "heartbeat_running": hb_alive,
            "workflows": sorted(rt.scheduler.graphs.keys()),
            "router": rt.router.get_status(),
        }

    @api.get("/api/v1/workflows")
    async def list_workflows(request: Request) -> list[dict[str, Any]]:
        rt = _rt(request)
        return [
            {
                "name": name,
                "entry_node": g.entry_node,
                "nodes": list(g.nodes.keys()),
                "max_retries": g.max_retries,
            }
            for name, g in sorted(rt.scheduler.graphs.items())
        ]

    @api.post("/api/v1/runs")
    async def submit_run(req: SubmitRunReq, request: Request) -> dict[str, str]:
        rt = _rt(request)
        if req.workflow not in rt.scheduler.graphs:
            raise HTTPException(status_code=404, detail=f"未注册的工作流: {req.workflow}")
        graph = rt.scheduler.graphs[req.workflow]
        run_id = await rt.store.create_run(
            req.workflow,
            graph.entry_node,
            req.initial_state,
            req.budget,
            req.priority,
        )
        rt.scheduler.submit_background(run_id)
        return {"run_id": run_id, "status": RunStatus.QUEUED.value}

    @api.post("/api/v1/runs/batch")
    async def submit_runs_batch(req: BatchSubmitRunReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        if req.workflow not in rt.scheduler.graphs:
            raise HTTPException(status_code=404, detail=f"未注册的工作流: {req.workflow}")
        graph = rt.scheduler.graphs[req.workflow]
        created_runs: list[dict[str, str]] = []
        for state_item in req.items:
            run_id = await rt.store.create_run(
                req.workflow,
                graph.entry_node,
                dict(state_item),
                dict(req.budget),
                req.priority,
            )
            rt.scheduler.submit_background(run_id)
            created_runs.append({"run_id": run_id, "status": RunStatus.QUEUED.value})
        return {"submitted": len(created_runs), "runs": created_runs}

    @api.get("/api/v1/runs")
    async def list_runs(
        request: Request,
        status: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        return await _rt(request).store.list_runs(status=status, limit=limit)

    @api.get("/api/v1/runs/{run_id}")
    async def get_run(run_id: str, request: Request) -> dict[str, Any]:
        rec = await _rt(request).store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        return rec

    @api.get("/api/v1/runs/{run_id}/traces")
    async def get_run_traces(
        run_id: str,
        request: Request,
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return await _rt(request).store.get_traces(run_id, limit=limit)

    @api.get("/api/v1/approvals")
    async def list_approvals(
        request: Request,
        status: str | None = "PENDING",
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        return await _rt(request).store.list_approvals(status=status, limit=limit)

    @api.post("/api/v1/approvals/{approval_id}")
    async def decide_approval(
        approval_id: str,
        req: ApprovalDecisionReq,
        request: Request,
    ) -> dict[str, Any]:
        rt = _rt(request)
        res = await rt.store.resolve_approval(approval_id, req.approved, req.note)
        if not res:
            raise HTTPException(status_code=404, detail="approval_id 不存在")

        if res["node_name"] == "memory.distill":
            if req.approved:
                payload = json.loads(res["payload_json"])
                outcome = await rt.memory_distiller.apply_edits(
                    payload["session_id"],
                    payload.get("edits") or [],
                )
                res["memory_outcome"] = outcome
            return res

        run_id = res["run_id"]
        rec = await rt.store.get_run(run_id)
        if rec and req.approved:
            rt.scheduler.submit_background(run_id)
        elif rec and not req.approved:
            await rt.store.update_run(
                run_id,
                status=RunStatus.CANCELLED,
                current_node=rec["current_node"],
                state=rec["state"],
                budget=rec["budget"],
            )
        return res

    @api.get("/api/v1/plugins")
    async def get_plugins_status(request: Request) -> dict[str, Any]:
        return _rt(request).router.get_status()

    @api.post("/api/v1/plugins/reload")
    async def reload_plugins(request: Request) -> dict[str, Any]:
        rt = _rt(request)
        try:
            ver = sync_router_from_registry(rt.router, custom_dir=rt.custom_plugins_dir)
        except (TransportError, NonRetryableTransportError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"reloaded": True, "router_version": ver, "routes": rt.router.get_status()["routes"]}

    @api.patch("/api/v1/plugins/routing")
    async def patch_routing(req: HotRouteReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        ver = rt.router.update_route_hot(req.capability, req.provider_chain)
        return {"router_version": ver, "routes": rt.router.get_status()["routes"]}

    @api.patch("/api/v1/sessions/{session_id}/model")
    async def switch_session_model(
        session_id: str,
        req: SwitchModelReq,
        request: Request,
    ) -> dict[str, str]:
        rt = _rt(request)
        sess = await rt.store.get_session(session_id)
        frozen = sess["frozen_memory"] if sess else rt.memory.build_frozen_snapshot()
        await rt.store.upsert_session(session_id, req.active_model, frozen)
        return {"session_id": session_id, "active_model": req.active_model}

    @api.get("/api/v1/sessions/{session_id}")
    async def get_session_info(session_id: str, request: Request) -> dict[str, Any]:
        sess = await _rt(request).store.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="session_id 不存在")
        return sess

    @api.post("/api/v1/sessions/{session_id}/messages")
    async def post_session_message(
        session_id: str,
        req: SessionMessageReq,
        request: Request,
    ) -> dict[str, Any]:
        rt = _rt(request)
        sess = await rt.store.get_session(session_id)
        if not sess:
            frozen = rt.memory.build_frozen_snapshot()
            await rt.store.upsert_session(session_id, "auto", frozen)
            sess = await rt.store.get_session(session_id)
        assert sess is not None

        await rt.store.set_session_busy(session_id, True)
        try:
            user_msg = CanonicalMessage(role="user", content=req.content)
            await rt.store.append_message(session_id, user_msg)
            history = await rt.store.get_recent_messages(session_id, limit=16)

            compiled = rt.context_compiler.compile(
                base_system_prompt="你是多模态内容生产助手。",
                frozen_memory=sess["frozen_memory"],
                active_skill_docs=[],
                structured_task_state=None,
                rolling_summary=sess.get("summary_text") or "",
                recent_messages=history,
            )
            preferred = None if sess["active_model"] == "auto" else sess["active_model"]
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.LLM_CHAT,
                    run_id=f"chat_{session_id}",
                    node_name="session.chat",
                    payload={"messages": compiled, "prompt": req.content},
                    preferred_provider=preferred,
                    idempotent=False,
                ),
                budget_state={},
            )
            reply_text = str(res.data.get("content") or res.data.get("echo") or "")
            assistant_msg = CanonicalMessage(
                role="assistant",
                content=reply_text,
                provider_used=res.provider,
            )
            await rt.store.append_message(session_id, assistant_msg)
        finally:
            await rt.store.set_session_busy(session_id, False)

        # 对话结束后后台异步提炼长期记忆，绝不阻塞本次响应返回
        if req.distill_memory:
            recent_for_mem = await rt.store.get_recent_messages(session_id, limit=8)
            rt.memory_distiller.schedule_distillation(
                session_id,
                recent_for_mem,
                write_approval=req.write_approval,
            )

        return {
            "session_id": session_id,
            "reply": reply_text,
            "provider": res.provider,
            "memory_distillation_scheduled": req.distill_memory,
        }

    @api.get("/api/v1/events/stream")
    async def stream_events(
        request: Request,
        max_events: int | None = Query(default=None, ge=1, le=10000),
    ) -> StreamingResponse:
        rt = _rt(request)

        async def event_gen() -> AsyncIterator[str]:
            sent = 0
            async for ev in rt.store.events.subscribe():
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                sent += 1
                if max_events is not None and sent >= max_events:
                    break
                if await request.is_disconnected():
                    break

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    api.include_router(build_studio_router())
    api.include_router(build_copy_brain_router())
    return api


app = create_control_plane_app(enable_copy_brain_scheduler=True)
