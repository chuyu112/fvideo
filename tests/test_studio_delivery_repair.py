"""Repair and review use the exact approved local take. No generation or translation."""
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from kernel.models import CapabilityType
from server import studio_api
from tests import test_task_video_edit
from tests.test_task_video_edit import _batch, _client
from transports.media_pool import MediaPoolProvider, MediaProcessPool
from workflows import studio_delivery, video_review
from workflows.delivery_names import DELIVERY_SUFFIXES, companion_path

runtime = test_task_video_edit.runtime


async def _failed_delivery(runtime):
    rid, jid, source = await _batch(runtime)
    async with runtime.store.edit_run_state(rid) as (rec, _):
        state = rec["state"]
        state["outputs_dir"] = str(source.parent / "out")
        job = state["jobs"][0]
        job.update(index=3, duration=4, title="试镯", region="台湾", output_paths=[str(source)],
                   english_copywriting="A jade bangle.", social_copy="你喜欢这只吗", copywriting="试试这只手镯。")
        await studio_delivery.export_deliverables(
            runtime, job, job["output_paths"], None, delivery_root=Path(state["outputs_dir"]),
        )
        assert job["delivery_status"] == "incomplete"
        assert job["subtitle_tracks"][0]["delivery_error"]
    return rid, f"/batches/{rid}/jobs/{jid}/", source


@pytest.fixture
def burns(monkeypatch):
    calls = []

    async def burn(self, src, dest, **captions):
        assert "手" in captions["zh_srt"] and "jade" in captions["en_srt"]
        calls.append(src)
        dest.write_bytes(b"movie")

    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)
    return calls


async def _repair(http, prefix, src):
    res = await http.post(prefix + "repair-delivery", json={"expected_output_path": str(src)})
    assert res.status_code == 200, res.text
    item = res.json()["batch"]["jobs"][0]
    assert item["status"] == "done"
    assert res.json()["complete"] == (item["delivery_status"] == "complete")
    return item


async def test_local_retry_only_fills_missing_files_and_preserves_edits(runtime, burns, monkeypatch):
    rid, url, cache = await _failed_delivery(runtime)
    async with _client(runtime) as http:
        post = studio_delivery.write_post

        def disk_full(*args):
            raise OSError("disk full")

        monkeypatch.setattr(studio_delivery, "write_post", disk_full)
        partial = await _repair(http, url, cache)
        assert partial["delivery_status"] == "incomplete"
        assert partial["subtitle_tracks"][0]["social_copy_error"]
        src = Path(partial["output_path"])
        assert src.read_bytes() == cache.read_bytes() == b"original"
        zh = Path(partial["subtitle_zh_path"])
        zh.write_text("1\n00:00:00,000 --> 00:00:02,000\n手工调整的手镯字幕\n", encoding="utf-8")
        monkeypatch.setattr(studio_delivery, "write_post", post)
        result = await _repair(http, url, src)
        assert result["delivery_status"] == "complete"
        assert "手工调整" in zh.read_text()
        assert set(src.parent.iterdir()) == {companion_path(src, k) for k in DELIVERY_SUFFIXES}
        assert (await _repair(http, url, src))["output_path"] == str(src)
        stale = await http.post(url + "repair-delivery", json={"expected_output_path": str(cache)})
        assert stale.status_code == 409
        assert burns == [src]
        assert (await runtime.store.get_run(rid))["state"]["jobs"][0]["delivery_status"] == "complete"
        runtime.executor.execute.assert_not_awaited()


async def test_repair_requires_english_and_never_makes_a_translation_call(runtime, burns):
    rid, url, cache = await _failed_delivery(runtime)
    async with runtime.store.edit_run_state(rid) as (record, _):
        record["state"]["jobs"][0]["english_copywriting"] = ""
    async with _client(runtime) as http:
        result = await _repair(http, url, cache)
        assert "缺少英文" in result["subtitle_tracks"][0]["subtitle_error"]
        assert result["delivery_status"] == "incomplete" and not burns
        assert not result["saved_movie_path"]
        runtime.executor.execute.assert_not_awaited()


async def test_review_chooses_the_right_version_and_rejects_detached_one(runtime, burns, monkeypatch):
    rid, url, cache = await _failed_delivery(runtime)
    monkeypatch.setattr(studio_api, "load_studio_settings", lambda: {})

    async def review(*args, video_path, **kwargs):
        return {"status": "done", "verdict": "pass", "video_path": video_path}

    audit = AsyncMock(side_effect=review)
    monkeypatch.setattr(video_review, "review_generated_video", audit)
    async with _client(runtime) as http:
        job = await _repair(http, url, cache)
        movie, raw = job["saved_movie_path"], job["output_path"]
        for payload, expected in (({}, movie), ({"video_path": raw}, raw), ({"video_path": movie}, movie)):
            response = await http.post(url + "review-video", json=payload)
            assert response.status_code == 200, response.text
            assert response.json()["review"]["video_path"] == expected
        async with runtime.store.edit_run_state(rid) as (rec, _):
            rec["state"]["jobs"][0]["subtitle_tracks"][0]["video_path"] = str(cache)
        assert (await http.post(url + "review-video", json={"video_path": movie})).status_code == 409
        assert audit.await_count == 3


async def test_manual_srt_export_replaces_only_the_two_sidecars_and_backs_up_old_text(runtime, burns, monkeypatch):
    _, url, cache = await _failed_delivery(runtime)
    async with _client(runtime) as http:
        job = await _repair(http, url, cache)
        src = Path(job["output_path"])
        original = {p.name: p.read_bytes() for p in src.parent.glob("*.srt")}

        async def probe(*args, **kwargs):
            return {"duration_sec": 4, "has_audio": False}

        monkeypatch.setattr(MediaProcessPool, "probe", probe)

        async def export(req, budget_state):
            assert req.capability == CapabilityType.MEDIA_PROCESS
            assert req.payload["operation"] == "export_bilingual_srt"
            return await MediaPoolProvider().invoke(req)

        runtime.executor.execute.side_effect = export
        result = await http.post(url + "post-edit", json={
            "operation": "export_subtitles_srt", "bilingual": True, "subtitle_text": "新的字幕",
            "english_subtitle_text": "Updated subtitle", "expected_output_path": str(src),
        })
        assert result.status_code == 200, result.text
        new = result.json()["job"]
        assert new["subtitle_zh_path"] == job["subtitle_zh_path"]
        assert new["subtitle_en_path"] == job["subtitle_en_path"]
        assert "新的字幕" in Path(new["subtitle_zh_path"]).read_text()
        assert "Updated" in Path(new["subtitle_en_path"]).read_text()
        assert set(src.parent.iterdir()) == {companion_path(src, k) for k in DELIVERY_SUFFIXES}
        backup = studio_api._outputs_dir().parent / "字幕备份"
        assert {p.name: p.read_bytes() for p in backup.rglob("*.srt")} == original


async def test_partial_manual_export_never_overwrites_either_srt(runtime, burns):
    _, url, cache = await _failed_delivery(runtime)
    async with _client(runtime) as http:
        job = await _repair(http, url, cache)
        src = Path(job["output_path"])
        original = {p.name: p.read_bytes() for p in src.parent.iterdir()}

        async def only_chinese(req, budget_state):
            from kernel.models import CapabilityResult

            Path(req.payload["zh_srt_path"]).write_text("1\n00:00:00,000 --> 00:00:02,000\n新的字幕\n")
            return CapabilityResult(provider="local.ffmpeg_pool", data={"zh_srt_path": req.payload["zh_srt_path"]})

        runtime.executor.execute.side_effect = only_chinese
        result = await http.post(url + "post-edit", json={
            "operation": "export_subtitles_srt", "bilingual": True, "subtitle_text": "新的字幕",
            "english_subtitle_text": "Updated subtitle", "expected_output_path": str(src),
        })
        assert result.status_code == 502
        assert {p.name: p.read_bytes() for p in src.parent.iterdir()} == original


async def test_broken_second_take_keeps_first_folder_and_refuses_an_unknown_movie(runtime, burns):
    rid, url, cache = await _failed_delivery(runtime)
    async with _client(runtime) as http:
        first = await _repair(http, url, cache)
        src = Path(first["output_path"])
        first_files = {p: p.stat().st_mtime_ns for p in src.parent.iterdir()}
        other = cache.with_name("other.mp4")
        other.write_bytes(b"alternative")
        async with runtime.store.edit_run_state(rid) as (rec, _):
            job = rec["state"]["jobs"][0]
            job["output_paths"].append(str(other))
            job["subtitle_tracks"].append({"video_path": str(other), "delivery_error": "分文件夹保存失败"})
        both = await _repair(http, url, src)
        alt = Path(both["output_paths"][1])
        assert both["delivery_status"] == "complete" and alt.parent != src.parent
        assert alt.read_bytes() == b"alternative"
        assert {p: p.stat().st_mtime_ns for p in src.parent.iterdir()} == first_files
        assert burns == [src, alt]
        movie = companion_path(alt, "saved_movie_path")
        movie.write_bytes(b"manual")
        async with runtime.store.edit_run_state(rid) as (rec, _):
            track = rec["state"]["jobs"][0]["subtitle_tracks"][1]
            track.pop("saved_movie_path")
            track["movie_error"] = "未压制"
        result = await _repair(http, url, src)
        assert result["delivery_status"] == "incomplete"
        assert "未覆盖" in result["subtitle_tracks"][1]["movie_error"]
        assert movie.read_bytes() == b"manual" and burns == [src, alt]
        runtime.executor.execute.assert_not_awaited()
