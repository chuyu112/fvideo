"""Independent, concurrent TVC takes through the same API the desktop uses."""
import asyncio
import json
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from server import runway_api, studio_api
from tests import test_runway_tasks
from tests.test_runway_api import URL, approval
from tests.test_runway_writer import DESIGN, WRITER

store = test_runway_tasks.store  # Isolated Studio, SQLite, fake video provider and renderer
STYLES = {1: "复古", 2: "新潮", 3: "新生代"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(runway_api, "write_directions", AsyncMock(side_effect=AssertionError("unexpected writer")))
    monkeypatch.setattr(runway_api, "recover_libtv", AsyncMock(side_effect=AssertionError("unexpected recovery")))


@asynccontextmanager
async def studio(store):
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store, executor=object())
    app.include_router(studio_api.build_studio_router())
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/studio/",
    ) as http:
        yield http


def url(slot):
    return URL if slot == 1 else f"{URL}/slots/{slot}"


async def preview(http, slot):
    response = await http.get(url(slot))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["slot"] == slot
    return data


async def choose(http, slot):
    data = await preview(http, slot)
    request = {"style_revision": data["style_revision"], "styles": [STYLES[slot]]}
    response = await http.post(url(slot) + "/styles", json=request)
    assert response.status_code == 200, response.text
    return response.json()


async def submit(http, snapshot, **changes):
    payload = approval(snapshot) | {"prompt_revision": snapshot["prompt_revision"]} | changes
    return await http.post(url(snapshot["slot"]) + "/generate", json=payload)


async def settled(http, slot):
    async with asyncio.timeout(5):
        while (data := await preview(http, slot))["status"] == "running":
            await asyncio.sleep(0.01)
        return data


async def rows(http):
    response = await http.get("/batches")
    assert response.status_code == 200, response.text
    batches = response.json()["batches"]
    result = {row["jobs"][0]["index"]: row for row in batches}
    assert len(batches) == len(result), "Two independent slots share a task number"
    return result


async def test_three_styles_reach_provider_before_any_finishes_and_reopen_separately(store):
    entered = {i: asyncio.Event() for i in STYLES}
    release = {i: asyncio.Event() for i in STYLES}
    takes = {}

    async def generate(*args, prompt, work_dir, **params):
        slot = next(i for i, take in takes.items() if take["prompt"] == prompt)
        assert params["duration"] == takes[slot]["duration"]
        assert params["ratio"] == takes[slot]["ratio"]
        record = {"status": "submitted", "progress": slot * 10, "task_id": f"cloud-{slot}"}
        (work_dir / "libtv.json").write_text(json.dumps(record))
        entered[slot].set()
        await release[slot].wait()
        return work_dir / "clip.mp4"

    runway_api.generate.side_effect = generate
    async with studio(store) as http:
        takes[1] = await choose(http, 1)
        assert (await submit(http, takes[1])).json()["status"] == "running"
        await asyncio.wait_for(entered[1].wait(), timeout=3)
        assert (await http.post(URL + "/order", json={"order": [1]})).status_code == 409
        for i in (2, 3):
            fresh = await preview(http, i)
            assert fresh["status"] == "idle" and not fresh["final_path"]
            assert fresh["styles"] == takes[1]["styles"] and fresh["order"] == takes[1]["order"]
            response = await http.post(url(i) + "/order", json={"order": [i, 8], "shuffle": False})
            assert response.status_code == 200
            response = await http.post(url(i) + "/settings", json={
                "model": fresh["model"], "ratio": "16:9" if i == 2 else "9:16", "duration": 12 + i,
            })
            assert response.status_code == 200
            takes[i] = await choose(http, i)
        for i, style in STYLES.items():
            assert takes[i]["styles"] == [style] and style in takes[i]["prompt"]
            assert all(other not in takes[i]["prompt"] for other in STYLES.values() if other != style)
        submitted = await asyncio.gather(submit(http, takes[2]), submit(http, takes[3]))
        assert all(r.status_code == 200 and r.json()["status"] == "running" for r in submitted)
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in entered.values())), timeout=3)
        running = await rows(http)
        assert set(running) == {1, 2, 3} and len({r["id"] for r in running.values()}) == 3
        for i, row in running.items():
            [job] = row["jobs"]
            assert job["progress"] == i * 10 and job["task_id"] == f"cloud-{i}"
            assert row["runway_styles"] == [STYLES[i]] and job["video_prompt"] == takes[i]["prompt"]
        release[3].set()
        assert (await settled(http, 3))["status"] == "ready"
        assert (await preview(http, 1))["status"] == (await preview(http, 2))["status"] == "running"
        for i in (2, 1):
            release[i].set()
            assert (await settled(http, i))["status"] == "ready"

    async with studio(store) as reopened:
        restored = await rows(reopened)
        assert set(restored) == set(running)
        for i, row in restored.items():
            take = await preview(reopened, i)
            assert row["id"] == running[i]["id"] and row["status"] == "done"
            assert take["styles"] == [STYLES[i]] and take["order"] == takes[i]["order"]
            assert take["source_prompt"] == take["prompt"] == takes[i]["prompt"]
            assert row["jobs"][0]["output_path"] == take["final_path"]
            path = Path(take["final_path"])
            stem = path.parent.name
            assert stem.startswith(f"{i:03d}_TVC_东方霓裳_") and path.name == stem + "_原片_无字幕.mp4"
            assert path.is_file() and path.with_name(stem + "_发布文案.txt").is_file()
        assert runway_api.generate.await_count == runway_api.finish.call_count == 3


async def test_duplicate_running_request_is_blocked_then_reuses_cache_by_slot(store):
    release = asyncio.Event()

    async def generate(*args, work_dir, **kwargs):
        await release.wait()
        return work_dir / "clip.mp4"

    runway_api.generate.side_effect = generate
    async with studio(store) as http:
        first = await choose(http, 1)
        second = await preview(http, 2)
        assert first["prompt"] == second["prompt"]
        assert (await submit(http, first)).status_code == 200
        assert (await submit(http, second)).status_code == 409
        release.set()
        original = await settled(http, 1)
        assert (await submit(http, second)).status_code == 200
        reused = await settled(http, 2)
        assert original["status"] == reused["status"] == "ready"
        second = Path(reused["final_path"])
        assert second.parent.name.startswith("002_TVC_东方霓裳_")
        assert second.name == second.parent.name + "_原片_无字幕.mp4"
        assert second.with_name(second.parent.name + "_发布文案.txt").is_file()
        assert original["final_path"] != reused["final_path"]
        assert Path(reused["final_path"]).read_bytes() == Path(original["final_path"]).read_bytes()
    async with studio(store) as http:
        records = await rows(http)
        assert set(records) == {1, 2} and records[2]["jobs"][0]["cached"]
        for i, take in enumerate((original, reused), 1):
            assert records[i]["jobs"][0]["output_path"] == take["final_path"]
    runway_api.generate.assert_awaited_once()


async def test_multiple_takes_reserve_missing_siblings_while_verifying_cache(store):
    entered, release = threading.Event(), threading.Event()

    def verify(*args):
        entered.set()
        assert release.wait(timeout=5)

    async with studio(store) as http:
        first = await choose(http, 1)
        second = await preview(http, 2)
        assert (await submit(http, first)).status_code == 200
        assert (await settled(http, 1))["completed_count"] == 1
        runway_api.verify_soundtrack.side_effect = verify
        pending = asyncio.create_task(submit(http, first, count=2))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert (await submit(http, second, count=2)).status_code == 409
        finally:
            release.set()
            response = await pending
        assert response.status_code == 200
        assert (await settled(http, 1))["completed_count"] == 2
        assert (await submit(http, second, count=2)).json()["completed_count"] == 2
        assert (await submit(http, second, count=10, extend_from=2)).status_code == 200
        assert (await settled(http, 2))["completed_count"] == 10
        assert (await preview(http, 1))["take_count"] == 2
    async with studio(store) as reopened:
        cards = (await reopened.get("/batches")).json()["batches"]
        paths = {Path(card["jobs"][0]["output_path"]) for card in cards}
        assert len(cards) == len(paths) == 12 and all(path.is_file() for path in paths)
        assert (await preview(reopened, 2))["completed_count"] == 10
    assert runway_api.generate.await_count == 10


async def test_failed_slot_and_stale_or_unapproved_requests_cannot_affect_another_take(store):
    async def fail_one(*args, prompt, work_dir, **kwargs):
        if "新潮" in prompt:
            raise RuntimeError("模拟失败")
        return work_dir / "clip.mp4"

    runway_api.generate.side_effect = fail_one
    async with studio(store) as http:
        first = await choose(http, 1)
        stale = await preview(http, 2)
        second = await choose(http, 2)
        assert (await submit(http, stale)).status_code == 409
        assert (await submit(http, second, confirmed=False)).status_code == 403
        runway_api.generate.assert_not_called()
        assert (await submit(http, first)).status_code == 200
        for _ in range(2):
            assert (await submit(http, second)).status_code == 200
            assert (await settled(http, 2))["error"] == "模拟失败"
        assert (await submit(http, second)).status_code == 409
        assert (await settled(http, 1))["status"] == "ready"
        assert (await preview(http, 2))["status"] == "failed"
        assert runway_api.generate.await_count == 3
        runway_api.finish.assert_called_once()


async def test_shutdown_cancels_waiter_and_restart_recovers_only_the_interrupted_slot(store):
    waiting, cancelled = asyncio.Event(), asyncio.Event()

    async def generate(*args, model, work_dir, prompt, **kwargs):
        if "新潮" not in prompt:
            return work_dir / "clip.mp4"
        record = {"status": "submitted", "progress": 23, "task_id": "pending-2",
                  "inputs": {"model_id": model, "reference_sha256": runway_api.IDENTITY_SHA256}}
        (work_dir / "libtv.json").write_text(json.dumps(record))
        waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    runway_api.generate.side_effect = generate
    async with studio(store) as http:
        first, second = await choose(http, 1), await choose(http, 2)
        assert (await submit(http, first)).status_code == 200
        assert (await submit(http, second)).status_code == 200
        await asyncio.wait_for(waiting.wait(), timeout=3)
        done = await settled(http, 1)
        assert done["status"] == "ready"
        before = await rows(http)
        assert before[2]["jobs"][0]["task_id"] == "pending-2"
    assert cancelled.is_set()

    async def recover(work, prompt, key):
        assert prompt == second["prompt"] and work.name == key
        return work / "original-submission.mp4"

    runway_api.recover_libtv.side_effect = recover
    async with studio(store) as reopened:
        assert (await preview(reopened, 1))["final_path"] == done["final_path"]
        resumed = await settled(reopened, 2)
        assert resumed["status"] == "ready" and resumed["source_prompt"] == second["prompt"]
        after = await rows(reopened)
        assert after[2]["jobs"][0]["task_id"] == "pending-2"
        assert {(r["id"], r["created_at"]) for r in before.values()} == {
            (r["id"], r["created_at"]) for r in after.values()
        }
    runway_api.recover_libtv.assert_awaited_once()
    assert runway_api.generate.await_count == 2


async def test_inherited_palette_can_be_changed_without_editing_siblings(store):
    async with studio(store) as http:
        await preview(http, 1)
        first = (await http.post(URL + "/order", json={"order": [4, 8], "pin_green": True})).json()
        sibling = await preview(http, 8)
        assert sibling["order"] == [4, 8] and sibling["pin_green"]
        changed = await http.post(url(8) + "/color", json={
            "jade": "晴雾玉", "color": "浅青色", "prompt_revision": sibling["prompt_revision"],
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["order"][-1] == 8 and "晴雾玉" in changed.json()["prompt"]
        assert (await preview(http, 1))["shots"] == first["shots"]
        assert (await preview(http, 3))["order"] == [4, 8]
        for invalid in (0, 9):
            assert (await http.get(url(invalid))).status_code in (404, 422)
    runway_api.generate.assert_not_called()


async def test_pending_writer_does_not_lock_another_take_or_leak_into_its_preview(store):
    writing, release = asyncio.Event(), asyncio.Event()

    async def delayed_draft(executor, writer, state, palette):
        writing.set()
        await release.wait()
        return {str(i): DESIGN for i in state["order"]}

    runway_api.write_directions.side_effect = delayed_draft
    async with studio(store) as http:
        first = await choose(http, 1)
        payload = {key: first[key] for key in ("order", "style_revision", "prompt_revision")}
        pending = asyncio.create_task(http.post(URL + "/write", json={**payload, "writer": WRITER}))
        try:
            await asyncio.wait_for(writing.wait(), timeout=3)
            assert (await submit(http, first)).status_code == 409
            second = await choose(http, 2)
            assert (await submit(http, second)).status_code == 200
            assert (await settled(http, 2))["status"] == "ready"
        finally:
            release.set()
            written = await pending
        assert written.status_code == 200 and DESIGN["outfit"] in written.json()["prompt"]
        assert (await submit(http, first)).status_code == 409
        assert (await preview(http, 2))["source_prompt"] == second["prompt"]
        fresh = await preview(http, 3)
        assert not fresh["writer"] and fresh["styles"] == first["styles"]
        assert fresh["prompt"] == first["prompt"]
    runway_api.generate.assert_awaited_once()


async def test_two_failed_attempts_across_slots_share_one_limit_after_restart(store):
    runway_api.generate.side_effect = RuntimeError("模拟平台错误")
    async with studio(store) as http:
        first = await choose(http, 1)
        second = await preview(http, 2)
        assert first["prompt"] == second["prompt"]
        for take in (first, second):
            assert (await submit(http, take)).status_code == 200
            assert (await settled(http, take["slot"]))["status"] == "failed"
    async with studio(store) as reopened:
        same_prompt = await preview(reopened, 3)
        assert same_prompt["prompt"] == first["prompt"]
        assert (await submit(reopened, same_prompt)).status_code == 409
        assert runway_api.generate.await_count == 2
        runway_api.generate.side_effect = None
        changed = await choose(reopened, 3)
        assert (await submit(reopened, changed)).status_code == 200
        assert (await settled(reopened, 3))["status"] == "ready"
        assert runway_api.generate.await_count == 3


@pytest.mark.parametrize("failed_index", [1, 2])
async def test_retry_after_template_upgrade_only_submits_failed_take(store, monkeypatch, failed_index):
    results = [Path("first.mp4"), Path("second.mp4")]
    results[failed_index - 1] = RuntimeError("模拟单条失败")
    runway_api.generate.side_effect = [*results, Path("retried.mp4")]
    async with studio(store) as http:
        first = await choose(http, 1)
        assert (await submit(http, first, count=2)).status_code == 200
        assert (await settled(http, 1))["completed_count"] == 1
        before = await rows(http)
        done = next(row for row in before.values() if row["status"] == "done")
        failed = next(row for row in before.values() if row["status"] == "failed")
        original = Path(done["jobs"][0]["output_path"])
        original.write_bytes(b"must survive")
    monkeypatch.setattr(runway_api, "runway_prompt", lambda *a, **kw: "新版模板")
    async with studio(store) as http:
        retry = await preview(http, 1)
        assert retry["status"] == "failed" and retry["prompt"] == first["prompt"]
        assert (await submit(http, retry, count=1)).status_code == 409
        assert (await submit(http, retry, count=3)).status_code == 409
        assert (await submit(http, retry, count=2)).status_code == 200
        assert (await settled(http, 1))["completed_count"] == 2
        after = await rows(http)
        assert {n: row["id"] for n, row in before.items()} == {n: row["id"] for n, row in after.items()}
        assert after[done["jobs"][0]["index"]] == done
        assert original.read_bytes() == b"must survive"
    assert runway_api.generate.await_count == 3
    assert runway_api.generate.await_args.kwargs["cache_key"] in failed["id"]
    assert runway_api.generate.await_args.kwargs["prompt"] == first["prompt"]


@pytest.mark.parametrize("damage", ["prompt drift", "missing record", "missing prompt"])
async def test_retry_blocks_incomplete_or_different_paid_identity(store, damage):
    runway_api.generate.side_effect = [Path("ok.mp4"), RuntimeError("模拟失败")]
    async with studio(store) as http:
        first = await choose(http, 1)
        assert (await submit(http, first, count=2)).status_code == 200
        assert (await settled(http, 1))["completed_count"] == 1
    jobs = Path(first["output_dir"]) / "jobs"
    if damage == "missing record":
        next(jobs.glob("*/task_*.json")).unlink()
    else:
        for prompt in jobs.glob("*/prompt.txt"):
            if damage == "prompt drift":
                prompt.write_text("不再匹配已确认的原始任务")
            else:
                prompt.unlink()
    async with studio(store) as http:
        assert (await submit(http, first, count=2)).status_code == 409
    assert runway_api.generate.await_count == 2


@pytest.mark.parametrize("missing_index, empty", [(1, False), (2, False), (2, True)])
async def test_lost_take_is_rechecked_without_regeneration(store, missing_index, empty):
    async with studio(store) as http:
        first = await choose(http, 1)
        assert (await submit(http, first, count=2)).status_code == 200
        assert (await settled(http, 1))["completed_count"] == 2
        cards = await rows(http)
        missing = next(row for row in cards.values() if row["jobs"][0]["variant"] == missing_index)
        original = Path(missing["jobs"][0]["output_path"])
        moved = original.rename(original.with_suffix(".moved"))
        if empty:
            original.touch()
        assert (await submit(http, first, count=3, extend_from=2)).status_code == 409
    async with studio(store) as http:
        status = await preview(http, 1)
        assert status["status"] == "failed" and not status["final_path"]
        assert status["take_count"] == 2 and status["completed_count"] == 1
        assert status["missing_files"] == [str(original)]
        assert (await rows(http))[missing["jobs"][0]["index"]]["status"] == "failed"
        assert (await submit(http, status, count=2)).status_code == 409
        assert (await submit(http, status, count=3, extend_from=2)).status_code == 409
        moved.replace(original)
        restored = await preview(http, 1)
        assert restored["status"] == "ready" and restored["completed_count"] == 2
        assert not restored["missing_files"] and (await rows(http)) == cards
        assert (await submit(http, restored, count=3, extend_from=2)).status_code == 200
        assert (await settled(http, 1))["completed_count"] == 3
    assert runway_api.generate.await_count == 3


async def test_group_and_take_numbers_distinguish_simultaneous_slots_and_reopen_legacy_path(store):
    async with studio(store) as http:
        first, second = await choose(http, 1), await choose(http, 2)
        assert (await submit(http, first, count=2)).status_code == 200
        assert (await submit(http, second)).status_code == 200
        await settled(http, 1)
        await settled(http, 2)
        records = await rows(http)
        assert set(records) == {1, 102, 2}
        assert "第 1 组 · 第 2 条" in records[102]["jobs"][0]["title"]
        assert "第 2 组 · 第 1 条" in records[2]["jobs"][0]["title"]
        video = Path(records[102]["jobs"][0]["output_path"])
        assert video.name.startswith("102_TVC_")
        legacy_dir = video.parent.with_name("002_" + video.parent.name[4:])
        video.parent.rename(legacy_dir)
        legacy = (legacy_dir / video.name).rename(legacy_dir / ("002_" + video.name[4:]))
    async with studio(store) as http:
        assert (await preview(http, 1))["completed_count"] == 2
        assert (await rows(http))[102]["jobs"][0]["output_path"] == str(legacy)
        assert (await submit(http, first, count=2)).json()["status"] == "ready"
        assert legacy.is_file() and not video.exists()
        moved = legacy.rename(legacy.with_suffix(".moved"))
        assert (await preview(http, 1))["missing_files"] == [str(legacy)]
        moved.replace(legacy)
        assert (await preview(http, 1))["completed_count"] == 2
    assert runway_api.generate.await_count == 3


async def test_group_tracks_editor_playback_file_even_when_original_survives(store, tmp_path):
    async with studio(store) as http:
        first = await choose(http, 1)
        assert (await submit(http, first)).status_code == 200
        original = Path((await settled(http, 1))["final_path"])
        row = (await rows(http))[1]
    edited = tmp_path / "edited.mp4"
    tasks = runway_api.RunwayTasks(Path(first["output_dir"]))
    tasks.save_edit(row["id"], {"output_path": str(edited), "original_output_path": str(original)})
    async with studio(store) as http:
        status = await preview(http, 1)
        assert status["missing_files"] == [str(edited)] and status["completed_count"] == 0
        assert (await rows(http))[1]["status"] == "failed"
        assert (await submit(http, first)).status_code == 409
        edited.write_bytes(b"edited")
        assert (await preview(http, 1))["final_path"] == str(edited)
        assert (await rows(http))[1]["jobs"][0]["output_path"] == str(edited)
        assert original.read_bytes() == b"done"
    runway_api.generate.assert_awaited_once()
