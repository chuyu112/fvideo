"""Tests for the two standalone Seed plugins:
1. Seed Voice Studio Plugin (Doubao-TTS 2.0 / custom cloned voices like 花花3 / single & dialogue modes / history)
2. Seed Audio 1.5 Video Scoring & SFX Tool (Vision LLM breakdown -> demux -> silent video + prompts -> remix voice)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from kernel.store import StateStore
from plugins.custom.doubao_tts import (
    delete_custom_voice,
    load_doubao_tts_config,
    save_doubao_tts_config,
    upsert_custom_voice,
)
from server.studio_api import build_studio_router
from transports.media_pool import MediaProcessPool


async def _make_tone_mp3(path: Path, *, freq: int = 440, dur: float = 0.6) -> None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq}:sample_rate=24000:duration={dur}",
        "-c:a",
        "libmp3lame",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="ignore")


def test_custom_voice_library_crud(tmp_path: Path):
    cfg_file = tmp_path / "doubao_tts_config.json"
    cfg = upsert_custom_voice(
        voice_id="S_huahua3_clone",
        label="花花3",
        note="复刻 2.0 主播音色",
        config_path=cfg_file,
    )
    assert len(cfg["custom_voices"]) == 1
    assert cfg["custom_voices"][0]["label"] == "花花3"
    assert cfg["custom_voices"][0]["resource_id"] == "seed-icl-2.0"

    cfg2 = delete_custom_voice("S_huahua3_clone", config_path=cfg_file)
    assert cfg2["custom_voices"] == []
    assert load_doubao_tts_config(cfg_file)["custom_voices"] == []


def test_doubao_tts_config_auth_mode_switching_clears_stale_key(tmp_path: Path):
    cfg_file = tmp_path / "doubao_tts_config.json"
    # First user saves an invalid short single api_key
    c1 = save_doubao_tts_config(api_key="stale_bad_k", config_path=cfg_file)
    assert c1["api_key"] == "stale_bad_k"

    # Then user switches to AppID + Access Token without sending api_key
    c2 = save_doubao_tts_config(app_id="1234567890", access_key="real_access_token", config_path=cfg_file)
    assert c2["api_key"] == ""
    assert c2["app_id"] == "1234567890"
    assert c2["access_key"] == "real_access_token"

    # Switching back to single api_key clears stale app_id / access_key
    c3 = save_doubao_tts_config(api_key="00000000-1111-2222-3333-444444444444", config_path=cfg_file)
    assert c3["api_key"] == "00000000-1111-2222-3333-444444444444"
    assert c3["app_id"] == ""
    assert c3["access_key"] == ""


@pytest.mark.asyncio
async def test_ffmpeg_concat_audio_with_pause_for_dialogue(tmp_path: Path):
    pool = MediaProcessPool(max_workers=1)
    t1 = tmp_path / "turn1.mp3"
    t2 = tmp_path / "turn2.mp3"
    out = tmp_path / "dialogue.mp3"
    await _make_tone_mp3(t1, freq=440, dur=0.6)
    await _make_tone_mp3(t2, freq=660, dur=0.7)

    res = await pool.concat_audio_with_pause([t1, t2], out, pause_ms=400)
    assert out.is_file() and out.stat().st_size > 2_000
    assert res["turn_count"] == 2
    assert res["probe"]["duration_sec"] == pytest.approx(1.7, abs=0.25)


class _PluginStubExecutor:
    def __init__(self, tmp_dir: Path) -> None:
        self.tmp_dir = tmp_dir
        self.calls: list[CapabilityRequest] = []

    async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any] | None = None) -> CapabilityResult:
        self.calls.append(req)
        if req.capability == CapabilityType.AUDIO_GENERATE:
            out = Path(req.payload["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"fake-audio-bytes")
            return CapabilityResult(
                provider=req.preferred_provider or "doubao.tts_2_0",
                artifact_uri=str(out),
                data={
                    "audio_path": str(out),
                    "output_path": str(out),
                    "speaker": req.payload.get("speaker", "S_huahua3"),
                    "resource_id": "seed-icl-2.0",
                },
            )
        if req.capability == CapabilityType.VISION_ANALYZE:
            return CapabilityResult(
                provider="agy.neon4",
                data={
                    "overall_mood": "东方轻奢、温润沉静",
                    "music_style": "古筝配柔和弦乐，人声处克制",
                    "timeline": [
                        {
                            "start_sec": 0.0,
                            "end_sec": 4.0,
                            "visual_action": "花花托起满绿翡翠手镯特写",
                            "emotion": "惊艳温润",
                            "sfx_cue": "手镯轻放丝绒托盘微响",
                            "bgm_cue": "轻柔古筝拨弦引入",
                        },
                        {
                            "start_sec": 4.0,
                            "end_sec": 10.0,
                            "visual_action": "自然光下展示种水与上手试戴",
                            "emotion": "高级松弛",
                            "sfx_cue": "无",
                            "bgm_cue": "弦乐柔和铺底，人声处压低",
                        },
                    ],
                    "bgm_prompt": "0.0s-4.0s 轻柔古筝拨弦引入；4.0s-10.0s 柔和弦乐铺底，人声处保持克制，纯器乐无人声。",
                    "sfx_prompt": "1.2s 翡翠手镯轻放丝绒托盘清脆微响，其余时段安静。",
                },
            )
        if req.capability == CapabilityType.MEDIA_PROCESS:
            op = req.payload.get("operation")
            if op == "probe":
                return CapabilityResult(
                    provider="local.ffmpeg_pool",
                    data={"duration_sec": 10.0, "has_audio": True, "width": 720, "height": 1280},
                )
            if op == "qa_audio_track":
                return CapabilityResult(
                    provider="local.ffmpeg_pool",
                    data={"passed": True, "blocking_issues": [], "recommended_attenuation_db": 0.0},
                )
            out = Path(req.payload["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"fake-media-bytes")
            return CapabilityResult(
                provider="local.ffmpeg_pool",
                artifact_uri=str(out),
                data={
                    "output_path": str(out),
                    "has_audio": True,
                    "probe": {"duration_sec": 10.0, "has_audio": True},
                },
            )
        raise AssertionError(f"Unexpected call: {req.capability} {req.payload}")


class _StubRuntime:
    def __init__(self, store: StateStore, tmp_dir: Path) -> None:
        self.store = store
        self.executor = _PluginStubExecutor(tmp_dir)


@pytest.mark.asyncio
async def test_standalone_seed_voice_and_seed_scoring_apis(tmp_path: Path, monkeypatch):
    # Isolate config & history files into tmp_path
    cfg_path = tmp_path / "doubao_tts_config.json"
    hist_path = tmp_path / "tts_history.json"
    monkeypatch.setattr("plugins.custom.doubao_tts._default_config_path", lambda: cfg_path)
    monkeypatch.setattr("plugins.custom.doubao_tts._default_history_path", lambda: hist_path)

    store = StateStore(tmp_path / "test.db")
    await store.init()
    rt = _StubRuntime(store, tmp_path)

    app = FastAPI()
    app.state.runtime = rt
    app.include_router(build_studio_router())
    client = TestClient(app)

    # 1) Save custom cloned voice "花花3"
    r_v = client.post(
        "/api/v1/studio/seed-voice/voices",
        json={"voice_id": "S_huahua3", "label": "花花3", "note": "复刻 2.0"},
    )
    assert r_v.status_code == 200, r_v.text
    assert r_v.json()["custom_voices"][0]["label"] == "花花3"

    # 2) Standalone single-speaker synthesis (pitch + speech_rate + context_text)
    r_single = client.post(
        "/api/v1/studio/seed-voice/synthesize",
        json={
            "engine": "doubao_tts_2_0",
            "mode": "single",
            "text": "拾花集里拾起美好。",
            "speaker": "S_huahua3",
            "speaker_label": "花花3",
            "context_text": "亲切温暖、语速柔和",
            "pitch": 2,
            "speech_rate": -5,
            "loudness_rate": 5,
        },
    )
    assert r_single.status_code == 200, r_single.text
    assert r_single.json()["entry"]["speaker_label"] == "花花3"
    tts_call = next(c for c in rt.executor.calls if c.capability == CapabilityType.AUDIO_GENERATE)
    assert tts_call.payload["pitch"] == 2
    assert tts_call.payload["speaker"] == "S_huahua3"

    # 3) Standalone two-person dialogue synthesis
    rt.executor.calls.clear()
    r_dlg = client.post(
        "/api/v1/studio/seed-voice/synthesize",
        json={
            "engine": "doubao_tts_2_0",
            "mode": "dialogue",
            "pause_ms": 300,
            "dialogue_turns": [
                {"speaker": "S_huahua3", "speaker_label": "花花3", "text": "这支手镯水头很润！"},
                {"speaker": "zh_male_m191_uranus_bigtts", "speaker_label": "云舟 2.0", "text": "确实通透高级。"},
            ],
        },
    )
    assert r_dlg.status_code == 200, r_dlg.text
    assert r_dlg.json()["entry"]["mode"] == "dialogue"
    assert any(c.payload.get("operation") == "concat_audio_with_pause" for c in rt.executor.calls)

    # 4) Seed Audio 1.5 Scoring Tool — Step 1: Analyze video -> timestamped prompts
    src_vid = tmp_path / "sample_jade.mp4"
    src_vid.write_bytes(b"fake-video-bytes")
    rt.executor.calls.clear()
    r_an = client.post(
        "/api/v1/studio/seed-scoring/analyze",
        json={"video_path": str(src_vid), "style_hint": "轻奢新中式"},
    )
    assert r_an.status_code == 200, r_an.text
    an_data = r_an.json()
    assert len(an_data["timeline"]) == 2
    assert "0.0s-4.0s" in an_data["bgm_prompt"]
    assert "手镯" in an_data["sfx_prompt"]

    # 5) Seed Audio 1.5 Scoring Tool — Steps 2->3->4: Demux -> Silent Video + Prompts -> Remix voice
    rt.executor.calls.clear()
    r_ren = client.post(
        "/api/v1/studio/seed-scoring/render",
        json={
            "video_path": str(src_vid),
            "mode": "bgm_only",
            "bgm_prompt": an_data["bgm_prompt"],
            "sfx_prompt": an_data["sfx_prompt"],
            "timeline": an_data["timeline"],
            "audio_provider": "jimeng.seed_audio_15",
            "enable_ducking": False,
        },
    )
    assert r_ren.status_code == 200, r_ren.text
    ops = [c.payload.get("operation") for c in rt.executor.calls if c.capability == CapabilityType.MEDIA_PROCESS]
    assert "demux_audio" in ops
    assert "create_silent_proxy" in ops
    assert "mix_commercial_tracks" in ops
    mix_call = next(c for c in rt.executor.calls if c.payload.get("operation") == "mix_commercial_tracks")
    assert mix_call.payload.get("enable_ducking") is False
    sa_calls = [c for c in rt.executor.calls if c.capability == CapabilityType.AUDIO_GENERATE]
    assert len(sa_calls) == 1
    assert sa_calls[0].preferred_provider == "jimeng.seed_audio_15"
    assert "proxy_silent.mp4" in str(sa_calls[0].payload.get("video_proxy") or "")

    # 6) Auth failure surfaces clean actionable detail (HTTP 401) instead of raw 500 Internal Server Error
    async def _fail_auth(req: CapabilityRequest, budget_state: dict[str, Any] | None = None) -> CapabilityResult:
        raise RuntimeError(
            "能力 audio.generate 全部候选插件失败: doubao.tts_2_0: "
            "NonRetryableTransportError(API 密钥无效 (HTTP 401)：请点右上角「API 密钥」填入火山引擎【豆包语音】控制台的真实 API Key)"
        )

    monkeypatch.setattr(rt.executor, "execute", _fail_auth)
    r_err = client.post(
        "/api/v1/studio/seed-voice/synthesize",
        json={"engine": "doubao_tts_2_0", "mode": "single", "text": "测试鉴权报错展示"},
    )
    assert r_err.status_code == 401
    assert r_err.json()["detail"].startswith("API 密钥无效 (HTTP 401)")


@pytest.mark.asyncio
async def test_seed_scoring_vision_models_reasoning_effort_and_kimi_provider(tmp_path: Path, monkeypatch):
    import json
    import httpx
    from plugins.custom.kimi_vision import KimiVisionProvider, save_kimi_vision_config

    kimi_cfg_path = tmp_path / "kimi_vision_config.json"
    monkeypatch.setattr("plugins.custom.kimi_vision._default_kimi_config_path", lambda: kimi_cfg_path)

    store = StateStore(tmp_path / "test_vision.db")
    await store.init()
    rt = _StubRuntime(store, tmp_path)

    app = FastAPI()
    app.state.runtime = rt
    app.include_router(build_studio_router())
    client = TestClient(app)

    # 1) Bootstrap exposes all 4 Google models + Kimi K2.5
    r_boot = client.get("/api/v1/studio/seed-scoring/bootstrap")
    assert r_boot.status_code == 200
    ids = [m["id"] for m in r_boot.json()["vision_models"]]
    assert ids == [
        "agy:gemini-4-neon",
        "agy:gemini-4-hydrogen",
        "agy:gemini-4-carbon",
        "agy:gemini-pro-orchestrator-neon",
        "kimi:kimi-k2.5",
    ]

    src_vid = tmp_path / "demo.mp4"
    src_vid.write_bytes(b"fake-mp4-video-payload")

    # 2) Separate model + reasoning effort routing for Google Carbon (low)
    rt.executor.calls.clear()
    r_carb = client.post(
        "/api/v1/studio/seed-scoring/analyze",
        json={
            "video_path": str(src_vid),
            "vision_model": "agy:gemini-4-carbon",
            "reasoning_effort": "low",
        },
    )
    assert r_carb.status_code == 200, r_carb.text
    v_call = next(c for c in rt.executor.calls if c.capability == CapabilityType.VISION_ANALYZE)
    assert v_call.preferred_provider == "agy.carbon"
    assert v_call.payload["model"] == "gemini-4-carbon-low"
    assert v_call.payload["reasoning_effort"] == "low"
    assert v_call.allow_fallback is False

    # 3) Separate model + reasoning effort routing for Google Hydrogen (xhigh)
    rt.executor.calls.clear()
    r_hyd = client.post(
        "/api/v1/studio/seed-scoring/analyze",
        json={
            "video_path": str(src_vid),
            "vision_model": "agy:gemini-4-hydrogen",
            "reasoning_effort": "xhigh",
        },
    )
    assert r_hyd.status_code == 200, r_hyd.text
    v_call2 = next(c for c in rt.executor.calls if c.capability == CapabilityType.VISION_ANALYZE)
    assert v_call2.preferred_provider == "agy.hydrogen"
    assert v_call2.payload["model"] == "gemini-4-hydrogen-xhigh"

    # 4) Kimi K2.5 routing + config API
    r_kcfg = client.post("/api/v1/studio/seed-scoring/kimi-config", json={"api_key": "sk-test-kimi-key"})
    assert r_kcfg.status_code == 200 and r_kcfg.json()["configured"] is True

    rt.executor.calls.clear()
    r_kimi = client.post(
        "/api/v1/studio/seed-scoring/analyze",
        json={
            "video_path": str(src_vid),
            "vision_model": "kimi:kimi-k2.5",
            "reasoning_effort": "low",
        },
    )
    assert r_kimi.status_code == 200, r_kimi.text
    v_call3 = next(c for c in rt.executor.calls if c.capability == CapabilityType.VISION_ANALYZE)
    assert v_call3.preferred_provider == "kimi.vision"
    assert v_call3.payload["model"] == "kimi-k2.5"
    assert v_call3.payload["reasoning_effort"] == "low"

    # 5) KimiVisionProvider directly sends video_url + thinking toggle + validates schema
    captured: list[dict[str, Any]] = []

    def _kimi_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "overall_mood": "温润轻奢",
                                    "music_style": "古筝配弦乐",
                                    "timeline": [
                                        {
                                            "start_sec": 0.0,
                                            "end_sec": 5.0,
                                            "visual_action": "手镯展示",
                                            "emotion": "柔和",
                                            "sfx_cue": "无",
                                            "bgm_cue": "古筝起奏",
                                        }
                                    ],
                                    "bgm_prompt": "0.0s-5.0s 轻柔古筝纯器乐",
                                    "sfx_prompt": "安静无拟音",
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )

    transport = httpx.MockTransport(_kimi_handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        "plugins.custom.kimi_vision.httpx.AsyncClient",
        lambda *a, **kw: orig_client(*a, transport=transport, **kw),
    )

    save_kimi_vision_config(api_key="sk-test-kimi-key", config_path=kimi_cfg_path)
    prov = KimiVisionProvider(config_path=kimi_cfg_path)
    res_low = await prov.invoke(
        CapabilityRequest(
            capability=CapabilityType.VISION_ANALYZE,
            run_id="t_kimi",
            node_name="kimi_low",
            payload={"prompt": "分析视频", "video_path": str(src_vid), "model": "kimi-k2.5", "reasoning_effort": "low"},
            output_schema={"type": "object", "required": ["bgm_prompt"]},
        )
    )
    assert res_low.data["bgm_prompt"] == "0.0s-5.0s 轻柔古筝纯器乐"
    assert captured[-1]["thinking"] == {"type": "disabled"}
    assert captured[-1]["temperature"] == 0.6
    assert captured[-1]["messages"][0]["content"][0]["type"] == "video_url"
    assert captured[-1]["messages"][0]["content"][0]["video_url"]["url"].startswith("data:video/mp4;base64,")

    await prov.invoke(
        CapabilityRequest(
            capability=CapabilityType.VISION_ANALYZE,
            run_id="t_kimi",
            node_name="kimi_high",
            payload={"prompt": "分析视频", "video_path": str(src_vid), "model": "kimi-k2.5", "reasoning_effort": "high"},
            output_schema={"type": "object", "required": ["bgm_prompt"]},
        )
    )
    assert captured[-1]["thinking"] == {"type": "enabled"}
    assert captured[-1]["temperature"] == 1.0
