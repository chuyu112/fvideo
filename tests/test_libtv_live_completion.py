"""A slow official CLI writer can outlive its verified canvas result."""
import asyncio
import json
from pathlib import Path

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from plugins.custom import libtv_cli as cli

READ = ["node", "render", "-p", "project"]
RUN = [*READ, "--run"]


@pytest.fixture
def immediate(monkeypatch):
    monkeypatch.setattr(cli, "LIBTV_LIVE_CHECK_DELAY_SEC", 0)
    monkeypatch.setattr(cli, "LIBTV_LIVE_CHECK_INTERVAL_SEC", 0)


def _node(task="task1", status=2, urls=("clip",), loading=False):
    return {"nodeKey": "render", "nodeType": "video", "data": {
        "taskInfo": {"status": status, "taskId": task, "loading": loading}, "url": list(urls),
    }}


async def test_slow_writer_can_finish_after_one_download(immediate, monkeypatch, tmp_path):
    release, exited = asyncio.Event(), asyncio.Event()
    calls = []
    results = iter([
        cli.RetryableTransportError("offline"), _node(status=1, loading=True), _node(urls=()),
        _node(loading=True), _node(),
    ])

    async def fake(args, **kw):
        calls.append(args)
        if args[:2] == ["node", "list"]:
            return {"nodes": []}
        if args[:2] == ["node", "create"]:
            return {"newNodeKey": "render"}
        if args == RUN:
            assert kw["timeout_sec"] is None
            try:
                await release.wait()
            finally:
                exited.set()
            raise cli.LibTvCliTimeoutError("writer exited late")
        if args == READ:
            result = next(results)
            if isinstance(result, Exception):
                raise result
            return result
        assert args[:5] == ["download", "-n", "render", "-p", "project"]
        saved = json.loads((tmp_path / "ckpt_trial_c1.json").read_text())
        assert saved["cloud_completed"] and saved["task_id"] == "task1"
        (Path(args[6]) / "clip.mp4").write_bytes(b"downloaded")
        return ""

    monkeypatch.setattr(cli, "run_libtv_cli", fake)
    request = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE, run_id="trial", node_name="video", payload={
            "project_id": "project", "work_dir": str(tmp_path), "checkpoint_key": "trial",
            "model_id": "wan_3_0", "prompt": "test", "duration": 10, "ref_node_keys": ["img"],
        },
    )
    try:
        result = await asyncio.wait_for(cli.LibTvCliProvider().invoke(request), timeout=2)
        assert result.data["task_id"] == "task1"
        assert Path(result.data["output_path"]).read_bytes() == b"downloaded"
        assert not (tmp_path / "ckpt_trial_c1.json").exists()
        assert not exited.is_set()
    finally:
        release.set()
        if RUN in calls:
            await asyncio.wait_for(exited.wait(), 1)
    assert calls.count(READ) == 5 and calls.count(RUN) == 1
    assert sum(args[0] == "download" for args in calls) == 1
    assert sum(args[:2] == ["node", "create"] for args in calls) == 1


@pytest.mark.parametrize("bad", [
    {"nodeKey": "wrong"}, {"nodeType": "image"}, {"nodeKey": None}, {"projectUuid": "other"}, _node(task="new_task"),
])
async def test_mismatch_defers_to_original_writer(immediate, monkeypatch, tmp_path, bad):
    reads = 0
    queried = asyncio.Event()

    async def fake(args, **kwargs):
        nonlocal reads
        if args == RUN:
            await queried.wait()
            await asyncio.sleep(0)
            return {"status": 2, "taskId": "original"}
        assert args == READ
        reads += 1
        if reads == 1:
            return _node(status=1, loading=True)
        queried.set()
        return {**_node(), **bad}

    monkeypatch.setattr(cli, "run_libtv_cli", fake)
    assert await asyncio.wait_for(cli._run_video_node("render", "project", tmp_path, 1), 1) == {
        "status": 2, "taskId": "original",
    }
    assert reads == 2


async def test_multiple_results_must_be_complete(immediate, monkeypatch, tmp_path):
    responses = iter([_node(task=""), _node(urls=("a",)), _node(urls=("a", "a")), _node(urls=("a", "b"))])

    async def fake(args, **kwargs):
        assert args == READ
        return next(responses)

    monkeypatch.setattr(cli, "run_libtv_cli", fake)
    result = await cli._observe_video_result("render", "project", tmp_path, 2)
    assert result["data"]["url"] == ["a", "b"]


async def test_writer_finishing_during_slow_read_stops_only_the_read(immediate, monkeypatch, tmp_path):
    reading, stopped = asyncio.Event(), asyncio.Event()

    async def fake(args, **kwargs):
        if args == RUN:
            await reading.wait()
            return {"status": 2, "taskId": "writer"}
        assert args == READ
        reading.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(cli, "run_libtv_cli", fake)
    result = await asyncio.wait_for(cli._run_video_node("render", "project", tmp_path, 1), 1)
    assert result["taskId"] == "writer" and stopped.is_set()


def test_studio_shows_download_only_for_the_completed_job(tmp_path):
    from server.studio_api import _prompt_preview

    root = tmp_path / "libtv_work"
    root.mkdir()
    state = {"work_dir": str(tmp_path), "task_index": 1, "libtv_project_id": "ours", "model_id": "seedance_2_5_flash"}
    job = {"id": "waiting", "status": "running", "region": "台湾"}
    marker = root / "ckpt_abcd_c1.json"
    record = {"job_id": "waiting", "node_id": "n1", "project_id": "ours", "cloud_completed": True}
    marker.write_text(json.dumps(record))
    assert _prompt_preview(job, state)["cloud_completed"] is True
    assert "cloud_completed" not in job
    for patch in [{"project_id": "other"}, {"job_id": "other"}, {"cloud_completed": False}]:
        marker.write_text(json.dumps({**record, **patch}))
        assert "cloud_completed" not in _prompt_preview(job, state)
