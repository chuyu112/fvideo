"""拾花集 narrative planning outside the frozen workflow kernel."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from weakref import WeakValueDictionary

from kernel.graph import ExecutionContext
from kernel.models import CapabilityRequest, CapabilityType, RunStatus
from plugins.custom.libtv_cli import DEFAULT_VIDEO_MODEL_ID, LIBTV_MODELS, normalize_ratio
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    NARRATIVE_COPY_SCHEMA,
    NARRATIVE_TOPIC_SCHEMA,
    STAGE2_STORYBOARD_SCHEMA,
    RegionProfile,
    append_skeleton_history,
    build_narrative_topic_prompt,
    build_stage1_copywriter_prompt,
    build_stage2_storyboard_prompt,
    calculate_stage2_timeline,
    combine_skeleton_copy,
    estimate_copywriting_duration_sec,
    get_region_profile,
    load_recent_skeleton_history,
    load_skeleton_library,
    normalize_skeleton_mode,
    reserve_skeletons_for_batch,
    resolve_llm_route,
    skeleton_brief_summary,
    skeleton_workspace,
    sync_prompt_duration_spec,
    validate_narrative_topic,
    validate_stage1_copy,
    validate_stage2_storyboard,
)

SKELETON_JOB_FIELDS = (
    "skeleton_id", "skeleton_name", "skeleton_short_tag", "skeleton_family", "pivot_device", "focus_category",
    "narrative_mode", "creative_brief", "guest_copy", "pivot_line", "spokesperson_copy", "cta_keyword",
    "storyboard_timeline", "skeleton_snapshot", "market_fit_note",
)
_history_locks: WeakValueDictionary[tuple[Path, str], asyncio.Lock] = WeakValueDictionary()


class NarrativeDraftError(RuntimeError):
    """A narrative stage exhausted its allowed attempts."""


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
        skeleton = draft["skeleton"]
        brief = topic.get("creative_brief") or {}
        if storyboard:
            stage, detail = "prompt_ready", "提示词已就绪，等待本批完成"
        elif copy:
            stage, detail = "copy_ready", "文案已就绪，等待生成提示词"
        else:
            stage, detail = "topic_ready", "选题已就绪，等待生成文案"
        index = int(draft["region_index"]) * variants + int(draft["variant"])
        jobs.append({
            "id": narrative_job_id(run_id, draft), "index": index,
            "region": draft["region"], "variant": draft["variant"], "title": topic["title"],
            "creative_brief": brief, "duration": copy.get("duration"),
            "topic_summary": " · ".join(str(brief[key]) for key in ("scene", "trigger") if brief.get(key)),
            "hook": copy.get("hook", ""), "copywriting": copy.get("copywriting", ""),
            "video_prompt": storyboard.get("video_prompt", ""), "status": "drafting", "adk_stage": stage,
            "detail": "批次已停止，已保存阶段结果" if stopped else detail, "progress": 0, "cached": False,
            "skeleton_id": skeleton["id"], "skeleton_name": skeleton["name"],
            "skeleton_short_tag": skeleton.get("shortTag"), "skeleton_family": skeleton.get("family"),
        })
    return jobs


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
            payload = {"prompt": prompt(feedback)}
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
                        idempotent=True,
                        timeout_sec=3600,
                    ),
                    self.ctx.budget,
                )
                if result.status != "completed":
                    raise ValueError("模型未返回有效结果")
                item = dict(result.data)
                issues = validate(item)
                if not issues:
                    return item
                feedback = "；".join(issues)
            except (RuntimeError, ValueError) as exc:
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
            return draft["topic"]
        if "copy" in draft:
            # Older checkpoints already persisted both the topic and the copy together.
            copy = draft["copy"]
            topic = {key: copy[key] for key in NARRATIVE_TOPIC_SCHEMA["required"]}
        else:
            skeleton = draft["skeleton"]
            profile = get_region_profile(draft["region"])
            recent = await asyncio.to_thread(load_recent_skeleton_history, skeleton["id"], workspace_dir=self.workspace)
            topic = await self._stage(
                f"topic_{draft['key']}", f"选题（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
                NARRATIVE_TOPIC_SCHEMA,
                lambda feedback: build_narrative_topic_prompt(
                    profile=profile, skeleton=skeleton, library_meta=self.library, recent_history=recent,
                    batch_used_briefs=batch_used_briefs, brand_brief=self.brand_brief, revision_feedback=feedback,
                ),
                lambda item: validate_narrative_topic(
                    item, profile, skeleton, recent_history=recent, batch_used_briefs=batch_used_briefs,
                ),
                draft.setdefault("topic_attempt", {}), checkpoint,
            )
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
        lock = _history_locks.setdefault((self.workspace.resolve(), skeleton["id"]), asyncio.Lock())
        async with lock:
            if "copy" not in draft:
                topic = draft["topic"]
                recent = await asyncio.to_thread(
                    load_recent_skeleton_history, skeleton["id"], workspace_dir=self.workspace,
                )
                recent_openings = [{"opening_first16": row.get("opening_first16")} for row in recent]
                batch_openings = [{"opening_first16": row.get("opening_first16")} for row in batch_used_briefs]
                item = await self._stage(
                    f"copy_{draft['key']}",
                    f"口播文案（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
                    NARRATIVE_COPY_SCHEMA,
                    lambda feedback: build_stage1_copywriter_prompt(
                        profile=profile, skeleton=skeleton, library_meta=self.library, recent_history=recent,
                        batch_used_briefs=batch_used_briefs, duration=self.duration,
                        auto_duration=self.auto_duration, min_duration=self.min_duration,
                        brand_brief=self.brand_brief, revision_feedback=feedback, topic=topic,
                    ),
                    lambda item: validate_stage1_copy(
                        {**item, **topic}, profile, skeleton, self.library,
                        recent_history=recent_openings, batch_used_briefs=batch_openings,
                        duration=self.duration, auto_duration=self.auto_duration, min_duration=self.min_duration,
                    ),
                    draft.setdefault("stage1", {}),
                    checkpoint,
                )
                item.update(topic)
                item["copywriting"] = combine_skeleton_copy(item)
                item["duration"] = (
                    estimate_copywriting_duration_sec(
                        item["copywriting"], min_duration=self.min_duration, max_duration=self.duration,
                    )
                    if self.auto_duration else self.duration
                )
                item.update(
                    skeleton_id=skeleton["id"], skeleton_name=skeleton["name"],
                    skeleton_short_tag=skeleton["shortTag"], skeleton_family=skeleton["family"],
                    pivot_device=skeleton["assigned_pivot_device"], focus_category=skeleton.get("focus_category"),
                    narrative_mode=skeleton.get("assigned_narrative_mode", "guest_then_spokesperson"),
                    skeleton_snapshot=skeleton, market_fit_note=skeleton.get("market_fit_note"),
                    region=profile.name, variant=draft["variant"],
                )
                draft["copy"] = item
                await checkpoint()

            item = draft["copy"]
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
        if "storyboard" in draft:
            return draft["storyboard"]
        item = draft["copy"]
        profile = get_region_profile(draft["region"])
        skeleton = dict(draft["skeleton"])
        skeleton["visualSplit"] = dict(self.library["visualSplit"], **skeleton.get("visualSplit", {}))
        result = await self._stage(
            f"prompt_{draft['key']}",
            f"视频提示词（{profile.name} · {skeleton['id']}·{skeleton['shortTag']}）",
            STAGE2_STORYBOARD_SCHEMA,
            lambda feedback: build_stage2_storyboard_prompt(
                profile=profile, item=item, skeleton=skeleton, model_name=self.model_name, ratio=self.ratio,
                is_three_ref=self.is_three_ref, revision_feedback=feedback, model_id=self.model_id,
            ),
            lambda result: validate_stage2_storyboard(
                str(result.get("video_prompt") or ""), item, profile, is_three_ref=self.is_three_ref,
                model_id=self.model_id,
            ),
            draft.setdefault("stage2", {}),
            checkpoint,
        )
        storyboard = {
            "video_prompt": sync_prompt_duration_spec(result["video_prompt"], item["duration"]),
            "storyboard_timeline": calculate_stage2_timeline(item),
        }
        draft["storyboard"] = storyboard
        await checkpoint()
        return storyboard


async def plan_narrative_batch(
    ctx: ExecutionContext,
    regions: list[str],
    variants: int,
    direct_items: dict[int, dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]], str]]:
    state = ctx.state
    workspace = skeleton_workspace()
    library = state.get("skeleton_library_snapshot") or await asyncio.to_thread(load_skeleton_library, workspace)
    engine = NarrativeEngine(ctx, library, workspace)
    profiles: list[RegionProfile] = [get_region_profile(region) for region in regions]
    slots = [(region_idx, profile, variant) for region_idx, profile in enumerate(profiles)
             if region_idx not in direct_items for variant in range(1, variants + 1)]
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
        picked, next_index = await asyncio.to_thread(
            reserve_skeletons_for_batch, library, library["skeletons"] if pool is None else pool,
            [profile.id for _, profile, _ in slots], mode, start_index, workspace,
        )
        if len(picked) != len(slots):
            raise NarrativeDraftError("叙事骨架库没有启用项，请先启用至少一套")
        state["skeleton_mode"] = mode
        state["skeleton_library_snapshot"] = library
        if mode == "sequential":
            state["skeleton_next_index"] = next_index
        state["skeleton_drafts"] = [
            {"key": f"r{region_idx + 1}_v{variant}", "skeleton": skeleton, "region": profile.name,
             "variant": variant, "region_index": region_idx}
            for (region_idx, profile, variant), skeleton in zip(slots, picked, strict=True)
        ]
        await checkpoint()

    drafts = state["skeleton_drafts"]
    batch_topics: list[dict[str, Any]] = []
    for draft in drafts:
        topic = await engine.select_topic(draft, batch_topics, checkpoint)
        batch_topics.append(skeleton_brief_summary(topic))

    batch_briefs: list[dict[str, Any]] = []
    for draft in drafts:
        item = await engine.write_copy(draft, batch_briefs, checkpoint)
        batch_briefs.append(skeleton_brief_summary(item))
    sem = asyncio.Semaphore(3)

    async def storyboard(draft: dict[str, Any]) -> None:
        async with sem:
            await engine.write_storyboard(draft, checkpoint)

    outcomes = await asyncio.gather(*(storyboard(draft) for draft in drafts), return_exceptions=True)
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
    buckets = [[direct_items[i]] if i in direct_items else [] for i in range(len(regions))]
    for draft in drafts:
        buckets[draft["region_index"]].append({
            **draft["copy"], **draft["storyboard"], "job_id": narrative_job_id(ctx.run_id, draft),
        })
    # The completed draft and timeline now travel with the normal persisted jobs.
    return [
        (profile.name, items, "零模型调用 · 台湾终版母版" if i in direct_items else "前客后代口播与 2.1 分镜均通过门禁")
        for i, (profile, items) in enumerate(zip(profiles, buckets, strict=True))
    ]
