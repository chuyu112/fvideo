"""One-click export, playback selection and recovery with isolated local videos."""

from pathlib import Path

import pytest

from kernel.models import CapabilityType, RunStatus
from server import studio_api
from tests import test_task_caption_styles, test_task_material_api, test_task_materials, test_task_video_edit
from tests.test_task_audio_edit import _correlation, _samples, rms, stream_hash
from tests.test_task_video_edit import _batch, _client, _edit, _tvc, _url
from transports.media_pool import MediaPoolProvider, MediaProcessPool

runtime = test_task_video_edit.runtime
media = test_task_materials.media
renderer = test_task_material_api.renderer
black_movie = test_task_caption_styles.black_movie


@pytest.mark.parametrize("source", ["regular", "history", "tvc"])
async def test_save_then_edit_and_save_selects_latest_movie_without_losing_original(runtime, media, renderer, source):
    rid, jid, original = _tvc() if source == "tvc" else await _batch(runtime, imported=source == "history")
    original.write_bytes((media / "原片.mp4").read_bytes())
    initial = await runtime.store.get_run(rid)
    folder = studio_api._outputs_dir() / "成片"
    url = _url(rid, jid)
    async with _client(runtime) as http:
        first = await _edit(http, url, "save_movie", expected_output_path=str(original))
        first_file = Path(first["output_path"])
        assert first_file.parent == folder / first_file.stem and first_file.suffix == ".mp4"
        assert first["job"]["saved_movie_path"] == str(first_file)
        assert first["job"]["original_output_path"] == str(original)
        first_bytes = first_file.read_bytes()
        assert any(_samples(first_file))

        muted = await _edit(http, url, "compose_materials", expected_output_path=str(first_file), mute_original=True)
        latest = await _edit(http, url, "save_movie", expected_output_path=muted["output_path"])
        last_file = Path(latest["output_path"])
        assert last_file.parent == folder / last_file.stem and last_file.suffix == ".mp4"
        assert last_file != first_file
        assert last_file.parent != first_file.parent
        assert latest["job"]["saved_movie_path"] == str(last_file)
        assert latest["job"]["original_output_path"] == str(original)
        assert stream_hash(last_file, "v") == stream_hash(original, "v")
        samples = _samples(last_file)
        assert samples and not any(samples)

        stale = await http.post(url, json={"operation": "save_movie", "expected_output_path": str(first_file)})
        assert stale.status_code == 409
        assert set(folder.iterdir()) == {first_file.parent, last_file.parent}
        assert set(folder.rglob("*.mp4")) == {first_file, last_file}

    async with _client(runtime) as reopened:
        [batch] = (await reopened.get("/batches")).json()["batches"]
        detail = (await reopened.get(f"/batches/{rid}")).json()["batch"]
        for entry in (batch, detail):
            assert entry["jobs"][0]["output_path"] == str(last_file)
            assert entry["jobs"][0]["saved_movie_path"] == str(last_file)
            assert entry["jobs"][0]["original_output_path"] == str(original)
        restored = await _edit(reopened, url, "restore_original", expected_output_path=str(last_file))
        assert restored["output_path"] == str(original)

    assert original.read_bytes() == (media / "原片.mp4").read_bytes()
    assert first_file.read_bytes() == first_bytes
    assert _samples(last_file) == samples
    if source == "history":
        assert await runtime.store.get_run(rid) == initial


async def test_save_movie_groups_each_version_with_its_own_post_without_subtitles(runtime, media):
    rid, jid, source = await _batch(runtime)
    source.write_bytes((media / "原片.mp4").read_bytes())
    state = (await runtime.store.get_run(rid))["state"]
    spoken = "你試過一整盤翡翠手鐲嗎？我戴了三隻，最後留了那隻淡綠的。"
    state["jobs"][0].update(region="台湾", copywriting=spoken)
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)

    current = source
    posts = []
    async with _client(runtime) as http:
        for _ in range(2):
            result = await _edit(http, _url(rid, jid), "save_movie", expected_output_path=str(current))
            current = Path(result["output_path"])
            assert current.parent == studio_api._outputs_dir() / "成片" / current.stem
            assert current.name.endswith("_无字幕.mp4")
            post = current.with_name(f"{current.stem}_发布文案.txt")
            assert set(current.parent.iterdir()) == {current, post}
            body, tags = post.read_text(encoding="utf-8").strip().rsplit("\n", 1)
            assert tags == "#翡翠 #台湾 #翡翠手镯 #翡翠吊坠 #翡翠珠宝"
            assert body.strip() and body.strip() != spoken and "#" not in body
            assert result["job"]["copywriting"] == spoken
            if not posts:
                post.write_text("第一版手動修改過的文案", encoding="utf-8")
            posts.append(post)
    assert posts[0].parent != posts[1].parent
    assert posts[0].read_text(encoding="utf-8") == "第一版手動修改過的文案"
    runtime.executor.execute.assert_not_called()


async def test_second_edit_retains_both_sidecars_outside_original_run_directory(runtime, media, renderer):
    rid, jid, src = await _batch(runtime)
    state = (await runtime.store.get_run(rid))["state"]
    folder = src.parent / rid
    folder.mkdir()
    src = folder / src.name
    src.write_bytes((media / "原片.mp4").read_bytes())
    state["outputs_dir"] = str(folder)
    state["jobs"][0].update(output_path=str(src), copywriting="翡翠手镯")
    for lang in ("zh", "en"):
        sidecar = src.with_name(f"{src.stem}_{lang}.srt")
        sidecar.write_text(f"1\n00:00:00,250 --> 00:00:00,750\n{lang}1\n", encoding="utf-8")
        state["jobs"][0][f"subtitle_{lang}_path"] = str(sidecar)
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
    async with _client(runtime) as http:
        current = src
        for op, options in [("save_movie", {}), ("compose_materials", {"mute_original": True, "save_final": True}),
                            ("compose_materials", {"mute_original": True}), ("save_movie", {})]:
            result = await _edit(http, _url(rid, jid), op, expected_output_path=str(current), **options)
            current = Path(result["output_path"])
            assert current.stem == current.parent.name and current.name.endswith("_无字幕.mp4")
            for lang in ("zh", "en"):
                caption = Path(result["job"][f"subtitle_{lang}_path"])
                assert caption.parent == current.parent and f"{lang}1" in caption.read_text()


async def test_one_click_mute_saves_the_pending_edit_and_restore_recovers_audio(runtime, media, renderer):
    rid, jid, src = _tvc()
    src.write_bytes((media / "原片.mp4").read_bytes())
    original_audio = _samples(src)
    assert any(original_audio)
    async with _client(runtime) as http:
        saved = await _edit(http, _url(rid, jid), "compose_materials", expected_output_path=str(src),
                            mute_original=True, materials=[], save_final=True)
        movie = Path(saved["output_path"])
        assert movie.parent == studio_api._outputs_dir() / "成片" / movie.stem
        assert saved["job"]["saved_movie_path"] == str(movie)
        assert saved["job"]["original_output_path"] == str(src)
        samples = _samples(movie)
        assert samples and not any(samples)
        restored = await _edit(http, _url(rid, jid), "restore_original", expected_output_path=str(movie))
        assert restored["output_path"] == str(src)
        assert _samples(Path(restored["output_path"])) == original_audio
        assert _samples(movie) == samples


@pytest.mark.parametrize("invalid", ["audio_only", "truncated"])
async def test_save_rejects_unplayable_movie_and_keeps_task_intact(runtime, media, invalid):
    rid, jid, src = await _batch(runtime)
    content = (media / "叠音.wav").read_bytes() if invalid == "audio_only" else (media / "原片.mp4").read_bytes()[:24]
    src.write_bytes(content)
    before = await runtime.store.get_run(rid)
    async with _client(runtime) as http:
        response = await http.post(_url(rid, jid), json={"operation": "save_movie", "expected_output_path": str(src)})
        assert response.status_code == 422, response.text
    assert await runtime.store.get_run(rid) == before
    assert not list((studio_api._outputs_dir() / "成片").glob("*"))


@pytest.mark.parametrize(("kind", "mode"), [
    ("image", "insert_picture"),
    ("image", "insert"),
    ("video", "insert"),
])
async def test_insert_save_keeps_captions_on_the_audio_timeline(runtime, renderer, media, kind, mode):
    rid, jid, src = await _batch(runtime)
    src.write_bytes((media / "原片.mp4").read_bytes())
    state = (await runtime.store.get_run(rid))["state"]
    for lang in ("zh", "en"):
        sidecar = src.with_suffix(f".{lang}.srt")
        sidecar.write_text(f"1\n00:00:00,250 --> 00:00:00,750\n{lang}1\n\n"
                           f"2\n00:00:01,000 --> 00:00:01,750\n{lang}2\n", encoding="utf-8")
        state["jobs"][0][f"subtitle_{lang}_path"] = str(sidecar)
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)

    clip = media / ("素材.mp4" if kind == "video" else "静帧.png")
    layer = test_task_material_api._layer(clip, kind, mode, start=0.5, duration=0.5, material_sound=kind == "video")
    async with _client(runtime) as http:
        first = await _edit(http, _url(rid, jid), "save_movie", expected_output_path=str(src))
        edited = await _edit(http, _url(rid, jid), "compose_materials", expected_output_path=first["output_path"],
                             materials=[layer], save_final=True)

    assert edited["picture_insertions"] == [[0.5, 0.5]]
    assert edited["audio_insertions"] == ([] if mode == "insert_picture" else [[0.5, 0.5]])
    movie = Path(edited["output_path"])
    assert movie.parent == studio_api._outputs_dir() / "成片" / movie.stem
    assert movie.name.endswith("_无字幕.mp4")  # SRT sidecars alone do not put text on the picture.
    assert str(movie) == edited["job"]["saved_movie_path"] != first["output_path"]
    frames = test_task_materials._frames(movie, await MediaProcessPool().probe(movie), 60)
    assert [f[0] for f in frames] == pytest.approx([64]*12 + [255]*12 + [64]*6 + [128]*30, abs=6)
    samples, original = _samples(movie), _samples(src)
    assert _correlation(samples, original, 0.05, 0.45) > 0.75
    if mode == "insert_picture":
        assert _correlation(samples, original, 0.55, 0.95) > 0.75
        assert _correlation(samples, original, 1.05, 1.95) > 0.75
        assert rms(movie, 2.05, 0.4) < 5
    else:
        assert _correlation(samples, original, 1.05, 2.45, offset=-0.5) > 0.75
        if kind == "video":
            assert _correlation(samples, _samples(clip), 0.55, 0.95, offset=-0.5) > 0.75
        else:
            assert rms(movie, 0.55, 0.4) < 5

    for lang in ("zh", "en"):
        key = f"subtitle_{lang}_path"
        before = [(0.25, 0.75, lang+"1"), (1, 1.75, lang+"2")]
        moved = [(0.25, 0.5, lang+"1"), (1, 1.25, lang+"1"), (1.5, 2.25, lang+"2")]
        previous = Path(first["job"][key])
        saved = Path(edited["job"][key])
        assert saved.parent == movie.parent and saved != previous
        assert MediaProcessPool._read_srt_segments(previous.read_text(encoding="utf-8")) == before
        actual = MediaProcessPool._read_srt_segments(saved.read_text(encoding="utf-8"))
        assert actual == (before if mode == "insert_picture" else moved)


async def test_save_final_burns_bilingual_styled_captions_and_preserves_original(runtime, black_movie, tmp_path):
    rid, jid, src = _tvc()
    src.write_bytes(black_movie.read_bytes())

    async def render(req, budget_state):
        assert req.capability == CapabilityType.MEDIA_PROCESS
        assert req.payload["operation"] == "burn_styled_subtitles"
        assert Path(req.payload["output_path"]).resolve().is_relative_to(tmp_path.resolve())
        return await MediaPoolProvider().invoke(req)

    runtime.executor.execute.side_effect = render
    async with _client(runtime) as http:
        saved = await _edit(
            http, _url(rid, jid), "add_subtitles", expected_output_path=str(src), save_final=True,
            subtitle_text="翡翠 SALE", bilingual=True, english_subtitle_text="JADE",
            font_family="苹方", font_size=24, en_font_size=20, zh_y_pos=288, en_y_pos=-288,
            subtitle_color="#FF0000", outline_color="#00FF00", outline_width=4,
            background_color="#0000FF", background_opacity=0.5, upscale_1080p=False, target_fps=24,
        )
    out = Path(saved["output_path"])
    assert out.parent == studio_api._outputs_dir() / "成片" / out.stem
    assert out.name.endswith("_中英字幕.mp4")
    assert saved["job"]["saved_movie_path"] == str(out)
    assert saved["job"]["original_output_path"] == str(src)
    assert src.read_bytes() == black_movie.read_bytes()
    assert stream_hash(out, "a") == stream_hash(src, "a")
    for lang, text, y in (("zh", "翡翠", 224), ("en", "JADE", 416)):
        caption = Path(saved["job"][f"subtitle_{lang}_path"])
        assert caption.parent == out.parent and text in caption.read_text(encoding="utf-8")
        pixels = test_task_caption_styles._pixels(out, y)
        assert sum(r > 155 and g < 95 and b < 95 for r, g, b in pixels) > 25
        assert sum(g > 155 and r < 95 and b < 95 for r, g, b in pixels) > 100
        assert sum(105 < b < 150 and r < 40 and g < 40 for r, g, b in pixels) > 250
