from __future__ import annotations

import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any

from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType
from workflows.schemas import (
    compile_bgm_track_prompt,
    compile_full_dub_prompt,
    compile_sfx_track_prompt,
)

VALID_ROUTING_MODES = {"dual_pass", "bgm_only", "single_pass", "full_dub"}
RUNWAY_AUDIO_MODEL = "seed_audio_v1_5"


def validate_runway_scoring(mode: str, provider: str, prompt: str, sfx: str) -> None:
    if mode != "bgm_only" or provider != "jimeng.seed_audio_15":
        raise ValueError("TVC 换配乐仅支持即梦 Seed Audio 1.5 的纯配乐模式")
    if not prompt.strip():
        raise ValueError("请填写 TVC 配乐提示词")
    if sfx.strip():
        raise ValueError("TVC 换配乐仅接收配乐提示词，请清空音效提示词")


async def run_commercial_seed_audio_pipeline(
    *,
    executor: GuardedExecutor,
    run_id: str,
    job_tag: str,
    video_path: str,
    work_dir: Path,
    output_mp4: Path,
    routing_mode: str = "dual_pass",
    audio_provider: str = "jimeng.seed_audio_15",
    bgm_style: str = "",
    sfx_hint: str = "",
    dialogue_script: str = "",
    foley_events: list[dict[str, Any]] | None = None,
    mood_curve: list[dict[str, Any]] | None = None,
    ref_audio_path: str = "",
    project_id: str = "",
    bgm_volume_db: float = -14.0,
    sfx_volume_db: float = -8.0,
    duck_ratio: float = 4.0,
    duck_threshold: float = 0.03,
    duck_attack_ms: float = 30.0,
    duck_release_ms: float = 350.0,
    enable_ducking: bool = True,
    vocal_highpass_hz: int = 80,
    gate_sfx_on_leak: bool = False,
    sfx_windows: list[list[float]] | None = None,
    budget_state: dict[str, Any] | None = None,
    max_qa_retries: int = 2,
    credit_ceiling: int | None = None,
    auto_approve_credits: bool = False,
    runway_replace: bool = False,
) -> dict[str, Any]:
    """
    Execute the 5-Stage `fvideo 微内核 × 即梦 CLI (Seed Audio 1.5)` automated commercial audio SOP:
      Stage 1: probe + demux_audio (lossless vocal.wav) + create_silent_proxy (720p `-an`)
      Stage 2: compile 3-layer structured prompts with strict BGM/SFX mutual exclusion & duration lock
      Stage 3: dispatch Seed Audio 1.5 via Jimeng CLI (concurrent BGM+SFX in DUAL_PASS)
      Stage 4: run `qa_audio_track` (empty/clipping/duration drift) with bounded single-track retry & SFX degrade
      Stage 5: run `mix_commercial_tracks` (3-track/2-track loudnorm + sidechain ducking + `-c:v copy`)
    """
    mode = routing_mode.strip().lower()
    if mode not in VALID_ROUTING_MODES:
        raise ValueError(f"Unsupported audio routing mode: {routing_mode}")
    if runway_replace:
        validate_runway_scoring(mode, audio_provider, bgm_style, sfx_hint)
        if output_mp4.exists() or output_mp4.resolve() == Path(video_path).resolve():
            raise ValueError("TVC 配乐版需要另存为新文件")
        max_qa_retries = 0
        enable_ducking = False
        auto_approve_credits = False

    work_dir.mkdir(parents=True, exist_ok=True)
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    budget = budget_state if budget_state is not None else {}
    warnings: list[str] = []

    # ---------------- Stage 1: Probe + Demux Vocal + 720p Silent Proxy ----------------
    probe_res = await executor.execute(
        CapabilityRequest(
            capability=CapabilityType.MEDIA_PROCESS,
            run_id=run_id,
            node_name=f"sa_sop.probe.{job_tag}",
            payload={"operation": "probe", "file_path": video_path},
            input_files=[video_path],
            idempotent=False,
        ),
        budget,
    )
    src_probe = probe_res.data
    duration_sec = max(1.0, float(src_probe.get("duration_sec") or 10.0))
    has_orig_audio = bool(src_probe.get("has_audio"))

    effective_mode = mode
    vocal_path: str | None = None
    # A finished TVC already includes its score. Never treat it as a vocal stem.
    if not runway_replace and effective_mode in {"dual_pass", "bgm_only"}:
        if has_orig_audio:
            vocal_wav = work_dir / f"{job_tag}_vocal_raw.wav"
            demux_res = await executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"sa_sop.demux.{job_tag}",
                    payload={
                        "operation": "demux_audio",
                        "file_path": video_path,
                        "output_path": str(vocal_wav),
                    },
                    input_files=[video_path],
                    idempotent=False,
                ),
                budget,
            )
            if demux_res.data.get("has_audio") and demux_res.data.get("output_path"):
                vocal_path = str(demux_res.data["output_path"])
        if not vocal_path:
            warnings.append("源视频不含原人声轨，已自动切换为 SINGLE_PASS 氛围合成模式")
            effective_mode = "single_pass"

    proxy_mp4 = work_dir / f"{job_tag}_proxy_silent.mp4"
    proxy_res = await executor.execute(
        CapabilityRequest(
            capability=CapabilityType.MEDIA_PROCESS,
            run_id=run_id,
            node_name=f"sa_sop.proxy.{job_tag}",
            payload={
                "operation": "create_silent_proxy",
                "file_path": video_path,
                "output_path": str(proxy_mp4),
                "max_width": 720,
                "crf": 28,
            },
            input_files=[video_path],
            idempotent=False,
        ),
        budget,
    )
    proxy_path = str(proxy_res.data["output_path"])
    if runway_replace:
        proxy_meta = proxy_res.data.get("probe") or {}
        if not proxy_meta.get("has_video") or proxy_meta.get("has_audio") is not False:
            raise RuntimeError("TVC 参考视频未通过静音检查，已停止提交")

    # ---------------- Stage 2 + 3 + 4: Prompt Compilation, Dispatch & QA Gate ----------------
    uploaded_cache: dict[str, str] = {}
    resolved_project_id = project_id.strip()

    async def _generate_and_qa_track(
        *,
        track: str,
        prompt_builder: Any,
        attach_ref_audio: bool = False,
    ) -> tuple[str, dict[str, Any], dict[str, Any]]:
        nonlocal resolved_project_id
        blocking_issues: list[str] = []
        last_qa: dict[str, Any] = {}
        last_meta: dict[str, Any] = {}

        for attempt in range(max_qa_retries + 1):
            prompt_text = prompt_builder(blocking_issues)
            prompt_file = work_dir / f"{job_tag}_prompt_{track}_r{attempt}.txt"
            prompt_file.write_text(prompt_text, encoding="utf-8")

            track_out = work_dir / f"{job_tag}_{track}_r{attempt}.wav"
            gen_payload: dict[str, Any] = {
                "action": "seed_audio_15",
                "project_id": resolved_project_id,
                "node_name": f"SA15-{track}-{job_tag[:8]}-r{attempt}",
                "title": f"SA15-{track}-{job_tag[:8]}",
                "track": track,
                "audio_tool": "soundEffect" if track == "sfx" else ("speech" if track == "full_dub" else "music"),
                "mode": "tts",
                "scenario": "omni-dubbing",
                "mode_type": "video2audio",
                "prompt": prompt_text,
                "duration": duration_sec,
                "duration_sec": duration_sec,
                "video_path": proxy_path,
                "video_proxy": proxy_path,
                "output_path": str(track_out),
                "work_dir": str(work_dir),
                "uploaded_resource_cache": uploaded_cache,
                "run": True,
                "wait_and_download": True,
            }
            if attach_ref_audio and ref_audio_path and Path(ref_audio_path).is_file():
                gen_payload["ref_audio_path"] = ref_audio_path
            if credit_ceiling is not None:
                gen_payload["credit_ceiling"] = int(credit_ceiling)
            if auto_approve_credits:
                gen_payload["yes"] = True

            input_files = [video_path] if Path(video_path).is_file() else [proxy_path]
            if gen_payload.get("ref_audio_path"):
                input_files.append(str(gen_payload["ref_audio_path"]))

            cache_key_payload: dict[str, Any] = {
                "action": "seed_audio_15",
                "track": track,
                "audio_tool": gen_payload["audio_tool"],
                "mode": gen_payload["mode"],
                "scenario": gen_payload["scenario"],
                "mode_type": gen_payload["mode_type"],
                "prompt": prompt_text,
                "duration": round(float(duration_sec), 3),
                "has_ref_audio": bool(gen_payload.get("ref_audio_path")),
            }
            if runway_replace:
                input_files = [proxy_path]
                gen_payload["model"] = RUNWAY_AUDIO_MODEL
                cache_key_payload.update(model=RUNWAY_AUDIO_MODEL, runway_replace=True)
            audio_req = CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id=run_id,
                node_name=f"sa_sop.gen_{track}.{job_tag}.r{attempt}",
                payload=gen_payload,
                input_files=input_files,
                preferred_provider=audio_provider,
                allow_fallback=False,
                idempotent=True,
                cache_key_payload=cache_key_payload,
                artifact_path_field="output_path",
                timeout_sec=240,
            )
            stable_fp = GuardedExecutor.compute_cache_key(audio_req)
            gen_payload["submit_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fvideo-sa15:{stable_fp}"))
            if runway_replace:
                # CapabilityRequest copies its payload. Reuse one submit ID across TVC exports.
                audio_req.payload["submit_id"] = gen_payload["submit_id"]

            gen_res = await executor.execute(audio_req, budget)
            if runway_replace and (
                gen_res.status != "completed"
                or gen_res.provider != audio_provider
                or gen_res.data.get("model", RUNWAY_AUDIO_MODEL) != RUNWAY_AUDIO_MODEL
            ):
                raise RuntimeError("未收到即梦 Seed Audio 1.5 的配乐结果，已停止合成")
            if gen_res.data.get("project_id"):
                resolved_project_id = str(gen_res.data["project_id"])
            audio_uri = str(
                gen_res.data.get("output_path")
                or gen_res.data.get("audio_path")
                or gen_res.artifact_uri
                or track_out
            )
            last_meta = dict(gen_res.data)

            qa_res = await executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=run_id,
                    node_name=f"sa_sop.qa_{track}.{job_tag}.r{attempt}",
                    payload={
                        "operation": "qa_audio_track",
                        "file_path": audio_uri,
                        "expected_duration_sec": duration_sec,
                        "warn_duration_drift_sec": 0.3,
                        "max_duration_drift_sec": 1.0,
                        "min_mean_volume_db": -60.0,
                        "max_peak_volume_db": -0.5,
                    },
                    input_files=[audio_uri],
                    idempotent=False,
                ),
                budget,
            )
            last_qa = dict(qa_res.data)
            if last_qa.get("passed"):
                return audio_uri, last_qa, last_meta
            blocking_issues = list(last_qa.get("issues") or ["音频质检未通过，请重新生成"])

        if runway_replace:
            raise RuntimeError(f"TVC 配乐未通过质检，未重新提交。{'、'.join(blocking_issues)}")
        raise RuntimeError(
            f"Seed Audio 1.5 `{track}` 轨在重试 {max_qa_retries} 次后仍未通过质检：{'; '.join(blocking_issues)}"
        )

    bgm_path: str | None = None
    sfx_path: str | None = None
    single_audio_path: str | None = None
    qa_reports: dict[str, Any] = {}
    track_metas: dict[str, Any] = {}
    degraded = False

    def _bgm_builder(issues: list[str]) -> str:
        if runway_replace:
            return bgm_style
        return compile_bgm_track_prompt(
            duration_sec=duration_sec,
            style_desc=bgm_style or "轻奢东方温润质感纯器乐背景配乐，钢琴与清雅弦乐点缀",
            mood_curve=mood_curve,
            blocking_issues=issues or None,
        )

    def _sfx_builder(issues: list[str]) -> str:
        return compile_sfx_track_prompt(
            duration_sec=duration_sec,
            foley_events=foley_events,
            sfx_hint=sfx_hint,
            blocking_issues=issues or None,
        )

    def _single_builder(issues: list[str]) -> str:
        base = compile_bgm_track_prompt(
            duration_sec=duration_sec,
            style_desc=bgm_style or "现代轻奢商业氛围配乐，搭配少量自然物理动作拟音",
            mood_curve=mood_curve,
            blocking_issues=issues or None,
        )
        if sfx_hint.strip():
            return f"{base}\n\n补充物理拟音点：{sfx_hint.strip()}"
        return base

    def _dub_builder(issues: list[str]) -> str:
        has_ref = bool(ref_audio_path and Path(ref_audio_path).is_file())
        return compile_full_dub_prompt(
            duration_sec=duration_sec,
            dialogue_script=dialogue_script or bgm_style or "请结合画面节奏输出自然真诚的商业口播配音。",
            style_desc=bgm_style or "轻奢克制纯器乐铺底",
            has_ref_audio=has_ref,
            blocking_issues=issues or None,
        )

    if effective_mode == "dual_pass":
        bgm_task = _generate_and_qa_track(track="bgm", prompt_builder=_bgm_builder)
        sfx_task = _generate_and_qa_track(track="sfx", prompt_builder=_sfx_builder)
        results = await asyncio.gather(bgm_task, sfx_task, return_exceptions=True)

        bgm_res_or_exc, sfx_res_or_exc = results
        if isinstance(bgm_res_or_exc, BaseException):
            raise bgm_res_or_exc
        bgm_path, qa_reports["bgm"], track_metas["bgm"] = bgm_res_or_exc

        if isinstance(sfx_res_or_exc, BaseException):
            # Section 5 fault tolerance: SFX failing twice degrades cleanly to BGM_ONLY
            degraded = True
            effective_mode = "bgm_only"
            warnings.append(f"SFX 轨生成/质检失败已自动降级为 BGM_ONLY 交付：{sfx_res_or_exc}")
        else:
            sfx_path, qa_reports["sfx"], track_metas["sfx"] = sfx_res_or_exc
            if gate_sfx_on_leak and sfx_windows and sfx_path:
                gated_sfx = work_dir / f"{job_tag}_sfx_gated.wav"
                gate_res = await executor.execute(
                    CapabilityRequest(
                        capability=CapabilityType.MEDIA_PROCESS,
                        run_id=run_id,
                        node_name=f"sa_sop.gate_sfx.{job_tag}",
                        payload={
                            "operation": "gate_sfx_windows",
                            "file_path": sfx_path,
                            "output_path": str(gated_sfx),
                            "windows": sfx_windows,
                        },
                        input_files=[sfx_path],
                        idempotent=False,
                    ),
                    budget,
                )
                sfx_path = str(gate_res.data["output_path"])
    elif effective_mode == "bgm_only":
        bgm_path, qa_reports["bgm"], track_metas["bgm"] = await _generate_and_qa_track(
            track="bgm",
            prompt_builder=_bgm_builder,
        )
    elif effective_mode == "single_pass":
        single_audio_path, qa_reports["single"], track_metas["single"] = await _generate_and_qa_track(
            track="single",
            prompt_builder=_single_builder,
        )
    else:  # full_dub
        single_audio_path, qa_reports["full_dub"], track_metas["full_dub"] = await _generate_and_qa_track(
            track="full_dub",
            prompt_builder=_dub_builder,
            attach_ref_audio=True,
        )

    # ---------------- Stage 5: Commercial 3-Track/2-Track/1-Track Loudnorm + Ducking + -c:v copy ----------------
    bgm_pre_gain = float((qa_reports.get("bgm") or {}).get("recommended_attenuation_db") or 0.0)
    sfx_pre_gain = float((qa_reports.get("sfx") or {}).get("recommended_attenuation_db") or 0.0)
    single_qa = qa_reports.get("single") or qa_reports.get("full_dub") or {}
    single_pre_gain = float(single_qa.get("recommended_attenuation_db") or 0.0)

    # mux_audio_video maps only 0:v and 1:a and trims to the exact source duration.
    # The multitrack mixer's -shortest can drop the last audio packets.
    mix_res = await executor.execute(
        CapabilityRequest(
            capability=CapabilityType.MEDIA_PROCESS,
            run_id=run_id,
            node_name=f"sa_sop.mix.{job_tag}",
            payload={
                "operation": "mux_audio_video",
                "file_path": video_path,
                "audio_path": bgm_path,
                "output_path": str(work_dir / f"{job_tag}_mix.mp4"),
            } if runway_replace else {
                "operation": "mix_commercial_tracks",
                "file_path": video_path,
                "output_path": str(output_mp4),
                "vocal_path": vocal_path,
                "bgm_path": bgm_path,
                "sfx_path": sfx_path,
                "single_audio_path": single_audio_path,
                "bgm_volume_db": bgm_volume_db,
                "sfx_volume_db": sfx_volume_db,
                "bgm_pre_gain_db": bgm_pre_gain,
                "sfx_pre_gain_db": sfx_pre_gain,
                "single_pre_gain_db": single_pre_gain,
                "duck_threshold": duck_threshold,
                "duck_ratio": duck_ratio,
                "duck_attack_ms": duck_attack_ms,
                "duck_release_ms": duck_release_ms,
                "enable_ducking": bool(enable_ducking),
                "vocal_highpass_hz": vocal_highpass_hz,
            },
            input_files=[p for p in (video_path, vocal_path, bgm_path, sfx_path, single_audio_path) if p],
            idempotent=False,
        ),
        budget,
    )

    mixed_output = str(mix_res.data["output_path"])
    if runway_replace:
        gate = await executor.execute(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id=run_id,
                node_name=f"sa_sop.gate.{job_tag}",
                payload={
                    "operation": "gate_check", "file_path": mixed_output, "repair_loudness": True,
                    "max_av_drift_sec": 0.05, "enforce": True,
                },
                input_files=[mixed_output],
                idempotent=False,
            ),
            budget,
        )
        report = gate.data
        if not report.get("passed"):
            raise RuntimeError("TVC 配乐版未通过成片检查")
        meta = report["probe"]
        if any(meta.get(k) != src_probe.get(k) for k in ("width", "height", "fps", "video_frames")):
            raise RuntimeError("TVC 配乐版画幅、帧率或帧数与原片不一致")
        # The gate may have produced a corrected loudness copy. Publish only the checked file.
        shutil.move(meta["path"], output_mp4)
        meta["path"] = str(output_mp4)
        qa_reports["delivery"] = report
        mixed_output = str(output_mp4)

    primary_audio = bgm_path or single_audio_path or sfx_path or vocal_path
    return {
        "ok": True,
        "routing_mode": mode,
        "effective_mode": effective_mode,
        "degraded": degraded,
        "warnings": warnings,
        "provider": audio_provider,
        "project_id": resolved_project_id,
        "output_path": mixed_output,
        **({"duration_sec": duration_sec} if runway_replace else {}),
        "audio_path": primary_audio,
        "proxy_path": proxy_path,
        "vocal_path": vocal_path,
        "bgm_path": bgm_path,
        "sfx_path": sfx_path,
        "single_audio_path": single_audio_path,
        "qa": qa_reports,
        "tracks": track_metas,
        "mix_mode": mix_res.data.get("mix_mode"),
        "probe": qa_reports.get("delivery", {}).get("probe") or mix_res.data.get("probe"),
    }
