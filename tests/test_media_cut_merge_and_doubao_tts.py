"""Tests for FFmpeg cut_out_ranges, merge_videos, patch_video_audio_segment,
local mlx-whisper forced alignment, and Volcengine Doubao TTS 2.0 plugin + APIs."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType, RunStatus
from kernel.store import StateStore
from plugins.custom.doubao_tts import (
    DoubaoTTS2Provider,
    infer_resource_id,
    load_doubao_tts_config,
    save_doubao_tts_config,
)
from server.studio_api import build_studio_router
from transports.asr_engine import align_chunks_to_asr, is_mlx_whisper_available, transcribe_media
from transports.base import NonRetryableTransportError
from transports.media_pool import MediaProcessPool


async def _make_test_mp4(
    out_path: Path,
    *,
    width: int = 720,
    height: int = 1280,
    duration: float = 4.0,
    with_audio: bool = True,
    freq: int = 440,
) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1A2E22:s={width}x{height}:d={duration}:r=24",
    ]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration}"])
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    if with_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(out_path))
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="ignore")


async def _make_test_audio(out_path: Path, *, duration: float = 1.2, freq: int = 880) -> None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq}:sample_rate=24000:duration={duration}",
        "-c:a",
        "libmp3lame",
        str(out_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="ignore")


@pytest.mark.asyncio
async def test_asr_worker_exit_does_not_interrupt_other_subtitles(tmp_path, monkeypatch):
    # Model the native library exiting during inference, without loading Metal.
    (tmp_path / "mlx_whisper.py").write_text(
        "import os, time\n"
        "from pathlib import Path\n"
        "def transcribe(path, **options):\n"
        "    assert os.getpid() != int(os.environ['TEST_FVIDEO_PARENT_PID'])\n"
        "    if options.get('initial_prompt') == 'fail':\n"
        "        os._exit(73)\n"
        "    lock = Path(__file__).with_name('inference.lock')\n"
        "    with lock.open('x'):\n"
        "        time.sleep(0.1)\n"
        "    lock.unlink()\n"
        "    return {'text': '口播', 'segments': []}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_FVIDEO_PARENT_PID", str(os.getpid()))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    audio = tmp_path / "source.mp3"
    await _make_test_audio(audio)
    results = await asyncio.gather(
        transcribe_media(audio, initial_prompt="fail"), transcribe_media(audio), transcribe_media(audio),
        return_exceptions=True,
    )
    assert isinstance(results[0], NonRetryableTransportError)
    assert "73" in str(results[0])
    assert [item["text"] for item in results[1:]] == ["口播", "口播"]


def test_mlx_whisper_installed_and_forced_alignment_preserves_copywriting():
    assert is_mlx_whisper_available() is True

    chunks = ["台湾姐妹看过来！", "这条冰糯种翡翠手镯超显白。"]
    asr_mock = {
        "words": [
            {"start": 0.60, "end": 1.20, "word": "台湾"},
            {"start": 1.20, "end": 1.90, "word": "姐妹"},
            {"start": 1.90, "end": 2.40, "word": "看过来"},
            # Long pause between 2.4s and 4.0s
            {"start": 4.00, "end": 4.50, "word": "这条"},
            {"start": 4.50, "end": 5.30, "word": "冰糯种"},
            {"start": 5.30, "end": 6.10, "word": "翡翠手镯"},
            {"start": 6.10, "end": 6.80, "word": "超显白"},
        ]
    }
    aligned = align_chunks_to_asr(chunks, asr_mock, duration_sec=8.0)
    assert aligned is not None
    assert len(aligned) == 2
    # Exact user copywriting is untouched
    assert aligned[0][2] == chunks[0]
    assert aligned[1][2] == chunks[1]
    # Real speech timestamps (including pause gap) are preserved
    assert 0.55 <= aligned[0][0] <= 0.70
    assert 2.30 <= aligned[0][1] <= 2.50
    assert 3.90 <= aligned[1][0] <= 4.10
    assert 6.70 <= aligned[1][1] <= 6.95

    # Silent / empty ASR falls back cleanly to None
    assert align_chunks_to_asr(chunks, {"words": [], "segments": []}, duration_sec=8.0) is None


@pytest.mark.asyncio
async def test_ffmpeg_cut_out_ranges_removes_bug_segments(tmp_path: Path):
    pool = MediaProcessPool(max_workers=1)
    src = tmp_path / "src_6s.mp4"
    out = tmp_path / "cut_out.mp4"
    await _make_test_mp4(src, duration=6.0, with_audio=True)

    res = await pool.cut_out_ranges(src, out, cut_ranges_text="1.5-3.0, 4.5-5.0")
    assert out.is_file() and out.stat().st_size > 5_000
    assert res["removed_sec"] == pytest.approx(2.0, abs=0.05)
    assert res["probe"]["has_audio"] is True
    assert res["probe"]["duration_sec"] == pytest.approx(4.0, abs=0.25)
    assert len(res["keep_ranges"]) == 3


@pytest.mark.asyncio
async def test_ffmpeg_merge_videos_normalizes_mixed_resolutions_and_audio(tmp_path: Path):
    pool = MediaProcessPool(max_workers=1)
    clip1 = tmp_path / "clip1_portrait_audio.mp4"
    clip2 = tmp_path / "clip2_landscape_silent.mp4"
    out = tmp_path / "merged.mp4"
    await _make_test_mp4(clip1, width=720, height=1280, duration=2.0, with_audio=True)
    await _make_test_mp4(clip2, width=640, height=360, duration=2.0, with_audio=False)

    res = await pool.merge_videos([clip1, clip2], out)
    assert out.is_file() and out.stat().st_size > 10_000
    assert res["clip_count"] == 2
    assert res["probe"]["width"] == 720
    assert res["probe"]["height"] == 1280
    assert res["probe"]["has_audio"] is True
    assert res["probe"]["duration_sec"] == pytest.approx(4.0, abs=0.25)


@pytest.mark.asyncio
async def test_ffmpeg_patch_video_audio_segment_modes(tmp_path: Path):
    pool = MediaProcessPool(max_workers=1)
    src = tmp_path / "src_4s.mp4"
    patch_aud = tmp_path / "patch_line.mp3"
    await _make_test_mp4(src, duration=4.0, with_audio=True)
    await _make_test_audio(patch_aud, duration=1.2)

    out_patch = tmp_path / "patched.mp4"
    r1 = await pool.patch_video_audio_segment(
        src, patch_aud, out_patch, start_sec=1.2, end_sec=2.6, replace_mode="patch_range"
    )
    assert out_patch.is_file() and out_patch.stat().st_size > 5_000
    assert r1["replace_mode"] == "patch_range"
    assert r1["probe"]["duration_sec"] == pytest.approx(4.0, abs=0.25)

    out_rep = tmp_path / "replaced.mp4"
    r2 = await pool.patch_video_audio_segment(src, patch_aud, out_rep, replace_mode="replace_full")
    assert out_rep.is_file() and r2["probe"]["has_audio"] is True


@pytest.mark.asyncio
async def test_doubao_tts_2_provider_streams_audio_and_infers_resource_id(tmp_path: Path, monkeypatch):
    assert infer_resource_id("zh_female_vv_uranus_bigtts") == "seed-tts-2.0"
    assert infer_resource_id("S_my_clone_voice_01") == "seed-icl-2.0"

    cfg_path = tmp_path / "doubao_tts_config.json"
    saved = save_doubao_tts_config(api_key="test-volc-key", default_speaker="zh_female_xiaohe_uranus_bigtts", config_path=cfg_path)
    assert saved["configured"] is True
    loaded = load_doubao_tts_config(cfg_path)
    assert loaded["api_key"] == "test-volc-key"

    captured: dict[str, Any] = {}
    fake_mp3 = b"ID3-fake-doubao-2.0-audio-bytes"

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        lines = [
            json.dumps({"code": 0, "message": "", "data": base64.b64encode(fake_mp3[:12]).decode()}),
            json.dumps({"code": 0, "message": "", "data": base64.b64encode(fake_mp3[12:]).decode()}),
            json.dumps({"code": 0, "data": None, "sentence": {"text": "你好，这支翡翠手镯超显白。"}}),
            json.dumps({"code": 20000000, "message": "OK", "data": None, "usage": {"text_words": 12}}),
        ]
        return httpx.Response(200, content=("\n".join(lines) + "\n").encode("utf-8"))

    transport = httpx.MockTransport(_handler)
    orig_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr("plugins.custom.doubao_tts.httpx.AsyncClient", _patched_client)

    provider = DoubaoTTS2Provider(config_path=cfg_path)
    out_mp3 = tmp_path / "line_01.mp3"
    res = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.AUDIO_GENERATE,
            run_id="run_t1",
            node_name="doubao_test",
            payload={
                "text": "你好，这支翡翠手镯超显白。",
                "speaker": "zh_female_vv_uranus_bigtts",
                "context_text": "亲切自然，像珠宝顾问跟熟客聊天",
                "speech_rate": 10,
                "output_path": str(out_mp3),
            },
        )
    )
    assert out_mp3.read_bytes() == fake_mp3
    assert res.provider == "doubao.tts_2_0"
    assert res.data["resource_id"] == "seed-tts-2.0"
    assert captured["headers"]["x-api-key"] == "test-volc-key"
    assert captured["headers"]["x-api-resource-id"] == "seed-tts-2.0"
    assert "亲切自然" in captured["body"]["req_params"]["additions"]


class _StubPostExecutor:
    def __init__(self) -> None:
        self.calls: list[CapabilityRequest] = []

    async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any] | None = None) -> CapabilityResult:
        self.calls.append(req)
        if req.capability == CapabilityType.AUDIO_GENERATE and req.preferred_provider == "doubao.tts_2_0":
            out = Path(req.payload["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"fake-mp3")
            return CapabilityResult(
                provider="doubao.tts_2_0",
                artifact_uri=str(out),
                data={"audio_path": str(out), "speaker": req.payload["speaker"], "resource_id": "seed-tts-2.0"},
            )
        op = req.payload.get("operation")
        if op == "transcribe_media":
            return CapabilityResult(
                provider="local.ffmpeg_pool",
                data={"engine": "mlx-whisper", "text": "台湾姐妹看过来", "segments": [{"start": 0.2, "end": 1.8, "text": "台湾姐妹看过来"}]},
            )
        out_p = Path(req.payload["output_path"])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(b"fake-mp4")
        if op == "cut_out_ranges":
            return CapabilityResult(provider="local.ffmpeg_pool", data={"output_path": str(out_p), "removed_sec": 1.5, "probe": {"duration_sec": 8.5}})
        if op == "merge_videos":
            return CapabilityResult(provider="local.ffmpeg_pool", data={"output_path": str(out_p), "clip_count": 2, "probe": {"duration_sec": 14.0}})
        if op == "patch_video_audio_segment":
            return CapabilityResult(
                provider="local.ffmpeg_pool",
                data={"output_path": str(out_p), "start_sec": 2.0, "end_sec": 4.2, "probe": {"duration_sec": 10.0}},
            )
        raise AssertionError(f"Unexpected call: {req.capability} {req.payload}")


class _StubRt:
    def __init__(self, store: StateStore) -> None:
        self.store = store
        self.executor = _StubPostExecutor()


@pytest.mark.asyncio
async def test_studio_api_cut_merge_transcribe_and_doubao_tts(tmp_path: Path):
    store = StateStore(tmp_path / "s.db")
    await store.init()
    rt = _StubRt(store)

    v1 = tmp_path / "v1.mp4"
    v2 = tmp_path / "v2.mp4"
    v1.write_bytes(b"v1")
    v2.write_bytes(b"v2")
    init_state = {
        "jobs": [
            {"id": "job_01", "index": 1, "region": "台湾", "copywriting": "原文案", "output_path": str(v1), "status": "done"}
        ]
    }
    run_id = await store.create_run("shihuaji_batch", "completed", init_state, run_id="run_post_all")
    await store.update_run(run_id, status=RunStatus.DONE, current_node="completed", state=init_state)

    app = FastAPI()
    app.state.runtime = rt
    app.include_router(build_studio_router())
    client = TestClient(app)

    # 1) Cut AI bug range
    r_cut = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={"operation": "cut_ranges", "cut_ranges_text": "3.0-4.5"},
    )
    assert r_cut.status_code == 200, r_cut.text
    assert "剪除穿帮段" in r_cut.json()["job"]["detail"]

    # 2) Merge 2 clips
    r_merge = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={"operation": "merge_videos", "clip_paths": [str(v1), str(v2)]},
    )
    assert r_merge.status_code == 200, r_merge.text
    assert "合并 2 段视频" in r_merge.json()["job"]["detail"]

    # 3) On-demand mlx-whisper transcribe with TC conversion
    r_asr = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/transcribe",
        json={"zh_script": "zh_hant"},
    )
    assert r_asr.status_code == 200, r_asr.text
    assert "姐妹看過來" in r_asr.json()["text"]

    # 4) Doubao TTS 2.0 local range patch
    r_tts = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/doubao-tts",
        json={
            "text": "这支手镯种水特别通透。",
            "speaker": "zh_female_vv_uranus_bigtts",
            "apply_mode": "patch_range",
            "start_sec": 2.0,
            "end_sec": 4.2,
        },
    )
    assert r_tts.status_code == 200, r_tts.text
    assert "豆包语音 2.0 局部补录替换" in r_tts.json()["job"]["detail"]
