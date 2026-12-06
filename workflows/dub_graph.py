from __future__ import annotations

from pathlib import Path
from typing import Any

from kernel.graph import ExecutionContext, WorkflowGraph
from kernel.models import CapabilityRequest, CapabilityType, NodeOutcome
from kernel.skills import SkillLoader
from workflows.schemas import (
    DUB_DIALOGUE_SCHEMA,
    DUB_TRANSLATION_SCHEMA,
    validate_dub_speech_rates,
    write_srt_file,
)


def build_dub_graph(skills_dir: str | Path = "skills") -> WorkflowGraph:
    """
    流水线 B（workflow = 'dub'）：外语视频（韩综 / 日漫 / 英文访谈 / 日语对话）-> 中文翻配。
    核心护栏：30-90s 切片 + 背景/笑声/BGM 音轨保护 + 3.5-4.8 字/秒硬校验（超标最多重写 2 次）+ 题材路由 + 字幕与体检。
    """
    graph = WorkflowGraph(name="dub", entry_node="probe_and_slice", max_retries=2)
    skill_loader = SkillLoader(skills_dir=skills_dir)

    def _work_dir(ctx: ExecutionContext) -> Path:
        base = Path(ctx.state.get("work_dir") or f"workspace/runs/{ctx.run_id}")
        base.mkdir(parents=True, exist_ok=True)
        return base

    @graph.node("probe_and_slice")
    async def probe_and_slice(ctx: ExecutionContext) -> NodeOutcome:
        src_video = str(ctx.state.get("input_video") or "").strip()
        if not src_video:
            raise ValueError("dub workflow requires state['input_video']")
        work_dir = _work_dir(ctx)
        segment_sec = float(ctx.state.get("segment_sec", 60.0))

        probe_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="probe_and_slice.probe",
                payload={"operation": "probe", "file_path": src_video},
                input_files=[src_video],
                idempotent=True,
            ),
            ctx.budget,
        )
        ctx.state["source_probe"] = probe_res.data

        slice_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="probe_and_slice.slice",
                payload={
                    "operation": "slice_video",
                    "file_path": src_video,
                    "output_dir": str(work_dir / "segments"),
                    "segment_sec": segment_sec,
                },
                input_files=[src_video],
                idempotent=True,
            ),
            ctx.budget,
        )
        ctx.state["segments"] = slice_res.data["segments"]
        return NodeOutcome(next_node="separate_stems")

    @graph.node("separate_stems")
    async def separate_stems(ctx: ExecutionContext) -> NodeOutcome:
        genre = str(ctx.state.get("genre") or "variety").lower()
        preserve_bg = genre in {"variety", "anime"}
        segments = list(ctx.state.get("segments") or [])
        stems_by_seg: dict[str, dict[str, Any]] = {}

        for seg in segments:
            seg_idx = str(seg["index"])
            seg_path = str(seg["path"])
            try:
                res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.AUDIO_SEPARATE,
                        run_id=ctx.run_id,
                        node_name=f"separate_stems.seg_{seg_idx}",
                        payload={"file_path": seg_path, "preserve_background": preserve_bg},
                        input_files=[seg_path],
                        idempotent=True,
                    ),
                    ctx.budget,
                )
                stems_by_seg[seg_idx] = {
                    "vocals_path": res.data.get("vocals_path"),
                    "background_path": res.data.get("background_path"),
                    "separated": True,
                }
            except Exception as exc:
                # 清晰单/双人访谈允许直接走 video_translate，韩综/日漫要求保留背景笑声轨时显式记录降级原因
                if preserve_bg and not bool(ctx.state.get("allow_missing_separator", False)):
                    raise RuntimeError(
                        f"题材 '{genre}' 严禁丢弃原背景笑声/音效轨，但 audio.separate 不可用: {exc}"
                    ) from exc
                stems_by_seg[seg_idx] = {
                    "vocals_path": None,
                    "background_path": None,
                    "separated": False,
                    "note": str(exc),
                }

        ctx.state["stems"] = stems_by_seg
        return NodeOutcome(next_node="analyze_dialogue")

    @graph.node("analyze_dialogue")
    async def analyze_dialogue(ctx: ExecutionContext) -> NodeOutcome:
        skill_block = ""
        try:
            skill_block = skill_loader.activate("dub_variety_anime").render_for_context() + "\n\n"
        except Exception:
            skill_block = ""

        genre = str(ctx.state.get("genre") or "variety")
        segments = list(ctx.state.get("segments") or [])
        dialogue_by_seg: dict[str, dict[str, Any]] = {}

        for seg in segments:
            seg_idx = str(seg["index"])
            seg_path = str(seg["path"])
            prompt = (
                f"{skill_block}"
                f"请对以下 {genre} 外语切片做只读拉片分析（禁止执行 shell 命令），逐句输出说话人 speaker_id、"
                "精确起止时间 start_sec/end_sec/duration_sec、情绪 emotion、原句 original_text 及是否含底部外语硬字幕。"
            )
            res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.VISION_ANALYZE,
                    run_id=ctx.run_id,
                    node_name=f"analyze_dialogue.seg_{seg_idx}",
                    payload={"prompt": prompt, "video_path": seg_path, "genre": genre},
                    input_files=[seg_path],
                    output_schema=DUB_DIALOGUE_SCHEMA,
                    idempotent=True,
                ),
                ctx.budget,
            )
            dialogue_by_seg[seg_idx] = res.data

        ctx.state["dialogue"] = dialogue_by_seg
        ctx.state.setdefault("translation_attempt", 0)
        return NodeOutcome(next_node="translate_and_validate")

    @graph.node("translate_and_validate")
    async def translate_and_validate(ctx: ExecutionContext) -> NodeOutcome:
        skill_block = ""
        try:
            skill_block = skill_loader.activate("dub_variety_anime").render_for_context() + "\n\n"
        except Exception:
            skill_block = ""

        genre = str(ctx.state.get("genre") or "variety")
        dialogue_by_seg: dict[str, dict[str, Any]] = ctx.state.get("dialogue") or {}
        translations_by_seg: dict[str, list[dict[str, Any]]] = dict(ctx.state.get("translations") or {})
        all_violations: list[dict[str, Any]] = []
        max_rewrites = int(ctx.state.get("max_translation_rewrites", 2))

        for seg_idx, dlg in dialogue_by_seg.items():
            lines = list(dlg.get("lines") or [])
            violations: list[dict[str, Any]] = []
            seg_trans: list[dict[str, Any]] = []

            for attempt in range(max_rewrites + 1):
                feedback = (
                    f"\n【上一轮语速硬校验未通过（须把超标句字数压入目标区间）】\n{violations}\n"
                    if violations
                    else ""
                )
                prompt = (
                    f"{skill_block}"
                    f"题材：{genre}。请将下列台词改写为地道自然的中文口语，"
                    "每句发声字数除以 duration_sec 必须严格落在 3.5~4.8 字/秒。"
                    f"\n台词列表：{lines}{feedback}"
                )
                res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_STRUCTURED,
                        run_id=ctx.run_id,
                        node_name=f"translate_seg_{seg_idx}_try_{attempt}",
                        payload={
                            "prompt": prompt,
                            "lines": lines,
                            "genre": genre,
                            "attempt": attempt,
                            "violations": violations,
                        },
                        output_schema=DUB_TRANSLATION_SCHEMA,
                        idempotent=True,
                    ),
                    ctx.budget,
                )
                seg_trans = list(res.data.get("translations") or [])
                violations = validate_dub_speech_rates(lines, seg_trans)
                if not violations:
                    break

            translations_by_seg[seg_idx] = seg_trans
            if violations:
                for v in violations:
                    all_violations.append({"segment": seg_idx, **v})

        ctx.state["translations"] = translations_by_seg
        ctx.state["translation_violations"] = all_violations

        if all_violations and not bool(ctx.state.get("translation_override_approved", False)):
            return NodeOutcome(
                next_node="route_and_dub",
                pause_for_approval=True,
                approval_reason=(
                    f"仍有 {len(all_violations)} 句译文超过 3.5–4.8 字/秒硬校验"
                    f"（已重试 {max_rewrites} 次），需人工审校确认"
                ),
                approval_payload={"violations": all_violations},
            )

        return NodeOutcome(next_node="route_and_dub")

    @graph.node("route_and_dub")
    async def route_and_dub(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        genre = str(ctx.state.get("genre") or "variety").lower()
        use_video_translate = genre in {"interview", "calm_dialogue"}
        segments = list(ctx.state.get("segments") or [])
        stems = ctx.state.get("stems") or {}
        dialogue_by_seg = ctx.state.get("dialogue") or {}
        translations_by_seg = ctx.state.get("translations") or {}
        dubbed_videos: dict[str, str] = dict(ctx.state.get("dubbed_segment_videos") or {})

        # Resume POLLING task if woken up by Watchdog
        if ctx.poll_meta and ctx.poll_meta.get("external_task_id"):
            provider_name = str(ctx.poll_meta.get("provider") or "")
            task_id = str(ctx.poll_meta["external_task_id"])
            pending_seg_idx = str(ctx.poll_meta["segment_index"])
            provider = ctx.executor.router._snapshot.providers.get(provider_name)
            if provider is None:
                raise RuntimeError(f"Polling provider unavailable: {provider_name}")
            polled = await provider.poll_status(task_id)
            if polled is None or polled.status != "completed":
                return NodeOutcome(pending_poll=True, poll_meta=ctx.poll_meta)

            out_media = polled.artifact_uri or polled.data.get("output_path") or polled.data.get("audio_path")
            if not out_media:
                raise RuntimeError("Completed async dubbing job did not return artifact_uri/output_path")
            seg_info = next(s for s in segments if str(s["index"]) == pending_seg_idx)
            dubbed_videos[pending_seg_idx] = await _finalize_segment_audio_mix(
                ctx=ctx,
                work_dir=work_dir,
                seg_info=seg_info,
                dub_artifact=str(out_media),
                stem_info=stems.get(pending_seg_idx) or {},
                is_direct_video=use_video_translate and str(out_media).lower().endswith(".mp4"),
            )
            ctx.state["dubbed_segment_videos"] = dubbed_videos

        for seg in segments:
            seg_idx = str(seg["index"])
            if seg_idx in dubbed_videos:
                continue

            seg_path = str(seg["path"])
            stem_info = stems.get(seg_idx) or {}
            lines = (dialogue_by_seg.get(seg_idx) or {}).get("lines") or []
            trans = translations_by_seg.get(seg_idx) or []
            trans_map = {str(t["line_id"]): str(t["zh_text"]) for t in trans}

            if use_video_translate:
                dub_payload: dict[str, Any] = {
                    "mode": "video_translate",
                    "target_language": "zh",
                    "node_id": ctx.state.get("source_node_id") or f"seg_{seg_idx}",
                    "file_path": seg_path,
                    "script_lines": [
                        {
                            "start_sec": ln["start_sec"],
                            "end_sec": ln["end_sec"],
                            "text": trans_map.get(str(ln["line_id"]), ""),
                        }
                        for ln in lines
                    ],
                    "output_path": str(work_dir / f"dub_seg_{seg_idx}.wav"),
                }
            else:
                timeline_script = "\n".join(
                    (
                        f"[{ln['start_sec']:.2f}s-{ln['end_sec']:.2f}s]"
                        f"[{ln['speaker_id']}]: {trans_map.get(str(ln['line_id']), '')}"
                    )
                    for ln in lines
                )
                dub_payload = {
                    "mode": "tts",
                    "scenario": "omni-dubbing",
                    "prompt": timeline_script,
                    "voice_ref_path": stem_info.get("vocals_path"),
                    "output_path": str(work_dir / f"dub_voice_seg_{seg_idx}.wav"),
                    "run": True,
                }

            res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.AUDIO_DUB,
                    run_id=ctx.run_id,
                    node_name=f"route_and_dub.seg_{seg_idx}",
                    payload=dub_payload,
                    input_files=[seg_path],
                    idempotent=True,
                ),
                ctx.budget,
            )
            if res.status == "pending_poll" and res.external_task_id:
                ctx.state["dubbed_segment_videos"] = dubbed_videos
                return NodeOutcome(
                    pending_poll=True,
                    poll_meta={
                        "provider": res.provider,
                        "external_task_id": res.external_task_id,
                        "segment_index": seg_idx,
                        "poll_after_sec": res.poll_after_sec,
                    },
                )

            dub_artifact = res.artifact_uri or res.data.get("audio_path") or res.data.get("output_path")
            if not dub_artifact:
                raise RuntimeError(f"audio.dub for segment {seg_idx} returned no artifact path")

            dubbed_videos[seg_idx] = await _finalize_segment_audio_mix(
                ctx=ctx,
                work_dir=work_dir,
                seg_info=seg,
                dub_artifact=str(dub_artifact),
                stem_info=stem_info,
                is_direct_video=use_video_translate and str(dub_artifact).lower().endswith(".mp4"),
            )
            ctx.state["dubbed_segment_videos"] = dubbed_videos

        ctx.state["dub_route_mode"] = "video_translate" if use_video_translate else "omni_dubbing_with_bg_mix"
        return NodeOutcome(next_node="subtitle_concat_and_gate")

    async def _finalize_segment_audio_mix(
        *,
        ctx: ExecutionContext,
        work_dir: Path,
        seg_info: dict[str, Any],
        dub_artifact: str,
        stem_info: dict[str, Any],
        is_direct_video: bool,
    ) -> str:
        seg_idx = str(seg_info["index"])
        if is_direct_video:
            return dub_artifact

        bg_path = stem_info.get("background_path")
        mixed_audio = dub_artifact
        if bg_path and Path(bg_path).is_file():
            try:
                mix_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name=f"mix_bg.seg_{seg_idx}",
                        payload={
                            "operation": "mix_with_ducking",
                            "file_path": dub_artifact,
                            "bgm_path": bg_path,
                            "output_path": str(work_dir / f"mixed_seg_{seg_idx}.wav"),
                        },
                        input_files=[dub_artifact, bg_path],
                        idempotent=True,
                        artifact_path_field="output_path",
                    ),
                    ctx.budget,
                )
            except RuntimeError as exc:
                if "could not choose their formats: Parsed_sidechaincompress" not in str(exc):
                    raise
                # Older FFmpeg rejects implicit sidechain layouts. The commercial mixer
                # sets explicit formats on both stems and keeps the background in the cut.
                mix_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name=f"mix_bg.explicit_format_seg_{seg_idx}",
                        payload={
                            "operation": "mix_commercial_tracks",
                            "file_path": seg_info["path"],
                            "vocal_path": dub_artifact,
                            "bgm_path": bg_path,
                            "bgm_volume_db": -6.0,
                            "duck_threshold": 0.02,
                            "duck_ratio": 8.0,
                            "duck_attack_ms": 20.0,
                            "duck_release_ms": 250.0,
                            "output_path": str(work_dir / f"mixed_seg_{seg_idx}.mp4"),
                        },
                        input_files=[seg_info["path"], dub_artifact, bg_path],
                        idempotent=True,
                        artifact_path_field="output_path",
                    ),
                    ctx.budget,
                )
            mixed_audio = mix_res.data["output_path"]

        mux_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name=f"mux_dub.seg_{seg_idx}",
                payload={
                    "operation": "mux_audio_video",
                    "file_path": seg_info["path"],
                    "audio_path": mixed_audio,
                    "output_path": str(work_dir / f"dubbed_seg_{seg_idx}.mp4"),
                    "normalize_loudness": True,
                },
                input_files=[str(seg_info["path"]), mixed_audio],
                idempotent=True,
                artifact_path_field="output_path",
            ),
            ctx.budget,
        )
        return str(mux_res.data["output_path"])

    @graph.node("subtitle_concat_and_gate")
    async def subtitle_concat_and_gate(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        segments = list(ctx.state.get("segments") or [])
        dubbed_videos: dict[str, str] = ctx.state.get("dubbed_segment_videos") or {}
        dialogue_by_seg = ctx.state.get("dialogue") or {}
        translations_by_seg = ctx.state.get("translations") or {}

        ordered_clips = [dubbed_videos[str(seg["index"])] for seg in segments]
        concat_path = str(work_dir / "dubbed_concat.mp4")
        concat_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="subtitle_concat_and_gate.concat",
                payload={
                    "operation": "concat_videos",
                    "file_path": ordered_clips[0],
                    "video_paths": ordered_clips,
                    "output_path": concat_path,
                },
                input_files=ordered_clips,
                idempotent=True,
                artifact_path_field="output_path",
            ),
            ctx.budget,
        )

        # Build aligned global SRT timeline across all segments
        srt_entries: list[dict[str, Any]] = []
        has_hard_subs = bool(ctx.state.get("has_hard_subtitles", False))
        for seg in segments:
            seg_idx = str(seg["index"])
            offset = float(seg.get("start_sec", 0.0))
            dlg = dialogue_by_seg.get(seg_idx) or {}
            if dlg.get("has_hard_subtitles"):
                has_hard_subs = True
            trans_map = {str(t["line_id"]): str(t["zh_text"]) for t in (translations_by_seg.get(seg_idx) or [])}
            for ln in dlg.get("lines") or []:
                srt_entries.append(
                    {
                        "start_sec": offset + float(ln["start_sec"]),
                        "end_sec": offset + float(ln["end_sec"]),
                        "text": trans_map.get(str(ln["line_id"]), ""),
                    }
                )

        srt_path = write_srt_file(srt_entries, work_dir / "subtitles_zh.srt")
        ctx.state["srt_path"] = srt_path

        mask_ratio = float(ctx.state.get("mask_bottom_ratio", 0.14 if has_hard_subs else 0.0))
        final_mp4 = str(ctx.state.get("output_path") or (work_dir / "final_dub.mp4"))
        sub_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="subtitle_concat_and_gate.burn_subs",
                payload={
                    "operation": "burn_subtitles",
                    "file_path": concat_res.data["output_path"],
                    "output_path": final_mp4,
                    "srt_path": srt_path,
                    "mask_bottom_ratio": mask_ratio,
                },
                input_files=[str(concat_res.data["output_path"]), srt_path],
                idempotent=True,
                artifact_path_field="output_path",
            ),
            ctx.budget,
        )
        final_uri = sub_res.data["output_path"]

        gate_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="subtitle_concat_and_gate.gate_check",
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
