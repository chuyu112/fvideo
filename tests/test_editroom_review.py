"""Review routing and stale-result protection, with no reviewer or media provider."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from server import studio_api
from tests import test_task_video_edit
from tests.test_task_video_edit import _batch, _client
from workflows import video_review

runtime = test_task_video_edit.runtime


@pytest.fixture
def review(monkeypatch):
    async def simulated(*args, video_path, **kwargs):
        return {"status": "done", "verdict": "pass", "video_path": video_path}

    stub = AsyncMock(side_effect=simulated)
    monkeypatch.setattr(studio_api, "load_studio_settings", lambda: {})
    monkeypatch.setattr(video_review, "review_generated_video", stub)
    return stub


async def _prepare(runtime, tmp_path, *, edited):
    rid, jid, original = await _batch(runtime)
    scored, cut = tmp_path / "score.mp4", tmp_path / "cut.mp4"
    scored.write_bytes(b"old score")
    cut.write_bytes(b"editroom")
    async with runtime.store.edit_run_state(rid) as (record, _):
        job = record["state"]["jobs"][0]
        job["scored_video_path"] = str(scored)
        if edited:
            job.update(output_path=str(cut), original_output_path=str(original), editroom_output_path=str(cut))
    return rid, f"/batches/{rid}/jobs/{jid}/review-video", original, scored, cut


async def test_editroom_review_rejects_old_score_and_unrelated_inputs_before_dispatch(runtime, review, tmp_path):
    _, url, original, score, cut = await _prepare(runtime, tmp_path, edited=True)
    async with _client(runtime) as http:
        stale = ({"video_path": str(score)}, {"video_path": str(original)}, {"expected_output_path": str(score)})
        for payload in stale:
            assert (await http.post(url, json=payload)).status_code == 409
        review.assert_not_called()
        response = await http.post(url, json={})
        assert response.status_code == 200, response.text
        review.assert_awaited_once()
        assert review.await_args.kwargs["video_path"] == str(cut)
        assert response.json()["batch"]["jobs"][0]["video_review"]["video_path"] == str(cut)
        cut.unlink()
        assert (await http.post(url, json={})).status_code == 422
        review.assert_awaited_once()
    runtime.executor.execute.assert_not_called()


async def test_ordinary_review_still_prefers_available_score(runtime, review, tmp_path):
    _, url, original, score, _ = await _prepare(runtime, tmp_path, edited=False)
    async with _client(runtime) as http:
        assert (await http.post(url, json={})).status_code == 200
        assert review.await_args.kwargs["video_path"] == str(score)
        score.unlink()
        assert (await http.post(url, json={})).status_code == 200
        assert review.await_args.kwargs["video_path"] == str(original)


@pytest.mark.parametrize("changed", ["output", "overwrite", "new_review", "subtitles", "unrelated"])
async def test_review_result_cannot_overwrite_new_cut_or_sibling(runtime, review, tmp_path, changed):
    rid, url, original, score, cut = await _prepare(runtime, tmp_path, edited=False)
    started, release = asyncio.Event(), asyncio.Event()
    simulated = review.side_effect

    async def delayed(*args, **kwargs):
        started.set()
        await release.wait()
        return await simulated(*args, **kwargs)

    review.side_effect = delayed
    async with _client(runtime) as http:
        pending = asyncio.create_task(http.post(url, json={
            "video_path": str(score), "expected_output_path": str(original),
        }))
        try:
            await asyncio.wait_for(started.wait(), 5)
            async with runtime.store.edit_run_state(rid) as (record, _):
                jobs = record["state"]["jobs"]
                if changed == "output":
                    jobs[0].update(output_path=str(cut), original_output_path=str(original),
                                   editroom_output_path=str(cut))
                elif changed == "overwrite":
                    score.write_bytes(b"replaced with different content")
                elif changed == "new_review":
                    jobs[0]["video_review"] = {"status": "done", "video_path": str(score), "verdict": "warn"}
                elif changed == "subtitles":
                    jobs[0]["subtitle_zh_path"] = "new.srt"
                else:
                    jobs.append({"id": "other", "title": "changed"})
            latest = await runtime.store.get_run(rid)
        finally:
            release.set()
            response = await pending
        saved = await runtime.store.get_run(rid)
        if changed == "unrelated":
            assert response.status_code == 200
            assert saved["state"]["jobs"][0]["video_review"]["video_path"] == str(score)
            assert saved["state"]["jobs"][1] == latest["state"]["jobs"][1]
        else:
            assert response.status_code == 409
            assert saved == latest
    runtime.executor.execute.assert_not_called()


async def test_automatic_review_cannot_commit_against_new_output(runtime, tmp_path):
    rid, _, original, _, cut = await _prepare(runtime, tmp_path, edited=False)
    async with runtime.store.edit_run_state(rid) as (record, _):
        job = record["state"]["jobs"][0]
        job["video_review"] = {"status": "running", "video_path": str(original)}
        snapshot = dict(job)
        source = video_review.review_source(job, str(original))
    assert source and Path(source.path) == original
    async with runtime.store.edit_run_state(rid) as (record, _):
        record["state"]["jobs"][0].update(output_path=str(cut), editroom_output_path=str(cut), video_review=None)
    before = await runtime.store.get_run(rid)
    with pytest.raises(video_review.ReviewSuperseded):
        async with video_review.current_review_job(runtime.store, rid, snapshot, source):
            pytest.fail("stale auto-review acquired the job")
    assert await runtime.store.get_run(rid) == before
