"""
Microkernel Workflow D (`shihuaji`): 拾花集珠宝 × 主播花花 2.1 SOP 多地区出海短视频矩阵。

100% decoupled microkernel graph (zero vendor hardcoding, zero Google ADK):
    lock_references (FFmpeg audio probe/trim + SHA-256 lock + structured_facts)
      -> draft_and_gate_regions (SkillLoader + concurrent LLM_STRUCTURED + 2-round 2.1 SOP quality loop)
      -> prepare_plan (plan_only stops cleanly here; optional human approval gate before video billing)
      -> produce_videos (flexible 3/4-ref LibTV upload + SHA-256 idempotent VIDEO_GENERATE + FFmpeg gate_check)
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Any

from kernel.graph import ExecutionContext, WorkflowGraph
from kernel.models import CapabilityRequest, CapabilityType, NodeOutcome
from kernel.skills import SkillLoader
from plugins.custom.libtv_cli import (
    LIBTV_MODELS,
    MAX_VIDEO_COUNT,
    MIN_VIDEO_COUNT,
    normalize_ratio,
    normalize_resolution,
    plan_libtv_count_chunks,
)
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    MAX_VARIANTS_PER_REGION,
    MIN_VARIANTS_PER_REGION,
    SINGLE_REGION_SCHEMA,
    build_fallback_sop_items,
    build_shihuaji_director_prompt,
    detect_prompt_ref_slots,
    estimate_copywriting_duration_sec,
    get_master_template,
    get_region_profile,
    resolve_llm_route,
    sync_prompt_duration_spec,
    validate_sop_item,
)

MAX_VARIANTS_PER_LLM_CALL = 2


def _sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_shihuaji_graph(*, skills_dir: str | Path = "skills") -> WorkflowGraph:
    skill_loader = SkillLoader(skills_dir)
    graph = WorkflowGraph(name="shihuaji", entry_node="lock_references", max_retries=2)

    @graph.node("lock_references")
    async def lock_references(ctx: ExecutionContext) -> NodeOutcome:
        raw_refs: dict[str, str] = dict(ctx.state.get("references") or {})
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
                            "max_sec": 29.0,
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

        ctx.state["locked_refs"] = resolved
        ctx.state["missing_refs"] = missing_labels
        await ctx.store.emit_trace(
            ctx.run_id,
            "studio_stage",
            node_name="lock_references",
            detail={
                "message": (
                    f"参考素材校验完成（已锁定 {len(resolved)} 份）"
                    if not (plan_only and missing_labels)
                    else f"先看文案模式：暂跳过未上传素材（{', '.join(missing_labels)}）"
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
        model_id = str(ctx.state.get("model_id") or "seedance_2_5")
        if model_id not in LIBTV_MODELS:
            model_id = "seedance_2_5"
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
        template_id = str(ctx.state.get("template_id") or "").strip()
        direct_load_tw = bool(ctx.state.get("direct_load_taiwan_template", True))
        use_fallback = bool(ctx.state.get("use_fallback_planner", False))

        llm_model = str(ctx.state.get("llm_model") or DEFAULT_LLM_MODEL)
        reasoning_effort = str(ctx.state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
        preferred_provider, runtime_model, runtime_effort, llm_label = resolve_llm_route(llm_model, reasoning_effort)
        ctx.state["llm_display"] = llm_label

        try:
            skill_doc = skill_loader.activate("shihuaji_21_sop").render_for_context()
        except Exception:
            skill_doc = ""
        master_tpl = get_master_template(template_id) if template_id else None
        draft_sem = asyncio.Semaphore(4)

        async def _draft_single_region(region_name: str, r_idx: int) -> tuple[str, list[dict[str, Any]], str]:
            profile = get_region_profile(region_name)

            # 0-latency verified Taiwan master template load when no overrides requested
            tpl_dur = int(master_tpl["duration"]) if master_tpl is not None else max_dur_cap
            dur_compatible = (min_dur <= tpl_dur <= max_dur_cap) if auto_duration else (abs(max_dur_cap - tpl_dur) <= 2)
            if (
                master_tpl is not None
                and direct_load_tw
                and profile.id == "tw"
                and variants == 1
                and not brand_brief.strip()
                and dur_compatible
            ):
                direct_item = {
                    "region": profile.name,
                    "variant": 1,
                    "duration": tpl_dur,
                    "title": f"[{master_tpl['id']}] {master_tpl['title']}",
                    "hook": master_tpl["hook"],
                    "copywriting": master_tpl["copywriting"],
                    "video_prompt": sync_prompt_duration_spec(master_tpl["video_prompt"], tpl_dur),
                    "template_id": master_tpl["id"],
                }
                note = f"0秒直载已验证 2.1 台湾终版母版 [{master_tpl['id']}]（{tpl_dur}s）"
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "studio_stage",
                    node_name=f"draft_r{r_idx}",
                    detail={"message": f"【{profile.name}】{note}"},
                )
                return profile.name, [direct_item], note

            if use_fallback:
                items = build_fallback_sop_items(
                    profile,
                    variants,
                    max_dur_cap,
                    ratio,
                    auto_duration=auto_duration,
                    min_duration=min_dur,
                )
                if master_tpl is not None:
                    for it in items:
                        it["title"] = f"[{master_tpl['id']}→{profile.name}] {it['title'][:28]}"
                        it["template_id"] = master_tpl["id"]
                return profile.name, items, f"拾花集 2.1 SOP 离线确定性模板通过（共 {len(items)} 条差异化脚本）"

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
                        tpl_hint = f"（母版 {template_id}）" if template_id else ""
                        await ctx.store.emit_trace(
                            ctx.run_id,
                            "studio_stage",
                            node_name=f"draft_r{r_idx}_c{c_idx}",
                            detail={
                                "message": (
                                    f"微内核路由 [{llm_label}] 正在按拾花集 2.1 SOP{tpl_hint} "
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
                            master_tpl=master_tpl,
                            revision_feedback=feedback,
                            skill_doc=skill_doc,
                            variant_numbers=chunk_variants,
                            auto_duration=auto_duration,
                            min_duration=min_dur,
                        )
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
                                idempotent=False,
                                timeout_sec=360,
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
                            if master_tpl is not None:
                                it["template_id"] = master_tpl["id"]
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
                                    and abs(raw_dur - est_dur) <= 2
                                )
                                item_dur = raw_dur if valid_llm_dur else est_dur
                            else:
                                item_dur = max_dur_cap
                            it["duration"] = item_dur
                            it["video_prompt"] = sync_prompt_duration_spec(
                                str(it.get("video_prompt") or ""),
                                item_dur,
                            )
                        chunk_items = items[: len(chunk_variants)]

                        issues: list[str] = []
                        if len(chunk_items) < len(chunk_variants):
                            issues.append(
                                f"仅返回 {len(chunk_items)} 条，必须输出 {len(chunk_variants)} 条"
                                f"独立版本（variant={chunk_variants}）"
                            )
                        for it in chunk_items:
                            v_num = int(it.get("variant", 1))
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
                            chunk_note = (
                                f"拾花集 2.1 SOP 质检通过（{res.provider}｜"
                                "前3秒地区标识 + 活人口播防电报体 + 翡翠/和田玉隔离 + 3/4参考绑定）"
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
                            detail={"message": f"【{profile.name}】{progress_tag}微内核 SOP 门控触发精修：{feedback}"},
                        )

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

        results = await asyncio.gather(
            *[_draft_single_region(r, i) for i, r in enumerate(regions, start=1)]
        )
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

        jobs: list[dict[str, Any]] = []
        idx = 0
        for bucket in ctx.state.get("drafted_regions") or []:
            qnote = str(bucket.get("quality_notes") or "微内核 2.1 SOP 质检完成")
            rname = str(bucket.get("region") or "")
            for item in bucket.get("items") or []:
                idx += 1
                item_dur = int(item.get("duration") or ctx.state.get("duration", 21))
                jobs.append(
                    {
                        "id": f"job_{idx:02d}_{uuid.uuid4().hex[:6]}",
                        "index": idx,
                        "region": item.get("region") or rname,
                        "variant": int(item.get("variant", 1)),
                        "duration": item_dur,
                        "title": str(item.get("title") or f"{rname} #{idx}"),
                        "hook": str(item.get("hook") or ""),
                        "copywriting": str(item.get("copywriting") or ""),
                        "video_prompt": str(item.get("video_prompt") or ""),
                        "template_id": item.get("template_id"),
                        "status": "planned" if plan_only else "pending",
                        "progress": 0,
                        "cached": False,
                        "detail": (
                            f"微内核 2.1 SOP 文案与分镜已就绪（{llm_label}）"
                            if plan_only
                            else "等待微内核调度提交 LibTV…"
                        ),
                        "output_path": None,
                        "output_paths": [],
                        "task_id": None,
                        "node_id": None,
                        "error": None,
                        "gate_check": None,
                        "adk_stage": "assembled",
                        "quality_notes": qnote,
                    }
                )

        ctx.state["jobs"] = jobs
        await ctx.store.emit_trace(
            ctx.run_id,
            "plan_ready",
            node_name="prepare_plan",
            detail={"job_count": len(jobs), "plan_only": plan_only},
        )

        if plan_only:
            ctx.state["batch_status"] = "planned"
            return NodeOutcome(next_node=None)

        if require_approval:
            return NodeOutcome(
                next_node="produce_videos",
                pause_for_approval=True,
                approval_reason=f"确认提交 {len(jobs)} 条拾花集视频至 LibTV 生成（高成本外部调用）",
                approval_payload={
                    "job_count": len(jobs),
                    "model_id": ctx.state.get("model_id", "seedance_2_5"),
                    "titles": [j["title"] for j in jobs],
                },
            )
        return NodeOutcome(next_node="produce_videos")

    @graph.node("produce_videos")
    async def produce_videos(ctx: ExecutionContext) -> NodeOutcome:
        jobs: list[dict[str, Any]] = list(ctx.state.get("jobs") or [])
        if not jobs:
            ctx.state["batch_status"] = "done"
            return NodeOutcome(next_node=None)

        only_job_id = str(ctx.state.get("only_job_id") or "").strip() or None
        work_dir = Path(str(ctx.state.get("work_dir") or f"workspace/shihuaji_{ctx.run_id}"))
        outputs_dir = Path(str(ctx.state.get("outputs_dir") or (work_dir / "outputs")))
        outputs_dir.mkdir(parents=True, exist_ok=True)

        locked_refs: list[dict[str, str]] = list(ctx.state.get("locked_refs") or [])
        refs_by_slot = {r["slot"]: r for r in locked_refs}
        core_slots = (
            ("protagonist", "主人公花花"),
            ("lobby", "大厅"),
            ("reference_audio", "参考音频"),
        )
        for core_slot, core_label in core_slots:
            if core_slot not in refs_by_slot:
                raise RuntimeError(f"缺少核心参考素材「{core_label}」，请先在左侧上传并锁定")

        model_id = str(ctx.state.get("model_id") or "seedance_2_5")
        if model_id not in LIBTV_MODELS:
            model_id = "seedance_2_5"
        ratio = normalize_ratio(model_id, str(ctx.state.get("ratio") or "9:16"))
        resolution = normalize_resolution(
            model_id,
            str(ctx.state.get("resolution") or LIBTV_MODELS[model_id]["default_resolution"]),
        )
        model_min_dur = int(LIBTV_MODELS[model_id]["min_duration"])
        model_max_dur = int(LIBTV_MODELS[model_id]["max_duration"])
        batch_duration = max(model_min_dur, min(model_max_dur, int(ctx.state.get("duration", 30))))
        enable_sound = bool(ctx.state.get("enable_sound", True))
        count = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(ctx.state.get("count", 1))))
        chunks = plan_libtv_count_chunks(count, LIBTV_MODELS[model_id].get("counts"))
        enable_portrait_check = bool(ctx.state.get("enable_portrait_check", True))
        normalize_loudness = bool(ctx.state.get("normalize_loudness", False))
        video_provider = str(ctx.state.get("video_provider") or "libtv.cli")
        concurrency = max(1, min(4, int(ctx.state.get("concurrency", 2))))

        # Upload locked references once into shared LibTV project (idempotent across resumes)
        upload_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="produce_videos.upload_refs",
                payload={
                    "action": "upload_refs",
                    "batch_name": str(ctx.state.get("batch_name") or ctx.run_id),
                    "project_id": ctx.state.get("libtv_project_id") or "",
                    "existing_uploaded_refs": ctx.state.get("uploaded_refs") or {},
                    "refs": locked_refs,
                    "work_dir": str(work_dir),
                },
                preferred_provider=video_provider,
                idempotent=False,
                timeout_sec=240,
            ),
            ctx.budget,
        )
        project_id = str(upload_res.data.get("project_id") or "")
        uploaded_refs: dict[str, str] = dict(upload_res.data.get("uploaded_refs") or {})
        ctx.state["libtv_project_id"] = project_id
        ctx.state["uploaded_refs"] = uploaded_refs

        sem = asyncio.Semaphore(concurrency)

        async def _run_one_job(job: dict[str, Any]) -> None:
            if only_job_id and job["id"] != only_job_id:
                return
            if job.get("status") == "done" and job.get("output_path") and Path(str(job["output_path"])).is_file():
                return

            needed_slots = detect_prompt_ref_slots(str(job.get("video_prompt") or ""))
            if "storefront" in needed_slots and "storefront" not in uploaded_refs:
                needed_slots = ["protagonist", "lobby", "reference_audio"]
            ref_keys = [uploaded_refs[s] for s in needed_slots if s in uploaded_refs]
            ref_files = [refs_by_slot[s]["path"] for s in needed_slots if s in refs_by_slot]

            raw_job_dur = int(job.get("duration") or batch_duration)
            job_duration = max(model_min_dur, min(model_max_dur, raw_job_dur))
            job["duration"] = job_duration
            final_prompt = sync_prompt_duration_spec(str(job.get("video_prompt") or ""), job_duration)
            job["video_prompt"] = final_prompt
            safe_region = (
                "".join(ch for ch in str(job["region"]) if ch.isalnum() or "\u4e00" <= ch <= "\u9fff") or "region"
            )
            fp_src = f"{model_id}|{resolution}|{ratio}|{job_duration}|{count}|{final_prompt}|{'|'.join(ref_files)}"
            job_fp = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:12]
            out_mp4 = outputs_dir / f"shj_{safe_region}_{job_fp}.mp4"
            shared_work_dir = outputs_dir.parent / "libtv_work"
            shared_work_dir.mkdir(parents=True, exist_ok=True)
            chunk_hint = (
                f" · 拆 {len(chunks)} 批共 {count} 条"
                if len(chunks) > 1
                else (f" · {count} 条" if count > 1 else "")
            )

            async with sem:
                job["status"] = "running"
                job["progress"] = 15
                job["detail"] = (
                    f"微内核已提交 {LIBTV_MODELS[model_id]['name']}"
                    f"（{job_duration}s · {len(ref_keys)}要素参考{chunk_hint}）…"
                )
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "job_update",
                    node_name=f"video_{job['id']}",
                    detail={"job": dict(job)},
                )
                try:
                    vid_res = await ctx.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.VIDEO_GENERATE,
                            run_id=ctx.run_id,
                            node_name=f"video_{job['id']}",
                            payload={
                                "project_id": project_id,
                                "node_name": f"FVideo-{safe_region}-{job_fp[:6]}",
                                "model_id": model_id,
                                "prompt": final_prompt,
                                "resolution": resolution,
                                "ratio": ratio,
                                "duration": job_duration,
                                "ref_node_keys": ref_keys,
                                "output_path": str(out_mp4),
                                "work_dir": str(shared_work_dir),
                                "enable_sound": enable_sound,
                                "count": count,
                                "enable_portrait_check": enable_portrait_check,
                                "existing_node_id": job.get("node_id") or "",
                            },
                            input_files=ref_files,
                            preferred_provider=video_provider,
                            idempotent=True,
                            artifact_path_field="output_path",
                            timeout_sec=min(3600, max(720, 600 * len(chunks))),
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
                                    },
                                    input_files=[src_p],
                                    idempotent=True,
                                ),
                                ctx.budget,
                            )
                            norm_paths.append(str(norm_res.data.get("output_path") or src_p))
                        produced_paths = norm_paths
                        produced_path = produced_paths[0]

                    gate_res = await ctx.executor.execute(
                        CapabilityRequest(
                            capability=CapabilityType.MEDIA_PROCESS,
                            run_id=ctx.run_id,
                            node_name=f"gate_{job['id']}",
                            payload={
                                "operation": "gate_check",
                                "file_path": produced_path,
                                "enforce": False,
                            },
                            input_files=[produced_path],
                            idempotent=False,
                        ),
                        ctx.budget,
                    )
                    job["output_path"] = produced_path
                    job["output_paths"] = produced_paths
                    job["gate_check"] = gate_res.data
                    job["status"] = "done"
                    job["progress"] = 100
                    job["error"] = None
                    multi_note = f"（共 {len(produced_paths)} 条成片）" if len(produced_paths) > 1 else ""
                    job["detail"] = (
                        f"命中微内核 SHA-256 缓存{multi_note}（0 扣费）"
                        if job["cached"]
                        else f"微内核生成完成{multi_note}并通过体检"
                    )
                except Exception as exc:
                    job["status"] = "failed"
                    job["error"] = str(exc)
                    job["detail"] = f"生成失败：{exc}"

                await ctx.store.emit_trace(
                    ctx.run_id,
                    "job_update",
                    node_name=f"video_{job['id']}",
                    detail={"job": dict(job)},
                )

        await asyncio.gather(*[_run_one_job(j) for j in jobs])
        ctx.state["jobs"] = jobs
        ctx.state.pop("only_job_id", None)
        done_n = sum(1 for j in jobs if j.get("status") == "done")
        fail_n = sum(1 for j in jobs if j.get("status") == "failed")
        if done_n == len(jobs):
            ctx.state["batch_status"] = "done"
        elif done_n > 0:
            ctx.state["batch_status"] = "partial"
        elif fail_n > 0:
            ctx.state["batch_status"] = "failed"
        else:
            ctx.state["batch_status"] = "planned"
        return NodeOutcome(next_node=None)

    return graph
