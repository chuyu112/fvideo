"""Local FFmpeg checks for inserting a recording into the main soundtrack."""

from pathlib import Path

import pytest

from kernel.models import RunStatus
from tests import test_task_material_api, test_task_materials, test_task_video_edit
from tests.test_task_audio_edit import _correlation, _samples, ff, rms
from tests.test_task_material_api import _layer, _request
from tests.test_task_materials import _add, _frames
from tests.test_task_video_edit import _batch, _client, _edit, _url
from transports.media_pool import MediaProcessPool

runtime = test_task_video_edit.runtime
media = test_task_materials.media
renderer = test_task_material_api.renderer


async def test_recording_insert_moves_audio_and_captions_but_holds_picture_only_at_end(runtime, renderer):
    rid, jid, src = await _batch(runtime)
    # A visible change at 7 seconds occurs during the inserted recording.
    ff("-y", "-f", "lavfi", "-i", "color=0x404040:s=64x96:r=24:d=26,"
       "drawbox=x=0:y=0:w=iw:h=ih:c=0x808080:t=fill:enable='gte(t,7)',"
       "drawbox=x=0:y=0:w=iw:h=ih:c=white:t=fill:enable='gte(t,25.5)'",
       "-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.08:d=26:seed=37", "-c:v", "libx264", "-c:a", "aac", src)
    wav = src.with_name("补录.wav")
    ff("-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.08:d=4:seed=15", wav)
    rec = await runtime.store.get_run(rid)
    for lang in ("zh", "en"):
        sidecar = src.with_suffix(f".{lang}.srt")
        sidecar.write_text(f"1\n00:00:04,000 --> 00:00:06,000\n{lang}1\n\n"
                           f"2\n00:00:25,000 --> 00:00:26,000\n{lang}2\n")
        rec["state"]["jobs"][0][f"subtitle_{lang}_path"] = str(sidecar)
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=rec["state"])
    before = src.read_bytes()
    layer = _layer(wav, "audio", "insert", start=5, duration=3, material_in_sec=0.75, material_gain_db=-6)
    payload = _request(src, layer)
    async with _client(runtime) as http:
        url = _url(rid, jid)
        preview = await http.post(url, json=payload | {"preview_only": True})
        assert preview.status_code == 200, preview.text
        saved = await _edit(http, url, **payload, save_final=True)
        assert preview.json()["insertions"] == saved["insertions"] == [[5, 3]]
    assert src.read_bytes() == before
    original, inserted = _samples(src), _samples(wav)
    for file in (preview.json()["preview_path"], saved["output_path"]):
        frames = _frames(file, await MediaProcessPool().probe(file), 29 * 24)
        assert [frame[0] for frame in frames] == pytest.approx([64]*168 + [128]*444 + [255]*84, abs=6)
        actual = _samples(file)
        assert _correlation(actual, original, 0.1, 4.9) > 0.75
        assert _correlation(actual, inserted, 5.1, 7.9, offset=-4.25) > 0.75
        assert abs(_correlation(actual, original, 5.1, 7.9)) < 0.03
        assert _correlation(actual, original, 8.1, 28.9, offset=-3) > 0.75
        assert rms(file, 5.1, 2.8) / rms(wav, 0.85, 2.8) == pytest.approx(10**(-6/20), rel=0.18)
    for lang in ("zh", "en"):
        text = Path(saved["job"][f"subtitle_{lang}_path"]).read_text()
        assert MediaProcessPool._read_srt_segments(text) == [
            (4, 5, lang+"1"), (8, 9, lang+"1"), (28, 29, lang+"2"),
        ]


@pytest.mark.parametrize("at", [0, 2])
async def test_recording_at_either_edge_has_no_gap_or_picture_shift(media, tmp_path, at):
    src, wav, out = media / "原片.mp4", media / "叠音.wav", tmp_path / "插音.mp4"
    probe = await _add(src, out, wav, "audio", "insert", start=at)
    assert [f[0] for f in _frames(out, probe, 60)] == pytest.approx([64]*18 + [128]*42, abs=6)
    audio = _samples(out)
    delay = 0.5 if at == 0 else 0
    assert _correlation(audio, _samples(src), delay+0.05, delay+1.95, -delay) > 0.75
    assert _correlation(audio, _samples(wav), at+0.05, at+0.45, -at) > 0.75


@pytest.mark.parametrize(("source", "mute"), [("静音.mp4", False), ("原片.mp4", True)])
async def test_insert_into_missing_or_muted_sound_preserves_only_the_recording(runtime, media, renderer, source, mute):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / source).read_bytes())
    wav = media / "叠音.wav"
    async with _client(runtime) as http:
        saved = await _edit(http, _url(rid, jid), **_request(src, _layer(wav, "audio", "insert"), mute_original=mute))
    out = saved["output_path"]
    assert _correlation(_samples(out), _samples(wav), 0.55, 0.95, -0.5) > 0.75
    assert rms(out, 0.05, 0.40) < 5
    assert rms(out, 1.05, 1.40) < 5


@pytest.mark.parametrize(("name", "kind", "level"), [("素材.mp4", "video", 192), ("静帧.png", "image", 255)])
async def test_picture_only_insert_keeps_sound_continuous_then_silent(runtime, media, renderer, name, kind, level):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "原片.mp4").read_bytes())
    layer = _layer(media / name, kind, "insert_picture", material_in_sec=0.5 if kind == "video" else 0,
                   material_sound=True)
    async with _client(runtime) as http:
        saved = await _edit(http, _url(rid, jid), **_request(src, layer))
    assert saved["insertions"] == [[0.5, 0.5]]
    out = saved["output_path"]
    frames = _frames(out, await MediaProcessPool().probe(out), 60)
    assert [f[0] for f in frames] == pytest.approx([64]*12 + [level]*12 + [64]*6 + [128]*30, abs=6)
    audio, original = _samples(out), _samples(src)
    assert _correlation(audio, original, 0.05, 1.95) > 0.75
    assert _correlation(audio, original, 0.55, 0.95) > 0.75
    if kind == "video":
        assert abs(_correlation(audio, _samples(media / name), 0.55, 0.95)) < 0.03
    assert rms(out, 2.05, 0.4) < 5


async def test_picture_insert_forbids_audio_assets(runtime, media, renderer):
    rid, jid, src = await _batch(runtime)
    layer = _layer(media / "叠音.wav", "audio", "insert_picture")
    async with _client(runtime) as http:
        response = await http.post(_url(rid, jid), json=_request(src, layer))
    assert response.status_code == 422
    runtime.executor.execute.assert_not_awaited()
