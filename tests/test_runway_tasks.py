"""Offline TVC and regular video tasks share the desktop's paginated list."""

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from kernel.store import StateStore
from server import runway_api, studio_api
from server.runway_tasks import SLOT_COUNT, RunwayTasks, _index
from tests.test_runway_api import URL, approval, wait_for_result


def client(store):
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store, executor=object())
    app.include_router(studio_api.build_studio_router())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/studio/")


@pytest.fixture
async def store(offline_studio, tmp_path, monkeypatch):
    db = StateStore(tmp_path / "studio.db")
    await db.init()
    monkeypatch.setattr(studio_api, "sync_studio_history_if_changed", AsyncMock())
    monkeypatch.setattr(runway_api, "_find", lambda paths, digest: str(paths[0]))
    monkeypatch.setattr(runway_api, "verify_soundtrack", Mock())
    monkeypatch.setattr(runway_api, "generate", AsyncMock(return_value=tmp_path / "clip.mp4"))
    monkeypatch.setattr(runway_api, "finish", Mock(side_effect=lambda src, dest, **kw: dest.write_bytes(b"done")))
    return db


async def test_running_done_cached_and_reopened(store):
    release = asyncio.Event()

    async def wait(*args, **kwargs):
        await release.wait()
        return runway_api.generate.return_value

    runway_api.generate.side_effect = wait
    async with client(store) as http:
        preview = (await http.get(URL)).json()
        payload = approval(preview)
        assert (await http.get("/batches")).json()["batches"] == []
        assert (await http.post(URL + "/generate", json=payload)).json()["status"] == "running"
        try:
            [row] = (await http.get("/batches")).json()["batches"]
            rid = row["id"]
            assert rid.startswith("tvc_") and row["run_status"] == "RUNNING"
            assert row["jobs"][0]["status"] == "running" and row["jobs"][0]["id"] == rid
            assert (await http.delete(f"/batches/{rid}")).status_code == 409
        finally:
            release.set()
        done = await wait_for_result(http)
        batch = (await http.get(f"/batches/{rid}")).json()["batch"]
        assert batch["status"] == "done" and batch["jobs"][0]["output_path"] == done["final_path"]
        video = Path(done["final_path"])
        stem = video.parent.name
        assert stem.startswith("001_TVC_东方霓裳_") and video.name == stem + "_原片_无字幕.mp4"
        post = video.with_name(stem + "_发布文案.txt")
        assert set(video.parent.iterdir()) == {video, post}
        text = post.read_text()
        assert text.strip().endswith("#翡翠 #翡翠手镯 #翡翠吊坠 #翡翠珠宝")
        assert "LOOK" not in text and not list(video.parent.glob("*.srt"))
        post.write_text("人工调整的发布文案")
        assert (await http.post(URL + "/generate", json=payload)).json()["status"] == "ready"
        assert post.read_text() == "人工调整的发布文案"
        assert (await http.post(URL + "/order", json={"order": [1]})).json()["prompt"] != preview["prompt"]

    async with client(store) as reopened:
        [restored] = (await reopened.get("/batches")).json()["batches"]
        assert restored["id"] == rid and restored["created_at"] == row["created_at"]
        assert restored["jobs"][0]["video_prompt"] == preview["prompt"]
        assert restored["jobs"][0]["cached"] and restored["status"] == "done"
    runway_api.generate.assert_awaited_once()
    runway_api.finish.assert_called_once()


def test_every_group_and_take_has_a_distinct_delivery_number():
    numbers = {_index(slot, take) for slot in range(1, SLOT_COUNT + 1) for take in range(1, 11)}
    assert len(numbers) == 10 * SLOT_COUNT and all(1 <= n <= 999 for n in numbers)


@pytest.mark.parametrize("slot", [1, 3, 8])
def test_previous_numbered_exports_remain_usable_without_renaming(tmp_path, slot):
    key = "b" * 64
    tasks = RunwayTasks(tmp_path)
    data = dict(slot=slot, prompt="旧任务提示词", model="seedance_2_5_flash", duration=15,
                ratio="9:16", resolution="480p", native_audio=True, model_titles=True)
    run_id = tasks.start(key, data, titles=False, cached=False)
    stem = f"{slot:03d}_东方霓裳_{key[:12]}_直出版_无字幕"
    original = tmp_path / stem / f"{stem}.mp4"
    original.parent.mkdir()
    original.write_bytes(b"original")
    old_post = original.with_name(f"{stem}_发布文案.txt")
    old_post.write_text("已编辑")
    restored = RunwayTasks(tmp_path)
    assert restored.batch(run_id)["jobs"][0]["output_path"] == str(original)
    assert restored.cached_export(key, False, True, slot)[0] == original
    assert runway_api._source_prompt(tmp_path, str(original)) == (key, data["prompt"])
    new = restored.destination(key, False, True, new=True, slot=2)
    assert new.parent.name == f"002_TVC_东方霓裳_{key[:12]}_直出版"
    assert new.name == new.parent.name + "_原片_无字幕.mp4"
    assert original.read_bytes() == b"original" and old_post.read_text() == "已编辑"


async def test_failure_survives_other_takes(store):
    async with client(store) as http:
        preview = (await http.get(URL)).json()
        runway_api.generate.side_effect = RuntimeError("模拟平台错误")
        await http.post(URL + "/generate", json=approval(preview))
        assert (await wait_for_result(http))["status"] == "failed"
        runway_api.generate.side_effect = None
        changed = (await http.post(URL + "/order", json={"order": [3]})).json()
        await http.post(URL + "/generate", json=approval(changed))
        assert (await wait_for_result(http))["status"] == "ready"

    async with client(store) as reopened:
        done, failed = (await reopened.get("/batches")).json()["batches"]
        assert done["status"] == "done" and failed["run_status"] == "ESCALATED"
        assert failed["jobs"][0]["error"] == "模拟平台错误"
        assert failed["jobs"][0]["video_prompt"] == preview["prompt"]
        assert done["jobs"][0]["video_prompt"] == changed["prompt"]
    assert runway_api.generate.await_count == 2


async def test_legacy_export_paginated_with_regular_tasks_and_removable(store, monkeypatch):
    # Control the ordering across SQLite and filesystems with coarse mtime precision.
    async def regular(day):
        monkeypatch.setattr("kernel.store.utc_now", lambda: datetime(2026, 1, day, tzinfo=UTC).isoformat())
        return await store.create_run("shihuaji", "plan", {"jobs": [{"id": "j"}]}, planned_only=True)

    old = [await regular(day) for day in (1, 2, 3)]
    out = studio_api._outputs_dir() / "jade_runway"
    key = "a" * 64
    work = out / "jobs" / key
    work.mkdir(parents=True)
    inputs = dict(cache_key=key, model_id="seedance_2_5_flash", duration=26, ratio="9:16", resolution="480p")
    (work / "libtv.json").write_text(json.dumps(dict(inputs=inputs, task_id="flash-1", status="completed")))
    (work / "prompt.txt").write_text("原提示 @1 @2")
    stamp = datetime(2026, 1, 4, tzinfo=UTC).timestamp()
    os.utime(work / "prompt.txt", (stamp, stamp))
    export = out / f"东方霓裳_{key[:12]}_杂志版.mp4"
    export.write_bytes(b"original")
    new = await regular(5)
    async with client(store) as http:
        pages = [(await http.get(f"/batches?offset={i}&limit=2")).json() for i in (0, 2, 4)]
        assert [p["has_more"] for p in pages] == [True, True, False]
        rows = [row for p in pages for row in p["batches"]]
        rid = rows[1]["id"]
        assert [row["id"] for row in rows] == [new, rid, *reversed(old)]
        [job] = rows[1]["jobs"]
        assert job["task_id"] == "flash-1" and job["video_prompt"] == "原提示 @1 @2"
        assert job["status"] == "done" and Path(job["output_path"]) == export
        response = await http.post(f"/batches/{rid}/jobs/delete", json={"job_ids": [job["id"]]})
        assert response.json()["run_deleted"]
    async with client(store) as reopened:
        assert (await reopened.get(f"/batches/{rid}")).status_code == 404
        rows = (await reopened.get("/batches")).json()["batches"]
        assert [row["id"] for row in rows] == [new, *reversed(old)]
        assert export.read_bytes() == b"original"
    runway_api.generate.assert_not_awaited()


@pytest.mark.parametrize("legacy", [True, False])
async def test_reconnect_original_job_on_startup_without_submitting(store, monkeypatch, legacy):
    out = studio_api._outputs_dir() / "jade_runway"
    async with client(store) as http:
        preview = (await http.get(URL)).json()
    manifest = out / "manifest.json"
    saved = json.loads(manifest.read_text())
    saved.update(status="running")
    key = "a" * 64
    rid = "tvc_" + key + "_0"
    if not legacy:
        saved["run_id"] = rid
    manifest.write_text(json.dumps(saved))
    tasks = runway_api.RunwayTasks(out)
    assert tasks.start(key, preview, False, cached=False) == rid
    issued = tasks.records[rid]["created_at"]
    record = {"status": "submitted", "progress": 10, "task_id": "original",
              "inputs": {"model_id": preview["model"], "reference_sha256": runway_api.IDENTITY_SHA256}}
    (out / "jobs" / key / "libtv.json").write_text(json.dumps(record))
    release = asyncio.Event()

    async def read_existing(work, prompt, cache_key):
        assert prompt == preview["prompt"] and cache_key == key
        await release.wait()
        return work / "clip.mp4"

    monkeypatch.setattr(runway_api, "recover_libtv", AsyncMock(side_effect=read_existing))
    monkeypatch.setattr(runway_api, "runway_prompt", lambda *args, **kwargs: "changed")
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store, executor=object())
    app.include_router(studio_api.build_studio_router())
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/studio/",
    ) as http:
        [row] = (await http.get("/batches")).json()["batches"]
        assert row["id"] == rid and row["created_at"] == issued and row["run_status"] == "RUNNING"
        assert row["jobs"][0]["progress"] == 10 and row["jobs"][0]["task_id"] == "original"
        assert (await http.get(URL)).json()["prompt"] == preview["prompt"]
        assert (await http.post(URL + "/generate", json=approval(preview))).status_code == 409
        release.set()
        done = await wait_for_result(http)
        assert done["status"] == "ready" and done["source_prompt"] == preview["prompt"]
        [row] = (await http.get("/batches")).json()["batches"]
        assert row["id"] == rid and row["created_at"] == issued and row["status"] == "done"
    runway_api.generate.assert_not_called()
    runway_api.recover_libtv.assert_awaited_once()
    runway_api.finish.assert_called_once()


async def test_client_reopens_with_daemon_alive_after_network_loss(store, monkeypatch):
    async def disconnect(*args, work_dir, model, **kwargs):
        record = {"status": "submitted", "task_id": "original", "progress": 31,
                  "inputs": {"model_id": model, "reference_sha256": runway_api.IDENTITY_SHA256}}
        (work_dir / "libtv.json").write_text(json.dumps(record))
        raise runway_api.PendingLibTV("network")

    runway_api.generate.side_effect = disconnect
    recover = AsyncMock(side_effect=[runway_api.PendingLibTV("offline"), Path("clip.mp4")])
    monkeypatch.setattr(runway_api, "recover_libtv", recover)
    async with client(store) as http:
        preview = (await http.get(URL)).json()
        payload = approval(preview)
        assert (await http.post(URL + "/generate", json=payload)).status_code == 200
        assert (await wait_for_result(http))["status"] == "disconnected"
        [before] = (await http.get("/batches")).json()["batches"]
        assert before["run_status"] == "POLLING" and before["jobs"][0]["progress"] == 31
        assert not before["last_error"]
        assert (await http.post(URL + "/generate", json=payload)).status_code == 409
        assert (await http.post(URL + "/reconnect")).json()["status"] == "running"
        assert (await wait_for_result(http))["status"] == "disconnected"
        recover.assert_awaited_once()
        assert (await http.post(URL + "/reconnect")).json()["status"] == "running"
        assert (await wait_for_result(http))["status"] == "ready"
        assert (await http.post(URL + "/reconnect")).json()["status"] == "ready"
        [after] = (await http.get("/batches")).json()["batches"]
        assert before["id"] == after["id"] and before["created_at"] == after["created_at"]
        assert after["status"] == "done" and after["jobs"][0]["task_id"] == "original"
        assert recover.await_count == 2 and recover.await_args.args[1] == preview["prompt"]
        runway_api.generate.assert_awaited_once()
        runway_api.finish.assert_called_once()


async def test_extend_running_takes_without_restarting_existing_work(store):
    release = asyncio.Event()

    async def wait(*args, work_dir, **kwargs):
        await release.wait()
        return work_dir / "clip.mp4"

    runway_api.generate.side_effect = wait
    async with client(store) as http:
        payload = approval((await http.get(URL)).json())
        assert (await http.post(URL + "/generate", json=payload)).json()["status"] == "running"
        try:
            [first] = (await http.get("/batches")).json()["batches"]
            extra = payload | {"count": 3, "extend_from": 1}
            assert (await http.post(URL + "/generate", json=extra)).json()["take_count"] == 3
            assert (await http.post(URL + "/generate", json=extra)).status_code == 409
            cards = (await http.get("/batches")).json()["batches"]
            assert len(cards) == 3 and first["id"] in {c["id"] for c in cards}
            assert all(c["status"] == "running" for c in cards)
        finally:
            release.set()
        assert (await wait_for_result(http))["completed_count"] == 3
        assert runway_api.generate.await_count == 3


async def test_parallel_takes_are_isolated_and_retry_only_missing_outputs(store):
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def generate(*args, work_dir, cache_key, **kwargs):
        calls.append(cache_key)
        slot = len(calls)
        if slot == 3:
            started.set()
        await started.wait()
        if slot == 1:
            await release.wait()
        if slot == 2:
            raise RuntimeError("单条失败")
        return work_dir / "clip.mp4"

    runway_api.generate.side_effect = generate
    async with client(store) as http:
        preview = (await http.get(URL)).json()
        payload = approval(preview) | {"count": 3}
        res = await http.post(URL + "/generate", json=payload)
        assert res.status_code == 200 and res.json()["take_count"] == 3
        try:
            async with asyncio.timeout(3):
                await started.wait()
                while (await http.get(URL)).json()["completed_count"] != 1:
                    await asyncio.sleep(0.01)
            assert len(set(calls)) == 3
            cards = (await http.get("/batches")).json()["batches"]
            jobs = {card["jobs"][0]["variant"]: card["jobs"][0] for card in cards}
            assert {job["index"] for job in jobs.values()} == {1, 102, 103}
            assert {i: j["status"] for i, j in jobs.items()} == {1: "running", 2: "failed", 3: "done"}
            assert jobs[2]["error"] == "单条失败" and Path(jobs[3]["output_path"]).is_file()
            assert (await http.post(URL + "/generate", json=payload)).status_code == 409
        finally:
            release.set()
        result = await wait_for_result(http)
        assert result["completed_count"] == 2 and "1/3" in result["error"]
        assert (await http.post(URL + "/generate", json=payload)).status_code == 200
        assert (await wait_for_result(http))["status"] == "ready"
        assert len(calls) == 4 and calls[-1] == calls[1]
        cached = (await http.post(URL + "/generate", json=payload)).json()
        assert cached["status"] == "ready" and cached["completed_count"] == 3 and len(calls) == 4
        assert (await http.post(URL + "/generate", json=payload | {"count": 4, "extend_from": 3})).status_code == 200
        assert (await wait_for_result(http))["completed_count"] == 4
        assert len(calls) == 5 and len(set(calls)) == 4
    async with client(store) as http:
        cards = (await http.get("/batches")).json()["batches"]
        assert len(cards) == len({c["jobs"][0]["output_path"] for c in cards}) == 4
        assert all(c["jobs"][0]["status"] == "done" for c in cards)


@pytest.mark.parametrize("failed_sibling", [False, True])
async def test_restart_restores_disconnected_takes_without_resubmitting(store, monkeypatch, failed_sibling):
    async def disconnect(*args, work_dir, model, cache_key, **kwargs):
        record = {"status": "submitted", "task_id": cache_key,
                  "inputs": {"model_id": model, "reference_sha256": runway_api.IDENTITY_SHA256}}
        (work_dir / "libtv.json").write_text(json.dumps(record))
        if failed_sibling and runway_api.generate.await_count == 1:
            raise RuntimeError("已明确失败")
        raise runway_api.PendingLibTV("offline")

    runway_api.generate.side_effect = disconnect
    async with client(store) as http:
        preview = (await http.get(URL)).json()
        await http.post(URL + "/generate", json=approval(preview) | {"count": 3})
        assert (await wait_for_result(http))["status"] == "disconnected"
        before = (await http.get("/batches")).json()["batches"]
    recover = AsyncMock(return_value=Path("clip.mp4"))
    monkeypatch.setattr(runway_api, "recover_libtv", recover)
    async with client(store) as http:
        done = await wait_for_result(http)
        assert done["status"] == ("failed" if failed_sibling else "ready")
        assert done["completed_count"] == 3 - int(failed_sibling)
        after = (await http.get("/batches")).json()["batches"]
        assert {c["id"] for c in before} == {c["id"] for c in after}
        assert {call.args[2] for call in recover.await_args_list} == {
            c["jobs"][0]["task_id"] for c in after if c["status"] == "done"
        }
        assert recover.await_count == 3 - int(failed_sibling)
        assert runway_api.generate.await_count == 3
