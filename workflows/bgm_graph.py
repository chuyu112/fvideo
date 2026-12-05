from __future__ import annotations

from pathlib import Path
from typing import Any

from kernel.graph import ExecutionContext, WorkflowGraph
from kernel.models import CapabilityRequest, CapabilityType, NodeOutcome
from kernel.reviewer import IndependentReviewer
from kernel.skills import SkillLoader
from workflows.schemas import (
    BGM_ANALYSIS_SCHEMA,
    assemble_bgm_timeline_prompt,
    compile_bgm_track_prompt,
    compile_sfx_track_prompt,
)


def build_bgm_graph(skills_dir: str | Path = "skills") -> WorkflowGraph:
    """
    流水线 C（workflow = 'bgm'）：旧视频拉片 -> 时间轴配乐/拟音 -> 独立质检 -> 响度标准化与体检。
    严格遵守微内核解耦原则：仅通过 CapabilityType 与 GuardedExecutor/IndependentReviewer 协作。
    """
    graph = WorkflowGraph(name="bgm", entry_node="probe_and_strip", max_retries=2)
    skill_loader = SkillLoader(skills_dir=skills_dir)

    def _work_dir(ctx: ExecutionContext) -> Path:
        base = Path(ctx.state.get("work_dir") or f"workspace/runs/{ctx.run_id}")
        base.mkdir(parents=True, exist_ok=True)
        return base

    @graph.node("probe_and_strip")
    async def probe_and_strip(ctx: ExecutionContext) -> NodeOutcome:
        src_video = str(ctx.state.get("input_video") or "").strip()
        if not src_video:
            raise ValueError("bgm workflow requires state['input_video']")
        work_dir = _work_dir(ctx)

        probe_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="probe_and_strip.probe",
                payload={"operation": "probe", "file_path": src_video},
                input_files=[src_video],
                idempotent=True,
            ),
            ctx.budget,
        )
        ctx.state["source_probe"] = probe_res.data

        routing_mode = str(ctx.state.get("routing_mode") or "").strip().lower()
        if routing_mode in {"dual_pass", "bgm_only"}:
            if probe_res.data.get("has_audio"):
                vocal_wav = str(work_dir / "vocal_raw.wav")
                demux_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=ctx.run_id,
                        node_name="probe_and_strip.demux",
                        payload={"operation": "demux_audio", "file_path": src_video, "output_path": vocal_wav},
                        input_files=[src_video],
                        idempotent=True,
                        artifact_path_field="output_path",
                    ),
                    ctx.budget,
                )
                ctx.state["vocal_path"] = demux_res.data.get("output_path")
            proxy_path = str(work_dir / "proxy_silent.mp4")
            proxy_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name="probe_and_strip.proxy",
                    payload={"operation": "create_silent_proxy", "file_path": src_video, "output_path": proxy_path},
                    input_files=[src_video],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            ctx.state["silent_video_path"] = proxy_res.data["output_path"]
            ctx.state["proxy_silent_path"] = proxy_res.data["output_path"]
        else:
            silent_path = str(work_dir / "video_silent.mp4")
            strip_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name="probe_and_strip.strip",
                    payload={"operation": "strip_audio", "file_path": src_video, "output_path": silent_path},
                    input_files=[src_video],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            ctx.state["silent_video_path"] = strip_res.data["output_path"]
        ctx.state.setdefault("review_round", 0)
        ctx.state.setdefault("blocking_issues", [])
        return NodeOutcome(next_node="analyze_video")

    @graph.node("analyze_video")
    async def analyze_video(ctx: ExecutionContext) -> NodeOutcome:
        src_video = str(ctx.state["input_video"])
        skill_block = ""
        try:
            skill_block = skill_loader.activate("bgm_scoring").render_for_context() + "\n\n"
        except Exception:
            skill_block = ""

        duration_sec = float((ctx.state.get("source_probe") or {}).get("duration_sec", 15.0))
        prompt = (
            f"{skill_block}"
            f"请对原视频做只读多模态节奏拉片（总时长约 {duration_sec:.2f} 秒，禁止执行任何 shell 命令）。"
            "输出精确时间戳的镜头切点 cuts、物理动作拟音点 foley_events、"
            "情绪曲线 mood_curve 及建议配乐风格 music_style。"
        )
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VISION_ANALYZE,
                run_id=ctx.run_id,
                node_name="analyze_video",
                payload={"prompt": prompt, "video_path": src_video, "duration_sec": duration_sec},
                input_files=[src_video],
                output_schema=BGM_ANALYSIS_SCHEMA,
                idempotent=True,
            ),
            ctx.budget,
        )
        ctx.state["analysis"] = res.data
        return NodeOutcome(next_node="assemble_prompt")

    @graph.node("assemble_prompt")
    async def assemble_prompt(ctx: ExecutionContext) -> NodeOutcome:
        duration_sec = float((ctx.state.get("source_probe") or {}).get("duration_sec", 15.0))
        blocking = list(ctx.state.get("blocking_issues") or [])
        analysis = ctx.state["analysis"]
        routing_mode = str(ctx.state.get("routing_mode") or "").strip().lower()
        if routing_mode in {"dual_pass", "bgm_only"}:
            ctx.state["bgm_prompt"] = compile_bgm_track_prompt(
                duration_sec=duration_sec,
                style_desc=str(analysis.get("music_style") or ""),
                mood_curve=analysis.get("mood_curve"),
                blocking_issues=blocking or None,
            )
            ctx.state["sfx_prompt"] = compile_sfx_track_prompt(
                duration_sec=duration_sec,
                foley_events=analysis.get("foley_events"),
                blocking_issues=blocking or None,
            )
            ctx.state["audio_prompt"] = ctx.state["bgm_prompt"]
        else:
            audio_prompt = assemble_bgm_timeline_prompt(
                analysis,
                duration_sec=duration_sec,
                blocking_issues=blocking,
            )
            ctx.state["audio_prompt"] = audio_prompt
        return NodeOutcome(next_node="generate_audio")

    @graph.node("generate_audio")
    async def generate_audio(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        rev = int(ctx.state.get("review_round", 0))

        # Resume path after Watchdog wakes a POLLING task
        if ctx.poll_meta and ctx.poll_meta.get("external_task_id"):
            provider_name = str(ctx.poll_meta.get("provider") or "")
            task_id = str(ctx.poll_meta["external_task_id"])
            provider = ctx.executor.router._snapshot.providers.get(provider_name)
            if provider is None:
                raise RuntimeError(f"Polling provider unavailable: {provider_name}")
            polled = await provider.poll_status(task_id)
            if polled is None or polled.status != "completed":
                return NodeOutcome(pending_poll=True, poll_meta=ctx.poll_meta)
            audio_uri = polled.artifact_uri or polled.data.get("audio_path") or polled.data.get("output_path")
            if not audio_uri:
                raise RuntimeError("Completed async audio job did not return audio_path/artifact_uri")
            ctx.state["generated_audio_path"] = str(audio_uri)
            ctx.state["generated_audio_meta"] = polled.data
            return NodeOutcome(next_node="mux_preview")

        duration_sec = max(1, round(float((ctx.state.get("source_probe") or {}).get("duration_sec", 15.0))))
        routing_mode = str(ctx.state.get("routing_mode") or "").strip().lower()
        if routing_mode in {"dual_pass", "bgm_only"}:
            import asyncio as _asyncio

            proxy_src = str(ctx.state.get("proxy_silent_path") or ctx.state["silent_video_path"])
            shared_upload_cache: dict[str, str] = {}

            async def _run_track(track_name: str, prompt_txt: str) -> str:
                out_wav = str(work_dir / f"{track_name}_r{rev}.wav")
                t_payload: dict[str, Any] = {
                    "action": "seed_audio_15",
                    "track": track_name,
                    "audio_tool": "soundEffect" if track_name == "sfx" else "music",
                    "mode": "tts",
                    "scenario": "omni-dubbing",
                    "prompt": prompt_txt,
                    "duration": duration_sec,
                    "video_path": proxy_src,
                    "output_path": out_wav,
                    "work_dir": str(work_dir),
                    "uploaded_resource_cache": shared_upload_cache,
                    "run": bool(ctx.state.get("run_external_generation", True)),
                    "wait_and_download": True,
                }
                if ctx.state.get("project_id"):
                    t_payload["project_id"] = ctx.state["project_id"]
                t_res = await ctx.executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.AUDIO_GENERATE,
                        run_id=ctx.run_id,
                        node_name=f"generate_{track_name}_r{rev}",
                        payload=t_payload,
                        input_files=[proxy_src],
                        preferred_provider=ctx.state.get("audio_provider"),
                        idempotent=True,
                        artifact_path_field="audio_path",
                    ),
                    ctx.budget,
                )
                uri = t_res.artifact_uri or t_res.data.get("audio_path") or t_res.data.get("output_path")
                if not uri:
                    raise RuntimeError(f"audio.generate ({track_name}) completed without audio_path")
                return str(uri)

            if routing_mode == "dual_pass":
                bgm_r, sfx_r = await _asyncio.gather(
                    _run_track("bgm", str(ctx.state["bgm_prompt"])),
                    _run_track("sfx", str(ctx.state["sfx_prompt"])),
                    return_exceptions=True,
                )
                if isinstance(bgm_r, BaseException):
                    raise bgm_r
                ctx.state["bgm_audio_path"] = bgm_r
                ctx.state["generated_audio_path"] = bgm_r
                if isinstance(sfx_r, BaseException):
                    ctx.state["sfx_audio_path"] = None
                    ctx.state["sfx_degraded"] = True
                else:
                    ctx.state["sfx_audio_path"] = sfx_r
            else:
                bgm_uri = await _run_track("bgm", str(ctx.state["bgm_prompt"]))
                ctx.state["bgm_audio_path"] = bgm_uri
                ctx.state["generated_audio_path"] = bgm_uri
                ctx.state["sfx_audio_path"] = None
            return NodeOutcome(next_node="mux_preview")

        target_audio = str(work_dir / f"bgm_foley_r{rev}.wav")
        payload: dict[str, Any] = {
            "mode": str(ctx.state.get("audio_mode") or "tts"),
            "scenario": "omni-dubbing",
            "prompt": ctx.state["audio_prompt"],
            "duration": duration_sec,
            "output_path": target_audio,
            "run": bool(ctx.state.get("run_external_generation", True)),
        }
        if ctx.state.get("project_id"):
            payload["project_id"] = ctx.state["project_id"]
        if ctx.state.get("video_ref_node"):
            payload["refs"] = [ctx.state["video_ref_node"]]

        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id=ctx.run_id,
                node_name=f"generate_audio_r{rev}",
                payload=payload,
                input_files=[str(ctx.state["input_video"])],
                idempotent=True,
                artifact_path_field="audio_path",
            ),
            ctx.budget,
        )
        if res.status == "pending_poll" and res.external_task_id:
            return NodeOutcome(
                pending_poll=True,
                poll_meta={
                    "provider": res.provider,
                    "external_task_id": res.external_task_id,
                    "poll_after_sec": res.poll_after_sec,
                    "target_audio": target_audio,
                },
            )

        audio_uri = res.artifact_uri or res.data.get("audio_path") or res.data.get("output_path")
        if not audio_uri:
            raise RuntimeError("audio.generate completed without returning audio_path or artifact_uri")
        ctx.state["generated_audio_path"] = str(audio_uri)
        ctx.state["generated_audio_cached"] = res.cached
        return NodeOutcome(next_node="mux_preview")

    @graph.node("mux_preview")
    async def mux_preview(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        rev = int(ctx.state.get("review_round", 0))
        preview_mp4 = str(work_dir / f"preview_r{rev}.mp4")
        routing_mode = str(ctx.state.get("routing_mode") or "").strip().lower()
        if routing_mode in {"dual_pass", "bgm_only"}:
            res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name=f"mux_preview_r{rev}",
                    payload={
                        "operation": "mix_commercial_tracks",
                        "file_path": ctx.state["input_video"],
                        "output_path": preview_mp4,
                        "vocal_path": ctx.state.get("vocal_path"),
                        "bgm_path": ctx.state.get("bgm_audio_path"),
                        "sfx_path": ctx.state.get("sfx_audio_path"),
                        "bgm_volume_db": float(ctx.state.get("bgm_volume_db", -14.0)),
                        "sfx_volume_db": float(ctx.state.get("sfx_volume_db", -8.0)),
                        "duck_ratio": float(ctx.state.get("duck_ratio", 4.0)),
                    },
                    input_files=[
                        str(p)
                        for p in (
                            ctx.state["input_video"],
                            ctx.state.get("vocal_path"),
                            ctx.state.get("bgm_audio_path"),
                            ctx.state.get("sfx_audio_path"),
                        )
                        if p
                    ],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            ctx.state["preview_video_path"] = res.data["output_path"]
            return NodeOutcome(next_node="independent_review")

        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name=f"mux_preview_r{rev}",
                payload={
                    "operation": "mux_audio_video",
                    "file_path": ctx.state["silent_video_path"],
                    "audio_path": ctx.state["generated_audio_path"],
                    "output_path": preview_mp4,
                    "normalize_loudness": False,
                },
                input_files=[str(ctx.state["silent_video_path"]), str(ctx.state["generated_audio_path"])],
                idempotent=True,
                artifact_path_field="output_path",
            ),
            ctx.budget,
        )
        ctx.state["preview_video_path"] = res.data["output_path"]
        return NodeOutcome(next_node="independent_review")

    @graph.node("independent_review")
    async def independent_review(ctx: ExecutionContext) -> NodeOutcome:
        reviewer = IndependentReviewer(ctx.executor)
        verdict = await reviewer.review(
            run_id=ctx.run_id,
            node_name=f"bgm_r{int(ctx.state.get('review_round', 0))}",
            task_goal="核验重配 BGM 与拟音预览片的节奏卡点、情绪贴合度与音质洁净度",
            acceptance_criteria=[
                "主要镜头切点与拟音动作准确对齐",
                "无明显底噪、杂音或结尾突兀硬截断",
                "配乐情绪曲线与画面氛围高度一致",
            ],
            artifact_files=[str(ctx.state["preview_video_path"])],
            evidence_summary={
                "duration_sec": (ctx.state.get("source_probe") or {}).get("duration_sec"),
                "music_style": (ctx.state.get("analysis") or {}).get("music_style"),
                "review_round": int(ctx.state.get("review_round", 0)),
            },
            budget_state=ctx.budget,
        )
        ctx.state["last_review"] = verdict.model_dump()
        history = list(ctx.state.get("review_history") or [])
        history.append(verdict.model_dump())
        ctx.state["review_history"] = history

        if verdict.verdict == "pass":
            ctx.state["blocking_issues"] = []
            return NodeOutcome(next_node="finalize_and_gate")

        max_revisions = int(ctx.state.get("max_review_revisions", 2))
        cur_round = int(ctx.state.get("review_round", 0))
        if verdict.verdict == "fail" and cur_round < max_revisions:
            ctx.state["review_round"] = cur_round + 1
            ctx.state["blocking_issues"] = list(verdict.blocking_issues) or ["节奏卡点或音质未达标，请优化配乐与拟音"]
            return NodeOutcome(next_node="assemble_prompt")

        # 超过 2 次修订仍失败或判定 uncertain -> 挂起上报人工裁决（不继续烧积分）
        ctx.state["review_escalated"] = True
        return NodeOutcome(
            next_node="finalize_and_gate",
            pause_for_approval=True,
            approval_reason=(
                f"独立质检未通过（已修订 {cur_round}/{max_revisions} 轮，"
                f"结论={verdict.verdict}），请人工复核决定放行或取消"
            ),
            approval_payload={
                "preview_video_path": ctx.state["preview_video_path"],
                "verdict": verdict.model_dump(),
            },
        )

    @graph.node("finalize_and_gate")
    async def finalize_and_gate(ctx: ExecutionContext) -> NodeOutcome:
        work_dir = _work_dir(ctx)
        final_mp4 = str(ctx.state.get("output_path") or (work_dir / "final_bgm.mp4"))
        routing_mode = str(ctx.state.get("routing_mode") or "").strip().lower()

        if routing_mode in {"dual_pass", "bgm_only"}:
            mux_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name="finalize_and_gate.mix_commercial",
                    payload={
                        "operation": "mix_commercial_tracks",
                        "file_path": ctx.state["input_video"],
                        "output_path": final_mp4,
                        "vocal_path": ctx.state.get("vocal_path"),
                        "bgm_path": ctx.state.get("bgm_audio_path"),
                        "sfx_path": ctx.state.get("sfx_audio_path"),
                        "bgm_volume_db": float(ctx.state.get("bgm_volume_db", -14.0)),
                        "sfx_volume_db": float(ctx.state.get("sfx_volume_db", -8.0)),
                        "duck_ratio": float(ctx.state.get("duck_ratio", 4.0)),
                    },
                    input_files=[
                        str(p)
                        for p in (
                            ctx.state["input_video"],
                            ctx.state.get("vocal_path"),
                            ctx.state.get("bgm_audio_path"),
                            ctx.state.get("sfx_audio_path"),
                        )
                        if p
                    ],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            final_uri = mux_res.data["output_path"]
        else:
            mux_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=ctx.run_id,
                    node_name="finalize_and_gate.mux_loudnorm",
                    payload={
                        "operation": "mux_audio_video",
                        "file_path": ctx.state["silent_video_path"],
                        "audio_path": ctx.state["generated_audio_path"],
                        "output_path": final_mp4,
                        "normalize_loudness": True,
                        "target_lufs": -14.0,
                        "true_peak": -1.5,
                    },
                    input_files=[str(ctx.state["silent_video_path"]), str(ctx.state["generated_audio_path"])],
                    idempotent=True,
                    artifact_path_field="output_path",
                ),
                ctx.budget,
            )
            final_uri = mux_res.data["output_path"]

        gate_res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=ctx.run_id,
                node_name="finalize_and_gate.gate_check",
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
