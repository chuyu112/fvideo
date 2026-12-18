"""Check local effects and positioned, transparent stickers with decoded frames."""

import pytest

from tests import test_task_material_api, test_task_materials, test_task_video_edit
from tests.test_task_audio_edit import ff, stream_hash
from tests.test_task_material_api import _layer, _request
from tests.test_task_materials import _frames
from tests.test_task_video_edit import _batch, _client, _edit, _url
from transports.media_pool import MediaProcessPool

runtime = test_task_video_edit.runtime
media = test_task_materials.media
renderer = test_task_material_api.renderer


def _effect(name, start=0.5, duration=0.25):
    return _layer("", "effect", "cover", start=start, duration=duration, material_effect=name)


async def test_timed_effects_are_bounded_and_preserve_audio_in_preview_and_export(runtime, renderer):
    rid, jid, src = await _batch(runtime)
    ff("-y", "-f", "lavfi", "-i", "color=0x907050:s=96x64:r=24:d=2,drawbox=x=44:y=0:w=8:h=ih:c=white:t=fill",
       "-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.08:d=2:seed=13", "-c:v", "libx264", "-c:a", "aac", src)
    original = src.read_bytes()
    before = await runtime.store.get_run(rid)
    layers = [_effect(name, start=(i+1)/4) for i, name in enumerate(("mono", "warm", "cool", "blur", "vignette"))]
    payload = _request(src, *layers)
    async with _client(runtime) as http:
        preview = await http.post(_url(rid, jid), json=payload | {"preview_only": True})
        assert preview.status_code == 200, preview.text
        assert await runtime.store.get_run(rid) == before
        saved = await _edit(http, _url(rid, jid), **payload, save_final=True)
    assert src.read_bytes() == original
    assert saved["insertions"] == preview.json()["insertions"] == []
    for out in (preview.json()["preview_path"], saved["output_path"]):
        assert stream_hash(out, "a") == stream_hash(src, "a")
        meta = await MediaProcessPool().probe(out)
        assert (meta["video_duration_sec"], meta["video_frames"], meta["width"], meta["height"]) == (2, 48, 96, 64)
        rgb = ff("-i", out, "-pix_fmt", "rgb24", "-f", "rawvideo", "-")

        def pixel(index, x=4, y=4):
            pos = ((index*64 + y)*96 + x)*3
            return list(rgb[pos:pos+3])

        red, _, blue = pixel(0)
        for i in range(48):
            r, g, b = pixel(i)
            if 6 <= i < 12:
                assert max(r, g, b) - min(r, g, b) < 6
            elif 12 <= i < 18:
                assert r > red+6 and b < blue-10
            elif 18 <= i < 24:
                assert r < red-6 and b > blue+10
            elif 24 <= i < 30:
                assert pixel(i, 48, 32)[1] < 225
            elif 30 <= i < 36:
                assert g < 70 and pixel(i, 48, 32)[1] > 235
            else:
                assert pixel(i) == pytest.approx(pixel(0), abs=5)
                assert pixel(i, 48, 32)[1] > 235


async def test_sticker_offset_and_effects_follow_layer_order_without_a_soundtrack(runtime, media, renderer):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "静音.mp4").read_bytes())
    # At half scale the 32x48 sticker moves to (32, 0). Its left half is transparent.
    sticker = _layer(media / "透明.png", start=0.5, duration=0.5, material_scale=0.5,
                     material_x=0.25, material_y=-0.25)
    async with _client(runtime) as http:
        saved = await _edit(http, _url(rid, jid), **_request(
            src, _effect("mono"), sticker, _effect("vignette", start=0.75)
        ))
    out = saved["output_path"]
    meta = await MediaProcessPool().probe(out)
    assert not meta["has_audio"]
    frames = _frames(out, meta, 48)
    assert frames[11][8*64+56] < 80
    assert frames[12][8*64+56] > 240
    assert frames[12][8*64+40] < 80
    assert frames[12][56*64+56] < 80
    assert frames[18][8*64+56] < 180
    assert frames[24][8*64+56] == pytest.approx(128, abs=6)
    runtime.executor.execute.assert_awaited_once()


async def test_invalid_effect_and_sticker_requests_do_not_change_the_task(runtime, media, renderer):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "原片.mp4").read_bytes())
    before = await runtime.store.get_run(rid)
    layer = _effect("mono")
    async with _client(runtime) as http:
        for bad in (
            {"material_effect": "mono,negate"}, {"material_effect": None}, {"material_mode": "insert"},
            {"material_path": str(src)}, {"material_x": 0.25}, {"start_sec": 1.95}, {"material_duration": 0.001},
            _layer(media / "静帧.png", material_x=-0.51, material_effect=None),
            _layer(media / "静帧.png", mode="insert", material_y=0.25, material_effect=None),
            _layer(media / "叠音.wav", "audio", "mix", material_y=0.25, material_effect=None),
        ):
            response = await http.post(_url(rid, jid), json=_request(src, layer | bad))
            assert response.status_code == 422, (bad, response.text)
    assert await runtime.store.get_run(rid) == before
    assert src.read_bytes() == (media / "原片.mp4").read_bytes()
    assert list(src.parent.glob("*.mp4")) == [src]
    runtime.executor.execute.assert_not_awaited()
