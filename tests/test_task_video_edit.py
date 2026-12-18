"""Verify desktop task editing against an isolated Studio, without any providers."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from kernel.models import CapabilityResult, CapabilityType, RunStatus
from kernel.store import StateStore
from server import studio_api
from server.runway_tasks import RunwayTasks


def _client(runtime):
    app = FastAPI()
    app.state.runtime = runtime
    app.include_router(studio_api.build_studio_router())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/studio/")


@pytest.fixture
async def runtime(offline_studio, tmp_path, monkeypatch):
    store = StateStore(tmp_path / "edits.db")
    await store.init()
    monkeypatch.setattr(studio_api, "sync_studio_history_if_changed", AsyncMock())

    async def render(req, budget_state):
        assert req.capability == CapabilityType.MEDIA_PROCESS
        assert all(Path(f).resolve().is_relative_to(tmp_path.resolve()) for f in req.input_files)
        out = Path(req.payload["output_path"])
        assert out.resolve().is_relative_to(tmp_path.resolve())
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(req.payload["operation"].encode())
        data = {"output_path": str(out), "probe": {"duration_sec": 6}}
        if req.payload["operation"] == "extract_audio":
            data["audio_path"] = str(out)
        return CapabilityResult(provider="local.ffmpeg_pool", data=data)

    return SimpleNamespace(store=store, executor=SimpleNamespace(execute=AsyncMock(side_effect=render)))


def _tvc():
    tasks = RunwayTasks(studio_api._outputs_dir() / "jade_runway")
    key = "b" * 64
    data = dict(model="seedance_2_5_flash", duration=26, ratio="9:16", resolution="480p",
                native_audio=False, prompt="原始提示词")
    rid = tasks.start(key, data, titles=True, cached=True)
    video = tasks.destination(key, True)
    video.write_bytes(b"original")
    return rid, rid, video


async def _batch(runtime, *, imported=False, has_media=True):
    video = studio_api._outputs_dir() / "普通成片.mp4"
    job = {"id": "job_01", "status": "done", "copywriting": "原文", "history_imported": imported}
    if has_media:
        video.write_bytes(b"original")
        job["output_path"] = str(video)
    state = {"batch_status": "done", "history_imported": imported, "jobs": [job]}
    rid = await runtime.store.create_run("shihuaji", "completed", state, planned_only=True)
    return rid, job["id"], video


def _url(rid, jid):
    return f"/batches/{rid}/jobs/{jid}/post-edit"


async def _edit(http, url, operation, **kwargs):
    response = await http.post(url, json={"operation": operation, **kwargs})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"]
    assert body["output_path"] == body["job"]["output_path"] == body["batch"]["jobs"][0]["output_path"]
    assert Path(body["output_path"]).is_file()
    return body


@pytest.mark.parametrize("source", ["tvc", "history", "regular"])
async def test_independent_edit_extract_audio_reopen_and_restore(runtime, source):
    rid, jid, video = _tvc() if source == "tvc" else await _batch(runtime, imported=source == "history")
    before = await runtime.store.get_run(rid)
    url = _url(rid, jid)
    execute = runtime.executor.execute
    async with _client(runtime) as http:
        assert (await http.post(_url(rid, "wrong"), json={"operation": "mute"})).status_code == 404
        execute.assert_not_called()
        clipped = await _edit(http, url, "trim_crop", start_sec=1, end_sec=7)
        path = clipped["output_path"]
        assert Path(path) != video and clipped["job"]["original_output_path"] == str(video)
        assert execute.await_args.args[0].payload["file_path"] == str(video)
        stale = await http.post(url, json={"operation": "mute", "expected_output_path": str(video)})
        assert stale.status_code == 409
        execute.assert_awaited_once()
        audio = await _edit(http, url, "extract_audio")
        wav = Path(audio["audio_path"])
        assert wav.suffix == ".wav" and wav.is_file()
        assert audio["output_path"] == path and execute.await_args.args[0].payload["file_path"] == path
        edited = await _edit(http, url, "replace_audio", audio_path=str(wav))
        assert execute.await_args.args[0].payload["audio_path"] == str(wav)
        assert execute.await_args.args[0].payload["file_path"] == path
        assert edited["job"]["original_output_path"] == str(video)
        assert edited["output_path"] not in {str(video), path}
        if source == "tvc":
            assert RunwayTasks(video.parent).destination("b" * 64, True) == video

    async with _client(runtime) as reopened:
        [batch] = (await reopened.get("/batches")).json()["batches"]
        assert batch["jobs"][0]["output_path"] == edited["output_path"]
        retrieved = (await reopened.get(f"/batches/{rid}")).json()["batch"]
        assert retrieved["id"] == rid and retrieved["jobs"][0]["output_path"] == edited["output_path"]
        restored = await _edit(reopened, url, "restore_original")
        assert restored["output_path"] == str(video)
        assert execute.await_count == 3
    assert video.read_bytes() == b"original"
    if source != "regular":
        assert await runtime.store.get_run(rid) == before


async def test_tvc_local_edit_sequence_targets_only_selected_task(runtime, tmp_path):
    rid, jid, video = _tvc()
    other_id, _, other = await _batch(runtime)
    untouched = await runtime.store.get_run(other_id)
    path = str(video)
    insert = tmp_path / "补拍镜头.mp4"
    insert.write_bytes(b"insert")
    async with _client(runtime) as http:
        for operation, media_op, params in [
            ("mute", "mute_video", {}),
            ("cut_ranges", "cut_out_ranges", {"cut_ranges_text": "0.5-1.5"}),
            ("merge_videos", "merge_videos", {}),
            ("replace_video_range", "replace_video_range", {
                "replacement_path": str(insert), "start_sec": 1, "end_sec": 2,
            }),
            ("add_subtitles", "burn_styled_subtitles", {"subtitle_text": "翡翠", "font_family": "苹方"}),
        ]:
            if operation == "merge_videos":
                params["clip_paths"] = [path, str(other)]
            result = await _edit(http, _url(rid, jid), operation, **params)
            payload = runtime.executor.execute.await_args.args[0].payload
            assert payload["file_path"] == path and payload["operation"] == media_op
            for key, value in params.items():
                parameter = {"clip_paths": "video_paths", "subtitle_text": "text"}.get(key, key)
                assert payload[parameter] == value
            path = result["output_path"]
            assert result["job"]["video_prompt"] == "原始提示词"
    assert await runtime.store.get_run(other_id) == untouched
    assert video.read_bytes() == other.read_bytes() == b"original"


async def test_import_voice_for_selected_interval_without_calling_tts(runtime, tmp_path):
    rid, jid, video = _tvc()
    voice = tmp_path / "配音.wav"
    voice.write_bytes(b"faked recording")
    async with _client(runtime) as http:
        edited = await _edit(http, _url(rid, jid), "replace_voice_range",
                             audio_path=str(voice), start_sec=0.5, end_sec=2.5)
        runtime.executor.execute.assert_awaited_once()
        payload = runtime.executor.execute.await_args.args[0].payload
        assert payload["operation"] == "patch_video_audio_segment" and payload["replace_mode"] == "patch_range"
        assert payload["patch_audio_path"] == str(voice) and payload["file_path"] == str(video)
        assert (payload["start_sec"], payload["end_sec"]) == (0.5, 2.5)
        assert edited["output_path"] != str(video) and video.read_bytes() == b"original"


async def test_reframe_whole_task_then_selected_shot_and_restore(runtime):
    rid, jid, video = _tvc()
    url = _url(rid, jid)
    async with _client(runtime) as http:
        first = await _edit(http, url, "reframe", frame_scale=1.5, frame_x=-0.3, frame_y=0.2)
        payload = runtime.executor.execute.await_args.args[0].payload
        assert payload["operation"] == "reframe" and payload["file_path"] == str(video)
        assert (payload["start_sec"], payload["end_sec"]) == (0, None)
        assert (payload["frame_scale"], payload["frame_x"], payload["frame_y"]) == (1.5, -0.3, 0.2)
        second = await _edit(http, url, "reframe", start_sec=1, end_sec=2, frame_scale=0.5)
        payload = runtime.executor.execute.await_args.args[0].payload
        assert payload["file_path"] == first["output_path"] != second["output_path"]
        assert (payload["start_sec"], payload["end_sec"]) == (1, 2)
        assert (payload["frame_scale"], payload["frame_x"], payload["frame_y"]) == (0.5, 0, 0)
        assert second["job"]["original_output_path"] == str(video)
        assert not second["keep_ranges"]
    async with _client(runtime) as reopened:
        restored = await _edit(reopened, url, "restore_original")
        assert restored["output_path"] == str(video)
    assert video.read_bytes() == b"original"


async def test_selected_voice_and_background_are_forwarded_to_local_renderer(runtime, tmp_path):
    rid, jid, video = _tvc()
    voice, bed = tmp_path / "补录.wav", tmp_path / "环境音.wav"
    voice.write_bytes(b"voice")
    bed.write_bytes(b"bed")
    options = dict(voice_in_sec=0.5, voice_out_sec=1.2, voice_offset_sec=0.3, voice_speed=1.4,
                   voice_gain_db=-6, background_path=str(bed), background_in_sec=2.4)
    async with _client(runtime) as http:
        await _edit(http, _url(rid, jid), "replace_voice_range", start_sec=1.2, end_sec=2.6,
                    audio_path=str(voice), **options)
        runtime.executor.execute.assert_awaited_once()
        request = runtime.executor.execute.await_args.args[0]
        assert request.payload["operation"] == "patch_video_audio_segment"
        assert request.input_files == [str(video), str(voice), str(bed)]
        assert all(request.payload[key] == value for key, value in options.items())


@pytest.mark.parametrize("source", ["tvc", "history"])
async def test_local_edits_cannot_dispatch_remote_work(runtime, source):
    rid, jid, _ = _tvc() if source == "tvc" else await _batch(runtime, imported=True)
    async with _client(runtime) as http:
        for payload in (
            {"operation": "remove_subtitles_libtv"},
            {"operation": "translate_subtitles", "subtitle_text": "字幕"},
            {"operation": "add_subtitles", "bilingual": True, "subtitle_text": "字幕"},
        ):
            response = await http.post(_url(rid, jid), json=payload)
            assert 400 <= response.status_code < 500
        runtime.executor.execute.assert_not_called()


async def test_imported_entry_without_local_video_stays_read_only(runtime):
    rid, jid, _ = await _batch(runtime, imported=True, has_media=False)
    async with _client(runtime) as http:
        response = await http.post(_url(rid, jid), json={"operation": "mute"})
        assert response.status_code == 409
        runtime.executor.execute.assert_not_called()


async def test_reject_invalid_material_and_ranges_before_dispatch(runtime, tmp_path):
    rid, jid, video = _tvc()
    voice = dict(operation="replace_voice_range", audio_path=str(video), start_sec=1, end_sec=2)
    async with _client(runtime) as http:
        for payload in (
            {"operation": "replace_audio", "audio_path": str(tmp_path / "missing.wav")},
            {"operation": "replace_video_range", "replacement_path": str(video), "start_sec": 2, "end_sec": 1},
            {"operation": "replace_voice_range", "audio_path": str(video), "start_sec": -1, "end_sec": 2},
            {"operation": "reframe", "frame_scale": 0.09},
            {"operation": "reframe", "frame_scale": 10.1},
            {"operation": "reframe", "frame_scale": 0.25, "frame_x": 0.53},
            {"operation": "reframe", "start_sec": 2, "end_sec": 1},
            voice | {"voice_speed": 0.49},
            voice | {"voice_gain_db": 13},
            voice | {"voice_in_sec": 1, "voice_out_sec": 1},
            voice | {"voice_offset_sec": 1},
            voice | {"background_path": str(tmp_path / "missing.wav")},
            voice | {"background_in_sec": 1},
        ):
            response = await http.post(_url(rid, jid), json=payload)
            assert response.status_code in (400, 422)
        runtime.executor.execute.assert_not_called()
        batch = (await http.get(f"/batches/{rid}")).json()["batch"]
        assert batch["jobs"][0]["output_path"] == str(video)
        assert not batch["jobs"][0].get("post_history")


async def test_inflight_edit_does_not_clobber_new_output(runtime, tmp_path):
    rid, jid, video = await _batch(runtime)
    url = _url(rid, jid)
    started = asyncio.Event()
    release = asyncio.Event()
    render = runtime.executor.execute.side_effect

    async def wait_then_render(req, budget_state):
        started.set()
        await release.wait()
        return await render(req, budget_state)

    runtime.executor.execute.side_effect = wait_then_render
    new = tmp_path / "updated.mp4"
    new.write_bytes(b"new")
    async with _client(runtime) as http:
        pending = asyncio.create_task(http.post(url, json={"operation": "mute"}))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            other = await http.post(url, json={"operation": "extract_audio"})
            assert other.status_code == 409
            initial = await runtime.store.get_run(rid)
            initial["state"]["jobs"][0]["output_path"] = str(new)
            await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=initial["state"])
        finally:
            release.set()
            response = await pending
        assert response.status_code == 409
        assert (await runtime.store.get_run(rid))["state"]["jobs"][0]["output_path"] == str(new)
        assert video.read_bytes() == b"original" and new.read_bytes() == b"new"
        runtime.executor.execute.assert_awaited_once()


async def test_cut_shifts_both_sidecar_tracks_and_restore_keeps_original_timings(runtime):
    rid, jid, video = _tvc()
    url = _url(rid, jid)
    render = runtime.executor.execute.side_effect

    async def render_captions(req, budget_state):
        result = await render(req, budget_state)
        if req.payload["operation"] == "burn_styled_subtitles":
            for lang in ("zh", "en"):
                sub = Path(result.data["output_path"]).with_suffix(f".{lang}.srt")
                sub.write_text("1\n00:00:03,000 --> 00:00:04,000\ntest\n")
                result.data[lang + "_srt_path"] = str(sub)
        else:
            result.data["keep_ranges"] = [[0, 1], [2, 6]]
        return result

    runtime.executor.execute.side_effect = render_captions
    async with _client(runtime) as http:
        source = await _edit(http, url, "add_subtitles", subtitle_text="测试")
        clipped = await _edit(http, url, "cut_ranges", cut_ranges=[[1, 2]])
        for field in ("subtitle_zh_path", "subtitle_en_path"):
            assert "00:00:02,000 --> 00:00:03,000" in Path(clipped["job"][field]).read_text()
            assert "00:00:03,000 --> 00:00:04,000" in Path(source["job"][field]).read_text()
        restored = await _edit(http, url, "restore_original")
        assert restored["output_path"] == str(video)
        assert not restored["job"].get("subtitle_zh_path")
