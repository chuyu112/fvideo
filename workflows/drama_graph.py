from __future__ import annotations

from pathlib import Path
from typing import Any

from kernel.graph import ExecutionContext, WorkflowGraph
from kernel.guard import QuotaExceededError
from kernel.models import CapabilityRequest, CapabilityType, NodeOutcome
from kernel.skills import SkillLoader
from workflows.schemas import DRAMA_SCRIPT_SCHEMA, write_srt_file


def build_drama_graph(skills_dir: str | Path = "skills") -> WorkflowGraph:
    """
    流水线 A（workflow = 'drama'）：有声小说 -> 视频广播剧。
    核心护栏：
    - 85%-90% 画面走静帧 + 本地 FFmpeg Ken Burns 动效，严格先声后画定死时间轴；
    - 全局资产库（structured_facts: assets.characters / assets.scenes / assets.props）跨集查重零重复生成；
    - hero_shot 动态视频受配额硬限制（默认 <= 3）+ 必须经人工审批断点确认；
    - 可选成片前人工检查点，允许人工覆盖单图/单音后复用缓存直接合片。
    """
    graph = WorkflowGraph(name="drama", entry_node="breakdown_script", max_retries=2)
    skill_loader = SkillLoader(skills_dir=skills_dir)

    def _work_dir(ctx: ExecutionContext) -> Path:
        base = Path(ctx.state.get("work_dir") or f"workspace/runs/{ctx.run_id}")
        base.mkdir(parents=True, exist_ok=True)
        return base

    @graph.node("breakdown_script")
    async def breakdown_script(ctx: ExecutionContext) -> NodeOutcome:
        novel_text = str(ctx.state.get("novel_text") or "").strip()
        if not novel_text and ctx.state.get("novel_path"):
            novel_text = Path(str(ctx.state["novel_path"])).read_text(encoding="utf-8").strip()
        if not novel_text:
            raise ValueError("drama workflow requires state['novel_text'] or state['novel_path']")

        skill_block = ""
        try:
            skill_block = skill_loader.activate("drama_style").render_for_context() + "\n\n"
        except Exception:
            skill_block = ""

        limits = ctx.budget.setdefault("limits", {})
        max_hero = int(limits.setdefault("hero_video_shots", 3))
        prompt = (
            f"{skill_block}"
            f"请将下方小说拆解为严格符合 JSON Schema 的视频广播剧分镜脚本，"
            f"确保全集 hero_shot=true 镜头不超过 {max_hero} 个（优先给前 3 秒钩子与核心高潮）。\n"
            f"小说原文：\n{novel_text}"
        )
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=ctx.run_id,
                node_name="breakdown_script",
                payload={"prompt": prompt, "novel_text": novel_text, "max_hero_shots": max_hero},
                output_schema=DRAMA_SCRIPT_SCHEMA,
                idempotent=True,
            ),
            ctx.budget,
        )
        script = res.data

        # Deterministic hero_shot count guard (either hard-enforce or auto-cap based on flag)
        hero_shots = [
            shot
            for seg in script.get("segments") or []
            for shot in seg.get("shots") or []
            if shot.get("hero_shot")
        ]
        if len(hero_shots) > max_hero:
            if bool(ctx.state.get("strict_hero_quota_error", False)):
                raise QuotaExceededError(
                    f"剧本标记的 hero_shot 数量 ({len(hero_shots)}) 超过配额上限 ({max_hero})"
                )
            for excess in hero_shots[max_hero:]:
                excess["hero_shot"] = False
                excess["demoted_from_hero"] = True

        ctx.state["script"] = script
        return NodeOutcome(next_node="sync_global_assets")

    @graph.node("sync_global_assets")
    async def sync_global_assets(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        script = ctx.state["script"]
        assets_dir = Path(ctx.state.get("assets_library_dir") or (work_dir / "assets_library"))
        assets_dir.mkdir(parents=True, exist_ok=True)
        resolved_assets: dict[str, dict[str, str]] = {"characters": {}, "scenes": {}, "props": {}}

        async def _ensure_asset(namespace: str, bucket: str, name: str, prompt_desc: str) -> str:
            fact = await ctx.store.get_fact(namespace, name)
            if fact and fact.get("artifact_path"):
                p = Path(str(fact["artifact_path"]))
                if p.is_file() and p.stat().st_size > 0:
                    return str(p)
            out_png = str(assets_dir / bucket / f"{name}.png")
            res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.IMAGE_GENERATE,
                    run_id=ctx.run_id,
                    node_name=f"sync_assets.{bucket}.{name}",
                    payload={
                        "name": f"{bucket}_{name}",
                        "prompt": prompt_desc,
                        "output_path": out_png,
                        "ratio": str(ctx.state.get("ratio") or "16:9"),
                        "run": True,
                    },
                    idempotent=True,
                    artifact_path_field="image_path",
                ),
                ctx.budget,
            )
            img_path = str(res.artifact_uri or res.data.get("image_path") or res.data.get("output_path") or out_png)
            await ctx.store.put_fact(
                namespace,
                name,
                {"name": name, "artifact_path": img_path, "prompt": prompt_desc},
                run_id=ctx.run_id,
            )
            return img_path

        for ch in script.get("characters") or []:
            resolved_assets["characters"][ch["name"]] = await _ensure_asset(
                "assets.characters", "characters", ch["name"], ch["appearance"]
            )
        for sc in script.get("scenes") or []:
            resolved_assets["scenes"][sc["name"]] = await _ensure_asset(
                "assets.scenes", "scenes", sc["name"], sc["description"]
            )
        for pr in script.get("props") or []:
            resolved_assets["props"][pr["name"]] = await _ensure_asset(
                "assets.props", "props", pr["name"], pr.get("description") or pr["name"]
            )

        ctx.state["resolved_assets"] = resolved_assets
        return NodeOutcome(next_node="generate_audio_first")

    @graph.node("generate_audio_first")
    async def generate_audio_first(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        script = ctx.state["script"]
        segment_audios: dict[str, dict[str, Any]] = dict(ctx.state.get("segment_audios") or {})
        timeline_cursor_ms = 0

        for seg in script.get("segments") or []:
            seg_id = str(seg["segment_id"])
            if seg_id not in segment_audios:
                out_wav = str(work_dir / "audio" / f"{seg_id}_voice.wav")
                res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.AUDIO_GENERATE,
                        run_id=ctx.run_id,
                        node_name=f"audio_first.{seg_id}",
                        payload={
                            "mode": "tts",
                            "scenario": "omni-dubbing",
                            "prompt": seg["dialogue_script"],
                            "emotion": seg.get("emotion", ""),
                            "bgm_cue": seg.get("bgm_cue", ""),
                            "output_path": out_wav,
                            "run": True,
                        },
                        idempotent=True,
                        artifact_path_field="audio_path",
                    ),
                    ctx.budget,
                )
                voice_uri = str(res.artifact_uri or res.data.get("audio_path") or res.data.get("output_path"))
                probe_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name=f"audio_first.probe.{seg_id}",
                        payload={"operation": "probe", "file_path": voice_uri},
                        input_files=[voice_uri],
                        idempotent=True,
                    ),
                    ctx.budget,
                )
                segment_audios[seg_id] = {
                    "voice_path": voice_uri,
                    "bgm_path": res.data.get("bgm_path"),
                    "sfx_path": res.data.get("sfx_path"),
                    "duration_ms": max(500, int(probe_res.data["duration_ms"])),
                }

            # Deterministically lock every shot's exact start_ms / end_ms / duration_ms from audio duration
            seg_dur_ms = int(segment_audios[seg_id]["duration_ms"])
            shots = list(seg.get("shots") or [])
            weights = [max(0.1, float(s.get("weight", 1.0))) for s in shots]
            total_w = sum(weights)
            remaining_ms = seg_dur_ms
            seg_cursor = timeline_cursor_ms
            for idx, (shot, w) in enumerate(zip(shots, weights, strict=True)):
                if idx == len(shots) - 1:
                    shot_dur_ms = max(500, remaining_ms)
                else:
                    shot_dur_ms = max(500, round(seg_dur_ms * (w / total_w)))
                    remaining_ms = max(500, remaining_ms - shot_dur_ms)
                shot["start_ms"] = seg_cursor
                shot["end_ms"] = seg_cursor + shot_dur_ms
                shot["duration_ms"] = shot_dur_ms
                seg_cursor += shot_dur_ms
            timeline_cursor_ms += seg_dur_ms

        ctx.state["segment_audios"] = segment_audios
        ctx.state["total_duration_ms"] = timeline_cursor_ms
        return NodeOutcome(next_node="render_standard_shots")

    @graph.node("render_standard_shots")
    async def render_standard_shots(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        script = ctx.state["script"]
        resolved_assets = ctx.state.get("resolved_assets") or {}
        shot_clips: dict[str, str] = dict(ctx.state.get("shot_clips") or {})
        width = int(ctx.state.get("width", 1280))
        height = int(ctx.state.get("height", 720))
        fps = int(ctx.state.get("fps", 24))

        for seg in script.get("segments") or []:
            for shot in seg.get("shots") or []:
                shot_id = str(shot["shot_id"])
                if shot.get("hero_shot") or shot_id in shot_clips:
                    continue

                ref_files: list[str] = []
                for cname in shot.get("character_names") or []:
                    cpath = (resolved_assets.get("characters") or {}).get(cname)
                    if cpath and Path(cpath).is_file():
                        ref_files.append(cpath)
                sname = shot.get("scene_name")
                if sname:
                    spath = (resolved_assets.get("scenes") or {}).get(sname)
                    if spath and Path(spath).is_file():
                        ref_files.append(spath)

                frame_png = str(work_dir / "visuals" / f"{shot_id}.png")
                img_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.IMAGE_GENERATE,
                        run_id=ctx.run_id,
                        node_name=f"render_std.img.{shot_id}",
                        payload={
                            "name": f"frame_{shot_id}",
                            "prompt": shot["visual_prompt"],
                            "output_path": frame_png,
                            "ratio": str(ctx.state.get("ratio") or "16:9"),
                            "run": True,
                        },
                        input_files=ref_files,
                        idempotent=True,
                        artifact_path_field="image_path",
                    ),
                    ctx.budget,
                )
                img_uri = str(
                    img_res.artifact_uri or img_res.data.get("image_path") or img_res.data.get("output_path")
                )

                clip_mp4 = str(work_dir / "visuals" / f"{shot_id}_kb.mp4")
                kb_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name=f"render_std.kb.{shot_id}",
                        payload={
                            "operation": "render_ken_burns",
                            "file_path": img_uri,
                            "duration_ms": int(shot["duration_ms"]),
                            "motion_type": str(shot.get("motion_type") or "zoom_in"),
                            "width": width,
                            "height": height,
                            "fps": fps,
                            "output_path": clip_mp4,
                        },
                        input_files=[img_uri],
                        idempotent=True,
                        artifact_path_field="output_path",
                    ),
                    ctx.budget,
                )
                shot_clips[shot_id] = str(kb_res.data["output_path"])

        ctx.state["shot_clips"] = shot_clips
        return NodeOutcome(next_node="approve_hero_shots")

    @graph.node("approve_hero_shots")
    async def approve_hero_shots(ctx: ExecutionContext) -> NodeOutcome:
        script = ctx.state["script"]
        shot_clips = ctx.state.get("shot_clips") or {}
        pending_heroes = [
            {
                "shot_id": shot["shot_id"],
                "duration_ms": shot["duration_ms"],
                "visual_prompt": shot["visual_prompt"],
            }
            for seg in script.get("segments") or []
            for shot in seg.get("shots") or []
            if shot.get("hero_shot") and str(shot["shot_id"]) not in shot_clips
        ]
        if not pending_heroes:
            return NodeOutcome(next_node="human_preview_checkpoint")

        # High-cost video generation ALWAYS pauses for explicit human confirmation first
        return NodeOutcome(
            next_node="generate_hero_shots",
            pause_for_approval=True,
            approval_reason=(
                f"即将调用高成本动态视频模型生成 {len(pending_heroes)} 个 Hero Shot，"
                "请人工确认清单与预算后放行"
            ),
            approval_payload={
                "hero_shot_count": len(pending_heroes),
                "budget_limits": ctx.budget.get("limits", {}),
                "shots": pending_heroes,
            },
        )

    @graph.node("generate_hero_shots")
    async def generate_hero_shots(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        script = ctx.state["script"]
        shot_clips: dict[str, str] = dict(ctx.state.get("shot_clips") or {})

        # Resume POLLING task if woken up by Watchdog
        if ctx.poll_meta and ctx.poll_meta.get("external_task_id"):
            provider_name = str(ctx.poll_meta.get("provider") or "")
            task_id = str(ctx.poll_meta["external_task_id"])
            shot_id = str(ctx.poll_meta["shot_id"])
            provider = ctx.executor.router._snapshot.providers.get(provider_name)
            if provider is None:
                raise RuntimeError(f"Polling provider unavailable: {provider_name}")
            polled = await provider.poll_status(task_id)
            if polled is None or polled.status != "completed":
                return NodeOutcome(pending_poll=True, poll_meta=ctx.poll_meta)
            video_uri = polled.artifact_uri or polled.data.get("video_path") or polled.data.get("output_path")
            if not video_uri:
                raise RuntimeError(f"Async hero shot {shot_id} completed without video_path/artifact_uri")
            shot_clips[shot_id] = str(video_uri)
            ctx.state["shot_clips"] = shot_clips

        for seg in script.get("segments") or []:
            for shot in seg.get("shots") or []:
                shot_id = str(shot["shot_id"])
                if not shot.get("hero_shot") or shot_id in shot_clips:
                    continue

                out_mp4 = str(work_dir / "visuals" / f"{shot_id}_hero.mp4")
                dur_sec = max(4, min(30, round(int(shot["duration_ms"]) / 1000.0)))
                res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.VIDEO_GENERATE,
                        run_id=ctx.run_id,
                        node_name=f"generate_hero.{shot_id}",
                        payload={
                            "name": f"hero_{shot_id}",
                            "prompt": shot["visual_prompt"],
                            "duration": dur_sec,
                            "ratio": str(ctx.state.get("ratio") or "16:9"),
                            "output_path": out_mp4,
                            "run": True,
                        },
                        idempotent=True,
                        artifact_path_field="video_path",
                        quota_bucket="hero_video_shots",
                        quota_cost=1,
                    ),
                    ctx.budget,
                )
                if res.status == "pending_poll" and res.external_task_id:
                    ctx.state["shot_clips"] = shot_clips
                    return NodeOutcome(
                        pending_poll=True,
                        poll_meta={
                            "provider": res.provider,
                            "external_task_id": res.external_task_id,
                            "shot_id": shot_id,
                            "poll_after_sec": res.poll_after_sec,
                        },
                    )
                video_uri = str(res.artifact_uri or res.data.get("video_path") or res.data.get("output_path"))
                shot_clips[shot_id] = video_uri
                ctx.state["shot_clips"] = shot_clips

        return NodeOutcome(next_node="human_preview_checkpoint")

    @graph.node("human_preview_checkpoint")
    async def human_preview_checkpoint(ctx: ExecutionContext) -> NodeOutcome:
        if bool(ctx.state.get("skip_preview_checkpoint", False)):
            return NodeOutcome(next_node="mix_assemble_and_gate")
        return NodeOutcome(
            next_node="mix_assemble_and_gate",
            pause_for_approval=True,
            approval_reason="所有静帧动效、Hero Shot 与音轨已就绪，可本地预览或替换素材后确认进入最终混音合片",
            approval_payload={
                "shot_clips": ctx.state.get("shot_clips") or {},
                "segment_audios": ctx.state.get("segment_audios") or {},
            },
        )

    @graph.node("mix_assemble_and_gate")
    async def mix_assemble_and_gate(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        script = ctx.state["script"]
        shot_clips: dict[str, str] = ctx.state.get("shot_clips") or {}
        segment_audios: dict[str, dict[str, Any]] = ctx.state.get("segment_audios") or {}

        segment_final_clips: list[str] = []
        srt_entries: list[dict[str, Any]] = []

        for seg in script.get("segments") or []:
            seg_id = str(seg["segment_id"])
            seg_shots = list(seg.get("shots") or [])
            ordered_visuals = [shot_clips[str(s["shot_id"])] for s in seg_shots]
            seg_visual_mp4 = str(work_dir / f"{seg_id}_visual.mp4")

            concat_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name=f"assemble.concat_vis.{seg_id}",
                    payload={
                        "operation": "concat_videos",
                        "file_path": ordered_visuals[0],
                        "video_paths": ordered_visuals,
                        "output_path": seg_visual_mp4,
                    },
                    input_files=ordered_visuals,
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )

            aud = segment_audios[seg_id]
            mixed_wav = str(work_dir / "audio" / f"{seg_id}_mixed.wav")
            mix_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name=f"assemble.duck_mix.{seg_id}",
                    payload={
                        "operation": "mix_with_ducking",
                        "file_path": aud["voice_path"],
                        "bgm_path": aud.get("bgm_path") or ctx.state.get("bgm_path"),
                        "sfx_path": aud.get("sfx_path"),
                        "output_path": mixed_wav,
                        "target_lufs": -14.0,
                    },
                    input_files=[str(aud["voice_path"])],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )

            seg_mux_mp4 = str(work_dir / f"{seg_id}_muxed.mp4")
            mux_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name=f"assemble.mux.{seg_id}",
                    payload={
                        "operation": "mux_audio_video",
                        "file_path": concat_res.data["output_path"],
                        "audio_path": mix_res.data["output_path"],
                        "output_path": seg_mux_mp4,
                        "normalize_loudness": True,
                    },
                    input_files=[str(concat_res.data["output_path"]), str(mix_res.data["output_path"])],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            segment_final_clips.append(str(mux_res.data["output_path"]))

            for s in seg_shots:
                sub_txt = str(s.get("subtitle") or "").strip()
                if sub_txt:
                    srt_entries.append(
                        {
                            "start_sec": float(s["start_ms"]) / 1000.0,
                            "end_sec": float(s["end_ms"]) / 1000.0,
                            "text": sub_txt,
                        }
                    )

        merged_mp4 = str(work_dir / "drama_merged.mp4")
        merge_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="assemble.concat_all",
                payload={
                    "operation": "concat_videos",
                    "file_path": segment_final_clips[0],
                    "video_paths": segment_final_clips,
                    "output_path": merged_mp4,
                },
                input_files=segment_final_clips,
                idempotent=True,
                artifact_path_field="output_path",
            ),
            ctx.budget,
        )

        final_mp4 = str(ctx.state.get("output_path") or (work_dir / "final_drama.mp4"))
        if srt_entries:
            srt_path = write_srt_file(srt_entries, work_dir / "drama_subtitles.srt")
            ctx.state["srt_path"] = srt_path
            sub_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name="assemble.burn_subs",
                    payload={
                        "operation": "burn_subtitles",
                        "file_path": merge_res.data["output_path"],
                        "output_path": final_mp4,
                        "srt_path": srt_path,
                    },
                    input_files=[str(merge_res.data["output_path"]), srt_path],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            final_uri = str(sub_res.data["output_path"])
        else:
            final_uri = str(merge_res.data["output_path"])

        gate_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="assemble.gate_check",
                payload={
                    "operation": "gate_check",
                    "file_path": final_uri,
                    "max_av_drift_sec": 0.5,
                    "max_silence_sec": 3.0,
                    "lufs_range": [-16.0, -12.0],
                    "max_true_peak_dbtp": -1.0,
                    "enforce": True,
                },
                input_files=[final_uri],
                idempotent=False,
            ),
            ctx.budget,
        )
        ctx.state["final_output_path"] = final_uri
        ctx.state["gate_report"] = gate_res.data
        return NodeOutcome(next_node=None)

    return graph
