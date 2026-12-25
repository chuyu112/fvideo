"""Local-only Editroom export handoff, using tiny synthetic movies and an isolated store."""

import asyncio
import hashlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from kernel.models import RunStatus
from server import studio_api, task_edits
from tests import test_task_video_edit
from tests.test_task_audio_edit import ff
from tests.test_task_video_edit import _batch, _client, _edit, _tvc, _url
from transports.media_pool import MediaProcessPool

runtime = test_task_video_edit.runtime


@pytest.fixture
def project(offline_studio):
    path = studio_api._outputs_dir().parent / "editroom" / ("a" * 64) / "试剪.room"
    path.parent.mkdir(parents=True)
    path.write_text('{"version":1,"project":{}}')
    return path


@pytest.fixture
def export(tmp_path):
    path = tmp_path / "剪辑 完成.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=96x128:r=24:d=1", "-an", "-c:v", "libx264",
       "-movflags", "+faststart", path)
    return path


@pytest.mark.parametrize("kind", ["regular", "history", "tvc"])
async def test_editroom_final_selects_copy_and_reopens_bound_project(runtime, project, export, kind):
    rid, jid, src = _tvc() if kind == "tvc" else await _batch(runtime, imported=kind == "history")
    before = await runtime.store.get_run(rid)
    uploaded = export.read_bytes()
    url = _url(rid, jid)
    args = dict(expected_output_path=str(src), replacement_path=str(export),
                editroom_project_path=str(project), save_final=True)
    async with _client(runtime) as http:
        body = await _edit(http, url, "import_editroom", **args)
        movie = Path(body["output_path"])
        assert movie.parent == studio_api._outputs_dir() / "成片" / movie.stem
        assert movie.name.endswith("_无字幕.mp4")
        assert body["job"]["original_output_path"] == str(src)
        assert movie.read_bytes() == uploaded and not movie.samefile(export)
        stale = await http.post(url, json=dict(operation="import_editroom", **args))
        assert stale.status_code == 409
        assert list(movie.parent.iterdir()) == [movie]

    async with _client(runtime) as http:
        detail = (await http.get(f"/batches/{rid}")).json()["batch"]
        [summary] = (await http.get("/batches")).json()["batches"]
        for batch in (detail, summary):
            [job] = batch["jobs"]
            assert job["editroom_project_path"] == str(project)
            assert job["output_path"] == job["editroom_output_path"] == job["saved_movie_path"] == str(movie)
        restored = await _edit(http, url, "restore_original", expected_output_path=str(movie))
        assert restored["output_path"] == str(src) != restored["job"]["editroom_output_path"]
    assert src.read_bytes() == b"original" and export.read_bytes() == movie.read_bytes() == uploaded
    if kind != "regular":
        assert await runtime.store.get_run(rid) == before
    runtime.executor.execute.assert_not_called()


@pytest.mark.parametrize("history", [False, True])
async def test_editroom_uncouples_stale_captions_preserves_files_and_restores(runtime, export, monkeypatch, history):
    rid, jid, src = await _batch(runtime, imported=history)
    state = (await runtime.store.get_run(rid))["state"]
    caption = src.with_suffix(".srt")
    caption.write_text("1\n00:00:01,000 --> 00:00:02,000\n旧字幕\n")
    state["jobs"][0].update(
        subtitle_zh_path=str(caption), subtitle_en_path=str(caption), subtitle_ass_path="old.ass",
        subtitle_timing_source="asr_aligned", saved_movie_path=str(src), duration=3, video_prompt="测试",
    )
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
    fallback = Mock(side_effect=AssertionError("An archive cannot retime the cut"))
    monkeypatch.setattr(studio_api, "history_subtitle_fallback", fallback)
    url = _url(rid, jid)
    async with _client(runtime) as http:
        body = await _edit(http, url, "import_editroom", expected_output_path=str(src), replacement_path=str(export))
        copied = Path(body["output_path"])
        assert copied.parent == studio_api._outputs_dir() / copied.stem and copied.read_bytes() == export.read_bytes()
        assert copied.name.endswith("_导入版.mp4")
        assert not body["job"].get("saved_movie_path") and not body["job"].get("editroom_project_path")
        assert all(not body["job"].get(field) for field in task_edits._CAPTIONS)
        captions = await http.get(f"/batches/{rid}/jobs/{jid}/subtitles")
        assert captions.status_code == 200
        assert captions.json()["timing"] == "estimated" and "旧字幕" not in captions.json()["files"]["zh.srt"]
        cues = MediaProcessPool._read_srt_segments(captions.json()["files"]["zh.srt"])
        assert cues and 0 < cues[-1][1] <= 1
        assert body["job"]["duration"] == 3 and body["job"]["video_prompt"] == "测试"
        fallback.assert_not_called()
        original = await _edit(http, url, "restore_original", expected_output_path=str(copied))
        assert original["job"]["subtitle_zh_path"] == str(caption)
        assert original["job"]["subtitle_timing_source"] == "asr_aligned"
        assert "旧字幕" in caption.read_text()
    runtime.executor.execute.assert_not_called()


@pytest.mark.parametrize("suffix", ["mov", "m4v"])
async def test_editroom_preserves_container_and_previous_final(runtime, export, project, suffix):
    rid, jid, src = await _batch(runtime)
    second = export.with_suffix("." + suffix)
    ff("-i", export, "-c", "copy", second)
    url = _url(rid, jid)
    async with _client(runtime) as http:
        first = await _edit(http, url, "import_editroom", expected_output_path=str(src), replacement_path=str(export),
                            save_final=True, editroom_project_path=str(project))
        other = await _edit(http, url, "import_editroom", expected_output_path=first["output_path"],
                            replacement_path=str(second))
        final = await _edit(http, url, "import_editroom", expected_output_path=other["output_path"],
                            replacement_path=str(second), save_final=True)
    imported = Path(final["output_path"])
    assert imported.parent == studio_api._outputs_dir() / "成片" / imported.stem
    assert imported.name.endswith(f"_导入版.{suffix}") and imported.read_bytes() == second.read_bytes()
    assert Path(first["output_path"]).read_bytes() == export.read_bytes()
    assert other["job"]["original_output_path"] == str(src)
    assert not other["job"].get("saved_movie_path") and not other["job"].get("editroom_project_path")
    assert Path(other["output_path"]).suffix == second.suffix
    assert Path(other["output_path"]).read_bytes() == second.read_bytes()


async def test_editroom_rejects_unsafe_or_incomplete_inputs_without_changes(runtime, export, project, tmp_path):
    rid, jid, src = await _batch(runtime)
    before = await runtime.store.get_run(rid)
    linked = tmp_path / "link.mp4"
    linked.symlink_to(export)
    partial = tmp_path / "partial.mp4"
    partial.write_bytes(export.read_bytes()[:-500])
    audio = tmp_path / "audio.mp4"
    ff("-f", "lavfi", "-i", "anullsrc=d=0.2", "-c:a", "aac", audio)
    fake = tmp_path / "empty.mov"
    fake.touch()
    other = tmp_path / "other.room"
    other.write_bytes(project.read_bytes())
    alias = project.with_name("alias.room")
    alias.symlink_to(other)
    normal = dict(operation="import_editroom", replacement_path=str(export), save_final=True)
    async with _client(runtime) as http:
        assert (await http.post(_url(rid, jid), json=normal)).status_code == 400
        normal["expected_output_path"] = str(src)
        for bad in [None, "", "foo.mp4", "https://example.test/sample.mp4", str(project), str(tmp_path),
                    str(linked), str(fake), str(audio), str(partial), str(tmp_path / "missing.mp4")]:
            payload = dict(normal, replacement_path=bad)
            response = await http.post(_url(rid, jid), json=payload)
            assert response.status_code in (400, 422), (bad, response.text)
        for bad in [str(other), str(alias), str(export), str(project.parent / "missing.room")]:
            response = await http.post(_url(rid, jid), json=dict(normal, editroom_project_path=bad))
            assert response.status_code == 400, response.text
    assert await runtime.store.get_run(rid) == before
    assert not list((studio_api._outputs_dir() / "成片").iterdir())
    runtime.executor.execute.assert_not_called()


@pytest.mark.parametrize("changed", ["task", "export", "project"])
async def test_editroom_rechecks_export_and_task_after_probing(runtime, export, project, monkeypatch, changed):
    rid, jid, src = await _batch(runtime)
    started, release = asyncio.Event(), asyncio.Event()
    real_probe = MediaProcessPool._run_cmd

    async def wait_before_probe(pool, *args, **kwargs):
        started.set()
        await release.wait()
        return await real_probe(pool, *args, **kwargs)

    monkeypatch.setattr(MediaProcessPool, "_run_cmd", wait_before_probe)
    payload = dict(operation="import_editroom", expected_output_path=str(src), replacement_path=str(export),
                   editroom_project_path=str(project),
                   editroom_project_sha256=hashlib.sha256(project.read_bytes()).hexdigest(),
                   save_final=True)
    state = (await runtime.store.get_run(rid))["state"]
    async with _client(runtime) as http:
        pending = asyncio.create_task(http.post(_url(rid, jid), json=payload))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            assert (await http.post(_url(rid, jid), json=payload)).status_code == 409
            if changed == "task":
                state["jobs"][0]["output_path"] = str(export)
                await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
            elif changed == "project":
                project.write_text('{"version":1,"project":{"clips":[]}}')
            else:
                with export.open("ab") as output:
                    output.write(b"still writing")
        finally:
            release.set()
            response = await pending
        assert response.status_code == 409, response.text
    assert not list((studio_api._outputs_dir() / "成片").iterdir())
    assert (await runtime.store.get_run(rid))["state"] == state
    runtime.executor.execute.assert_not_called()


async def test_editroom_project_owner_and_snapshot_remain_bound(runtime, project, export):
    rid, jid, source = await _batch(runtime)
    other, other_job, second = await _batch(runtime)
    original_hash = hashlib.sha256(project.read_bytes()).hexdigest()
    request = dict(operation="import_editroom", expected_output_path=str(source), replacement_path=str(export),
                   editroom_project_path=str(project), editroom_project_sha256=original_hash, save_final=True)
    async with _client(runtime) as client:
        first = await client.post(_url(rid, jid), json=request)
        assert first.status_code == 200, first.text
        saved = Path(first.json()["output_path"])
        marker = Path(str(project) + ".fvideo-owner")
        assert marker.read_text() == hashlib.sha256(f"{rid}\x00{jid}".encode()).hexdigest()
        wrong = await client.post(_url(other, other_job), json=dict(request, expected_output_path=str(second)))
        assert wrong.status_code == 409
        assert (await runtime.store.get_run(other))["state"]["jobs"][0]["output_path"] == str(second)
        project.write_text('{"version":1,"project":{"clips":[]}}')
        stale = await client.post(_url(rid, jid), json=dict(request, expected_output_path=str(saved)))
        assert stale.status_code == 409
        assert list(saved.parent.iterdir()) == [saved]
        assert saved.read_bytes() == export.read_bytes()
    runtime.executor.execute.assert_not_called()


@pytest.mark.parametrize("has_original", [False, True])
async def test_only_explicit_final_save_can_replace_a_missing_output_with_scored_fallback(
    runtime, project, export, has_original,
):
    rid, jid, src = await _batch(runtime)
    state = (await runtime.store.get_run(rid))["state"]
    missing = str(src.with_name("已移走.mp4"))
    state["jobs"][0].update(output_path=missing, scored_video_path=str(export))
    if has_original:
        state["jobs"][0]["original_output_path"] = str(src)
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
    before = export.read_bytes()
    ticket = project.parent / ".fvideo-test.mp4"
    ff("-i", export, "-f", "lavfi", "-i", "anullsrc=d=1", "-c:v", "copy", "-c:a", "aac", ticket)
    args = dict(expected_output_path=missing, replacement_path=str(ticket), editroom_project_path=str(project))
    async with _client(runtime) as http:
        url = _url(rid, jid)
        for op in ["import_editroom", "mute", "save_movie"]:
            response = await http.post(url, json=dict(operation=op, **args))
            assert response.status_code == 400
        result = await _edit(http, url, "import_editroom", save_final=True, **args)
        copied = Path(result["output_path"])
        assert copied.read_bytes() == ticket.read_bytes() and (await MediaProcessPool().probe(copied))["has_audio"]
        assert result["job"]["editroom_project_path"] == str(project)
        restored = await _edit(http, url, "restore_original", expected_output_path=str(copied))
        assert restored["output_path"] == str(src if has_original else export)
    assert export.read_bytes() == before
    runtime.executor.execute.assert_not_called()


@pytest.mark.parametrize("case", ["history", "never_generated", "no_scored", "empty_scored", "linked_scored"])
async def test_final_save_requires_local_source_or_valid_scored_fallback(runtime, export, case, tmp_path):
    rid, jid, src = await _batch(runtime, imported=case == "history", has_media=case != "never_generated")
    state = (await runtime.store.get_run(rid))["state"]
    src.unlink(missing_ok=True)
    scored = tmp_path / "scored.mp4"
    if case == "empty_scored":
        scored.touch()
    elif case == "linked_scored":
        scored.symlink_to(export)
    elif case != "no_scored":
        scored.write_bytes(export.read_bytes())
    state["jobs"][0]["scored_video_path"] = str(scored)
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
    payload = dict(operation="import_editroom", expected_output_path=state["jobs"][0].get("output_path"),
                   replacement_path=str(export), save_final=True)
    async with _client(runtime) as http:
        response = await http.post(_url(rid, jid), json=payload)
        assert response.status_code in (400, 409), response.text
    assert (await runtime.store.get_run(rid))["state"] == state
    assert not list((studio_api._outputs_dir() / "成片").glob("*"))
    runtime.executor.execute.assert_not_called()


@pytest.mark.parametrize("base,visible,hidden", [
    ("无字幕", "英文字幕", "无字幕"), ("中文字幕", "中英字幕", "中文字幕"),
])
async def test_editroom_reexport_recalculates_visible_languages(runtime, project, export, base, visible, hidden):
    import json

    rid, jid, src = await _batch(runtime)
    state = (await runtime.store.get_run(rid))["state"]
    state["jobs"][0]["burned_subtitle_mode"] = base
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
    async with _client(runtime) as client:
        for hide, expected in [(False, visible), (True, hidden)]:
            project.write_text(json.dumps({"version": 1, "project": {
                "videoTracks": [{"id": "en", "name": "英文字幕", "hidden": hide}],
                "clips": [{"trackID": "en", "kind": "text", "start": 0, "duration": 0.5,
                           "text": {"string": "Jade"}}],
            }}))
            result = await _edit(client, _url(rid, jid), "import_editroom", expected_output_path=str(src),
                                 replacement_path=str(export), editroom_project_path=str(project), save_final=True)
            src = Path(result["output_path"])
            assert src.name.endswith(f"_{expected}.mp4")
            assert bool(result["job"].get("subtitle_en_path")) != hide


@pytest.mark.parametrize("hide_english", [False, True])
async def test_editroom_download_uses_visible_caption_tracks_and_edited_times(runtime, project, export, hide_english):
    import json

    rid, jid, src = await _batch(runtime)
    state = (await runtime.store.get_run(rid))["state"]
    state["jobs"][0].update(index=7, region="台湾", title="台湾清透手镯", copywriting="買翡翠戒指，戒圍幾號最適合？")
    await runtime.store.update_run(rid, status=RunStatus.DONE, current_node=None, state=state)
    tracks = [
        {"id": "zh", "name": "中文字幕"}, {"id": "en", "name": "英文字幕", "hidden": hide_english},
        {"id": "title", "name": "品牌标题"}, {"id": "hidden", "name": "字幕", "hidden": True},
    ]
    clips = [
        {"trackID": t, "kind": "text", "start": start, "duration": 0.5, "text": {"string": line}}
        for t, start, line in [("zh", 0.1, "翡翠手鐲"), ("en", 0.6, "Jade bangle"),
                               ("hidden", 0.2, "隐藏"), ("title", 0.3, "标题")]
    ]
    project.write_text(json.dumps({"version": 1, "project": {"videoTracks": tracks, "clips": clips}}))
    async with _client(runtime) as client:
        result = await _edit(client, _url(rid, jid), "import_editroom", expected_output_path=str(src),
                             replacement_path=str(export), editroom_project_path=str(project), save_final=True)
        answer = (await client.get(f"/batches/{rid}/jobs/{jid}/subtitles")).json()
        assert answer["timing"] == "saved"
        movie = Path(result["output_path"])
        assert movie.parent == studio_api._outputs_dir() / "成片" / movie.stem
        assert movie.name == "007_台湾_清透手镯_成片_" + ("中文字幕.mp4" if hide_english else "中英字幕.mp4")
        post = movie.with_name(f"{movie.stem}_发布文案.txt")
        expected_tracks = {"zh": [(0.1, 0.6, "翡翠手鐲")]}
        if hide_english:
            assert not result["job"].get("subtitle_en_path")
        else:
            expected_tracks["en"] = [(0.6, 1.0, "Jade bangle")]
        sidecars = {movie.with_name(f"{movie.stem}_{lang}.srt") for lang in expected_tracks}
        assert set(movie.parent.iterdir()) == {movie, post, *sidecars}
        content = post.read_text(encoding="utf-8").strip()
        body, tags = content.rsplit("\n", 1)
        assert tags == "#翡翠 #台湾 #翡翠手镯 #翡翠吊坠 #翡翠珠宝"
        assert "鐲" in body or "镯" in body
        assert not any(word in body for word in ["戒指", "隐藏", "标题", "-->", "#"])
        assert result["job"]["copywriting"] == state["jobs"][0]["copywriting"]
        for lang, expected in expected_tracks.items():
            sidecar = Path(result["job"][f"subtitle_{lang}_path"])
            assert sidecar == movie.with_name(f"{movie.stem}_{lang}.srt")
            assert MediaProcessPool._read_srt_segments(sidecar.read_text()) == expected
            assert MediaProcessPool._read_srt_segments(answer["files"][f"{lang}.srt"]) == expected


async def test_installed_editor_roundtrip_with_two_caption_tracks(runtime, tmp_path):
    """Test the signed app against an isolated Studio without activating the user's app."""
    import json
    import os
    import subprocess

    helper = Path(__file__).resolve().parents[1] / "FVideo.app/Contents/Helpers/Editroom.app/Contents/MacOS/Editroom"
    if not helper.is_file():
        pytest.skip("Requires a local FVideo build with the Editroom helper")
    rid, jid, src = await _batch(runtime)
    src.unlink()  # replace the fixture's dummy bytes with a real movie
    ff("-f", "lavfi", "-i", "color=black:s=360x640:r=24:d=2",
       "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2", "-c:a", "aac", "-c:v", "libx264", src)
    original = src.read_bytes()
    managed = studio_api._outputs_dir().parent / "editroom" / ("b" * 64)
    managed.mkdir(parents=True)
    source = managed / "素材.mp4"
    source.write_bytes(original)
    room, movie = managed / "测试.room", managed / ".fvideo-test.mp4"
    zh, en, cuts = managed / "字幕.srt", managed / "英文字幕.srt", managed / "分割点.json"
    zh.write_text("1\n00:00:00,300 --> 00:00:01,300\n翡翠手鐲\n")
    en.write_text("1\n00:00:00,540 --> 00:00:01,610\nJade bangle\n")
    cuts.write_text('{"video":[0.5,1.5],"audio":[1.0]}')
    env = dict(os.environ, HOME=str(tmp_path), CFFIXED_USER_HOME=str(tmp_path))
    subprocess.run([helper, "--fvideo-project", source, room, "--srt", zh, "--srt-en", en, "--splits", cuts],
                   env=env, check=True, timeout=90)
    before = room.read_bytes()
    clips = json.loads(before)["project"]["clips"]
    assert [clip["kind"] for clip in clips].count("video") == 3
    assert [clip["kind"] for clip in clips].count("audio") == 2
    subprocess.run([helper, "--fvideo-render", room, movie], env=env, check=True, timeout=90)
    async with _client(runtime) as client:
        result = await _edit(client, _url(rid, jid), "import_editroom", expected_output_path=str(src),
                             replacement_path=str(movie), editroom_project_path=str(room),
                             editroom_project_sha256=hashlib.sha256(before).hexdigest(), save_final=True)
        latest = (await client.get(f"/batches/{rid}")).json()["batch"]["jobs"][0]
        assert latest["editroom_project_path"] == str(room)
        assert latest["output_path"] == latest["saved_movie_path"] == result["output_path"]
        assert Path(latest["output_path"]).name.endswith("_中英字幕.mp4")
        assert Path(latest["output_path"]).read_bytes() == movie.read_bytes()
        assert Path(latest["subtitle_zh_path"]).read_text().strip() == zh.read_text().strip()
        assert Path(latest["subtitle_en_path"]).read_text().strip() == en.read_text().strip()
        await _edit(client, _url(rid, jid), "restore_original", expected_output_path=latest["output_path"])
    assert original == src.read_bytes() and before == room.read_bytes()
    runtime.executor.execute.assert_not_called()
