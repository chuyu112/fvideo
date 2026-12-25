"""Drive the local FFmpeg tool and the same task endpoint used by the Mac client."""
import base64
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from kernel.models import CapabilityType
from kernel.store import StateStore
from server import studio_api
from transports.media_pool import MediaPoolProvider, resolve_media_binary


@pytest.fixture
async def studio(tmp_path, offline_studio):
    source = tmp_path / "视频 01.mp4"
    subprocess.run([
        resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "color=c=#734634:s=180x320:r=24:d=0.5", "-vf", "drawbox=x=80:y=212:w=14:h=24:c=white:t=2",
        "-c:v", "libx264", str(source),
    ], check=True)
    store = StateStore(tmp_path / "data.db")
    await store.init()
    media = MediaPoolProvider()
    calls = []

    async def execute(req, budget_state):
        assert req.capability == CapabilityType.MEDIA_PROCESS
        assert req.preferred_provider == "local.ffmpeg_pool" and not req.allow_fallback
        calls.append(req.payload)
        return await media.invoke(req)

    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store, executor=SimpleNamespace(execute=execute))
    app.include_router(studio_api.build_studio_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/studio/") as http:
        yield http, source, store, calls


OPTIONS = {"mode": "white", "rect": [0.15, 0.6, 0.7, 0.2], "blur_strength": 12}


async def test_preview_and_separate_versions_preserve_source(studio):
    client, video, _, calls = studio
    original = video.read_bytes()
    payload = {"video_path": str(video)}
    frame = await client.post("subtitle-removal/preview", json=dict(payload, seconds=10))
    assert frame.status_code == 200, frame.text
    assert not frame.json()["has_subtitles"] and 0 <= frame.json()["seconds"] < frame.json()["duration"]
    payload["subtitle_removal"] = OPTIONS
    result = await client.post("subtitle-removal/preview", json=dict(payload, seconds=10))
    assert result.status_code == 200, result.text
    assert base64.b64decode(result.json()["frame_png_b64"]).startswith(b"\x89PNG")
    assert frame.json()["frame_png_b64"] != result.json()["frame_png_b64"]
    assert not list(studio_api._outputs_dir().rglob("*.mp4"))
    outputs = []
    for _ in range(2):
        res = await client.post("subtitle-removal/export", json=payload)
        assert res.status_code == 200, res.text
        output = Path(res.json()["output_path"])
        assert output.stat().st_size and output.stem == output.parent.name
        assert output.parent.parent == studio_api._outputs_dir() / "去字幕"
        outputs.append(output)
    assert outputs[0] != outputs[1] and video.read_bytes() == original
    assert not calls


async def test_reject_invalid_inputs_no_overwrite_or_failed_exports(studio):
    client, video, _, calls = studio
    before = video.read_bytes()
    for options in ({"mode": "soft"}, {"mode": "other"}, dict(OPTIONS, rect=[0.9, 0.1, 0.5, 0.2]),
                    dict(OPTIONS, rect=[0, 0, 1, 0]), dict(OPTIONS, blur_strength=-9)):
        res = await client.post("subtitle-removal/export", json={"video_path": str(video), "subtitle_removal": options})
        assert res.status_code in {400, 422}, res.text
    for external in ("https://example.invalid/test.mp4", "a.mp4", __file__):
        res = await client.post("subtitle-removal/preview", json={"video_path": external})
        assert res.status_code == 400
    assert not list((studio_api._outputs_dir() / "去字幕").glob("*"))
    assert video.read_bytes() == before and not calls


async def test_only_local_clients_can_preview_paths(offline_studio):
    app = FastAPI()
    app.include_router(studio_api.build_studio_router())
    remote = httpx.ASGITransport(app=app, client=("192.0.2.10", 1234))
    async with httpx.AsyncClient(transport=remote, base_url="http://test/api/v1/studio/") as http:
        response = await http.post("subtitle-removal/preview", json={"video_path": "/tmp/test.mp4"})
        assert response.status_code == 403


async def test_apply_only_to_selected_version_restore_and_legacy_ratio(studio):
    client, source, store, calls = studio
    original = source.read_bytes()
    srt = source.with_suffix(".srt")
    srt.write_text("1\n00:00:00,000 --> 00:00:00,430\n测试\n", encoding="utf-8")
    job = dict(id="item", status="done", index=1, region="台湾", title="测试", copywriting="测试",
               output_path=str(source), subtitle_zh_path=str(srt), burned_subtitle_mode="中文字幕")
    rid = await store.create_run("shihuaji", "completed", {"batch_status": "done", "jobs": [job]}, planned_only=True)
    url = f"batches/{rid}/jobs/item/post-edit"
    payload = {"operation": "remove_subtitles_ffmpeg", "subtitle_removal": OPTIONS, "expected_output_path": str(source)}
    response = await client.post(url, json=dict(payload, preview_only=True))
    assert response.status_code == 400 and not calls
    result = await client.post(url, json=payload)
    assert result.status_code == 200, result.text
    saved = result.json()["job"]
    assert saved["burned_subtitle_mode"] == "无字幕" and saved["original_output_path"] == str(source)
    assert len(calls) == 1 and calls[0]["mode"] == "white" and calls[0]["rect"] == OPTIONS["rect"]
    assert Path(saved["output_path"]).is_file() and Path(saved["subtitle_zh_path"]).read_text() == srt.read_text()
    assert (await client.post(url, json=payload)).status_code == 409 and len(calls) == 1
    restored = await client.post(
        url, json={"operation": "restore_original", "expected_output_path": saved["output_path"]},
    )
    assert restored.json()["job"]["burned_subtitle_mode"] == "中文字幕"
    assert restored.json()["job"]["output_path"] == str(source) and source.read_bytes() == original
    result = await client.post(url, json={"operation": "remove_subtitles_ffmpeg", "bottom_ratio": 0.2})
    assert result.status_code == 200, result.text
    assert calls[-1]["mode"] == "blur" and calls[-1]["rect"] == [0, 0.8, 1, 0.2]
