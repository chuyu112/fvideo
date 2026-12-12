"""拾花集 narrative planning outside the frozen workflow kernel."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from weakref import WeakValueDictionary

from kernel.graph import ExecutionContext
from kernel.models import CapabilityRequest, CapabilityType, RunStatus
from plugins.custom.libtv_cli import DEFAULT_VIDEO_MODEL_ID, LIBTV_MODELS, normalize_ratio
from showroom_copy.wording import draft_wording_issue
from workflows.clean_script_engine import (
    assign_fast_15s_flags,
    assign_opening_shots,
    assign_role_modes,
    assign_showroom_beats,
    assign_showroom_element_sets,
    clamp_host_share_tenths,
    pick_opening_shot,
    pick_showroom_beat,
    select_showcase_ref_images_200,
)
from workflows.region_agents import get_region_agent
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    MIN_AD_DURATION_SEC,
    NARRATIVE_COPY_SCHEMA,
    NARRATIVE_TOPIC_SCHEMA,
    STAGE1_COPY_SCHEMA,
    STAGE2_STORYBOARD_SCHEMA,
    RegionProfile,
    append_skeleton_history,
    build_narrative_topic_prompt,
    build_stage1_copywriter_prompt,
    build_stage2_storyboard_prompt,
    calculate_stage2_timeline,
    combine_skeleton_copy,
    complete_stage2_storyboard_voice,
    estimate_copywriting_duration_sec,
    get_ad_format_spec,
    get_region_profile,
    huahua_speaker_issue,
    get_skeleton_ad_format,
    load_recent_skeleton_history,
    load_skeleton_library,
    normalize_skeleton_mode,
    reserve_skeletons_for_batch,
    resolve_effective_min_duration,
    resolve_llm_route,
    sanitize_stage1_copy,
    skeleton_brief_summary,
    skeleton_workspace,
    sync_prompt_duration_spec,
    validate_narrative_topic,
    validate_shot_dialogue,
)

SKELETON_JOB_FIELDS = (
    "skeleton_id", "skeleton_name", "skeleton_short_tag", "skeleton_family", "ad_format", "ad_format_name",
    "act2_proof_id", "act2_proof_name", "act2_proof_family",
    "pivot_device", "focus_category", "narrative_mode", "role_mode",
    "opening_shot_id", "opening_shot_name", "opening_shot", "showcase_refs", "is_three_ref",
    "creative_brief", "guest_copy", "pivot_line",
    "spokesperson_copy", "cta_keyword", "english_copywriting",
    "storyboard_timeline", "skeleton_snapshot", "market_fit_note",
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
        if not topic:
            continue
        storyboard = draft.get("storyboard") or {}
        draft_error = draft.get("draft_error")
        if stopped and not storyboard:
            attempt = draft.get("stage2" if copy else "stage1") or {}
            draft_error = draft_error or attempt.get("feedback")
        skeleton = draft["skeleton"]
        brief = topic.get("creative_brief") or {}
        timings = draft.get("timings") or {}
        breakdown = format_stage_timings(timings)
        total_txt = format_elapsed_sec(timings.get("total_sec"))
        if storyboard:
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
        metadata = {**copy, **storyboard}
        jobs.append({
            **{key: metadata[key] for key in SKELETON_JOB_FIELDS if key in metadata},
            "id": job_id, "index": index,
            "region": draft["region"], "variant": state.get("task_variant") or draft["variant"], "title": topic["title"],
            "creative_brief": brief, "duration": copy.get("duration"),
            "topic_summary": " · ".join(str(brief[key]) for key in ("scene", "trigger") if brief.get(key)),
            "hook": copy.get("hook", ""), "copywriting": copy.get("copywriting", ""),
            "video_prompt": storyboard.get("video_prompt", ""),
            "status": ("planned" if storyboard else "failed") if stopped else "drafting",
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
            raise ValueError("两阶段分镜至少需要四秒，包含末尾两秒静止定格")
        self.min_duration = max(4, floor, min(self.duration, int(state.get("min_duration") or floor)))
        self.auto_duration = bool(state.get("auto_duration", True))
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
    ) -> dict[str, Any]:
        while int(attempt_state.get("failures", 0)) < 2:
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
                if issue := draft_wording_issue(item):
                    issues.append(issue)
                if not issues:
                    return item
                feedback = "；".join(issues)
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
            profile = get_region_profile(draft["region"])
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
                draft.setdefault("topic_attempt", {}), checkpoint,
            )
            _record_draft_timing(draft, "topic_sec", time.monotonic() - t0)
        draft["topic"] = topic
        await checkpoint()
        return topic

    async def write_copy(
        self,
        draft: dict[str, Any],
        batch_used_briefs: list[dict[str, Any]],
        checkpoint: Callable[[], Awaitable[None]],
    ) -> dict[str, Any]:
        skeleton = draft["skeleton"]
        profile = get_region_profile(draft["region"])
        if "copy" not in draft:
            topic = draft.get("topic")
            recent = await asyncio.to_thread(
                load_recent_skeleton_history, skeleton["id"], workspace_dir=self.workspace,
            )
            t0 = time.monotonic()
            draft_seed = sum(ord(ch) for ch in f"{self.ctx.run_id}:{draft['key']}:{profile.id}:{skeleton.get('id', '')}")
            if topic is None:
                # Two-step path. Check narration, speaker and shared wording before saving.
                def _clean_and_accept_stage1(candidate: dict[str, Any]) -> list[str]:
                    candidate.update(sanitize_stage1_copy(candidate, profile))
                    if not all(str(candidate.get(f) or "").strip() for f in ("guest_copy", "pivot_line", "spokesperson_copy")):
                        return ["三段口播（guest_copy / pivot_line / spokesperson_copy）均须有内容"]
                    if issue := huahua_speaker_issue(combine_skeleton_copy(candidate)):
                        return [issue]
                    return []

                item = await self._stage(
                    f"copy_{draft['key']}",
                    f"口播文案（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
                    STAGE1_COPY_SCHEMA,
                    lambda feedback: build_stage1_copywriter_prompt(
                        profile=profile, skeleton=skeleton, library_meta=self.library, recent_history=recent,
                        batch_used_briefs=batch_used_briefs, duration=self.duration,
                        auto_duration=self.auto_duration, min_duration=self.min_duration,
                        brand_brief=self.brand_brief, revision_feedback=feedback, topic=None,
                        showroom_beat=draft.get("showroom_beat"),
                        showroom_elements=draft.get("showroom_elements"),
                        corpus_seed=draft_seed,
                    ),
                    _clean_and_accept_stage1,
                    draft.setdefault("stage1", {}),
                    checkpoint,
                )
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
                draft["topic"] = {key: item[key] for key in NARRATIVE_TOPIC_SCHEMA["required"]}
            else:
                def _clean_and_accept_stage1_legacy(candidate: dict[str, Any]) -> list[str]:
                    merged = sanitize_stage1_copy({**candidate, **topic}, profile)
                    candidate.update({k: v for k, v in merged.items() if k in candidate or k in ("copywriting", "hook")})
                    if not all(str(merged.get(f) or "").strip() for f in ("guest_copy", "pivot_line", "spokesperson_copy")):
                        return ["三段口播（guest_copy / pivot_line / spokesperson_copy）均须有内容"]
                    if issue := huahua_speaker_issue(combine_skeleton_copy(merged)):
                        return [issue]
                    return []

                item = await self._stage(
                    f"copy_{draft['key']}",
                    f"口播文案（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
                    NARRATIVE_COPY_SCHEMA,
                    lambda feedback: build_stage1_copywriter_prompt(
                        profile=profile, skeleton=skeleton, library_meta=self.library, recent_history=recent,
                        batch_used_briefs=batch_used_briefs, duration=self.duration,
                        auto_duration=self.auto_duration, min_duration=self.min_duration,
                        brand_brief=self.brand_brief, revision_feedback=feedback, topic=topic,
                        showroom_beat=draft.get("showroom_beat"),
                        showroom_elements=draft.get("showroom_elements"),
                        corpus_seed=draft_seed,
                    ),
                    _clean_and_accept_stage1_legacy,
                    draft.setdefault("stage1", {}),
                    checkpoint,
                )
                item.update(topic)
            _record_draft_timing(draft, "copy_sec", time.monotonic() - t0)
            item["copywriting"] = combine_skeleton_copy(item)
            is_fast_15s = bool(skeleton.get("fast_15s")) or self.duration <= 16
            eff_max_duration = min(self.duration, 18) if (is_fast_15s and self.auto_duration) else self.duration
            effective_min_duration = resolve_effective_min_duration(
                min_duration=self.min_duration,
                max_duration=eff_max_duration,
                auto_duration=self.auto_duration,
                is_fast_15s=is_fast_15s,
            )
            item["duration"] = (
                estimate_copywriting_duration_sec(
                    item["copywriting"], min_duration=effective_min_duration, max_duration=eff_max_duration,
                )
                if self.auto_duration else self.duration
            )
            ad_format = get_skeleton_ad_format(skeleton)
            act2_proof = skeleton.get("assigned_act2_proof") or {}
            role_mode = str(draft.get("role_mode") or skeleton.get("role_mode") or (
                "host" if skeleton.get("assigned_narrative_mode") == "direct_online" else "visitor"
            ))
            item.update(
                skeleton_id=skeleton["id"], skeleton_name=skeleton["name"],
                skeleton_short_tag=skeleton["shortTag"], skeleton_family=skeleton["family"],
                ad_format=ad_format, ad_format_name=get_ad_format_spec(skeleton)["name"],
                act2_proof_id=act2_proof.get("id"), act2_proof_name=act2_proof.get("name"),
                act2_proof_family=act2_proof.get("family"),
                pivot_device=skeleton["assigned_pivot_device"], focus_category=skeleton.get("focus_category"),
                narrative_mode="direct_online" if role_mode == "host" else "guest_then_spokesperson",
                role_mode=role_mode,
                showroom_elements=draft.get("showroom_elements"),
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
        item = draft["copy"]
        if issue := draft_wording_issue(item):
            raise NarrativeDraftError(issue)
        if "storyboard" in draft:
            if issue := draft_wording_issue(draft["storyboard"]):
                raise NarrativeDraftError(issue)
            return draft["storyboard"]
        profile = get_region_profile(draft["region"])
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
                copywriting=str(item.get("copywriting") or ""),
                title=str(item.get("title") or ""),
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
            raw = str(result.get("video_prompt") or "").strip()
            if not raw:
                return ["video_prompt 不能为空"]
            copy = str(item.get("copywriting") or combine_skeleton_copy(item))
            if issue := huahua_speaker_issue(copy, raw):
                return [issue]
            if issues := validate_shot_dialogue(raw, copy):
                return issues
            result["video_prompt"] = complete_stage2_storyboard_voice(
                raw,
                profile,
                is_three_ref=False if showcase_refs else is_three_ref,
                model_id=self.model_id,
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


async def plan_narrative_batch(
    ctx: ExecutionContext,
    regions: list[str],
    variants: int,
    produce: VideoProducer,
) -> list[tuple[str, list[dict[str, Any]], str]]:
    started = time.monotonic()
    state = ctx.state
    workspace = skeleton_workspace()
    library = state.get("skeleton_library_snapshot") or await asyncio.to_thread(load_skeleton_library, workspace)
    engine = NarrativeEngine(ctx, library, workspace)
    profiles: list[RegionProfile] = [get_region_profile(region) for region in regions]
    slots = [(region_idx, profile, variant) for region_idx, profile in enumerate(profiles)
             for variant in range(1, variants + 1)]
    checkpoint_lock = asyncio.Lock()

    async def checkpoint() -> None:
        async with checkpoint_lock:
            await ctx.store.update_run(
                ctx.run_id, status=RunStatus.RUNNING, current_node="draft_and_gate_regions",
                state=state, budget=ctx.budget,
            )
            await ctx.store.emit_trace(ctx.run_id, "plan_progress", node_name="draft_and_gate_regions")

    if "skeleton_drafts" not in state:
        mode = normalize_skeleton_mode(state.get("skeleton_mode") or library["mode"])
        pool = state.get("skeleton_pool")
        start_index = state.get("skeleton_start_index")
        task_skeleton = state.get("task_skeleton")
        host_share = clamp_host_share_tenths(state.get("host_share_tenths"))
        pinned_role = str(state.get("task_role_mode") or "").strip()
        if pinned_role in {"host", "visitor"} and len(slots) == 1:
            role_modes = [pinned_role]
        else:
            role_modes = assign_role_modes(len(slots), host_share)
        if task_skeleton:
            picked, next_index = [task_skeleton], library["nextSequentialIndex"]
        else:
            active_pool = [s for s in (library["skeletons"] if pool is None else pool) if s.get("enabled", True)]
            host_pool = [s for s in active_pool if str(s.get("roleMode") or "any") in ("host", "any")]
            visitor_pool = [s for s in active_pool if str(s.get("roleMode") or "any") in ("visitor", "any")]
            has_split_roles = (
                mode == "random"
                and any(s.get("roleMode") == "host" for s in active_pool)
                and any(s.get("roleMode") == "visitor" for s in active_pool)
                and bool(host_pool)
                and bool(visitor_pool)
            )
            if has_split_roles:
                # Honor host/visitor slider ratio strictly by drawing host slots from host/any templates
                # and visitor slots from visitor/any templates (zero role contradiction!).
                host_indices = [i for i, rm in enumerate(role_modes) if rm == "host"]
                visitor_indices = [i for i, rm in enumerate(role_modes) if rm != "host"]
                picked = [None] * len(slots)  # type: ignore[list-item]
                next_index = library["nextSequentialIndex"]
                if host_indices:
                    h_picked, _ = await asyncio.to_thread(
                        reserve_skeletons_for_batch, library, host_pool,
                        [slots[i][1].id for i in host_indices], "random", None, workspace,
                    )
                    for idx, sk in zip(host_indices, h_picked, strict=True):
                        picked[idx] = sk
                if visitor_indices:
                    v_picked, _ = await asyncio.to_thread(
                        reserve_skeletons_for_batch, library, visitor_pool,
                        [slots[i][1].id for i in visitor_indices], "random", None, workspace,
                    )
                    for idx, sk in zip(visitor_indices, v_picked, strict=True):
                        picked[idx] = sk
                picked = [p for p in picked if p is not None]
            else:
                picked, next_index = await asyncio.to_thread(
                    reserve_skeletons_for_batch, library, library["skeletons"] if pool is None else pool,
                    [profile.id for _, profile, _ in slots], mode, start_index, workspace,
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
        single_showroom_mask = [
            str(sk.get("themeId") or "showroom").strip() == "showroom"
            for sk in picked
        ]
        fast_15s_flags = (
            assign_fast_15s_flags(len(slots), eligible_mask=single_showroom_mask)
            if (engine.auto_duration and engine.min_duration <= 16 and engine.duration >= 18)
            else [engine.duration <= 16] * len(slots)
        )
        draft_records: list[dict[str, Any]] = []
        for (region_idx, profile, variant), skeleton, role_mode, opening_shot, showroom_beat, showroom_elements, want_fast_15s in zip(
            slots, picked, role_modes, opening_shots, showroom_beats, showroom_element_sets, fast_15s_flags, strict=True
        ):
            sk_copy = dict(skeleton)
            tpl_role = str(sk_copy.get("roleMode") or "").strip().lower()
            effective_role = tpl_role if tpl_role in {"host", "visitor"} else role_mode
            sk_copy["role_mode"] = effective_role
            sk_copy["assigned_narrative_mode"] = "direct_online" if effective_role == "host" else "guest_then_spokesperson"
            if want_fast_15s:
                sk_copy["fast_15s"] = True
            draft_records.append(
                {
                    "key": f"r{region_idx + 1}_v{variant}",
                    "skeleton": sk_copy,
                    "region": profile.name,
                    "variant": variant,
                    "region_index": region_idx,
                    "role_mode": effective_role,
                    "opening_shot": opening_shot,
                    "showroom_beat": showroom_beat,
                    "showroom_elements": showroom_elements,
                }
            )
        state["skeleton_drafts"] = draft_records
        await checkpoint()

    drafts = state["skeleton_drafts"]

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
                active_video_batches[ctx.run_id] = ParallelVideoProduction(ctx, group, produce, checkpoint, planning=True)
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
    if succeeded_count == 0:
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
                "narrative_mode": skeleton.get("assigned_narrative_mode", "guest_then_spokesperson"),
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
        buckets[draft["region_index"]].append(item_payload)
    # The completed draft and timeline now travel with the normal persisted jobs.
    return [
        (profile.name, items, "多体裁口播与 2.1 分镜均通过门禁")
        for i, (profile, items) in enumerate(zip(profiles, buckets, strict=True))
    ]
