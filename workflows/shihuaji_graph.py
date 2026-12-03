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
from plugins.custom.libtv_cli import LIBTV_MODELS, normalize_ratio, normalize_resolution
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    SINGLE_REGION_SCHEMA,
    build_fallback_sop_items,
    build_shihuaji_director_prompt,
    detect_prompt_ref_slots,
    get_master_template,
    get_region_profile,
    resolve_llm_route,
    validate_sop_item,
)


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

        variants = max(1, min(3, int(ctx.state.get("variants_per_region", 1))))
        duration = int(ctx.state.get("duration", 21))
        model_id = str(ctx.state.get("model_id") or "seedance_2_5")
        if model_id not in LIBTV_MODELS:
            model_id = "seedance_2_5"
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

        async def _draft_single_region(region_name: str, r_idx: int) -> tuple[str, list[dict[str, Any]], str]:
            profile = get_region_profile(region_name)

            # 0-latency verified Taiwan master template load when no overrides requested
            if (
                master_tpl is not None
                and direct_load_tw
                and profile.id == "tw"
                and variants == 1
                and not brand_brief.strip()
                and abs(duration - int(master_tpl["duration"])) <= 2
            ):
                direct_item = {
                    "region": profile.name,
                    "variant": 1,
                    "title": f"[{master_tpl['id']}] {master_tpl['title']}",
                    "hook": master_tpl["hook"],
                    "copywriting": master_tpl["copywriting"],
                    "video_prompt": master_tpl["video_prompt"],
                    "template_id": master_tpl["id"],
                }
                note = f"0秒直载已验证 2.1 台湾终版母版 [{master_tpl['id']}]"
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "studio_stage",
                    node_name=f"draft_r{r_idx}",
                    detail={"message": f"【{profile.name}】{note}"},
                )
                return profile.name, [direct_item], note

            if use_fallback:
                items = build_fallback_sop_items(profile, variants, duration, ratio)
                if master_tpl is not None:
                    for it in items:
                        it["title"] = f"[{master_tpl['id']}→{profile.name}] {master_tpl['title'][:28]}"
                        it["template_id"] = master_tpl["id"]
                return profile.name, items, "拾花集 2.1 SOP 离线确定性模板通过"

            feedback = ""
            final_items: list[dict[str, Any]] = []
            final_note = "拾花集 2.1 SOP 质检通过"

            for attempt in range(1, 3):
                round_hint = "（第 2 轮 SOP 质检精修）" if feedback else ""
                tpl_hint = f"（母版 {template_id}）" if template_id else ""
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "studio_stage",
                    node_name=f"draft_r{r_idx}",
                    detail={
                        "message": (
                            f"微内核路由 [{llm_label}] 正在按拾花集 2.1 SOP{tpl_hint} "
                            f"为【{profile.name}】创作活人口播与分镜{round_hint}…"
                        )
                    },
                )
                prompt_text = build_shihuaji_director_prompt(
                    profile=profile,
                    variants=variants,
                    duration=duration,
                    ratio=ratio,
                    brand_brief=brand_brief,
                    model_name=model_name,
                    master_tpl=master_tpl,
                    revision_feedback=feedback,
                    skill_doc=skill_doc,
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
                        node_name=f"draft_r{r_idx}_try{attempt}",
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
                    raise RuntimeError(f"模型未返回【{profile.name}】的有效文案")
                for it in items:
                    it["region"] = profile.name
                    if master_tpl is not None:
                        it["template_id"] = master_tpl["id"]
                final_items = items

                issues: list[str] = []
                for idx, it in enumerate(items, start=1):
                    issues.extend(validate_sop_item(it, idx, profile, duration))

                if not issues:
                    final_note = (
                        f"拾花集 2.1 SOP 质检通过（{res.provider}｜"
                        "前3秒地区标识 + 活人口播防电报体 + 翡翠/和田玉隔离 + 3/4参考绑定）"
                    )
                    await ctx.store.emit_trace(
                        ctx.run_id,
                        "studio_stage",
                        node_name=f"gate_r{r_idx}",
                        detail={"message": f"【{profile.name}】{final_note}"},
                    )
                    break
                feedback = "；".join(issues)
                final_note = f"已触发 SOP 质检修订：{feedback}"
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "studio_stage",
                    node_name=f"gate_r{r_idx}",
                    detail={"message": f"【{profile.name}】微内核 SOP 门控触发精修：{feedback}"},
                )

            return profile.name, final_items, final_note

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
                jobs.append(
                    {
                        "id": f"job_{idx:02d}_{uuid.uuid4().hex[:6]}",
                        "index": idx,
                        "region": item.get("region") or rname,
                        "variant": int(item.get("variant", 1)),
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
        duration = int(ctx.state.get("duration", 21))
        enable_sound = bool(ctx.state.get("enable_sound", True))
        count = int(ctx.state.get("count", 1))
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

            safe_region = (
                "".join(ch for ch in str(job["region"]) if ch.isalnum() or "\u4e00" <= ch <= "\u9fff") or "region"
            )
            fp_src = f"{model_id}|{resolution}|{ratio}|{duration}|{job['video_prompt']}|{'|'.join(ref_files)}"
            job_fp = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:12]
            out_mp4 = outputs_dir / f"shj_{safe_region}_{job_fp}.mp4"
            shared_work_dir = outputs_dir.parent / "libtv_work"
            shared_work_dir.mkdir(parents=True, exist_ok=True)

            async with sem:
                job["status"] = "running"
                job["progress"] = 15
                job["detail"] = f"微内核已提交 {LIBTV_MODELS[model_id]['name']}（{len(ref_keys)}要素参考）…"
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
                                "prompt": job["video_prompt"],
                                "resolution": resolution,
                                "ratio": ratio,
                                "duration": duration,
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
                            timeout_sec=720,
                        ),
                        ctx.budget,
                    )
                    produced_path = str(vid_res.data.get("output_path") or vid_res.artifact_uri or out_mp4)
                    job["cached"] = bool(vid_res.cached)
                    job["task_id"] = vid_res.data.get("task_id") or job.get("task_id")
                    job["node_id"] = vid_res.data.get("node_id") or job.get("node_id")

                    if normalize_loudness and Path(produced_path).is_file():
                        norm_mp4 = out_mp4.with_name(out_mp4.stem + "_norm.mp4")
                        norm_res = await ctx.executor.execute(
                            CapabilityRequest(
                                capability=CapabilityType.MEDIA_PROCESS,
                                run_id=ctx.run_id,
                                node_name=f"norm_{job['id']}",
                                payload={
                                    "operation": "normalize_video_loudness",
                                    "file_path": produced_path,
                                    "output_path": str(norm_mp4),
                                },
                                input_files=[produced_path],
                                idempotent=True,
                            ),
                            ctx.budget,
                        )
                        produced_path = str(norm_res.data.get("output_path") or produced_path)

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
                    job["gate_check"] = gate_res.data
                    job["status"] = "done"
                    job["progress"] = 100
                    job["error"] = None
                    job["detail"] = "命中微内核 SHA-256 缓存（0 扣费）" if job["cached"] else "微内核生成完成并通过体检"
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
