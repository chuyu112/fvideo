"""Offline checks covering the actual provider's CLI arguments and checkpoint files."""

import hashlib
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from kernel.models import CapabilityResult, CapabilityType
from plugins.custom import flova_cli, jimeng_audio, libtv_cli
from workflows import libtv_reference
from workflows.runway_libtv import generate, recover_libtv


@pytest.fixture
def inputs(tmp_path):
    reference = tmp_path / "identity.png"
    reference.write_bytes(b"reference")
    return dict(
        model="seedance_2_5", prompt="@图片1 回眸。", reference=reference,
        work_dir=tmp_path / "tvc", cache_key="a" * 64,
    )


@pytest.fixture
def offline(monkeypatch):
    provider = libtv_cli.LibTvCliProvider()
    calls = []
    responses = []

    async def cli(args, **kwargs):
        calls.append(args)
        if args[:2] == ["project", "create"]:
            return {"projectMeta": {"uuid": "canvas"}}
        if args[0] == "upload":
            return {"nodeKey": "gray" if args[-1] == "video" else "uploaded"}
        if args[:2] == ["node", "list"]:
            return {"nodes": []}
        if args[:2] == ["node", "create"]:
            return {"newNodeKey": "render"}
        if args[:2] == ["node", "render"]:
            if args[-1] == "--run":
                if responses:
                    answer = responses.pop(0)
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
                return {"status": 2, "taskId": "task"}
            create = next(call for call in calls if call[:2] == ["node", "create"])
            params = {"imageList": [{"nodeId": "uploaded"}], "prompt": create[create.index("--prompt")+1]}
            if "gray" in create:
                params.update(videoList=[{"nodeId": "gray"}], mixedListOrder=["uploaded", "gray"])
            return {"data": {"taskInfo": {"status": 2, "taskId": "task"}, "url": ["video"], "params": params}}
        if args[0] == "download":
            dest = Path(args[args.index("-o") + 1])
            (dest / "result.mp4").write_bytes(b"output")
            return ""
        raise AssertionError(args)

    async def execute(req, budget_state):
        assert req.capability == CapabilityType.VIDEO_GENERATE
        assert req.preferred_provider == "libtv.cli" and not req.allow_fallback
        assert req.idempotent and req.cache_key_payload
        assert budget_state["limits"]["hero_video_shots"] == 1
        if req.payload["action"] == "upload_refs":
            ref = req.payload["refs"][0]
            assert req.quota_bucket is None
            assert req.input_files == [item["path"] for item in req.payload["refs"]]
            assert (ref["slot"], ref["label"], ref["kind"], ref["path"]) == (
                "identity", "花花基准TVC", "image", req.input_files[0],
            )
        else:
            assert req.payload["action"] == "video_generate"
            assert req.artifact_path_field == "output_path"
            assert req.quota_bucket == "hero_video_shots"
            assert len(req.payload["ref_kinds"]) == len(req.payload["ref_node_keys"]) == len(req.input_files)
        return await provider.invoke(req)

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", cli)
    executor = AsyncMock()
    executor.execute.side_effect = execute
    return executor, calls, responses


@pytest.mark.parametrize("model", ["seedance_2_5", "seedance_2_5_draft", "seedance_2_5_flash", "seedance_2_6_flash"])
async def test_one_26s_video_with_one_identity_reference_reuses_completed_record(offline, inputs, model):
    executor, calls, _ = offline
    inputs.update(model=model)
    result = await generate(executor, **inputs)
    assert result.suffix == ".mp4" and result.read_bytes() == b"output"
    assert calls[1][-4:] == ["-f", str(inputs["reference"]), "-t", "image"]
    create, = [cmd for cmd in calls if cmd[:2] == ["node", "create"]]
    assert {"ratio=9:16", "modeType=mixed2video", "resolution=480p", "enableSound=off",
            "duration=26", "count=1", "@1 回眸。", f"model={libtv_cli.LIBTV_MODELS[model]['name']}"} <= set(create)
    assert create.count("--left") == 1 and create[-1] == "uploaded"
    assert sum("--run" in cmd for cmd in calls) == sum(cmd[0] == "upload" for cmd in calls) == 1
    assert await generate(executor, **inputs) == result
    assert executor.execute.await_count == 2
    inputs["reference"].write_bytes(b"changed identity")
    with pytest.raises(RuntimeError, match="输入不符"):
        await generate(executor, **inputs)
    assert executor.execute.await_count == 2


async def test_video_download_after_restart_without_resubmission(offline, inputs):
    executor, calls, responses = offline
    responses.append(TimeoutError())
    with pytest.raises(RuntimeError, match="未确认"):
        await generate(executor, **inputs)
    result = await generate(executor, **inputs)
    assert result.suffix == ".mp4" and result.read_bytes() == b"output"
    assert sum(cmd[:2] == ["node", "create"] for cmd in calls) == 1
    assert sum("--run" in cmd for cmd in calls) == sum(cmd[0] == "upload" for cmd in calls) == 1
    assert not list(inputs["work_dir"].glob("ckpt_*.json"))
    state = json.loads((inputs["work_dir"] / "libtv.json").read_text())
    assert (state["project_id"], state["node_id"], state["task_id"]) == ("canvas", "render", "task")


async def test_missing_video_checkpoint_does_not_resubmit(offline, inputs):
    executor, calls, responses = offline
    responses.append(TimeoutError("sensitive details"))
    for _ in range(2):
        with pytest.raises(RuntimeError, match="未确认") as exc:
            await generate(executor, **inputs)
        assert "sensitive" not in str(exc.value)
        for checkpoint in inputs["work_dir"].glob("ckpt_*.json"):
            checkpoint.unlink()
    assert sum("--run" in cmd for cmd in calls) == 1


async def test_deleted_output_can_only_recover_from_corresponding_download(offline, inputs):
    executor, _, _ = offline
    result = await generate(executor, **inputs)
    result.unlink()
    assert (await generate(executor, **inputs)).read_bytes() == b"output"
    result.unlink()
    next((inputs["work_dir"] / "dl_render").rglob("result.mp4")).write_bytes(b"other video")
    with pytest.raises(RuntimeError, match="已阻止重复生成"):
        await generate(executor, **inputs)
    assert executor.execute.await_count == 2


async def test_pending_video_no_resubmission_and_preserves_task_id(inputs):
    executor = AsyncMock()
    executor.execute.side_effect = [
        CapabilityResult(provider="libtv.cli", data={"project_id": "canvas", "uploaded_refs": {"identity": "ref"}}),
        CapabilityResult(provider="libtv.cli", status="pending_poll", external_task_id="pending"),
    ]
    for _ in range(2):
        with pytest.raises(RuntimeError, match="未确认"):
            await generate(executor, **inputs)
    assert json.loads((inputs["work_dir"] / "libtv.json").read_text())["task_id"] == "pending"
    assert executor.execute.await_count == 2


async def test_known_failure_reuses_uploaded_reference_on_explicit_retry(offline, inputs):
    executor, calls, responses = offline
    responses.append({"status": 3})
    with pytest.raises(RuntimeError, match="生成失败"):
        await generate(executor, **inputs)
    assert sum("--run" in cmd for cmd in calls) == 1
    await generate(executor, **inputs)
    assert sum("--run" in cmd for cmd in calls) == 2
    assert sum(cmd[0] == "upload" for cmd in calls) == 1


async def test_no_unbound_generation(inputs):
    executor = AsyncMock()
    executor.execute.return_value = CapabilityResult(provider="libtv.cli", data={"project_id": "canvas"})
    with pytest.raises(RuntimeError, match="绑定"):
        await generate(executor, **inputs)
    assert executor.execute.await_count == 1


@pytest.mark.parametrize("changes", [
    {"model": "magi_2"}, {"cache_key": ""}, {"prompt": "@图片1 " + "花" * 15000},
    {"prompt": "@图片2 张望"}, {"prompt": "@图片1 @音频1"}, {"prompt": "无引用"},
])
async def test_invalid_request_fails_before_upload(inputs, changes):
    executor = AsyncMock()
    inputs.update(changes)
    with pytest.raises(ValueError):
        await generate(executor, **inputs)
    executor.execute.assert_not_called()


def _models(provider):
    return [model for model, spec in libtv_cli.LIBTV_MODELS.items() if spec["provider"] == provider]


@pytest.mark.parametrize("model", _models("libtv.cli"))
@pytest.mark.parametrize("sound", [False, True])
async def test_libtv_model_settings_and_single_run(offline, inputs, model, sound):
    inputs["enable_sound"] = sound
    executor, calls, _ = offline
    spec = libtv_cli.LIBTV_MODELS[model]
    inputs.update(model=model, ratio="16:9", duration=spec["max_duration"], resolution=spec["resolutions"][-1])
    result = await generate(executor, **inputs)
    assert await generate(executor, **inputs) == result
    create, = [cmd for cmd in calls if cmd[:2] == ["node", "create"]]
    assert {"ratio=16:9", f"resolution={inputs['resolution']}", f"duration={inputs['duration']}",
            f"model={spec['name']}", "count=1"} <= set(create)
    assert sum("--run" in cmd for cmd in calls) == 1
    assert create.count("--left") == 1
    assert executor.execute.await_args.args[0].payload["enable_sound"] is sound
    if spec["supports_sound_toggle"]:
        assert f"enableSound={'on' if sound else 'off'}" in create
    else:
        assert not any(part.startswith("enableSound=") for part in create)


@pytest.mark.parametrize("ratio", ["9:16", "16:9", "3:4", "adaptive"])
@pytest.mark.parametrize("model", ["seedance_2_5_flash", "seedance_2_6_flash"])
async def test_flash_identity_survives_restart(offline, inputs, ratio, model):
    executor, calls, responses = offline
    inputs.update(model=model, ratio=ratio, resolution="720p")
    responses.append(TimeoutError())
    with pytest.raises(RuntimeError, match="未确认"):
        await generate(executor, **inputs)
    await generate(executor, **inputs)
    create, = [cmd for cmd in calls if cmd[:2] == ["node", "create"]]
    assert create[-2:] == ["--left", "uploaded"]
    assert create[create.index("--prompt")+1] == "@1 回眸。"
    assert f"ratio={ratio}" in create
    assert sum("--run" in cmd for cmd in calls) == 1
    uploads = [cmd for cmd in calls if cmd[0] == "upload"]
    assert [cmd[-1] for cmd in uploads] == ["image"]
    for call in executor.execute.await_args_list:
        request, = call.args
        assert request.input_files == [str(inputs["reference"])]
        assert "gray_sha256" not in request.cache_key_payload
        if request.payload["action"] == "video_generate":
            assert request.payload["ref_node_keys"] == ["uploaded"]
            assert request.payload["ref_kinds"] == ["image"]


async def test_legacy_flash_node_with_gray_reference_is_read_only(monkeypatch, inputs):
    work, key = inputs["work_dir"], inputs["cache_key"]
    work.mkdir()
    prompt = libtv_reference.bind_reference(inputs["prompt"], selected=True)
    signature = dict(model_id="seedance_2_5_flash", cache_key=key,
                     prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                     gray_sha256="0" * 64, ref_kinds=["image", "video"])
    record = dict(status="submitted", inputs=signature, node_id="render", task_id="paid",
                  project_id="canvas", ref_node="face", gray_node="gray")
    (work / "libtv.json").write_text(json.dumps(record))
    params = dict(imageList=[{"nodeId": "face"}], videoList=[{"nodeId": "gray"}],
                  mixedListOrder=["face", "gray"], prompt=prompt)
    cli = AsyncMock(return_value={"data": {"taskInfo": {"status": 2, "taskId": "paid"},
                                           "url": ["video"], "params": params}})
    monkeypatch.setattr(libtv_cli, "run_libtv_cli", cli)
    original = work / "download.mp4"
    original.write_bytes(b"paid")
    download = AsyncMock(return_value=[original])
    monkeypatch.setattr(libtv_cli, "_download_libtv_video_node", download)
    assert (await recover_libtv(work, prompt, key)).read_bytes() == b"paid"
    assert (await recover_libtv(work, prompt, key)).read_bytes() == b"paid"
    cli.assert_awaited_once_with(["node", "render", "-p", "canvas"], cwd=work, timeout_sec=30)
    download.assert_awaited_once_with("render", "canvas", work)


@pytest.mark.parametrize("changes", [
    {"gray_video": {"path": "stale.mp4"}}, {"prompt": "@图片1 @2"},
    {"prompt": libtv_reference.GRAY_PREFIX + "\n@1 回眸。"},
])
async def test_stale_gray_binding_rejected_before_upload(inputs, changes):
    inputs.update(model="seedance_2_5_flash", **changes)
    executor = AsyncMock()
    with pytest.raises(ValueError):
        await generate(executor, **inputs)
    executor.execute.assert_not_awaited()


@pytest.mark.parametrize("changes", [
    {"model": "seedance_2_5_flash", "duration": 3}, {"model": "unknown"}, {"ratio": "5:7"},
    {"duration": 0}, {"duration": 31}, {"duration": 4.5},
    {"resolution": "8k"}, {"model": "dreamina_wan_3_0", "duration": 16, "resolution": "720P"},
])
async def test_unsupported_model_parameters_do_not_trigger_upload(inputs, changes):
    executor = AsyncMock()
    inputs.update(changes)
    with pytest.raises(ValueError):
        await generate(executor, **inputs)
    executor.execute.assert_not_awaited()


def _platform_executor(adapter):
    async def execute(req, budget_state):
        assert req.preferred_provider == adapter.name and not req.allow_fallback
        assert len(req.input_files) == 1
        assert req.quota_bucket == ("hero_video_shots" if req.payload["action"] == "video_generate" else None)
        return await adapter.invoke(req)

    executor = AsyncMock()
    executor.execute.side_effect = execute
    return executor


@pytest.mark.parametrize("model", _models("dreamina.video"))
@pytest.mark.parametrize("sound", [False, True])
async def test_dreamina_official_cli_command_matches_chosen_options(inputs, model, monkeypatch, sound):
    inputs["enable_sound"] = sound
    calls = []
    spec = libtv_cli.LIBTV_MODELS[model]

    async def cli(args, **kwargs):
        calls.append(args)
        if args[:2] == ["canvas", "current"]:
            return {"data": {"currentCanvas": {"projectId": "p"}}}
        if args[:2] == ["resource", "upload"]:
            return {"data": {"resourceId": "identity"}}
        if args[:3] == ["node", "create", "video"]:
            return {"data": {"nodeId": "node"}}
        if args[:2] == ["operation", "wait"]:
            return {"data": {"state": "succeeded", "resources": [{"resourceId": "film"}]}}
        if args[:3] == ["resource", "download", "film"]:
            Path(args[args.index("--output")+1]).write_bytes(b"movie")
            return {}
        raise AssertionError(args)

    adapter = jimeng_audio.DreaminaVideoProvider()
    monkeypatch.setattr(adapter, "_base_cmd", lambda: [])
    monkeypatch.setattr(adapter, "_run_parsed", cli)
    executor = _platform_executor(adapter)
    inputs.update(model=model, duration=spec["max_duration"], ratio="16:9", resolution=spec["resolutions"][-1])
    result = await generate(executor, **inputs)
    assert result.read_bytes() == b"movie" and await generate(executor, **inputs) == result
    create, = [c for c in calls if "--run" in c]
    for key, expected in [("--mode", "m2v"), ("--model", spec["key"]), ("--count", "1"),
                          ("--duration", str(inputs["duration"])), ("--ratio", "16:9"),
                          ("--resolution", inputs["resolution"]), ("--ref", "res:identity"),
                          ("--prompt", "{{res:identity}} 回眸。")]:
        assert create[create.index(key)+1] == expected
    assert create.count("--ref") == 1
    # Dreamina exposes no sound flag. The prompt and provider defaults control the audio.
    assert "--sound" not in create and "--enable-sound" not in create
    assert executor.execute.await_args.args[0].payload["enable_sound"] is sound
    assert executor.execute.await_count == 2


@pytest.mark.parametrize("model", _models("flova.cli"))
@pytest.mark.parametrize("sound", [False, True])
async def test_flova_agent_receives_one_envelope_and_selected_model(inputs, model, monkeypatch, sound):
    inputs["enable_sound"] = sound
    calls = []
    spec = libtv_cli.LIBTV_MODELS[model]

    async def cli(args, **kwargs):
        calls.append(args)
        if args[:2] == ["project", "create"]:
            return {"data": {"project_id": "p"}}
        if args[0] == "upload":
            return {"code": 0, "data": {"resource_id": "identity"}}
        if args[:2] == ["run", "p"]:
            return {"data": {"stream_chat_id": "chat", "assistant_messages": [
                {"artifacts": [{"media_type": "video", "resource_id": "video_id"}]},
            ]}}
        raise AssertionError(args)

    async def download(project_id, resource_id, output_path):
        assert (project_id, resource_id) == ("p", "video_id")
        Path(output_path).write_bytes(b"movie")
        return Path(output_path)

    adapter = flova_cli.FlovaCLIProvider()
    monkeypatch.setattr(adapter, "_run_cli", cli)
    monkeypatch.setattr(adapter, "download_resource", download)
    monkeypatch.setattr(flova_cli, "check_flova_auth", lambda *args: {})
    executor = _platform_executor(adapter)
    inputs.update(model=model, ratio="3:4", resolution=spec["resolutions"][-1], duration=spec["min_duration"])
    result = await generate(executor, **inputs)
    assert result.read_bytes() == b"movie" and await generate(executor, **inputs) == result
    run, = [c for c in calls if c[0] == "run"]
    content = run[run.index("--content")+1]
    assert run.count("--file-from") == 1 and Path(run[run.index("--file-from")+1]).is_file()
    audio = "开启原生音频" if sound else "静音无音频"
    assert all(text in content for text in [spec["name"], inputs["resolution"], "3:4",
                                          f"{inputs['duration']} 秒", audio, inputs["prompt"]])
    assert executor.execute.await_count == 2


@pytest.mark.parametrize("model", ["dreamina_seedance_2_5", "flova_seedance_2_5"])
async def test_unknown_remote_outcome_never_resubmits_to_other_provider(inputs, model):
    executor = AsyncMock()
    provider = libtv_cli.LIBTV_MODELS[model]["provider"]
    inputs.update(model=model)
    executor.execute.side_effect = [
        CapabilityResult(provider=provider, data={"project_id": "canvas", "uploaded_refs": {"identity": "ref"}}),
        TimeoutError(),
    ]
    for _ in range(2):
        with pytest.raises(RuntimeError, match="未确认"):
            await generate(executor, **inputs)
    assert executor.execute.await_count == 2


async def test_native_sound_is_part_of_generation_and_upload_identity(offline, inputs):
    executor, calls, _ = offline
    await generate(executor, **inputs)
    requests = [call.args[0] for call in executor.execute.await_args_list]
    assert [req.cache_key_payload["enable_sound"] for req in requests] == [False, False]
    with pytest.raises(RuntimeError, match="输入不符"):
        await generate(executor, enable_sound=True, **inputs)
    assert sum("--run" in cmd for cmd in calls) == 1
    inputs.update(work_dir=inputs["work_dir"] / "native", enable_sound=True)
    await generate(executor, **inputs)
    assert executor.execute.await_args.args[0].cache_key_payload["enable_sound"] is True
    assert sum("--run" in cmd for cmd in calls) == 2


async def test_unavailable_sound_is_rejected_before_any_upload(inputs, monkeypatch):
    executor = AsyncMock()
    monkeypatch.setitem(libtv_cli.LIBTV_MODELS[inputs["model"]], "supports_audio", False)
    with pytest.raises(ValueError, match="原生音频"):
        await generate(executor, enable_sound=True, **inputs)
    with pytest.raises(ValueError, match="原生音频"):
        await generate(executor, enable_sound="off", **inputs)
    executor.execute.assert_not_called()


@pytest.mark.parametrize("status", [3, 4, 6, 1])
async def test_recovered_node_never_falls_through_to_another_run(offline, inputs, monkeypatch, status):
    from workflows.runway_libtv import recover_libtv

    executor, _, responses = offline
    responses.append(TimeoutError())
    with pytest.raises(RuntimeError, match="未确认"):
        await generate(executor, **inputs)
    cli = AsyncMock(return_value={"data": {
        "taskInfo": {"status": status, "taskId": "original", "loading": status == 1},
        "params": {"imageList": [{"nodeId": "uploaded"}], "prompt": "@1 回眸。"},
    }})
    monkeypatch.setattr(libtv_cli, "run_libtv_cli", cli)
    with pytest.raises(RuntimeError, match="云端生成超时，未重新提交" if status == 4 else "未重新提交"):
        await recover_libtv(inputs["work_dir"], inputs["prompt"], inputs["cache_key"], timeout=0)
    assert cli.await_count == 1
    assert cli.await_args.args[0] == ["node", "render", "-p", "canvas"]
    assert executor.execute.await_count == 2
    assert list(inputs["work_dir"].glob("ckpt_*.json"))
