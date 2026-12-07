from __future__ import annotations

import json
from pathlib import Path

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from plugins.custom.flova_cli import FlovaCLIProvider
from plugins.custom.jimeng_audio import DreaminaVideoProvider
from plugins.custom.libtv_cli import (
    LIBTV_MODELS,
    VIDEO_PLATFORMS,
    build_video_node_args,
    normalize_resolution,
)
from workflows.shihuaji_assets import normalize_prompt_audio_mentions


def test_three_platforms_and_happywan_resolutions() -> None:
    platform_ids = [p["id"] for p in VIDEO_PLATFORMS]
    assert platform_ids == ["libtv", "dreamina", "flova"]

    for mid, expected_platform, expected_provider, expected_key in (
        ("happywan", "libtv", "libtv.cli", "happywan"),
        ("happywan_prime", "libtv", "libtv.cli", "happywan-prime"),
        ("dreamina_happywan", "dreamina", "dreamina.video", "dreamina_happywan"),
        ("flova_happywan", "flova", "flova.cli", "happywan"),
    ):
        spec = LIBTV_MODELS[mid]
        assert spec["platform"] == expected_platform
        assert spec["provider"] == expected_provider
        assert spec["key"] == expected_key
        assert spec["resolutions"] == ["480P", "720P", "1080P"]
        assert spec["max_duration"] == 45
        for res in ("480p", "720p", "1080p"):
            assert normalize_resolution(mid, res) == res.upper()
        assert "@音频1" in normalize_prompt_audio_mentions("音色锁定 @音频1/@音频3 原声", mid)


def test_libtv_happywan_node_args() -> None:
    args = build_video_node_args(
        model_id="happywan",
        prompt="测试 HappyWan 提示词",
        resolution="1080p",
        ratio="9:16",
        duration=35,
        project_id="proj_1",
        node_name="hw_node",
        ref_node_keys=["n1", "n2", "a1"],
        enable_sound=True,
        count=1,
    )
    assert "model=HappyWan" in args
    assert "resolution=1080P" in args
    assert "duration=35" in args
    assert "enableSound=on" in args
    assert not any(a.startswith("enablePortraitCheck=") for a in args)


@pytest.mark.asyncio
async def test_dreamina_happywan_end_to_end_mocked(tmp_path: Path) -> None:
    img1 = tmp_path / "protagonist.png"
    img2 = tmp_path / "lobby.png"
    aud1 = tmp_path / "ref.mp3"
    img1.write_bytes(b"mock-protagonist-img")
    img2.write_bytes(b"mock-lobby-img")
    aud1.write_bytes(b"mock-reference-audio")
    out_mp4 = tmp_path / "out.mp4"

    commands: list[list[str]] = []

    async def fake_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        commands.append(list(cmd))
        joined = " ".join(cmd)
        if "canvas current" in joined:
            return 0, json.dumps({"ok": True, "data": {"currentCanvas": {"projectId": "proj_dm_1"}}}), ""
        if "resource upload" in joined:
            idx = len([c for c in commands if "resource upload" in " ".join(c)])
            return 0, json.dumps({"ok": True, "data": {"resourceId": f"res_up_{idx}"}}), ""
        if "node create video" in joined:
            return 0, json.dumps({"ok": True, "data": {"submission": {"submitId": "sub_hw_1"}, "nodeId": "nd_1"}}), ""
        if "operation wait" in joined:
            return 0, json.dumps(
                {"ok": True, "data": {"state": "succeeded", "resources": [{"resourceId": "res_vid_1"}]}}
            ), ""
        if "resource download" in joined:
            out_idx = cmd.index("--output") + 1
            Path(cmd[out_idx]).write_bytes(b"fake-mp4-bytes")
            return 0, json.dumps({"ok": True, "data": {"saved": cmd[out_idx]}}), ""
        raise AssertionError(f"Unexpected cmd: {cmd}")

    provider = DreaminaVideoProvider(runner=fake_runner)
    up_res = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE,
            run_id="r1",
            node_name="upload",
            payload={
                "action": "upload_refs",
                "batch_name": "hw_test",
                "refs": [
                    {"slot": "protagonist", "kind": "image", "path": str(img1)},
                    {"slot": "lobby", "kind": "image", "path": str(img2)},
                    {"slot": "reference_audio", "kind": "audio", "path": str(aud1)},
                ],
            },
        )
    )
    assert up_res.data["project_id"] == "proj_dm_1"
    refs = up_res.data["uploaded_refs"]
    assert refs["protagonist"] == "res:res_up_1"

    vid_res = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE,
            run_id="r1",
            node_name="gen_hw",
            payload={
                "project_id": "proj_dm_1",
                "model_id": "dreamina_happywan",
                "resolution": "720p",
                "ratio": "9:16",
                "duration": 24,
                "prompt": "锁定 @图片1 和 @图片2，音色 @音频1",
                "ref_node_keys": [refs["protagonist"], refs["lobby"], refs["reference_audio"]],
                "output_path": str(out_mp4),
            },
            input_files=[str(img1), str(img2), str(aud1)],
        )
    )
    assert vid_res.status == "completed"
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0
    create_cmd = next(c for c in commands if "node" in c and "create" in c and "video" in c)
    assert "--model" in create_cmd and create_cmd[create_cmd.index("--model") + 1] == "dreamina_happywan"
    assert "--resolution" in create_cmd and create_cmd[create_cmd.index("--resolution") + 1] == "720P"
    prompt_val = create_cmd[create_cmd.index("--prompt") + 1]
    assert "{{res:res_up_1}}" in prompt_val and "{{res:res_up_2}}" in prompt_val and "{{res:res_up_3}}" in prompt_val


def test_flova_happywan_provider_exists() -> None:
    prov = FlovaCLIProvider()
    assert prov.name == "flova.cli"
    assert hasattr(prov, "invoke")
