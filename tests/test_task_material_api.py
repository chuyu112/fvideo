"""Run timeline composition via the task editor API, using only a local FFmpeg provider."""

import asyncio
from pathlib import Path

import pytest

from kernel.models import CapabilityType, RunStatus
from tests import test_task_materials, test_task_video_edit
from tests.test_task_audio_edit import _correlation, _samples, ff
from tests.test_task_video_edit import _batch, _client, _edit, _tvc, _url
from transports.media_pool import MediaPoolProvider, MediaProcessPool

runtime = test_task_video_edit.runtime
media = test_task_materials.media


def _layer(path, kind="image", mode="cover", start=0.5, duration=0.5, **extra):
    return dict(material_path=str(path), material_kind=kind, material_mode=mode,
                start_sec=start, material_duration=duration, **extra)


def _request(src, *layers, **options):
    return dict(operation="compose_materials", expected_output_path=str(src), materials=list(layers), **options)


@pytest.fixture
def renderer(runtime, tmp_path):
    pool = MediaPoolProvider()

    async def render(req, budget_state):
        assert req.capability == CapabilityType.MEDIA_PROCESS
        assert req.payload["operation"] in ("add_material", "mute_video")
        assert Path(req.payload["output_path"]).resolve().is_relative_to(tmp_path.resolve())
        return await pool.invoke(req)

    runtime.executor.execute.side_effect = render
    return render


async def test_preview_renders_video_with_selected_sound_without_saving_task(runtime, renderer, media):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "原片.mp4").read_bytes())
    initial = await runtime.store.get_run(rid)
    clip = media / "素材.mp4"
    layer = _layer(clip, "video", material_in_sec=0.25, material_sound=True)
    payload = _request(src, layer, mute_original=True)
    async with _client(runtime) as http:
        preview = await http.post(_url(rid, jid), json=payload | {"preview_only": True})
        assert preview.status_code == 200, preview.text
        path = Path(preview.json()["preview_path"])
        assert path != src and path.is_file()
        assert await runtime.store.get_run(rid) == initial
        streams = _samples(path)
        assert _correlation(streams, _samples(clip), 0.55, 0.95, offset=-0.25) > 0.75
        assert max(map(abs, streams[:20000])) < 10
        assert max(map(abs, streams[54000:])) < 10
        saved = await _edit(http, _url(rid, jid), **payload)
        out = Path(saved["output_path"])
        assert out not in (src, path) and saved["job"]["original_output_path"] == str(src)
        assert len(saved["job"]["post_history"]) == 1
        assert ff("-i", out, "-pix_fmt", "gray", "-f", "rawvideo", "-") == ff(
            "-i", path, "-pix_fmt", "gray", "-f", "rawvideo", "-")
        assert _samples(out) == streams
    assert src.read_bytes() == (media / "原片.mp4").read_bytes()


async def test_insertions_on_original_timeline_shift_both_languages_and_restore(runtime, renderer, media):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "原片.mp4").read_bytes())
    record = await runtime.store.get_run(rid)
    original = {}
    for lang in ("zh", "en"):
        path = src.with_suffix(f".{lang}.srt")
        path.write_text(f"1\n00:00:00,250 --> 00:00:00,750\n{lang}1\n\n"
                        f"2\n00:00:01,000 --> 00:00:01,500\n{lang}2\n\n"
                        f"3\n00:00:01,500 --> 00:00:01,750\n{lang}3\n")
        record["state"]["jobs"][0][f"subtitle_{lang}_path"] = str(path)
        original[path] = path.read_bytes()
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=record["state"])
    layers = [_layer(media / "静帧.png", mode="insert", start=at, duration=length)
              for at, length in ((0.5, 0.25), (1.5, 0.5))]
    async with _client(runtime) as http:
        saved = await _edit(http, _url(rid, jid), **_request(src, *layers))
        assert sorted(saved["insertions"]) == [[0.5, 0.25], [1.5, 0.5]]
        pixels = ff("-i", saved["output_path"], "-pix_fmt", "gray", "-f", "rawvideo", "-")
        expected = [64]*12 + [255]*6 + [64]*6 + [128]*18 + [255]*12 + [128]*12
        assert list(pixels[::64*96]) == pytest.approx(expected, abs=6)
        for lang in ("zh", "en"):
            shifted = Path(saved["job"][f"subtitle_{lang}_path"])
            assert shifted not in original
            assert MediaProcessPool._read_srt_segments(shifted.read_text()) == [
                (0.25, 0.50, lang+"1"), (0.75, 1.0, lang+"1"),
                (1.25, 1.75, lang+"2"), (2.25, 2.50, lang+"3"),
            ]
    async with _client(runtime) as reopened:
        restored = await _edit(reopened, _url(rid, jid), "restore_original")
        assert restored["output_path"] == str(src)
        for lang in ("zh", "en"):
            path = Path(restored["job"][f"subtitle_{lang}_path"])
            assert path.read_bytes() == original[path]


async def test_failed_second_layer_does_not_publish_or_modify_original(runtime, renderer, media):
    rid, jid, src = _tvc()
    src.write_bytes((media / "原片.mp4").read_bytes())
    layer = _layer(media / "静帧.png")

    async def fail_second(req, budget_state):
        if req.node_name.endswith(".1"):
            Path(req.payload["output_path"]).write_bytes(b"partial")
            raise RuntimeError("素材渲染失败")
        return await renderer(req, budget_state)

    runtime.executor.execute.side_effect = fail_second
    async with _client(runtime) as http:
        previous = (await http.get(f"/batches/{rid}")).json()
        response = await http.post(_url(rid, jid), json=_request(src, layer, layer))
        assert response.status_code == 502
        assert runtime.executor.execute.await_count == 2
        assert (await http.get(f"/batches/{rid}")).json() == previous
        for call in runtime.executor.execute.await_args_list:
            assert not Path(call.args[0].payload["output_path"]).exists()
        assert src.read_bytes() == (media / "原片.mp4").read_bytes()


async def test_concurrent_composition_and_stale_edit_cannot_clobber_newer_video(runtime, renderer, media, tmp_path):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "原片.mp4").read_bytes())
    payload = _request(src, _layer(media / "静帧.png"))
    entered, resume = asyncio.Event(), asyncio.Event()

    async def paused(req, budget_state):
        entered.set()
        await resume.wait()
        return await renderer(req, budget_state)

    runtime.executor.execute.side_effect = paused
    new = tmp_path / "另一版本.mp4"
    new.write_bytes((media / "素材.mp4").read_bytes())
    async with _client(runtime) as http:
        url = _url(rid, jid)
        pending = asyncio.create_task(http.post(url, json=payload))
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            duplicate = await asyncio.wait_for(http.post(url, json=payload | {"preview_only": True}), timeout=3)
            assert duplicate.status_code == 409
            current = (await runtime.store.get_run(rid))["state"]
            current["jobs"][0]["output_path"] = str(new)
            await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=current)
        finally:
            resume.set()
            response = await pending
        assert response.status_code == 409
        assert (await http.post(url, json=payload)).status_code == 409
        runtime.executor.execute.assert_awaited_once()
        assert (await runtime.store.get_run(rid))["state"]["jobs"][0]["output_path"] == str(new)
    assert src.read_bytes() == (media / "原片.mp4").read_bytes()
    assert new.read_bytes() == (media / "素材.mp4").read_bytes()
