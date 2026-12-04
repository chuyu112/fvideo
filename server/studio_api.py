"""
Unified Studio Control Plane routes mounted on `server/app.py`.

Replaces the legacy Google ADK CLI bridge (`backend/fvideo_engine.py`) and Node.js Pi Agent
(`pi_agent/pi_director_harness.mjs`) with 100% native microkernel execution:
  - Runs persisted in `StateStore` (`runs` table) & scheduled by `GraphScheduler`
  - Director chat powered by `CanonicalMessage` + `ContextCompiler` + `CuratedMemoryManager` + `AsyncMemoryDistiller`
  - Model hot-switching & circuit-broken routing via `CapabilityRouter` + `GuardedExecutor`
  - Real-time UI events streamed over existing `/api/v1/events/stream` SSE
"""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from kernel.models import CanonicalMessage, CapabilityRequest, CapabilityType, RunStatus
from plugins.custom.libtv_cli import (
    LIBTV_MODELS,
    MAX_VIDEO_COUNT,
    MIN_VIDEO_COUNT,
    check_libtv_auth,
    normalize_ratio,
    normalize_resolution,
    run_libtv_login,
)
from transports.cli_runner import resolve_cli_binary
from transports.media_pool import resolve_media_binary
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    MAX_VARIANTS_PER_REGION,
    MIN_VARIANTS_PER_REGION,
    estimate_copywriting_duration_sec,
    list_llm_models,
    list_master_template_summaries,
    list_preset_regions,
    resolve_llm_route,
    sync_prompt_duration_spec,
)

if TYPE_CHECKING:
    from server.app import ControlPlaneRuntime


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _outputs_dir() -> Path:
    d = _project_root() / "workspace" / "fvideo_app" / "outputs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _format_batch_record(run_rec: dict[str, Any]) -> dict[str, Any]:
    """Project a microkernel `runs` record (`workflow == 'shihuaji'`) into the Studio BatchRecord schema."""
    state = run_rec.get("state") or {}
    run_status = str(run_rec.get("status") or "QUEUED")
    batch_status = str(state.get("batch_status") or "")
    if run_status in (RunStatus.ESCALATED.value, RunStatus.CANCELLED.value):
        batch_status = "failed"
    elif not batch_status:
        mapping = {
            RunStatus.QUEUED.value: "running",
            RunStatus.RUNNING.value: "running",
            RunStatus.POLLING.value: "running",
            RunStatus.WAITING_APPROVAL.value: "planned",
            RunStatus.DONE.value: "planned" if state.get("plan_only") else "done",
        }
        batch_status = mapping.get(run_status, "running")

    model_id = str(state.get("model_id") or "seedance_2_5")
    model_name = str(LIBTV_MODELS.get(model_id, {}).get("name") or "Seedance 2.5")
    llm_model = str(state.get("llm_model") or DEFAULT_LLM_MODEL)
    reasoning_effort = str(state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
    llm_display = str(state.get("llm_display") or f"{llm_model} ({reasoning_effort})")
    regions = [str(r) for r in (state.get("regions") or [])]

    return {
        "id": run_rec["run_id"],
        "name": str(state.get("batch_name") or f"拾花集2.1_{'·'.join(regions[:3])}"),
        "created_at": str(state.get("created_at") or run_rec.get("updated_at") or _utc_now()),
        "status": batch_status,
        "run_status": run_status,
        "adk_pipeline": f"Microkernel · {llm_display} · 拾花集2.1 SOP",
        "llm_model": llm_model,
        "reasoning_effort": reasoning_effort,
        "model_id": model_id,
        "model_name": model_name,
        "ratio": str(state.get("ratio") or "9:16"),
        "duration": int(state.get("duration", 28)),
        "min_duration": state.get("min_duration"),
        "auto_duration": bool(state.get("auto_duration", True)),
        "resolution": str(state.get("resolution") or "720p"),
        "enable_sound": bool(state.get("enable_sound", True)),
        "count": int(state.get("count", 1)),
        "variants_per_region": int(state.get("variants_per_region", 1)),
        "enable_portrait_check": bool(state.get("enable_portrait_check", True)),
        "concurrency": int(state.get("concurrency", 2)),
        "brand_brief": str(state.get("brand_brief") or ""),
        "normalize_loudness": bool(state.get("normalize_loudness", False)),
        "references": list(state.get("locked_refs") or []),
        "jobs": list(state.get("jobs") or []),
        "last_error": state.get("last_error"),
    }


DIRECTOR_CHAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reply", "actions"],
    "properties": {
        "reply": {
            "type": "string",
            "description": "简洁专业的中文回复。若附带 actions，也应在 reply 中说明已同步的操作。",
        },
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "payload_json"],
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": ["update_settings", "update_job_script", "launch_adk"],
                    },
                    "payload_json": {
                        "type": "string",
                        "description": "合法 JSON 对象字符串，包含该动作的参数。",
                    },
                },
            },
        },
    },
}


class ProbeAudioReq(BaseModel):
    path: str


class CreateBatchReq(BaseModel):
    references: dict[str, str] = Field(default_factory=dict)
    regions: list[str] = Field(min_length=1)
    variants_per_region: int = 1
    template_id: str = ""
    direct_load_taiwan_template: bool = True
    llm_model: str = DEFAULT_LLM_MODEL
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    duration: int = 28
    min_duration: int | None = None
    auto_duration: bool = True
    ratio: str = "9:16"
    model_id: str = "seedance_2_5"
    resolution: str = "720p"
    enable_sound: bool = True
    count: int = 1
    enable_portrait_check: bool = True
    concurrency: int = 2
    brand_brief: str = ""
    normalize_loudness: bool = False
    plan_only: bool = True
    require_approval: bool = False
    use_fallback_planner: bool = False
    batch_name: str | None = None
    video_provider: str = "libtv.cli"


class ProduceBatchReq(BaseModel):
    edits: dict[str, dict[str, Any]] = Field(default_factory=dict)
    references: dict[str, str] = Field(default_factory=dict)
    only_job_id: str | None = None
    video_provider: str | None = None


class StudioChatReq(BaseModel):
    message: str = Field(min_length=1)
    llm_model: str = DEFAULT_LLM_MODEL
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    workspace_context: dict[str, Any] = Field(default_factory=dict)
    distill_memory: bool = True
    offline_fallback: bool = False


def build_studio_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/studio", tags=["studio"])

    def _rt(request: Request) -> ControlPlaneRuntime:
        return request.app.state.runtime

    async def _effective_session_id(rt: ControlPlaneRuntime, logical_id: str) -> str:
        fact = await rt.store.get_fact("studio.chat_epoch", logical_id)
        epoch = int((fact or {}).get("epoch", 0))
        return logical_id if epoch == 0 else f"{logical_id}__e{epoch}"

    @router.get("/bootstrap")
    async def studio_bootstrap(request: Request) -> dict[str, Any]:
        rt = _rt(request)
        root = _project_root()
        codex_bin = resolve_cli_binary("codex")
        agy_bin = resolve_cli_binary("agy")
        ffmpeg_bin = resolve_media_binary("ffmpeg")
        codex_ok = bool(codex_bin and Path(codex_bin).is_file())
        agy_ok = bool(agy_bin and Path(agy_bin).is_file())
        ffmpeg_ok = bool(ffmpeg_bin and (Path(ffmpeg_bin).is_file() or shutil.which(ffmpeg_bin)))
        libtv_info = await check_libtv_auth(root)

        router_status = rt.router.get_status()
        active_providers = set((router_status.get("providers") or {}).keys())
        workflows = sorted(rt.scheduler.graphs.keys())

        return {
            "ok": True,
            "engine": "self-hosted-microkernel",
            "kernel_version": "0.1.0",
            "workflows": workflows,
            "router_version": router_status.get("version", 0),
            "tools": {
                "codex": {"ok": codex_ok, "path": codex_bin if codex_ok else None},
                "agy": {"ok": agy_ok, "path": agy_bin if agy_ok else None},
                "ffmpeg": {"ok": ffmpeg_ok, "path": ffmpeg_bin if ffmpeg_ok else None},
                "microkernel": {"ok": True, "version": f"v1 · {len(workflows)} workflows"},
                "memory_chat": {"ok": True, "detail": "ContextCompiler + 有界长记忆"},
                "libtv": libtv_info,
            },
            "outputs_dir": str(_outputs_dir()),
            "regions": list_preset_regions(),
            "llm_models": list_llm_models(active_router_providers=active_providers),
            "master_templates": list_master_template_summaries(),
            "models": list(LIBTV_MODELS.values()),
        }

    @router.post("/probe-audio")
    async def studio_probe_audio(req: ProbeAudioReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        if not Path(req.path).is_file():
            raise HTTPException(status_code=404, detail=f"音频文件不存在: {req.path}")
        res = await rt.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id="studio_probe",
                node_name="probe_audio",
                payload={"operation": "probe", "file_path": req.path},
                input_files=[req.path],
                idempotent=False,
            ),
            budget_state={},
        )
        meta = res.data
        dur = float(meta.get("duration_sec") or 0.0)
        warning = None
        if dur > 30.0:
            warning = f"原音频 {dur:.1f}s 超过 30 秒，微内核生视频前将自动裁剪为 29s 合规副本"
        elif dur < 2.0:
            warning = f"音频仅 {dur:.1f}s，建议上传 2–30 秒清晰人声"
        return {"ok": True, "meta": meta, "warning": warning}

    @router.post("/libtv/login")
    async def studio_libtv_login() -> dict[str, Any]:
        try:
            info = await run_libtv_login(_project_root())
            return {"ok": bool(info.get("logged_in")), "libtv": info}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "libtv": await check_libtv_auth(_project_root())}

    @router.get("/batches")
    async def studio_list_batches(request: Request, limit: int = 30) -> dict[str, Any]:
        rt = _rt(request)
        rows = await rt.store.list_runs(limit=min(200, max(1, limit * 3)))
        batches: list[dict[str, Any]] = []
        for row in rows:
            if row.get("workflow") != "shihuaji":
                continue
            full = await rt.store.get_run(row["run_id"])
            if full:
                batches.append(_format_batch_record(full))
            if len(batches) >= limit:
                break
        return {"ok": True, "batches": batches}

    @router.get("/batches/{run_id}")
    async def studio_get_batch(run_id: str, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        full = await rt.store.get_run(run_id)
        if not full:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        return {"ok": True, "batch": _format_batch_record(full)}

    @router.post("/batches")
    async def studio_create_batch(req: CreateBatchReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        if "shihuaji" not in rt.scheduler.graphs:
            raise HTTPException(status_code=500, detail="shihuaji 工作流未注册")

        model_id = req.model_id if req.model_id in LIBTV_MODELS else "seedance_2_5"
        spec = LIBTV_MODELS[model_id]
        model_min_dur = int(spec["min_duration"])
        model_max_dur = int(spec["max_duration"])
        clamped_max_dur = max(model_min_dur, min(model_max_dur, int(req.duration)))
        clamped_min_dur = (
            max(model_min_dur, min(clamped_max_dur, int(req.min_duration)))
            if req.min_duration is not None
            else None
        )
        ratio = normalize_ratio(model_id, req.ratio)
        resolution = normalize_resolution(model_id, req.resolution)
        run_id = f"shj_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        work_dir = _project_root() / "workspace" / "fvideo_app" / "runs" / run_id
        work_dir.mkdir(parents=True, exist_ok=True)

        initial_state: dict[str, Any] = {
            "created_at": _utc_now(),
            "batch_name": req.batch_name or f"拾花集2.1_{'·'.join(req.regions[:3])}",
            "work_dir": str(work_dir),
            "outputs_dir": str(_outputs_dir()),
            "references": dict(req.references),
            "regions": list(req.regions),
            "variants_per_region": max(
                MIN_VARIANTS_PER_REGION,
                min(MAX_VARIANTS_PER_REGION, int(req.variants_per_region)),
            ),
            "template_id": req.template_id.strip().upper(),
            "direct_load_taiwan_template": req.direct_load_taiwan_template,
            "llm_model": req.llm_model,
            "reasoning_effort": req.reasoning_effort,
            "duration": clamped_max_dur,
            "min_duration": clamped_min_dur,
            "auto_duration": req.auto_duration,
            "ratio": ratio,
            "model_id": model_id,
            "resolution": resolution,
            "enable_sound": req.enable_sound,
            "count": max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(req.count))),
            "enable_portrait_check": req.enable_portrait_check,
            "concurrency": max(1, min(4, req.concurrency)),
            "brand_brief": req.brand_brief,
            "normalize_loudness": req.normalize_loudness,
            "plan_only": req.plan_only,
            "require_approval": req.require_approval,
            "use_fallback_planner": req.use_fallback_planner,
            "video_provider": req.video_provider,
            "batch_status": "running",
            "jobs": [],
        }
        graph = rt.scheduler.graphs["shihuaji"]
        await rt.store.create_run(
            "shihuaji",
            graph.entry_node,
            initial_state,
            budget={"limits": {"hero_video_shots": 300}},
            priority=80,
            run_id=run_id,
        )
        rt.scheduler.submit_background(run_id)
        rec = await rt.store.get_run(run_id)
        return {"ok": True, "run_id": run_id, "batch": _format_batch_record(rec) if rec else None}

    @router.post("/batches/{run_id}/produce")
    async def studio_produce_batch(run_id: str, req: ProduceBatchReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")

        state = dict(rec["state"])
        model_id = str(state.get("model_id") or "seedance_2_5")
        spec = LIBTV_MODELS.get(model_id, LIBTV_MODELS["seedance_2_5"])
        min_dur = int(spec["min_duration"])
        max_dur = int(spec["max_duration"])
        auto_dur = bool(state.get("auto_duration", True))
        cap_dur = max(min_dur, min(max_dur, int(state.get("duration", 28))))
        range_min = (
            max(min_dur, min(cap_dur, int(state["min_duration"])))
            if state.get("min_duration") is not None
            else min_dur
        )

        jobs = list(state.get("jobs") or [])
        for job in jobs:
            patch = req.edits.get(job["id"])
            if patch:
                orig_copy = str(job.get("copywriting") or "")
                if "copywriting" in patch and patch["copywriting"] is not None:
                    job["copywriting"] = str(patch["copywriting"])
                if "video_prompt" in patch and patch["video_prompt"] is not None:
                    job["video_prompt"] = str(patch["video_prompt"])
                if "duration" in patch and patch["duration"] is not None:
                    try:
                        job["duration"] = max(min_dur, min(max_dur, int(patch["duration"])))
                    except (TypeError, ValueError):
                        pass
                elif auto_dur and str(job.get("copywriting") or "") != orig_copy:
                    job["duration"] = estimate_copywriting_duration_sec(
                        str(job.get("copywriting") or ""),
                        min_duration=range_min,
                        max_duration=cap_dur,
                    )
                if job.get("duration") and job.get("video_prompt"):
                    job["video_prompt"] = sync_prompt_duration_spec(
                        str(job["video_prompt"]),
                        int(job["duration"]),
                    )
            if (req.only_job_id is None or job["id"] == req.only_job_id) and job.get("status") in {"planned", "failed"}:
                job["status"] = "pending"
                job["error"] = None
                job["detail"] = "等待微内核调度提交 LibTV…"

        state["jobs"] = jobs
        state["plan_only"] = False
        state["batch_status"] = "running"
        if req.only_job_id:
            state["only_job_id"] = req.only_job_id
        else:
            state.pop("only_job_id", None)
        if req.video_provider:
            state["video_provider"] = req.video_provider

        # Refresh references if provided so newly locked 3/4 refs are picked up
        if req.references:
            state["references"] = dict(req.references)
            # Re-run lock_references -> jump directly to produce_videos after validating refs?
            # Simpler & cleaner: resolve refs synchronously if paths exist, or run lock_references + skip draft.
            locked: list[dict[str, str]] = []
            slots = [
                ("protagonist", "主人公花花", "image"),
                ("storefront", "门头", "image"),
                ("lobby", "大厅", "image"),
                ("reference_audio", "参考音频", "audio"),
            ]
            for slot, label, kind in slots:
                src = str(req.references.get(slot) or "").strip()
                if not src or not Path(src).is_file():
                    if slot == "storefront":
                        continue
                    raise HTTPException(status_code=400, detail=f"请先上传并锁定「{label}」参考素材")
                final_src = src
                if kind == "audio":
                    trim_res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.MEDIA_PROCESS,
                            run_id=run_id,
                            node_name="produce.prepare_audio",
                            payload={
                                "operation": "prepare_reference_audio",
                                "file_path": src,
                                "output_dir": str(Path(state["work_dir"]) / "prepared_audio"),
                                "max_sec": 29.0,
                            },
                            input_files=[src],
                            idempotent=True,
                        ),
                        budget_state={},
                    )
                    final_src = str(trim_res.data.get("output_path") or src)
                locked.append({"slot": slot, "label": label, "kind": kind, "path": final_src, "original_path": src})
            state["locked_refs"] = locked

        await rt.store.update_run(
            run_id,
            status=RunStatus.QUEUED,
            current_node="produce_videos",
            state=state,
            budget=rec["budget"],
        )
        rt.scheduler.submit_background(run_id)
        updated = await rt.store.get_run(run_id)
        return {"ok": True, "run_id": run_id, "batch": _format_batch_record(updated) if updated else None}

    @router.post("/batches/{run_id}/cancel")
    async def studio_cancel_batch(run_id: str, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        task = rt.scheduler._active_tasks.get(run_id)
        if task and not task.done():
            task.cancel()
        rec = await rt.store.get_run(run_id)
        if rec:
            state = dict(rec["state"])
            state["batch_status"] = "failed"
            await rt.store.update_run(
                run_id,
                status=RunStatus.CANCELLED,
                current_node=rec["current_node"],
                state=state,
                budget=rec["budget"],
            )
        return {"ok": True, "run_id": run_id, "status": "CANCELLED"}

    @router.get("/chat/{session_id}")
    async def studio_chat_history(session_id: str, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        eff_sid = await _effective_session_id(rt, session_id)
        recent = await rt.store.get_recent_messages(eff_sid, limit=60)
        ui_messages: list[dict[str, Any]] = []
        for idx, msg in enumerate(recent, start=1):
            tool_names = [
                str(tc.get("type") or tc.get("name") or "")
                for tc in (msg.tool_calls or [])
                if isinstance(tc, dict)
            ]
            ui_messages.append(
                {
                    "id": f"m_{eff_sid}_{idx}",
                    "role": msg.role,
                    "text": msg.content,
                    "timestamp": msg.created_at,
                    "toolCalls": [t for t in tool_names if t],
                }
            )
        return {"ok": True, "session_id": session_id, "messages": ui_messages}

    @router.delete("/chat/{session_id}")
    async def studio_chat_reset(session_id: str, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        fact = await rt.store.get_fact("studio.chat_epoch", session_id)
        next_epoch = int((fact or {}).get("epoch", 0)) + 1
        await rt.store.put_fact("studio.chat_epoch", session_id, {"epoch": next_epoch})
        return {"ok": True, "session_id": session_id, "epoch": next_epoch}

    @router.post("/chat/{session_id}")
    async def studio_chat_send(session_id: str, req: StudioChatReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        eff_sid = await _effective_session_id(rt, session_id)
        preferred_provider, runtime_model, runtime_effort, llm_display = resolve_llm_route(
            req.llm_model, req.reasoning_effort
        )

        sess = await rt.store.get_session(eff_sid)
        if not sess:
            frozen = rt.memory.build_frozen_snapshot()
            await rt.store.upsert_session(eff_sid, preferred_provider, frozen)
            sess = await rt.store.get_session(eff_sid)
        else:
            await rt.store.upsert_session(eff_sid, preferred_provider, sess["frozen_memory"])
        assert sess is not None

        # Gather latest batch summary for structured_task_state (zero context guessing!)
        recent_runs = await rt.store.list_runs(limit=10)
        latest_batch = None
        for r in recent_runs:
            if r.get("workflow") == "shihuaji":
                full = await rt.store.get_run(r["run_id"])
                if full:
                    b = _format_batch_record(full)
                    latest_batch = {
                        "id": b["id"],
                        "status": b["status"],
                        "model_name": b["model_name"],
                        "jobs": [
                            {
                                "id": j.get("id"),
                                "region": j.get("region"),
                                "title": j.get("title"),
                                "status": j.get("status"),
                                "copywriting": j.get("copywriting"),
                                "error": j.get("error"),
                            }
                            for j in b["jobs"]
                        ],
                    }
                    break

        await rt.store.set_session_busy(eff_sid, True)
        try:
            user_msg = CanonicalMessage(role="user", content=req.message)
            await rt.store.append_message(eff_sid, user_msg)
            history = await rt.store.get_recent_messages(eff_sid, limit=16)

            base_system = (
                "你是 FVideo 自研多模态微内核平台的首席导演对话助手"
                "（由微内核 ContextCompiler + 有界长期记忆 + 热切路由器驱动）。\n"
                f"【当前底层大模型】{llm_display}（如用户询问当前模型或推理深度，如实告知）。\n\n"
                "【拾花集 2.1 SOP 核心规范】\n"
                "- 品牌与品类：拾花集珠宝（繁体：拾花集珠寶），广东源头直营 3000㎡ 拱顶天然翡翠大展厅。\n"
                "- 品类铁律：翡翠是翡翠，玉一般是和田玉，两回事严禁混为一谈"
                "（口播严禁出现爱玉/玉友/买玉/挑好玉/玉石）。\n"
                "- 活人口播：前 3 秒（前 16 字内）必带明确地区/城市标识；写 4–6 句带「？/！/。」"
                "完整情绪短句，每条聚焦 1 个钩子，禁止电报体；禁用词：中国台湾/四会/图册/A货/溢价/"
                "评论区扣/千平/工厂价/家人们及阿拉伯数字；结尾必带「拾花集珠宝，拾花集里，拾美好」。\n"
                "- 24 套终版母版库（P01–P12 老彭 + Z01–Z12 张圆圆）与 3/4 要素灵活兼容，"
                "支持 11 个海外市场与 5 款 LibTV 视频模型（seedance_2_5 / flash / draft / magi_2 / wan_3_0）。\n"
                "- 支持微内核热切 Codex (gpt-6.2-sol)、AG 反重力 (agy:gemini-4-neon / "
                "agy:claude-opus-5-5 / agy:claude-sonnet-5-5 / agy:gemini-4-hydrogen) 与云端模型。\n\n"
                "【可执行工作台动作（放进 actions 数组，无需操作时返回 []）】\n"
                "1. update_settings：payload_json 可含 brand_brief, regions, template_id, llm_model, "
                "reasoning_effort, model_id, ratio, resolution, auto_duration(bool，默认true随文案自动定秒), "
                "min_duration(4-30，自动模式下为动态时长下限，如25), duration(4-30，自动模式下为动态时长上限，如28), "
                "enable_sound, variants_per_region(1-20，每地区生成不同口播文案与分镜的独立视频数量)。\n"
                "2. update_job_script：payload_json 含 job_id, copywriting, video_prompt。\n"
                "3. launch_adk：payload_json 含 plan_only(bool，true=只出文案不扣费，false=生视频), "
                "可选 regions, brand_brief。\n\n"
                "请严格按 JSON Schema 返回 reply 和 actions。"
            )

            compiled = rt.context_compiler.compile(
                base_system_prompt=base_system,
                frozen_memory=sess["frozen_memory"],
                active_skill_docs=[],
                structured_task_state={"workspace": req.workspace_context, "latest_batch": latest_batch},
                rolling_summary=sess.get("summary_text") or "",
                recent_messages=history,
            )

            if req.offline_fallback:
                structured = {
                    "reply": f"微内核导演助手已就绪（离线验证模式 · {llm_display}）。",
                    "actions": [],
                }
                provider_used = preferred_provider
            else:
                payload: dict[str, Any] = {"messages": compiled, "prompt": req.message}
                if runtime_model:
                    payload["model"] = runtime_model
                if runtime_effort:
                    payload["reasoning_effort"] = runtime_effort
                res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_STRUCTURED,
                        run_id=f"studio_chat_{eff_sid}",
                        node_name="studio.director_chat",
                        payload=payload,
                        output_schema=DIRECTOR_CHAT_SCHEMA,
                        preferred_provider=preferred_provider,
                        idempotent=False,
                        timeout_sec=240,
                    ),
                    budget_state={},
                )
                structured = dict(res.data)
                provider_used = res.provider

            reply_text = str(structured.get("reply") or "好的，已为你同步处理。")
            parsed_actions: list[dict[str, Any]] = []
            for raw_act in structured.get("actions") or []:
                if not isinstance(raw_act, dict):
                    continue
                act_type = str(raw_act.get("type") or "").strip()
                if not act_type:
                    continue
                try:
                    act_payload = json.loads(str(raw_act.get("payload_json") or "{}"))
                    if not isinstance(act_payload, dict):
                        act_payload = {}
                except json.JSONDecodeError:
                    act_payload = {}
                parsed_actions.append({"type": act_type, "payload": act_payload})

            assistant_msg = CanonicalMessage(
                role="assistant",
                content=reply_text,
                tool_calls=parsed_actions or None,
                provider_used=provider_used,
            )
            await rt.store.append_message(eff_sid, assistant_msg)
        finally:
            await rt.store.set_session_busy(eff_sid, False)

        if req.distill_memory and not req.offline_fallback:
            recent_for_mem = await rt.store.get_recent_messages(eff_sid, limit=8)
            rt.memory_distiller.schedule_distillation(eff_sid, recent_for_mem)

        ui_msg = {
            "id": f"a_{uuid.uuid4().hex[:8]}",
            "role": "assistant",
            "text": reply_text,
            "timestamp": _utc_now(),
            "toolCalls": [a["type"] for a in parsed_actions],
        }
        return {
            "ok": True,
            "session_id": session_id,
            "provider": provider_used,
            "active_model": llm_display,
            "message": ui_msg,
            "actions": parsed_actions,
        }

    return router
