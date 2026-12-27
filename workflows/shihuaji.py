"""拾花集 narrative planning outside the frozen workflow kernel."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from weakref import WeakValueDictionary

from kernel.graph import ExecutionContext
from kernel.models import CapabilityRequest, CapabilityType, RunStatus
from kernel.store import StateStore
from plugins.custom.libtv_cli import DEFAULT_VIDEO_MODEL_ID, LIBTV_MODELS, normalize_ratio
from showroom_copy.pacing import minimum_seconds
from showroom_copy.wording import (
    draft_wording_issue,
    first_sentence,
    opening_issue,
    pronunciation_issue,
    wording_issue,
)
from workflows import free_copy, free_topics, storyboard_format, studio_outfit
from workflows.clean_script_engine import (
    assign_opening_shots,
    assign_role_modes,
    assign_showroom_beats,
    assign_showroom_element_sets,
    clamp_host_share_tenths,
    pick_opening_shot,
    pick_showroom_beat,
    select_showcase_ref_images_200,
    template_opening,
)
from workflows.region_agents import get_region_agent
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    NARRATIVE_COPY_SCHEMA,
    NARRATIVE_TOPIC_SCHEMA,
    SHOT_STORYBOARD_HEADING_RE,
    STAGE1_COPY_SCHEMA,
    STAGE2_STORYBOARD_SCHEMA,
    RegionProfile,
    _count_spoken_chars,
    append_skeleton_history,
    bind_bangle_demo,
    build_narrative_topic_prompt,
    build_stage1_copywriter_prompt,
    build_stage2_storyboard_prompt,
    calculate_stage2_timeline,
    combine_skeleton_copy,
    companion_clone_risk_issue,
    complete_stage2_storyboard_voice,
    copy_issues,
    ensure_mandarin_voice,
    get_ad_format_spec,
    get_region_profile,
    get_skeleton_ad_format,
    huahua_speaker_issue,
    load_recent_skeleton_history,
    load_skeleton_library,
    mixed_bangle_cabochon_tray_issue,
    normalize_skeleton_mode,
    pace_spoken_shots,
    reserve_skeletons_for_batch,
    resolve_llm_route,
    sanitize_stage1_copy,
    showroom_fact_issue,
    skeleton_brief_summary,
    skeleton_workspace,
    speech_capacity_issue,
    spoken_issue,
    storyboard_conciseness_issue,
    storyboard_time_issue,
    storyboard_voice_and_pacing_issue,
    sync_prompt_duration_spec,
    validate_shot_dialogue,
    visual_continuity_issue,
)
from workflows.storyboard_format import normalize_storyboard, render_storyboard

SKELETON_JOB_FIELDS = (
    "topic_plan", "topic_summary", "local_context",
    "skeleton_id", "skeleton_name", "skeleton_short_tag", "skeleton_family", "ad_format", "ad_format_name",
    "act2_proof_id", "act2_proof_name", "act2_proof_family",
    "pivot_device", "focus_category", "role_mode",
    "opening_shot_id", "opening_shot_name", "opening_shot", "showcase_refs", "is_three_ref",
    "creative_brief", "guest_copy", "pivot_line",
    "spokesperson_copy", "cta_keyword", "english_copywriting", "social_copy",
    "storyboard_timeline", "skeleton_snapshot", "market_fit_note", "showroom_elements", "showroom_beat",
)
MAX_NARRATIVE_WAVE_CONCURRENCY = 10
_history_locks: WeakValueDictionary[tuple[Path, str], asyncio.Lock] = WeakValueDictionary()
Checkpoint = Callable[[], Awaitable[None]]
VideoProducer = Callable[[ExecutionContext, list[dict[str, Any]], Checkpoint, asyncio.Semaphore], Awaitable[None]]


class NarrativeDraftError(RuntimeError):
    """A narrative stage exhausted its allowed attempts."""


def format_elapsed_sec(seconds: float | None) -> str:
    """Format elapsed seconds into concise Chinese duration text (e.g. '12.4秒' or '1分12.4秒')."""
    if seconds is None:
        return ""
    sec = max(0.0, float(seconds))
    if sec < 60.0:
        return f"{sec:.1f}秒"
    mins, rem = divmod(sec, 60.0)
    if mins < 60:
        return f"{int(mins)}分{rem:.1f}秒"
    hours, rem_mins = divmod(int(mins), 60)
    return f"{hours}小时{rem_mins}分{rem:.0f}秒"


def format_stage_timings(timings: dict[str, Any] | None) -> str:
    """Format per-draft stage timings into a compact breakdown."""
    if not isinstance(timings, dict):
        return ""
    parts = [
        f"{label} {format_elapsed_sec(timings[key])}"
        for key, label in (("topic_sec", "选题"), ("copy_sec", "口播"), ("storyboard_sec", "分镜"))
        if timings.get(key) is not None
    ]
    return " + ".join(parts)


def _record_draft_timing(draft: dict[str, Any], key: str, elapsed_sec: float) -> None:
    timings = draft.setdefault("timings", {})
    timings[key] = round(max(0.0, float(elapsed_sec)), 2)
    stage_keys = ("topic_sec", "copy_sec", "storyboard_sec")
    timings["total_sec"] = round(sum(float(timings[k]) for k in stage_keys if timings.get(k) is not None), 2)


def plan_balanced_waves(items: list[Any], max_per_wave: int = MAX_NARRATIVE_WAVE_CONCURRENCY) -> list[list[Any]]:
    """Split tasks into balanced concurrent waves (e.g., cap 10: 9 -> [9], 12 -> [6, 6], 15 -> [8, 7])."""
    if not items:
        return []
    cap = max(1, int(max_per_wave))
    total = len(items)
    num_waves = (total + cap - 1) // cap
    base, extra = divmod(total, num_waves)
    waves: list[list[Any]] = []
    start = 0
    for idx in range(num_waves):
        size = base + (1 if idx < extra else 0)
        waves.append(items[start : start + size])
        start += size
    return waves


def narrative_job_id(run_id: str, draft: dict[str, Any]) -> str:
    key = draft["key"]
    digest = uuid5(NAMESPACE_URL, f"{run_id}:{key}").hex[:12]
    return f"job_{key}_{digest}"


def narrative_job_preview(run_id: str, state: dict[str, Any], *, stopped: bool = False) -> list[dict[str, Any]]:
    """Show saved topics and text without making an unfinished draft eligible for video production."""
    jobs = []
    variants = int(state.get("variants_per_region", 1))
    for draft in state.get("skeleton_drafts") or []:
        copy = draft.get("copy") or {}
        topic = draft.get("topic") or copy
        if not topic and not (stopped or draft.get("draft_error")):
            continue
        storyboard = draft.get("storyboard") or {}
        draft_error = draft.get("draft_error")
        if stopped and not storyboard:
            attempt = draft.get("stage2" if copy else "stage1" if topic else "topic_attempt") or {}
            draft_error = draft_error or attempt.get("feedback")
        skeleton = draft["skeleton"]
        brief = topic.get("creative_brief") or {}
        timings = draft.get("timings") or {}
        breakdown = format_stage_timings(timings)
        total_txt = format_elapsed_sec(timings.get("total_sec"))
        if not topic:
            stage = "failed"
            detail = "选题未完成，可重写文案" if skeleton["id"] == "FREE" else "文案未完成，可指定骨架重写"
        elif storyboard:
            stage = "prompt_ready"
            detail = (
                f"提示词已就绪（耗时 {total_txt}：{breakdown}）"
                if total_txt and breakdown else "提示词已就绪"
            )
        elif copy:
            stage = "copy_ready"
            detail = f"文案已就绪（{breakdown}），等待生成提示词" if breakdown else "文案已就绪，等待生成提示词"
        else:
            stage = "topic_ready"
            topic_txt = format_elapsed_sec(timings.get("topic_sec"))
            detail = f"选题已就绪（{topic_txt}），等待生成文案" if topic_txt else "选题已就绪，等待生成文案"
        index = state.get("task_index") or int(draft["region_index"]) * variants + int(draft["variant"])
        job_id = narrative_job_id(run_id, draft)
        if produced := (state.get("early_video_jobs") or {}).get(job_id):
            job = dict(produced)
            if stopped and job["status"] in {"pending", "running"}:
                job.update(status="failed", detail="视频生成已中断，可单独重试", error="视频生成已中断")
            jobs.append(job)
            continue
        metadata = {**topic, **copy, **storyboard}
        jobs.append({
            **{k: draft.get(k) for k in studio_outfit.FIELDS},
            **{key: metadata[key] for key in SKELETON_JOB_FIELDS if key in metadata},
            "id": job_id, "index": index,
            "region": draft["region"], "variant": state.get("task_variant") or draft["variant"],
            "title": copy.get("title") or topic.get("title", ""),
            "creative_brief": brief, "duration": copy.get("duration") or state.get("duration"),
            "skeleton_snapshot": skeleton, "role_mode": draft.get("role_mode"),
            "topic_summary": metadata.get("topic_summary") or " · ".join(
                str(brief[key]) for key in ("scene", "trigger") if brief.get(key)
            ),
            "hook": copy.get("hook", ""), "copywriting": copy.get("copywriting", ""),
            "video_prompt": storyboard.get("video_prompt", ""),
            "status": ("planned" if storyboard else "failed") if stopped or draft_error else "drafting",
            "adk_stage": "failed" if draft_error else stage,
            "detail": str(draft_error or ("生成已中断，已保存阶段结果" if stopped and not storyboard else detail)),
            "error": draft_error, "progress": 0, "cached": False,
            "copy_elapsed_sec": timings.get("total_sec"), "stage_timings": dict(timings) if timings else None,
            "skeleton_id": skeleton["id"], "skeleton_name": skeleton["name"],
            "skeleton_short_tag": skeleton.get("shortTag"), "skeleton_family": skeleton.get("family"),
            "act2_proof_id": (skeleton.get("assigned_act2_proof") or {}).get("id"),
            "act2_proof_name": (skeleton.get("assigned_act2_proof") or {}).get("name"),
            "act2_proof_family": (skeleton.get("assigned_act2_proof") or {}).get("family"),
        })
    if not jobs and state.get("task_index") and state.get("regions"):
        error = state.get("last_error")
        if isinstance(error, dict):
            error = error.get("error")
        skeleton = state.get("task_skeleton") or {}
        jobs.append({
            "id": narrative_job_id(run_id, {"key": "r1_v1"}),
            "index": state["task_index"], "variant": state.get("task_variant", 1),
            "region": get_region_profile(state["regions"][0]).name,
            "skeleton_snapshot": skeleton, "skeleton_id": skeleton.get("id"),
            "role_mode": state.get("task_role_mode"), "duration": state.get("duration"),
            "title": "", "hook": "", "copywriting": "", "video_prompt": "",
            "status": "failed" if stopped else "drafting",
            "adk_stage": "failed" if stopped else "selecting_topic", "progress": 0, "cached": False,
            "detail": str(error or ("任务已停止" if stopped else "等待选题")),
            "error": str(error) if error else None,
        })
    return jobs


class ParallelVideoProduction:
    """Keep one batch state while independently enqueueing and checkpointing its video jobs."""

    def __init__(
        self, ctx: ExecutionContext, task_group: asyncio.TaskGroup, produce: VideoProducer, checkpoint: Checkpoint,
        *, planning: bool = False,
    ) -> None:
        self.ctx = ctx
        self.task_group = task_group
        self.produce = produce
        self.checkpoint = checkpoint
        self.planning = planning
        self.slots = asyncio.Semaphore(max(1, min(4, int(ctx.state.get("concurrency", 2)))))

    async def submit(self, state: dict[str, Any]) -> None:
        requested, = state["jobs"]
        if self.planning:
            queued = self.ctx.state.setdefault("early_video_jobs", {})
            job = queued.get(requested["id"], requested)
        else:
            job = next(j for j in self.ctx.state["jobs"] if j["id"] == requested["id"])
        if job is not requested and job["status"] not in {"planned", "failed"}:
            return
        task = self.render(state, [job])
        try:
            self.task_group.create_task(task)
        except RuntimeError as exc:
            task.close()
            raise NarrativeDraftError("批次正在收尾，请稍后单独提交这条") from exc
        job.update(requested)
        if self.ctx.state.get("task_index") and "libtv_reference_video" in state:
            self.ctx.state["libtv_reference_video"] = state["libtv_reference_video"]
        if self.planning:
            queued[job["id"]] = job
        await self.checkpoint()

    async def render(self, state: dict[str, Any], jobs: list[dict[str, Any]]) -> None:
        try:
            await self.produce(replace(self.ctx, state=state), jobs, self.checkpoint, self.slots)
        except Exception as exc:
            for job in jobs:
                if job["status"] in {"pending", "running"}:
                    job.update(status="failed", detail=f"生成失败：{exc}", error=str(exc))
            await self.checkpoint()


active_video_batches: dict[str, ParallelVideoProduction] = {}


_opening_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


@asynccontextmanager
async def track_opening(
    store: StateStore, state: dict[str, Any], job: dict[str, Any], *, record: bool = True,
) -> AsyncIterator[str | None]:
    """Serialize only the check and save, never the model call. Failed rewrites keep the original key."""
    group = state.get("copy_group_id")
    if not group or job.get("skeleton_id") == "FREE":
        yield None
        return
    group_key = f"{group}:{job['region']}"
    slot = job["id"]
    opening = first_sentence(job.get("copywriting") or "")
    normalized = "".join(ch for ch in opening if ch.isalnum()).casefold()
    lock = _opening_locks.setdefault(group_key, asyncio.Lock())
    async with lock:
        records = await store.get_fact("studio.copy_openings", group_key) or {}
        duplicate = normalized and any(v.get("opening") == normalized for k, v in records.items() if k != slot)
        yield f"同批首句重复，请更换开头和选款角度。不要重复「{opening[:60]}」" if duplicate else None
        if record:
            if normalized and not wording_issue(opening):
                records[slot] = {"opening": normalized, "cta_keyword": job.get("cta_keyword", "")}
            else:
                records.pop(slot, None)
            await store.put_fact("studio.copy_openings", group_key, records)


_WINDOW_LIGHT_VISUAL_RE = re.compile(
    r"(?:[靠临臨近挨][着著]?窗[边邊邉旁畔前]?|窗[边邊邉旁畔前])(?=(?:柔和|通透|清亮|漫射)?自然光)"
)


def _clean_window_light_visuals(vp: Any) -> Any:
    """Strip redundant window-position prefixes before '自然光' in visual descriptions only (never speech)."""
    if isinstance(vp, str) and vp.lstrip().startswith("{"):
        try:
            vp = json.loads(vp)
        except ValueError:
            return vp
    if isinstance(vp, dict):
        cleaned = dict(vp)
        if isinstance(cleaned.get("setup"), str):
            cleaned["setup"] = _WINDOW_LIGHT_VISUAL_RE.sub("", cleaned["setup"])
        if isinstance(cleaned.get("shots"), list):
            cleaned["shots"] = [
                {**s, "visual": _WINDOW_LIGHT_VISUAL_RE.sub("", s["visual"])}
                if isinstance(s, dict) and isinstance(s.get("visual"), str)
                else s
                for s in cleaned["shots"]
            ]
        return cleaned
    return vp


class NarrativeEngine:
    def __init__(self, ctx: ExecutionContext, library: dict[str, Any], workspace: Path) -> None:
        self.ctx = ctx
        self.library = library
        self.workspace = workspace
        state = ctx.state
        self.provider, self.runtime_model, self.effort, self.model_label = resolve_llm_route(
            str(state.get("llm_model") or DEFAULT_LLM_MODEL),
            str(state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT),
        )
        self.model_id = str(state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
        if self.model_id not in LIBTV_MODELS:
            self.model_id = DEFAULT_VIDEO_MODEL_ID
        model = LIBTV_MODELS[self.model_id]
        floor, ceiling = int(model["min_duration"]), int(model["max_duration"])
        self.duration = max(floor, min(ceiling, int(state.get("duration", 28))))
        if self.duration < 4:
            raise ValueError("两阶段分镜至少需要四秒")
        self.min_duration = max(4, floor, min(self.duration, int(state.get("min_duration") or floor)))
        self.max_duration = ceiling
        self.pronunciation_mode = state.get("pronunciation_mode", "terms")
        self.model_name = str(model["name"])
        self.ratio = normalize_ratio(self.model_id, str(state.get("ratio") or "9:16"))
        self.is_three_ref = not any(ref["slot"] == "storefront" for ref in state.get("locked_refs") or [])
        self.brand_brief = str(state.get("brand_brief") or "")

    async def _stage(
        self,
        node_name: str,
        message: str,
        schema: dict[str, Any],
        prompt: Callable[[str], str],
        validate: Callable[[dict[str, Any]], list[str]],
        attempt_state: dict[str, Any],
        checkpoint: Callable[[], Awaitable[None]],
        accept: Callable[[dict[str, Any]], Awaitable[str | None]] | None = None,
        max_attempts: int = 2,
        outfit: dict | None = None,
        free: bool = False,
    ) -> dict[str, Any]:
        limit = max(1, int(max_attempts))
        while int(attempt_state.get("failures", 0)) < limit:
            attempt = int(attempt_state.get("failures", 0)) + 1
            feedback = str(attempt_state.get("feedback") or "")
            await self.ctx.store.emit_trace(
                self.ctx.run_id, "studio_stage", node_name=node_name,
                detail={"message": message + (" · 第 2 次校正" if attempt > 1 else "")},
            )
            payload: dict[str, Any] = {
                "prompt": prompt(feedback),
                "_draft_slot": f"{self.ctx.run_id}:{node_name}",
            }
            input_files = []
            if outfit:
                payload["prompt"] += studio_outfit.outfit_instruction(outfit)
                path = Path(outfit.get("outfit_path") or "")
                if (self.provider == "codex.local" and path.is_file()
                        and path.suffix.lower() in {".png", ".jpg", ".jpeg"}):
                    input_files = [str(path)]
                    payload["image_inputs"] = input_files
                    payload["prompt"] += "\n附图是花花。"
            if self.runtime_model:
                payload["model"] = self.runtime_model
            if self.effort:
                payload["reasoning_effort"] = self.effort
            try:
                result = await self.ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_STRUCTURED,
                        run_id=self.ctx.run_id,
                        node_name=f"{node_name}_try{attempt}",
                        payload=payload,
                        input_files=input_files,
                        output_schema=schema,
                        preferred_provider=self.provider,
                        allow_fallback=False,
                        idempotent=True,
                        timeout_sec=3600,
                    ),
                    self.ctx.budget,
                )
                if result.status != "completed":
                    raise ValueError("模型未返回有效结果")
                item = dict(result.data)
                issues = validate(item)
                if not free:
                    if issue := draft_wording_issue(item):
                        issues.append(issue)
                    if item.get("copywriting") and (issue := opening_issue(item["copywriting"])):
                        issues.append(issue)
                if not issues and accept and (issue := await accept(item)):
                    issues.append(issue)
                if not issues:
                    return item
                feedback = "；".join(dict.fromkeys(issues))
            except RuntimeError as exc:
                # 选定模型本身报错（超时/配额/进程退出等）：直接如实报错，不静默切模型也不暗中重试
                attempt_state.update(failures=attempt, feedback=str(exc))
                await checkpoint()
                raise NarrativeDraftError(f"{message}失败：{exc}") from exc
            except ValueError as exc:
                feedback = str(exc)
            attempt_state.update(failures=attempt, feedback=feedback)
            await checkpoint()
        raise NarrativeDraftError(f"{message}未通过：{attempt_state.get('feedback', '')}")

    async def select_topic(
        self,
        draft: dict[str, Any],
        batch_used_briefs: list[dict[str, Any]],
        checkpoint: Callable[[], Awaitable[None]],
    ) -> dict[str, Any]:
        if "topic" in draft:
            if issue := draft_wording_issue(draft["topic"]):
                raise NarrativeDraftError(issue)
            return draft["topic"]
        if "copy" in draft:
            # Older checkpoints already persisted both the topic and the copy together.
            copy = draft["copy"]
            topic = {key: copy[key] for key in NARRATIVE_TOPIC_SCHEMA["required"]}
        else:
            skeleton = draft["skeleton"]
            profile = studio_outfit.writing_profile(get_region_profile(draft["region"]), draft)
            recent = await asyncio.to_thread(load_recent_skeleton_history, skeleton["id"], workspace_dir=self.workspace)
            t0 = time.monotonic()
            topic = await self._stage(
                f"topic_{draft['key']}", f"选题（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
                NARRATIVE_TOPIC_SCHEMA,
                lambda feedback: build_narrative_topic_prompt(
                    profile=profile, skeleton=skeleton, library_meta=self.library, recent_history=recent,
                    batch_used_briefs=batch_used_briefs, brand_brief=self.brand_brief, revision_feedback=feedback,
                ),
                lambda item: [] if str(item.get("title") or "").strip() else ["title 不能为空"],
                draft.setdefault("topic_attempt", {}), checkpoint, outfit=draft,
            )
            _record_draft_timing(draft, "topic_sec", time.monotonic() - t0)
        draft["topic"] = topic
        await checkpoint()
        return topic

    async def _free_topic(
        self, draft: dict[str, Any], context: dict[str, str], limit: int, checkpoint: Checkpoint,
    ) -> dict[str, Any]:
        if (draft.get("topic") or {}).get("topic_plan"):
            return draft["topic"]["topic_plan"]
        started = time.monotonic()
        slot = f"{self.ctx.run_id}:{draft['key']}"
        recent, plan = await free_topics.load_history(
            self.ctx.store, slot, previous=draft.get("previous_subject", ""),
        )
        if plan is None:
            cases = free_topics.references()
            variant = self.ctx.state.get("task_variant") or draft["variant"]

            async def accept(result: dict[str, Any]) -> str | None:
                return await free_topics.reserve(
                    self.ctx.store, slot, result, cases, recent, region_id=context.get("region_id", ""),
                )

            result = await self._stage(
                f"topic_{draft['key']}", f"自动选题（{context['place']}）", free_topics.TOPIC_SCHEMA,
                lambda feedback: free_topics.prompt(
                    context, cases, recent, variant=variant, ceiling=limit, feedback=feedback,
                ),
                lambda item: free_topics.validate(item, cases),
                draft.setdefault("topic_attempt", {}), checkpoint, accept=accept, free=True,
            )
            plan = result["plan"]
        draft["topic"] = {
            "title": plan["subject"], "topic_plan": plan, "topic_summary": plan["reason"], "local_context": context,
        }
        _record_draft_timing(draft, "topic_sec", time.monotonic() - started)
        await checkpoint()
        return plan

    async def _free_text(self, draft: dict[str, Any], checkpoint: Checkpoint) -> dict[str, Any]:
        if "copy" in draft:
            return draft["copy"]
        region = draft["region"]
        context = draft.get("local_context") or (draft.get("topic") or {}).get("local_context")
        context = context or self.ctx.state.get("local_contexts", {}).get(region)
        if not context:
            context = free_copy.local_context(region, self.ctx.state.get("free_copy_place", ""))
        limit = min(free_copy.MAX_SECONDS, self.max_duration, self.duration)
        plan = await self._free_topic(draft, context, limit, checkpoint)

        def check(result: dict[str, Any]) -> list[str]:
            text = storyboard_format.spoken_copy_text(str(result.get("copywriting") or ""))
            if issue := free_copy.channel_issue(result.get("title"), result.get("copywriting")):
                return [issue]
            count = _count_spoken_chars(text)
            if not count:
                return ["请给出可朗读的文案正文"]
            if minimum_seconds(count) > limit and not draft["stage1"].get("failures"):
                return [f"按自然语速会超过 {limit} 秒，请精简，给停顿和画面留时间。"]
            return []

        t0 = time.monotonic()
        result = await self._stage(
            f"copy_{draft['key']}", f"自由文案（{context['place']}）", free_copy.COPY_SCHEMA,
            lambda feedback: free_copy.prompt(context, feedback, ceiling=limit, plan=plan), check,
            draft.setdefault("stage1", {}), checkpoint, free=True,
        )
        text = result["copywriting"].strip()
        spoken = storyboard_format.spoken_copy_text(text)
        draft["copy"] = {
            "topic_plan": plan, "topic_summary": plan["reason"],
            "title": result["title"].strip(), "copywriting": text, "hook": first_sentence(spoken),
            "duration": free_copy.natural_duration(spoken, _count_spoken_chars(spoken), limit),
            "region": region, "variant": draft["variant"], "local_context": context,
            "skeleton_id": "FREE", "skeleton_name": "自由文案", "skeleton_snapshot": free_copy.skeleton(),
            "skeleton_short_tag": "自由文案", "skeleton_family": "free", "role_mode": None,
            "guest_copy": "", "pivot_line": "", "spokesperson_copy": "",
            "creative_brief": {}, "cta_keyword": "", "english_copywriting": "",
        }
        _record_draft_timing(draft, "copy_sec", time.monotonic() - t0)
        await checkpoint()
        return draft["copy"]

    async def _free_storyboard(self, draft: dict[str, Any], checkpoint: Checkpoint) -> dict[str, Any]:
        if "storyboard" in draft:
            return draft["storyboard"]
        item = draft["copy"]
        duration = int(item["duration"])
        if not item.get("local_context"):
            item["local_context"] = free_copy.local_context(draft["region"], self.ctx.state.get("free_copy_place", ""))
        if issue := free_copy.delivery_issue({**item, "video_prompt": ""}):
            raise NarrativeDraftError(issue)
        # Preserve the last draft for editing if it still cannot fit.
        if issue := speech_capacity_issue(item, duration):
            raise NarrativeDraftError(issue)
        copy = item["copywriting"]
        profile = get_region_profile(draft["region"])

        def check(result: dict[str, Any]) -> list[str]:
            raw = render_storyboard(result.get("video_prompt") or "", duration=duration, free_copy=True)
            if issue := free_copy.channel_issue(raw):
                return [issue]
            raw = free_copy.ensure_heart_shot(raw)
            if issue := visual_continuity_issue(raw):
                return [issue]
            if errors := validate_shot_dialogue(raw, copy):
                return errors
            if issue := storyboard_time_issue(raw, duration):
                return [issue]
            if errors := studio_outfit.outfit_issues({**draft, "skeleton_id": "FREE", "video_prompt": raw}):
                return errors
            result["video_prompt"] = ensure_mandarin_voice(
                raw, profile, pronunciation_mode=item.get("pronunciation_mode", self.pronunciation_mode),
                spoken_copy=copy, free_copy=True,
            )
            return []

        t0 = time.monotonic()
        result = await self._stage(
            f"prompt_{draft['key']}", f"自由分镜（{profile.name}）", storyboard_format.FREE_STORYBOARD_SCHEMA,
            lambda feedback: free_copy.storyboard_prompt(item, self.ratio, feedback), check,
            draft.setdefault("stage2", {}), checkpoint, outfit=draft, free=True,
        )
        _record_draft_timing(draft, "storyboard_sec", time.monotonic() - t0)
        draft["storyboard"] = {
            "video_prompt": sync_prompt_duration_spec(result["video_prompt"], duration, free_copy=True),
            "storyboard_timeline": {}, "is_three_ref": self.is_three_ref,
        }
        await checkpoint()
        return draft["storyboard"]

    async def write_copy(
        self,
        draft: dict[str, Any],
        batch_used_briefs: list[dict[str, Any]],
        checkpoint: Callable[[], Awaitable[None]],
    ) -> dict[str, Any]:
        skeleton = draft["skeleton"]
        if skeleton["id"] == "FREE":
            return await self._free_text(draft, checkpoint)
        profile = studio_outfit.writing_profile(get_region_profile(draft["region"]), draft)
        if "copy" not in draft:
            topic = draft.get("topic")
            recent = await asyncio.to_thread(
                load_recent_skeleton_history, skeleton["id"], workspace_dir=self.workspace,
            )
            t0 = time.monotonic()
            draft_seed = sum(
                ord(ch) for ch in f"{self.ctx.run_id}:{draft['key']}:{profile.id}:{skeleton.get('id', '')}"
            )
            cap = self.duration
            if cap > 8 and draft.get("opening_shot") and topic is None:
                draft["opening_shot"] = template_opening(skeleton, draft["opening_shot"])
            role = draft.get("role_mode") or skeleton.get("role_mode") or skeleton.get("roleMode") or "visitor"
            group = self.ctx.state.get("copy_group_id")
            slot = draft.get("job_id") or narrative_job_id(self.ctx.run_id, draft)
            group_key = f"{group}:{profile.name}"
            if group:
                previous = await self.ctx.store.get_fact("studio.copy_openings", group_key) or {}
                batch_used_briefs = [v for k, v in previous.items() if k != slot] + batch_used_briefs

            async def reserve_opening(candidate: dict[str, Any]) -> str | None:
                job = {**candidate, "id": slot, "region": profile.name}
                # A rewrite is committed by Studio only after its new storyboard succeeds.
                async with track_opening(self.ctx.store, self.ctx.state, job, record="job_id" not in draft) as issue:
                    if issue:
                        raise ValueError(issue)
                return None

            def clean_and_check(candidate: dict[str, Any]) -> list[str]:
                merged = sanitize_stage1_copy({**candidate, **(topic or {})}, profile, add_slogan=self.duration >= 7)
                merged["duration"] = max(cap, minimum_seconds(_count_spoken_chars(merged["copywriting"])))
                candidate.update(merged)
                if not all(str(merged.get(f) or "").strip() for f in ("guest_copy", "pivot_line", "spokesperson_copy")):
                    return ["三段口播（guest_copy / pivot_line / spokesperson_copy）均须有内容"]
                # The template is assigned by Studio, not supplied by the writer's JSON.
                review = {**merged, "skeleton_id": skeleton["id"], "skeleton_snapshot": skeleton}
                issues = copy_issues(review, profile, role_mode=role, max_duration=self.max_duration)
                if issue := pronunciation_issue(merged["copywriting"]):
                    issues.append(issue)
                issues.extend(studio_outfit.outfit_issues({
                    **merged, **{k: draft.get(k) for k in studio_outfit.FIELDS},
                }))
                if skeleton.get("jadeReference"):
                    from workflows import jade_remix
                    issues.extend(jade_remix.copy_feedback(skeleton["jadeReference"], merged, cap))
                return issues

            item = await self._stage(
                f"copy_{draft['key']}",
                f"口播文案（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
                STAGE1_COPY_SCHEMA if topic is None else NARRATIVE_COPY_SCHEMA,
                lambda feedback: build_stage1_copywriter_prompt(
                    profile=profile, skeleton=skeleton, library_meta=self.library, recent_history=recent,
                    batch_used_briefs=batch_used_briefs, duration=cap,
                    brand_brief=self.brand_brief, revision_feedback=feedback, topic=topic,
                    opening_shot=draft.get("opening_shot"),
                    showroom_beat=draft.get("showroom_beat"),
                    showroom_elements=draft.get("showroom_elements"),
                    corpus_seed=draft_seed,
                ),
                clean_and_check,
                draft.setdefault("stage1", {}),
                checkpoint,
                accept=reserve_opening, outfit=draft,
            )
            if topic is None:
                if not isinstance(item.get("creative_brief"), dict) or not item.get("creative_brief"):
                    act2_info = skeleton.get("assigned_act2_proof") or {}
                    item["creative_brief"] = {
                        "persona": f"{profile.name}翡翠主播",
                        "scene": f"{profile.name}展厅与源头现货",
                        "trigger": str(item.get("hook") or item.get("title") or "")[:40],
                        "tension": str(skeleton.get("name") or ""),
                        "evidence": str(act2_info.get("name") or "缅甸天然翡翠"),
                        "emotion_arc": "抓停→展厅实看→领画册",
                        "turning_reason": "缅甸天然翡翠源头直营",
                        "promise": "发最新翡翠画册",
                        "trust_levers": ["缅甸源头直供", "一物一证"],
                        "cta_intent": "brochure",
                        "local_cues": [profile.name],
                    }
                if skeleton.get("jadeReference"):
                    from workflows import jade_remix
                    item["creative_brief"].update(jade_remix.brief(skeleton["jadeReference"]))
                draft["topic"] = {key: item[key] for key in NARRATIVE_TOPIC_SCHEMA["required"]}
            _record_draft_timing(draft, "copy_sec", time.monotonic() - t0)
            item["copywriting"] = combine_skeleton_copy(item)
            item["duration"] = max(cap, minimum_seconds(_count_spoken_chars(item["copywriting"])))
            ad_format = get_skeleton_ad_format(skeleton)
            act2_proof = skeleton.get("assigned_act2_proof") or {}
            role_mode = str(role)
            item.update(
                skeleton_id=skeleton["id"], skeleton_name=skeleton["name"],
                skeleton_short_tag=skeleton["shortTag"], skeleton_family=skeleton["family"],
                ad_format=ad_format, ad_format_name=get_ad_format_spec(skeleton)["name"],
                act2_proof_id=act2_proof.get("id"), act2_proof_name=act2_proof.get("name"),
                act2_proof_family=act2_proof.get("family"),
                pivot_device=skeleton["assigned_pivot_device"], focus_category=skeleton.get("focus_category"),
                role_mode=role_mode,
                showroom_elements=draft.get("showroom_elements"), showroom_beat=draft.get("showroom_beat"),
                skeleton_snapshot=skeleton, market_fit_note=skeleton.get("market_fit_note"),
                region=profile.name, variant=draft["variant"],
            )
            draft["copy"] = item
            await checkpoint()

        item = draft["copy"]
        if issue := draft_wording_issue(item):
            raise NarrativeDraftError(issue)
        if not draft.get("history_written"):
            lock = _history_locks.setdefault((self.workspace.resolve(), skeleton["id"]), asyncio.Lock())
            async with lock:
                if not draft.get("history_written"):
                    await asyncio.to_thread(
                        append_skeleton_history,
                        {
                            **skeleton_brief_summary(item), "record_id": f"{self.ctx.run_id}:{draft['key']}",
                            "skeleton_id": skeleton["id"], "family": skeleton["family"],
                            "pivot_device": skeleton["assigned_pivot_device"], "region": profile.id,
                        },
                        self.workspace,
                    )
                    draft["history_written"] = True
        return item

    async def write_storyboard(
        self,
        draft: dict[str, Any],
        checkpoint: Callable[[], Awaitable[None]],
    ) -> dict[str, Any]:
        profile = studio_outfit.writing_profile(get_region_profile(draft["region"]), draft)
        item = draft["copy"]
        mode = item.get("pronunciation_mode", self.pronunciation_mode)
        for key in studio_outfit.FIELDS:
            draft.setdefault(key, item.get(key))
        if item.get("skeleton_id") == "FREE":
            return await self._free_storyboard(draft, checkpoint)
        if conflicts := studio_outfit.outfit_issues({
            **item, **{k: draft.get(k) for k in studio_outfit.FIELDS}, "video_prompt": "",
        }):
            raise NarrativeDraftError(conflicts[0])
        # The old shot directions are being replaced and must not veto a corrected script.
        if issue := draft_wording_issue({**item, "video_prompt": ""}):
            raise NarrativeDraftError(issue)
        saved = draft.get("storyboard") or {}
        if issue := spoken_issue({**item, "video_prompt": saved.get("video_prompt", "")}, profile):
            raise NarrativeDraftError(issue)
        if "storyboard" in draft:
            if issue := draft_wording_issue(draft["storyboard"]):
                raise NarrativeDraftError(issue)
            saved_prompt = normalize_storyboard(str(saved.get("video_prompt") or ""))
            if conflicts := studio_outfit.outfit_issues({**draft, "video_prompt": saved_prompt}):
                raise NarrativeDraftError(conflicts[0])
            saved["video_prompt"] = ensure_mandarin_voice(
                saved_prompt, profile, pronunciation_mode=mode, spoken_copy=item.get("copywriting", ""),
            )
            return draft["storyboard"]
        skeleton = dict(draft["skeleton"])
        if draft.get("role_mode"):
            skeleton["role_mode"] = draft["role_mode"]
        skeleton["visualSplit"] = dict(self.library["visualSplit"], **skeleton.get("visualSplit", {}))
        seed = sum(ord(c) for c in f"{self.ctx.run_id}:{draft['key']}:{item.get('title', '')}")
        # A regional storefront is sufficient even if the optional shared storefront is empty.
        # Keep image numbering in sync with the actual upload order for this job.
        is_three_ref = self.is_three_ref and "storefront" not in get_region_agent(
            profile.id
        ).pick_scene_references(seed=seed)
        existing_refs = draft.get("showcase_refs") or item.get("showcase_refs")
        if isinstance(existing_refs, list) and existing_refs:
            showcase_refs = [dict(r) for r in existing_refs if isinstance(r, dict) and r.get("path")]
        else:
            showcase_refs = select_showcase_ref_images_200(
                count=2 if seed % 2 == 0 else 3,
                copywriting=str(item.get("copywriting") or combine_skeleton_copy(item)),
                title=str(item.get("title") or ""),
                focus_category=str(item.get("focus_category") or ""),
                seed=seed,
            )
        opening_shot = (
            dict(draft["opening_shot"])
            if isinstance(draft.get("opening_shot"), dict)
            else (
                dict(item["opening_shot"])
                if isinstance(item.get("opening_shot"), dict)
                else pick_opening_shot(seed)
            )
        )
        showroom_beat = (
            dict(draft["showroom_beat"])
            if isinstance(draft.get("showroom_beat"), dict)
            else pick_showroom_beat(seed)
        )
        showroom_elements = (
            [dict(el) for el in draft["showroom_elements"]]
            if isinstance(draft.get("showroom_elements"), list) and draft["showroom_elements"]
            else (
                [dict(el) for el in item["showroom_elements"]]
                if isinstance(item.get("showroom_elements"), list) and item["showroom_elements"]
                else None
            )
        )
        draft["showcase_refs"] = showcase_refs
        draft["opening_shot"] = opening_shot
        draft["showroom_beat"] = showroom_beat
        if showroom_elements:
            draft["showroom_elements"] = showroom_elements
        t0 = time.monotonic()

        def _clean_and_accept_storyboard(result: dict[str, Any]) -> list[str]:
            raw = render_storyboard(
                _clean_window_light_visuals(result.get("video_prompt") or ""),
                duration=int(item["duration"]),
            )
            if not raw:
                return ["video_prompt 不能为空"]
            copy = str(item.get("copywriting") or combine_skeleton_copy(item))
            if conflicts := studio_outfit.outfit_issues({**draft, "video_prompt": raw}):
                return conflicts
            if issue := huahua_speaker_issue(copy, raw):
                return [issue]
            duration = int(item["duration"])
            if issues := validate_shot_dialogue(raw, copy, keep_opening=True):
                return issues
            if issue := storyboard_time_issue(raw, int(item["duration"])):
                return [issue]
            if issue := showroom_fact_issue({"video_prompt": raw}, profile):
                return [issue]
            if issue := mixed_bangle_cabochon_tray_issue(raw):
                return [issue]
            if issue := storyboard_conciseness_issue(raw):
                return [issue]
            if issue := storyboard_voice_and_pacing_issue(raw, duration):
                return [issue]
            if skeleton.get("themeId") not in {"tvc", "drama"}:
                if issue := companion_clone_risk_issue(raw):
                    return [issue]
            raw = pace_spoken_shots(raw, duration)
            result["video_prompt"] = complete_stage2_storyboard_voice(
                bind_bangle_demo(raw, copy, subject=f"{item.get('title', '')} {item.get('focus_category', '')}"),
                profile,
                is_three_ref=False if showcase_refs else is_three_ref,
                model_id=self.model_id, pronunciation_mode=mode,
            )
            return []

        result = await self._stage(
            f"prompt_{draft['key']}",
            f"视频提示词（{profile.name} · {opening_shot['name']}）",
            STAGE2_STORYBOARD_SCHEMA,
            lambda feedback: build_stage2_storyboard_prompt(
                profile=profile, item=item, skeleton=skeleton, model_name=self.model_name, ratio=self.ratio,
                is_three_ref=is_three_ref, revision_feedback=feedback, model_id=self.model_id,
                showcase_refs=showcase_refs, opening_shot=opening_shot, showroom_beat=showroom_beat,
                showroom_elements=showroom_elements,
            ),
            _clean_and_accept_storyboard,
            draft.setdefault("stage2", {}),
            checkpoint,
            outfit=draft,
        )
        _record_draft_timing(draft, "storyboard_sec", time.monotonic() - t0)
        storyboard = {
            "video_prompt": sync_prompt_duration_spec(result["video_prompt"], item["duration"]),
            "storyboard_timeline": calculate_stage2_timeline(item),
            "showcase_refs": showcase_refs,
            "opening_shot": opening_shot,
            "opening_shot_id": opening_shot["id"],
            "opening_shot_name": opening_shot["name"],
            "is_three_ref": is_three_ref,
        }
        draft["storyboard"] = storyboard
        await checkpoint()
        return storyboard


def template_role(skeleton: dict[str, Any], preferred: str) -> str:
    role = skeleton.get("roleMode")
    return role if role in ("host", "visitor") else preferred


def plan_copy_slots(
    library: dict[str, Any], pool: list[dict[str, Any]], region_ids: list[str],
    mode: str, start_index: int | None, workspace: Path, host_share: int,
) -> tuple[list[dict[str, Any]], list[str], int]:
    """Allocate roles and compatible templates before splitting a desktop batch."""
    roles = assign_role_modes(len(region_ids), host_share)
    active = [s for s in pool if s.get("enabled", True)]
    pools = {r: [s for s in active if template_role(s, r) == r] for r in ("host", "visitor")}
    if mode == "sequential" or not all(pools.values()) or pools["host"] == pools["visitor"]:
        # Rotation and an explicitly restricted pool take precedence over the slider.
        picked, cursor = reserve_skeletons_for_batch(library, pool, region_ids, mode, start_index, workspace)
        return picked, [template_role(s, roles[i]) for i, s in enumerate(picked)], cursor

    picked = [{} for _ in region_ids]
    for role, compatible in pools.items():
        indices = [i for i, r in enumerate(roles) if r == role]
        if indices:
            try:
                choices, _ = reserve_skeletons_for_batch(
                    library, compatible, [region_ids[i] for i in indices], mode, None, workspace,
                )
            except ValueError:
                # Small pools may satisfy adjacency only by alternating the two roles.
                choices, cursor = reserve_skeletons_for_batch(library, pool, region_ids, mode, start_index, workspace)
                return choices, [template_role(sk, roles[i]) for i, sk in enumerate(choices)], cursor
            for i, choice in zip(indices, choices, strict=True):
                picked[i] = choice
    return picked, roles, library["nextSequentialIndex"]


def replay_signature(job: dict[str, Any]) -> str:
    """Identify one exact local copy. Provider-managed gray clip numbering can change."""
    from workflows.libtv_reference import clean_prompt

    values = [job.get(k) for k in ("id", "region", "title", "copywriting", "duration")]
    values.append(clean_prompt(str(job.get("video_prompt") or "")))
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def unchanged_replay(state: dict[str, Any], job: dict[str, Any]) -> bool:
    origin = state.get("recreated_from")
    return bool(isinstance(origin, dict) and origin.get("script_sha256") == replay_signature(job))


def ready_copy_issues(job: dict[str, Any]) -> list[str]:
    """Recheck the final text and shots, including manual edits, before rendering."""
    prompt = normalize_storyboard(str(job.get("video_prompt") or ""))
    copy = str(job.get("copywriting") or "")
    duration = int(job.get("duration") or 0)
    if not copy.strip() or not prompt.strip() or not duration:
        return ["请先补全文案、时长与分镜"]
    issues = copy_issues(job, get_region_profile(job["region"]), role_mode=job.get("role_mode"), max_duration=duration)
    issues.extend(studio_outfit.outfit_issues(job))
    if issue := storyboard_time_issue(prompt, duration):
        issues.append(issue)
    if SHOT_STORYBOARD_HEADING_RE.search(prompt):
        issues.extend(validate_shot_dialogue(prompt, copy))
    return list(dict.fromkeys(issues))


async def plan_narrative_batch(
    ctx: ExecutionContext,
    regions: list[str],
    variants: int,
    produce: VideoProducer,
) -> list[tuple[str, list[dict[str, Any]], str]]:
    started = time.monotonic()
    state = ctx.state
    workspace = skeleton_workspace()
    free = bool(state.get("free_copy"))
    library = {} if free else (
        state.get("skeleton_library_snapshot") or await asyncio.to_thread(load_skeleton_library, workspace)
    )
    engine = NarrativeEngine(ctx, library, workspace)
    profiles: list[RegionProfile] = [get_region_profile(region) for region in regions]
    slots = [(region_idx, profile, variant) for region_idx, profile in enumerate(profiles)
             for variant in range(1, variants + 1)]
    checkpoint_lock = asyncio.Lock()
    if variants > 1:
        state["copy_group_id"] = state.get("copy_group_id") or ctx.run_id

    async def checkpoint() -> None:
        async with checkpoint_lock:
            await ctx.store.update_run(
                ctx.run_id, status=RunStatus.RUNNING, current_node="draft_and_gate_regions",
                state=state, budget=ctx.budget,
            )
            await ctx.store.emit_trace(ctx.run_id, "plan_progress", node_name="draft_and_gate_regions")

    if free and "skeleton_drafts" not in state:
        state["skeleton_drafts"] = [
            {"key": f"r{i + 1}_v{v}", "skeleton": free_copy.skeleton(), "region": profile.name,
             "variant": v, "region_index": i, "role_mode": None,
             "local_context": (state.get("local_contexts") or {}).get(regions[i])}
            for i, profile, v in slots
        ]
        await checkpoint()
    if "skeleton_drafts" not in state:
        mode = normalize_skeleton_mode(state.get("skeleton_mode") or library["mode"])
        pool = state.get("skeleton_pool")
        start_index = state.get("skeleton_start_index")
        task_skeleton = state.get("task_skeleton")
        region_ids = [profile.id for _, profile, _ in slots]
        if task_skeleton:
            picked, next_index = [task_skeleton], library["nextSequentialIndex"]
            role_modes = [state.get("task_role_mode") or template_role(task_skeleton, "visitor")]
        else:
            picked, role_modes, next_index = await asyncio.to_thread(
                plan_copy_slots, library, library["skeletons"] if pool is None else pool,
                region_ids, mode, start_index, workspace, clamp_host_share_tenths(state.get("host_share_tenths")),
            )
        if len(picked) != len(slots):
            raise NarrativeDraftError("内容模板库没有启用项，请先启用至少一套模板")
        state["skeleton_mode"] = mode
        state["skeleton_library_snapshot"] = library
        if mode == "sequential":
            state["skeleton_next_index"] = next_index
        pinned_opening = state.get("task_opening_shot")
        if isinstance(pinned_opening, dict) and pinned_opening.get("id") and len(slots) == 1:
            opening_shots = [dict(pinned_opening)]
        else:
            opening_shots = assign_opening_shots(len(slots))
        pinned_beat = state.get("task_showroom_beat")
        if isinstance(pinned_beat, dict) and pinned_beat.get("id") and len(slots) == 1:
            showroom_beats = [dict(pinned_beat)]
        else:
            showroom_beats = assign_showroom_beats(len(slots))
        pinned_elements = state.get("task_showroom_elements")
        if isinstance(pinned_elements, list) and pinned_elements and len(slots) == 1:
            showroom_element_sets = [[dict(el) for el in pinned_elements]]
        else:
            showroom_element_sets = assign_showroom_element_sets(len(slots), pick_count=3)
        draft_records: list[dict[str, Any]] = []
        for (region_idx, profile, variant), skeleton, role_mode, opening_shot, showroom_beat, showroom_elements in zip(
            slots, picked, role_modes, opening_shots, showroom_beats, showroom_element_sets, strict=True
        ):
            sk_copy = dict(skeleton)
            sk_copy["role_mode"] = role_mode
            if engine.duration <= 16:
                sk_copy["fast_15s"] = True
            draft_records.append(
                {
                    "key": f"r{region_idx + 1}_v{variant}",
                    "skeleton": sk_copy,
                    "region": profile.name,
                    "variant": variant,
                    "region_index": region_idx,
                    "role_mode": role_mode,
                    "opening_shot": opening_shot,
                    "showroom_beat": showroom_beat,
                    "showroom_elements": showroom_elements,
                }
            )
        state["skeleton_drafts"] = draft_records
        await checkpoint()

    drafts = state["skeleton_drafts"]
    outfits = studio_outfit.plan_outfits(state, regions, variants)
    for draft in drafts:
        if draft["key"] in outfits and not draft.get("outfit_path"):
            draft.update(outfits[draft["key"]])
    if outfits:
        await checkpoint()

    async def run_draft(draft: dict[str, Any]) -> None:
        await engine.write_copy(draft, [], checkpoint)
        await engine.write_storyboard(draft, checkpoint)

    wave_cap = MAX_NARRATIVE_WAVE_CONCURRENCY
    router = getattr(ctx.executor, "router", None)
    if router is not None and hasattr(router, "get_status"):
        prov_meta = (router.get_status().get("providers") or {}).get(engine.provider)
        if isinstance(prov_meta, dict) and prov_meta.get("limit"):
            wave_cap = max(1, min(wave_cap, int(prov_meta["limit"])))

    pending_drafts = [draft for draft in drafts if "storyboard" not in draft and not draft.get("draft_error")]
    waves = plan_balanced_waves(pending_drafts, max_per_wave=wave_cap)
    first_exc: BaseException | None = None
    try:
        async with asyncio.TaskGroup() as group:
            if state.get("plan_only") and not state.get("require_approval"):
                active_video_batches[ctx.run_id] = ParallelVideoProduction(
                    ctx, group, produce, checkpoint, planning=True,
                )
            for wave_idx, wave in enumerate(waves, start=1):
                if len(waves) > 1:
                    await ctx.store.emit_trace(
                        ctx.run_id,
                        "studio_stage",
                        node_name="draft_and_gate_regions",
                        detail={
                            "message": (
                                f"共 {len(pending_drafts)} 条任务，均衡分 {len(waves)} 轮并发执行"
                                f"（第 {wave_idx}/{len(waves)} 轮 · {len(wave)} 条）"
                            )
                        },
                    )
                outcomes = await asyncio.gather(*(run_draft(draft) for draft in wave), return_exceptions=True)
                for draft, outcome in zip(wave, outcomes, strict=True):
                    if isinstance(outcome, BaseException):
                        draft["draft_error"] = str(outcome)
                        if first_exc is None:
                            first_exc = outcome
                if any(draft.get("draft_error") for draft in wave):
                    await checkpoint()
            state["plan_elapsed_sec"] = round(time.monotonic() - started, 2)
    finally:
        active_video_batches.pop(ctx.run_id, None)

    succeeded_count = sum(
        1 for draft in drafts if "copy" in draft and "storyboard" in draft and not draft.get("draft_error")
    )
    if succeeded_count == 0 and not (free and any(d.get("copy") for d in drafts)):
        if first_exc is not None:
            raise first_exc
        first_err = next((str(draft["draft_error"]) for draft in drafts if draft.get("draft_error")), "")
        if first_err:
            raise NarrativeDraftError(first_err)

    buckets: list[list[dict[str, Any]]] = [[] for _ in regions]
    for draft in drafts:
        timings = dict(draft.get("timings") or {})
        if draft.get("draft_error") or "copy" not in draft or "storyboard" not in draft:
            skeleton = draft["skeleton"]
            topic = draft.get("topic") or {}
            copy_part = draft.get("copy") or {}
            err_msg = str(draft.get("draft_error") or "文案或分镜未完成")
            item_payload = {
                **{k: topic[k] for k in ("topic_plan", "topic_summary", "local_context") if k in topic},
                **copy_part,
                "job_id": narrative_job_id(ctx.run_id, draft),
                "region": draft["region"],
                "variant": draft["variant"],
                "title": str(copy_part.get("title") or topic.get("title") or f"{draft['region']} #{draft['variant']}"),
                "creative_brief": copy_part.get("creative_brief") or topic.get("creative_brief") or {},
                "hook": str(copy_part.get("hook") or ""),
                "copywriting": str(copy_part.get("copywriting") or ""),
                "video_prompt": "",
                "skeleton_id": skeleton["id"],
                "skeleton_name": skeleton["name"],
                "skeleton_short_tag": skeleton.get("shortTag"),
                "skeleton_family": skeleton.get("family"),
                "pivot_device": skeleton.get("assigned_pivot_device"),
                "focus_category": skeleton.get("focus_category"),
                "role_mode": draft.get("role_mode", "visitor"),
                "skeleton_snapshot": skeleton,
                "market_fit_note": skeleton.get("market_fit_note"),
                "draft_failed": True,
                "error": err_msg,
            }
        else:
            item_payload = {
                **draft["copy"], **draft["storyboard"], "job_id": narrative_job_id(ctx.run_id, draft),
            }
        if timings:
            item_payload["stage_timings"] = timings
            if timings.get("total_sec") is not None:
                item_payload["copy_elapsed_sec"] = timings["total_sec"]
        item_payload.update({k: draft.get(k) for k in studio_outfit.FIELDS})
        buckets[draft["region_index"]].append(item_payload)
    # The completed draft and timeline now travel with the normal persisted jobs.
    return [
        (profile.name, items, "自由文案 · 已核对逐镜台词和时长" if free else "多体裁口播与 2.1 分镜均通过门禁")
        for i, (profile, items) in enumerate(zip(profiles, buckets, strict=True))
    ]
