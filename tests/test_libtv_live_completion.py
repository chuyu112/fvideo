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


async def test_writeback_timeout_recovers_exact_canvas_once(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    project = "a" * 32
    calls = []
    read = ["node", "render", "-p", project]
    run = [*read, "--run"]
    launch = AsyncMock()
    launch.return_value.wait = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_canvas_visits", {})
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setattr(cli.asyncio, "create_subprocess_exec", launch)
    poll = cli._poll_existing_libtv_node

    async def quick(*args, **kw):
        return await poll(*args, **kw, poll_interval_sec=0)

    async def fake(args, **kwargs):
        calls.append(args)
        if args[:2] == ["node", "list"]:
            return {"nodes": []}
        if args[:2] == ["node", "create"]:
            return {"newNodeKey": "render"}
        if args == run:
            raise cli.RetryableTransportError("nodesBatch 写回失败 [-1]: request fail: timeout 30000ms")
        if args == read:
            if calls.count(read) < 3:
                return _node(status=1, urls=(), loading=True)
            return _node()
        if args == ["project", "list", "-s", "100"]:
            return {"projectMetaList": [{"uuid": "other", "projectSpaceId": 42},
                                         {"uuid": project, "projectSpaceId": 123}]}
        assert args[:5] == ["download", "-n", "render", "-p", project]
        (Path(args[6]) / "clip.mp4").write_bytes(b"downloaded")
        return ""

    monkeypatch.setattr(cli, "_poll_existing_libtv_node", quick)
    monkeypatch.setattr(cli, "run_libtv_cli", fake)
    request = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE, run_id="trial", node_name="video", payload={
            "project_id": project, "work_dir": str(tmp_path), "checkpoint_key": "trial",
            "model_id": "wan_3_0", "prompt": "test", "duration": 10, "ref_node_keys": ["img"],
        },
    )
    result = await asyncio.wait_for(cli.LibTvCliProvider().invoke(request), timeout=2)
    assert result.data["task_id"] == "task1"
    assert Path(result.data["output_path"]).read_bytes() == b"downloaded"
    assert calls.count(run) == 1 and sum(a[0] == "download" for a in calls) == 1
    assert await cli._sync_canvas(project, tmp_path)
    launch.assert_awaited_once()
    assert launch.await_args.args[:2] == ("/usr/bin/open", "-g")
    assert launch.await_args.args[-1] == f"https://www.libtv.com/canvas?spaceId=123&projectId={project}"


async def test_stale_progress_keeps_receipt_and_opens_once(immediate, monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    ckpt = tmp_path / "ckpt_stale_c1.json"
    cli._write_ckpt(ckpt, {"project_id": "project", "node_id": "render", "submitted": True})
    stale = _node(status=1, urls=(), loading=True)
    sync = AsyncMock(return_value=True)
    monkeypatch.setattr(cli, "_sync_canvas", sync)
    monkeypatch.setattr(cli, "LIBTV_STALE_PROGRESS_SEC", 0)
    monkeypatch.setattr(cli, "run_libtv_cli", AsyncMock(side_effect=[stale, stale, stale, _node()]))
    result = await cli._observe_video_result("render", "project", tmp_path, 1, ckpt)
    assert result == _node()
    sync.assert_awaited_once_with("project", tmp_path)
    record = cli._read_ckpt(ckpt)
    assert record["task_id"] == "task1" and record["recovering"]


async def test_unconfirmed_and_mismatched_nodes_never_open_or_download(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    empty = _node(task="", status=None, urls=())
    calls = AsyncMock(side_effect=[empty, empty, _node(task="other")])
    sync = AsyncMock()
    monkeypatch.setattr(cli, "_sync_canvas", sync)
    monkeypatch.setattr(cli, "run_libtv_cli", calls)
    with pytest.raises(cli.LibTvCliTimeoutError, match="尚无受理"):
        await cli._poll_existing_libtv_node("render", "project", tmp_path, submitted=True, poll_interval_sec=0)
    with pytest.raises(cli.NonRetryableTransportError, match="不一致"):
        await cli._poll_existing_libtv_node("render", "project", tmp_path, submitted=True, expected_task="task1")
    assert calls.await_count == 3 and all(call.args[0] == READ for call in calls.await_args_list)
    sync.assert_not_awaited()
    assert not cli._is_interrupted_run("API 业务失败 [403]: 不符合平台规则")


async def test_run_error_keeps_receipt_before_truncation(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock
    proc = AsyncMock()
    proc.returncode = 1
    proc.communicate.return_value = (b"", ("[run] task=40123456\n" + "x"*900
                                          + " nodesBatch 写回失败 [-1]: request fail: timeout 30000ms").encode())
    monkeypatch.setattr(cli, "resolve_libtv_binary", lambda: "fake")
    monkeypatch.setattr(cli.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    with pytest.raises(cli.LibTvWritebackError) as error:
        await cli.run_libtv_cli(RUN, cwd=tmp_path)
    assert error.value.task_id == "40123456"


def test_studio_recovery_is_scoped_to_job(tmp_path):
    from server.studio_api import _prompt_preview
    root = tmp_path / "libtv_work"
    root.mkdir()
    state = {"work_dir": str(tmp_path), "task_index": 1, "libtv_project_id": "ours", "model_id": "seedance_2_5_flash"}
    job = {"id": "waiting", "status": "running", "region": "台湾"}
    record = {"job_id": "waiting", "node_id": "n1", "project_id": "ours", "recovering": True}
    (root / "ckpt_abcd_c1.json").write_text(json.dumps(record))
    assert _prompt_preview(job, state)["cloud_recovering"]
    assert not _prompt_preview({**job, "id": "other"}, state).get("cloud_recovering")


@pytest.mark.parametrize("failure", ["tls", "terminal", "policy", "late", "ambiguous", "twice"])
async def test_studio_replaces_only_confirmed_missing_video_once(monkeypatch, tmp_path, failure):
    from unittest.mock import AsyncMock
    monkeypatch.setattr(cli.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(cli, "_sync_canvas", AsyncMock(return_value=True))
    ckpt = tmp_path / "ckpt_mock_c1.json"
    cli._write_ckpt(ckpt, {"project_id": "project", "node_id": "render", "submitted": True})
    create = ["node", "create", "trial", "--prompt", "sample", "-s", "count=1", "--left", "img"]
    interrupted = cli.LibTvWritebackError("network socket disconnected before secure TLS connection was established")
    terminal = failure in ("terminal", "policy")
    first = _node(task="old", status=3, urls=()) if terminal else interrupted
    if failure == "policy":
        first["data"]["taskInfo"]["failedReason"] = "不符合平台规则"
    if failure == "ambiguous":
        first = cli.LibTvCliTimeoutError("unknown")
    render = AsyncMock(side_effect=[first, interrupted if failure == "twice" else {"status": 2, "taskId": "new"}])
    monkeypatch.setattr(cli, "_run_video_node", render)
    reads = 0

    async def read(args, **kwargs):
        nonlocal reads
        assert args == READ
        reads += 1
        if failure == "late" and reads >= 3:
            return _node()
        node = first if terminal else _node(task="", status=None, urls=())
        node["name"] = "trial"
        node["data"]["params"] = {"prompt": "sample", "count": 1, "mixedListOrder": ["img"]}
        return node

    monkeypatch.setattr(cli, "run_libtv_cli", read)
    call = cli._submit_video("render", "project", tmp_path, 1, ckpt, create, 60)
    if failure in ("ambiguous", "twice"):
        with pytest.raises(cli.LibTvUnacceptedError):
            await call
    else:
        result = await call
        if failure == "late":
            assert result == _node()
        elif failure == "policy":
            assert result["data"]["taskInfo"]["status"] == 3
        else:
            assert result["taskId"] == "new"
    replaced = failure in ("tls", "terminal", "twice")
    assert render.await_count == (2 if replaced else 1)
    assert bool(cli._read_ckpt(ckpt).get("replacement_attempted")) == replaced
