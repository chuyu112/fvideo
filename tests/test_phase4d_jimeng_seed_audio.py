from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from plugins.custom.jimeng_audio import (
    JimengAudioProvider,
    check_jimeng_auth,
    resolve_seed_audio_model,
    run_jimeng_login,
)
from server.app import create_control_plane_app
from transports.base import BaseProvider, NonRetryableTransportError
from transports.media_pool import MediaProcessPool, resolve_media_binary
from workflows.schemas import (
    compile_bgm_track_prompt,
    compile_full_dub_prompt,
    compile_sfx_track_prompt,
    select_audio_routing_mode,
)


def _synth_video(
    path: Path,
    *,
    duration: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    with_audio: bool = True,
) -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    if with_audio:
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x1E293B:s={width}x{height}:r=24:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-af",
            "volume=-16dB",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-shortest",
            str(path),
        ]
    else:
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x1E293B:s={width}x{height}:r=24:d={duration}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(path),
        ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _synth_wav(path: Path, *, duration: float = 3.0, freq: int = 520, volume_db: float = -16.0) -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    src = (
        "anullsrc=r=48000:cl=stereo"
        if volume_db <= -80.0
        else f"sine=frequency={freq}:sample_rate=48000:duration={duration}"
    )
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-f",
        "lavfi",
        "-i",
        src,
        "-t",
        f"{duration:.2f}",
        *([] if volume_db <= -80.0 else ["-af", f"volume={volume_db}dB"]),
        "-c:a",
        "pcm_s16le",
        "-ar",
        "48000",
        "-ac",
        "2",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


# =============================================================================
# 1. fvideo Microkernel 5 Atomic Media Ops (probe / demux / proxy / qa / gate / mix)
# =============================================================================
async def test_fvideo_microkernel_atomic_audio_ops(tmp_path: Path) -> None:
    pool = MediaProcessPool(max_workers=2)
    master = _synth_video(tmp_path / "master_1080p.mp4", duration=3.0, width=1080, height=1920, with_audio=True)

    # Stage 1.1 + 1.2: probe + demux_audio
    probe = await pool.probe(master)
    assert probe["has_audio"] is True
    assert abs(probe["duration_sec"] - 3.0) <= 0.2

    demux = await pool.demux_audio(master, tmp_path / "vocal_raw.wav")
    assert demux["has_audio"] is True
    assert Path(demux["output_path"]).is_file()

    # Stage 1.3: 720p silent proxy (-an, width <= 720)
    proxy = await pool.create_silent_proxy(master, tmp_path / "proxy_silent.mp4")
    assert Path(proxy["output_path"]).is_file()
    assert proxy["probe"]["has_audio"] is False
    assert proxy["probe"]["width"] <= 720

    # Stage 4: qa_audio_track (healthy vs silent vs clipping vs duration drift)
    good_bgm = _synth_wav(tmp_path / "bgm_good.wav", duration=3.0, freq=330, volume_db=-16.0)
    qa_ok = await pool.qa_audio_track(good_bgm, expected_duration_sec=3.0)
    assert qa_ok["passed"] is True
    assert qa_ok["is_empty"] is False
    assert qa_ok["needs_pre_attenuation"] is False

    empty_wav = _synth_wav(tmp_path / "empty.wav", duration=3.0, volume_db=-90.0)
    qa_empty = await pool.qa_audio_track(empty_wav, expected_duration_sec=3.0)
    assert qa_empty["passed"] is False
    assert qa_empty["is_empty"] is True

    hot_sfx = _synth_wav(tmp_path / "hot_sfx.wav", duration=3.0, freq=880, volume_db=24.0)
    qa_hot = await pool.qa_audio_track(hot_sfx, expected_duration_sec=3.0)
    assert qa_hot["passed"] is True
    assert qa_hot["needs_pre_attenuation"] is True
    assert qa_hot["recommended_attenuation_db"] < 0.0

    short_wav = _synth_wav(tmp_path / "short.wav", duration=1.0, freq=440, volume_db=-16.0)
    qa_drift = await pool.qa_audio_track(short_wav, expected_duration_sec=3.0)
    assert qa_drift["passed"] is False
    assert any("duration_drift_exceeded" in i for i in qa_drift["issues"])

    # Section 5 fault tolerance: hard-gating SFX windows
    gated = await pool.gate_sfx_windows(
        hot_sfx,
        tmp_path / "sfx_gated.wav",
        windows=[(1.0, 1.5)],
    )
    assert Path(gated["output_path"]).is_file()
    assert gated["windows_kept"] == [(0.8, 1.8)]

    # Stage 5: 3-track (DUAL_PASS) and 2-track (BGM_ONLY) commercial mix with -c:v copy
    mix3 = await pool.mix_commercial_tracks(
        master,
        tmp_path / "final_dual_pass.mp4",
        vocal_path=demux["output_path"],
        bgm_path=good_bgm,
        sfx_path=gated["output_path"],
        sfx_pre_gain_db=qa_hot["recommended_attenuation_db"],
    )
    assert mix3["mix_mode"] == "dual_pass"
    assert Path(mix3["output_path"]).is_file()
    assert mix3["probe"]["has_video"] is True
    assert mix3["probe"]["has_audio"] is True
    assert mix3["probe"]["width"] == 1080  # video stream copied losslessly!

    mix2 = await pool.mix_commercial_tracks(
        master,
        tmp_path / "final_bgm_only.mp4",
        vocal_path=demux["output_path"],
        bgm_path=good_bgm,
    )
    assert mix2["mix_mode"] == "bgm_only"
    assert Path(mix2["output_path"]).is_file()


# =============================================================================
# 2. Structured 3-Layer Prompt Compilers & Routing Decision Matrix
# =============================================================================
def test_seed_audio_routing_matrix_and_prompt_compilers() -> None:
    assert select_audio_routing_mode(has_vocal=True, has_physical_sfx_cues=True) == "dual_pass"
    assert select_audio_routing_mode(has_vocal=True, has_physical_sfx_cues=False) == "bgm_only"
    assert select_audio_routing_mode(has_vocal=True, budget_fast_mode=True) == "bgm_only"
    assert select_audio_routing_mode(has_vocal=False) == "single_pass"
    assert select_audio_routing_mode(has_vocal=False, need_full_dub=True) == "full_dub"

    bgm_p = compile_bgm_track_prompt(duration_sec=27.0, style_desc="东方轻奢钢琴室内乐")
    assert "27.0 秒" in bgm_p
    assert "26.5 秒" in bgm_p
    assert "严格禁止任何人声" in bgm_p
    assert "[0.0s:27.0s] [BGM]" in bgm_p

    sfx_p = compile_sfx_track_prompt(
        duration_sec=27.0,
        foley_events=[
            {"start_sec": 1.2, "end_sec": 2.0, "action": "开盒", "sfx_cue": "绒布首饰盒轻启声"},
            {"start_sec": 8.0, "end_sec": 8.8, "action": "翻页", "sfx_cue": "铜版纸画册轻翻声"},
            {"start_sec": 12.0, "end_sec": 12.5, "action": "轻放", "sfx_cue": "翡翠手镯轻触绒垫声"},
            {"start_sec": 18.0, "end_sec": 18.6, "action": "转场", "sfx_cue": "柔和气息转场声"},
            {"start_sec": 22.0, "end_sec": 22.5, "action": "第5个应被裁掉", "sfx_cue": "多余音效"},
        ],
    )
    assert "严格禁止任何背景音乐" in sfx_p
    assert "其余所有空白时段必须保持绝对静音" in sfx_p
    assert "[1.2s:2.0s] [SFX]" in sfx_p
    assert "第5个应被裁掉" not in sfx_p  # Capped at 4 commercial physical cues!

    dub_p = compile_full_dub_prompt(
        duration_sec=22.0,
        dialogue_script="台湾的姐妹们，今天带你逛拾花集源头展厅！",
        has_ref_audio=True,
    )
    assert "画面中的所有字幕、门头招牌、Logo、包装文字均无需朗读" in dub_p
    assert "@音频1" in dub_p


# =============================================================================
# 3. Jimeng CLI Provider: Auth, Login, Model Discovery, Dedup Upload, Wait Retry, Download
# =============================================================================
async def test_jimeng_provider_end_to_end_dedup_upload_retry_and_auth(tmp_path: Path) -> None:
    proxy = _synth_video(tmp_path / "proxy.mp4", duration=2.0, width=360, height=640, with_audio=False)
    ref_aud = _synth_wav(tmp_path / "voice_ref.wav", duration=2.0, freq=440, volume_db=-16.0)
    out_bgm = tmp_path / "dl_bgm.wav"
    out_sfx = tmp_path / "dl_sfx.wav"

    cmds: list[list[str]] = []
    upload_count = 0
    wait_calls_by_sub: dict[str, int] = {}

    async def fake_runner(cmd: list[str], _timeout: float) -> tuple[int, str, str]:
        nonlocal upload_count
        cmds.append(cmd)
        if "version" in cmd:
            return 0, json.dumps({"ok": True, "data": {"version": "1.5.1"}}), ""
        if "auth" in cmd and "account" in cmd:
            return 0, json.dumps({"ok": True, "data": {"displayName": "FVideoTest"}}), ""
        if "auth" in cmd and "login" in cmd:
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "status": "pending",
                            "challenge": {
                                "deviceCode": "dev_code_123",
                                "verificationUri": "https://jimeng.example/auth",
                            },
                        },
                    }
                ),
                "",
            )
        if "auth" in cmd and "wait" in cmd:
            assert "--device-code" in cmd and "dev_code_123" in cmd
            return 0, json.dumps({"ok": True, "data": {"loggedIn": True}}), ""
        if "canvas" in cmd and "current" in cmd:
            return 0, json.dumps({"ok": True, "data": {"currentCanvas": None}}), ""
        if "canvas" in cmd and "create" in cmd:
            return 0, json.dumps({"ok": True, "data": {"project": {"projectId": "proj_jm_001"}}}), ""
        if "model" in cmd and "ls" in cmd:
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "items": [
                                {
                                    "canonicalModel": "seed_audio_v1_5",
                                    "modes": ["tts"],
                                    "scenarios": ["omni-dubbing", "text-reading"],
                                },
                                {
                                    "canonicalModel": "seed_music_1.0",
                                    "modes": ["music"],
                                },
                            ]
                        },
                    }
                ),
                "",
            )
        if "resource" in cmd and "upload" in cmd:
            upload_count += 1
            mtype = cmd[cmd.index("--type") + 1]
            return 0, json.dumps({"ok": True, "data": {"resourceId": f"res_{mtype}_{upload_count}"}}), ""
        if "node" in cmd and "create" in cmd and "audio" in cmd:
            sub_id = cmd[cmd.index("--submit-id") + 1]
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "node": {"nodeId": f"node_{sub_id[:6]}"},
                            "submission": {"submitId": sub_id},
                        },
                    }
                ),
                "",
            )
        if "operation" in cmd and "wait" in cmd:
            sub_id = cmd[cmd.index("wait") + 1]
            wait_calls_by_sub[sub_id] = wait_calls_by_sub.get(sub_id, 0) + 1
            # Simulate transient exit code 20 on first wait call -> must retry SAME submit_id!
            if wait_calls_by_sub[sub_id] == 1:
                return 20, json.dumps({"ok": False, "error": {"code": 20, "message": "still running"}}), ""
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "state": "succeeded",
                            "resources": [{"resourceId": f"res_out_{sub_id[:6]}", "state": "succeeded"}],
                        },
                    }
                ),
                "",
            )
        if "resource" in cmd and "download" in cmd:
            out_file = Path(cmd[cmd.index("--output") + 1])
            _synth_wav(out_file, duration=2.0, freq=380, volume_db=-16.0)
            return 0, json.dumps({"ok": True, "data": {"outputPath": str(out_file)}}), ""
        raise AssertionError(f"Unexpected command: {cmd}")

    # Auth & login checks
    auth_info = await check_jimeng_auth(runner=fake_runner)
    assert auth_info["logged_in"] is True
    assert auth_info["version"] == "1.5.1"

    login_info = await run_jimeng_login(runner=fake_runner)
    assert login_info["logged_in"] is True

    # Model discovery helper
    discovered = resolve_seed_audio_model(
        {"data": {"items": [{"canonicalModel": "seed_audio_v1_5", "modes": ["tts"]}]}},
        mode="tts",
    )
    assert discovered == "seed_audio_v1_5"

    # Concurrent DUAL_PASS execution sharing the exact same proxy_silent.mp4 -> uploaded ONCE!
    provider = JimengAudioProvider(retry_backoffs=(0.01, 0.01), runner=fake_runner)
    shared_cache: dict[str, str] = {}
    req_bgm = CapabilityRequest(
        capability=CapabilityType.AUDIO_GENERATE,
        run_id="run_jm_e2e",
        node_name="bgm",
        payload={
            "action": "seed_audio_15",
            "track": "bgm",
            "audio_tool": "music",
            "prompt": "纯器乐商业配乐，严格禁人声",
            "video_path": str(proxy),
            "output_path": str(out_bgm),
            "uploaded_resource_cache": shared_cache,
            "run": True,
            "wait_and_download": True,
        },
    )
    req_sfx = CapabilityRequest(
        capability=CapabilityType.AUDIO_GENERATE,
        run_id="run_jm_e2e",
        node_name="sfx",
        payload={
            "action": "seed_audio_15",
            "track": "sfx",
            "audio_tool": "soundEffect",
            "prompt": "纯物理动作音效，@音频1 占位测试",
            "video_path": str(proxy),
            "ref_audio_path": str(ref_aud),
            "output_path": str(out_sfx),
            "uploaded_resource_cache": shared_cache,
            "run": True,
            "wait_and_download": True,
        },
    )
    res_bgm, res_sfx = await asyncio.gather(provider.invoke(req_bgm), provider.invoke(req_sfx))

    assert res_bgm.status == "completed" and out_bgm.is_file()
    assert res_sfx.status == "completed" and out_sfx.is_file()
    assert res_bgm.data["project_id"] == "proj_jm_001"
    assert res_bgm.data["scenario"] == "omni-dubbing"  # Video ref forces omni-dubbing, never `--mode music`!
    assert res_bgm.data["video_resource_id"] == res_sfx.data["video_resource_id"]
    # Proxy video uploaded once + ref_audio uploaded once = 2 total uploads (NOT 3!)
    assert upload_count == 2
    # Both operations retried the SAME submit_id on exit 20
    assert all(cnt == 2 for cnt in wait_calls_by_sub.values())

    # Exit code 10 credit confirmation raises NonRetryableTransportError
    async def credit_gate_runner(cmd: list[str], _timeout: float) -> tuple[int, str, str]:
        if "node" in cmd and "create" in cmd:
            return 10, json.dumps({"ok": False, "error": {"code": 10, "message": "credit confirmation required"}}), ""
        return await fake_runner(cmd, _timeout)

    p_gate = JimengAudioProvider(retry_backoffs=(0.01,), runner=credit_gate_runner)
    with pytest.raises(NonRetryableTransportError, match="积分确认"):
        await p_gate.invoke(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id="run_gate",
                node_name="gate",
                payload={
                    "action": "seed_audio_15",
                    "project_id": "proj_jm_001",
                    "prompt": "配乐测试",
                    "output_path": str(tmp_path / "gate.wav"),
                    "auto_discover_model": False,
                },
            )
        )


# =============================================================================
# 4. Studio API 5-Stage SOP (`/api/v1/studio/audio/produce`) + QA Retry + SFX Degrade
# =============================================================================
class _MockJimengSopProvider(BaseProvider):
    def __init__(self, *, fail_sfx_always: bool = False, empty_bgm_once: bool = False) -> None:
        self.name = "jimeng.seed_audio_15"
        self.fail_sfx_always = fail_sfx_always
        self.empty_bgm_once = empty_bgm_once
        self.calls: list[dict[str, Any]] = []
        self._bgm_count = 0

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        p = dict(req.payload)
        track = str(p.get("track") or p.get("audio_tool") or "audio")
        self.calls.append({"track": track, "video_path": p.get("video_path"), "prompt": p.get("prompt")})
        out = Path(str(p["output_path"]))
        dur = float(p.get("duration_sec") or p.get("duration") or 3.0)

        if track == "sfx" and self.fail_sfx_always:
            # Return silent empty track so Stage 4 QA rejects it and triggers degradation to BGM_ONLY
            _synth_wav(out, duration=dur, volume_db=-90.0)
        elif track == "bgm" and self.empty_bgm_once and self._bgm_count == 0:
            self._bgm_count += 1
            _synth_wav(out, duration=dur, volume_db=-90.0)
        else:
            if track == "bgm":
                self._bgm_count += 1
            _synth_wav(out, duration=dur, freq=330 if track == "bgm" else 880, volume_db=-16.0)

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(out),
                "audio_path": str(out),
                "project_id": "proj_jm_sop",
                "model": "seed_audio_v1_5",
                "scenario": "omni-dubbing",
                "track": track,
            },
            artifact_uri=str(out),
        )


def test_studio_api_jimeng_5stage_dual_pass_qa_retry_and_sfx_degrade(tmp_path: Path) -> None:
    reg_copy = tmp_path / "registry.yaml"
    shutil.copy2("plugins/registry.yaml", reg_copy)
    app = create_control_plane_app(
        db_path=tmp_path / "jimeng_sop.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )
    master = _synth_video(tmp_path / "commercial_master.mp4", duration=3.0, width=720, height=1280, with_audio=True)

    with TestClient(app) as client:
        rt = app.state.runtime

        # 1) Bootstrap exposes Jimeng CLI tool info, audio_providers (Jimeng first), and 4 routing modes
        boot = client.get("/api/v1/studio/bootstrap").json()
        assert "jimeng" in boot["tools"]
        assert boot["audio_providers"][0]["id"] == "jimeng.seed_audio_15"
        assert {m["id"] for m in boot["audio_routing_modes"]} == {
            "dual_pass",
            "bgm_only",
            "single_pass",
            "full_dub",
        }

        # 2) DUAL_PASS with BGM empty-track QA retry on round 0 -> succeeds cleanly on round 1!
        mock_ok = _MockJimengSopProvider(empty_bgm_once=True)
        rt.router.register_provider("jimeng.seed_audio_15", mock_ok)
        r_dual = client.post(
            "/api/v1/studio/audio/produce",
            json={
                "video_path": str(master),
                "output_path": str(tmp_path / "out_dual.mp4"),
                "routing_mode": "dual_pass",
                "bgm_style": "东方轻奢钢琴弦乐",
                "sfx_hint": "翡翠开盒与翻画册拟音",
            },
        )
        assert r_dual.status_code == 200
        d_dual = r_dual.json()
        assert d_dual["ok"] is True
        assert d_dual["effective_mode"] == "dual_pass"
        assert d_dual["degraded"] is False
        assert d_dual["mix_mode"] == "dual_pass"
        assert Path(d_dual["output_path"]).is_file()
        assert Path(d_dual["proxy_path"]).is_file()
        assert Path(d_dual["vocal_path"]).is_file()
        assert Path(d_dual["bgm_path"]).is_file()
        assert Path(d_dual["sfx_path"]).is_file()
        # BGM was called twice (r0 empty -> QA rejected -> r1 passed), SFX called once
        assert sum(1 for c in mock_ok.calls if c["track"] == "bgm") == 2
        assert sum(1 for c in mock_ok.calls if c["track"] == "sfx") == 1
        # Verify silent proxy was passed to Jimeng (NOT raw master with vocal!)
        assert all(str(c["video_path"]).endswith("_proxy_silent.mp4") for c in mock_ok.calls)

        # 3) Section 5 fault tolerance: SFX fails QA repeatedly -> degrades cleanly to BGM_ONLY!
        mock_degrade = _MockJimengSopProvider(fail_sfx_always=True)
        rt.router.register_provider("jimeng.seed_audio_15", mock_degrade)
        r_deg = client.post(
            "/api/v1/studio/audio/produce",
            json={
                "video_path": str(master),
                "output_path": str(tmp_path / "out_degraded.mp4"),
                "routing_mode": "dual_pass",
            },
        )
        assert r_deg.status_code == 200
        d_deg = r_deg.json()
        assert d_deg["ok"] is True
        assert d_deg["degraded"] is True
        assert d_deg["effective_mode"] == "bgm_only"
        assert d_deg["mix_mode"] == "bgm_only"
        assert Path(d_deg["output_path"]).is_file()
        assert any("降级为 BGM_ONLY" in w for w in d_deg["warnings"])


# =============================================================================
# 5. Wardrobe Auto Aspect-Ratio Detection (16:9 / 9:16 / 4:3 / 1:1)
# =============================================================================
def test_wardrobe_auto_detects_16_9_base_portrait_ratio(tmp_path: Path) -> None:
    from plugins.custom.libtv_cli import detect_image_aspect_ratio, normalize_image_ratio

    assert detect_image_aspect_ratio(1920, 1080) == "16:9"
    assert detect_image_aspect_ratio(1080, 1920) == "9:16"
    assert detect_image_aspect_ratio(1200, 900) == "4:3"
    assert detect_image_aspect_ratio(1024, 1024) == "1:1"
    assert normalize_image_ratio("seedream_5_5", "auto", source_width=1920, source_height=1080) == "16:9"
    assert normalize_image_ratio("seedream_5_5", "auto", source_width=1080, source_height=1920) == "9:16"

    # End-to-end /api/v1/studio/wardrobe/generate with 16:9 base portrait & default ratio='auto'
    ffmpeg = resolve_media_binary("ffmpeg")
    base_16_9 = tmp_path / "huahua_16_9.png"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x334155:s=640x360:d=1",
            "-frames:v",
            "1",
            str(base_16_9),
        ],
        check=True,
        capture_output=True,
    )

    class _MockWardrobeProvider(BaseProvider):
        def __init__(self) -> None:
            self.name = "libtv.cli"
            self.last_ratio: str | None = None
            self.last_prompt: str = ""

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            if req.payload.get("action") == "upload_refs":
                return CapabilityResult(
                    status="completed",
                    provider=self.name,
                    data={
                        "project_id": "proj_w_auto",
                        "uploaded_refs": {r["slot"]: f"node_{r['slot']}" for r in req.payload.get("refs", [])},
                    },
                )
            self.last_ratio = str(req.payload.get("ratio") or "")
            self.last_prompt = str(req.payload.get("prompt") or "")
            out_img = Path(str(req.payload["output_path"]))
            out_img.parent.mkdir(parents=True, exist_ok=True)
            out_img.write_bytes(b"\x89PNG\r\n\x1a\nAUTO_16_9")
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"output_path": str(out_img), "output_paths": [str(out_img)]},
                artifact_uri=str(out_img),
            )

    reg_copy = tmp_path / "registry.yaml"
    shutil.copy2("plugins/registry.yaml", reg_copy)
    app = create_control_plane_app(
        db_path=tmp_path / "wardrobe_ratio.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )
    mock_prov = _MockWardrobeProvider()
    with TestClient(app) as client:
        app.state.runtime.router.register_provider("libtv.cli", mock_prov)
        resp = client.post(
            "/api/v1/studio/wardrobe/generate",
            json={
                "base_protagonist_path": str(base_16_9),
                "items": [{"name": "香槟套装", "outfit_desc": "浅香槟真丝套装"}],
                "model_id": "seedream_5_5",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["detected_ratio"] == "16:9"
        assert data["ratio"] == "16:9"
        assert data["base_resolution"] == "640×360"
        assert mock_prov.last_ratio == "16:9"
        assert "16:9 横屏构图" in mock_prov.last_prompt


# =============================================================================
# 6. Unified Single vs Multi-Grid Auto-Detection (allow_single=True)
# =============================================================================
async def test_wardrobe_unified_allow_single_vs_collage_detection(tmp_path: Path) -> None:
    from transports.media_pool import MediaProcessPool

    pool = MediaProcessPool()
    ffmpeg = resolve_media_binary("ffmpeg")

    def _render_canvas(
        path: Path,
        width: int,
        height: int,
        bg_hex: str,
        boxes: list[tuple[int, int, int, int, str]],
    ) -> None:
        filters = [f"drawbox=x={x}:y={y}:w={w}:h={h}:color={col}:t=fill" for x, y, w, h, col in boxes]
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"color=c={bg_hex}:s={width}x{height}:d=1",
            "-vf",
            ",".join(filters),
            "-frames:v",
            "1",
            str(path),
        ]
        subprocess.run(cmd, check=True, capture_output=True)

    # 1) Single centered garment on uniform studio gray (16:9) -> must stay 1x1
    single_img = tmp_path / "single_blazer.png"
    _render_canvas(
        single_img,
        960,
        540,
        "0xEBEBE9",
        [
            (380, 90, 200, 370, "0x202226"),
            (450, 110, 60, 150, "0xE4E0D7"),
        ],
    )
    res1 = await pool.split_image_grid(
        single_img,
        tmp_path / "out_single",
        grid_count=0,
        layout="auto",
        allow_single=True,
        name_prefix="single",
    )
    assert res1["layout"] == "1x1"
    assert res1["count"] == 1

    # 2) Four dresses in a horizontal row (4x1) on studio cream -> must split into 4x1
    row4_img = tmp_path / "four_dresses.png"
    colors = ["0xA5A098", "0x232A44", "0x3A4860", "0x5C4448"]
    boxes4 = [(120 + i * 240 - 58, 85, 116, 380, col) for i, col in enumerate(colors)]
    _render_canvas(row4_img, 960, 540, "0xEEECE8", boxes4)
    res4 = await pool.split_image_grid(
        row4_img,
        tmp_path / "out_4x1",
        grid_count=0,
        layout="auto",
        allow_single=True,
        name_prefix="row4",
    )
    assert res4["layout"] == "4x1"
    assert res4["count"] == 4

    # 3) 2x2 white-cross collage -> must split into 2x2
    grid22_img = tmp_path / "grid_2x2.png"
    boxes22 = [
        (110, 35, 180, 230, "0x282D37"),
        (510, 35, 180, 230, "0x34465A"),
        (110, 335, 180, 230, "0x4B323A"),
        (510, 335, 180, 230, "0x2A4A44"),
        (396, 0, 8, 600, "0xFFFFFF"),
        (0, 296, 800, 8, "0xFFFFFF"),
    ]
    _render_canvas(grid22_img, 800, 600, "0xE1E1E1", boxes22)
    res22 = await pool.split_image_grid(
        grid22_img,
        tmp_path / "out_2x2",
        grid_count=0,
        layout="auto",
        allow_single=True,
        name_prefix="grid22",
    )
    assert res22["layout"] == "2x2"
    assert res22["count"] == 4


# =============================================================================
# 7. Surgical Face-Lock Try-On Prompt & Default Model Ordering
# =============================================================================
def test_wardrobe_face_lock_prompt_and_default_model() -> None:
    from plugins.custom.libtv_cli import DEFAULT_IMAGE_MODEL_ID, LIBTV_IMAGE_MODELS
    from workflows.shihuaji_assets import build_wardrobe_tryon_prompt

    assert DEFAULT_IMAGE_MODEL_ID == "general_pro"
    assert next(iter(LIBTV_IMAGE_MODELS.keys())) == "general_pro"

    prompt = build_wardrobe_tryon_prompt(
        has_garment_image=True,
        outfit_desc="",
        ratio="16:9",
        keep_emerald_pendant=True,
    )
    assert "严禁美颜瘦脸" in prompt
    assert "严禁换脸" in prompt
    assert "多视图排版布局" in prompt
    assert "16:9 横屏构图" in prompt
    assert "展厅柔光背景" not in prompt
    assert "自然微笑" not in prompt
