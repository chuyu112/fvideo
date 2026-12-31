"""
Unified Studio Control Plane routes mounted on `server/app.py`.

Replaces the legacy Google ADK CLI bridge (`backend/fvideo_engine.py`) and Node.js Pi Agent
(`pi_agent/pi_director_harness.mjs`) with 100% native microkernel execution:
  - Runs persisted in `StateStore` (`runs` table) & scheduled by `GraphScheduler`
  - 右侧导演台已改到独立 Pi 进程。这里的 `/chat` 只留给旧调用；新的查询、改设置和派单走 `/director/*`
  - Model hot-switching & circuit-broken routing via `CapabilityRouter` + `GuardedExecutor`
  - Real-time UI events streamed over existing `/api/v1/events/stream` SSE
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import time
import uuid
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Literal
from weakref import WeakValueDictionary

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from workflows.task_origin import task_origin
from kernel.graph import ExecutionContext
from kernel.models import CanonicalMessage, CapabilityRequest, CapabilityType, RunStatus
from plugins.custom.flova_cli import (
    check_flova_auth,
    run_flova_login,
)
from plugins.custom.grok_auth import (
    check_grok_auth,
    run_grok_login,
)
from plugins.custom.jimeng_audio import (
    AUDIO_ROUTING_MODES,
    check_jimeng_auth,
    run_jimeng_login,
)
from plugins.custom.libtv_cli import (
    DEFAULT_ENABLE_SOUND,
    DEFAULT_IMAGE_MODEL_ID,
    DEFAULT_IMAGE_QUALITY,
    DEFAULT_IMAGE_RATIO,
    DEFAULT_VIDEO_MODEL_ID,
    DEFAULT_VIDEO_RATIO,
    DEFAULT_VIDEO_RESOLUTION,
    LIBTV_IMAGE_MODELS,
    LIBTV_MODELS,
    MAX_VIDEO_COUNT,
    MIN_VIDEO_COUNT,
    check_libtv_auth,
    detect_image_aspect_ratio,
    find_libtv_checkpoints,
    normalize_image_quality,
    normalize_image_ratio,
    normalize_ratio,
    normalize_resolution,
    run_libtv_login,
)
from server.color_fix_api import register_color_fix_routes
from server.director_tasks import (
    apply_settings,
    director_side_busy,
    merge_dispatch,
    query_workspace,
    read_json,
    release_director_queue,
)
from server.libtv_pricing import get_libtv_pricing, video_estimate
from server.runway_api import build_runway_router
from server.runway_tasks import RunwayTasks
from server.studio_history import history_subtitle_fallback, sync_studio_history_if_changed
from server.studio_master import save_clean_master
from server.studio_recreate import local_copy
from server.studio_settings import load_studio_settings, save_studio_settings
from server.subtitle_removal_api import LABELS as REMOVAL_LABELS
from server.subtitle_removal_api import RemovalOptions, removal_router
from server.task_edits import (
    burned_mode,
    edit_record,
    remember_captions,
    retime_captions,
    save_edit,
    save_movie,
    selected_job,
    staged_subtitle_export,
    with_local_edits,
    with_rendered_tracks,
)
from server.task_materials import Layer, compose, shift_captions
from showroom_copy.language import speech_language_issue
from showroom_copy.pacing import minimum_seconds, spoken_limit
from showroom_copy.wording import (
    first_sentence,
    simplified_speech,
)
from transports.cli_runner import resolve_cli_binary
from transports.media_pool import resolve_media_binary
from workflows import (
    free_copy,
    free_topics,
    jade_remix,
    libtv_reference,
    region_agents,
    storyboard_format,
    studio_outfit,
    wardrobe_catalog,
)
from workflows.audio_pipeline import VALID_ROUTING_MODES, run_commercial_seed_audio_pipeline
from workflows.clean_script_engine import (
    DEFAULT_HOST_SHARE_TENTHS,
    assign_opening_shots,
    assign_role_modes,
    assign_showroom_beats,
    assign_showroom_element_sets,
    clamp_host_share_tenths,
)
from workflows.delivery_names import delivery_base, version_stem
from workflows.pronunciation import PronunciationMode, saved_mode
from workflows.pronunciation_lexicon import reading_notes, save_note
from workflows.shihuaji import (
    SKELETON_JOB_FIELDS,
    NarrativeDraftError,
    NarrativeEngine,
    active_video_batches,
    format_elapsed_sec,
    format_stage_timings,
    narrative_job_preview,
    plan_copy_slots,
    ready_copy_issues,
    template_role,
    track_opening,
    unchanged_replay,
)
from workflows.shihuaji_assets import (
    DEFAULT_CODEX_MODEL,
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_WARDROBE_MODE,
    MAX_VARIANTS_PER_REGION,
    MIN_VARIANTS_PER_REGION,
    SHOT_STORYBOARD_HEADING_RE,
    _count_spoken_chars,
    apply_skeleton_copy_edits,
    build_wardrobe_tryon_prompt,
    calculate_stage2_timeline,
    copy_issues,
    detect_prompt_ref_slots,
    ensure_mandarin_voice,
    get_region_profile,
    is_cantonese_profile,
    list_llm_models,
    list_preset_regions,
    load_skeleton_library,
    normalize_skeleton_items,
    normalize_skeleton_mode,
    normalize_wardrobe_items,
    normalize_wardrobe_mode,
    pace_spoken_shots,
    replace_shot_dialogue,
    resolve_llm_route,
    resolve_skeleton_pool,
    save_skeleton_library,
    select_skeletons_for_batch,
    skeleton_brief_summary,
    skeleton_workspace,
    speech_capacity_issue,
    spoken_issue,
    sync_prompt_duration_spec,
    validate_shot_dialogue,
)
from workflows.storyboard_format import normalize_storyboard
from workflows.studio_subtitles import download_subtitles, prepare_subtitles, read_subtitle_sidecar
from workflows.wardrobe_quality import (
    REVIEW_BATCH_SIZE,
    ReviewItem,
    allowed_protagonist,
    load_ratings,
    rate_current_wardrobe,
    review_wardrobe_items,
)

if TYPE_CHECKING:
    from server.app import ControlPlaneRuntime

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _outputs_dir() -> Path:
    override = os.environ.get("FVIDEO_WORKSPACE", "").strip()
    d = Path(override) / "outputs" if override else _project_root() / "workspace" / "fvideo_app" / "outputs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _batch_runs_dir() -> Path:
    override = os.environ.get("FVIDEO_WORKSPACE", "").strip()
    d = Path(override) / "runs" if override else _project_root() / "workspace" / "fvideo_app" / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


_ADK_LABEL = re.compile(r"google[-\s]?adk|\bADK\b", re.IGNORECASE)


def _clean_model_label(llm_model: str, reasoning_effort: str, stored_display: str = "") -> str:
    """Display label for a model. Never keep the retired Google ADK name."""
    _, _, _, fresh = resolve_llm_route(
        llm_model or DEFAULT_LLM_MODEL,
        reasoning_effort or DEFAULT_REASONING_EFFORT,
    )
    stored = (stored_display or "").strip()
    if stored and not _ADK_LABEL.search(stored):
        return stored
    return fresh


def _choice_block(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _format_live_choice(title: str, block: dict[str, Any]) -> str:
    model_id = str(block.get("model_id") or "").strip() or "未选择"
    effort = str(block.get("reasoning_effort") or "").strip() or "未选择"
    provider = str(block.get("provider_name") or "").strip()
    name = str(block.get("model_name") or "").strip()
    badge = str(block.get("badge") or "").strip()
    bits = [f"- {title}："]
    if provider:
        bits.append(f"提供方 {provider}，")
    if name:
        bits.append(f"模型 {name}，")
    bits.append(f"id={model_id}，推理深度={effort}。")
    if badge:
        bits.append(f"界面显示「{badge}」。")
    return "".join(bits)


def director_workbench_selection(workspace: dict[str, Any] | None, director_model: str, director_effort: str) -> str:
    """Live left-panel copy model and right-panel director model. History must not override this."""
    ws = workspace or {}
    copy = _choice_block(ws.get("copy_storyboard"))
    director = _choice_block(ws.get("director"))
    if not copy.get("model_id"):
        legacy_copy = str(ws.get("copy_model_id") or "").strip()
        if legacy_copy:
            copy = {
                "model_id": legacy_copy,
                "reasoning_effort": ws.get("copy_reasoning_effort") or "",
                "provider_name": ws.get("copy_provider_name") or "",
                "model_name": ws.get("copy_model_name") or "",
                "badge": ws.get("copy_badge") or "",
            }
    if not director.get("model_id"):
        director = {
            "model_id": str(ws.get("director_llm_model") or director_model or "").strip(),
            "reasoning_effort": str(ws.get("director_reasoning_effort") or director_effort or "").strip(),
            "provider_name": ws.get("director_provider_name") or "",
            "model_name": ws.get("director_model_name") or "",
            "badge": ws.get("director_badge") or "",
        }
    copy_line = _format_live_choice("文案与分镜（左侧面板，当前选中）", copy)
    director_line = _format_live_choice("导演台（右侧面板，当前用来回答）", director)
    return (
        "【当前界面选择】下面两行是用户发问这一刻界面上的值。回答现在用什么模型时，只复述这两行。\n"
        f"{copy_line}\n"
        f"{director_line}\n"
        "左侧文案模型和右侧导演台是两套选择，不要混成一个。"
        "不要读 last_run_config.json、manifest.json，也不要使用历史批次里的 llm_model 或 adk_pipeline。"
        "旧的 pi_session.json 和 pi_chat_payload.json 已归档，不能当成当前状态。"
        "那些文件里的模型可能是导演台自己，或更早一次任务，不是左侧文案模型。"
        "本次请求若带 llm_model，那个字段只表示导演台，不表示文案模型。"
        "记录里的 google-adk 是已停用的旧标签，当前流水线是 FMcore，不是 Google ADK。\n"
    )


def _prompt_preview(job: dict, state: dict) -> dict:
    """Show the same first line the provider will receive, without changing the editable copy."""
    from transports.media_pool import MediaProcessPool

    job = dict(job, pronunciation_mode=saved_mode(job, state))
    job.pop("draft_subtitles", None)
    if "before secure TLS connection was established" in str(job.get("error") or ""):
        job["error"] = "连接 LibTV 时网络中断，请核对原任务的受理状态。"

    # The official CLI records cloud completion before starting the separate download.
    # Expose that interval without changing persisted job state or polling LibTV from the UI.
    if (job.get("status") == "running" and state.get("task_index") and state.get("work_dir")
            and state.get("libtv_project_id") and job.get("id") and state.get("count", 1) == 1):
        try:
            nodes = find_libtv_checkpoints(
                Path(state["work_dir"]) / "libtv_work", project_id=state["libtv_project_id"],
                model_id=state.get("model_id", ""),
            )
            node = next((item for item in nodes if item.get("job_id") == job["id"]), None)
            if node and node.get("cloud_completed"):
                job["cloud_completed"] = True
                job["detail"] = "LibTV 已生成，正在下载成片"
            elif node and node.get("recovering"):
                job["cloud_recovering"] = True
                job["detail"] = "正在核对 LibTV 原任务，有成片将直接下载"
            elif node and node.get("replacement_attempted"):
                job["detail"] = "原任务未出片，已补交一次，正在跟踪补交结果"
        except OSError:
            pass  # The download may have just removed its checkpoint.
    region = str(job.get("region") or next(iter(state.get("regions") or []), ""))
    if MediaProcessPool.subtitle_script_for_region(region) == "zh_hant":
        # These are independent projections. Do not rewrite a previously submitted job.
        job = dict(job)
        job["subtitle_copywriting"] = MediaProcessPool.convert_chinese_script(
            str(job.get("copywriting") or ""), "zh_hant",
        )
    video = state.get(libtv_reference.SLOT) if state.get("model_id") in libtv_reference.SUPPORTED_MODELS else None
    if state.get("history_imported") or not job.get("video_prompt") or job.get("status") in {"running", "done"}:
        return job
    # LibTV orders mixed2video inputs as image -> video -> audio, so the gray
    # reference video takes slot (image_count + 1) right before reference_audio.
    # The render path recomputes the final number from the actual uploaded node keys.
    number = 2
    if video:
        refs = {r.get("slot") for r in state.get("locked_refs") or []}
        extras = [
            r for r in job.get("showcase_refs") or []
            if isinstance(r, dict) and r.get("id") and r.get("path") and Path(r["path"]).is_file()
        ]
        slots = detect_prompt_ref_slots(job["video_prompt"])
        if extras:
            slots = ["protagonist", "lobby", "reference_audio"]
            if not job.get("is_three_ref"):
                slots.append("storefront")
        image_count = len(extras) + sum(slot in refs for slot in slots if slot != "reference_audio")
        number = max(2, 1 + image_count)
    prompt = libtv_reference.bind_reference(job["video_prompt"], selected=bool(video), video_index=number)
    return {**job, "video_prompt": prompt}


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

    model_id = str(state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
    model_name = str(LIBTV_MODELS.get(model_id, {}).get("name") or "Wan 3.0")
    llm_model = str(state.get("llm_model") or DEFAULT_CODEX_MODEL)
    reasoning_effort = str(state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
    llm_display = _clean_model_label(
        llm_model,
        reasoning_effort,
        str(state.get("llm_display") or ""),
    )
    regions = [str(r) for r in (state.get("regions") or [])]
    jobs = list(state.get("jobs") or [])
    if not jobs:
        jobs = narrative_job_preview(run_rec["run_id"], state, stopped=batch_status == "failed")
        if batch_status == "failed" and any(job["video_prompt"] for job in jobs):
            batch_status = "partial"
    origin = task_origin(run_rec["run_id"], state, display=True)
    if origin:
        jobs = [dict(job, task_origin=origin) for job in jobs]
    plan_elapsed_sec = state.get("plan_elapsed_sec")
    plan_elapsed_text = format_elapsed_sec(plan_elapsed_sec) if plan_elapsed_sec is not None else None
    pipeline_name = "自由文案" if state.get("free_copy") else "拾花集2.1 SOP"
    pipeline_label = f"FMcore · {llm_display} · {pipeline_name}"
    if plan_elapsed_text:
        pipeline_label += f" · 文案耗时 {plan_elapsed_text}"

    return {
        "id": run_rec["run_id"],
        "history_imported": bool(state.get("history_imported")),
        "name": str(state.get("batch_name") or f"拾花集2.1_{'·'.join(regions[:3])}"),
        "created_at": str(state.get("created_at") or run_rec.get("updated_at") or _utc_now()),
        "status": batch_status,
        "run_status": run_status,
        "independent_task": bool(state.get("task_index")),
        "libtv_reference_video": (
            state.get(libtv_reference.SLOT) if model_id in libtv_reference.SUPPORTED_MODELS else None
        ),
        "has_core_references": {"protagonist", "lobby", "reference_audio"} <= {
            ref["slot"] for ref in state.get("locked_refs") or []
        },
        "early_video_available": run_rec["run_id"] in active_video_batches or (
            run_rec.get("current_node") == "produce_videos"
            and run_status in {RunStatus.QUEUED.value, RunStatus.RUNNING.value}
        ),
        "adk_pipeline": pipeline_label,
        "plan_elapsed_sec": plan_elapsed_sec,
        "plan_elapsed_text": plan_elapsed_text,
        "llm_model": llm_model,
        "reasoning_effort": reasoning_effort,
        "model_id": model_id,
        "model_name": model_name,
        "video_provider": str(state.get("video_provider") or "libtv.cli"),
        "ratio": str(state.get("ratio") or DEFAULT_VIDEO_RATIO),
        "duration": int(state.get("duration", 28)),
        "min_duration": state.get("min_duration"),
        "auto_duration": bool(state.get("auto_duration", True)),
        "pronunciation_mode": saved_mode({}, state),
        "resolution": str(state.get("resolution") or DEFAULT_VIDEO_RESOLUTION),
        "enable_sound": bool(state.get("enable_sound", DEFAULT_ENABLE_SOUND)),
        "count": int(state.get("count", 1)),
        "variants_per_region": int(state.get("variants_per_region", 1)),
        "enable_portrait_check": bool(state.get("enable_portrait_check", True)),
        "concurrency": int(state.get("concurrency", 2)),
        "free_copy": bool(state.get("free_copy")),
        "free_copy_place": state.get("free_copy_place") or "",
        "brand_brief": str(state.get("brand_brief") or ""),
        "normalize_loudness": bool(state.get("normalize_loudness", False)),
        "skeleton_mode": state.get("skeleton_mode"),
        "nextSequentialIndex": state.get("skeleton_next_index"),
        "host_share_tenths": clamp_host_share_tenths(state.get("host_share_tenths")),
        "two_stage_copy": state.get("two_stage_copy", False),
        "wardrobe_mode": normalize_wardrobe_mode(state.get("wardrobe_mode") or DEFAULT_WARDROBE_MODE),
        "wardrobe_count": len(state.get("wardrobe_refs") or state.get("protagonist_wardrobe") or []),
        "references": list(state.get("locked_refs") or []),
        "jobs": [_prompt_preview(job, state) for job in jobs],
        "gate_failures": list(state.get("gate_failures") or []),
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


class PronunciationNote(BaseModel):
    word: str
    pinyin: str | None  # Explicit null removes a note.


class ProbeAudioReq(BaseModel):
    path: str


async def _automatic_reference(
    model: str, resolution: str, ratio: str, *, pricing: dict | None = None, previous: dict | None = None,
) -> dict | None:
    if model not in libtv_reference.SUPPORTED_MODELS:
        return None
    if pricing is None:
        pricing = await get_libtv_pricing()
    try:
        return await asyncio.to_thread(libtv_reference.select_video, pricing, model, resolution, ratio, previous)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _reference_awaiting_recovery(state: dict) -> bool:
    """A saved node may be recovered by job ID even if a new attachment changes its hash."""
    if state.get("model_id") not in libtv_reference.SUPPORTED_MODELS:
        return False
    standalone = bool(state.get("task_index"))
    project = str(state.get("libtv_project_id") or "")
    if not standalone and not project:
        return False
    base = Path(state["work_dir"]) if standalone else Path(state["outputs_dir"]).parent
    checkpoints = find_libtv_checkpoints(base / "libtv_work", project_id=project, model_id=state["model_id"])
    return any(node.get("submitted", True) for node in checkpoints)


class CreateBatchReq(BaseModel):
    free_copy: bool | None = None
    free_copy_place: str = Field(default="", max_length=96)
    references: dict[str, str] = Field(default_factory=dict)
    protagonist_wardrobe: list[dict[str, Any]] = Field(default_factory=list)
    wardrobe_mode: str = DEFAULT_WARDROBE_MODE
    wardrobe_start_index: int = 0
    skeleton_mode: str | None = None
    skeleton_start_index: int | None = Field(default=None, ge=0)
    skeleton_pool: list[str | dict[str, Any]] | None = None
    host_share_tenths: int = Field(default=DEFAULT_HOST_SHARE_TENTHS, ge=1, le=9)
    two_stage_copy: bool = True
    regions: list[str] = Field(min_length=1)
    variants_per_region: int = 1
    llm_model: str = DEFAULT_LLM_MODEL
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    duration: int = 30
    min_duration: int | None = None
    auto_duration: bool = True
    pronunciation_mode: PronunciationMode = "terms"
    ratio: str = DEFAULT_VIDEO_RATIO
    model_id: str = DEFAULT_VIDEO_MODEL_ID
    resolution: str = DEFAULT_VIDEO_RESOLUTION
    enable_sound: bool = DEFAULT_ENABLE_SOUND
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


class RegenerateCopyReq(BaseModel):
    free_copy: bool | None = None
    skeleton_id: str = ""
    only_stage2: bool = False
    title: str | None = None
    copywriting: str | None = None
    guest_copy: str | None = None
    pivot_line: str | None = None
    spokesperson_copy: str | None = None
    duration: int | None = Field(default=None, ge=4)


class ProduceBatchReq(BaseModel):
    edits: dict[str, dict[str, Any]] = Field(default_factory=dict)
    references: dict[str, str] = Field(default_factory=dict)
    protagonist_wardrobe: list[dict[str, Any]] | None = None
    wardrobe_mode: str | None = None
    wardrobe_start_index: int | None = None
    only_job_id: str | None = None
    job_ids: list[str] | None = None
    video_provider: str | None = None
    model_id: str | None = None
    ratio: str | None = None
    resolution: str | None = None
    enable_sound: bool | None = None
    count: int | None = None
    normalize_loudness: bool | None = None


class DeleteJobsReq(BaseModel):
    job_ids: list[str] = Field(min_length=1)


class EditJobReq(BaseModel):
    pronunciation_mode: PronunciationMode | None = None
    title: str | None = None
    copywriting: str | None = None
    video_prompt: str | None = None
    duration: int | None = Field(default=None, ge=4)
    outfit_id: str | None = None
    outfit_name: str | None = None
    outfit_path: str | None = None
    sync_prompt: bool | None = None
    sync_mode: Literal["auto", "inplace", "rewrite"] = "auto"


class SubtitleDownloadReq(BaseModel):
    subtitle_text: str | None = Field(None, max_length=20000)
    english_subtitle_text: str | None = Field(None, max_length=20000)
    zh_script: Literal["original", "zh_hans", "zh_hant"] = "original"
    bilingual: bool = True
    font_size: int = Field(13, ge=8, le=24)
    en_font_size: int = Field(10, ge=6, le=20)
    zh_y_pos: int = Field(-430, ge=-800, le=200)
    en_y_pos: int = Field(-560, ge=-850, le=100)


class RepairDeliveryReq(BaseModel):
    expected_output_path: str = Field(min_length=1)


class PostEditJobReq(BaseModel):
    # Local editing, caption tools and restore_original use a single task-bound endpoint.
    operation: str
    materials: list[Layer] = Field(default_factory=list, max_length=32)
    mute_original: bool = Field(False, strict=True)
    preview_only: bool = Field(False, strict=True)
    save_final: bool = Field(False, strict=True)
    start_sec: float = Field(0.0, allow_inf_nan=False)
    end_sec: float | None = Field(None, allow_inf_nan=False)
    frame_scale: float = Field(1.0, ge=0.1, le=10, strict=True, allow_inf_nan=False)
    frame_x: float = Field(0.0, strict=True, allow_inf_nan=False)
    frame_y: float = Field(0.0, strict=True, allow_inf_nan=False)
    voice_in_sec: float = Field(0.0, ge=0, strict=True, allow_inf_nan=False)
    voice_out_sec: float | None = Field(None, gt=0, strict=True, allow_inf_nan=False)
    voice_offset_sec: float = Field(0.0, ge=0, strict=True, allow_inf_nan=False)
    voice_speed: float = Field(1.0, ge=0.5, le=2, strict=True, allow_inf_nan=False)
    voice_gain_db: float = Field(0.0, ge=-18, le=12, strict=True, allow_inf_nan=False)
    background_path: str | None = None
    background_in_sec: float = Field(0.0, ge=0, strict=True, allow_inf_nan=False)
    cut_ranges: list[list[float]] | None = None
    cut_ranges_text: str | None = None
    expected_output_path: str | None = None
    audio_path: str | None = None
    replacement_path: str | None = None
    editroom_project_path: str | None = None
    editroom_project_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    font_family: Literal["黑体", "宋体", "苹方", "楷体", "新青年体", "大黑简繁"] = "黑体"
    clip_paths: list[str] | None = None
    crop_top_ratio: float = 0.0
    crop_bottom_ratio: float = 0.0
    keep_silent_track: bool = True
    subtitle_text: str | None = None
    zh_script: str = "original"  # original | zh_hans | zh_hant
    bilingual: bool = False
    english_subtitle_text: str | None = None
    align_with_asr: bool = False
    font_size: int = 13
    en_font_size: int | None = 10
    subtitle_color: str = Field("#FFFFFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    outline_color: str = Field("#000000", pattern=r"^#[0-9A-Fa-f]{6}$")
    outline_width: float | None = Field(None, ge=0, le=8, allow_inf_nan=False)
    background_color: str = Field("#000000", pattern=r"^#[0-9A-Fa-f]{6}$")
    background_opacity: float = Field(0, ge=0, le=1, allow_inf_nan=False)
    mask_bottom_ratio: float = 0.0
    upscale_1080p: bool = True
    target_fps: int = 30
    preset_style: str = "jianying_9x16"
    zh_y_pos: int = -430
    en_y_pos: int = -560
    export_srt_files: bool = True
    bottom_ratio: float = 0.16
    blur_strength: int = 12
    subtitle_removal: RemovalOptions | None = None
    resolution: str = "480p"
    enable_sound: bool = True
    model_id: str = "seedance_2_5_flash"
    prompt: str = ""
    video_provider: str = "libtv.cli"


class DoubaoTTSConfigReq(BaseModel):
    api_key: str | None = None
    app_id: str | None = None
    access_key: str | None = None
    default_speaker: str | None = None
    resource_id: str | None = None


_PROMPT_DURATION_HEADER_LINE_RE = re.compile(r"^\s*【本条视频总时长：[^\n】]*】\s*")
_QUOTE_FLEX_CHARS = frozenset("「」『』“”‘’\"'")
_COPY_COMPARE = str.maketrans({**dict.fromkeys(_QUOTE_FLEX_CHARS, '"'), ":": "："})
_TIMED_DIALOGUE_LINE_RE = re.compile(r"(?m)^[\d.]+\s*[-–—]\s*[\d.]+\s*秒\s*[｜|]\s*(.+)$")
_PROMPT_TIME_RANGE_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)(\s*(?:秒|s)?\s*[-–—~～至−]\s*)(\d+(?:\.\d+)?)(?=\s*(?:秒|s\b))"
)
_LABELED_SPOKEN_LINE_RE = re.compile(
    r"(?m)^([ \t\-*•]*(?:本段完整口播|声音与口播|完整口播|同步对白|口播台词|画外音台词)"
    r"(?:[（(][^）)\n]*[）)])?[：:])[ \t]*([^\n]+)$"
)
_QUOTED_SPOKEN_PREFIX_RE = re.compile(
    r"(?:逐字口播|花花(?:同步)?对白|富婆(?:同步)?对白|同步对白|花花画外音|富婆画外音|"
    r"画外音|口播|旁白|迎镜说|开口说|从容说完|对着镜头说|笑着说|接着说|直视镜头说|说完|说)"
    r"(?:[（(][^）)\n]*[）)])?[：:]?\s*([「“])"
)


def strip_prompt_duration_header(prompt: str) -> str:
    """Return prompt body with the auto-managed leading duration header removed."""
    return _PROMPT_DURATION_HEADER_LINE_RE.sub("", libtv_reference.clean_prompt(prompt or "")).strip()


def _copy_key(text: str) -> str:
    return re.sub(r"\s+", "", simplified_speech(text).translate(_COPY_COMPARE))


def _speaker_lines(copy: str) -> list[str]:
    parts = [
        match[0].strip()
        for match in re.finditer(r"(?:花花|富婆)[：:].*?(?=(?:花花|富婆)[：:]|\Z)", copy, re.DOTALL)
    ]
    return parts if len(parts) > 1 and _copy_key("".join(parts)) == _copy_key(copy) else []


def _prompt_has_copy(prompt: str, copy: str, parts: list[str]) -> bool:
    if SHOT_STORYBOARD_HEADING_RE.search(prompt):
        return not validate_shot_dialogue(prompt, copy)
    normalized = _copy_key(prompt)
    if copy and _copy_key(copy) in normalized:
        return True
    end = 0
    for part in _speaker_lines(copy) or parts:
        key = _copy_key(part)
        start = normalized.find(key, end)
        if not key or start < 0:
            return False
        end = start + len(key)
    return bool(end)


def _invalidate_translation(job: dict[str, Any]) -> None:
    job.pop("draft_subtitles", None)
    job.pop("subtitle_timing_source", None)
    job.pop("subtitle_ass_path", None)
    job.pop("subtitle_tracks", None)
    job["hook"] = first_sentence(str(job.get("copywriting") or ""))
    job.pop("social_copy", None)
    job["english_copywriting"] = ""
    job["subtitle_zh_path"] = job["subtitle_en_path"] = None


def _edited_duration(job: dict[str, Any], lower: int, upper: int, *, retime: bool = False) -> int:
    text = str(job.get("copywriting") or "")
    if job.get("skeleton_id") == "FREE":
        text = storyboard_format.spoken_copy_text(text, str(job.get("video_prompt") or ""))
        upper = min(upper, free_copy.MAX_SECONDS)
        lower = max(lower, 4)
        if retime:
            return max(lower, free_copy.natural_duration(text, _count_spoken_chars(text), upper))
    count = _count_spoken_chars(text)
    required = minimum_seconds(count)
    if required > upper and job.get("skeleton_id") == "FREE":
        # The editor can store a text-only draft. Production rechecks capacity.
        return upper
    if required > upper:
        raise HTTPException(
            status_code=422,
            detail=f"{count} 字至少需要 {required} 秒，当前模型最多 {upper} 秒，请精简至 {spoken_limit(upper)} 字以内",
        )
    return max(lower, required, min(upper, int(job.get("duration") or lower)))


def _refresh_timeline(job: dict[str, Any]) -> None:
    try:
        job["storyboard_timeline"] = calculate_stage2_timeline(job)
    except (KeyError, TypeError, ValueError):
        # Unfinished drafts must never keep their previous timing.
        job.pop("storyboard_timeline", None)


def _review_script(job: dict[str, Any]) -> list[str]:
    issues = ready_copy_issues(job)
    prompt = str(job.get("video_prompt") or "")
    if prompt and not SHOT_STORYBOARD_HEADING_RE.search(prompt):
        parts = [str(job.get(k) or "") for k in ("guest_copy", "pivot_line", "spokesperson_copy")]
        if not _prompt_has_copy(prompt, str(job.get("copywriting") or ""), parts):
            issues.append("分镜中的台词与当前口播不一致，请同步台词或重出分镜")
    return issues


def _fit_prompt_duration(
    prompt: str, previous_duration: int | None, duration: int,
) -> str:
    if isinstance(previous_duration, int) and previous_duration >= 4 and previous_duration != duration:
        # Keep an explicitly authored hold in imported, unstructured prompts.
        old_hold = "花花连续口播至" not in prompt and bool(re.search(r"[闭閉]唇(?:微笑)?(?:定格)?[^\n]*\s*[无無]台[词詞]|闭唇定格", prompt))
        old_end = previous_duration - int(old_hold)
        new_end = duration - int(old_hold)

        def shift(value: str) -> str:
            seconds = float(value)
            if seconds <= old_end:
                return str(round(seconds * new_end / old_end, 3))
            if seconds <= previous_duration:
                return str(seconds + duration - previous_duration)
            return value

        prompt = _PROMPT_TIME_RANGE_RE.sub(lambda m: f"{shift(m[1])}{m[2]}{shift(m[3])}", prompt)
        prompt = re.sub(r"(?<![\d.])(\d+(?:\.\d+)?)(?=\s*秒(?:前|，切|，转|切))", lambda m: shift(m[1]), prompt)
        prompt = re.sub(
            r"((?:总长|總長|总时长|總時長)[：:\s]*)(\d+(?:\.\d+)?)(?=\s*秒)",
            lambda m: f"{m[1]}{shift(m[2])}", prompt,
        )
    return sync_prompt_duration_spec(prompt, duration)


def split_copy_into_three_acts(copy_text: str) -> tuple[str, str, str]:
    """Split arbitrary spoken copy into 3 non-empty acts for Stage-2 timeline/prompt sync."""
    text = re.sub(r"\s+", " ", copy_text).strip()
    if not text:
        return ("", "", "")
    lines = [line.strip() for line in copy_text.strip().splitlines() if line.strip()]
    if len(lines) == 3:
        return (lines[0], lines[1], lines[2])
    sentences = [s.strip() for s in re.findall(r"[^。！？!?；;\n]+[。！？!?；;\n]?", text) if s.strip()]
    if len(sentences) >= 3:
        total = sum(len(s) for s in sentences)
        act1_cut = 1
        acc = len(sentences[0])
        while act1_cut < len(sentences) - 2 and acc < total * 0.28:
            acc += len(sentences[act1_cut])
            act1_cut += 1
        act2_cut = act1_cut + 1
        acc2 = len(sentences[act1_cut])
        while act2_cut < len(sentences) - 1 and (acc + acc2) < total * 0.72:
            acc2 += len(sentences[act2_cut])
            act2_cut += 1
        return (
            "".join(sentences[:act1_cut]).strip(),
            "".join(sentences[act1_cut:act2_cut]).strip(),
            "".join(sentences[act2_cut:]).strip(),
        )
    n = len(text)
    if n < 3:
        return (text, text, text)
    c1 = max(1, round(n * 0.30))
    c2 = max(c1 + 1, min(n - 1, round(n * 0.72)))
    return (text[:c1].strip(), text[c1:c2].strip(), text[c2:].strip())


def _build_quote_flexible_regex(target: str) -> re.Pattern[str]:
    """Match target text tolerating Chinese/ASCII quote variants (「 vs 『 vs “) and whitespace."""
    pieces: list[str] = []
    for ch in target.strip():
        if ch in _QUOTE_FLEX_CHARS:
            pieces.append(r"[「」『』“”\"']")
        elif ch.isspace():
            pieces.append(r"\s*")
        else:
            pieces.append(re.escape(ch))
    return re.compile("".join(pieces))


def _adapt_inner_quotes(text: str, outer_open: str) -> str:
    """Keep inner quotes balanced when inserting text into an outer 「...」 or “...” span."""
    if outer_open == "「":
        return text.replace("「", "『").replace("」", "』")
    if outer_open == "“":
        return text.replace("“", "‘").replace("”", "’")
    return text


def _find_dialogue_slots(prompt: str) -> list[tuple[int, int, str]]:
    """
    Locate spoken dialogue content spans `(start, end, outer_open_quote)` inside a Stage-2 prompt.

    Supports both:
      1. Labeled line format (e.g. `- 本段完整口播（...）：台词正文` / `- 声音与口播（...）：台词正文`)
      2. Quoted speech format (e.g. `逐字口播「...」`, `画外音：「...」`, `同步对白：“...”`, `迎镜说“...”`)
         with balanced nested quotes (e.g. `『八八八』` inside `「...」`).
    """
    labeled: list[tuple[int, int, str]] = [
        (m.start(2), m.end(2), "")
        for m in _LABELED_SPOKEN_LINE_RE.finditer(prompt)
        if m.group(2).strip()
    ]
    if labeled:
        return labeled

    quoted: list[tuple[int, int, str]] = []
    pos = 0
    n = len(prompt)
    while pos < n:
        m = _QUOTED_SPOKEN_PREFIX_RE.search(prompt, pos)
        if not m:
            break
        open_q = m.group(1)
        close_q = "」" if open_q == "「" else "”"
        content_start = m.end()
        depth = 1
        idx = content_start
        found_end: int | None = None
        while idx < n:
            ch = prompt[idx]
            if ch == "\n":
                break
            if ch == open_q:
                depth += 1
            elif ch == close_q:
                depth -= 1
                if depth == 0:
                    found_end = idx
                    break
            idx += 1
        if found_end is not None and found_end > content_start:
            quoted.append((content_start, found_end, open_q))
            pos = found_end + 1
        else:
            pos = content_start
    return quoted


def _distribute_copy_across_slots(new_copy: str, new_parts: list[str], count: int) -> list[str]:
    """Distribute updated copywriting cleanly across `count` dialogue slots."""
    if count == 3 and len(new_parts) == 3 and all(new_parts):
        return list(new_parts)
    if count == 1:
        return [new_copy]
    sentences = [s.strip() for s in re.findall(r"[^。！？!?；;\n]+[。！？!?；;\n]?", new_copy) if s.strip()]
    if len(sentences) >= count:
        total_len = sum(len(s) for s in sentences)
        out: list[str] = []
        idx = 0
        for slot_i in range(count):
            remaining_slots = count - slot_i
            if remaining_slots == 1:
                out.append("".join(sentences[idx:]).strip())
                break
            target = max(1, total_len / count)
            buf = [sentences[idx]]
            idx += 1
            while idx <= len(sentences) - remaining_slots and sum(len(x) for x in buf) < target * 0.85:
                buf.append(sentences[idx])
                idx += 1
            out.append("".join(buf).strip())
        return out
    # Fewer sentences than slots: fall back to even character slicing
    step = max(1, len(new_copy) // count)
    out = []
    for i in range(count):
        start = i * step
        end = len(new_copy) if i == count - 1 else min(len(new_copy), (i + 1) * step)
        out.append(new_copy[start:end].strip() or new_copy)
    return out


def sync_prompt_voiceover_inplace(
    video_prompt: str,
    old_job: dict[str, Any],
    new_job: dict[str, Any],
) -> tuple[str, bool]:
    """
    Deterministically replace old spoken dialogue & duration spec inside `video_prompt`.

    Returns `(updated_prompt, replaced_existing_dialogue)`.
    """
    updated = normalize_storyboard((video_prompt or "").strip())
    old_copy = str(old_job.get("copywriting") or "").strip()
    new_copy = str(new_job.get("copywriting") or "").strip()
    script_edit = old_copy != new_copy and _copy_key(old_copy) == _copy_key(new_copy)
    if SHOT_STORYBOARD_HEADING_RE.search(updated):
        duration = new_job.get("duration")
        if isinstance(duration, int) and duration >= 4:
            updated = _fit_prompt_duration(updated, old_job.get("duration"), duration)
        if not script_edit and not validate_shot_dialogue(updated, new_copy):
            return updated, True
        synced = replace_shot_dialogue(updated, new_copy)
        if synced and isinstance(duration, int) and "花花连续口播至" in video_prompt:
            try:
                synced = pace_spoken_shots(synced, duration)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return (synced, True) if synced is not None else ((video_prompt or "").strip(), False)
    new_parts = [
        str(new_job.get("guest_copy") or "").strip(),
        str(new_job.get("pivot_line") or "").strip(),
        str(new_job.get("spokesperson_copy") or "").strip(),
    ]
    if not all(new_parts) and new_copy:
        new_parts = list(split_copy_into_three_acts(new_copy))
    old_parts = [
        str(old_job.get("guest_copy") or "").strip(),
        str(old_job.get("pivot_line") or "").strip(),
        str(old_job.get("spokesperson_copy") or "").strip(),
    ]
    old_speakers, new_speakers = _speaker_lines(old_copy), _speaker_lines(new_copy)
    if old_speakers and len(old_speakers) == len(new_speakers):
        old_parts, new_parts = old_speakers, new_speakers

    replaced = not script_edit and _prompt_has_copy(updated, new_copy, new_parts)

    # Pass 1: Quote-flexible per-act replacement (handles Stage-2 「 -> 『 normalization cleanly)
    if not replaced and updated and all(new_parts) and any(old_parts):
        working = updated
        matched_indices: set[int] = set()
        for idx, (old_p, new_p) in enumerate(zip(old_parts, new_parts, strict=True)):
            if not old_p:
                continue
            pat = _build_quote_flexible_regex(old_p)
            m = pat.search(working)
            if m:
                prev_ch = working[m.start() - 1] if m.start() > 0 else ""
                rep = _adapt_inner_quotes(new_p, prev_ch if prev_ch in {"「", "“"} else "")
                working = f"{working[:m.start()]}{rep}{working[m.end():]}"
                matched_indices.add(idx)
            elif len(_copy_key(old_p)) >= 8:
                # Some stored prompts paraphrase a small part of the original script.
                candidates = [
                    (line.start(1), line.end(1), "") for line in _TIMED_DIALOGUE_LINE_RE.finditer(working)
                ]
                candidates.extend(_find_dialogue_slots(working))
                for quote in re.finditer(r'「((?:[^「」\n]|「[^「」\n]*」)+)」|『([^』\n]+)』|“([^”\n]+)”', working):
                    group = next(i for i, part in enumerate(quote.groups(), 1) if part is not None)
                    start, stop = quote.span(group)
                    candidates.append((start, stop, working[quote.start()]))
                ranked = sorted(
                    (SequenceMatcher(None, _copy_key(old_p), _copy_key(working[a:b]), autojunk=False).ratio(), a, b, outer)
                    for a, b, outer in set(candidates)
                )
                if ranked and ranked[-1][0] >= 0.78 and (len(ranked) == 1 or ranked[-1][0] - ranked[-2][0] >= 0.08):
                    _, a, b, outer = ranked[-1]
                    working = working[:a] + _adapt_inner_quotes(new_p, outer) + working[b:]
                    matched_indices.add(idx)
        if len(matched_indices) == len(old_parts):
            updated = working
            replaced = True
        elif matched_indices and len(new_parts) == 3:
            # If 1–2 acts matched verbatim and prompt has 3 structural slots, sync the remaining act(s) by slot index
            slots = _find_dialogue_slots(working)
            if len(slots) == 3:
                for idx in sorted(set(range(3)) - matched_indices, reverse=True):
                    s_start, s_end, open_q = slots[idx]
                    rep = _adapt_inner_quotes(new_parts[idx], open_q)
                    working = f"{working[:s_start]}{rep}{working[s_end:]}"
                updated = working
                replaced = True

    # Pass 2: Quote-flexible full copywriting replacement
    if not replaced and updated and old_copy and new_copy:
        m = _build_quote_flexible_regex(old_copy).search(updated)
        if m:
            prev_ch = updated[m.start() - 1] if m.start() > 0 else ""
            rep = _adapt_inner_quotes(new_copy, prev_ch if prev_ch in {"「", "“"} else "")
            updated = f"{updated[:m.start()]}{rep}{updated[m.end():]}"
            replaced = True

    # Pass 3: Structural dialogue slot replacement (labeled lines or balanced quoted speech)
    if not replaced and updated and new_copy:
        slots = _find_dialogue_slots(updated)
        if len(slots) > 1 or (slots and len(old_parts) == 1):
            segments = _distribute_copy_across_slots(new_copy, new_parts, len(slots))
            working = updated
            for (s_start, s_end, open_q), seg in reversed(list(zip(slots, segments, strict=True))):
                rep = _adapt_inner_quotes(seg, open_q)
                working = f"{working[:s_start]}{rep}{working[s_end:]}"
            updated = working
            replaced = True

    # Pass 4: Fallback ONLY when prompt had zero dialogue lines (e.g. visual-only custom prompt)
    if not replaced and new_copy and not _find_dialogue_slots(updated) and not _PROMPT_TIME_RANGE_RE.search(updated):
        updated = f"{updated}\n画外音「{_adapt_inner_quotes(new_copy, '「')}」".lstrip()
        replaced = True

    dur = new_job.get("duration")
    if isinstance(dur, int) and dur >= 4 and updated:
        updated = _fit_prompt_duration(updated, old_job.get("duration"), dur)
    return updated, replaced and _prompt_has_copy(updated, new_copy, new_parts)


class DoubaoTTSRedubReq(BaseModel):
    text: str
    speaker: str = "zh_female_vv_uranus_bigtts"
    context_text: str = ""
    pitch: int = 0
    speech_rate: int = 0
    loudness_rate: int = 0
    format: str = "mp3"
    # preview_only | patch_range | replace_full | mix_full
    apply_mode: str = "patch_range"
    start_sec: float = 0.0
    end_sec: float | None = None
    patch_volume_db: float = 0.0
    resource_id: str = ""


class SeedVoiceCustomVoiceReq(BaseModel):
    voice_id: str
    label: str
    note: str = ""
    resource_id: str = ""


class SeedVoiceDialogueTurn(BaseModel):
    speaker: str
    speaker_label: str = ""
    text: str
    context_text: str = ""


class SeedVoiceSynthesizeReq(BaseModel):
    # doubao_tts_2_0 | seed_audio_15
    engine: str = "doubao_tts_2_0"
    # single | dialogue
    mode: str = "single"
    text: str = ""
    speaker: str = "zh_female_vv_uranus_bigtts"
    speaker_label: str = ""
    context_text: str = ""
    pitch: int = 0
    speech_rate: int = 0
    loudness_rate: int = 0
    format: str = "mp3"
    resource_id: str = ""
    dialogue_turns: list[SeedVoiceDialogueTurn] = Field(default_factory=list)
    pause_ms: int = 350
    use_ref_voice: bool = True
    expression: str = "自然"


class SeedScoringAnalyzeReq(BaseModel):
    video_path: str
    style_hint: str = ""
    vision_provider: str = "agy.neon4"
    vision_model: str = ""
    reasoning_effort: str = "high"


class SeedScoringKimiConfigReq(BaseModel):
    api_key: str | None = None
    base_url: str | None = None


class SeedScoringRenderReq(BaseModel):
    video_path: str
    # bgm_only | dual_pass | single_pass
    mode: str = "dual_pass"
    bgm_prompt: str = ""
    sfx_prompt: str = ""
    audio_provider: str = "jimeng.seed_audio_15"
    bgm_volume_db: float = -14.0
    sfx_volume_db: float = -8.0
    enable_ducking: bool = True
    duck_ratio: float = 4.0
    run_id: str = ""
    job_id: str = ""
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    runway_replace: bool = Field(default=False, strict=True)


class SeedAudioRedubReq(BaseModel):
    # Commercial 5-Stage SOP modes: dual_pass | bgm_only | single_pass | full_dub
    # Legacy single-track modes: dialogue | sfx | music | dialogue_and_sfx
    mode: str = "dual_pass"
    prompt: str = ""
    sfx_prompt: str = ""
    use_ref_voice: bool = True
    use_video_ref: bool = False
    ref_audio_path: str | None = None
    expression: str = "自然"
    language: str = "zh"
    speed: int = 0
    pitch: int = 0
    vol: int = 0
    replace_video_audio: bool = True
    mix_with_original: bool = False
    normalize_loudness: bool = True
    duration: int | None = None
    credit_ceiling: int | None = None
    auto_approve_credits: bool = False
    audio_provider: str = "jimeng.seed_audio_15"
    bgm_volume_db: float = -14.0
    sfx_volume_db: float = -8.0
    enable_ducking: bool = True
    duck_ratio: float = 4.0
    foley_events: list[dict[str, Any]] | None = None
    mood_curve: list[dict[str, Any]] | None = None
    gate_sfx_on_leak: bool = False
    sfx_windows: list[list[float]] | None = None


class StudioAudioProduceReq(BaseModel):
    video_path: str
    output_path: str | None = None
    routing_mode: str = "dual_pass"  # dual_pass | bgm_only | single_pass | full_dub
    audio_provider: str = "jimeng.seed_audio_15"
    bgm_style: str = ""
    sfx_hint: str = ""
    dialogue_script: str = ""
    ref_audio_path: str = ""
    project_id: str = ""
    bgm_volume_db: float = -14.0
    sfx_volume_db: float = -8.0
    enable_ducking: bool = True
    duck_ratio: float = 4.0
    foley_events: list[dict[str, Any]] | None = None
    mood_curve: list[dict[str, Any]] | None = None
    gate_sfx_on_leak: bool = False
    sfx_windows: list[list[float]] | None = None
    credit_ceiling: int | None = None
    auto_approve_credits: bool = False


class StudioChatReq(BaseModel):
    message: str = Field(min_length=1)
    llm_model: str = DEFAULT_CODEX_MODEL
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    workspace_context: dict[str, Any] = Field(default_factory=dict)
    distill_memory: bool = True
    offline_fallback: bool = False


class DirectorSettingsReq(BaseModel):
    target: str
    model_id: str | None = None
    reasoning_effort: str | None = None
    fields: dict[str, Any] = Field(default_factory=dict)


class DirectorDispatchReq(BaseModel):
    market: str
    count: int
    wardrobe: str | None = None
    skeleton_mode: str | None = None
    plan_only: bool | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)


class WardrobeGenerateItem(BaseModel):
    name: str = ""
    garment_path: str | None = None
    outfit_desc: str = ""
    hairstyle_path: str | None = None
    jewelry_paths: list[str] = Field(default_factory=list, max_length=3)
    watch_path: str | None = None
    shoe_path: str | None = None
    recipe: dict[str, Any] | None = None

    def accessory_paths(self) -> list[tuple[str, str]]:
        return [
            (category, path.strip())
            for category, paths in (
                ("hairstyles", [self.hairstyle_path]),
                ("jewelry", self.jewelry_paths),
                ("watches", [self.watch_path]),
                ("shoes", [self.shoe_path]),
            )
            for path in paths if path and path.strip()
        ]


class WardrobeSplitGridReq(BaseModel):
    image_path: str
    grid_count: int = 0  # 0 = auto-detect across (1x1 if allow_single) + 2/3/4/5/6/8/9
    layout: str = "auto"
    trim_ratio: float = 0.02
    name_prefix: str = ""
    allow_single: bool = False


class WardrobeCatalogImportReq(BaseModel):
    category: str
    paths: list[str]
    group: str = ""
    tags: list[str] = Field(default_factory=list)
    name_prefix: str = ""


class WardrobeCatalogSplitReq(WardrobeSplitGridReq):
    category: str
    group: str = ""


class WardrobeCatalogPatchReq(BaseModel):
    name: str | None = None
    group: str | None = None
    tags: list[str] | None = None
    note: str | None = None
    category: str | None = None


class RegionAgentPatchReq(BaseModel):
    rules_text: str | None = None
    wardrobe_outfit_ids: list[str] | None = None
    exclude_winter_outfits: bool | None = None
    scenes: dict[str, list[str]] | None = None


class RegionAgentConsultReq(BaseModel):
    question: str = Field(min_length=1)
    llm_model: str = DEFAULT_CODEX_MODEL
    reasoning_effort: str = DEFAULT_REASONING_EFFORT


class WardrobeGenerateReq(BaseModel):
    base_protagonist_path: str
    items: list[WardrobeGenerateItem] = Field(default_factory=list)
    grid_image_path: str | None = None
    grid_count: int = 0
    grid_layout: str = "auto"
    grid_trim_ratio: float = 0.02
    grid_name_prefix: str = ""
    model_id: str = DEFAULT_IMAGE_MODEL_ID
    ratio: str = DEFAULT_IMAGE_RATIO
    quality: str = DEFAULT_IMAGE_QUALITY
    extra_prompt: str = ""
    keep_emerald_pendant: bool = True
    count_per_item: int = 1
    image_provider: str = "libtv.cli"
    assess_quality: bool = False
    revision: str = Field(default="", max_length=80)


class WardrobeReviewReq(BaseModel):
    outfit_id: str | None = None


def _sha256_file_sync(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class FlovaRunReq(BaseModel):
    prompt: str = Field(min_length=1)
    project_id: str = ""
    project_name: str = ""
    files: list[str] = Field(default_factory=list)
    skill_id: str = ""
    skill_share_code: str = ""
    media_mode: str = "video"  # video | image | agent
    export_video: bool = False
    output_path: str = ""


async def submit_studio_batch(
    rt: ControlPlaneRuntime,
    req: CreateBatchReq,
    *,
    director_hold: bool = False,
    task_slot: tuple[int, int] | None = None,
    task_skeleton: dict[str, Any] | None = None,
    task_role_mode: str | None = None,
    task_opening_shot: dict[str, str] | None = None,
    task_showroom_beat: dict[str, str] | None = None,
    task_created_at: str | None = None,
    task_showroom_elements: list[dict[str, str]] | None = None,
    copy_group_id: str | None = None,
    pricing: dict | None = None,
) -> dict[str, Any]:
    if "shihuaji" not in rt.scheduler.graphs:
        raise HTTPException(status_code=500, detail="shihuaji 工作流未注册")

    model_id = req.model_id if req.model_id in LIBTV_MODELS else DEFAULT_VIDEO_MODEL_ID
    spec = LIBTV_MODELS[model_id]
    model_min_dur = int(spec["min_duration"])
    model_max_dur = int(spec["max_duration"])
    clamped_max_dur = max(model_min_dur, min(model_max_dur, int(req.duration)))
    if req.two_stage_copy and not req.use_fallback_planner and req.duration < 4:
        raise HTTPException(status_code=422, detail="两阶段分镜至少需要四秒")
    clamped_min_dur = (
        max(model_min_dur, min(clamped_max_dur, int(req.min_duration)))
        if req.min_duration is not None
        else None
    )
    try:
        skeleton_pool = (
            resolve_skeleton_pool(load_skeleton_library(), req.skeleton_pool)
            if req.two_stage_copy and req.skeleton_pool is not None else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ratio = normalize_ratio(model_id, req.ratio)
    resolution = normalize_resolution(model_id, req.resolution)
    reference_video = await _automatic_reference(model_id, resolution, ratio, pricing=pricing)
    run_id = f"shj_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    work_dir = _batch_runs_dir() / run_id
    work_dir.mkdir(parents=True, exist_ok=True)

    merged_create_refs = dict(req.references)
    norm_wardrobe = normalize_wardrobe_items(
        req.protagonist_wardrobe,
        fallback_protagonist_path=str(merged_create_refs.get("protagonist") or ""),
        require_existing=True,
    )
    protagonist = str(merged_create_refs.get("protagonist") or "")
    if protagonist and not allowed_protagonist(protagonist, load_ratings()):
        merged_create_refs.pop("protagonist")
    if norm_wardrobe and (
        not str(merged_create_refs.get("protagonist") or "").strip()
        or not Path(str(merged_create_refs.get("protagonist") or "")).is_file()
    ):
        merged_create_refs["protagonist"] = norm_wardrobe[0]["path"]

    created_at = task_created_at or _utc_now()
    free = bool(req.free_copy and req.two_stage_copy and not req.use_fallback_planner and skeleton_pool is None)
    if free:
        clamped_max_dur = min(free_copy.MAX_SECONDS, clamped_max_dur)
        clamped_min_dur = max(4, model_min_dur)
    initial_state: dict[str, Any] = {
        "created_at": created_at,
        "free_copy": free,
        "free_copy_place": req.free_copy_place.strip() if free and len(req.regions) == 1 else "",
        "local_contexts": free_copy.contexts(req.regions, req.free_copy_place, now=datetime.fromisoformat(created_at))
        if free else {},
        "batch_name": req.batch_name or f"{'自由文案' if free else '拾花集2.1'}_{'·'.join(req.regions[:3])}",
        "work_dir": str(work_dir),
        "outputs_dir": str(_outputs_dir()),
        "references": merged_create_refs,
        "libtv_reference_video": reference_video,
        "protagonist_wardrobe": norm_wardrobe,
        "wardrobe_mode": normalize_wardrobe_mode(req.wardrobe_mode),
        "wardrobe_start_index": max(0, int(req.wardrobe_start_index)),
        "skeleton_mode": normalize_skeleton_mode(req.skeleton_mode) if req.skeleton_mode is not None else None,
        "skeleton_start_index": req.skeleton_start_index,
        "skeleton_pool": skeleton_pool,
        "host_share_tenths": clamp_host_share_tenths(req.host_share_tenths),
        "two_stage_copy": req.two_stage_copy,
        "regions": list(req.regions),
        "variants_per_region": max(
            MIN_VARIANTS_PER_REGION,
            min(MAX_VARIANTS_PER_REGION, int(req.variants_per_region)),
        ),
        "llm_model": req.llm_model,
        "reasoning_effort": req.reasoning_effort,
        "duration": clamped_max_dur,
        "min_duration": clamped_min_dur,
        "auto_duration": free or req.auto_duration,
        "pronunciation_mode": req.pronunciation_mode,
        "ratio": ratio,
        "model_id": model_id,
        "resolution": resolution,
        "enable_sound": req.enable_sound,
        "count": max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(req.count))),
        "enable_portrait_check": req.enable_portrait_check,
        "concurrency": max(1, min(4, req.concurrency)),
        "brand_brief": "" if free else req.brand_brief,
        "normalize_loudness": req.normalize_loudness,
        "plan_only": req.plan_only,
        "require_approval": req.require_approval,
        "use_fallback_planner": req.use_fallback_planner,
        "video_provider": req.video_provider,
        "batch_status": "queued" if director_hold else "running",
        "director_hold": director_hold,
        "jobs": [],
    }
    if task_slot is not None:
        initial_state.update(
            task_index=task_slot[0], task_variant=task_slot[1], task_skeleton=task_skeleton,
            task_role_mode=task_role_mode, task_opening_shot=task_opening_shot,
            task_showroom_beat=task_showroom_beat, task_showroom_elements=task_showroom_elements,
            copy_group_id=copy_group_id,
            outputs_dir=str(_outputs_dir() / run_id),
        )
    graph = rt.scheduler.graphs["shihuaji"]
    await rt.store.create_run(
        "shihuaji",
        graph.entry_node,
        initial_state,
        budget={"limits": {"hero_video_shots": 300}},
        priority=80,
        run_id=run_id,
    )
    if not director_hold:
        rt.scheduler.submit_background(run_id)
    rec = await rt.store.get_run(run_id)
    return {"ok": True, "run_id": run_id, "batch": _format_batch_record(rec) if rec else None}


async def _protect_imported_history(request: Request) -> None:
    run_id = request.path_params.get("run_id")
    if not run_id or request.method == "GET" or request.scope["endpoint"].__name__ in {
        "studio_subtitles", "studio_recreate_job",
    }:
        return
    rec = await request.app.state.runtime.store.get_run(run_id)
    if rec and rec["state"].get("history_imported"):
        if request.scope["endpoint"].__name__ in {"studio_post_edit_job", "studio_transcribe_job_audio"}:
            job = selected_job(rec, request.path_params["job_id"])
            if job.get("output_path") and Path(job["output_path"]).is_file():
                return
        raise HTTPException(status_code=409, detail="同步历史仅供查看，请点击「重新生成」创建本机任务")


def build_studio_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/studio", tags=["studio"], dependencies=[Depends(_protect_imported_history)])
    runway = RunwayTasks(_outputs_dir() / "jade_runway")
    router.include_router(build_runway_router(_project_root(), runway.output, runway))
    router.include_router(removal_router(_outputs_dir))
    regenerating: set[str] = set()
    produce_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
    master_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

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
        libtv_info, jimeng_info, flova_info, grok_info = await asyncio.gather(
            check_libtv_auth(root),
            check_jimeng_auth(),
            asyncio.to_thread(check_flova_auth),
            asyncio.to_thread(check_grok_auth),
        )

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
                "jimeng": jimeng_info,
                "flova": flova_info,
                "grok": grok_info,
            },
            "outputs_dir": str(_outputs_dir()),
            "regions": list_preset_regions(),
            "llm_models": list_llm_models(active_router_providers=active_providers),
            "skeleton_library": await asyncio.to_thread(load_skeleton_library),
            "settings": await asyncio.to_thread(load_studio_settings),
            "models": list(LIBTV_MODELS.values()),
            "image_models": list(LIBTV_IMAGE_MODELS.values()),
            "audio_providers": [
                {
                    "id": "jimeng.seed_audio_15",
                    "name": "即梦 CLI · Seed Audio 1.5（推荐默认）",
                    "installed": bool(jimeng_info.get("installed")),
                    "logged_in": bool(jimeng_info.get("logged_in")),
                },
                {
                    "id": "libtv.cli",
                    "name": "LibTV · Seed Audio 1.5（备用）",
                    "installed": bool(libtv_info.get("installed")),
                    "logged_in": bool(libtv_info.get("logged_in")),
                },
            ],
            "audio_routing_modes": list(AUDIO_ROUTING_MODES.values()),
            "video_providers": [
                {
                    "id": "libtv.cli",
                    "name": "云端视觉引擎（默认）",
                    "installed": bool(libtv_info.get("installed")),
                    "logged_in": bool(libtv_info.get("logged_in")),
                },
                {
                    "id": "flova.cli",
                    "name": "Flova Agent CLI（全流程视频导演）",
                    "installed": bool(flova_info.get("installed")),
                    "logged_in": bool(flova_info.get("logged_in")),
                },
            ],
        }

    @router.get("/pronunciation-terms")
    async def studio_pronunciation_terms(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {"terms": await asyncio.to_thread(reading_notes)}

    @router.put("/pronunciation-terms")
    async def studio_save_pronunciation_term(req: PronunciationNote) -> dict:
        try:
            return {"terms": await asyncio.to_thread(save_note, req.word, req.pinyin)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/skeletons")
    async def studio_get_skeletons() -> dict[str, Any]:
        return await asyncio.to_thread(load_skeleton_library)

    @router.put("/skeletons")
    async def studio_put_skeletons(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            current = await asyncio.to_thread(load_skeleton_library)
            return await asyncio.to_thread(save_skeleton_library, current | payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/settings")
    async def studio_get_settings() -> dict[str, Any]:
        return await asyncio.to_thread(load_studio_settings)

    @router.put("/settings")
    async def studio_put_settings(payload: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(save_studio_settings, payload)

    @router.get("/libtv/pricing")
    async def studio_libtv_pricing(response: Response, refresh: bool = False) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        pricing = await get_libtv_pricing(refresh=refresh)
        return {**pricing, "reference_prompt_prefix": libtv_reference.GRAY_PREFIX}

    @router.get("/libtv/reference-videos")
    async def studio_libtv_presets(response: Response, seconds: int = 2) -> dict[str, dict]:
        if seconds not in (2, 4):
            raise HTTPException(status_code=422, detail="灰片仅支持 2 秒或 4 秒。")
        response.headers["Cache-Control"] = "no-store"
        return await asyncio.to_thread(libtv_reference.presets, seconds)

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
            warning = f"原音频 {dur:.1f}s 超过 30 秒，FMcore 生视频前将自动裁剪为 29s 合规副本"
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

    @router.post("/jimeng/login")
    async def studio_jimeng_login() -> dict[str, Any]:
        try:
            info = await run_jimeng_login()
            return {"ok": bool(info.get("logged_in")), "jimeng": info}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "jimeng": await check_jimeng_auth()}

    flova_bg_jobs: dict[str, dict[str, Any]] = {}
    flova_bg_tasks: dict[str, asyncio.Task[Any]] = {}

    @router.post("/grok/login")
    async def studio_grok_login(device_auth: bool = False) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(run_grok_login, device_auth=device_auth)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "grok": await asyncio.to_thread(check_grok_auth)}

    @router.post("/flova/login")
    async def studio_flova_login(no_browser: bool = False) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(run_flova_login, no_browser=no_browser)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "flova": await asyncio.to_thread(check_flova_auth)}

    @router.get("/flova/projects")
    async def studio_flova_projects(request: Request, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        rt = _rt(request)
        res = await rt.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id="studio_flova_projects",
                node_name="flova.project_list",
                payload={"action": "project_list", "page": page, "page_size": page_size},
                preferred_provider="flova.cli",
                allow_fallback=False,
                idempotent=False,
                timeout_sec=30,
            ),
            budget_state={},
        )
        return {"ok": True, **res.data}

    @router.get("/flova/jobs/active")
    async def studio_flova_active_job() -> dict[str, Any]:
        active = next((j for j in reversed(list(flova_bg_jobs.values())) if j.get("status") == "running"), None)
        return {"ok": True, "active_job": active, "recent": list(flova_bg_jobs.values())[-10:]}

    @router.post("/flova/run")
    async def studio_flova_run(req: FlovaRunReq, request: Request) -> dict[str, Any]:
        """Submit a Flova CLI creative task in the detached background daemon (0% UI CPU)."""
        rt = _rt(request)
        job_id = f"flova_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        cap = (
            CapabilityType.IMAGE_GENERATE
            if req.media_mode.strip().lower() == "image"
            else CapabilityType.VIDEO_GENERATE
        )
        work_dir = _project_root() / "workspace" / "fvideo_app" / "flova_work" / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        out_path = req.output_path.strip()
        if not out_path and req.media_mode.strip().lower() in {"video", "image"}:
            ext = "png" if cap == CapabilityType.IMAGE_GENERATE else "mp4"
            out_path = str(_outputs_dir() / f"{job_id}.{ext}")

        flova_bg_jobs[job_id] = {
            "job_id": job_id,
            "status": "running",
            "project_id": req.project_id.strip(),
            "project_url": "",
            "output_path": out_path or None,
            "error": None,
            "created_at": _utc_now(),
        }

        async def _runner() -> None:
            try:
                res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=cap,
                        run_id=job_id,
                        node_name="flova.run",
                        payload={
                            "action": "image_generate" if cap == CapabilityType.IMAGE_GENERATE else "video_generate",
                            "project_id": req.project_id.strip(),
                            "project_name": req.project_name.strip() or f"FVideo-{job_id}",
                            "content": req.prompt,
                            "files": list(req.files),
                            "skill_id": req.skill_id.strip(),
                            "skill_share_code": req.skill_share_code.strip(),
                            "export_video": bool(req.export_video),
                            "output_path": out_path,
                            "work_dir": str(work_dir),
                        },
                        input_files=[f for f in req.files if Path(f).is_file()],
                        preferred_provider="flova.cli",
                        allow_fallback=False,
                        idempotent=False,
                        timeout_sec=1800,
                    ),
                    budget_state={},
                )
                flova_bg_jobs[job_id].update(
                    {
                        "status": "done",
                        "project_id": res.data.get("project_id") or flova_bg_jobs[job_id]["project_id"],
                        "project_url": res.data.get("project_url") or "",
                        "stream_chat_id": res.data.get("stream_chat_id") or "",
                        "output_path": res.data.get("output_path"),
                        "artifacts": res.data.get("artifacts") or [],
                        "reply_text": res.data.get("reply_text") or "",
                    }
                )
                rt.store.events.publish(
                    {
                        "run_id": job_id,
                        "node_name": "flova",
                        "event_type": "flova_done",
                        "detail": dict(flova_bg_jobs[job_id]),
                        "ts": _utc_now(),
                    }
                )
            except Exception as exc:
                flova_bg_jobs[job_id]["status"] = "failed"
                flova_bg_jobs[job_id]["error"] = str(exc)
                rt.store.events.publish(
                    {
                        "run_id": job_id,
                        "node_name": "flova",
                        "event_type": "flova_done",
                        "detail": dict(flova_bg_jobs[job_id]),
                        "ts": _utc_now(),
                    }
                )
            finally:
                flova_bg_tasks.pop(job_id, None)

        flova_bg_tasks[job_id] = asyncio.create_task(_runner(), name=f"flova_bg_{job_id}")
        return {"ok": True, **flova_bg_jobs[job_id]}

    @router.post("/audio/produce")
    async def studio_audio_produce(req: StudioAudioProduceReq, request: Request) -> dict[str, Any]:
        """Standalone 5-Stage `fvideo × 即梦 CLI (Seed Audio 1.5)` automated audio production endpoint."""
        rt = _rt(request)
        src_path = Path(req.video_path.strip())
        if not src_path.is_file():
            raise HTTPException(status_code=404, detail=f"源视频文件不存在：{req.video_path}")
        mode = req.routing_mode.strip().lower()
        if mode not in VALID_ROUTING_MODES:
            raise HTTPException(status_code=400, detail=f"不支持的音频路由模式：{req.routing_mode}")

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_id = f"sa_{stamp}_{uuid.uuid4().hex[:6]}"
        work_dir = _project_root() / "workspace" / "fvideo_app" / "post_work" / run_id
        out_mp4 = (
            Path(req.output_path.strip())
            if req.output_path and req.output_path.strip()
            else (_outputs_dir() / f"{src_path.stem}_{mode}_{stamp}.mp4")
        )
        return await run_commercial_seed_audio_pipeline(
            executor=rt.executor,
            run_id=run_id,
            job_tag=run_id[-8:],
            video_path=str(src_path),
            work_dir=work_dir,
            output_mp4=out_mp4,
            routing_mode=mode,
            audio_provider=req.audio_provider.strip() or "jimeng.seed_audio_15",
            bgm_style=req.bgm_style,
            sfx_hint=req.sfx_hint,
            dialogue_script=req.dialogue_script,
            foley_events=req.foley_events,
            mood_curve=req.mood_curve,
            ref_audio_path=req.ref_audio_path,
            project_id=req.project_id,
            bgm_volume_db=req.bgm_volume_db,
            sfx_volume_db=req.sfx_volume_db,
            duck_ratio=req.duck_ratio,
            enable_ducking=req.enable_ducking,
            gate_sfx_on_leak=req.gate_sfx_on_leak,
            sfx_windows=req.sfx_windows,
            credit_ceiling=req.credit_ceiling,
            auto_approve_credits=req.auto_approve_credits,
        )

    @router.post("/wardrobe/split-grid")
    async def studio_split_wardrobe_grid(req: WardrobeSplitGridReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        src_path = Path(req.image_path.strip())
        if not src_path.is_file():
            raise HTTPException(status_code=400, detail=f"拼图文件不存在：{req.image_path}")
        img_sha = await asyncio.to_thread(_sha256_file_sync, src_path)
        out_dir = (
            _project_root()
            / "workspace"
            / "fvideo_app"
            / "locked_refs"
            / "garments"
            / f"grid_{img_sha[:10]}"
        )
        res = await rt.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id="studio_grid_split",
                node_name="split_image_grid",
                payload={
                    "operation": "split_image_grid",
                    "file_path": str(src_path),
                    "output_dir": str(out_dir),
                    "grid_count": int(req.grid_count),
                    "layout": str(req.layout or "auto"),
                    "trim_ratio": float(req.trim_ratio),
                    "name_prefix": str(req.name_prefix or src_path.stem or "宫格穿搭"),
                    "allow_single": bool(req.allow_single),
                },
                input_files=[str(src_path)],
                idempotent=False,
            ),
            budget_state={},
        )
        return {"ok": True, **res.data}

    def catalog_item_response(root: Path, item: dict[str, Any]) -> dict[str, Any]:
        return {**item, "abs_path": str(root / item["path"])}

    @router.get("/wardrobe/catalog")
    async def studio_wardrobe_catalog(category: str | None = None, q: str = "") -> dict[str, Any]:
        root = _project_root()
        if category:
            try:
                wardrobe_catalog.category_directory(root, category)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        data = await asyncio.to_thread(wardrobe_catalog.load_catalog, root)
        counts = dict.fromkeys(data["categories"], 0)
        items = []
        query = q.strip().casefold()
        for item in data["items"]:
            counts[item["category"]] += 1
            searchable = (item["name"], item["group"], *item["tags"])
            if (not category or category == item["category"]) and any(query in s.casefold() for s in searchable):
                items.append(catalog_item_response(root, item))
        return {"ok": True, "categories": data["categories"], "counts": counts, "items": items}

    async def import_catalog(req: WardrobeCatalogImportReq) -> dict[str, Any]:
        root = _project_root()
        try:
            requested, added = await asyncio.to_thread(
                wardrobe_catalog.import_catalog_batch, root, req.category, req.paths,
                group=req.group, tags=req.tags, name_prefix=req.name_prefix,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "ok": True,
            "added": [catalog_item_response(root, item) for item in added],
            "skipped_duplicates": len(requested) - len(added),
            "items": [catalog_item_response(root, item) for item in requested],
        }

    @router.post("/wardrobe/catalog/import")
    async def studio_import_wardrobe_catalog(req: WardrobeCatalogImportReq) -> dict[str, Any]:
        return await import_catalog(req)

    @router.post("/wardrobe/catalog/split-grid")
    async def studio_split_wardrobe_catalog(req: WardrobeCatalogSplitReq, request: Request) -> dict[str, Any]:
        root = _project_root()
        try:
            wardrobe_catalog.category_directory(root, req.category)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        src = root / req.image_path.strip()
        if not src.is_file():
            raise HTTPException(status_code=400, detail=f"拼图文件不存在：{req.image_path}")
        scratch = root / "workspace/fvideo_app"
        scratch.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="wardrobe_grid_", dir=scratch) as output_dir:
            result = await _rt(request).executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id="studio_wardrobe_catalog_grid",
                    node_name="split_image_grid",
                    payload={
                        **req.model_dump(include={"grid_count", "layout", "trim_ratio", "name_prefix", "allow_single"}),
                        "operation": "split_image_grid",
                        "file_path": str(src),
                        "output_dir": output_dir,
                    },
                    input_files=[str(src)],
                    idempotent=False,
                ),
                budget_state={},
            )
            cells = result.data.get("cells") or []
            if not cells:
                raise HTTPException(status_code=400, detail="未识别到可入库的宫格图片")
            imported = await import_catalog(WardrobeCatalogImportReq(
                category=req.category, paths=[cell["path"] for cell in cells], group=req.group,
            ))
        return {**imported, "layout": result.data.get("layout"), "count": len(cells)}

    @router.patch("/wardrobe/catalog/{item_id}")
    async def studio_update_wardrobe_catalog(item_id: str, req: WardrobeCatalogPatchReq) -> dict[str, Any]:
        root = _project_root()
        try:
            item = await asyncio.to_thread(wardrobe_catalog.update_catalog_item, root, item_id, **req.model_dump())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="衣柜单品不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "item": catalog_item_response(root, item)}

    @router.delete("/wardrobe/catalog/{item_id}")
    async def studio_delete_wardrobe_catalog(item_id: str, delete_file: bool = False) -> dict[str, Any]:
        removed = await asyncio.to_thread(wardrobe_catalog.delete_catalog_item, _project_root(), item_id,
                                          delete_file=delete_file)
        if not removed:
            raise HTTPException(status_code=404, detail="衣柜单品不存在")
        return {"ok": True}

    @router.get("/region-agents")
    async def studio_list_region_agents() -> dict[str, Any]:
        from workflows.shihuaji_assets import load_hit_originals_101

        entries = await asyncio.to_thread(load_hit_originals_101)
        agents = await asyncio.to_thread(
            region_agents.list_core_region_agents,
            entries=entries,
            root=_project_root(),
        )
        return {"ok": True, "agents": agents}

    @router.patch("/region-agents/{region_id}")
    async def studio_update_region_agent(region_id: str, req: RegionAgentPatchReq) -> dict[str, Any]:
        updated = await asyncio.to_thread(
            region_agents.update_region_agent_config,
            region_id,
            rules_text=req.rules_text,
            wardrobe_outfit_ids=req.wardrobe_outfit_ids,
            exclude_winter_outfits=req.exclude_winter_outfits,
            scenes=req.scenes,
            root=_project_root(),
        )
        return {"ok": True, "agent": updated}

    @router.post("/region-agents/{region_id}/consult")
    async def studio_consult_region_agent(
        region_id: str, req: RegionAgentConsultReq, request: Request
    ) -> dict[str, Any]:
        rt = _rt(request)
        agent = region_agents.get_region_agent(region_id)
        provider, runtime_model, effort, label = resolve_llm_route(req.llm_model, req.reasoning_effort)
        prompt = agent.build_consult_prompt(req.question, root=_project_root())
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["answer"],
            "properties": {"answer": {"type": "string", "minLength": 1}},
        }
        payload: dict[str, Any] = {"prompt": prompt}
        if runtime_model:
            payload["model"] = runtime_model
        if effort:
            payload["reasoning_effort"] = effort
        res = await rt.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=f"region_consult_{agent.region_id}_{uuid.uuid4().hex[:8]}",
                node_name=f"consult_{agent.region_id}",
                payload=payload,
                output_schema=schema,
                preferred_provider=provider,
                allow_fallback=False,
                idempotent=False,
                timeout_sec=180,
            ),
            budget_state={},
        )
        return {
            "ok": True,
            "region_id": agent.region_id,
            "agent_title": agent.title,
            "model_label": label,
            "answer": str(res.data.get("answer") or ""),
        }

    wardrobe_bg_jobs: dict[str, dict[str, Any]] = {}
    wardrobe_bg_tasks: dict[str, asyncio.Task[Any]] = {}
    wardrobe_write_lock = asyncio.Lock()
    quality_job: asyncio.Task[Any] | None = None
    quality_progress: dict[str, Any] = {"status": "idle"}

    @router.get("/wardrobe/quality")
    async def studio_wardrobe_quality() -> dict[str, Any]:
        return {"ok": True, **quality_progress}

    @router.post("/wardrobe/quality")
    async def studio_review_wardrobe(req: WardrobeReviewReq) -> dict[str, Any]:
        nonlocal quality_job
        if quality_job and not quality_job.done():
            return {"ok": True, **quality_progress}
        quality_progress.update(status="running", reviewed=0, failed=0)

        async def run_review() -> None:
            try:
                reviewed, failed = await rate_current_wardrobe(_project_root(), outfit_id=req.outfit_id)
                quality_progress.update(status="done", reviewed=reviewed, failed=failed)
            except Exception:
                quality_progress.update(status="failed", error="衣柜评分任务未完成，请检查基准图或重试")

        quality_job = asyncio.create_task(run_review(), name="wardrobe_quality_review")
        return {"ok": True, **quality_progress}

    def _append_outfit_to_wardrobe_json(outfit_rec: dict[str, Any]) -> None:
        root = _project_root()
        repo_wf = root / "assets_library" / "wardrobe.json"
        ws_wf = root / "workspace" / "fvideo_app" / "wardrobe.json"
        source_wf = repo_wf if repo_wf.is_file() else ws_wf
        current = json.loads(source_wf.read_text(encoding="utf-8")) if source_wf.is_file() else {}
        outfits = list(current.get("outfits") or [])
        out_path_obj = Path(str(outfit_rec.get("path") or ""))
        try:
            portable_path = str(out_path_obj.resolve().relative_to(root.resolve()))
        except ValueError:
            portable_path = str(out_path_obj)
        existing_paths = {(root / str(o.get("path") or "")).resolve() for o in outfits}
        if portable_path and out_path_obj.resolve() not in existing_paths:
            garment = outfit_rec.get("garment_path")
            outfit = {
                "id": outfit_rec["id"],
                "name": outfit_rec["name"],
                "path": portable_path,
                "filename": outfit_rec["filename"],
                "sourceGarmentPath": os.path.relpath(garment, root) if garment else None,
                "sourceDesc": outfit_rec.get("outfit_desc"),
                "generatedByModel": outfit_rec.get("model_name"),
            }
            if outfit_rec.get("recipe") is not None:
                outfit["recipe"] = outfit_rec["recipe"]
            outfits.append(outfit)
            current["outfits"] = outfits
            current.setdefault("mode", "sequential")
            current.setdefault("nextSequentialIndex", 0)
            serialized = json.dumps(current, ensure_ascii=False, indent=2) + "\n"
            for target_wf in (repo_wf, ws_wf):
                target_wf.parent.mkdir(parents=True, exist_ok=True)
                tmp_wf = target_wf.with_suffix(".json.tmp")
                tmp_wf.write_text(serialized, encoding="utf-8")
                tmp_wf.replace(target_wf)

    async def _execute_wardrobe_generation(
        rt: Any,
        req: WardrobeGenerateReq,
        *,
        job_id: str | None = None,
        persist_to_wardrobe_json: bool = False,
    ) -> dict[str, Any]:
        root = _project_root()
        base_path = root / req.base_protagonist_path.strip()
        if not base_path.is_file():
            raise HTTPException(status_code=400, detail="请先锁定一张「花花基准角色图」作为人物五官锚点")

        model_id = req.model_id if req.model_id in LIBTV_IMAGE_MODELS else DEFAULT_IMAGE_MODEL_ID
        spec = LIBTV_IMAGE_MODELS[model_id]

        # Probe base protagonist portrait resolution so ratio="auto" (or omitted) matches actual dimensions (e.g. 16:9)
        base_width: int | None = None
        base_height: int | None = None
        try:
            probe_base = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id="studio_wardrobe_probe",
                    node_name="probe_base_portrait",
                    payload={"operation": "probe", "file_path": str(base_path)},
                    input_files=[str(base_path)],
                    idempotent=False,
                ),
                budget_state={},
            )
            base_width = probe_base.data.get("width")
            base_height = probe_base.data.get("height")
        except Exception:
            base_width, base_height = None, None

        detected_ratio = detect_image_aspect_ratio(base_width, base_height, spec["ratios"])
        ratio = normalize_image_ratio(
            model_id,
            req.ratio,
            source_width=base_width,
            source_height=base_height,
        )
        quality = normalize_image_quality(model_id, req.quality)
        valid_counts = spec.get("counts") or [1, 2, 4]
        eff_count = req.count_per_item if req.count_per_item in valid_counts else 1

        wardrobe_dir = root / "assets_library" / "wardrobe"
        wardrobe_dir.mkdir(parents=True, exist_ok=True)
        work_dir = _project_root() / "workspace" / "fvideo_app" / "wardrobe_work"
        work_dir.mkdir(parents=True, exist_ok=True)

        req_items: list[WardrobeGenerateItem] = list(req.items)
        grid_info: dict[str, Any] | None = None
        if req.grid_image_path and req.grid_image_path.strip():
            grid_src = Path(req.grid_image_path.strip())
            if not grid_src.is_file():
                raise HTTPException(status_code=400, detail=f"宫格服装拼图不存在：{req.grid_image_path}")
            grid_sha = await asyncio.to_thread(_sha256_file_sync, grid_src)
            grid_out_dir = (
                _project_root()
                / "workspace"
                / "fvideo_app"
                / "locked_refs"
                / "garments"
                / f"grid_{grid_sha[:10]}"
            )
            grid_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id="studio_grid_split",
                    node_name="split_image_grid",
                    payload={
                        "operation": "split_image_grid",
                        "file_path": str(grid_src),
                        "output_dir": str(grid_out_dir),
                        "grid_count": int(req.grid_count),
                        "layout": str(req.grid_layout or "auto"),
                        "trim_ratio": float(req.grid_trim_ratio),
                        "name_prefix": str(req.grid_name_prefix or grid_src.stem or "宫格穿搭"),
                    },
                    input_files=[str(grid_src)],
                    idempotent=False,
                ),
                budget_state={},
            )
            grid_info = grid_res.data
            for cell in grid_info.get("cells") or []:
                req_items.append(
                    WardrobeGenerateItem(
                        name=str(cell.get("name") or f"宫格穿搭-{cell.get('index', 1)}"),
                        garment_path=str(cell.get("path") or ""),
                        outfit_desc="",
                    )
                )

        base_sha = await asyncio.to_thread(_sha256_file_sync, base_path)
        base_slot = f"base_{base_sha[:10]}"

        prepared_items: list[dict[str, Any]] = []
        refs_by_slot: dict[str, dict[str, str]] = {
            base_slot: {
                "slot": base_slot,
                "label": f"花花基准图-{base_sha[:6]}",
                "kind": "image",
                "path": str(base_path),
                "sha256": base_sha,
            }
        }
        for idx, item in enumerate(req_items, start=1):
            garment = (item.garment_path or "").strip()
            accessories = item.accessory_paths()
            refs = ([("garments", garment)] if garment else []) + accessories
            if not refs and not item.outfit_desc.strip():
                continue
            slots: list[str] = []
            hashes: list[str] = []
            input_files = [str(base_path)]
            for category, path in refs:
                source = root / path
                label = wardrobe_catalog.CATEGORY_LABELS[category]
                if not source.is_file():
                    raise HTTPException(status_code=400, detail=f"{label}参考图不存在：{path}")
                digest = await asyncio.to_thread(_sha256_file_sync, source)
                slot = f"{'garment' if category == 'garments' else category}_{digest[:10]}"
                if slot not in refs_by_slot:
                    refs_by_slot[slot] = {
                        "slot": slot,
                        "label": f"{label}-{source.stem[:10]}",
                        "kind": "image",
                        "path": str(source),
                        "sha256": digest,
                    }
                slots.append(slot)
                hashes.append(digest)
                input_files.append(str(source))

            item_name = (
                item.name.strip()
                or (Path(refs[0][1]).stem if refs else "")
                or item.outfit_desc.strip()[:14]
                or f"AI穿搭{idx}"
            )
            prepared_items.append(
                {
                    "index": idx,
                    "name": item_name,
                    "garment_path": str(root / garment) if garment else None,
                    "accessory_slots": tuple(category for category, _ in accessories),
                    "has_bangle_reference": any(
                        re.search(r"手镯|bracelet|bangle", Path(path).stem, re.IGNORECASE)
                        for category, path in accessories if category == "jewelry"
                    ),
                    "reference_slots": [base_slot, *slots],
                    "reference_hashes": hashes,
                    "input_files": input_files,
                    "outfit_desc": item.outfit_desc.strip(),
                    "recipe": item.recipe,
                }
            )

        if not prepared_items:
            raise HTTPException(status_code=400, detail="请至少选择 1 件单品或填写 1 条穿搭描述")

        run_id = job_id or f"wardrobe_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        is_flova = req.image_provider == "flova.cli"
        project_key = "flova_project" if is_flova else "libtv_project"
        saved_proj = await rt.store.get_fact("studio.wardrobe", project_key) or {}
        project_id = str(saved_proj.get("project_id") or "")
        existing_uploaded = dict(saved_proj.get("uploaded_refs") or {})
        existing_hashes = dict(saved_proj.get("uploaded_ref_hashes") or {})

        upload_res = await rt.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=run_id,
                node_name="wardrobe.upload_refs",
                payload={
                    "action": "upload_refs",
                    "batch_name": "花花AI试衣间",
                    "project_id": project_id,
                    "existing_uploaded_refs": existing_uploaded,
                    "existing_uploaded_ref_hashes": existing_hashes,
                    "refs": list(refs_by_slot.values()),
                    "work_dir": str(work_dir),
                },
                preferred_provider=req.image_provider,
                allow_fallback=False,
                idempotent=False,
                timeout_sec=240,
            ),
            budget_state={},
        )
        project_id = str(upload_res.data.get("project_id") or project_id)
        uploaded_refs = dict(upload_res.data.get("uploaded_refs") or existing_uploaded)
        uploaded_hashes = dict(upload_res.data.get("uploaded_ref_hashes") or existing_hashes)
        if project_id:
            await rt.store.put_fact(
                "studio.wardrobe",
                project_key,
                {
                    "project_id": project_id,
                    "uploaded_refs": uploaded_refs,
                    "uploaded_ref_hashes": uploaded_hashes,
                },
                run_id=run_id,
            )

        sem = asyncio.Semaphore(1 if is_flova else 2)
        generated: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        total_items = len(prepared_items)
        completed_items = 0

        async def _gen_one(entry: dict[str, Any]) -> None:
            nonlocal completed_items
            prompt = build_wardrobe_tryon_prompt(
                has_garment_image=bool(entry["garment_path"]),
                outfit_desc=entry["outfit_desc"],
                extra_prompt=req.extra_prompt,
                ratio=ratio,
                keep_emerald_pendant=req.keep_emerald_pendant,
                accessory_slots=entry["accessory_slots"],
                has_bangle_reference=entry["has_bangle_reference"],
            )
            if is_flova:
                prompt = f"用 {spec['name']} 生成 {eff_count} 张 {ratio}、{quality} 的静态角色图。\n{prompt}"
            # Re-upload all paths if any cached provider key is missing, preserving @图片 numbering.
            ref_keys = [uploaded_refs.get(slot) for slot in entry["reference_slots"]]
            if not all(ref_keys):
                ref_keys = []
            input_files = entry["input_files"]
            ref_fingerprint = "|".join(entry["reference_hashes"])
            fp_raw = f"{model_id}|{ratio}|{quality}|{eff_count}|{prompt}|{base_sha}|{ref_fingerprint}"
            if entry["recipe"] is not None:
                fp_raw += "|" + json.dumps(entry["recipe"], sort_keys=True, ensure_ascii=False)
            if req.revision:
                fp_raw += f"|{req.revision}"
            fp = hashlib.sha256(fp_raw.encode("utf-8")).hexdigest()[:12]
            out_img = wardrobe_dir / f"gen_{model_id}_{fp}.png"

            async with sem:
                try:
                    res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.IMAGE_GENERATE,
                            run_id=run_id,
                            node_name=f"wardrobe_gen_{entry['index']}",
                            payload={
                                "action": "image_generate",
                                "project_id": project_id,
                                "node_name": f"花花换装-{entry['name'][:10]}-{fp[:6]}",
                                "model_id": model_id,
                                "prompt": prompt,
                                "ratio": ratio,
                                "quality": quality,
                                "count": eff_count,
                                "ref_node_keys": ref_keys,
                                "ref_image_paths": input_files,
                                "output_path": str(out_img),
                                "work_dir": str(work_dir),
                            },
                            input_files=input_files,
                            preferred_provider=req.image_provider,
                            allow_fallback=False,
                            idempotent=True,
                            artifact_path_field="output_path",
                            timeout_sec=300,
                        ),
                        budget_state={},
                    )
                    raw_paths = res.data.get("output_paths")
                    out_paths = (
                        [str(p) for p in raw_paths if str(p)]
                        if isinstance(raw_paths, list) and raw_paths
                        else [str(res.data.get("output_path") or res.artifact_uri or out_img)]
                    )
                    created_for_entry: list[dict[str, Any]] = []
                    for sub_i, p_str in enumerate(out_paths, start=1):
                        p_obj = Path(p_str)
                        if not p_obj.is_file():
                            continue
                        display_name = entry["name"] if len(out_paths) == 1 else f"{entry['name']} #{sub_i}"
                        outfit_rec = {
                            "id": f"outfit_{uuid.uuid4().hex[:8]}",
                            "name": display_name,
                            "path": str(p_obj),
                            "filename": p_obj.name,
                            "garment_path": entry["garment_path"],
                            "outfit_desc": entry["outfit_desc"],
                            "model_id": model_id,
                            "model_name": spec["name"],
                            "prompt": prompt,
                            "cached": bool(res.cached),
                        }
                        if entry["recipe"] is not None:
                            outfit_rec["recipe"] = entry["recipe"]
                        if persist_to_wardrobe_json:
                            async with wardrobe_write_lock:
                                await asyncio.to_thread(_append_outfit_to_wardrobe_json, outfit_rec)
                        generated.append(outfit_rec)
                        created_for_entry.append(outfit_rec)
                    if not created_for_entry:
                        raise RuntimeError("生图服务未返回可用的本地角色图")

                    if req.assess_quality or entry["recipe"] is not None or entry["accessory_slots"]:
                        review_items = [
                            ReviewItem(row["id"], Path(row["path"]).resolve(),
                                       Path(row["garment_path"]).resolve() if row["garment_path"] else None,
                                       row["outfit_desc"] or row["name"])
                            for row in created_for_entry if Path(row["path"]).is_file()
                        ]
                        for offset in range(0, len(review_items), REVIEW_BATCH_SIZE):
                            try:
                                await review_wardrobe_items(_project_root(), base_path.resolve(),
                                                           review_items[offset:offset + REVIEW_BATCH_SIZE])
                            except Exception:
                                # Keep the image available for re-scoring when the reviewer is unavailable.
                                pass

                    completed_items += 1
                    if job_id and job_id in wardrobe_bg_jobs:
                        wardrobe_bg_jobs[job_id]["completed"] = completed_items
                        wardrobe_bg_jobs[job_id]["added"] = len(generated)
                        wardrobe_bg_jobs[job_id]["current_name"] = entry["name"]
                        rt.store.events.publish(
                            {
                                "run_id": job_id,
                                "node_name": "wardrobe",
                                "event_type": "wardrobe_item",
                                "detail": {
                                    "job_id": job_id,
                                    "completed": completed_items,
                                    "total": total_items,
                                    "item_name": entry["name"],
                                    "outfits": created_for_entry,
                                },
                                "ts": _utc_now(),
                            }
                        )
                except Exception as exc:
                    completed_items += 1
                    errors.append({"name": entry["name"], "error": str(exc)})
                    if job_id and job_id in wardrobe_bg_jobs:
                        wardrobe_bg_jobs[job_id]["completed"] = completed_items
                        wardrobe_bg_jobs[job_id]["errors"] = list(errors)
                        rt.store.events.publish(
                            {
                                "run_id": job_id,
                                "node_name": "wardrobe",
                                "event_type": "wardrobe_item",
                                "detail": {
                                    "job_id": job_id,
                                    "completed": completed_items,
                                    "total": total_items,
                                    "item_name": entry["name"],
                                    "error": str(exc),
                                },
                                "ts": _utc_now(),
                            }
                        )

        await asyncio.gather(*[_gen_one(e) for e in prepared_items])
        return {
            "ok": True,
            "model_id": model_id,
            "model_name": spec["name"],
            "ratio": ratio,
            "detected_ratio": detected_ratio,
            "base_resolution": f"{base_width}×{base_height}" if (base_width and base_height) else None,
            "grid": grid_info,
            "generated": generated,
            "errors": errors,
        }

    @router.post("/wardrobe/generate")
    async def studio_generate_wardrobe_outfits(req: WardrobeGenerateReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        result = await _execute_wardrobe_generation(rt, req, persist_to_wardrobe_json=False)
        if not result["generated"] and result["errors"]:
            raise HTTPException(status_code=500, detail=f"AI 换装生图失败：{result['errors'][0]['error']}")
        return result

    @router.post("/wardrobe/jobs")
    async def studio_submit_wardrobe_bg_job(req: WardrobeGenerateReq, request: Request) -> dict[str, Any]:
        """Submit wardrobe try-on batch into the detached daemon so FVideo.app stays 0% CPU and can close freely."""
        rt = _rt(request)
        base_path = _project_root() / req.base_protagonist_path.strip()
        if not base_path.is_file():
            raise HTTPException(status_code=400, detail="请先锁定一张「花花基准角色图」作为人物五官锚点")
        if not req.items and not (req.grid_image_path and req.grid_image_path.strip()):
            raise HTTPException(status_code=400, detail="请至少上传 1 张衣服图片或填写 1 条穿搭描述")

        model_id = req.model_id if req.model_id in LIBTV_IMAGE_MODELS else DEFAULT_IMAGE_MODEL_ID
        spec = LIBTV_IMAGE_MODELS[model_id]
        job_id = f"wardrobe_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        wardrobe_bg_jobs[job_id] = {
            "job_id": job_id,
            "status": "running",
            "model_name": spec["name"],
            "total": len(req.items),
            "completed": 0,
            "added": 0,
            "current_name": req.items[0].name if req.items else "",
            "errors": [],
            "created_at": _utc_now(),
        }

        async def _runner() -> None:
            try:
                res = await _execute_wardrobe_generation(
                    rt,
                    req,
                    job_id=job_id,
                    persist_to_wardrobe_json=True,
                )
                wardrobe_bg_jobs[job_id]["status"] = "done"
                wardrobe_bg_jobs[job_id]["added"] = len(res["generated"])
                wardrobe_bg_jobs[job_id]["errors"] = res["errors"]
                rt.store.events.publish(
                    {
                        "run_id": job_id,
                        "node_name": "wardrobe",
                        "event_type": "wardrobe_done",
                        "detail": {
                            "job_id": job_id,
                            "status": "done",
                            "model_name": res["model_name"],
                            "added": len(res["generated"]),
                            "errors": res["errors"],
                        },
                        "ts": _utc_now(),
                    }
                )
            except Exception as exc:
                wardrobe_bg_jobs[job_id]["status"] = "failed"
                wardrobe_bg_jobs[job_id]["errors"] = [{"name": "batch", "error": str(exc)}]
                rt.store.events.publish(
                    {
                        "run_id": job_id,
                        "node_name": "wardrobe",
                        "event_type": "wardrobe_done",
                        "detail": {
                            "job_id": job_id,
                            "status": "failed",
                            "model_name": spec["name"],
                            "added": wardrobe_bg_jobs[job_id].get("added", 0),
                            "errors": [{"name": "batch", "error": str(exc)}],
                        },
                        "ts": _utc_now(),
                    }
                )
            finally:
                wardrobe_bg_tasks.pop(job_id, None)

        wardrobe_bg_tasks[job_id] = asyncio.create_task(_runner(), name=f"wardrobe_bg_{job_id}")
        return {"ok": True, **wardrobe_bg_jobs[job_id]}

    @router.get("/wardrobe/jobs/active")
    async def studio_get_active_wardrobe_job() -> dict[str, Any]:
        active = next((j for j in reversed(list(wardrobe_bg_jobs.values())) if j.get("status") == "running"), None)
        return {"ok": True, "active_job": active}

    @router.get("/batches")
    async def studio_list_batches(request: Request, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        limit = min(500, max(1, limit))
        if offset <= 0:
            await sync_studio_history_if_changed(_rt(request).store)
        # At most one regular row per visible TVC can move across the page boundary.
        # Fetch just that overlap, then use the same stable ordering as workflow_page.
        offset = max(0, offset)
        tvc = [row for row in runway.records.values() if not row.get("hidden")]
        overlap = min(offset, len(tvc))
        rows = await _rt(request).store.workflow_page(
            "shihuaji", limit=limit + overlap + 1, offset=offset - overlap, hidden_flag="hidden_from_tasks",
        )
        if tvc:
            rows.extend(tvc)
            rows.sort(key=lambda row: (row["created_at"], row["run_id"]), reverse=True)
        page = rows[overlap:overlap + limit]
        batches = [runway.batch(row["run_id"]) if row["run_id"].startswith("tvc_")
                   else _format_batch_record(await with_local_edits(_rt(request).store, row)) for row in page]
        return {"ok": True, "batches": batches, "has_more": len(rows) > overlap + limit}

    @router.get("/batches/{run_id}")
    async def studio_get_batch(run_id: str, request: Request) -> dict[str, Any]:
        if run_id.startswith("tvc_"):
            return {"ok": True, "batch": runway.batch(run_id)}
        rt = _rt(request)
        full = await rt.store.get_run(run_id)
        if not full:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        return {"ok": True, "batch": _format_batch_record(await with_local_edits(rt.store, full))}

    @router.post("/batches")
    async def studio_create_batch(req: CreateBatchReq, request: Request) -> dict[str, Any]:
        return await submit_studio_batch(_rt(request), req)

    @router.post("/tasks")
    async def studio_create_tasks(req: CreateBatchReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        variants = max(MIN_VARIANTS_PER_REGION, min(MAX_VARIANTS_PER_REGION, req.variants_per_region))
        regions = list(dict.fromkeys(get_region_profile(region).name for region in req.regions if region.strip()))
        if not regions:
            raise HTTPException(status_code=422, detail="请至少选择 1 个目标地区")
        slots = [(region, variant) for region in regions for variant in range(1, variants + 1)]
        skeletons = [None] * len(slots)
        # New Studio tasks default to free writing. Preserve explicit template settings
        # from older clients and the pinned reference used for a remix.
        free = req.free_copy
        if free is None:
            free = not (req.model_fields_set & {"skeleton_mode", "skeleton_start_index", "host_share_tenths"})
        free = bool(free and req.two_stage_copy and not req.use_fallback_planner and req.skeleton_pool is None)
        if free:
            skeletons = [free_copy.skeleton() for _ in slots]
            role_modes = [None] * len(slots)
        elif req.two_stage_copy and not req.use_fallback_planner:
            workspace = skeleton_workspace()
            library = await asyncio.to_thread(load_skeleton_library, workspace)
            try:
                pool = (library["skeletons"] if req.skeleton_pool is None
                        else resolve_skeleton_pool(library, req.skeleton_pool))
                for entry in pool:
                    jade_remix.checked(entry)
                skeletons, role_modes, _ = await asyncio.to_thread(
                    plan_copy_slots, library, pool, [get_region_profile(region).id for region, _ in slots],
                    normalize_skeleton_mode(req.skeleton_mode or library["mode"]), req.skeleton_start_index,
                    workspace, req.host_share_tenths,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if len(skeletons) != len(slots):
                raise HTTPException(status_code=422, detail="叙事骨架库没有启用项")

        else:
            role_modes = assign_role_modes(len(slots), req.host_share_tenths)
        elements = [None] * len(slots) if free else assign_showroom_element_sets(len(slots), pick_count=3)
        group_id = uuid.uuid4().hex if variants > 1 else None
        opening_shots = [None] * len(slots) if free else assign_opening_shots(len(slots))
        showroom_beats = [None] * len(slots) if free else assign_showroom_beats(len(slots))
        tasks = []
        pricing = await get_libtv_pricing() if req.model_id in libtv_reference.SUPPORTED_MODELS else {}
        created_at = _utc_now()
        for index, ((region, variant), skeleton, role_mode, opening_shot, showroom_beat) in enumerate(
            zip(slots, skeletons, role_modes, opening_shots, showroom_beats, strict=True), start=1
        ):
            if skeleton and skeleton.get("jadeReference"):
                skeleton, opening_shot = jade_remix.slot(skeleton, variant, opening_shot)
            task_req = req.model_copy(update={
                "free_copy": free, "free_copy_place": req.free_copy_place if len(regions) == 1 else "",
                "regions": [region], "variants_per_region": 1, "concurrency": 1,
                "wardrobe_start_index": req.wardrobe_start_index + index - 1,
            })
            created = await submit_studio_batch(
                rt, task_req, task_slot=(index, variant), task_skeleton=skeleton,
                task_role_mode=role_mode, task_opening_shot=opening_shot,
                task_showroom_beat=showroom_beat, task_created_at=created_at,
                task_showroom_elements=elements[index - 1],
                copy_group_id=group_id, pricing=pricing,
            )
            tasks.append(created["batch"])
        result = {"ok": True, "tasks": tasks}
        if pricing:
            # The Mac should render the same account snapshot used for these tasks.
            result["libtv_pricing"] = {**pricing, "reference_prompt_prefix": libtv_reference.GRAY_PREFIX}
        return result

    @router.post("/batches/{run_id}/jobs/{job_id}/regenerate-copy")
    async def studio_regenerate_copy(
        run_id: str, job_id: str, req: RegenerateCopyReq, request: Request,
    ) -> dict[str, Any]:
        rt = _rt(request)
        if run_id in regenerating:
            raise HTTPException(status_code=409, detail="当前批次正在重写文案或分镜")
        regenerating.add(run_id)
        try:
            rec = await rt.store.get_run(run_id)
            if not rec or rec["workflow"] != "shihuaji":
                raise HTTPException(status_code=404, detail="拾花集批次不存在")
            if rec["status"] in {
                RunStatus.RUNNING.value, RunStatus.QUEUED.value, RunStatus.POLLING.value,
                RunStatus.WAITING_APPROVAL.value,
            }:
                raise HTTPException(status_code=409, detail="请待批次结束后再重写文案或分镜")
            state = rec["state"]
            jobs = state.get("jobs") or narrative_job_preview(run_id, state, stopped=True)
            job = next((job for job in jobs if job["id"] == job_id), None)
            if job is None:
                raise HTTPException(status_code=404, detail="文案不存在")
            if job.get("status") == "done":
                raise HTTPException(status_code=409, detail="该条文案已有成片，请保留成片后另开批次创作")

            current_id = job.get("skeleton_id")
            requested_id = req.skeleton_id.strip().upper()
            pinned = job.get("skeleton_snapshot") or state.get("task_skeleton") or {}
            free = current_id == "FREE"
            if not req.only_stage2:
                free = requested_id == "FREE" or (
                    not requested_id and not pinned.get("jadeReference")
                    and (free if req.free_copy is None else req.free_copy)
                )
            workspace = skeleton_workspace()
            library = {"skeletons": []} if free else await asyncio.to_thread(load_skeleton_library, workspace)
            engine = NarrativeEngine(
                ExecutionContext(run_id, "shihuaji", state, rec["budget"], rt.store, rt.executor), library, workspace,
            )
            engine.pronunciation_mode = saved_mode(job, state)
            chosen_seconds = req.duration or job.get("duration") or engine.duration
            if free:
                engine.max_duration = min(engine.max_duration, free_copy.MAX_SECONDS)
                if not req.only_stage2:
                    chosen_seconds = req.duration or engine.max_duration
            engine.duration = max(4, min(engine.max_duration, int(chosen_seconds)))
            profile = get_region_profile(job["region"])
            skeletons = normalize_skeleton_items(library["skeletons"]) if not free else []
            reuse_reference = bool(pinned.get("jadeReference") and requested_id in ("", current_id))
            if reuse_reference:
                requested_id = pinned["id"]
                skeletons = [pinned]
            draft: dict[str, Any] = {
                **{k: job.get(k) for k in studio_outfit.FIELDS},
                "key": f"{job_id}_revision_{uuid.uuid4().hex[:8]}", "job_id": job_id,
                "region": job["region"], "variant": job["variant"],
            }

            async def checkpoint() -> None:
                await rt.store.put_fact("studio.skeleton_revision", job_id, draft, run_id=run_id)

            regen_t0 = time.monotonic()
            if req.only_stage2:
                if requested_id and current_id != requested_id:
                    raise HTTPException(status_code=422, detail="仅重出分镜时沿用原骨架")
                skeleton = job.get("skeleton_snapshot") or next(
                    (sk for sk in library["skeletons"] if sk["id"] == current_id), None,
                )
                if skeleton is None:
                    raise HTTPException(status_code=422, detail="该条暂无前客后代分段，请先选骨架重写")
                item = apply_skeleton_copy_edits(job, req.model_dump(exclude_none=True))
                if req.title is not None and req.title.strip():
                    item["title"] = req.title.strip()
                if req.duration is not None:
                    if not 4 <= req.duration <= engine.max_duration:
                        raise ValueError(f"分镜时长须在 4–{engine.max_duration} 秒内")
                    item["duration"] = req.duration
                item["duration"] = _edited_duration(
                    item, 4, engine.max_duration,
                    retime=req.duration is None and item["copywriting"] != job["copywriting"],
                )
                if item["copywriting"] != job["copywriting"]:
                    _invalidate_translation(item)
                item["hook"] = first_sentence(item["copywriting"])
                if issues := copy_issues(
                    {**item, "video_prompt": ""}, profile,
                    role_mode=job.get("role_mode"), max_duration=item["duration"],
                ):
                    raise ValueError("；".join(issues))
                draft.update(
                    skeleton=dict(skeleton, focus_category=job.get("focus_category")),
                    copy=item,
                    role_mode=job.get("role_mode"),
                    opening_shot=job.get("opening_shot"),
                    showcase_refs=job.get("showcase_refs"),
                    showroom_elements=job.get("showroom_elements"), showroom_beat=job.get("showroom_beat"),
                )
            elif free:
                place = (job.get("local_context") or {}).get("place") or state.get("free_copy_place", "")
                context = free_copy.local_context(job["region"], place)
                draft.update(skeleton=free_copy.skeleton(), local_context=context, role_mode=None)
                draft["previous_subject"] = (job.get("topic_plan") or {}).get("subject") or job.get("title") or ""
                # Rewrites use today's season. Keep manual overrides, replace a previous automatic draw.
                original = (state.get("draft_outfits") or {}).get("r1_v1", {})
                if not job.get("outfit_path") or original.get("outfit_path") == job.get("outfit_path"):
                    wardrobe = {**state, "free_copy": True, "local_contexts": {job["region"]: context}}
                    wardrobe.pop("draft_outfits", None)
                    outfit = studio_outfit.plan_outfits(wardrobe, [job["region"]], 1).get("r1_v1")
                    if outfit:
                        draft.update(outfit)
                await engine.write_copy(draft, [], checkpoint)
            else:
                candidates = [sk for sk in skeletons if sk["id"] == requested_id] if requested_id else [
                    sk for sk in skeletons if sk["id"] != current_id
                ]
                if not requested_id and not candidates:
                    candidates = skeletons
                if not candidates:
                    detail = "指定骨架不存在或未启用" if requested_id else "没有其他启用的骨架"
                    raise HTTPException(status_code=422, detail=detail)
                # An explicit selection is equivalent to pinning an outfit. For auto redraw,
                # apply the market and one-item quota if possible.
                mode = "sequential" if requested_id else "random"
                role = job.get("role_mode") or state.get("task_role_mode")
                if role not in {"host", "visitor"}:
                    role = assign_role_modes(1, state.get("host_share_tenths", DEFAULT_HOST_SHARE_TENTHS))[0]
                if not requested_id:
                    candidates = [sk for sk in candidates if template_role(sk, role) == role] or candidates
                picked, _ = select_skeletons_for_batch(candidates, 1, mode, region_id=profile.id)
                role_mode = template_role(picked[0], role)
                opening_shot = ((job.get("opening_shot") or state.get("task_opening_shot"))
                                if reuse_reference else None) or assign_opening_shots(1)[0]
                sk_regen = dict(picked[0])
                sk_regen["role_mode"] = role_mode
                if engine.duration <= 16:
                    sk_regen["fast_15s"] = True
                draft["skeleton"] = sk_regen
                draft["role_mode"] = role_mode
                draft["opening_shot"] = opening_shot
                other_briefs = [
                    skeleton_brief_summary(other) for other in jobs
                    if other["id"] != job_id and other.get("region") == job["region"] and other.get("creative_brief")
                ]
                await engine.write_copy(draft, other_briefs, checkpoint)
            capacity_error = (
                speech_capacity_issue(draft["copy"], draft["copy"]["duration"]) if free else None
            )
            storyboard = {"video_prompt": ""} if capacity_error else await engine.write_storyboard(draft, checkpoint)
            regen_elapsed = round(max(0.0, time.monotonic() - regen_t0), 2)
            regen_timings = dict(draft.get("timings") or {})
            regen_timings["total_sec"] = regen_elapsed
            fresh = await rt.store.get_run(run_id)
            if not fresh or fresh["updated_at"] != rec["updated_at"]:
                raise HTTPException(status_code=409, detail="批次已更新，请刷新后重试")
            if not req.only_stage2 and (free or current_id == "FREE"):
                for key in SKELETON_JOB_FIELDS:
                    job.pop(key, None)
                job.update({key: draft.get(key) for key in studio_outfit.FIELDS})
                if state.get("task_index"):
                    state.update(free_copy=free, task_skeleton=draft["skeleton"], task_role_mode=draft.get("role_mode"))
                    if free:
                        state["local_contexts"] = {job["region"]: draft["local_context"]}
                        if draft.get("outfit_path") and original.get("outfit_path") == job["outfit_path"]:
                            state["draft_outfits"] = {"r1_v1": {k: draft.get(k) for k in studio_outfit.FIELDS}}
            job.update(
                draft["copy"], **storyboard, status="planned", adk_stage="assembled",
                progress=0, error=None, cached=False,
                copy_elapsed_sec=regen_elapsed, stage_timings=regen_timings,
            )
            job.pop("copy_review_pending", None)
            state.pop("recreated_from", None)
            if not req.only_stage2:
                job.pop("template_id", None)
                job.pop("subtitle_ass_path", None)
                job.pop("subtitle_tracks", None)
                job.pop("subtitle_timing_source", None)
                job["subtitle_zh_path"] = job["subtitle_en_path"] = None
            regen_txt = format_elapsed_sec(regen_elapsed)
            regen_breakdown = format_stage_timings(regen_timings)
            if req.only_stage2:
                job["detail"] = f"已更新分镜（耗时 {regen_txt}）"
            else:
                job["detail"] = (
                    f"已重写口播与分镜（耗时 {regen_txt}：{regen_breakdown}）"
                    if regen_breakdown else f"已重写口播与分镜（耗时 {regen_txt}）"
                )
            quality = "2.1 分镜通过门禁" if req.only_stage2 else "多体裁口播与 2.1 分镜均通过门禁"
            if free:
                quality = "自由文案 · 已核对逐镜台词和时长"
            if capacity_error:
                job.update(detail=capacity_error, error=capacity_error, status="failed", adk_stage="failed")
                quality = capacity_error
            job["quality_notes"] = " · ".join(filter(None, (quality, job.get("market_fit_note"))))
            if not any(other.get("status") == "done" for other in jobs):
                state["batch_status"] = "planned"
            if not any(other.get("status") == "failed" for other in jobs):
                state["last_error"] = None
            await asyncio.to_thread(prepare_subtitles, job, state)
            state["jobs"] = jobs
            async with track_opening(rt.store, state, job) as duplicate:
                if duplicate and not req.only_stage2:
                    raise HTTPException(status_code=409, detail=duplicate)
                await rt.store.update_run(
                    run_id, status=RunStatus.DONE, current_node=None, state=state, budget=rec["budget"],
                )
            await rt.store.emit_trace(run_id, "job_update", node_name="regenerate_copy", detail={"job": job})
            return {
                "ok": True, "job": _prompt_preview(job, state),
                "batch": _format_batch_record(dict(rec, state=state, status=RunStatus.DONE.value)),
            }
        except (NarrativeDraftError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            regenerating.discard(run_id)

    @router.post("/batches/{run_id}/produce")
    async def studio_produce_batch(run_id: str, req: ProduceBatchReq, request: Request) -> dict[str, Any]:
        lock = produce_locks.get(run_id)
        if lock is None:
            lock = produce_locks[run_id] = asyncio.Lock()
        async with lock:
            return await _submit_batch_videos(run_id, req, _rt(request))

    async def _submit_batch_videos(run_id: str, req: ProduceBatchReq, rt: ControlPlaneRuntime) -> dict[str, Any]:
        if run_id in regenerating:
            raise HTTPException(status_code=409, detail="请先等待口播或分镜更新完成")
        rec = await rt.store.get_run(run_id)
        if not rec or rec["workflow"] != "shihuaji":
            raise HTTPException(status_code=404, detail="run_id 不存在")
        active_states = {RunStatus.QUEUED.value, RunStatus.RUNNING.value, RunStatus.POLLING.value}
        queue = active_video_batches.get(run_id)
        # Bridge the scheduler's short startup/finalization window for consecutive clicks.
        if req.only_job_id and queue is None:
            for _ in range(40):
                if rec["status"] not in active_states or rec["current_node"] == "lock_references":
                    break
                await asyncio.sleep(0.05)
                rec = await rt.store.get_run(run_id)
                if rec is None:
                    raise HTTPException(status_code=404, detail="run_id 不存在")
                queue = active_video_batches.get(run_id)
                if queue is not None:
                    break
        if queue is None and rec["status"] in active_states:
            raise HTTPException(status_code=409, detail="当前批次尚无可提交的单条视频，请刷新该条状态")
        state = dict(rec["state"])
        if queue is not None:
            job_id = (req.only_job_id or "").strip()
            if not job_id or req.job_ids is not None:
                raise HTTPException(status_code=409, detail="批次运行期间，请单独提交提示词已就绪的条目")
            jobs = narrative_job_preview(run_id, state) if queue.planning else state.get("jobs") or []
            job = next((j for j in jobs if j["id"] == job_id), None)
            if job is None or not job["video_prompt"]:
                raise HTTPException(status_code=409, detail="该条提示词尚未通过质检")
            if job["status"] not in {"drafting", "planned", "failed"}:
                return {"ok": True, "run_id": run_id, "batch": _format_batch_record(rec)}
            state["jobs"] = [job]
        elif not state.get("jobs"):
            state["jobs"] = narrative_job_preview(run_id, state, stopped=True)
        if not any(str(job.get("video_prompt") or "").strip() for job in state["jobs"]):
            raise HTTPException(status_code=409, detail="请待文案和提示词就绪后再生成视频")
        if req.model_id and req.model_id in LIBTV_MODELS:
            state["model_id"] = req.model_id
        model_id = str(state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
        spec = LIBTV_MODELS.get(model_id, LIBTV_MODELS[DEFAULT_VIDEO_MODEL_ID])
        if req.ratio:
            state["ratio"] = normalize_ratio(model_id, req.ratio)
        if req.resolution:
            state["resolution"] = normalize_resolution(model_id, req.resolution)
        elif req.model_id or not state.get("resolution"):
            state["resolution"] = normalize_resolution(
                model_id, str(state.get("resolution") or spec["default_resolution"])
            )
        if await asyncio.to_thread(_reference_awaiting_recovery, rec["state"]):
            if any(state.get(k) != rec["state"].get(k) for k in ("model_id", "ratio", "resolution")):
                raise HTTPException(status_code=409, detail="请先取回云端任务，再新建任务更改模型、画幅或分辨率。")
        else:
            state[libtv_reference.SLOT] = await _automatic_reference(
                model_id, state["resolution"], state.get("ratio", "9:16"),
                previous=rec["state"].get(libtv_reference.SLOT),
            )
        if req.enable_sound is not None:
            state["enable_sound"] = bool(req.enable_sound)
        if req.count is not None:
            state["count"] = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(req.count)))
        if req.normalize_loudness is not None:
            state["normalize_loudness"] = bool(req.normalize_loudness)
        min_dur = int(spec["min_duration"])
        max_dur = int(spec["max_duration"])
        cap_dur = max(min_dur, min(max_dur, int(state.get("duration", max_dur))))
        state["duration"] = cap_dur
        range_min = (
            max(min_dur, min(cap_dur, int(state["min_duration"])))
            if state.get("min_duration") is not None
            else min_dur
        )
        if state.get("min_duration") is not None:
            state["min_duration"] = range_min

        selected_ids: set[str] | None = None
        if req.job_ids is not None:
            cleaned = {str(jid).strip() for jid in req.job_ids if str(jid).strip()}
            if not cleaned:
                raise HTTPException(status_code=400, detail="请至少选择 1 条文案再生成视频")
            selected_ids = cleaned
        elif req.only_job_id and req.only_job_id.strip():
            selected_ids = {req.only_job_id.strip()}

        jobs = list(state.get("jobs") or [])
        wardrobe_ratings = load_ratings()
        if selected_ids is not None:
            existing_ids = {str(j.get("id") or "") for j in jobs}
            if not (selected_ids & existing_ids):
                raise HTTPException(status_code=404, detail="所选文案不存在于当前批次中")
            if not any(j["id"] in selected_ids and j.get("video_prompt") for j in jobs):
                raise HTTPException(status_code=409, detail="所选条目尚无通过质检的提示词")
        for job in jobs:
            patch = req.edits.get(job["id"]) if queue is None or not queue.planning else None
            if job.get("status") in {"planned", "failed", "drafting"} and (
                selected_ids is None or job["id"] in selected_ids
            ):
                if patch and unchanged_replay(state, job):
                    # The desktop client includes unchanged form fields in every submission.
                    patch = dict(patch)
                    for name in ("title", "copywriting", "duration", "video_prompt"):
                        val = patch.get(name)
                        if name == "video_prompt" and isinstance(val, str):
                            val = libtv_reference.clean_prompt(val)
                        if val == job.get(name):
                            patch.pop(name, None)
            before_duration = job.get("duration")
            if patch:
                old_job_snapshot = dict(job)
                orig_copy = str(job.get("copywriting") or "")
                orig_prompt = str(job.get("video_prompt") or "")
                copy_changed_in_patch = False
                prompt_manually_changed = False
                if "title" in patch and patch["title"] is not None:
                    job["title"] = str(patch["title"]).strip()
                if "copywriting" in patch and patch["copywriting"] is not None:
                    new_patch_copy = str(patch["copywriting"])
                    job["copywriting"] = new_patch_copy
                    if new_patch_copy.strip() != orig_copy.strip():
                        copy_changed_in_patch = True
                        _invalidate_translation(job)
                        mapped_ok = False
                        if job.get("skeleton_id"):
                            try:
                                job.update(apply_skeleton_copy_edits(dict(job, copywriting=orig_copy), patch))
                                mapped_ok = True
                            except ValueError:
                                pass
                        if not mapped_ok and new_patch_copy.strip():
                            g_act, p_act, s_act = split_copy_into_three_acts(new_patch_copy)
                            job["guest_copy"] = g_act
                            job["pivot_line"] = p_act
                            job["spokesperson_copy"] = s_act
                        if not new_patch_copy.strip():
                            job.update(guest_copy="", pivot_line="", spokesperson_copy="")
                if "video_prompt" in patch and patch["video_prompt"] is not None:
                    raw_prompt = libtv_reference.clean_prompt(str(patch["video_prompt"]))
                    new_patch_prompt = normalize_storyboard(raw_prompt)
                    if strip_prompt_duration_header(new_patch_prompt) != strip_prompt_duration_header(orig_prompt):
                        prompt_manually_changed = True
                    job["video_prompt"] = new_patch_prompt
                if "duration" in patch and patch["duration"] is not None:
                    try:
                        job["duration"] = max(min_dur, min(max_dur, int(patch["duration"])))
                    except (TypeError, ValueError):
                        pass
                if copy_changed_in_patch or "duration" in patch:
                    job["duration"] = _edited_duration(job, min_dur, max_dur)
                if copy_changed_in_patch and not prompt_manually_changed and str(job.get("video_prompt") or "").strip():
                    # 用户改了口播文案但未手动改提示词就点「生视频」：自动把最新台词与时长同步进提示词
                    synced_prompt, replaced_ok = sync_prompt_voiceover_inplace(
                        str(job["video_prompt"]),
                        old_job_snapshot,
                        job,
                    )
                    if not replaced_ok:
                        raise HTTPException(status_code=422, detail="提示词里的台词还没有同步，请核对后再生成视频")
                    job["video_prompt"] = synced_prompt
                elif job.get("duration") and job.get("video_prompt") and not unchanged_replay(state, job):
                    job["video_prompt"] = _fit_prompt_duration(
                        str(job["video_prompt"]), before_duration, int(job["duration"]),
                    )
                if copy_changed_in_patch or before_duration != job.get("duration"):
                    _refresh_timeline(job)
                if (copy_changed_in_patch or prompt_manually_changed or before_duration != job.get("duration")
                        or job.get("title") != old_job_snapshot.get("title")):
                    job.update(copy_review_pending=True, quality_notes="已编辑，待复核")
                if "outfit_path" in patch:
                    o_path = str(patch.get("outfit_path") or "").strip()
                    targeted = selected_ids is None or job["id"] in selected_ids
                    if o_path and targeted and not allowed_protagonist(o_path, wardrobe_ratings):
                        raise HTTPException(status_code=409, detail="所选花花角色图评分低于 60 分，请先换装或重新生成")
                    if o_path and Path(o_path).is_file():
                        job["outfit_path"] = o_path
                        job["outfit_id"] = str(patch.get("outfit_id") or job.get("outfit_id") or "")
                        job["outfit_name"] = str(
                            patch.get("outfit_name") or job.get("outfit_name") or Path(o_path).stem
                        )
                    elif o_path == "":
                        job["outfit_path"] = None
                        job["outfit_id"] = None
                        job["outfit_name"] = None
            is_targeted = selected_ids is None or job["id"] in selected_ids
            if is_targeted and job.get("video_prompt") and job.get("status") in {"planned", "failed", "drafting"}:
                profile = get_region_profile(job["region"])
                if issue := spoken_issue(job, profile):
                    raise HTTPException(status_code=422, detail=f"第 {job.get('index', 1)} 条：" + issue)
                if not unchanged_replay(state, job):
                    job["video_prompt"] = ensure_mandarin_voice(
                        job["video_prompt"], profile, pronunciation_mode=saved_mode(job, state),
                        spoken_copy=str(job.get("copywriting") or ""),
                        free_copy=job.get("skeleton_id") == "FREE",
                    )
                if job.get("duration") is not None:
                    clamped_jd = max(min_dur, min(max_dur, int(job["duration"])))
                    if not unchanged_replay(state, job):
                        clamped_jd = _edited_duration(job, min_dur, max_dur)
                    if clamped_jd != int(job["duration"]):
                        job["duration"] = clamped_jd
                        if job.get("video_prompt"):
                            job["video_prompt"] = _fit_prompt_duration(
                                str(job["video_prompt"]), before_duration, clamped_jd,
                            )
                        _refresh_timeline(job)
                if conflicts := studio_outfit.outfit_issues(job):
                    raise HTTPException(status_code=422, detail=conflicts[0])
                if not unchanged_replay(state, job) and (issue := speech_capacity_issue(job, int(job.get("duration") or cap_dur))):
                    raise HTTPException(status_code=422, detail=f"第 {job.get('index', 1)} 条：" + issue)
                if not unchanged_replay(state, job) and (
                    state.get("recreated_from") or job.get("skeleton_id") or job.get("copy_review_pending")
                    or SHOT_STORYBOARD_HEADING_RE.search(job["video_prompt"])
                ):
                    if issues := _review_script(job):
                        raise HTTPException(status_code=422, detail=f"第 {job.get('index', 1)} 条：" + "；".join(issues))
                    job.update(quality_notes="口播与逐镜台词复核通过", copy_review_pending=False)
                job["status"] = "pending"
                job["error"] = None
                job["detail"] = "正在提交 LibTV 生视频…"

        state["jobs"] = jobs
        state["plan_only"] = False
        state["batch_status"] = "running"
        state["last_error"] = None
        if selected_ids is not None:
            sorted_ids = sorted(selected_ids)
            state["only_job_ids"] = sorted_ids
            if len(sorted_ids) == 1:
                state["only_job_id"] = sorted_ids[0]
            else:
                state.pop("only_job_id", None)
        else:
            state.pop("only_job_id", None)
            state.pop("only_job_ids", None)
        if req.video_provider:
            state["video_provider"] = req.video_provider

        if req.wardrobe_mode is not None:
            state["wardrobe_mode"] = normalize_wardrobe_mode(req.wardrobe_mode)
        if req.wardrobe_start_index is not None:
            state["wardrobe_start_index"] = max(0, int(req.wardrobe_start_index))

        # Refresh references & protagonist wardrobe if provided so newly locked 3/4 refs & outfits are picked up
        max_ref_audio_sec = float(spec.get("max_ref_audio_sec", 29.0))
        if req.protagonist_wardrobe is not None:
            fb_prot = str((req.references or state.get("references") or {}).get("protagonist") or "")
            norm_prod_wardrobe = normalize_wardrobe_items(
                req.protagonist_wardrobe,
                fallback_protagonist_path=fb_prot,
                require_existing=True,
            )
            state["protagonist_wardrobe"] = norm_prod_wardrobe
            state["wardrobe_refs"] = norm_prod_wardrobe
        if req.references or req.protagonist_wardrobe is not None:
            merged_prod_refs = dict(state.get("references") or {})
            merged_prod_refs.update({k: v for k, v in (req.references or {}).items() if v is not None})
            protagonist = str(merged_prod_refs.get("protagonist") or "")
            if protagonist and not allowed_protagonist(protagonist, wardrobe_ratings):
                merged_prod_refs.pop("protagonist")
            prod_wardrobe = list(state.get("protagonist_wardrobe") or [])
            if prod_wardrobe and (
                not str(merged_prod_refs.get("protagonist") or "").strip()
                or not Path(str(merged_prod_refs.get("protagonist") or "")).is_file()
            ):
                merged_prod_refs["protagonist"] = prod_wardrobe[0]["path"]
            state["references"] = merged_prod_refs
            locked: list[dict[str, str]] = []
            slots = [
                ("protagonist", "主人公花花", "image"),
                ("storefront", "门头", "image"),
                ("lobby", "大厅", "image"),
                ("reference_audio", "参考音频", "audio"),
            ]
            for slot, label, kind in slots:
                src = str(merged_prod_refs.get(slot) or "").strip()
                if not src or not Path(src).is_file():
                    if slot == "storefront":
                        continue
                    raise HTTPException(status_code=400, detail=f"请先上传并锁定「{label}」参考素材")
                final_src = src
                if kind == "audio" and queue is None:
                    trim_res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.MEDIA_PROCESS,
                            run_id=run_id,
                            node_name="produce.prepare_audio",
                            payload={
                                "operation": "prepare_reference_audio",
                                "file_path": src,
                                "output_dir": str(Path(state["work_dir"]) / "prepared_audio"),
                                "max_sec": max_ref_audio_sec,
                            },
                            input_files=[src],
                            idempotent=True,
                        ),
                        budget_state={},
                    )
                    final_src = str(trim_res.data.get("output_path") or src)
                locked.append({"slot": slot, "label": label, "kind": kind, "path": final_src, "original_path": src})
            state["locked_refs"] = locked

        if queue is not None:
            slots = {ref["slot"] for ref in state.get("locked_refs") or []}
            if not {"protagonist", "lobby", "reference_audio"} <= slots:
                raise HTTPException(status_code=400, detail="请先上传并锁定花花、展厅及参考音频")
            try:
                await queue.submit(state)
            except NarrativeDraftError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            updated = await rt.store.get_run(run_id)
            return {"ok": True, "run_id": run_id, "batch": _format_batch_record(updated) if updated else None}

        previous_task = rt.scheduler._active_tasks.get(run_id)
        if previous_task and not previous_task.done() and rec["status"] == RunStatus.DONE.value:
            await asyncio.shield(previous_task)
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
            await asyncio.gather(task, return_exceptions=True)
        rec = await rt.store.get_run(run_id)
        if rec:
            state = dict(rec["state"])
            if state.get("task_index"):
                for job in state.get("jobs") or []:
                    if job.get("status") in {"pending", "running"}:
                        job.update(status="failed", error="任务已停止", detail="任务已停止，可单独重试")
            state["batch_status"] = "failed"
            await rt.store.update_run(
                run_id,
                status=RunStatus.CANCELLED,
                current_node=rec["current_node"],
                state=state,
                budget=rec["budget"],
            )
        return {"ok": True, "run_id": run_id, "status": "CANCELLED"}

    @router.post("/batches/{run_id}/jobs/{job_id}/clean-master")
    async def studio_clean_master(run_id: str, job_id: str, request: Request) -> dict[str, Any]:
        lock = master_locks.setdefault(run_id, asyncio.Lock())
        async with lock:
            rec, paths, cached = await save_clean_master(_rt(request).store, run_id, job_id)
        return {"ok": True, "batch": _format_batch_record(rec), "paths": paths, "cached": cached}

    @router.post("/batches/{run_id}/jobs/{job_id}/repair-delivery")
    async def studio_repair_delivery(
        run_id: str, job_id: str, req: RepairDeliveryReq, request: Request,
    ) -> dict[str, Any]:
        from workflows.studio_delivery import repair_deliverables

        store = _rt(request).store
        lock = produce_locks.setdefault(run_id, asyncio.Lock())
        if lock.locked():
            raise HTTPException(409, "这批任务正在处理，请稍后再试")
        async with lock:
            rec = await edit_record(store, runway, run_id)
            if rec["workflow"] != "shihuaji" or rec["state"].get("history_imported"):
                raise HTTPException(409, "仅支持补齐本机生成的普通视频任务")
            job = selected_job(rec, job_id, req.expected_output_path)
            if (job.get("video_review") or {}).get("status") == "running":
                raise HTTPException(409, "请等当前审片结束后再补齐交付文件")
            try:
                await repair_deliverables(job, rec["state"])
            except (ValueError, OSError) as exc:
                raise HTTPException(409, str(exc)) from exc
            saved = await save_edit(store, runway, rec, job)
        return {"ok": True, "batch": _format_batch_record(saved), "complete": job["delivery_status"] == "complete"}

    @router.post("/batches/{run_id}/jobs/{job_id}/review-video")
    async def studio_review_job_video(run_id: str, job_id: str, request: Request) -> dict[str, Any]:
        from workflows.video_review import ReviewSuperseded, current_review_job, review_generated_video, review_source

        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec or rec.get("workflow") != "shihuaji":
            raise HTTPException(status_code=404, detail="未找到该任务批次")
        state = dict(rec["state"])
        jobs = list(state.get("jobs") or [])
        target = next((j for j in jobs if j.get("id") == job_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="未找到该子任务")
        body: dict[str, Any] = {}
        try:
            raw_body = await request.json()
            if isinstance(raw_body, dict):
                body = raw_body
        except Exception:
            body = {}
        if "expected_output_path" in body and body["expected_output_path"] != target.get("output_path"):
            raise HTTPException(409, "任务视频已更新，请刷新后重新审片")
        requested = str(body.get("video_path") or "").strip()
        source = review_source(target, requested)
        if not source:
            if requested:
                raise HTTPException(409, "待审文件已失效或不属于当前任务版本，请刷新后重新审片")
            raise HTTPException(status_code=422, detail="该任务还没有可审核的本地视频文件")
        st_cfg = await asyncio.to_thread(load_studio_settings)
        override_model = str(body.get("reviewer_model", st_cfg.get("video_review_model")) or "").strip()
        effort = str(body.get("reasoning_effort") or (
            "" if "reviewer_model" in body else st_cfg.get("video_review_effort", "")
        )).strip()
        force_refresh = bool(body.get("force", True))
        try:
            report = await review_generated_video(
                rt.executor,
                run_id=run_id,
                job=target,
                video_path=source.path,
                copy_llm_model=str(state.get("llm_model") or ""),
                enable_sound=bool(state.get("enable_sound", True)),
                override_model=override_model,
                reasoning_effort=effort,
                budget_state=dict(rec.get("budget") or {}),
                force_refresh=force_refresh,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        try:
            async with current_review_job(rt.store, run_id, target, source) as (fresh, current):
                current["video_review"] = report
        except ReviewSuperseded as exc:
            raise HTTPException(409, "任务或成片已更新，已忽略旧版本的审片结果") from exc
        return {
            "ok": True,
            "review": report,
            "batch": _format_batch_record(fresh),
        }

    @router.post("/batches/{run_id}/jobs/{job_id}/recreate")
    async def studio_recreate_job(run_id: str, job_id: str, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec or rec.get("workflow") != "shihuaji" or not rec["state"].get("history_imported"):
            raise HTTPException(status_code=404, detail="没有找到该同步批次")
        source = next((j for j in rec["state"]["jobs"] if j["id"] == job_id), None)
        if not source:
            raise HTTPException(status_code=404, detail="没有找到该历史任务")
        new_id = f"shj_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        try:
            draft, warnings = await asyncio.to_thread(
                local_copy, _project_root(), run_id, rec["state"], source, f"job_01_{uuid.uuid4().hex[:10]}",
            )
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=f"无法复制历史任务。{exc}") from exc
        job = draft["jobs"][0]
        model = draft["model_id"]
        if source.get("duration") != job["duration"]:
            job["video_prompt"] = _fit_prompt_duration(
                job["video_prompt"], source.get("duration"), job["duration"],
            )
        _refresh_timeline(job)
        if not unchanged_replay(draft, job):
            job.update(copy_review_pending=True, quality_notes="时长已变，请按当前规则核对分镜")
        pricing = await get_libtv_pricing() if LIBTV_MODELS[model]["platform"] == "libtv" else {}
        ref = await _automatic_reference(model, draft["resolution"], draft["ratio"], pricing=pricing)
        draft[libtv_reference.SLOT] = ref
        job.update(video_estimate(model, draft["resolution"], draft["duration"], draft["count"],
                                  load_studio_settings(), pricing, reference_seconds=ref["duration"] if ref else 0))
        work_dir = _batch_runs_dir() / new_id
        work_dir.mkdir(parents=True, exist_ok=False)
        draft.update(created_at=_utc_now(), work_dir=str(work_dir), outputs_dir=str(_outputs_dir() / new_id))
        await asyncio.to_thread(prepare_subtitles, job, draft)
        await rt.store.create_run("shihuaji", "produce_videos", draft, budget={"limits": {"hero_video_shots": 300}},
                                  priority=80, run_id=new_id, planned_only=True)
        return {"ok": True, "run_id": new_id, "batch": _format_batch_record(await rt.store.get_run(new_id)),
                "warning": "；".join(warnings)}

    @router.get("/batches/{run_id}/jobs/{job_id}/subtitles")
    @router.post("/batches/{run_id}/jobs/{job_id}/subtitles")
    async def studio_subtitles(
        run_id: str, job_id: str, request: Request, response: Response, req: SubtitleDownloadReq | None = None,
    ) -> dict[str, Any]:
        rec = await _rt(request).store.get_run(run_id)
        if not rec or rec.get("workflow") != "shihuaji":
            raise HTTPException(status_code=404, detail="未找到指定制作批次")
        rec = await with_local_edits(_rt(request).store, rec)
        state = rec.get("state") or {}
        jobs = state.get("jobs") or narrative_job_preview(run_id, state, stopped=True)
        job = next((j for j in jobs if str(j.get("id")) == job_id), None)
        if not job:
            raise HTTPException(status_code=404, detail="未找到指定任务条目")
        response.headers["Cache-Control"] = "no-store"
        # The archive's time track cannot describe an independently cut timeline.
        recut = job.get("editroom_output_path") and job.get("output_path") != job.get("original_output_path")
        if recut and job["editroom_output_path"] == job["output_path"] and job.get("editroom_duration_sec"):
            # Estimate missing cues against this cut without changing the production script.
            job = {**job, "duration": job["editroom_duration_sec"], "video_prompt": ""}
        if not job.get("subtitle_zh_path") and not state.get("history_imported") and not recut:
            saved = history_subtitle_fallback(_rt(request).store, run_id, job_id)
            if saved and all(saved.get(key, "") == job.get(key, "") for key in (
                "copywriting", "english_copywriting", "video_prompt", "duration", "region"
            )) and saved["ratio"] == state.get("ratio", "9:16"):
                job = {**job, **saved}
                state = {**state, "outputs_dir": saved["outputs_dir"]}
        try:
            options = req.model_dump(exclude_none=True) if req else None
            return await asyncio.to_thread(download_subtitles, job, state, options)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.patch("/batches/{run_id}/jobs/{job_id}")
    async def studio_edit_job(
        run_id: str, job_id: str, req: EditJobReq, request: Request
    ) -> dict[str, Any]:
        rt = _rt(request)
        if run_id in regenerating:
            raise HTTPException(status_code=409, detail="当前任务正在重写文案或分镜，请稍候再保存")
        rec = await rt.store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        if rec["status"] in {RunStatus.RUNNING.value, RunStatus.QUEUED.value, RunStatus.POLLING.value}:
            raise HTTPException(status_code=409, detail="当前任务运行中，请先停止后再编辑")

        state = dict(rec["state"])
        jobs = [dict(j) for j in (state.get("jobs") or narrative_job_preview(run_id, state, stopped=True))]
        target_idx = next((i for i, j in enumerate(jobs) if str(j.get("id") or "") == job_id), None)
        if target_idx is None:
            raise HTTPException(status_code=404, detail="未找到指定任务条目")

        job = jobs[target_idx]
        profile = get_region_profile(job["region"])
        old_job = dict(job)
        model_id = str(state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
        spec = LIBTV_MODELS.get(model_id, LIBTV_MODELS[DEFAULT_VIDEO_MODEL_ID])
        min_dur = int(spec["min_duration"])
        max_dur = int(spec["max_duration"])
        cap_dur = max(min_dur, min(max_dur, int(state.get("duration", max_dur))))

        changed_fields: list[str] = []
        if req.pronunciation_mode is not None:
            if state.get("history_imported") or job.get("status") in {"running", "done"} or job.get("task_id"):
                raise HTTPException(status_code=409, detail="已提交的任务不能改注音，请复制后再修改")
            target_mode = "off" if is_cantonese_profile(profile) else req.pronunciation_mode
            if target_mode != saved_mode(job, state):
                job["pronunciation_mode"] = target_mode
                if len(jobs) == 1:
                    state["pronunciation_mode"] = target_mode
                changed_fields.append("注音")
        copy_changed = False
        original_prompt = libtv_reference.clean_prompt(str(job.get("video_prompt") or "").strip())
        draft_prompt = (
            normalize_storyboard(libtv_reference.clean_prompt(req.video_prompt.strip()))
            if req.video_prompt is not None else original_prompt
        )
        prompt_manually_changed = strip_prompt_duration_header(draft_prompt) != strip_prompt_duration_header(original_prompt)

        if req.title is not None:
            new_title = req.title.strip()
            if new_title != str(job.get("title") or ""):
                job["title"] = new_title
                changed_fields.append("标题")

        if req.outfit_path is not None:
            o_path = req.outfit_path.strip()
            if o_path:
                if not Path(o_path).is_file():
                    raise HTTPException(status_code=422, detail="所选花花穿搭图片文件不存在")
                if not allowed_protagonist(o_path, load_ratings()):
                    raise HTTPException(status_code=409, detail="所选花花角色图评分低于 60 分，请先换装或重新生成")
                job["outfit_path"] = o_path
                job["outfit_id"] = (req.outfit_id or "").strip() or job.get("outfit_id")
                job["outfit_name"] = (req.outfit_name or "").strip() or Path(o_path).stem
                changed_fields.append("穿搭")
            else:
                job["outfit_path"] = None
                job["outfit_id"] = None
                job["outfit_name"] = None
                changed_fields.append("穿搭")

        if req.copywriting is not None:
            orig_copy = str(job.get("copywriting") or "")
            new_copy = req.copywriting.strip()
            if new_copy != orig_copy:
                copy_changed = True
                job["copywriting"] = new_copy
                _invalidate_translation(job)
                changed_fields.append("文案")
                if new_copy:
                    mapped_ok = False
                    if job.get("skeleton_id"):
                        try:
                            mapped = apply_skeleton_copy_edits(
                                dict(job, copywriting=orig_copy), {"copywriting": new_copy},
                            )
                            if _copy_key(str(mapped["copywriting"])) == _copy_key(new_copy):
                                for seg_key in ("guest_copy", "pivot_line", "spokesperson_copy"):
                                    job[seg_key] = mapped[seg_key]
                                mapped_ok = True
                        except ValueError:
                            pass
                    if not mapped_ok:
                        g_act, p_act, s_act = split_copy_into_three_acts(new_copy)
                        job["guest_copy"] = g_act
                        job["pivot_line"] = p_act
                        job["spokesperson_copy"] = s_act
                else:
                    job.update(guest_copy="", pivot_line="", spokesperson_copy="")

        sync_prompt = req.sync_prompt if req.sync_prompt is not None else copy_changed and not prompt_manually_changed
        if not draft_prompt and req.sync_mode != "rewrite":
            # A failed first round has no existing shots to synchronize. Save the draft locally.
            sync_prompt = False
        if req.video_prompt is not None and not sync_prompt and draft_prompt != str(job.get("video_prompt") or ""):
            job["video_prompt"] = draft_prompt
            changed_fields.append("提示词")

        if req.duration is not None or copy_changed:
            requested = req.duration if req.duration is not None else (job.get("duration") or cap_dur)
            clamped_dur = _edited_duration(
                {**job, "duration": requested}, min_dur, max_dur,
                retime=copy_changed and req.duration is None and not prompt_manually_changed,
            )
            if clamped_dur != job.get("duration"):
                job["duration"] = clamped_dur
                changed_fields.append("时长")
                if not sync_prompt and str(job.get("video_prompt") or "").strip():
                    job["video_prompt"] = _fit_prompt_duration(
                        str(job["video_prompt"]), old_job.get("duration"), clamped_dur,
                    )
                _refresh_timeline(job)

        prompt_synced = False
        sync_mode_used = ""
        sync_warning = ""
        if sync_prompt:
            if not str(job.get("copywriting") or "").strip():
                raise HTTPException(status_code=422, detail="口播文案不能为空，请填好文案后再同步提示词")
            if not job.get("duration"):
                job["duration"] = cap_dur

            if job.get("skeleton_id") != "FREE" and not all(
                str(job.get(k) or "").strip() for k in ("guest_copy", "pivot_line", "spokesperson_copy")
            ):
                g_act, p_act, s_act = split_copy_into_three_acts(str(job["copywriting"]))
                job["guest_copy"] = g_act
                job["pivot_line"] = p_act
                job["spokesperson_copy"] = s_act

            existing_prompt = draft_prompt
            want_inplace_first = req.sync_mode in {"inplace", "auto"} and bool(existing_prompt)

            if want_inplace_first:
                synced_prompt, replaced_ok = sync_prompt_voiceover_inplace(
                    existing_prompt,
                    old_job,
                    job,
                )
                if replaced_ok:
                    job["video_prompt"] = synced_prompt
                    _refresh_timeline(job)
                    prompt_synced = True
                    sync_mode_used = "inplace"

            if not prompt_synced:
                regenerated_ok = False
                if (req.sync_mode == "rewrite" or not prompt_manually_changed) and not state.get("use_fallback_planner"):
                    workspace = skeleton_workspace()
                    current_sk_id = job.get("skeleton_id")
                    library = ({"skeletons": []} if current_sk_id == "FREE"
                               else await asyncio.to_thread(load_skeleton_library, workspace))
                    skeleton = job.get("skeleton_snapshot") or next(
                        (sk for sk in library["skeletons"] if sk["id"] == current_sk_id),
                        None,
                    )
                    if skeleton is None and library.get("skeletons"):
                        skeleton = library["skeletons"][0]
                    if skeleton is not None:
                        regenerating.add(run_id)
                        try:
                            engine = NarrativeEngine(
                                ExecutionContext(run_id, "shihuaji", state, rec["budget"], rt.store, rt.executor),
                                library,
                                workspace,
                            )
                            draft: dict[str, Any] = {
                                "key": f"{job_id}_sync_{uuid.uuid4().hex[:8]}",
                                "region": job["region"],
                                "variant": job.get("variant", 1),
                                "skeleton": dict(skeleton, focus_category=job.get("focus_category")),
                                "copy": dict(job),
                                "role_mode": job.get("role_mode"),
                                "opening_shot": job.get("opening_shot"),
                                "showcase_refs": job.get("showcase_refs"),
                                "showroom_beat": job.get("showroom_beat"),
                                "showroom_elements": job.get("showroom_elements"),
                            }

                            async def _sync_checkpoint() -> None:
                                await rt.store.put_fact("studio.skeleton_revision", job_id, draft, run_id=run_id)

                            timeout = 180 if req.sync_mode == "rewrite" else 40
                            storyboard = await asyncio.wait_for(engine.write_storyboard(draft, _sync_checkpoint), timeout)
                            parts = [str(job.get(k) or "") for k in ("guest_copy", "pivot_line", "spokesperson_copy")]
                            if _prompt_has_copy(str(storyboard.get("video_prompt") or ""), str(job["copywriting"]), parts):
                                job.update(storyboard)
                                regenerated_ok = True
                                sync_mode_used = "rewrite"
                        except Exception as exc:
                            logger.warning("edit_job write_storyboard failed for %s/%s: %s", run_id, job_id, exc)
                            sync_warning = str(exc)
                            regenerated_ok = False
                        finally:
                            regenerating.discard(run_id)

                if not regenerated_ok:
                    synced_prompt, replaced_ok = sync_prompt_voiceover_inplace(
                        existing_prompt,
                        old_job,
                        job,
                    )
                    if not replaced_ok:
                        raise HTTPException(
                            status_code=422,
                            detail="未能把新口播对齐到现有分镜，文案和提示词尚未保存。请核对提示词中的台词后再保存。",
                        )
                    job["video_prompt"] = synced_prompt
                    _refresh_timeline(job)
                    sync_mode_used = "inplace_fallback" if sync_warning else "inplace"
                prompt_synced = True

            if job.get("video_prompt") != original_prompt:
                changed_fields.append("提示词")

        if job.get("status") == "drafting" and str(job.get("video_prompt") or "").strip():
            job["status"] = "planned"
            job["adk_stage"] = "assembled"

        if changed_fields:
            if state.get("recreated_from"):
                state["recreated_from"].pop("script_sha256", None)
            if copy_changed:
                _refresh_timeline(job)
            if job.get("video_prompt") and job.get("status") != "done":
                job["video_prompt"] = ensure_mandarin_voice(
                    job["video_prompt"], profile, pronunciation_mode=saved_mode(job, state),
                    spoken_copy=str(job.get("copywriting") or ""),
                    free_copy=job.get("skeleton_id") == "FREE",
                )
            issues = _review_script(job)
            job["copy_review_pending"] = bool(issues)
            job["quality_notes"] = ("待复核：" + "；".join(issues)) if issues else "当前文案与分镜复核通过"
            if issues:
                sync_warning = "；".join(filter(None, (sync_warning, *issues)))
            elif job.get("status") == "failed" and not original_prompt and job.get("video_prompt"):
                job.update(status="planned", adk_stage="assembled", error=None)
                if not any(j.get("status") == "failed" for j in jobs):
                    state.update(batch_status="planned", last_error=None)
        if changed_fields and job.get("status") != "done":
            if prompt_synced:
                job["detail"] = (
                    "已保存文案，AI 已重写全套分镜提示词"
                    if sync_mode_used == "rewrite"
                    else "已保存文案并同步更新提示词台词"
                )
            else:
                job["detail"] = f"已更新{'、'.join(changed_fields)}"
        jobs[target_idx] = job
        await asyncio.to_thread(prepare_subtitles, job, state)
        state["jobs"] = jobs

        current = await rt.store.get_run(run_id)
        if not current or current["updated_at"] != rec["updated_at"]:
            raise HTTPException(status_code=409, detail="任务已在后台更新，请重新打开该任务后再保存")
        restored = (
            rec["status"] in {RunStatus.ESCALATED.value, RunStatus.CANCELLED.value}
            and job.get("status") == "planned" and old_job.get("status") == "failed"
        )
        async with track_opening(rt.store, state, job, record=copy_changed):
            await rt.store.update_run(
                run_id,
                status=RunStatus.DONE if restored else RunStatus(rec["status"]),
                current_node=None if restored else rec["current_node"],
                state=state,
                budget=rec["budget"],
            )
        await rt.store.emit_trace(
            run_id,
            "job_update",
            node_name="edit_job",
            detail={
                "job_id": job_id,
                "changed": changed_fields,
                "prompt_synced": prompt_synced,
                "sync_mode_used": sync_mode_used,
            },
        )
        updated = await rt.store.get_run(run_id)
        return {
            "ok": True,
            "run_id": run_id,
            "job": _prompt_preview(job, state),
            "changed": changed_fields,
            "prompt_synced": prompt_synced,
            "sync_mode_used": sync_mode_used,
            "sync_warning": sync_warning,
            "batch": _format_batch_record(updated) if updated else None,
        }

    @router.post("/batches/{run_id}/jobs/delete")
    async def studio_delete_batch_jobs(run_id: str, req: DeleteJobsReq, request: Request) -> dict[str, Any]:
        if run_id.startswith("tvc_"):
            if set(req.job_ids) != {run_id}:
                raise HTTPException(404, "未找到 TVC 任务")
            runway.hide(run_id)
            return {"ok": True, "run_id": run_id, "deleted_count": 1, "remaining_count": 0,
                    "run_deleted": True, "batch": None}
        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")

        target_ids = {str(jid).strip() for jid in req.job_ids if str(jid).strip()}
        if not target_ids:
            raise HTTPException(status_code=400, detail="请至少选择 1 条要删除的任务")

        state = dict(rec["state"])
        old_jobs = list(state.get("jobs") or _format_batch_record(rec)["jobs"])
        remaining = [dict(j) for j in old_jobs if str(j.get("id") or "") not in target_ids]
        deleted_count = len(old_jobs) - len(remaining)
        if deleted_count == 0:
            raise HTTPException(status_code=404, detail="未找到要删除的任务条目")

        # Deleting the sole / all remaining job(s) removes the task run itself cleanly
        # (including standalone tasks even if still active/drafting), while preserving exported outputs/.
        if not remaining:
            task = rt.scheduler._active_tasks.get(run_id)
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await rt.store.delete_run(run_id)
            runs_root = (_project_root() / "workspace" / "fvideo_app" / "runs").resolve()
            run_dir = (runs_root / run_id).resolve()
            if run_dir.is_dir() and run_dir.is_relative_to(runs_root) and run_dir != runs_root:
                shutil.rmtree(run_dir, ignore_errors=True)
            return {
                "ok": True,
                "run_id": run_id,
                "deleted_count": deleted_count,
                "remaining_count": 0,
                "run_deleted": True,
                "batch": None,
            }

        if rec["status"] in {RunStatus.RUNNING.value, RunStatus.QUEUED.value, RunStatus.POLLING.value}:
            raise HTTPException(status_code=409, detail="当前批次运行中，请先停止后再删除其中单条任务")

        for idx, job in enumerate(remaining, start=1):
            job["index"] = idx
        state["jobs"] = remaining
        state.pop("only_job_id", None)
        state.pop("only_job_ids", None)

        done_n = sum(1 for j in remaining if j.get("status") == "done")
        fail_n = sum(1 for j in remaining if j.get("status") == "failed")
        if done_n == len(remaining):
            state["batch_status"] = "done"
            state["last_error"] = None
        elif done_n > 0:
            state["batch_status"] = "partial"
            if fail_n == 0:
                state["last_error"] = None
        elif fail_n > 0:
            state["batch_status"] = "failed"
        else:
            state["batch_status"] = "planned"
            state["last_error"] = None

        next_run_status = RunStatus.DONE if state["batch_status"] != "failed" else RunStatus(rec["status"])
        await rt.store.update_run(
            run_id,
            status=next_run_status,
            current_node=None,
            state=state,
            budget=rec["budget"],
        )
        updated = await rt.store.get_run(run_id)
        return {
            "ok": True,
            "run_id": run_id,
            "deleted_count": deleted_count,
            "remaining_count": len(remaining),
            "run_deleted": False,
            "batch": _format_batch_record(updated) if updated else None,
        }

    @router.delete("/batches/{run_id}")
    async def studio_delete_batch(run_id: str, request: Request) -> dict[str, Any]:
        if run_id.startswith("tvc_"):
            runway.hide(run_id)
            return {"ok": True, "run_id": run_id}
        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        task = rt.scheduler._active_tasks.get(run_id)
        if task and not task.done():
            task.cancel()
        deleted = await rt.store.delete_run(run_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="run_id 不存在")

        runs_root = (_project_root() / "workspace" / "fvideo_app" / "runs").resolve()
        run_dir = (runs_root / run_id).resolve()
        if run_dir.is_dir() and run_dir.is_relative_to(runs_root) and run_dir != runs_root:
            shutil.rmtree(run_dir, ignore_errors=True)
        return {"ok": True, "run_id": run_id}

    @router.post("/batches/{run_id}/jobs/{job_id}/post-edit")
    async def studio_post_edit_job(
        run_id: str, job_id: str, req: PostEditJobReq, request: Request
    ) -> dict[str, Any]:
        lock = produce_locks.setdefault(run_id, asyncio.Lock())
        if lock.locked():
            raise HTTPException(409, "这条任务正在处理，请稍后再试")
        async with lock:
            try:
                if (req.save_final and not req.preview_only
                        and req.operation.strip().lower() in {"compose_materials", "reframe", "add_subtitles"}):
                    with TemporaryDirectory(dir=_outputs_dir(), prefix=".render-") as scratch:
                        return await _post_edit(run_id, job_id, req, _rt(request), scratch=Path(scratch))
                return await _post_edit(run_id, job_id, req, _rt(request))
            except RuntimeError as exc:
                _raise_clean_plugin_http_error(exc)

    async def _post_edit(
        run_id: str, job_id: str, req: PostEditJobReq, rt: ControlPlaneRuntime, *, scratch: Path | None = None,
    ) -> dict:
        rec = await edit_record(rt.store, runway, run_id)
        state = rec["state"]
        job = selected_job(rec, job_id, req.expected_output_path)
        local_only = rec["workflow"] == "tvc" or state.get("history_imported")
        op = req.operation.strip().lower()
        if local_only and op in {"remove_subtitles_libtv", "translate_subtitles"}:
            raise HTTPException(409, "此任务仅支持本地剪辑，请使用本地字幕工具")

        async def result(*, save: bool = True, **extra) -> dict:
            if op == "import_editroom":
                if not req.expected_output_path or not req.replacement_path:
                    raise HTTPException(400, "请确认当前任务版本并选择 Editroom 导出的视频")
                saved = await save_movie(
                    rt.store, runway, rec, job, _outputs_dir(),
                    editroom_export=Path(req.replacement_path), editroom_project=req.editroom_project_path,
                    editroom_sha256=req.editroom_project_sha256,
                    save_final=req.save_final,
                )
            elif op == "save_movie" or (req.save_final and op in {"compose_materials", "reframe", "add_subtitles"}):
                saved = await save_movie(rt.store, runway, rec, job, _outputs_dir() / "成片")
            else:
                saved = await save_edit(rt.store, runway, rec, job) if save else rec
            batch = saved["state"] if saved["workflow"] == "tvc" else _format_batch_record(saved)
            return dict(ok=True, operation=op, output_path=job["output_path"], job=job, batch=batch, **extra)

        if op == "restore_original":
            orig = str(job.get("original_output_path") or "").strip()
            if not orig or not Path(orig).is_file():
                raise HTTPException(status_code=400, detail="没有可恢复的原始成片记录")
            job["output_path"] = orig
            job["burned_subtitle_mode"] = None
            job.update(job.get("original_caption_paths") or {})
            job["detail"] = "已恢复原始生成成片"
            history = list(job.get("post_history") or [])
            history.append("恢复原片")
            job["post_history"] = history[-10:]
            return await result()

        src_video = str(job.get("output_path") or "").strip()
        # A normal task can still have a playable scored version after its
        # original filename disappeared. Only an explicit final save may
        # replace that missing version. Keep the old path for save_edit's CAS.
        if (op == "import_editroom" and req.save_final and not local_only and rec["workflow"] == "shihuaji"
                and src_video and not Path(src_video).exists()):
            scored = Path(job.get("scored_video_path") or "")
            if scored.is_absolute() and not scored.is_symlink() and scored.is_file() and scored.stat().st_size:
                src_video = str(scored)
                if not Path(job.get("original_output_path") or "").is_file():
                    job["original_output_path"] = src_video
        if not src_video or not Path(src_video).is_file():
            raise HTTPException(status_code=400, detail="该条目尚未生成成片视频，请先生成视频后再做后期编辑")
        if op == "voice_separator_status":
            from server.task_stems import separator_status
            return separator_status()
        if op == "install_voice_separator":
            from server.task_stems import install_separator
            return await install_separator()
        if op == "separate_voice":
            from server.task_stems import separate_task_voice
            return await separate_task_voice(Path(src_video), _outputs_dir())
        stamp = datetime.now().strftime("%H%M%S") + "_" + uuid.uuid4().hex[:8]
        src_path = Path(src_video)
        out_dir = scratch or _outputs_dir()
        base_stem = re.sub(
            r"_(?:trim|cut|merge|mute|sub|bisub|blursub|cleansub|seedaudio|doubao|audio|voice|shot|reframe|layers)"
            r"_\d{6}(?:_[0-9a-f]{8})?$",
            "", src_path.stem,
        )
        if op == "extract_audio":
            wav = out_dir / f"{base_stem}_原声_{stamp}.wav"
            await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS, run_id=run_id, node_name=f"post.extract.{job_id}",
                    payload={"operation": op, "file_path": src_video, "output_path": str(wav)},
                    input_files=[src_video], idempotent=False,
                ), budget_state={},
            )
            if not wav.is_file() or not wav.stat().st_size:
                raise HTTPException(502, "没有导出有效的音轨")
            return await result(save=False, audio_path=str(wav))
        if not job.get("original_output_path"):
            job["original_output_path"] = src_video

        remember_captions(job)
        if op in {"save_movie", "import_editroom"}:
            return await result()

        # A trim may invalidate the old ASS file, but it cannot unburn text.
        job["burned_subtitle_mode"] = burned_mode(job)

        soft_only = (
            op == "remove_subtitles_ffmpeg" and req.subtitle_removal is not None and req.subtitle_removal.mode == "soft"
        )

        def render_path(tag: str) -> Path:
            if scratch or (op == "compose_materials" and req.preview_only):
                folder = scratch or out_dir / ".material_previews"
                folder.mkdir(parents=True, exist_ok=True)
                return folder / f"{base_stem[:48]}_{tag}_{stamp}.mp4"
            mode = "无字幕" if op.startswith("remove_subtitles_") and not soft_only else burned_mode(job)
            title = delivery_base(job, Path(job["original_output_path"]))
            stem = version_stem(out_dir / "剪辑版本", title, f"{tag}_{mode}")
            folder = out_dir / "剪辑版本" / stem
            folder.mkdir(parents=True)
            return folder / f"{stem}.mp4"

        def collect_companions(video: Path) -> None:
            # A pending final render is packaged by save_movie. Intermediate
            # versions also get their own copies, never references to older cuts.
            if scratch or not video.is_file():
                return
            from workflows.social_post import write_post

            previous = selected_job(rec, job_id)
            for lang in ("zh", "en"):
                key = f"subtitle_{lang}_path"
                if not job.get(key) or job[key] != previous.get(key) or video == src_path:
                    continue
                text = read_subtitle_sidecar(previous, state, lang)
                job[key] = None
                if text:
                    sidecar = video.with_name(f"{video.stem}_{lang}.srt")
                    with sidecar.open("x", encoding="utf-8") as stream:
                        stream.write(text)
                    job[key] = str(sidecar)
            try:
                zh = read_subtitle_sidecar(job, state, "zh")
                if zh or burned_mode(job) != "导入版":
                    write_post(video, job, zh)
            except FileExistsError:
                pass  # Preserve any edits to an existing publishing draft.
            except (OSError, ValueError):
                job["detail"] += " · 发布文案未写入"

        if op == "compose_materials":
            destination = render_path("layers")
            shifts = await compose(rt.executor, run_id, src_path, destination, req.materials, req.mute_original)
            if req.preview_only:
                return {"ok": True, "preview_path": str(destination), "insertions": shifts}
            # compose processes inserts right-to-left. A still moves only the picture
            # unless the editor explicitly opened a gap on the audio track too.
            inserted = [c for c in req.materials if c.material_mode in {"insert", "insert_picture"}]
            ordered = reversed(sorted(inserted, key=lambda clip: clip.start_sec))
            pairs = list(zip(ordered, shifts, strict=True))
            picture_shifts = [shift for clip, shift in pairs if clip.material_kind != "audio"]
            audio_shifts = [shift for clip, shift in pairs if clip.material_mode == "insert"]
            if audio_shifts:
                shift_captions(job, state, destination, audio_shifts)
            job["output_path"] = str(destination)
            job["detail"] = f"已合成 {len(req.materials)} 段素材" if req.materials else "视频已静音"
            if req.mute_original and req.materials:
                job["detail"] += "，主视频已静音"
            job["post_history"] = [*(job.get("post_history") or []), job["detail"]][-10:]
            collect_companions(destination)
            return await result(insertions=shifts, picture_insertions=picture_shifts, audio_insertions=audio_shifts)
        if op in {"replace_audio", "replace_voice_range", "replace_video_range"}:
            shot = op == "replace_video_range"
            material = req.replacement_path if shot else req.audio_path
            if not material or not Path(material).is_file():
                raise HTTPException(400, "请选择本地替换视频" if shot else "请选择本地音频")
            tag, label = {
                "replace_audio": ("audio", "替换整条音轨"),
                "replace_voice_range": ("voice", "选区语音覆盖"),
                "replace_video_range": ("shot", "替换选区画面，保留原声"),
            }[op]
            out_mp4 = render_path(tag)
            payload = {"operation": op, "file_path": src_video, "output_path": str(out_mp4)}
            edit_inputs = [src_video, material]
            if op != "replace_audio":
                if req.end_sec is None or not 0 <= req.start_sec < req.end_sec:
                    raise HTTPException(400, "请先设置有效的入点和出点")
                payload.update(start_sec=req.start_sec, end_sec=req.end_sec)
            if shot:
                payload["replacement_path"] = material
            elif op == "replace_voice_range":
                if req.voice_out_sec is not None and req.voice_in_sec >= req.voice_out_sec:
                    raise HTTPException(400, "录音出点应晚于入点")
                if req.start_sec + req.voice_offset_sec >= req.end_sec:
                    raise HTTPException(400, "录音插入时间须在视频选区内")
                if req.background_path is not None:
                    if not Path(req.background_path).is_file():
                        raise HTTPException(400, "请选择有效的背景音文件")
                    edit_inputs.append(req.background_path)
                    payload.update(background_path=req.background_path, background_in_sec=req.background_in_sec)
                    label = "选区语音覆盖，保留背景音"
                elif req.background_in_sec:
                    raise HTTPException(400, "请先选择背景音文件")
                payload.update(
                    operation="patch_video_audio_segment", patch_audio_path=material, replace_mode="patch_range",
                    voice_in_sec=req.voice_in_sec, voice_out_sec=req.voice_out_sec,
                    voice_offset_sec=req.voice_offset_sec, voice_speed=req.voice_speed, voice_gain_db=req.voice_gain_db,
                )
            else:
                payload["audio_path"] = material
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS, run_id=run_id, node_name=f"post.{tag}.{job_id}",
                    payload=payload, input_files=edit_inputs, idempotent=False, timeout_sec=600,
                ), budget_state={},
            )
        elif op == "reframe":
            if req.start_sec < 0 or (req.end_sec is not None and req.start_sec >= req.end_sec):
                raise HTTPException(400, "画面选区的出点应晚于入点")
            limit = (1 + req.frame_scale) / 2 - min(0.1, req.frame_scale / 2)
            if max(abs(req.frame_x), abs(req.frame_y)) > limit:
                raise HTTPException(400, "画面偏移超出可视范围")
            out_mp4 = render_path("reframe")
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS, run_id=run_id, node_name=f"post.reframe.{job_id}",
                    payload={
                        "operation": op, "file_path": src_video, "output_path": str(out_mp4),
                        "frame_scale": req.frame_scale, "frame_x": req.frame_x, "frame_y": req.frame_y,
                        "start_sec": req.start_sec, "end_sec": req.end_sec,
                    },
                    input_files=[src_video], idempotent=False, timeout_sec=600,
                ), budget_state={},
            )
            scope = "选区" if req.start_sec or req.end_sec is not None else "整片"
            label = f"{scope}画面调整（缩放 {req.frame_scale:.0%}）"
        elif op == "mute":
            out_mp4 = render_path("mute")
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"post.mute.{job_id}",
                    payload={
                        "operation": "mute_video",
                        "file_path": src_video,
                        "output_path": str(out_mp4),
                        "keep_silent_track": req.keep_silent_track,
                    },
                    input_files=[src_video],
                    idempotent=False,
                ),
                budget_state={},
            )
            label = "FFmpeg 屏蔽原声（静音）"
        elif op == "trim_crop":
            out_mp4 = render_path("trim")
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"post.trim.{job_id}",
                    payload={
                        "operation": "trim_and_crop",
                        "file_path": src_video,
                        "output_path": str(out_mp4),
                        "start_sec": req.start_sec,
                        "end_sec": req.end_sec,
                        "crop_top_ratio": req.crop_top_ratio,
                        "crop_bottom_ratio": req.crop_bottom_ratio,
                    },
                    input_files=[src_video],
                    idempotent=False,
                ),
                budget_state={},
            )
            dur_after = float((res.data.get("probe") or {}).get("duration_sec") or 0.0)
            label = f"FFmpeg 剪裁完成（{dur_after:.1f}s）"
        elif op == "cut_ranges":
            out_mp4 = render_path("cut")
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"post.cut.{job_id}",
                    payload={
                        "operation": "cut_out_ranges",
                        "file_path": src_video,
                        "output_path": str(out_mp4),
                        "cut_ranges": req.cut_ranges,
                        "cut_ranges_text": req.cut_ranges_text or "",
                    },
                    input_files=[src_video],
                    idempotent=False,
                ),
                budget_state={},
            )
            dur_after = float((res.data.get("probe") or {}).get("duration_sec") or 0.0)
            removed = float(res.data.get("removed_sec") or 0.0)
            label = f"FFmpeg 剪除穿帮段（删 {removed:.1f}s，剩 {dur_after:.1f}s）"
        elif op == "merge_videos":
            clips = [str(p).strip() for p in (req.clip_paths or []) if str(p).strip()]
            if len(clips) < 2:
                raise HTTPException(status_code=400, detail="请至少选择 2 段视频进行合并")
            missing = [p for p in clips if not Path(p).is_file()]
            if missing:
                raise HTTPException(status_code=400, detail=f"待合并视频不存在：{missing[0]}")
            out_mp4 = render_path("merge")
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"post.merge.{job_id}",
                    payload={
                        "operation": "merge_videos",
                        "file_path": clips[0],
                        "video_paths": clips,
                        "output_path": str(out_mp4),
                    },
                    input_files=clips,
                    idempotent=False,
                ),
                budget_state={},
            )
            dur_after = float((res.data.get("probe") or {}).get("duration_sec") or 0.0)
            label = f"FFmpeg 合并 {len(clips)} 段视频（{dur_after:.1f}s）"
        elif op in {"add_subtitles", "export_subtitles_srt", "translate_subtitles"}:
            from transports.media_pool import MediaProcessPool

            sub_txt = (req.subtitle_text if req.subtitle_text is not None else (job.get("copywriting") or "")).strip()
            zh_script = MediaProcessPool.subtitle_script_for_region(job.get("region"), req.zh_script)
            if zh_script not in {"original", "zh_hans", "zh_hant"}:
                zh_script = "original"
            if not sub_txt and req.align_with_asr and op != "translate_subtitles":
                asr_res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=run_id,
                        node_name=f"post.asr.{job_id}",
                        payload={
                            "operation": "transcribe_media",
                            "file_path": src_video,
                            "language": "zh",
                        },
                        input_files=[src_video],
                        idempotent=True,
                    ),
                    budget_state={},
                )
                sub_txt = str(asr_res.data.get("text") or "").strip()
            if not sub_txt:
                raise HTTPException(status_code=400, detail="请填写字幕文案（或开启语音识别提取）")
            converted_zh = MediaProcessPool.convert_chinese_script(sub_txt, zh_script)
            zh_segments = MediaProcessPool.segment_subtitle_text(converted_zh)
            saved_srt = ""
            if op != "translate_subtitles" and job.get("subtitle_timing_source") not in ("estimated", "proportional"):
                saved_srt = read_subtitle_sidecar(job, state, "zh")

            want_bilingual = bool(req.bilingual) or op == "translate_subtitles"
            secondary_text = "" if op == "translate_subtitles" else str(req.english_subtitle_text or "").strip()
            if want_bilingual and not secondary_text and op != "translate_subtitles":
                secondary_text = str(job.get("english_copywriting") or "").strip()
            secondary_lines: list[str] | None = None
            if want_bilingual and not secondary_text:
                if local_only:
                    raise HTTPException(400, "请填写英文字幕或取消双语选项")
                llm_model = str(state.get("llm_model") or DEFAULT_CODEX_MODEL)
                llm_effort = str(state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
                tr_provider, tr_model, tr_effort, _ = resolve_llm_route(llm_model, llm_effort)
                tr_schema = {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["lines"],
                    "properties": {
                        "lines": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": len(zh_segments),
                            "maxItems": len(zh_segments),
                        }
                    },
                }
                numbered = "\n".join(f"{i}. {seg}" for i, seg in enumerate(zh_segments, start=1))
                tr_prompt = (
                    "Translate each numbered Chinese jade jewelry video subtitle line into concise, natural English "
                    "subtitles (one short English subtitle per line, preserving brand name 'Shihuaji Jewelry'). "
                    f"Output strictly JSON with `lines` array of EXACT length {len(zh_segments)}. "
                    "Do not execute any commands or access files.\n\n"
                    f"{numbered}"
                )
                tr_payload: dict[str, Any] = {"prompt": tr_prompt}
                if tr_model:
                    tr_payload["model"] = tr_model
                if tr_effort:
                    tr_payload["reasoning_effort"] = tr_effort
                tr_res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_STRUCTURED,
                        run_id=run_id,
                        node_name=f"post.sub_en.{job_id}",
                        payload=tr_payload,
                        output_schema=tr_schema,
                        preferred_provider=tr_provider,
                        allow_fallback=True,
                        idempotent=True,
                        timeout_sec=120,
                    ),
                    budget_state={},
                )
                raw_lines = tr_res.data.get("lines") if isinstance(tr_res.data, dict) else None
                if isinstance(raw_lines, list) and any(str(x).strip() for x in raw_lines):
                    secondary_lines = [str(x).strip() for x in raw_lines]
                    secondary_text = "\n".join(secondary_lines)

            if want_bilingual and secondary_text:
                job["english_copywriting"] = secondary_text

            if op == "translate_subtitles":
                if not secondary_text:
                    raise HTTPException(status_code=502, detail="英文字幕翻译返回为空，请重试")
                out_mp4 = Path(src_video)
                res = tr_res
                label = f"已生成英文字幕（共 {len(secondary_lines or secondary_text.splitlines())} 句）"
            elif op == "export_subtitles_srt":
                out_mp4 = Path(src_video)
                backups = _outputs_dir().parent / "字幕备份"
                with staged_subtitle_export(src_path, req.bilingual, backups) as destinations:
                    res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.MEDIA_PROCESS,
                            run_id=run_id,
                            node_name=f"post.srt.{job_id}",
                            payload={
                                "operation": "export_bilingual_srt",
                                "file_path": src_video,
                                **destinations,
                                "saved_srt": saved_srt,
                                "text": converted_zh,
                                "zh_script": zh_script,
                                "secondary_text": secondary_text if req.bilingual else "",
                                "secondary_lines": secondary_lines if req.bilingual else None,
                                "align_with_asr": req.align_with_asr,
                            },
                            input_files=[src_video],
                            idempotent=False,
                        ),
                        budget_state={},
                    )
                res.data.update(destinations)
                job["subtitle_revision"] = stamp
                job["video_review"] = None
                if res.data.get("zh_srt_path"):
                    job["subtitle_zh_path"] = str(res.data["zh_srt_path"])
                    job["subtitle_timing_source"] = res.data.get("timing_source")
                job["subtitle_en_path"] = str(res.data["en_srt_path"]) if res.data.get("en_srt_path") else None
                script_tag = {"zh_hans": "简体", "zh_hant": "繁体"}.get(zh_script, "原样")
                asr_tag = " · 听音对齐" if res.data.get("timing_source") in {"asr_aligned", "asr_direct"} else ""
                label = (
                    f"导出中英独立 SRT（{script_tag}+EN{asr_tag}）"
                    if req.bilingual
                    else f"导出中文 SRT（{script_tag}{asr_tag}）"
                )
            else:
                bilingual = req.bilingual and bool(secondary_text.strip() or any(secondary_lines or []))
                languages = {"zh", "en"} if bilingual else {"zh"}
                job["burned_subtitle_mode"] = with_rendered_tracks(burned_mode(job), languages)
                out_mp4 = render_path("字幕")
                res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=run_id,
                        node_name=f"post.sub.{job_id}",
                        payload={
                            "operation": "burn_styled_subtitles",
                            "file_path": src_video,
                            "saved_srt": saved_srt,
                            "output_path": str(out_mp4),
                            "text": converted_zh,
                            "zh_script": zh_script,
                            "secondary_text": secondary_text if req.bilingual else "",
                            "secondary_lines": secondary_lines if req.bilingual else None,
                            "font_family": req.font_family,
                            "subtitle_color": req.subtitle_color,
                            "outline_color": req.outline_color,
                            "outline_width": req.outline_width,
                            "background_color": req.background_color,
                            "background_opacity": req.background_opacity,
                            "font_size": req.font_size,
                            "en_font_size": req.en_font_size,
                            "mask_bottom_ratio": req.mask_bottom_ratio,
                            "align_with_asr": req.align_with_asr,
                            "upscale_1080p": req.upscale_1080p,
                            "target_fps": req.target_fps,
                            "preset_style": req.preset_style,
                            "zh_y_pos": req.zh_y_pos,
                            "en_y_pos": req.en_y_pos,
                            "export_srt_files": req.export_srt_files,
                        },
                        input_files=[src_video],
                        idempotent=False,
                    ),
                    budget_state={},
                )
                if res.data.get("zh_srt_path"):
                    job["subtitle_zh_path"] = str(res.data["zh_srt_path"])
                    job["subtitle_timing_source"] = res.data.get("timing_source")
                job["subtitle_en_path"] = str(res.data["en_srt_path"]) if res.data.get("en_srt_path") else None
                script_tag = {"zh_hans": "简体", "zh_hant": "繁体"}.get(zh_script, "原样")
                asr_tag = " · 听音对齐" if res.data.get("timing_source") in {"asr_aligned", "asr_direct"} else ""
                label = (
                    f"FFmpeg 压制中英双字幕（{script_tag}+EN{asr_tag}）"
                    if req.bilingual
                    else f"FFmpeg 压制字幕（{script_tag}{asr_tag}）"
                )
        elif op == "remove_subtitles_ffmpeg":
            if req.preview_only:
                raise HTTPException(400, "请使用去字幕预览接口查看单帧")
            # Older desktop builds send only a bottom percentage. New ones
            # always specify a mode, the selected rectangle and a source version.
            if req.subtitle_removal is not None and not req.expected_output_path:
                raise HTTPException(400, "请确认当前任务视频版本")
            ratio = min(0.35, max(0.06, req.bottom_ratio))
            options = req.subtitle_removal or RemovalOptions(
                mode="blur", rect=(0, 1 - ratio, 1, ratio), blur_strength=min(25, max(3, req.blur_strength)),
            )
            label = "FFmpeg " + REMOVAL_LABELS[options.mode]
            out_mp4 = render_path(REMOVAL_LABELS[options.mode])
            try:
                res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=run_id,
                        node_name=f"post.remove_subtitles.{job_id}",
                        payload={
                            "operation": "remove_subtitles_ffmpeg",
                            "file_path": src_video,
                            "output_path": str(out_mp4),
                            **options.model_dump(mode="json"),
                        },
                        input_files=[src_video],
                        preferred_provider="local.ffmpeg_pool",
                        allow_fallback=False,
                        timeout_sec=840,
                        idempotent=False,
                    ),
                    budget_state={},
                )
                if not out_mp4.is_file() or not out_mp4.stat().st_size:
                    raise HTTPException(502, "FFmpeg 未输出有效视频，已保留当前版本")
            finally:
                # The renderer publishes atomically. Only remove an unused, empty version directory.
                if not out_mp4.exists():
                    try:
                        out_mp4.parent.rmdir()
                    except OSError:
                        pass
        elif op == "remove_subtitles_libtv":
            post_work_dir = out_dir.parent / "post_work" / run_id
            post_work_dir.mkdir(parents=True, exist_ok=True)
            out_mp4 = render_path("cleansub")
            res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.VIDEO_GENERATE,
                    run_id=run_id,
                    node_name=f"post.cleansub.{job_id}",
                    payload={
                        "action": "remove_subtitles",
                        "video_path": src_video,
                        "project_id": str(state.get("libtv_project_id") or ""),
                        "node_name": f"CleanSub-{job_id[:8]}-{stamp}",
                        "resolution": req.resolution,
                        "enable_sound": req.enable_sound,
                        "model_id": req.model_id,
                        "prompt": req.prompt,
                        "output_path": str(out_mp4),
                        "work_dir": str(post_work_dir),
                    },
                    input_files=[src_video],
                    preferred_provider=req.video_provider,
                    allow_fallback=False,
                    idempotent=False,
                    timeout_sec=720,
                ),
                budget_state=rec["budget"],
            )
            if res.data.get("project_id"):
                state["libtv_project_id"] = str(res.data["project_id"])
            label = "LibTV AI 智能去字幕"
        else:
            raise HTTPException(status_code=400, detail=f"不支持的后期操作：{op}")

        new_path = str(res.data.get("output_path") or out_mp4)
        spans = res.data.get("keep_ranges") or []
        if op == "trim_crop" and res.data.get("end_sec") is not None:
            spans = [[res.data["start_sec"], res.data["end_sec"]]]
        if op in {"trim_crop", "cut_ranges", "merge_videos"}:
            retime_captions(job, state, new_path, spans)
        if op in {"remove_subtitles_ffmpeg", "remove_subtitles_libtv"} and not soft_only:
            job["burned_subtitle_mode"] = "无字幕"
        job["output_path"] = new_path
        job["detail"] = f"后期完成：{label}"
        history = list(job.get("post_history") or [])
        history.append(label)
        job["post_history"] = history[-10:]
        if op != "translate_subtitles":
            collect_companions(Path(new_path))
        return await result(keep_ranges=spans)

    @router.post("/batches/{run_id}/jobs/{job_id}/transcribe")
    async def studio_transcribe_job_audio(
        run_id: str, job_id: str, request: Request
    ) -> dict[str, Any]:
        """On-demand local mlx-whisper ASR for videos without copywriting."""
        from transports.media_pool import MediaProcessPool

        rt = _rt(request)
        rec = await edit_record(rt.store, runway, run_id)
        job = selected_job(rec, job_id)
        src_video = str(job.get("output_path") or "").strip()
        if not src_video or not Path(src_video).is_file():
            raise HTTPException(status_code=400, detail="该条目尚未生成本地视频文件")

        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            body = {}
        zh_script = MediaProcessPool.subtitle_script_for_region(job.get("region"), body.get("zh_script"))
        language = str(body.get("language") or "zh").strip() or "zh"
        hint = str(body.get("initial_prompt") or job.get("copywriting") or "").strip()

        res = await rt.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=run_id,
                node_name=f"post.transcribe.{job_id}",
                payload={
                    "operation": "transcribe_media",
                    "file_path": src_video,
                    "language": language,
                    "initial_prompt": hint[:220] if hint else None,
                },
                input_files=[src_video],
                idempotent=True,
                timeout_sec=240,
            ),
            budget_state={},
        )
        raw_text = str(res.data.get("text") or "").strip()
        converted = MediaProcessPool.convert_chinese_script(raw_text, zh_script)
        segments = [
            {
                "start": float(s.get("start") or 0.0),
                "end": float(s.get("end") or 0.0),
                "text": MediaProcessPool.convert_chinese_script(str(s.get("text") or "").strip(), zh_script),
            }
            for s in (res.data.get("segments") or [])
        ]
        return {
            "ok": True,
            "engine": res.data.get("engine", "mlx-whisper"),
            "model": res.data.get("model", ""),
            "language": res.data.get("language", language),
            "text": converted,
            "segments": segments,
        }

    def _raise_clean_plugin_http_error(exc: Exception) -> None:
        """Unwrap GuardedExecutor RuntimeError into a clean, concise HTTPException detail
        so the macOS UI displays the actual actionable cause instead of 'Internal Server Error'."""
        if isinstance(exc, HTTPException):
            raise exc
        raw = str(exc).strip() or type(exc).__name__
        # Strip outer GuardedExecutor wrapper, e.g.:
        # "能力 audio.generate 全部候选插件失败: doubao.tts_2_0: NonRetryableTransportError(API 密钥无效...)"
        m = re.search(r"(?:NonRetryableTransportError|RetryableTransportError|TransportError)\((.*)\)$", raw, re.DOTALL)
        detail = m.group(1).strip() if m else re.sub(r"^能力\s+\S+\s+全部候选插件失败:\s*", "", raw)
        status = 401 if ("HTTP 401" in detail or "API 密钥无效" in detail or "鉴权失败" in detail) else (
            400 if ("尚未配置" in detail or "参数错误" in detail or "未授权" in detail) else 502
        )
        raise HTTPException(status_code=status, detail=detail) from exc

    @router.get("/doubao-tts/config")
    async def studio_get_doubao_tts_config() -> dict[str, Any]:
        from plugins.custom.doubao_tts import DOUBAO_TTS_2_SPEAKERS, load_doubao_tts_config

        cfg = load_doubao_tts_config()
        return {
            "ok": True,
            "configured": cfg["configured"],
            "has_api_key": bool(cfg["api_key"]),
            "has_app_creds": bool(cfg["app_id"] and cfg["access_key"]),
            "default_speaker": cfg["default_speaker"],
            "resource_id": cfg["resource_id"],
            "custom_voices": cfg.get("custom_voices") or [],
            "speakers": DOUBAO_TTS_2_SPEAKERS,
        }

    @router.post("/doubao-tts/config")
    async def studio_save_doubao_tts_config(req: DoubaoTTSConfigReq, request: Request) -> dict[str, Any]:
        from plugins.custom.doubao_tts import DOUBAO_TTS_2_SPEAKERS, save_doubao_tts_config

        cfg = save_doubao_tts_config(
            api_key=req.api_key,
            app_id=req.app_id,
            access_key=req.access_key,
            default_speaker=req.default_speaker,
            resource_id=req.resource_id,
        )
        rt = getattr(request.app.state, "runtime", None)
        router_obj = getattr(rt, "router", None) if rt is not None else None
        if router_obj is not None and hasattr(router_obj, "get_breaker"):
            router_obj.get_breaker("doubao.tts_2_0").record_success()
        return {
            "ok": True,
            "configured": cfg["configured"],
            "has_api_key": bool(cfg["api_key"]),
            "has_app_creds": bool(cfg["app_id"] and cfg["access_key"]),
            "default_speaker": cfg["default_speaker"],
            "resource_id": cfg["resource_id"],
            "custom_voices": cfg.get("custom_voices") or [],
            "speakers": DOUBAO_TTS_2_SPEAKERS,
        }

    @router.get("/seed-voice/bootstrap")
    async def studio_seed_voice_bootstrap() -> dict[str, Any]:
        from plugins.custom.doubao_tts import (
            DOUBAO_TTS_2_SPEAKERS,
            load_doubao_tts_config,
            load_tts_history,
        )

        cfg = load_doubao_tts_config()
        return {
            "ok": True,
            "configured": cfg["configured"],
            "has_api_key": bool(cfg["api_key"]),
            "has_app_creds": bool(cfg["app_id"] and cfg["access_key"]),
            "default_speaker": cfg["default_speaker"],
            "resource_id": cfg["resource_id"],
            "custom_voices": cfg.get("custom_voices") or [],
            "preset_speakers": DOUBAO_TTS_2_SPEAKERS,
            "history": load_tts_history(),
        }

    @router.post("/seed-voice/voices")
    async def studio_seed_voice_upsert_voice(req: SeedVoiceCustomVoiceReq) -> dict[str, Any]:
        from plugins.custom.doubao_tts import DOUBAO_TTS_2_SPEAKERS, upsert_custom_voice

        if not req.voice_id.strip():
            raise HTTPException(status_code=400, detail="请填写音色 ID（如 S_xxxx 或官方 2.0 音色名）")
        cfg = upsert_custom_voice(
            voice_id=req.voice_id,
            label=req.label or req.voice_id,
            note=req.note,
            resource_id=req.resource_id,
        )
        return {
            "ok": True,
            "custom_voices": cfg.get("custom_voices") or [],
            "preset_speakers": DOUBAO_TTS_2_SPEAKERS,
        }

    @router.delete("/seed-voice/voices/{voice_id}")
    async def studio_seed_voice_delete_voice(voice_id: str) -> dict[str, Any]:
        from plugins.custom.doubao_tts import delete_custom_voice

        cfg = delete_custom_voice(voice_id)
        return {"ok": True, "custom_voices": cfg.get("custom_voices") or []}

    @router.delete("/seed-voice/history/{entry_id}")
    async def studio_seed_voice_delete_history(entry_id: str) -> dict[str, Any]:
        from plugins.custom.doubao_tts import delete_tts_history

        items = delete_tts_history(entry_id)
        return {"ok": True, "history": items}

    @router.post("/seed-voice/synthesize")
    async def studio_seed_voice_synthesize(req: SeedVoiceSynthesizeReq, request: Request) -> dict[str, Any]:
        """Standalone Seed Voice Studio plugin: generate voiceover / narration / two-person dialogue
        by speaker without requiring an active video batch."""
        from plugins.custom.doubao_tts import (
            DOUBAO_TTS_2_SPEAKERS,
            append_tts_history,
            load_doubao_tts_config,
        )

        rt = _rt(request)
        engine = (req.engine or "doubao_tts_2_0").strip().lower()
        mode = (req.mode or "single").strip().lower()
        out_dir = _project_root() / "workspace" / "fvideo_app" / "doubao_tts"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        ext = "wav" if req.format == "wav" else "mp3"
        entry_id = f"sv_{stamp}_{uuid.uuid4().hex[:6]}"

        cfg = load_doubao_tts_config()
        all_labels: dict[str, str] = {s["id"]: s["label"] for s in DOUBAO_TTS_2_SPEAKERS}
        for cv in cfg.get("custom_voices") or []:
            all_labels[cv["id"]] = cv["label"]

        try:
            if mode == "dialogue":
                turns = [t for t in req.dialogue_turns if t.text.strip()]
                if len(turns) < 1:
                    raise HTTPException(status_code=400, detail="双人对话模式请至少填写 1 句对白")
                turn_paths: list[str] = []
                turn_summaries: list[str] = []
                used_labels: list[str] = []
                for idx, turn in enumerate(turns, start=1):
                    sp = turn.speaker.strip() or req.speaker
                    sp_label = turn.speaker_label.strip() or all_labels.get(sp, sp)
                    if sp_label not in used_labels:
                        used_labels.append(sp_label)
                    t_out = out_dir / f"{entry_id}_t{idx:02d}.{ext}"
                    t_res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.AUDIO_GENERATE,
                            run_id="seed_voice_plugin",
                            node_name=f"seed_voice.dlg.{entry_id}.{idx}",
                            payload={
                                "text": turn.text.strip(),
                                "speaker": sp,
                                "context_text": turn.context_text.strip() or req.context_text.strip(),
                                "pitch": req.pitch,
                                "speech_rate": req.speech_rate,
                                "loudness_rate": req.loudness_rate,
                                "format": req.format,
                                "resource_id": req.resource_id,
                                "output_path": str(t_out),
                            },
                            preferred_provider="doubao.tts_2_0",
                            allow_fallback=False,
                            idempotent=False,
                            timeout_sec=120,
                        ),
                        budget_state={},
                    )
                    turn_paths.append(str(t_res.data.get("audio_path") or t_out))
                    turn_summaries.append(f"{sp_label}：{turn.text.strip()}")

                final_out = out_dir / f"dialogue_{stamp}_{entry_id[-6:]}.{ext}"
                concat_res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id="seed_voice_plugin",
                        node_name=f"seed_voice.concat.{entry_id}",
                        payload={
                            "operation": "concat_audio_with_pause",
                            "file_path": turn_paths[0],
                            "audio_paths": turn_paths,
                            "output_path": str(final_out),
                            "pause_ms": req.pause_ms,
                        },
                        input_files=turn_paths,
                        idempotent=False,
                    ),
                    budget_state={},
                )
                audio_path = str(concat_res.data.get("output_path") or final_out)
                dur_sec = float((concat_res.data.get("probe") or {}).get("duration_sec") or 0.0)
                summary_text = "\n".join(turn_summaries)
                speaker_display = " × ".join(used_labels[:3])
                speaker_id_display = turns[0].speaker
            else:
                text = (req.text or "").strip()
                if not text:
                    raise HTTPException(status_code=400, detail="请输入需要合成的语音/对白/旁白文本")
                final_out = out_dir / f"voice_{stamp}_{entry_id[-6:]}.{ext}"
                if engine == "seed_audio_15":
                    ref_audio = ""
                    if req.use_ref_voice:
                        refs_file = _project_root() / "workspace" / "fvideo_app" / "locked_refs.json"
                        if refs_file.is_file():
                            try:
                                raw_locked = json.loads(refs_file.read_text(encoding="utf-8"))
                                if isinstance(raw_locked, list):
                                    for item in raw_locked:
                                        if isinstance(item, dict) and item.get("slot") == "reference_audio":
                                            ref_audio = str(item.get("path") or "").strip()
                                            break
                                elif isinstance(raw_locked, dict):
                                    ref_audio = str(raw_locked.get("reference_audio") or "").strip()
                            except Exception:
                                ref_audio = ""
                    sa_payload: dict[str, Any] = {
                        "mode": "dialogue",
                        "prompt": text,
                        "expression": req.expression or "自然",
                        "speed": req.speech_rate,
                        "pitch": req.pitch,
                        "vol": req.loudness_rate,
                        "output_dir": str(out_dir),
                    }
                    if ref_audio and Path(ref_audio).is_file():
                        sa_payload["ref_audio"] = ref_audio
                    sa_res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.AUDIO_GENERATE,
                            run_id="seed_voice_plugin",
                            node_name=f"seed_voice.sa15.{entry_id}",
                            payload=sa_payload,
                            input_files=[ref_audio] if (ref_audio and Path(ref_audio).is_file()) else [],
                            preferred_provider="jimeng.seed_audio_15",
                            allow_fallback=False,
                            idempotent=False,
                            timeout_sec=180,
                        ),
                        budget_state={},
                    )
                    audio_path = str(sa_res.data.get("audio_path") or sa_res.artifact_uri or "")
                    if not audio_path or not Path(audio_path).is_file():
                        raise HTTPException(status_code=500, detail="Seed Audio 1.5 未返回有效音频文件")
                    speaker_display = "花花干声（Seed Audio 1.5）" if ref_audio else "Seed Audio 1.5 默认"
                    speaker_id_display = "jimeng.seed_audio_15"
                else:
                    tts_res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.AUDIO_GENERATE,
                            run_id="seed_voice_plugin",
                            node_name=f"seed_voice.tts2.{entry_id}",
                            payload={
                                "text": text,
                                "speaker": req.speaker,
                                "context_text": req.context_text,
                                "pitch": req.pitch,
                                "speech_rate": req.speech_rate,
                                "loudness_rate": req.loudness_rate,
                                "format": req.format,
                                "resource_id": req.resource_id,
                                "output_path": str(final_out),
                            },
                            preferred_provider="doubao.tts_2_0",
                            allow_fallback=False,
                            idempotent=False,
                            timeout_sec=120,
                        ),
                        budget_state={},
                    )
                    audio_path = str(tts_res.data.get("audio_path") or final_out)
                    speaker_id_display = str(tts_res.data.get("speaker") or req.speaker)
                    speaker_display = req.speaker_label.strip() or all_labels.get(speaker_id_display, speaker_id_display)

                dur_sec = 0.0
                try:
                    probe_res = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.MEDIA_PROCESS,
                            run_id="seed_voice_plugin",
                            node_name=f"seed_voice.probe.{entry_id}",
                            payload={"operation": "probe", "file_path": audio_path},
                            input_files=[audio_path],
                            idempotent=False,
                        ),
                        budget_state={},
                    )
                    dur_sec = float((probe_res.data or {}).get("duration_sec") or 0.0)
                except Exception:
                    dur_sec = 0.0
                summary_text = text
        except Exception as exc:
            _raise_clean_plugin_http_error(exc)

        entry = {
            "id": entry_id,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "engine": engine,
            "mode": mode,
            "speaker_id": speaker_id_display,
            "speaker_label": speaker_display,
            "text": summary_text,
            "context_text": req.context_text,
            "pitch": req.pitch,
            "speech_rate": req.speech_rate,
            "loudness_rate": req.loudness_rate,
            "audio_path": audio_path,
            "duration_sec": round(dur_sec, 2),
            "char_count": len(summary_text.replace("\n", "")),
        }
        history = append_tts_history(entry)
        return {
            "ok": True,
            "entry": entry,
            "audio_path": audio_path,
            "history": history,
        }

    def _seed_scoring_history_path() -> Path:
        return _project_root() / "workspace" / "fvideo_app" / "seed_scoring" / "history.json"

    def _load_seed_scoring_history() -> list[dict[str, Any]]:
        hp = _seed_scoring_history_path()
        if not hp.is_file():
            return []
        try:
            raw = json.loads(hp.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict)]
        except Exception:
            pass
        return []

    def _save_seed_scoring_history(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        hp = _seed_scoring_history_path()
        hp.parent.mkdir(parents=True, exist_ok=True)
        trimmed = items[:100]
        hp.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
        return trimmed

    _SEED_SCORING_VISION_MODELS: list[dict[str, Any]] = [
        {
            "id": "agy:gemini-4-neon",
            "provider": "google",
            "provider_key": "agy.neon4",
            "name": "Google · Gemini 4 Neon（推荐）",
            "efforts": ["low", "medium", "high", "xhigh"],
            "default_effort": "high",
        },
        {
            "id": "agy:gemini-4-hydrogen",
            "provider": "google",
            "provider_key": "agy.hydrogen",
            "name": "Google · Gemini 4 Hydrogen",
            "efforts": ["low", "medium", "high", "xhigh"],
            "default_effort": "high",
        },
        {
            "id": "agy:gemini-4-carbon",
            "provider": "google",
            "provider_key": "agy.carbon",
            "name": "Google · Gemini 4 Carbon（轻量快速）",
            "efforts": ["low", "medium", "high"],
            "default_effort": "high",
        },
        {
            "id": "agy:gemini-pro-orchestrator-neon",
            "provider": "google",
            "provider_key": "agy.orchestrator",
            "name": "Google · Orchestrator Neon",
            "efforts": [],
            "default_effort": "high",
        },
        {
            "id": "kimi:kimi-k2.5",
            "provider": "kimi",
            "provider_key": "kimi.vision",
            "name": "Kimi · K2.5（多模态看片）",
            "efforts": ["low", "high"],
            "default_effort": "high",
        },
    ]

    @router.get("/seed-scoring/bootstrap")
    async def studio_seed_scoring_bootstrap() -> dict[str, Any]:
        from plugins.custom.kimi_vision import load_kimi_vision_config

        kimi_cfg = load_kimi_vision_config()
        return {
            "ok": True,
            "history": _load_seed_scoring_history(),
            "vision_models": _SEED_SCORING_VISION_MODELS,
            "kimi_configured": kimi_cfg["configured"],
            "kimi_base_url": kimi_cfg["base_url"],
        }

    @router.get("/seed-scoring/kimi-config")
    async def studio_get_kimi_vision_config() -> dict[str, Any]:
        from plugins.custom.kimi_vision import load_kimi_vision_config

        cfg = load_kimi_vision_config()
        return {
            "ok": True,
            "configured": cfg["configured"],
            "base_url": cfg["base_url"],
        }

    @router.post("/seed-scoring/kimi-config")
    async def studio_save_kimi_vision_config(req: SeedScoringKimiConfigReq, request: Request) -> dict[str, Any]:
        from plugins.custom.kimi_vision import save_kimi_vision_config

        cfg = save_kimi_vision_config(api_key=req.api_key, base_url=req.base_url)
        rt = getattr(request.app.state, "runtime", None)
        router_obj = getattr(rt, "router", None) if rt is not None else None
        if router_obj is not None and hasattr(router_obj, "get_breaker"):
            router_obj.get_breaker("kimi.vision").record_success()
        return {
            "ok": True,
            "configured": cfg["configured"],
            "base_url": cfg["base_url"],
        }

    @router.delete("/seed-scoring/history/{entry_id}")
    async def studio_seed_scoring_delete_history(entry_id: str) -> dict[str, Any]:
        items = [x for x in _load_seed_scoring_history() if str(x.get("id") or "") != entry_id]
        return {"ok": True, "history": _save_seed_scoring_history(items)}

    @router.post("/seed-scoring/analyze")
    async def studio_seed_scoring_analyze(req: SeedScoringAnalyzeReq, request: Request) -> dict[str, Any]:
        """Step 1 of Seed Audio 1.5 Scoring Tool:
        Feed video to the selected multimodal vision LLM (4 Google Gemini 4 models or Kimi K2.5)
        with explicit reasoning effort to break down shots, mood, foley cues,
        and assemble timestamped BGM + SFX prompts ready for Seed Audio 1.5."""
        rt = _rt(request)
        src = Path((req.video_path or "").strip())
        if not src.is_file():
            raise HTTPException(status_code=400, detail="请先选择一个有效的本地视频文件")

        raw_model = (req.vision_model or "").strip() or (req.vision_provider or "agy:gemini-4-neon").strip()
        raw_effort = (req.reasoning_effort or "high").strip().lower()
        if raw_model.startswith("kimi:") or raw_model == "kimi.vision":
            preferred_provider = "kimi.vision"
            runtime_model = raw_model.removeprefix("kimi:").strip()
            if not runtime_model or runtime_model == "kimi.vision":
                runtime_model = "kimi-k2.5"
            eff = "low" if raw_effort in {"low", "instant"} else "high"
            model_label = f"Kimi · {runtime_model} ({'瞬时' if eff == 'low' else '思考'})"
        else:
            preferred_provider, runtime_model_opt, resolved_eff, resolved_label = resolve_llm_route(
                raw_model, raw_effort
            )
            runtime_model = runtime_model_opt or "gemini-4-neon-high"
            eff = resolved_eff or raw_effort
            model_label = resolved_label

        try:
            probe_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id="seed_scoring_tool",
                    node_name="seed_scoring.probe",
                    payload={"operation": "probe", "file_path": str(src)},
                    input_files=[str(src)],
                    idempotent=False,
                ),
                budget_state={},
            )
        except Exception as exc:
            _raise_clean_plugin_http_error(exc)

        probe_data = probe_res.data or {}
        dur = float(probe_data.get("duration_sec") or 15.0)
        has_audio = bool(probe_data.get("has_audio", True))

        analyze_schema: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "required": ["overall_mood", "music_style", "timeline", "bgm_prompt", "sfx_prompt"],
            "properties": {
                "overall_mood": {"type": "string"},
                "music_style": {"type": "string"},
                "timeline": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["start_sec", "end_sec", "visual_action", "emotion", "sfx_cue", "bgm_cue"],
                        "properties": {
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "visual_action": {"type": "string"},
                            "emotion": {"type": "string"},
                            "sfx_cue": {"type": "string"},
                            "bgm_cue": {"type": "string"},
                        },
                    },
                },
                "bgm_prompt": {"type": "string"},
                "sfx_prompt": {"type": "string"},
            },
        }
        style_extra = f"\n用户补充风格偏好：{req.style_hint.strip()}" if req.style_hint.strip() else ""
        prompt = (
            f"请对以下本地视频文件做只读拉片分析（绝对禁止执行任何 shell 命令或修改文件）：{src.resolve()}\n"
            f"视频精确总时长为 {dur:.2f} 秒。请逐镜拆解镜头变化、画面物理动作与情绪起伏，"
            "为 Seed Audio 1.5 配乐与音效模型提炼带精确时间戳的中文提示词：\n"
            "1. `timeline`：按时间顺序拆分为 3~6 个关键时间段（覆盖 0.0 到视频结尾），每段给 `start_sec`、`end_sec`、"
            "`visual_action`（画面动作）、`emotion`（情绪）、`sfx_cue`（物理拟音卡点，无则填无）、`bgm_cue`（配乐推进/收敛指令）。\n"
            "2. `bgm_prompt`：整理成可直接喂给 Seed Audio 1.5 的带时间戳纯配乐提示词（格式如 `0.0s-3.5s ...；3.5s-9.0s ...`），"
            "严禁包含任何人声、哼唱或对白，写清乐器、节奏与情绪变化，人声讲解段提示配乐克制柔和、空镜/特写段微微推起。\n"
            "3. `sfx_prompt`：整理成可直接喂给 Seed Audio 1.5 的带时间戳纯拟音/音效提示词（精确到秒，仅真实物理环境与动作拟音，"
            "绝不含音乐和人声）。"
            f"{style_extra}\n"
            "请严格输出符合 JSON Schema 的 JSON。"
        )
        try:
            analyze_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.VISION_ANALYZE,
                    run_id="seed_scoring_tool",
                    node_name=f"seed_scoring.analyze.{src.stem[:24]}",
                    payload={
                        "prompt": prompt,
                        "video_path": str(src),
                        "model": runtime_model,
                        "reasoning_effort": eff,
                    },
                    input_files=[str(src)],
                    output_schema=analyze_schema,
                    preferred_provider=preferred_provider,
                    allow_fallback=False,
                    idempotent=True,
                    timeout_sec=300,
                ),
                budget_state={},
            )
        except Exception as exc:
            _raise_clean_plugin_http_error(exc)

        data = analyze_res.data or {}
        return {
            "ok": True,
            "provider": analyze_res.provider,
            "model": runtime_model,
            "reasoning_effort": eff,
            "model_label": model_label,
            "video_path": str(src),
            "duration_sec": round(dur, 2),
            "has_audio": has_audio,
            "overall_mood": str(data.get("overall_mood") or ""),
            "music_style": str(data.get("music_style") or ""),
            "timeline": data.get("timeline") or [],
            "bgm_prompt": str(data.get("bgm_prompt") or "").strip(),
            "sfx_prompt": str(data.get("sfx_prompt") or "").strip(),
        }

    @router.post("/seed-scoring/render")
    async def studio_seed_scoring_render(req: SeedScoringRenderReq, request: Request) -> dict[str, Any]:
        """Send a silent proxy and prompts to Seed Audio 1.5.

        Standard scoring retains the original voice. TVC scoring replaces the full audio
        track in a separate copy and leaves the original batch and video unchanged.
        """
        from workflows.audio_pipeline import run_commercial_seed_audio_pipeline, validate_runway_scoring

        rt = _rt(request)
        if req.run_id:
            target = await rt.store.get_run(req.run_id.strip())
            if target and target["state"].get("history_imported"):
                raise HTTPException(status_code=409, detail="请先复制历史任务到本机")
        src = Path((req.video_path or "").strip())
        if not src.is_file():
            raise HTTPException(status_code=400, detail="待配乐的视频文件不存在")

        mode = (req.mode or "dual_pass").strip().lower()
        if mode not in {"bgm_only", "dual_pass", "single_pass"}:
            raise HTTPException(status_code=400, detail=f"不支持的配乐模式：{mode}")

        bgm_p = req.bgm_prompt if req.runway_replace else (req.bgm_prompt or "").strip()
        sfx_p = (req.sfx_prompt or "").strip()
        if req.runway_replace:
            try:
                validate_runway_scoring(mode, req.audio_provider, bgm_p, sfx_p)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not bgm_p and not sfx_p:
            raise HTTPException(status_code=400, detail="请先点击「大模型拆解视频」生成时间戳提示词，或手动填写配乐/音效提示词")

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        entry_id = f"sc_{stamp}_{uuid.uuid4().hex[:6]}"
        work_dir = _project_root() / "workspace" / "fvideo_app" / "seed_scoring" / entry_id
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir = _outputs_dir()
        base_stem = re.sub(r"_(?:scored|seedaudio)_\d{6,8}$", "", src.stem)
        final_mp4 = out_dir / f"{base_stem}_scored_{stamp[-6:]}.mp4"
        if req.runway_replace:
            final_mp4 = out_dir / "jade_runway" / f"{base_stem}_{entry_id}.mp4"

        # Map analyzed timeline cues into structured foley_events & mood_curve for Seed Audio 1.5
        foley_events: list[dict[str, Any]] = []
        mood_curve: list[dict[str, Any]] = []
        timeline = [] if req.runway_replace else req.timeline
        for seg in timeline:
            if not isinstance(seg, dict):
                continue
            t0 = float(seg.get("start_sec") or 0.0)
            t1 = float(seg.get("end_sec") or t0)
            sfx_cue = str(seg.get("sfx_cue") or "").strip()
            if sfx_cue and sfx_cue not in {"无", "暂无", "none", "N/A"}:
                foley_events.append({"timestamp_sec": t0, "sound": sfx_cue, "description": sfx_cue})
            bgm_cue = str(seg.get("bgm_cue") or seg.get("emotion") or "").strip()
            if bgm_cue:
                mood_curve.append({"start_sec": t0, "end_sec": t1, "mood": bgm_cue})

        try:
            sop_res = await run_commercial_seed_audio_pipeline(
                executor=rt.executor,
                run_id="seed_scoring_tool",
                job_tag=entry_id,
                video_path=str(src),
                work_dir=work_dir,
                output_mp4=final_mp4,
                routing_mode=mode,
                audio_provider=req.audio_provider or "jimeng.seed_audio_15",
                bgm_style=bgm_p,
                sfx_hint=sfx_p,
                foley_events=foley_events or None,
                mood_curve=mood_curve or None,
                bgm_volume_db=req.bgm_volume_db,
                sfx_volume_db=req.sfx_volume_db,
                duck_ratio=req.duck_ratio,
                enable_ducking=req.enable_ducking and not req.runway_replace,
                runway_replace=req.runway_replace,
            )
        except Exception as exc:
            _raise_clean_plugin_http_error(exc)
        out_video = str(sop_res.get("output_path") or final_mp4)
        dur = float(sop_res.get("duration_sec") or 0.0)
        entry = {
            "id": entry_id,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source_video": str(src),
            "output_video": out_video,
            "mode": str(sop_res.get("effective_mode") or mode),
            "audio_provider": req.audio_provider or "jimeng.seed_audio_15",
            "duration_sec": round(dur, 2),
            "bgm_prompt": bgm_p,
            "sfx_prompt": sfx_p,
            "tracks": sop_res.get("tracks") or {},
            "warnings": sop_res.get("warnings") or [],
        }
        if req.runway_replace:
            entry["runway_replace"] = True
        items = _load_seed_scoring_history()
        items.insert(0, entry)
        history = _save_seed_scoring_history(items)

        # Link the scored video back onto the corresponding batch task so the main task list
        # clearly displays a "已配乐" badge and plays/reveals the scored output directly.
        updated_batch: dict[str, Any] | None = None
        try:
            src_resolved = str(src.resolve())
            mode_label_map = {
                "dual_pass": "双轨精修",
                "bgm_only": "纯配乐",
                "single_pass": "单次同出",
            }
            eff_mode = str(sop_res.get("effective_mode") or mode)
            mode_cn = mode_label_map.get(eff_mode, eff_mode)
            duck_cn = "含闪避" if req.enable_ducking else "无闪避"
            tag_label = f"Seed Audio 1.5 配乐（{mode_cn}·{duck_cn}）"

            candidate_runs: list[dict[str, Any]] = []
            if not req.runway_replace and (req.run_id or "").strip():
                rec_explicit = await rt.store.get_run(req.run_id.strip())
                if rec_explicit:
                    candidate_runs.append(rec_explicit)
            elif not req.runway_replace:
                for summary in await rt.store.list_runs(limit=40):
                    full_rec = await rt.store.get_run(str(summary["run_id"]))
                    if full_rec:
                        candidate_runs.append(full_rec)

            matched_run_id: str | None = None
            for rec_cand in candidate_runs:
                st = dict(rec_cand.get("state") or {})
                if st.get("history_imported"):
                    continue
                jobs_list = [dict(j) for j in (st.get("jobs") or []) if isinstance(j, dict)]
                if not jobs_list:
                    continue
                hit_idx: int | None = None
                req_jid = (req.job_id or "").strip()
                if req_jid:
                    hit_idx = next((i for i, j in enumerate(jobs_list) if str(j.get("id") or "") == req_jid), None)
                if hit_idx is None:
                    for i, j in enumerate(jobs_list):
                        cand_paths = [
                            str(j.get("output_path") or "").strip(),
                            str(j.get("original_output_path") or "").strip(),
                            str(j.get("scored_video_path") or "").strip(),
                        ]
                        for cp in cand_paths:
                            if not cp:
                                continue
                            if cp == str(src) or (Path(cp).exists() and str(Path(cp).resolve()) == src_resolved):
                                hit_idx = i
                                break
                        if hit_idx is not None:
                            break
                if hit_idx is not None:
                    target_job = jobs_list[hit_idx]
                    # Keep original `output_path` untouched so the main "播放" button always plays
                    # the original video, while `scored_video_path` powers the separate "播放配乐版" button.
                    target_job["scored_video_path"] = out_video
                    target_job["seed_scored"] = True
                    ph = list(target_job.get("post_history") or [])
                    ph.append(tag_label)
                    target_job["post_history"] = ph[-10:]
                    jobs_list[hit_idx] = target_job
                    st["jobs"] = jobs_list
                    matched_run_id = str(rec_cand["run_id"])
                    await rt.store.update_run(
                        matched_run_id,
                        status=RunStatus(rec_cand["status"]),
                        current_node=rec_cand.get("current_node"),
                        state=st,
                        budget=rec_cand.get("budget"),
                    )
                    refreshed = await rt.store.get_run(matched_run_id)
                    if refreshed:
                        updated_batch = _format_batch_record(refreshed)
                    break
        except Exception:
            updated_batch = None

        return {
            "ok": True,
            "entry": entry,
            "output_video": out_video,
            "tracks": sop_res.get("tracks") or {},
            "warnings": sop_res.get("warnings") or [],
            "history": history,
            "batch": updated_batch,
        }

    @router.post("/batches/{run_id}/jobs/{job_id}/doubao-tts")
    async def studio_doubao_tts_redub(
        run_id: str, job_id: str, req: DoubaoTTSRedubReq, request: Request
    ) -> dict[str, Any]:
        """Synthesize dialogue / narration lines via Volcengine Doubao TTS 2.0 (Seed-TTS 2.0)
        and optionally patch a time range, replace full audio, or mix over original video."""
        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        if rec["status"] in {RunStatus.RUNNING.value, RunStatus.QUEUED.value, RunStatus.POLLING.value}:
            raise HTTPException(status_code=409, detail="当前批次运行中，请先停止后再配音")

        state = dict(rec["state"])
        jobs = [dict(j) for j in (state.get("jobs") or [])]
        target_idx = next((i for i, j in enumerate(jobs) if str(j.get("id") or "") == job_id), None)
        if target_idx is None:
            raise HTTPException(status_code=404, detail="未找到指定任务条目")
        job = jobs[target_idx]

        text = (req.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="请输入要由豆包语音 2.0 录制的台词或旁白文本")
        if rec["workflow"] == "shihuaji" and get_region_profile(job["region"]).id == "jp":
            if issue := speech_language_issue(text, req.context_text):
                raise HTTPException(status_code=422, detail=issue)

        apply_mode = (req.apply_mode or "patch_range").strip().lower()
        if apply_mode not in {"preview_only", "patch_range", "replace_full", "mix_full"}:
            raise HTTPException(status_code=400, detail=f"不支持的合成应用模式：{apply_mode}")

        src_video = str(job.get("output_path") or "").strip()
        has_video = bool(src_video and Path(src_video).is_file())
        if apply_mode != "preview_only" and not has_video:
            raise HTTPException(status_code=400, detail="该条目尚未生成本地视频，无法替换音轨；请改用「仅试听/导出音频」")

        stamp = datetime.now().strftime("%H%M%S")
        post_work_dir = _project_root() / "workspace" / "fvideo_app" / "post_work" / run_id
        post_work_dir.mkdir(parents=True, exist_ok=True)
        out_dir = _outputs_dir()
        ext = "ogg" if req.format == "ogg_opus" else (req.format if req.format in {"mp3", "wav"} else "mp3")
        audio_out = post_work_dir / f"{job_id}_doubao2_{stamp}.{ext}"

        try:
            tts_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.AUDIO_GENERATE,
                    run_id=run_id,
                    node_name=f"post.doubao_tts2.{job_id}",
                    payload={
                        "text": text,
                        "speaker": req.speaker,
                        "context_text": req.context_text,
                        "pitch": req.pitch,
                        "speech_rate": req.speech_rate,
                        "loudness_rate": req.loudness_rate,
                        "format": req.format,
                        "resource_id": req.resource_id,
                        "output_path": str(audio_out),
                    },
                    preferred_provider="doubao.tts_2_0",
                    allow_fallback=False,
                    idempotent=False,
                    timeout_sec=120,
                ),
                budget_state={},
            )
        except Exception as exc:
            _raise_clean_plugin_http_error(exc)
        gen_audio_path = str(tts_res.data.get("audio_path") or audio_out)
        job["audio_path"] = gen_audio_path
        job["last_generated_audio_path"] = gen_audio_path

        new_video_path = src_video
        if apply_mode != "preview_only" and has_video:
            if not job.get("original_output_path"):
                job["original_output_path"] = src_video
            src_path = Path(src_video)
            base_stem = re.sub(
                r"_(?:trim|cut|merge|mute|sub|bisub|blursub|cleansub|seedaudio|doubao)_\d{6}$",
                "",
                src_path.stem,
            )
            out_mp4 = out_dir / f"{base_stem}_doubao_{stamp}.mp4"
            patch_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"post.doubao_patch.{job_id}",
                    payload={
                        "operation": "patch_video_audio_segment",
                        "file_path": src_video,
                        "patch_audio_path": gen_audio_path,
                        "output_path": str(out_mp4),
                        "start_sec": req.start_sec,
                        "end_sec": req.end_sec,
                        "replace_mode": apply_mode,
                        "patch_volume_db": req.patch_volume_db,
                    },
                    input_files=[src_video, gen_audio_path],
                    idempotent=False,
                ),
                budget_state={},
            )
            new_video_path = str(patch_res.data.get("output_path") or out_mp4)
            job["output_path"] = new_video_path
            if apply_mode == "patch_range":
                p_start = float(patch_res.data.get("start_sec") or req.start_sec)
                p_end = float(patch_res.data.get("end_sec") or p_start)
                label = f"豆包语音 2.0 局部补录替换（{p_start:.1f}s–{p_end:.1f}s）"
            elif apply_mode == "mix_full":
                label = f"豆包语音 2.0 叠加旁白（{req.start_sec:.1f}s 起）"
            else:
                label = "豆包语音 2.0 整条重配对白/旁白"
        else:
            label = "豆包语音 2.0 单句录制完成（可试听）"

        job["detail"] = label
        history = list(job.get("post_history") or [])
        history.append(label)
        job["post_history"] = history[-10:]
        jobs[target_idx] = job
        state["jobs"] = jobs
        await rt.store.update_run(
            run_id, status=RunStatus(rec["status"]), current_node=None, state=state, budget=rec["budget"]
        )
        updated = await rt.store.get_run(run_id)
        return {
            "ok": True,
            "provider": "doubao.tts_2_0",
            "speaker": tts_res.data.get("speaker", req.speaker),
            "resource_id": tts_res.data.get("resource_id", ""),
            "audio_path": gen_audio_path,
            "output_path": new_video_path,
            "apply_mode": apply_mode,
            "job": job,
            "batch": _format_batch_record(updated) if updated else None,
        }

    @router.post("/batches/{run_id}/jobs/{job_id}/seed-audio")
    async def studio_seed_audio_redub(
        run_id: str, job_id: str, req: SeedAudioRedubReq, request: Request
    ) -> dict[str, Any]:
        rt = _rt(request)
        rec = await rt.store.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="run_id 不存在")
        if rec["status"] in {RunStatus.RUNNING.value, RunStatus.QUEUED.value, RunStatus.POLLING.value}:
            raise HTTPException(status_code=409, detail="当前批次运行中，请先停止后再重配音频")

        state = dict(rec["state"])
        jobs = [dict(j) for j in (state.get("jobs") or [])]
        target_idx = next((i for i, j in enumerate(jobs) if str(j.get("id") or "") == job_id), None)
        if target_idx is None:
            raise HTTPException(status_code=404, detail="未找到指定任务条目")
        job = jobs[target_idx]

        mode = req.mode.strip().lower()
        allowed_modes = VALID_ROUTING_MODES | {"dialogue", "sfx", "music", "dialogue_and_sfx"}
        if mode not in allowed_modes:
            raise HTTPException(status_code=400, detail=f"不支持的 Seed Audio 1.5 模式：{mode}")
        if (mode in {"dialogue", "dialogue_and_sfx", "full_dub"} and rec["workflow"] == "shihuaji"
                and get_region_profile(job["region"]).id == "jp"):
            if req.language.strip().lower() not in {"zh", "zh-cn", "cmn", "cmn-hans-cn"}:
                raise HTTPException(status_code=422, detail="日本市场面向在日华人，配音请选择中文普通话。")
            if issue := speech_language_issue(req.prompt or str(job.get("copywriting") or "")):
                raise HTTPException(status_code=422, detail=issue)

        src_video = str(job.get("output_path") or "").strip()
        has_video = bool(src_video and Path(src_video).is_file())
        stamp = datetime.now().strftime("%H%M%S")
        post_work_dir = _project_root() / "workspace" / "fvideo_app" / "post_work" / run_id
        post_work_dir.mkdir(parents=True, exist_ok=True)
        out_dir = _outputs_dir()

        # Resolve locked reference voice (花花干声) for voice cloning
        ref_audio = (req.ref_audio_path or "").strip()
        if not ref_audio:
            raw_refs = state.get("references") or {}
            ref_audio = str(raw_refs.get("reference_audio") or "").strip()
        if not ref_audio:
            for item in state.get("locked_refs") or []:
                if isinstance(item, dict) and item.get("slot") == "reference_audio":
                    ref_audio = str(item.get("path") or "").strip()
                    break
        if ref_audio and not Path(ref_audio).is_file():
            ref_audio = ""

        # Trim ref audio to <= 29s if needed for Seed Audio 1.5 (2..30s constraint)
        if ref_audio and req.use_ref_voice:
            prep_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"seedaudio.prep_ref.{job_id}",
                    payload={
                        "operation": "prepare_reference_audio",
                        "file_path": ref_audio,
                        "output_dir": str(post_work_dir),
                        "max_sec": 29.0,
                    },
                    input_files=[ref_audio],
                    idempotent=True,
                ),
                budget_state={},
            )
            ref_audio = str(prep_res.data.get("output_path") or ref_audio)

        audio_provider = (req.audio_provider or "jimeng.seed_audio_15").strip()
        is_jimeng = audio_provider.startswith("jimeng")
        project_state_key = "jimeng_project_id" if is_jimeng else "libtv_project_id"

        # ---- Commercial 5-Stage SOP path (`dual_pass` | `bgm_only` | `single_pass` | `full_dub`) ----
        if mode in VALID_ROUTING_MODES:
            if not has_video:
                raise HTTPException(
                    status_code=400,
                    detail=f"商业配乐模式（{mode.upper()}）需要先有成片视频，请先生成视频再执行",
                )
            if not job.get("original_output_path"):
                job["original_output_path"] = src_video
            src_path = Path(src_video)
            base_stem = re.sub(
            r"_(?:trim|cut|merge|mute|sub|bisub|blursub|cleansub|seedaudio|doubao)_\d{6}$",
            "",
            src_path.stem,
        )
            out_mp4 = out_dir / f"{base_stem}_seedaudio_{stamp}.mp4"
            sop_res = await run_commercial_seed_audio_pipeline(
                executor=rt.executor,
                run_id=run_id,
                job_tag=f"{job_id[:8]}_{stamp}",
                video_path=src_video,
                work_dir=post_work_dir,
                output_mp4=out_mp4,
                routing_mode=mode,
                audio_provider=audio_provider,
                bgm_style=(req.prompt or "").strip(),
                sfx_hint=(req.sfx_prompt or "").strip(),
                dialogue_script=(req.prompt or str(job.get("copywriting") or "")).strip(),
                foley_events=req.foley_events,
                mood_curve=req.mood_curve,
                ref_audio_path=ref_audio if req.use_ref_voice else "",
                project_id=str(state.get(project_state_key) or ""),
                bgm_volume_db=req.bgm_volume_db,
                sfx_volume_db=req.sfx_volume_db,
                duck_ratio=req.duck_ratio,
                enable_ducking=req.enable_ducking,
                gate_sfx_on_leak=req.gate_sfx_on_leak,
                sfx_windows=req.sfx_windows,
                budget_state=rec["budget"],
                credit_ceiling=req.credit_ceiling,
                auto_approve_credits=req.auto_approve_credits,
            )
            if sop_res.get("project_id"):
                state[project_state_key] = str(sop_res["project_id"])
            if sop_res.get("audio_path"):
                job["audio_path"] = str(sop_res["audio_path"])
            new_video_path = str(sop_res["output_path"])
            job["output_path"] = new_video_path
            eff = str(sop_res.get("effective_mode") or mode).upper()
            prov_tag = "即梦 Seed Audio 1.5" if is_jimeng else "LibTV Seed Audio 1.5"
            degrade_tag = "（SFX降级纯BGM）" if sop_res.get("degraded") else ""
            label = f"{prov_tag} {eff}{degrade_tag}无损合轨"
            job["detail"] = f"音频处理完成：{label}"
            history = list(job.get("post_history") or [])
            history.append(label)
            job["post_history"] = history[-10:]
            jobs[target_idx] = job
            state["jobs"] = jobs
            await rt.store.update_run(
                run_id, status=RunStatus(rec["status"]), current_node=None, state=state, budget=rec["budget"]
            )
            updated = await rt.store.get_run(run_id)
            return {
                "ok": True,
                "mode": mode,
                "effective_mode": sop_res.get("effective_mode"),
                "degraded": sop_res.get("degraded", False),
                "warnings": sop_res.get("warnings", []),
                "provider": audio_provider,
                "audio_path": sop_res.get("audio_path"),
                "bgm_path": sop_res.get("bgm_path"),
                "sfx_path": sop_res.get("sfx_path"),
                "vocal_path": sop_res.get("vocal_path"),
                "proxy_path": sop_res.get("proxy_path"),
                "qa": sop_res.get("qa"),
                "output_path": new_video_path,
                "job": job,
                "batch": _format_batch_record(updated) if updated else None,
            }

        project_id = str(state.get(project_state_key) or "")
        canvas_url = str(state.get("jimeng_canvas_url") or "")
        primary_prompt = (req.prompt or "").strip()
        if not primary_prompt:
            if mode in {"dialogue", "dialogue_and_sfx"}:
                primary_prompt = str(job.get("copywriting") or "").strip()
            elif mode == "sfx":
                primary_prompt = "高端翡翠珠宝展厅轻柔环境氛围音，搭配清脆温润的翡翠手镯轻碰与翻动精美画册纸页拟音"
            else:
                primary_prompt = "轻奢东方温润质感纯音乐背景配乐，钢琴与清雅弦乐点缀，舒缓克制不抢人声"
        if not primary_prompt:
            raise HTTPException(status_code=400, detail="请填写对白文案或音效/配乐描述")

        silent_proxy_for_legacy: str | None = None

        async def _ensure_silent_proxy() -> str:
            nonlocal silent_proxy_for_legacy
            if silent_proxy_for_legacy and Path(silent_proxy_for_legacy).is_file():
                return silent_proxy_for_legacy
            p_out = post_work_dir / f"{job_id}_proxy_silent_{stamp}.mp4"
            p_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"seedaudio.proxy.{job_id}",
                    payload={
                        "operation": "create_silent_proxy",
                        "file_path": src_video,
                        "output_path": str(p_out),
                    },
                    input_files=[src_video],
                    idempotent=False,
                ),
                budget_state={},
            )
            silent_proxy_for_legacy = str(p_res.data["output_path"])
            return silent_proxy_for_legacy

        async def _call_seed_audio(
            *,
            tag: str,
            audio_tool: str,
            prompt_txt: str,
            use_video: bool,
            use_voice: bool,
        ) -> str:
            nonlocal project_id, canvas_url
            mode_type = "text2audio"
            vid_arg = ""
            aud_arg = ""
            if is_jimeng:
                # Jimeng Seed Audio 1.5 (`omni-dubbing`) uses 720p silent proxy to avoid ghost vocal bleed
                if use_video and has_video:
                    vid_arg = await _ensure_silent_proxy()
                if use_voice and ref_audio:
                    aud_arg = ref_audio
                mode_type = "omni-dubbing" if (vid_arg or audio_tool != "music") else "music"
            else:
                if use_video and has_video:
                    mode_type = "video2audio"
                    vid_arg = src_video
                elif use_voice and ref_audio:
                    mode_type = "audio2audio"
                    aud_arg = ref_audio
            a_out = post_work_dir / f"{job_id}_{tag}_{stamp}.{'wav' if is_jimeng else 'mp3'}"
            req_payload: dict[str, Any] = {
                "action": "seed_audio_15",
                "project_id": project_id,
                "node_name": f"SA15-{tag}-{job_id[:6]}-{stamp}",
                "audio_tool": audio_tool,
                "mode_type": mode_type,
                "prompt": prompt_txt,
                "video_path": vid_arg,
                "ref_audio_path": aud_arg,
                "expression": req.expression,
                "language": req.language,
                "speed": req.speed,
                "pitch": req.pitch,
                "vol": req.vol,
                "output_path": str(a_out),
                "work_dir": str(post_work_dir),
                "run": True,
                "wait_and_download": True,
            }
            if req.duration is not None:
                req_payload["duration"] = req.duration
            elif audio_tool == "music":
                req_payload["duration"] = max(30, int(job.get("duration") or 30))
            if req.credit_ceiling is not None:
                req_payload["credit_ceiling"] = req.credit_ceiling
            if req.auto_approve_credits:
                req_payload["yes"] = True

            a_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.AUDIO_GENERATE,
                    run_id=run_id,
                    node_name=f"seedaudio.{tag}.{job_id}",
                    payload=req_payload,
                    input_files=[p for p in (vid_arg, aud_arg) if p],
                    preferred_provider=audio_provider,
                    allow_fallback=False,
                    idempotent=False,
                    timeout_sec=360,
                ),
                budget_state=rec["budget"],
            )
            if a_res.data.get("project_id"):
                project_id = str(a_res.data["project_id"])
            if a_res.data.get("canvas_url"):
                canvas_url = str(a_res.data["canvas_url"])
            return str(a_res.data.get("output_path") or a_res.data.get("audio_path") or a_out)

        engine_prefix = "即梦 Seed Audio 1.5" if is_jimeng else "Seed Audio 1.5"
        if mode == "dialogue":
            final_audio = await _call_seed_audio(
                tag="dialogue",
                audio_tool="speech",
                prompt_txt=primary_prompt,
                use_video=req.use_video_ref,
                use_voice=req.use_ref_voice,
            )
            label = f"{engine_prefix} 重配对白"
        elif mode == "sfx":
            final_audio = await _call_seed_audio(
                tag="sfx",
                audio_tool="soundEffect",
                prompt_txt=primary_prompt,
                use_video=True if has_video else False,
                use_voice=False,
            )
            label = f"{engine_prefix} 重配音效"
        elif mode == "music":
            final_audio = await _call_seed_audio(
                tag="music",
                audio_tool="music",
                prompt_txt=primary_prompt,
                use_video=False,
                use_voice=False,
            )
            label = f"{engine_prefix} 配背景音乐"
        else:
            voice_audio = await _call_seed_audio(
                tag="dialogue",
                audio_tool="speech",
                prompt_txt=primary_prompt,
                use_video=False,
                use_voice=req.use_ref_voice,
            )
            sfx_desc = (req.sfx_prompt or "").strip() or (
                "高端翡翠珠宝展厅轻柔环境氛围与翡翠轻碰、翻动画册纸页拟音，自然柔和不盖过人声"
            )
            sfx_audio = await _call_seed_audio(
                tag="sfx",
                audio_tool="soundEffect",
                prompt_txt=sfx_desc,
                use_video=has_video,
                use_voice=False,
            )
            mixed_wav = post_work_dir / f"{job_id}_mixed_{stamp}.wav"
            mix_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"seedaudio.mix.{job_id}",
                    payload={
                        "operation": "mix_with_ducking",
                        "file_path": voice_audio,
                        "bgm_path": sfx_audio,
                        "output_path": str(mixed_wav),
                        "target_lufs": -14.0,
                    },
                    input_files=[voice_audio, sfx_audio],
                    idempotent=False,
                ),
                budget_state={},
            )
            final_audio = str(mix_res.data.get("output_path") or mixed_wav)
            label = f"{engine_prefix} 对白+音效闪避混音"

        if project_id:
            state[project_state_key] = project_id
        if canvas_url and is_jimeng:
            state["jimeng_canvas_url"] = canvas_url
        job["audio_path"] = final_audio

        new_video_path: str | None = None
        if has_video and req.replace_video_audio:
            if not job.get("original_output_path"):
                job["original_output_path"] = src_video
            src_path = Path(src_video)
            base_stem = re.sub(
            r"_(?:trim|cut|merge|mute|sub|bisub|blursub|cleansub|seedaudio|doubao)_\d{6}$",
            "",
            src_path.stem,
        )
            audio_to_mux = final_audio
            if req.mix_with_original and mode in {"sfx", "music"}:
                orig_probe = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=run_id,
                        node_name=f"seedaudio.probe_orig.{job_id}",
                        payload={"operation": "probe", "file_path": src_video},
                        input_files=[src_video],
                        idempotent=False,
                    ),
                    budget_state={},
                )
                if orig_probe.data.get("has_audio"):
                    mixed_orig = post_work_dir / f"{job_id}_mixorig_{stamp}.wav"
                    mix_r = await rt.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.MEDIA_PROCESS,
                            run_id=run_id,
                            node_name=f"seedaudio.mixorig.{job_id}",
                            payload={
                                "operation": "mix_with_ducking",
                                "file_path": src_video,
                                "bgm_path": final_audio,
                                "output_path": str(mixed_orig),
                                "target_lufs": -14.0,
                            },
                            input_files=[src_video, final_audio],
                            idempotent=False,
                        ),
                        budget_state={},
                    )
                    audio_to_mux = str(mix_r.data.get("output_path") or final_audio)

            out_mp4 = out_dir / f"{base_stem}_seedaudio_{stamp}.mp4"
            mux_res = await rt.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"seedaudio.mux.{job_id}",
                    payload={
                        "operation": "mux_audio_video",
                        "file_path": src_video,
                        "audio_path": audio_to_mux,
                        "output_path": str(out_mp4),
                        "normalize_loudness": req.normalize_loudness,
                    },
                    input_files=[src_video, audio_to_mux],
                    idempotent=False,
                ),
                budget_state={},
            )
            new_video_path = str(mux_res.data.get("output_path") or out_mp4)
            job["output_path"] = new_video_path
            label = f"{label}并合成成片"

        job["detail"] = f"音频处理完成：{label}"
        history = list(job.get("post_history") or [])
        history.append(label)
        job["post_history"] = history[-10:]
        jobs[target_idx] = job
        state["jobs"] = jobs
        await rt.store.update_run(
            run_id, status=RunStatus(rec["status"]), current_node=None, state=state, budget=rec["budget"]
        )
        updated = await rt.store.get_run(run_id)
        return {
            "ok": True,
            "mode": mode,
            "provider": req.audio_provider,
            "canvas_url": canvas_url or None,
            "audio_path": final_audio,
            "output_path": new_video_path or job.get("output_path"),
            "job": job,
            "batch": _format_batch_record(updated) if updated else None,
        }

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
                        "note": "历史任务，不是当前工作台选择。当时的模型不能当成现在的文案模型或导演台模型。",
                        "id": b["id"],
                        "status": b["status"],
                        "video_model_name": b["model_name"],
                        "llm_model_at_the_time": b.get("llm_model"),
                        "reasoning_effort_at_the_time": b.get("reasoning_effort"),
                        "pipeline_at_the_time": b.get("adk_pipeline"),
                        "jobs": [
                            {
                                "id": j.get("id"),
                                "region": j.get("region"),
                                "title": j.get("title"),
                                "status": j.get("status"),
                                "copywriting": str(j.get("copywriting") or "")[:180],
                                "error": j.get("error"),
                            }
                            for j in b["jobs"][:8]
                        ],
                    }
                    break

        await rt.store.set_session_busy(eff_sid, True)
        try:
            user_msg = CanonicalMessage(role="user", content=req.message)
            await rt.store.append_message(eff_sid, user_msg)
            history = await rt.store.get_recent_messages(eff_sid, limit=16)

            selection = director_workbench_selection(
                req.workspace_context, req.llm_model, req.reasoning_effort
            )
            base_system = (
                "你是 FVideo 自研多模态 FMcore 平台的首席导演对话助手"
                "（由 FMcore ContextCompiler + 有界长期记忆 + 热切路由器驱动）。\n"
                f"{selection}\n"
                f"{free_copy.instructions()}\n"
                f"花花选题资料，仅供创作参考。\n{free_topics.reference_text(free_topics.references())}\n"
                f"此刻 UTC 时间为 {_utc_now()}，按任务地点换算。\n"
                "支持 11 个海外市场与 LibTV / 即梦 / Flova 三平台视频模型（默认最低成本配置：wan_3_0 / 9:16 / 480P / "
                "音频开启 / 单条出片；亦支持 happywan / seedance_2_5 / flash / draft / magi_2）。\n"
                "- 支持 FMcore 热切 Codex (gpt-6.3-astra)、AG 反重力 (agy:gemini-helium / agy:gemini-4-neon / "
                "agy:claude-opus-5-5 / agy:claude-sonnet-5-5 / agy:gemini-4-hydrogen) 与云端模型。\n\n"
                "【可执行工作台动作（放进 actions 数组，无需操作时返回 []）】\n"
                "1. update_settings：payload_json 可含 brand_brief, regions, llm_model, "
                "reasoning_effort, model_id, ratio, resolution, "
                "duration(4-30，每秒5个发声字，时长可延长，最低为字数除以5向上取整), "
                "enable_sound, variants_per_region(1-20，每地区生成不同口播文案与分镜的独立视频数量), "
                "host_share_tenths(1-9，默认5，主理人:访客视角比例), "
                "wardrobe_mode('sequential'顺序轮换 或 'random'随机穿搭，控制花花衣柜每条视频切换一套衣服)。\n"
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
                    "reply": f"FMcore 导演助手已就绪（离线验证模式 · {llm_display}）。",
                    "actions": [],
                }
                provider_used = preferred_provider
            else:
                payload: dict[str, Any] = {"messages": compiled, "prompt": req.message}
                if runtime_model:
                    payload["model"] = runtime_model
                if runtime_effort:
                    payload["reasoning_effort"] = runtime_effort
                # A question should answer in one or two turns. The 8-turn lookup
                # budget stays on copy generation only.
                payload["grok_max_turns"] = 2
                res = await rt.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_STRUCTURED,
                        run_id=f"studio_chat_{eff_sid}",
                        node_name="studio.director_chat",
                        payload=payload,
                        output_schema=DIRECTOR_CHAT_SCHEMA,
                        preferred_provider=preferred_provider,
                        allow_fallback=False,
                        idempotent=False,
                        timeout_sec=900,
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

    @router.get("/director/query")
    async def studio_director_query(request: Request, topic: str = "copy_model") -> dict[str, Any]:
        rt = _rt(request)
        recent: list[dict[str, Any]] = []
        queue: dict[str, Any] | None = None
        if topic == "recent_jobs":
            for rec in await rt.store.list_runs(limit=20):
                if rec.get("workflow") != "shihuaji":
                    continue
                full = await rt.store.get_run(rec["run_id"])
                if not full:
                    continue
                state = full.get("state") or {}
                batch = _format_batch_record(full)
                failed = [
                    j for j in batch.get("jobs") or []
                    if j.get("status") == "failed" or j.get("error")
                ]
                recent.append(
                    {
                        "id": batch["id"],
                        "status": batch["status"],
                        "regions": list(state.get("regions") or []),
                        "variants_per_region": state.get("variants_per_region"),
                        "wardrobe_mode": state.get("wardrobe_mode"),
                        "model_at_the_time": batch.get("llm_model"),
                        "failed_jobs": len(failed),
                        "note": "这是当时的批次，不是当前文案模型或导演模型。",
                    }
                )
                if len(recent) >= 5:
                    break
        if topic == "queue":
            busy = await director_side_busy(rt)
            queue = {"busy": bool(busy), "run_id": busy}
        try:
            return {"ok": True, **query_workspace(topic, recent_jobs=recent, queue=queue)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/director/settings")
    async def studio_director_settings(req: DirectorSettingsReq, request: Request) -> dict[str, Any]:
        _rt(request)
        try:
            return apply_settings(req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/director/dispatch")
    async def studio_director_dispatch(req: DirectorDispatchReq, request: Request) -> dict[str, Any]:
        rt = _rt(request)
        defaults = read_json("left_panel_defaults.json")
        copy_choice = read_json("copy_model_selection.json")
        try:
            merged = merge_dispatch(req.model_dump(exclude_none=True), defaults, copy_choice)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        known = set(CreateBatchReq.model_fields)
        payload = {key: value for key, value in merged["request"].items() if key in known}
        if req.skeleton_mode:
            payload["free_copy"] = False
        elif payload.get("free_copy") is None:
            payload["free_copy"] = not payload.get("skeleton_mode")
        if defaults.get("regions") != payload.get("regions"):
            payload.pop("free_copy_place", None)
        batch_req = CreateBatchReq(**payload)
        busy = await director_side_busy(rt)
        created = await submit_studio_batch(rt, batch_req, director_hold=bool(busy))
        return {
            **created,
            "queued": bool(busy),
            "behind": busy,
            "applied": merged["applied"],
            "filled_from_defaults": merged["filled_from_defaults"],
            "queue_policy": "左侧已有批次在跑时，新任务排队，不会并行开第二批。",
        }

    @router.post("/director/queue/release")
    async def studio_director_release(request: Request) -> dict[str, Any]:
        released = await release_director_queue(_rt(request))
        return released or {"ok": True, "run_id": None}

    register_color_fix_routes(
        router,
        project_root=_project_root,
        outputs_dir=_outputs_dir,
        runtime_getter=_rt,
        runway=runway,
        format_batch=_format_batch_record,
    )

    return router
