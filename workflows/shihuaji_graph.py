"""
Microkernel Workflow D (`shihuaji`): 拾花集珠宝 × 主播花花 2.1 SOP 多地区出海短视频矩阵。

100% decoupled microkernel graph (zero vendor hardcoding, zero Google ADK):
    lock_references (FFmpeg audio probe/trim + SHA-256 lock + structured_facts)
      -> draft_and_gate_regions (concurrent LLM_STRUCTURED + 2-round 2.1 SOP quality loop)
      -> prepare_plan (plan_only stops cleanly here; optional human approval gate before video billing)
      -> produce_videos (flexible 3/4-ref LibTV upload + SHA-256 idempotent VIDEO_GENERATE + FFmpeg gate_check)
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from copy_brain.tracker import register_studio_jobs_silently
from kernel.graph import ExecutionContext, WorkflowGraph
from kernel.models import CapabilityRequest, CapabilityType, NodeOutcome, RunStatus
from plugins.custom.libtv_cli import (
    DEFAULT_ENABLE_SOUND,
    DEFAULT_VIDEO_MODEL_ID,
    DEFAULT_VIDEO_RATIO,
    LIBTV_MODELS,
    MAX_VIDEO_COUNT,
    MIN_VIDEO_COUNT,
    find_libtv_checkpoints,
    normalize_ratio,
    normalize_resolution,
    plan_libtv_count_chunks,
)
from server.libtv_pricing import effective_offer, get_libtv_pricing, settle_credits, video_estimate
from server.studio_settings import load_studio_settings
from showroom_copy.language import contains_kana
from workflows import free_copy, libtv_reference, studio_outfit
from workflows.pronunciation import prepare_prompt_for_video_provider, saved_mode
from workflows.region_agents import get_region_agent
from workflows.shihuaji import (
    SKELETON_JOB_FIELDS,
    ParallelVideoProduction,
    active_video_batches,
    format_elapsed_sec,
    format_stage_timings,
    narrative_job_id,
    plan_narrative_batch,
    ready_copy_issues,
    unchanged_replay,
)
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_WARDROBE_MODE,
    MAX_VARIANTS_PER_REGION,
    MIN_VARIANTS_PER_REGION,
    SINGLE_REGION_SCHEMA,
    _arabic_digits_to_chinese,
    build_fallback_sop_items,
    build_shihuaji_director_prompt,
    detect_prompt_ref_slots,
    ensure_mandarin_voice,
    ensure_storefront_space,
    estimate_copywriting_duration_sec,
    get_region_profile,
    huahua_speaker_issue,
    is_cantonese_profile,
    normalize_prompt_audio_mentions,
    normalize_wardrobe_items,
    normalize_wardrobe_mode,
    resolve_llm_route,
    select_wardrobe_outfits,
    speech_capacity_issue,
    spoken_issue,
    storefront_scene_issue,
    sync_prompt_duration_spec,
    validate_sop_item,
    wrist_accessory_issue,
)
from workflows.task_origin import task_origin
from workflows.studio_delivery import export_deliverables, publish_original
from workflows.studio_subtitles import prepare_subtitles
from workflows.wardrobe_quality import allowed_protagonist, load_ratings

MAX_VARIANTS_PER_LLM_CALL = 2


def _check_japan_speech(report: dict[str, Any], speech: dict[str, Any]) -> None:
    """Keep the original candidate for review. Never request an automatic paid remake."""
    language = str(speech.get("language") or "").lower().split("-")[0]
    text = str(speech.get("text") or "").strip()
    report["detected_speech_language"] = language
    if language == "ja" or contains_kana(text):
        issue = "检测到疑似日语口播，日本市场须说中文普通话，请试听原片核对"
    elif language and language not in {"zh", "cmn"} and text:
        issue = f"检测到疑似非普通话口播（{language}），请试听原片核对"
    else:
        if not language or not text:
            report["speech_review_needed"] = True
        return
    report["passed"] = False
    report["blocking_issues"] = [*(report.get("blocking_issues") or []), issue]


def _sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_shihuaji_graph() -> WorkflowGraph:
    graph = WorkflowGraph(name="shihuaji", entry_node="lock_references", max_retries=2)

    @graph.node("lock_references")
    async def lock_references(ctx: ExecutionContext) -> NodeOutcome:
        raw_refs: dict[str, str] = dict(ctx.state.get("references") or {})
        wardrobe_mode = normalize_wardrobe_mode(ctx.state.get("wardrobe_mode"))
        wardrobe_items = normalize_wardrobe_items(
            ctx.state.get("protagonist_wardrobe"),
            fallback_protagonist_path=str(raw_refs.get("protagonist") or ""),
            require_existing=True,
        )
        if raw_refs.get("protagonist") and not allowed_protagonist(raw_refs["protagonist"], load_ratings()):
            raw_refs.pop("protagonist")
            ctx.state["references"] = raw_refs
        if wardrobe_items and (
            not str(raw_refs.get("protagonist") or "").strip()
            or not Path(str(raw_refs.get("protagonist") or "")).is_file()
        ):
            raw_refs["protagonist"] = wardrobe_items[0]["path"]
            ctx.state["references"] = raw_refs

        plan_only = bool(ctx.state.get("plan_only", False))
        work_dir = Path(str(ctx.state.get("work_dir") or f"workspace/shihuaji_{ctx.run_id}"))
        work_dir.mkdir(parents=True, exist_ok=True)
        ctx.state["work_dir"] = str(work_dir)
        outputs_dir = Path(str(ctx.state.get("outputs_dir") or (work_dir / "outputs")))
        shared_audio_dir = outputs_dir.parent / "prepared_audio"
        shared_audio_dir.mkdir(parents=True, exist_ok=True)

        slots = [
            ("protagonist", "主人公花花", "image"),
            ("storefront", "门头", "image"),
            ("lobby", "大厅", "image"),
            ("reference_audio", "参考音频", "audio"),
        ]
        resolved: list[dict[str, str]] = []
        missing_labels: list[str] = []

        model_id_for_refs = str(ctx.state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
        if model_id_for_refs not in LIBTV_MODELS:
            model_id_for_refs = DEFAULT_VIDEO_MODEL_ID
        max_ref_audio_sec = float(LIBTV_MODELS[model_id_for_refs].get("max_ref_audio_sec", 29.0))

        for slot, label, kind in slots:
            src = str(raw_refs.get(slot) or "").strip()
            if not src or not Path(src).is_file():
                if plan_only or slot == "storefront":
                    missing_labels.append(label)
                    continue
                raise RuntimeError(f"请先上传并锁定「{label}」参考素材")

            final_src = src
            if kind == "audio":
                trim_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name="lock_references.prepare_audio",
                        payload={
                            "operation": "prepare_reference_audio",
                            "file_path": src,
                            "output_dir": str(shared_audio_dir),
                            "max_sec": max_ref_audio_sec,
                        },
                        input_files=[src],
                        idempotent=True,
                    ),
                    ctx.budget,
                )
                final_src = str(trim_res.data.get("output_path") or src)

            ref_record = {
                "slot": slot,
                "label": label,
                "kind": kind,
                "path": final_src,
                "original_path": src,
                "sha256": await asyncio.to_thread(_sha256_file, final_src),
            }
            resolved.append(ref_record)
            await ctx.store.put_fact("assets.shihuaji_refs", slot, ref_record, run_id=ctx.run_id)

        primary_protagonist_sha = next((r["sha256"] for r in resolved if r["slot"] == "protagonist"), "")
        wardrobe_refs: list[dict[str, str]] = []
        for w_item in wardrobe_items:
            w_sha = await asyncio.to_thread(_sha256_file, w_item["path"])
            w_slot = "protagonist" if w_sha == primary_protagonist_sha else f"protagonist_w_{w_sha[:10]}"
            wardrobe_refs.append({**w_item, "sha256": w_sha, "slot": w_slot})
        ctx.state["wardrobe_refs"] = wardrobe_refs
        ctx.state["wardrobe_mode"] = wardrobe_mode
        if wardrobe_refs:
            await ctx.store.put_fact(
                "assets.shihuaji_refs",
                "protagonist_wardrobe",
                {"mode": wardrobe_mode, "outfits": wardrobe_refs},
                run_id=ctx.run_id,
            )

        ctx.state["locked_refs"] = resolved
        ctx.state["missing_refs"] = missing_labels
        wardrobe_note = (
            f" · 花花衣柜 {len(wardrobe_refs)} 套（{'随机穿搭' if wardrobe_mode == 'random' else '顺序轮换'}）"
            if len(wardrobe_refs) > 1
            else ""
        )
        await ctx.store.emit_trace(
            ctx.run_id,
            "studio_stage",
            node_name="lock_references",
            detail={
                "message": (
                    f"参考素材校验完成（已锁定 {len(resolved)} 份{wardrobe_note}）"
                    if not (plan_only and missing_labels)
                    else f"先看文案模式：暂跳过未上传素材（{', '.join(missing_labels)}）{wardrobe_note}"
                )
            },
        )
        return NodeOutcome(next_node="draft_and_gate_regions")

    @graph.node("draft_and_gate_regions")
    async def draft_and_gate_regions(ctx: ExecutionContext) -> NodeOutcome:
        regions = [str(r).strip() for r in (ctx.state.get("regions") or []) if str(r).strip()]
        if not regions:
            raise RuntimeError("请至少选择 1 个目标地区")

        variants = max(
            MIN_VARIANTS_PER_REGION,
            min(MAX_VARIANTS_PER_REGION, int(ctx.state.get("variants_per_region", 1))),
        )
        duration = int(ctx.state.get("duration", 28))
        auto_duration = bool(ctx.state.get("auto_duration", True))
        model_id = str(ctx.state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
        if model_id not in LIBTV_MODELS:
            model_id = DEFAULT_VIDEO_MODEL_ID
        model_min_dur = int(LIBTV_MODELS[model_id]["min_duration"])
        model_max_dur = int(LIBTV_MODELS[model_id]["max_duration"])
        max_dur_cap = max(model_min_dur, min(model_max_dur, duration))
        raw_min_dur = ctx.state.get("min_duration")
        if raw_min_dur is not None:
            min_dur = max(model_min_dur, min(max_dur_cap, int(raw_min_dur)))
        else:
            min_dur = model_min_dur
        ratio = normalize_ratio(model_id, str(ctx.state.get("ratio") or "9:16"))
        model_name = str(LIBTV_MODELS[model_id]["name"])
        brand_brief = str(ctx.state.get("brand_brief") or "")
        use_fallback = bool(ctx.state.get("use_fallback_planner", False))

        llm_model = str(ctx.state.get("llm_model") or DEFAULT_LLM_MODEL)
        reasoning_effort = str(ctx.state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
        preferred_provider, runtime_model, runtime_effort, llm_label = resolve_llm_route(llm_model, reasoning_effort)
        ctx.state["llm_display"] = llm_label

        if ctx.state.get("free_copy") and not ctx.state.get("local_contexts"):
            ctx.state["local_contexts"] = free_copy.contexts(regions, ctx.state.get("free_copy_place", ""))
        outfits = studio_outfit.plan_outfits(ctx.state, regions, variants)
        draft_sem = asyncio.Semaphore(4)

        async def _draft_single_region(region_name: str, r_idx: int) -> tuple[str, list[dict[str, Any]], str]:
            profile = get_region_profile(region_name)
            if use_fallback:
                items = build_fallback_sop_items(
                    profile,
                    variants,
                    max_dur_cap,
                    ratio,
                    auto_duration=auto_duration,
                    min_duration=min_dur,
                    variant_start=int(ctx.state.get("task_variant") or 1),
                    role_mode=ctx.state.get("task_role_mode") or "visitor",
                )
                return profile.name, items, f"拾花集 2.1 SOP 离线确定性模板通过（共 {len(items)} 条差异化脚本）"

            prior_failure = ctx.state.get("single_stage_error")
            if prior_failure:
                raise RuntimeError(prior_failure)
            variant_chunks = [
                list(range(start, min(start + MAX_VARIANTS_PER_LLM_CALL, variants + 1)))
                for start in range(1, variants + 1, MAX_VARIANTS_PER_LLM_CALL)
            ]

            async def _draft_chunk(c_idx: int, chunk_variants: list[int]) -> tuple[list[dict[str, Any]], str]:
                feedback = ""
                chunk_items: list[dict[str, Any]] = []
                chunk_note = "拾花集 2.1 SOP 质检通过"
                range_label = (
                    f"第 {chunk_variants[0]} 条"
                    if len(chunk_variants) == 1
                    else f"第 {chunk_variants[0]}–{chunk_variants[-1]} 条"
                )
                progress_tag = f"（{range_label}/{variants}）" if variants > 1 else ""

                async with draft_sem:
                    for attempt in range(1, 3):
                        round_hint = "（第 2 轮 SOP 质检精修）" if feedback else ""
                        await ctx.store.emit_trace(
                            ctx.run_id,
                            "studio_stage",
                            node_name=f"draft_r{r_idx}_c{c_idx}",
                            detail={
                                "message": (
                                    f"FMcore 路由 [{llm_label}] 正在按拾花集 2.1 SOP "
                                    f"为【{profile.name}】创作独立活人口播与分镜{progress_tag}{round_hint}…"
                                )
                            },
                        )
                        prompt_text = build_shihuaji_director_prompt(
                            profile=profile,
                            variants=len(chunk_variants),
                            duration=max_dur_cap,
                            ratio=ratio,
                            brand_brief=brand_brief,
                            model_name=model_name,
                            revision_feedback=feedback,
                            variant_numbers=chunk_variants,
                            auto_duration=auto_duration,
                            min_duration=min_dur,
                        )
                        for v in chunk_variants:
                            if outfit := outfits.get(f"r{r_idx}_v{v}"):
                                prompt_text += f"\n第 {v} 条" + studio_outfit.outfit_instruction(outfit)
                        payload: dict[str, Any] = {"prompt": prompt_text}
                        if runtime_model:
                            payload["model"] = runtime_model
                        if runtime_effort:
                            payload["reasoning_effort"] = runtime_effort

                        res = await ctx.executor.execute(
                            CapabilityRequest(
                                capability=CapabilityType.LLM_STRUCTURED,
                                run_id=ctx.run_id,
                                node_name=f"draft_r{r_idx}_c{c_idx}_try{attempt}",
                                payload=payload,
                                output_schema=SINGLE_REGION_SCHEMA,
                                preferred_provider=preferred_provider,
                                allow_fallback=False,
                                idempotent=False,
                                timeout_sec=3600,
                            ),
                            ctx.budget,
                        )
                        items = list(res.data.get("items") or [])
                        if not items:
                            raise RuntimeError(f"模型未返回【{profile.name}】{progress_tag}的有效文案")
                        for i_pos, it in enumerate(items):
                            it["region"] = profile.name
                            if i_pos < len(chunk_variants):
                                it["variant"] = chunk_variants[i_pos]
                            if auto_duration:
                                est_dur = estimate_copywriting_duration_sec(
                                    str(it.get("copywriting") or ""),
                                    min_duration=min_dur,
                                    max_duration=max_dur_cap,
                                )
                                raw_dur = it.get("duration")
                                valid_llm_dur = (
                                    isinstance(raw_dur, int)
                                    and min_dur <= raw_dur <= max_dur_cap
                                    and est_dur <= raw_dur <= est_dur + 2
                                )
                                item_dur = raw_dur if valid_llm_dur else est_dur
                            else:
                                item_dur = max_dur_cap
                            it["duration"] = item_dur
                            it["video_prompt"] = ensure_mandarin_voice(
                                sync_prompt_duration_spec(str(it.get("video_prompt") or ""), item_dur), profile,
                                pronunciation_mode=ctx.state.get("pronunciation_mode", "terms"),
                                spoken_copy=str(it.get("copywriting") or ""),
                            )
                        chunk_items = items[: len(chunk_variants)]

                        issues: list[str] = []
                        if len(items) != len(chunk_variants):
                            issues.append(
                                f"返回 {len(items)} 条，必须输出 {len(chunk_variants)} 条"
                                f"独立版本（variant={chunk_variants}）"
                            )
                        for it in chunk_items:
                            v_num = int(it.get("variant", 1))
                            outfit = outfits.get(f"r{r_idx}_v{v_num}", {})
                            issues.extend(studio_outfit.outfit_issues({**it, **outfit}))
                            issues.extend(
                                validate_sop_item(
                                    it,
                                    v_num,
                                    profile,
                                    int(it.get("duration") or max_dur_cap),
                                    auto_duration=auto_duration,
                                    min_duration=min_dur,
                                    max_duration=max_dur_cap,
                                )
                            )

                        if not issues:
                            canto_gate_tag = " + 地道香港粤语门控" if is_cantonese_profile(profile) else ""
                            chunk_note = (
                                f"拾花集 2.1 SOP 质检通过（{res.provider}｜"
                                f"前3秒地区标识{canto_gate_tag} + 活人口播防电报体 + 翡翠/和田玉隔离 + 3/4参考绑定）"
                            )
                            await ctx.store.emit_trace(
                                ctx.run_id,
                                "studio_stage",
                                node_name=f"gate_r{r_idx}_c{c_idx}",
                                detail={"message": f"【{profile.name}】{progress_tag}{chunk_note}"},
                            )
                            break
                        feedback = "；".join(issues)
                        chunk_note = f"已触发 SOP 质检修订：{feedback}"
                        await ctx.store.emit_trace(
                            ctx.run_id,
                            "studio_stage",
                            node_name=f"gate_r{r_idx}_c{c_idx}",
                            detail={"message": f"【{profile.name}】{progress_tag}FMcore SOP 门控触发精修：{feedback}"},
                        )

                if issues:
                    message = f"【{profile.name}】{progress_tag}两轮文案质检未通过：{feedback}"
                    ctx.state["single_stage_error"] = message
                    raise RuntimeError(message)
                return chunk_items, chunk_note

            chunk_results = await asyncio.gather(
                *[_draft_chunk(c_idx, chunk_vars) for c_idx, chunk_vars in enumerate(variant_chunks, start=1)]
            )
            all_items: list[dict[str, Any]] = []
            notes: list[str] = []
            for c_items, c_note in chunk_results:
                all_items.extend(c_items)
                if c_note and c_note not in notes:
                    notes.append(c_note)
            all_items.sort(key=lambda it: int(it.get("variant", 0)))
            return profile.name, all_items, "；".join(notes[:2]) or "拾花集 2.1 SOP 质检通过"

        plan_t0 = time.monotonic()
        if not use_fallback and ctx.state.get("two_stage_copy", True):
            results = await plan_narrative_batch(ctx, regions, variants, render_videos)
        else:
            results = await asyncio.gather(
                *[_draft_single_region(r, i) for i, r in enumerate(regions, start=1)]
            )
            ctx.state["plan_elapsed_sec"] = round(time.monotonic() - plan_t0, 2)
        for i, (_, items, _) in enumerate(results, 1):
            for v, item in enumerate(items, 1):
                if not item.get("outfit_path"):
                    item.update(outfits.get(f"r{i}_v{v}", {}))
        ctx.state["drafted_regions"] = [
            {"region": rname, "items": items, "quality_notes": qnote}
            for rname, items, qnote in results
        ]
        return NodeOutcome(next_node="prepare_plan")

    @graph.node("prepare_plan")
    async def prepare_plan(ctx: ExecutionContext) -> NodeOutcome:
        plan_only = bool(ctx.state.get("plan_only", False))
        require_approval = bool(ctx.state.get("require_approval", False))
        llm_label = str(ctx.state.get("llm_display") or "Microkernel")
        plan_elapsed_sec = ctx.state.get("plan_elapsed_sec")
        plan_elapsed_txt = format_elapsed_sec(plan_elapsed_sec)

        jobs: list[dict[str, Any]] = []
        idx = 0
        for bucket in ctx.state.get("drafted_regions") or []:
            qnote = str(bucket.get("quality_notes") or "FMcore 2.1 SOP 质检完成")
            rname = str(bucket.get("region") or "")
            for item in bucket.get("items") or []:
                idx += 1
                item_dur = int(item.get("duration") or ctx.state.get("duration", 21))
                stage_timings = item.get("stage_timings")
                copy_elapsed_sec = item.get("copy_elapsed_sec")
                is_draft_failed = bool(item.get("draft_failed"))
                draft_err = str(item.get("error") or "") if is_draft_failed else None
                if is_draft_failed:
                    job_status = "failed"
                    job_detail = f"单条文案未通过（可点重写文案单独重试）：{draft_err}"
                elif plan_only:
                    job_status = "planned"
                    if copy_elapsed_sec is not None:
                        breakdown = format_stage_timings(stage_timings)
                        timing_note = (
                            f"耗时 {format_elapsed_sec(copy_elapsed_sec)}：{breakdown}"
                            if breakdown else f"耗时 {format_elapsed_sec(copy_elapsed_sec)}"
                        )
                        job_detail = f"FMcore 2.1 SOP 文案与分镜已就绪（{llm_label} · {timing_note}）"
                    elif plan_elapsed_txt:
                        job_detail = f"FMcore 2.1 SOP 文案与分镜已就绪（{llm_label} · 整批耗时 {plan_elapsed_txt}）"
                    else:
                        job_detail = f"FMcore 2.1 SOP 文案与分镜已就绪（{llm_label}）"
                else:
                    job_status = "pending"
                    job_detail = "正在提交 LibTV 生视频…"
                if item.get("skeleton_id") == "FREE":
                    job_detail = job_detail.replace("FMcore 2.1 SOP 文案", "自由文案")
                    if is_draft_failed and item.get("copywriting"):
                        job_detail = f"文案已保留，分镜待处理。{draft_err}"
                job_profile = get_region_profile(item.get("region") or rname)
                mode = "off" if is_cantonese_profile(job_profile) else ctx.state.get("pronunciation_mode", "terms")
                prompt = str(item.get("video_prompt") or "")
                if prompt and not is_draft_failed:
                    prompt = ensure_mandarin_voice(
                        prompt, job_profile,
                        pronunciation_mode=mode, spoken_copy=str(item.get("copywriting") or ""),
                        free_copy=item.get("skeleton_id") == "FREE",
                    )
                jobs.append(
                    {
                        **{key: item[key] for key in SKELETON_JOB_FIELDS if key in item},
                        "id": item.get("job_id") or (
                            narrative_job_id(ctx.run_id, {"key": "r1_v1"}) if ctx.state.get("task_index")
                            else f"job_{idx:02d}_{uuid.uuid4().hex[:6]}"
                        ),
                        "index": ctx.state.get("task_index") or idx,
                        "region": item.get("region") or rname,
                        "variant": ctx.state.get("task_variant") or int(item.get("variant", 1)),
                        "duration": item_dur,
                        "title": str(item.get("title") or f"{rname} #{idx}"),
                        "hook": str(item.get("hook") or ""),
                        "copywriting": str(item.get("copywriting") or ""),
                        "english_copywriting": str(item.get("english_copywriting") or ""),
                        "pronunciation_mode": mode,
                        "video_prompt": prompt,
                        "subtitle_zh_path": None,
                        "subtitle_en_path": None,
                        "template_id": item.get("template_id"),
                        "status": job_status,
                        "progress": 0,
                        "cached": False,
                        "detail": job_detail,
                        "copy_elapsed_sec": copy_elapsed_sec,
                        "stage_timings": stage_timings,
                        "output_path": None,
                        "output_paths": [],
                        "task_id": None,
                        "node_id": None,
                        "error": draft_err,
                        "gate_check": None,
                        "adk_stage": "failed" if is_draft_failed else "assembled",
                        "quality_notes": draft_err if is_draft_failed else " · ".join(
                            filter(None, (qnote, item.get("market_fit_note")))
                        ),
                        **{k: item.get(k) for k in studio_outfit.FIELDS},
                    }
                )

        wardrobe_refs = list(ctx.state.get("wardrobe_refs") or [])
        wardrobe_mode = normalize_wardrobe_mode(ctx.state.get("wardrobe_mode") or DEFAULT_WARDROBE_MODE)
        if len(wardrobe_refs) > 1 and jobs:
            mode_zh = "随机穿搭" if wardrobe_mode == "random" else "顺序轮换"
            await ctx.store.emit_trace(
                ctx.run_id,
                "studio_stage",
                node_name="prepare_plan",
                detail={
                    "message": (
                        f"花花衣柜已按「{mode_zh}」为 {len(jobs)} 条视频分配 {len(wardrobe_refs)} 套穿搭"
                    )
                },
            )

        early_jobs = ctx.state.pop("early_video_jobs", {})
        for job in jobs:
            if early := early_jobs.get(job["id"]):
                job.update(early)
            await asyncio.to_thread(prepare_subtitles, job, ctx.state)
        await register_studio_jobs_silently(ctx.run_id, jobs)
        ctx.state["jobs"] = jobs
        ctx.state.pop("skeleton_drafts", None)
        ctx.state.pop("skeleton_library_snapshot", None)
        failed_drafts = [j for j in jobs if j.get("status") == "failed" and not j.get("video_prompt")]
        if failed_drafts:
            ctx.state["last_error"] = f"{len(failed_drafts)} 条文案生成未通过，可点击单条「重写文案」重试"
        if plan_elapsed_txt:
            ok_cnt = len(jobs) - len(failed_drafts)
            stage_msg = (
                f"文案与分镜已就绪（成功 {ok_cnt} 条，{len(failed_drafts)} 条未通过可单独重写"
                f" · 总耗时 {plan_elapsed_txt}）"
                if failed_drafts
                else f"文案与分镜全部就绪（共 {len(jobs)} 条 · 总耗时 {plan_elapsed_txt}）"
            )
            await ctx.store.emit_trace(
                ctx.run_id,
                "studio_stage",
                node_name="prepare_plan",
                detail={
                    "message": stage_msg,
                    "plan_elapsed_sec": plan_elapsed_sec,
                },
            )
        await ctx.store.emit_trace(
            ctx.run_id,
            "plan_ready",
            node_name="prepare_plan",
            detail={"job_count": len(jobs), "plan_only": plan_only, "plan_elapsed_sec": plan_elapsed_sec},
        )

        if plan_only:
            completed = sum(j["status"] == "done" for j in jobs)
            ctx.state["batch_status"] = ("done" if completed == len(jobs) else "partial") if completed else "planned"
            return NodeOutcome(next_node=None)

        if require_approval:
            return NodeOutcome(
                next_node="produce_videos",
                pause_for_approval=True,
                approval_reason=f"确认提交 {len(jobs)} 条拾花集视频至 LibTV 生成（高成本外部调用）",
                approval_payload={
                    "job_count": len(jobs),
                    "model_id": ctx.state.get("model_id", DEFAULT_VIDEO_MODEL_ID),
                    "titles": [j["title"] for j in jobs],
                },
            )
        return NodeOutcome(next_node="produce_videos")

    @graph.node("produce_videos")
    async def produce_videos(ctx: ExecutionContext) -> NodeOutcome:
        jobs = ctx.state.get("jobs") or []
        requested = ctx.state.get("only_job_ids") or [ctx.state.get("only_job_id")]
        target_ids = {str(job_id).strip() for job_id in requested if job_id}
        initial_jobs = [job for job in jobs if not target_ids or job["id"] in target_ids]
        checkpoint_lock = asyncio.Lock()

        async def checkpoint() -> None:
            async with checkpoint_lock:
                await ctx.store.update_run(
                    ctx.run_id, status=RunStatus.RUNNING, current_node="produce_videos",
                    state=ctx.state, budget=ctx.budget,
                )

        try:
            async with asyncio.TaskGroup() as group:
                queue = ParallelVideoProduction(ctx, group, render_videos, checkpoint)
                active_video_batches[ctx.run_id] = queue
                await queue.render(ctx.state, initial_jobs)
        finally:
            active_video_batches.pop(ctx.run_id, None)
        ctx.state.pop("only_job_id", None)
        ctx.state.pop("only_job_ids", None)
        done_n = sum(j["status"] == "done" for j in jobs)
        gate_failures = [
            {
                "job_id": j.get("id"),
                "file_path": fail_item.get("file_path"),
                "blocking_issues": list(fail_item.get("blocking_issues") or []),
            }
            for j in jobs
            for fail_item in (j.get("failed_outputs") or [])
            if isinstance(fail_item, dict)
        ]
        ctx.state["gate_failures"] = gate_failures
        if done_n == len(jobs) and not gate_failures:
            ctx.state["batch_status"] = "done"
        elif done_n:
            ctx.state["batch_status"] = "partial"
        elif any(j["status"] == "failed" for j in jobs):
            ctx.state["batch_status"] = "failed"
        else:
            ctx.state["batch_status"] = "planned"
        return NodeOutcome(next_node=None)

    async def render_videos(
        ctx: ExecutionContext,
        jobs: list[dict[str, Any]],
        checkpoint: Callable[[], Awaitable[None]],
        sem: asyncio.Semaphore,
    ) -> None:
        # Old drafts and resumed runs may bypass Studio. Reject contradictory speech
        # before uploads, even when another job in the project has a checkpoint.
        valid_jobs = []
        for job in jobs:
            if job.get("status") != "done":
                profile = get_region_profile(job["region"])
                if issue := spoken_issue(job, profile):
                    job.update(status="failed", error=issue, detail=issue)
                    continue
                if not job.get("task_id") and not unchanged_replay(ctx.state, job):
                    job["video_prompt"] = ensure_mandarin_voice(
                        str(job.get("video_prompt") or ""), profile, pronunciation_mode=saved_mode(job, ctx.state),
                        spoken_copy=str(job.get("copywriting") or ""),
                        free_copy=job.get("skeleton_id") == "FREE",
                    )
            valid_jobs.append(job)
        if len(valid_jobs) != len(jobs):
            await checkpoint()
        jobs = valid_jobs
        if not jobs:
            return

        work_dir = Path(str(ctx.state.get("work_dir") or f"workspace/shihuaji_{ctx.run_id}"))
        outputs_dir = Path(str(ctx.state.get("outputs_dir") or (work_dir / "outputs")))
        outputs_dir.mkdir(parents=True, exist_ok=True)

        locked_refs: list[dict[str, str]] = list(ctx.state.get("locked_refs") or [])
        refs_by_slot = {r["slot"]: r for r in locked_refs}
        ratings = load_ratings()
        primary = refs_by_slot.get("protagonist")
        if primary and not allowed_protagonist(primary["path"], ratings):
            candidates = normalize_wardrobe_items(ctx.state.get("wardrobe_refs") or ctx.state.get("protagonist_wardrobe"))
            if not candidates:
                raise RuntimeError("当前花花角色图低于 60 分，请在衣柜重新生成或选择其他穿搭")
            replacement = max(candidates, key=lambda item: item.get("recommendation_weight", "1"))["path"]
            updated = {**primary, "path": replacement, "original_path": replacement, "sha256": ""}
            locked_refs = [updated if ref["slot"] == "protagonist" else ref for ref in locked_refs]
            refs_by_slot["protagonist"] = updated
        core_slots = (
            ("protagonist", "主人公花花"),
            ("lobby", "大厅"),
            ("reference_audio", "参考音频"),
        )
        for core_slot, core_label in core_slots:
            if core_slot not in refs_by_slot:
                raise RuntimeError(f"缺少核心参考素材「{core_label}」，请先在左侧上传并锁定")

        model_id = str(ctx.state.get("model_id") or DEFAULT_VIDEO_MODEL_ID)
        if model_id not in LIBTV_MODELS:
            model_id = DEFAULT_VIDEO_MODEL_ID
        ratio = normalize_ratio(model_id, str(ctx.state.get("ratio") or DEFAULT_VIDEO_RATIO))
        resolution = normalize_resolution(
            model_id,
            str(ctx.state.get("resolution") or LIBTV_MODELS[model_id]["default_resolution"]),
        )
        model_min_dur = int(LIBTV_MODELS[model_id]["min_duration"])
        model_max_dur = int(LIBTV_MODELS[model_id]["max_duration"])
        batch_duration = max(model_min_dur, min(model_max_dur, int(ctx.state.get("duration", 30))))
        enable_sound = bool(ctx.state.get("enable_sound", DEFAULT_ENABLE_SOUND))
        count = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(ctx.state.get("count", 1))))
        chunks = plan_libtv_count_chunks(count, LIBTV_MODELS[model_id].get("counts"))
        enable_portrait_check = bool(ctx.state.get("enable_portrait_check", True))
        normalize_loudness = bool(ctx.state.get("normalize_loudness", False))
        model_spec = LIBTV_MODELS[model_id]
        video_platform = str(model_spec.get("platform") or "libtv")
        platform_label = str(model_spec.get("platform_label") or "LibTV")
        video_provider = str(ctx.state.get("video_provider") or model_spec.get("provider") or "libtv.cli")

        # Ensure reference audio obeys the active model's duration cap (e.g., Wan 3.0 <= 14s, Seedance <= 29s)
        max_ref_audio_sec = float(LIBTV_MODELS[model_id].get("max_ref_audio_sec", 29.0))
        if "reference_audio" in refs_by_slot:
            aud_ref = dict(refs_by_slot["reference_audio"])
            aud_src = str(aud_ref.get("original_path") or aud_ref.get("path") or "")
            if aud_src and Path(aud_src).is_file():
                shared_audio_dir = outputs_dir.parent / "prepared_audio"
                shared_audio_dir.mkdir(parents=True, exist_ok=True)
                trim_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name="produce_videos.prepare_audio",
                        payload={
                            "operation": "prepare_reference_audio",
                            "file_path": aud_src,
                            "output_dir": str(shared_audio_dir),
                            "max_sec": max_ref_audio_sec,
                        },
                        input_files=[aud_src],
                        idempotent=True,
                    ),
                    ctx.budget,
                )
                trimmed_path = str(trim_res.data.get("output_path") or aud_src)
                if trimmed_path != aud_ref.get("path") or not aud_ref.get("sha256"):
                    aud_ref["path"] = trimmed_path
                    aud_ref["sha256"] = await asyncio.to_thread(_sha256_file, trimmed_path)
                    refs_by_slot["reference_audio"] = aud_ref
                    locked_refs = [aud_ref if r.get("slot") == "reference_audio" else r for r in locked_refs]
                    ctx.state["locked_refs"] = locked_refs

        # Ensure every locked reference carries a content hash so changed/trimmed refs always re-upload
        refreshed_refs: list[dict[str, str]] = []
        for ref_item in locked_refs:
            r_copy = dict(ref_item)
            if not r_copy.get("sha256") and r_copy.get("path") and Path(str(r_copy["path"])).is_file():
                r_copy["sha256"] = await asyncio.to_thread(_sha256_file, str(r_copy["path"]))
            refreshed_refs.append(r_copy)
        locked_refs = refreshed_refs
        refs_by_slot = {r["slot"]: r for r in locked_refs}
        ctx.state["locked_refs"] = locked_refs

        # Resolve per-job protagonist wardrobe outfits (sequential / random / manual per-job override)
        primary_protagonist_ref = refs_by_slot["protagonist"]
        primary_protagonist_path = str(primary_protagonist_ref["path"])
        primary_protagonist_sha = str(primary_protagonist_ref.get("sha256") or "")
        wardrobe_mode = normalize_wardrobe_mode(ctx.state.get("wardrobe_mode") or DEFAULT_WARDROBE_MODE)
        wardrobe_start_index = int(ctx.state.get("wardrobe_start_index") or 0)
        raw_wardrobe_src = ctx.state.get("wardrobe_refs") or ctx.state.get("protagonist_wardrobe")
        normalized_wardrobe = normalize_wardrobe_items(
            raw_wardrobe_src,
            fallback_protagonist_path=primary_protagonist_path,
            require_existing=True,
        )
        wardrobe_refs: list[dict[str, str]] = []
        for w_item in normalized_wardrobe:
            w_sha = await asyncio.to_thread(_sha256_file, w_item["path"])
            w_slot = "protagonist" if w_sha == primary_protagonist_sha else f"protagonist_w_{w_sha[:10]}"
            wardrobe_refs.append({**w_item, "sha256": w_sha, "slot": w_slot})
        ctx.state["wardrobe_refs"] = wardrobe_refs
        ctx.state["wardrobe_mode"] = wardrobe_mode

        recover = False
        if video_provider == "libtv.cli":
            ckpt_dir = (work_dir if ctx.state.get("task_index") else outputs_dir.parent) / "libtv_work"
            previous_project = str(ctx.state.get("libtv_project_id") or "")
            pending = find_libtv_checkpoints(
                ckpt_dir, project_id=previous_project, model_id=model_id,
            ) if ctx.state.get("task_index") or previous_project else []
            recover = any(node.get("submitted", True) for node in pending)

        if not recover:
            ready_jobs = []
            for job in jobs:
                path = str(job.get("outfit_path") or "")
                if job.get("status") != "done":
                    if path and (not Path(path).is_file() or not allowed_protagonist(path, ratings)):
                        job.update(status="failed", error="所选穿搭图缺失或评分过低，请重新选择穿搭", detail="穿搭图不可用")
                        continue
                    if issues := studio_outfit.outfit_issues(job):
                        job.update(status="failed", error="；".join(issues), detail="穿搭与文案或分镜不符")
                        continue
                ready_jobs.append(job)
            if len(ready_jobs) < len(jobs):
                await checkpoint()
            jobs = ready_jobs
            if not jobs:
                return

        active_jobs_needing_outfit = [
            j
            for j in jobs
            if not (j.get("status") == "done" and j.get("output_path") and Path(str(j["output_path"])).is_file())
            and not (str(j.get("outfit_path") or "").strip() and Path(str(j.get("outfit_path") or "")).is_file())
        ]
        if active_jobs_needing_outfit and wardrobe_refs:
            by_reg: dict[str, list[dict[str, Any]]] = {}
            for j in active_jobs_needing_outfit:
                rid = get_region_agent(str(j.get("region") or "")).region_id
                by_reg.setdefault(rid, []).append(j)
            reg_offset = 0
            for rid, reg_jobs in by_reg.items():
                reg_pool = get_region_agent(rid).filter_wardrobe_outfits(wardrobe_refs)
                if reg_jobs[0].get("skeleton_id") == "FREE" and reg_jobs[0].get("local_context"):
                    reg_pool = studio_outfit.seasonal_pool(reg_pool, reg_jobs[0]["local_context"])
                auto_assigned = select_wardrobe_outfits(
                    reg_pool,
                    len(reg_jobs),
                    mode=wardrobe_mode,
                    start_index=wardrobe_start_index + reg_offset,
                )
                for j, outfit in zip(reg_jobs, auto_assigned):
                    j["outfit_id"] = outfit["id"]
                    j["outfit_name"] = outfit["name"]
                    j["outfit_path"] = outfit["path"]
                reg_offset += len(reg_jobs)

        # Map every distinct protagonist outfit image actually used by targeted jobs to an upload slot
        upload_refs_by_slot: dict[str, dict[str, str]] = {r["slot"]: dict(r) for r in locked_refs}
        job_protagonist_slot_map: dict[str, tuple[str, str]] = {}
        distinct_outfit_slots: set[str] = set()
        for j in jobs:
            if j.get("status") == "done" and j.get("output_path") and Path(str(j["output_path"])).is_file():
                continue
            j_path = str(j.get("outfit_path") or "").strip()
            if j_path and Path(j_path).is_file():
                j_sha = await asyncio.to_thread(_sha256_file, j_path)
                j_slot = "protagonist" if j_sha == primary_protagonist_sha else f"protagonist_w_{j_sha[:10]}"
                if j_slot not in upload_refs_by_slot:
                    j_label_name = str(j.get("outfit_name") or Path(j_path).stem or "穿搭")[:14]
                    upload_refs_by_slot[j_slot] = {
                        "slot": j_slot,
                        "label": f"花花穿搭-{j_label_name}",
                        "kind": "image",
                        "path": j_path,
                        "original_path": j_path,
                        "sha256": j_sha,
                    }
                job_protagonist_slot_map[j["id"]] = (j_slot, j_path)
                distinct_outfit_slots.add(j_slot)
            else:
                job_protagonist_slot_map[j["id"]] = ("protagonist", primary_protagonist_path)
                distinct_outfit_slots.add("protagonist")

        # Resolve per-job region-locked scene references (门头 / 展厅 / 会所) if configured on that region agent
        job_region_scene_slots: dict[str, dict[str, tuple[str, str]]] = {}
        for j in jobs:
            if j.get("status") == "done" and j.get("output_path") and Path(str(j["output_path"])).is_file():
                continue
            r_agent = get_region_agent(str(j.get("region") or ""))
            r_missing = r_agent.missing_scene_files()
            if r_missing:
                # Never silently fall back to the global (Taiwan) storefront/lobby for another region
                j["status"] = "failed"
                j["error"] = f"{r_agent.name}专属门头/展厅图缺失（{Path(r_missing[0]).name}），已拦截以免误用其他地区场景，请同步 assets_library/region_scenes"
                j["detail"] = "地区场景图缺失"
                continue
            r_seed = sum(ord(ch) for ch in f"{ctx.run_id}:{j.get('id', '')}")
            r_scenes = r_agent.pick_scene_references(seed=r_seed)
            slot_map: dict[str, tuple[str, str]] = {}
            for base_slot, scene_path in r_scenes.items():
                sc_sha = await asyncio.to_thread(_sha256_file, scene_path)
                sc_slot = f"region_{r_agent.region_id}_{base_slot}_{sc_sha[:10]}"
                if sc_slot not in upload_refs_by_slot:
                    upload_refs_by_slot[sc_slot] = {
                        "slot": sc_slot,
                        "label": f"{r_agent.name}-{base_slot}",
                        "kind": "image",
                        "path": scene_path,
                        "original_path": scene_path,
                        "sha256": sc_sha,
                    }
                slot_map[base_slot] = (sc_slot, scene_path)
            if slot_map:
                job_region_scene_slots[j["id"]] = slot_map

        # Attach each job's 2–3 product showcase PNGs (200-image library) so goods & showroom co-appear
        for j in jobs:
            if j.get("status") == "done" and j.get("output_path") and Path(str(j["output_path"])).is_file():
                continue
            for sref in j.get("showcase_refs") or []:
                if not isinstance(sref, dict):
                    continue
                s_id = str(sref.get("id") or "").strip()
                s_path = str(sref.get("path") or "").strip()
                if not s_id or not s_path or not Path(s_path).is_file():
                    continue
                s_slot = f"showcase_{s_id}"
                if s_slot not in upload_refs_by_slot:
                    s_sha = str(sref.get("sha256") or "") or await asyncio.to_thread(_sha256_file, s_path)
                    upload_refs_by_slot[s_slot] = {
                        "slot": s_slot,
                        "label": f"货品-{str(sref.get('title') or s_id)[:14]}",
                        "kind": "image",
                        "path": s_path,
                        "original_path": s_path,
                        "sha256": s_sha,
                    }

        pricing_lock = asyncio.Lock()
        pricing: dict[str, Any] = {}

        async def batch_pricing() -> dict[str, Any]:
            nonlocal pricing
            async with pricing_lock:
                age = time.time() - pricing.get("checked_at", 0)
                if not 0 <= age < 30 or (
                    pricing.get("status") == "synced" and time.time() >= pricing["expires_at"]
                ):
                    pricing = await get_libtv_pricing()
                return pricing

        # Only a current reference offer can add an input. Existing cloud
        # nodes retain the original input bytes when retrieving their output.
        reference_video = None
        upload_refs_by_slot.pop(libtv_reference.SLOT, None)
        if model_id in libtv_reference.SUPPORTED_MODELS and video_provider == "libtv.cli":
            if not recover:
                ctx.state[libtv_reference.SLOT] = await asyncio.to_thread(
                    libtv_reference.select_video, await batch_pricing(),
                    model_id, resolution, ratio,
                    ctx.state.get(libtv_reference.SLOT),
                )
            if ctx.state.get(libtv_reference.SLOT):
                selection = libtv_reference.LibTVReference.model_validate(ctx.state[libtv_reference.SLOT])
                reference_video = await asyncio.to_thread(
                    libtv_reference.locked_video, selection, outputs_dir, recover=recover,
                )
                upload_refs_by_slot[libtv_reference.SLOT] = {
                    "slot": libtv_reference.SLOT, "label": "灰片参考视频", "kind": "video",
                    "path": reference_video["path"], "sha256": reference_video["sha256"],
                }
        cover_slot = ""
        if video_provider == "libtv.cli" and job_protagonist_slot_map and not recover:
            # A shared canvas has one cover. Use its first active job, never an unused default portrait.
            cover_slot = next(iter(job_protagonist_slot_map.values()))[0]
            if "protagonist" not in distinct_outfit_slots:
                upload_refs_by_slot.pop("protagonist", None)
        refs_to_upload = sorted(upload_refs_by_slot.values(), key=lambda r: r["slot"] != cover_slot)

        # Upload locked references (plus any extra protagonist wardrobe outfits) once into active platform project
        for j in jobs:
            if j.get("status") == "pending":
                j["detail"] = f"正在同步参考素材到 {platform_label}（即将开始生视频）…"
        await checkpoint()
        proj_key = "libtv_project_id" if video_platform == "libtv" else f"{video_platform}_project_id"
        refs_key = "uploaded_refs" if video_platform == "libtv" else f"{video_platform}_uploaded_refs"
        hashes_key = "uploaded_ref_hashes" if video_platform == "libtv" else f"{video_platform}_uploaded_ref_hashes"
        upload_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="produce_videos.upload_refs",
                payload={
                    "action": "upload_refs",
                    "batch_name": str(ctx.state.get("batch_name") or ctx.run_id),
                    "project_id": ctx.state.get(proj_key) or "",
                    "existing_uploaded_refs": ctx.state.get(refs_key) or {},
                    "existing_uploaded_ref_hashes": ctx.state.get(hashes_key) or {},
                    "refs": refs_to_upload,
                    "cover_slot": cover_slot,
                    "previous_cover_node": ctx.state.get("libtv_cover_node") or "",
                    "work_dir": str(work_dir),
                },
                preferred_provider=video_provider,
                allow_fallback=False,
                idempotent=False,
                timeout_sec=240,
            ),
            ctx.budget,
        )
        project_id = str(upload_res.data.get("project_id") or "")
        uploaded_refs: dict[str, str] = dict(upload_res.data.get("uploaded_refs") or {})
        uploaded_ref_hashes: dict[str, str] = dict(upload_res.data.get("uploaded_ref_hashes") or {})
        if reference_video and not uploaded_refs.get(libtv_reference.SLOT):
            raise RuntimeError("灰片参考视频未成功上传，已停止提交。")
        ctx.state[proj_key] = project_id
        ctx.state[refs_key] = uploaded_refs
        ctx.state[hashes_key] = uploaded_ref_hashes
        if cover_node := upload_res.data.get("cover_node"):
            ctx.state["libtv_cover_node"] = cover_node
        if warning := upload_res.data.get("cover_warning"):
            await ctx.store.emit_trace(ctx.run_id, "studio_stage", node_name="produce_videos.cover",
                                       detail={"message": warning})

        origin = await asyncio.to_thread(task_origin, ctx.run_id, ctx.state)
        if origin:
            for job in jobs:
                job["task_origin"] = origin

        # Jobs dispatched together share one read-only account check. Long queues
        # recheck before later submissions, including after an offer has expired.
        async def _run_one_job(job: dict[str, Any]) -> None:
            pending_review: Callable[[], Awaitable[None]] | None = None
            if job.get("status") == "done" and job.get("output_path") and Path(str(job["output_path"])).is_file():
                return
            if not str(job.get("video_prompt") or "").strip():
                job["status"] = "failed"
                job["error"] = job.get("error") or "该条文案或分镜尚未生成成功，请先点击重写文案"
                job["detail"] = f"无法生视频：{job['error']}"
                return

            j_prot_slot, j_prot_path = job_protagonist_slot_map.get(
                job["id"], ("protagonist", primary_protagonist_path)
            )
            j_scene_overrides = job_region_scene_slots.get(job["id"], {})
            has_storefront = ("storefront" in j_scene_overrides and j_scene_overrides["storefront"][0] in uploaded_refs) or (
                "storefront" in uploaded_refs
            )
            showcase_refs = [
                sref for sref in (job.get("showcase_refs") or [])
                if (
                    isinstance(sref, dict)
                    and str(sref.get("id") or "").strip()
                    and Path(str(sref.get("path") or "")).is_file()
                )
            ]
            if showcase_refs:
                use_storefront = (not bool(job.get("is_three_ref"))) and has_storefront
                needed_slots = (
                    ["protagonist", "storefront", "lobby", "reference_audio"]
                    if use_storefront
                    else ["protagonist", "lobby", "reference_audio"]
                )
            else:
                needed_slots = detect_prompt_ref_slots(str(job.get("video_prompt") or ""))
                if "storefront" in needed_slots and not has_storefront:
                    needed_slots = ["protagonist", "lobby", "reference_audio"]

            ref_keys: list[str] = []
            ref_files: list[str] = []
            for s in needed_slots:
                if s == "reference_audio":
                    # Insert 2–3 product showcase PNGs right after base images so @图片N.. match in order, audio last
                    for sref in showcase_refs:
                        s_slot = f"showcase_{str(sref['id']).strip()}"
                        if s_slot in uploaded_refs:
                            ref_keys.append(uploaded_refs[s_slot])
                            ref_files.append(str(sref["path"]))
                if s == "protagonist":
                    if j_prot_slot not in uploaded_refs:
                        job.update(status="failed", error="本条穿搭图未上传，已停止提交，请核对衣柜。")
                        await checkpoint()
                        return
                    eff_slot = j_prot_slot
                    if eff_slot in uploaded_refs:
                        ref_keys.append(uploaded_refs[eff_slot])
                    ref_files.append(j_prot_path)
                elif s in j_scene_overrides and j_scene_overrides[s][0] in uploaded_refs:
                    ov_slot, ov_path = j_scene_overrides[s]
                    ref_keys.append(uploaded_refs[ov_slot])
                    ref_files.append(ov_path)
                else:
                    if s in uploaded_refs:
                        ref_keys.append(uploaded_refs[s])
                    if s in refs_by_slot:
                        ref_files.append(refs_by_slot[s]["path"])

            outfit_badge = (
                f"穿搭「{job['outfit_name']}」· "
                if (len(wardrobe_refs) > 1 or len(distinct_outfit_slots) > 1) and job.get("outfit_name")
                else ""
            )

            raw_job_dur = int(job.get("duration") or batch_duration)
            job_duration = max(model_min_dur, min(model_max_dur, raw_job_dur))
            if job.get("skeleton_id") == "FREE":
                job_duration = min(job_duration, free_copy.MAX_SECONDS)
            job["duration"] = job_duration
            replay = unchanged_replay(ctx.state, job)
            final_prompt = libtv_reference.clean_prompt(job["video_prompt"]) if replay else normalize_prompt_audio_mentions(
                sync_prompt_duration_spec(
                    libtv_reference.clean_prompt(str(job.get("video_prompt") or "")), job_duration,
                    free_copy=job.get("skeleton_id") == "FREE",
                ),
                model_id,
            )
            job["video_prompt"] = final_prompt
            safe_region = (
                "".join(ch for ch in str(job["region"]) if ch.isalnum() or "\u4e00" <= ch <= "\u9fff") or "region"
            )
            shared_work_dir = (work_dir if ctx.state.get("task_index") else outputs_dir.parent) / "libtv_work"
            shared_work_dir.mkdir(parents=True, exist_ok=True)
            chunk_hint = (
                f" · 拆 {len(chunks)} 批共 {count} 条"
                if len(chunks) > 1
                else (f" · {count} 条" if count > 1 else "")
            )

            async with sem:
                if "protagonist" in needed_slots:
                    active_path = j_prot_path if j_prot_slot in uploaded_refs else primary_protagonist_path
                    if not allowed_protagonist(active_path, load_ratings()):
                        job.update(
                            status="failed", error="花花角色图评分低于 60 分，请换装或重新生成", detail="角色图评分拦截",
                        )
                        await checkpoint()
                        return
                has_cloud_ckpt = video_platform == "libtv" and any(
                    node.get("submitted", True) and (
                        ctx.state.get("task_index") or node.get("job_id") == job["id"]
                        or (job.get("credits_quote_fp") and
                            Path(node["_path"]).name.startswith(f"ckpt_{job['credits_quote_fp']}_c"))
                    )
                    for node in find_libtv_checkpoints(shared_work_dir, project_id=project_id, model_id=model_id)
                )
                if not has_cloud_ckpt:
                    if issues := studio_outfit.outfit_issues(job):
                        job.update(status="failed", error="；".join(issues), detail="穿搭与文案或分镜不符")
                        await checkpoint()
                        return
                if not has_cloud_ckpt and not replay:
                    if job.get("skeleton_id") or job.get("copy_review_pending"):
                        issues = ready_copy_issues(job)
                    else:
                        issue = speech_capacity_issue(job, job_duration) or huahua_speaker_issue(str(job.get("copywriting") or ""), final_prompt)
                        issue = issue or storefront_scene_issue(final_prompt) or wrist_accessory_issue(final_prompt)
                        issues = [issue] if issue else []
                    if issues:
                        job.update(status="failed", error="；".join(issues), detail="请先更新口播与分镜")
                        await checkpoint()
                        return
                    # Guard older and edited drafts too, without changing the identity of a submitted node.
                    if job.get("skeleton_id") != "FREE" and not (
                        job.get("node_fp") or job.get("node_id") or job.get("task_id")
                    ):
                        final_prompt = job["video_prompt"] = ensure_storefront_space(final_prompt)
                # The offer may expire while assets upload or this job waits for a slot.
                # A previously submitted node must keep its original inputs on recovery.
                offers = await batch_pricing() if video_platform == "libtv" and not has_cloud_ckpt else {}
                active_ref = reference_video
                if active_ref and not has_cloud_ckpt:
                    rule = effective_offer(offers, model_id, resolution, with_video=True)
                    if not rule or not 0 <= active_ref["duration"] - rule["reference_seconds"] < 0.1:
                        active_ref = None
                        if len(jobs) == 1:
                            ctx.state[libtv_reference.SLOT] = None
                if has_cloud_ckpt and job.get("credits_reference_seconds") == 0:
                    active_ref = None
                audio_key = uploaded_refs.get("reference_audio")
                video_index = len(ref_keys)
                if active_ref:
                    # LibTV always orders mixed2video inputs as image -> video -> audio.
                    # Insert the gray reference video after images and before audio so
                    # mixedListOrder matches ref_keys and @N references never shift.
                    video_pos = (
                        ref_keys.index(audio_key)
                        if audio_key and audio_key in ref_keys
                        else len(ref_keys)
                    )
                    ref_keys.insert(video_pos, uploaded_refs[libtv_reference.SLOT])
                    audio_path = (refs_by_slot.get("reference_audio") or {}).get("path")
                    file_pos = (
                        ref_files.index(audio_path)
                        if audio_path and audio_path in ref_files
                        else len(ref_files)
                    )
                    ref_files.insert(file_pos, active_ref["path"])
                    video_index = video_pos + 1
                final_prompt = libtv_reference.bind_reference(
                    final_prompt, selected=bool(active_ref), video_index=video_index,
                )
                job["video_prompt"] = final_prompt
                if has_cloud_ckpt:
                    # A local lexicon edit cannot change the inputs of an already submitted node.
                    provider_prompt = job.get("provider_prompt_sent") or final_prompt
                else:
                    job_profile = get_region_profile(str(job.get("region") or ""))
                    provider_prompt = prepare_prompt_for_video_provider(
                        final_prompt,
                        mode=saved_mode(job, ctx.state),
                        spoken_copy=str(job.get("copywriting") or ""),
                        is_cantonese=is_cantonese_profile(job_profile),
                        expand_numbers=_arabic_digits_to_chinese,
                    )
                    if provider_prompt != final_prompt:
                        job["provider_prompt_sent"] = provider_prompt
                    else:
                        job.pop("provider_prompt_sent", None)
                fp_src = f"{model_id}|{resolution}|{ratio}|{job_duration}|{count}|{provider_prompt}|{'|'.join(ref_files)}"
                if active_ref:
                    fp_src += "|" + active_ref["sha256"]
                job_fp = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:12]
                # Cached results can be shared by later runs. Deleting the first run's
                # disposable work directory must not strand other tasks' source files.
                out_mp4 = outputs_dir / ".generated" / f"shj_{safe_region}_{job_fp}.mp4"
                out_mp4.parent.mkdir(parents=True, exist_ok=True)
                # Pricing must never change the generation fingerprint or a recovered quote.
                settings = load_studio_settings()
                resuming = has_cloud_ckpt or (job.get("node_fp") == job_fp and job.get("node_id"))
                if not (resuming and job.get("credits_quote_fp") == job_fp and job.get("credits_source")):
                    job.update(video_estimate(
                        model_id, resolution, job_duration, count, settings, offers,
                        reference_seconds=active_ref["duration"] if active_ref else 0,
                    ))
                    job["credits_quote_fp"] = job_fp
                job["status"] = "running"
                job["progress"] = 15
                job["detail"] = (
                    f"检测到 {platform_label} 云端已提交节点，正在自动拉回成片（不重复扣费）…"
                    if has_cloud_ckpt
                    else (
                        f"已提交 {platform_label} · {LIBTV_MODELS[model_id]['name']} 生成中"
                        f"（{job_duration}s · {outfit_badge}{len(ref_keys)}要素参考{chunk_hint}）…"
                    )
                )
                await checkpoint()
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "job_update",
                    node_name=f"video_{job['id']}",
                    detail={"job": dict(job)},
                )
                try:
                    video_payload = {
                        "project_id": project_id,
                        "node_name": f"FVideo-{safe_region}-{job_fp[:6]}",
                        "model_id": model_id,
                        "prompt": provider_prompt,
                        "resolution": resolution,
                        "ratio": ratio,
                        "duration": job_duration,
                        "ref_node_keys": ref_keys,
                        "output_path": str(out_mp4),
                        "work_dir": str(shared_work_dir),
                        "enable_sound": enable_sound,
                        "count": count,
                        "enable_portrait_check": enable_portrait_check,
                        "checkpoint_key": job_fp,
                        "replace_missing_once": video_provider == "libtv.cli" and not resuming and count == 1,
                        "job_id": str(job.get("id") or ""),
                        "single_job_work_dir": bool(ctx.state.get("task_index")),
                        "existing_node_id": (
                            job.get("node_id") or "" if job.get("node_fp") == job_fp else ""
                        ),
                    }
                    if active_ref:
                        audio_key = uploaded_refs.get("reference_audio")
                        video_payload["ref_kinds"] = [
                            "video" if key == uploaded_refs[libtv_reference.SLOT]
                            else "audio" if key == audio_key else "image"
                            for key in ref_keys
                        ]
                    vid_res = await ctx.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.VIDEO_GENERATE,
                            run_id=ctx.run_id,
                            node_name=f"video_{job['id']}",
                            payload=video_payload,
                            # A queue row ID is bookkeeping, not a generation parameter.
                            cache_key_payload={
                                **{k: v for k, v in video_payload.items() if k not in {"job_id", "replace_missing_once"}},
                                "output_path": str(outputs_dir / out_mp4.name),
                            },
                            input_files=ref_files,
                            preferred_provider=video_provider,
                            allow_fallback=False,
                            idempotent=True,
                            artifact_path_field="output_path",
                            timeout_sec=(
                                min(3600, 1200 * len(chunks))
                                if video_platform == "libtv"
                                else min(3600, max(720, 600 * len(chunks)))
                            ),
                        ),
                        ctx.budget,
                    )
                    produced_path = str(vid_res.data.get("output_path") or vid_res.artifact_uri or out_mp4)
                    raw_paths = vid_res.data.get("output_paths")
                    produced_paths = (
                        [str(p) for p in raw_paths]
                        if isinstance(raw_paths, list) and raw_paths
                        else [produced_path]
                    )
                    job["cached"] = bool(vid_res.cached)
                    job["task_id"] = vid_res.data.get("task_id") or job.get("task_id")
                    job["node_id"] = vid_res.data.get("node_id") or job.get("node_id")
                    job["node_fp"] = job_fp
                    try:
                        settle_credits(
                            job, actual=vid_res.data.get("credits_used"), cached=vid_res.cached,
                            unit_price=settings["credit_unit_price_cny"].get(video_platform, 0.01),
                        )
                    except (TypeError, ValueError, OverflowError):
                        pass  # Keep the estimate if a provider reports an invalid charge.

                    original_paths = list(produced_paths)
                    if normalize_loudness:
                        norm_paths: list[str] = []
                        for p_idx, src_p in enumerate(produced_paths, start=1):
                            if not Path(src_p).is_file():
                                norm_paths.append(src_p)
                                continue
                            src_obj = Path(src_p)
                            norm_mp4 = src_obj.with_name(src_obj.stem + "_norm.mp4")
                            norm_res = await ctx.executor.execute(
                                CapabilityRequest(
                                    capability=CapabilityType.MEDIA_PROCESS,
                                    run_id=ctx.run_id,
                                    node_name=f"norm_{job['id']}_{p_idx}",
                                    payload={
                                        "operation": "normalize_video_loudness",
                                        "file_path": src_p,
                                        "output_path": str(norm_mp4),
                                        "upscale_1080p": False,
                                    },
                                    input_files=[src_p],
                                    idempotent=True,
                                ),
                                ctx.budget,
                            )
                            norm_paths.append(str(norm_res.data.get("output_path") or src_p))
                        produced_paths = norm_paths
                        produced_path = produced_paths[0]

                    gate_checks: list[dict[str, Any]] = []
                    passed_paths: list[str] = []
                    failed_outputs: list[dict[str, Any]] = []
                    first_passed_report: dict[str, Any] | None = None
                    check_speech = enable_sound and get_region_profile(job["region"]).id == "jp"
                    first_speech: dict[str, Any] | None = None

                    for c_idx, cand_path in enumerate(produced_paths, start=1):
                        gate_res = await ctx.executor.execute(
                            CapabilityRequest(
                                capability=CapabilityType.MEDIA_PROCESS,
                                run_id=ctx.run_id,
                                node_name=f"gate_{job['id']}" if len(produced_paths) == 1 else f"gate_{job['id']}_{c_idx}",
                                payload={
                                    "operation": "gate_check",
                                    "file_path": cand_path,
                                    "enforce": False,
                                    "detect_speech_language": check_speech,
                                    "repair_loudness": False,
                                },
                                input_files=[cand_path],
                                idempotent=False,
                            ),
                            ctx.budget,
                        )
                        g_data = dict(gate_res.data or {})
                        # Volume is adjusted in the editor (Jianying). Loudness-only findings never block
                        # delivery and never create a second re-encoded file.
                        raw_issues = [str(x) for x in (g_data.get("blocking_issues") or []) if str(x)]
                        loud_issues = [x for x in raw_issues if x.startswith(("loudness_out_of_range:", "true_peak_exceeded:"))]
                        if raw_issues and len(loud_issues) == len(raw_issues):
                            g_data["loudness_warning"] = loud_issues
                            g_data["blocking_issues"] = []
                            g_data["passed"] = True
                        speech = g_data.pop("speech_asr", None) or {}
                        if check_speech and g_data.get("passed"):
                            _check_japan_speech(g_data, speech)
                        g_passed = bool(g_data.get("passed"))
                        if g_passed and g_data.get("loudness_repair"):
                            cand_path = g_data["probe"]["path"]
                        g_issues = [str(x) for x in (g_data.get("blocking_issues") or []) if str(x)]
                        if not g_passed and not g_issues:
                            g_issues = ["gate_check_failed"]
                        gate_checks.append(
                            {
                                "file_path": cand_path,
                                "passed": g_passed,
                                "blocking_issues": g_issues,
                                "gate_check": g_data,
                            }
                        )
                        if g_passed:
                            passed_paths.append(cand_path)
                            if first_passed_report is None:
                                first_passed_report = g_data
                                first_speech = speech if check_speech else None
                        else:
                            failed_outputs.append(
                                {
                                    "file_path": cand_path,
                                    "blocking_issues": g_issues,
                                    "gate_check": g_data,
                                }
                            )

                    job["gate_checks"] = gate_checks
                    job["failed_outputs"] = failed_outputs
                    job["partial_gate_failure"] = bool(passed_paths and failed_outputs)

                    if not passed_paths:
                        reason_summary = "; ".join(
                            f"{Path(item['file_path']).name}: {', '.join(item['blocking_issues'])}"
                            for item in failed_outputs
                        ) or "交付体检未通过"
                        job["output_path"] = None
                        job["output_paths"] = []
                        job["gate_check"] = (
                            failed_outputs[0]["gate_check"]
                            if failed_outputs
                            else {"passed": False, "blocking_issues": ["no_output_produced"]}
                        )
                        job["subtitle_zh_path"] = None
                        job["subtitle_en_path"] = None
                        job["status"] = "failed"
                        job["progress"] = 100
                        job["error"] = f"交付体检未通过（0/{len(produced_paths)} 条合格）：{reason_summary}"
                        job["detail"] = job["error"]
                    else:
                        job["source_video_paths"] = [
                            path for path, gate in zip(original_paths, gate_checks, strict=True) if gate["passed"]
                        ]
                        job.update(progress=95, detail="正在本机保存原片、压制中英字幕版并整理发布文件…")
                        await checkpoint()
                        published = []
                        for index, path in enumerate(passed_paths, start=1):
                            try:
                                target = await asyncio.to_thread(publish_original, Path(path), outputs_dir, job, index)
                                published.append(str(target))
                            except OSError:
                                # A disk error must never trigger another paid generation.
                                published.append(path)
                        produced_path = published[0]
                        job.update(output_path=produced_path, output_paths=published, gate_check=first_passed_report,
                                   burned_subtitle_mode="无字幕")
                        # Every approved spoken take, including cache hits, gets both versions.
                        srt_note = await export_deliverables(
                            ctx, job, published, first_speech, delivery_root=outputs_dir,
                        )

                        # Mark video DONE immediately so the user can play it with 0s delay.
                        # Run independent multimodal AI review (visual + audio + subtitles) in the background.
                        schedule_review = False
                        rev_override = str(settings.get("video_review_model") or "").strip()
                        rev_effort = str(settings.get("video_review_effort") or "").strip()
                        if settings.get("auto_video_review", False) and ctx.state.get("auto_video_review", True):
                            from workflows.video_review import review_source, select_video_reviewer

                            rev_prov, rev_model, rev_label = select_video_reviewer(
                                copy_llm_model=str(ctx.state.get("llm_model") or ""),
                                override_model=rev_override,
                                reasoning_effort=rev_effort,
                            )
                            try:
                                rev_snap, rev_chain = ctx.executor.router.resolve_chain(
                                    CapabilityType.VISION_ANALYZE.value,
                                    rev_prov,
                                    allow_fallback=False,
                                )
                                schedule_review = any(p in rev_snap.providers for p in rev_chain)
                                if schedule_review:
                                    _rev_source = review_source(job)
                                    schedule_review = _rev_source is not None
                            except Exception:
                                schedule_review = False
                        if schedule_review:
                            job["video_review"] = {
                                "status": "running",
                                "reviewer_model": rev_model,
                                "reviewer_label": rev_label,
                                "video_path": _rev_source.path,
                            }

                        job["status"] = "done"
                        job["progress"] = 100
                        if first_passed_report and first_passed_report.get("loudness_repair"):
                            srt_note += " · 响度已校正"
                        if schedule_review:
                            srt_note += " · 后台同步审片中"

                        if schedule_review:
                            _rev_run_id = ctx.run_id
                            _rev_job_id = str(job["id"])
                            _rev_job_snapshot = dict(job)
                            _rev_video_path = _rev_source.path
                            _rev_copy_llm = str(ctx.state.get("llm_model") or "")
                            _rev_enable_sound = enable_sound
                            _rev_override = rev_override
                            _rev_store = ctx.store
                            _rev_executor = ctx.executor
                            _rev_budget = dict(ctx.budget)

                            async def _bg_review_video() -> None:
                                from workflows.video_review import (
                                    ReviewSuperseded,
                                    current_review_job,
                                    review_generated_video,
                                )

                                try:
                                    report = await review_generated_video(
                                        _rev_executor,
                                        run_id=_rev_run_id,
                                        job=_rev_job_snapshot,
                                        video_path=_rev_video_path,
                                        copy_llm_model=_rev_copy_llm,
                                        enable_sound=_rev_enable_sound,
                                        override_model=_rev_override,
                                        reasoning_effort=rev_effort,
                                        budget_state=_rev_budget,
                                    )
                                except Exception as rev_exc:
                                    report = {
                                        "status": "error",
                                        "reviewer_model": rev_model,
                                        "reviewer_label": rev_label,
                                        "error": str(rev_exc)[:300],
                                        "video_path": _rev_video_path,
                                    }
                                try:
                                    async with current_review_job(
                                        _rev_store, _rev_run_id, _rev_job_snapshot, _rev_source,
                                    ) as (_, fj):
                                        fj["video_review"] = report
                                        base_detail = str(fj.get("detail") or "").replace(" · 后台同步审片中", "")
                                        if report.get("status") == "done":
                                            v_tag = {
                                                "pass": "审片通过",
                                                "warn": "审片待修",
                                                "fail": "审片未过",
                                            }.get(report.get("verdict", ""), "已审片")
                                            fj["detail"] = f"{base_detail} · {v_tag} {report.get('overall_score', 0)}分"
                                        else:
                                            fj["detail"] = f"{base_detail} · 审片异常（可手动重审）"
                                        updated_job = dict(fj)
                                    # Later checkpoints of sibling jobs also serialize this
                                    # job. Do not put an already finished review back in flight.
                                    if (job.get("output_path") == _rev_video_path
                                            and job.get("video_review") == _rev_job_snapshot.get("video_review")):
                                        job["video_review"] = report
                                        job["detail"] = updated_job["detail"]
                                    await _rev_store.emit_trace(
                                        _rev_run_id,
                                        "job_update",
                                        node_name=f"video_{_rev_job_id}",
                                        detail={"job": updated_job},
                                    )
                                except ReviewSuperseded:
                                    return
                                except Exception:
                                    pass

                            pending_review = _bg_review_video
                        if failed_outputs:
                            reason_summary = "; ".join(
                                f"{Path(item['file_path']).name}: {', '.join(item['blocking_issues'])}"
                                for item in failed_outputs
                            )
                            job["error"] = f"部分候选未通过体检（合格 {len(passed_paths)}/{len(produced_paths)} 条）：{reason_summary}"
                            job["detail"] = f"部分候选体检拦截（合格 {len(passed_paths)}/{len(produced_paths)} 条）{srt_note}：{reason_summary}"
                        else:
                            job["error"] = None
                            multi_note = f"（共 {len(passed_paths)} 条成片）" if len(passed_paths) > 1 else ""
                            probe = (first_passed_report or {}).get("probe") or {}
                            size_note = (
                                f"（{probe['width']}×{probe['height']}）"
                                if probe.get("width") and probe.get("height") else ""
                            )
                            job["detail"] = (
                                f"命中 FMcore SHA-256 缓存{multi_note}（0 扣费）{srt_note}"
                                if job["cached"]
                                else f"FMcore 生成完成{size_note}{multi_note}{srt_note}"
                            )
                        if any(check["gate_check"].get("speech_review_needed") for check in gate_checks):
                            job["detail"] += " · 口播语种未能自动确认，请试听核对普通话"
                except asyncio.CancelledError:
                    # Keep running/pending state intact for seamless cloud checkpoint resume on restart
                    raise
                except Exception as exc:
                    job["status"] = "failed"
                    job["error"] = str(exc)
                    job["detail"] = f"生成失败：{exc}"

                await checkpoint()
                # A fast cached review needs to see its own source and running
                # status in storage before it can safely commit a result.
                if pending_review is not None and job.get("status") == "done":
                    asyncio.create_task(pending_review())
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "job_update",
                    node_name=f"video_{job['id']}",
                    detail={"job": dict(job)},
                )

        await asyncio.gather(*[_run_one_job(j) for j in jobs])

    return graph
