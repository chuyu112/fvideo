"""TVC scoring with a local CLI stub. The media and cache paths are real."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from kernel.guard import GuardedExecutor
from kernel.models import CapabilityType
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from plugins.custom.jimeng_audio import JimengAudioProvider
from server import studio_api
from transports.media_pool import MediaPoolProvider, resolve_media_binary
from workflows import audio_pipeline

URL = "/api/v1/studio/seed-scoring/render"
PROMPT = "<USER_INPUT>\n  <USER_INPUT_2>"


def ffmpeg(*args):
    subprocess.run([resolve_media_binary("ffmpeg"), "-v", "error", *args], check=True, capture_output=True)


@pytest.fixture
async def studio(tmp_path, monkeypatch):
    monkeypatch.setattr(studio_api, "_project_root", lambda: tmp_path)
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(tmp_path))
    store = StateStore(tmp_path / "state.db")
    await store.init()
    router = CapabilityRouter()
    media = MediaPoolProvider()
    media.invoke = AsyncMock(wraps=media.invoke)
    router.register_provider(media.name, media)
    router.update_route_hot(CapabilityType.MEDIA_PROCESS.value, [media.name])
    runner = AsyncMock()
    plugin = JimengAudioProvider(runner=runner)
    plugin.invoke = AsyncMock(wraps=plugin.invoke)
    router.register_provider(plugin.name, plugin)
    executor = GuardedExecutor(store, router)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(executor=executor, store=store)
    app.include_router(studio_api.build_studio_router())
    src = tmp_path / "original.mp4"
    req = {"video_path": str(src), "mode": "bgm_only", "bgm_prompt": PROMPT, "runway_replace": True}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(
            client=client, req=req, src=src, executor=executor, media=media, plugin=plugin, runner=runner,
        )


async def test_invalid_runway_settings_blocked_without_submission(studio):
    studio.src.write_bytes(b"fixture")
    for override in (
        {"bgm_prompt": "   "}, {"sfx_prompt": "extra"}, {"audio_provider": "other"},
        {"audio_provider": ""}, {"mode": "single_pass"}, {"mode": "dual_pass"}, {"runway_replace": "true"},
    ):
        response = await studio.client.post(URL, json=studio.req | override)
        assert response.status_code in (400, 422)
    with pytest.raises(ValueError, match="另存"):
        await audio_pipeline.run_commercial_seed_audio_pipeline(
            executor=studio.executor, run_id="test", job_tag="tvc", video_path=str(studio.src),
            work_dir=studio.src.parent, output_mp4=studio.src, routing_mode="bgm_only",
            bgm_style=PROMPT, runway_replace=True,
        )
    studio.media.invoke.assert_not_awaited()
    studio.runner.assert_not_awaited()


async def test_reject_proxy_with_audio_before_upload(studio):
    studio.src.write_bytes(b"fixture")
    studio.executor.execute = AsyncMock(side_effect=[
        SimpleNamespace(data={"has_audio": True, "duration_sec": 26}),
        SimpleNamespace(data={"output_path": str(studio.src), "probe": {"has_audio": True, "has_video": True}}),
    ])
    result = await studio.client.post(URL, json=studio.req)
    assert result.status_code == 502 and "静音检查" in result.text
    studio.runner.assert_not_awaited()


@pytest.mark.parametrize("failure", ["", "qa", "gate", "provider"], ids=["success", "qa", "gate", "provider"])
async def test_runway_replacement(studio, tmp_path, failure):
    # Color card and non-musical test noise. Exercise sources both with and without audio.
    with_audio = ["-f", "lavfi", "-i", "anoisesrc=d=26:a=0.05:seed=1", "-c:a", "aac"] if not failure else []
    ffmpeg("-f", "lavfi", "-i", "color=s=90x160:r=24:d=26", *with_audio, "-c:v", "libx264", str(studio.src))
    original = studio.src.read_bytes()
    creates = []

    async def fake_cli(cmd, timeout):
        if "current" in cmd:
            data = {"currentCanvas": {"projectId": "local-test"}}
        elif "upload" in cmd:
            assert cmd[cmd.index("--type") + 1] == "video"
            uploaded = Path(cmd[cmd.index("--file") + 1])
            assert uploaded != studio.src
            assert not (await studio.media.pool.probe(uploaded))["has_audio"]
            data = {"resourceId": "silent-test-video"}
        elif "create" in cmd:
            creates.append(cmd)
            assert cmd[cmd.index("--model") + 1] == "seed_audio_v1_5"
            assert cmd[cmd.index("--mode") + 1] == "tts"
            assert cmd[cmd.index("--scenario") + 1] == "omni-dubbing"
            assert cmd[cmd.index("--prompt") + 1] == PROMPT
            assert cmd.count("--ref") == 1 and "res:silent-test-video" in cmd
            assert "--yes" not in cmd and "--voice-id" not in cmd
            if failure == "provider":
                raise TimeoutError("test timeout")
            data = {"submission": {"submitId": cmd[cmd.index("--submit-id") + 1]}}
        elif "wait" in cmd:
            data = {"state": "succeeded", "resources": [{"resourceId": "test-output", "state": "succeeded"}]}
        elif "download" in cmd:
            out = cmd[cmd.index("--output") + 1]
            source = "anullsrc=d=26" if failure == "qa" else "anoisesrc=d=26:a=0.05:seed=2"
            filters = ["-af", "volume=0:enable='between(t,5,10)'"] if failure == "gate" else []
            ffmpeg("-f", "lavfi", "-i", source, *filters, out)
            data = {"outputPath": out}
        else:
            raise AssertionError(cmd)
        return 0, json.dumps({"ok": True, "data": data}), ""

    studio.runner.side_effect = fake_cli
    result = await studio.client.post(URL, json=studio.req)
    assert len(creates) == 1, result.text
    studio.plugin.invoke.assert_awaited_once()
    assert studio.src.read_bytes() == original
    audio = studio.plugin.invoke.await_args.args[0]
    assert audio.input_files == [audio.payload["video_path"]]
    assert audio.payload["submit_id"] in creates[0]
    assert audio.idempotent and audio.preferred_provider == "jimeng.seed_audio_15" and not audio.allow_fallback
    ops = {call.args[0].payload["operation"]: call.args[0].payload for call in studio.media.invoke.await_args_list}
    assert "demux_audio" not in ops
    if failure:
        assert result.status_code == 502, result.text
        assert {"provider": "test timeout", "qa": "未通过质检", "gate": "abnormal_silence"}[failure] in result.text
        assert ("gate_check" in ops) == (failure == "gate")
        assert not list((tmp_path / "outputs").rglob("*.mp4"))
        return

    assert result.status_code == 200, result.text
    assert "mix_commercial_tracks" not in ops
    assert ops["mux_audio_video"]["audio_path"] == audio.payload["output_path"]
    entry = result.json()["entry"]
    assert entry["runway_replace"] and entry["mode"] == "bgm_only" and entry["duration_sec"] == 26
    assert entry["bgm_prompt"] == PROMPT and set(entry["tracks"]) == {"bgm"}
    output = Path(result.json()["output_video"])
    assert output != studio.src and output.is_file()
    report = await studio.media.pool.gate_check(output)
    assert report["passed"] and report["probe"]["video_frames"] == 624
    assert report["av_drift_sec"] <= 0.05
    again = await studio.client.post(URL, json=studio.req)
    assert again.status_code == 200 and Path(again.json()["output_video"]) != output
    studio.plugin.invoke.assert_awaited_once()
    assert output.is_file() and studio.src.read_bytes() == original


async def test_legacy_scoring_still_defaults_to_original_audio(studio, monkeypatch):
    studio.src.write_bytes(b"fixture")
    pipeline = AsyncMock(return_value={})
    monkeypatch.setattr(audio_pipeline, "run_commercial_seed_audio_pipeline", pipeline)
    req = dict(studio.req)
    del req["runway_replace"]
    result = await studio.client.post(URL, json=req)
    assert result.status_code == 200
    assert not pipeline.await_args.kwargs["runway_replace"] and pipeline.await_args.kwargs["enable_ducking"]
    studio.runner.assert_not_awaited()
