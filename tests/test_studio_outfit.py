from pathlib import Path

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from plugins.custom import libtv_cli
from transports.cli_runner import CliSubprocessProvider
from workflows.studio_outfit import outfit_instruction, outfit_issues, plan_outfits

NAVY = "深墨蓝折纸领无袖收腰中长连衣裙"


@pytest.mark.parametrize(("field", "line"), [
    ("copywriting", "配我这件米色衬衫，反倒好秀气。"),
    ("guest_copy", "配我這件米色襯衫"),
    ("video_prompt", "花花举起本人右腕靠近米色衬衫领侧。"),
    ("video_prompt", "镜头沿米色袖口轻推至完整镯圈。"),
    ("video_prompt", "花花穿白色连衣裙。"),
    ("english_copywriting", "It looks elegant with my beige shirt."),
])
def test_wardrobe_conflict(field, line):
    assert outfit_issues({"outfit_name": NAVY, field: line})


def test_wardrobe_names_are_not_writer_instructions():
    first = outfit_instruction({"outfit_name": "米色衬衫", "outfit_path": "a.png"})
    second = outfit_instruction({"outfit_name": NAVY, "outfit_path": "b.png"})
    assert first == second and "不写服装名称" in first
    assert NAVY not in second and "米色衬衫" not in first
    assert outfit_instruction({}) == ""


def test_wardrobe_review_respects_other_characters():
    original = "顾客穿白衬衫。花花举起右腕，只有一只浅绿色手镯。"
    assert not outfit_issues({"outfit_name": NAVY, "copywriting": "配我这条深蓝连衣裙。", "video_prompt": original})


def test_selected_portrait_is_checkpointed_and_passed_to_codex(tmp_path: Path):
    portrait = tmp_path / "navy.png"
    portrait.write_bytes(b"navy")
    state = {"wardrobe_refs": [{"id": "n", "name": NAVY, "path": str(portrait)}], "wardrobe_mode": "random"}
    planned = plan_outfits(state, ["tw"], 1)
    state["wardrobe_refs"] = []
    assert plan_outfits(state, ["tw"], 1) == planned
    paths = [planned["r1_v1"]["outfit_path"]]
    req = CapabilityRequest(capability=CapabilityType.LLM_STRUCTURED, run_id="wardrobe", node_name="copy",
                            preferred_provider="codex.local", input_files=paths,
                            payload={"model": "gpt-6.3-astra", "reasoning_effort": "high", "image_inputs": paths})
    provider = CliSubprocessProvider.for_codex_exec(name="codex.local")
    cmd = provider._apply_runtime_overrides(["codex", "exec", "-m", "unused", "-"], req)
    assert cmd[cmd.index("--image") + 1] == str(portrait.resolve())
    assert cmd[-1] == "-" and cmd[cmd.index("-m") + 1] == "gpt-6.3-astra"


@pytest.mark.asyncio
async def test_libtv_cover_uses_actual_cached_outfit_node_and_skips_unchanged(tmp_path, monkeypatch):
    calls = []

    async def cli(args, **kwargs):
        calls.append(args)
        if args == ["node", "dress", "-p", "proj"]:
            return {"data": {"type": "image", "url": ["https://example.org/dress.png"]}}
        assert args == ["project", "update", "proj", "--cover-url", "https://example.org/dress.png"]
        return {"ok": True, "projectUuid": "proj"}

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", cli)
    req = CapabilityRequest(capability=CapabilityType.VIDEO_GENERATE, run_id="r", node_name="upload",
                            payload={"action": "upload_refs", "project_id": "proj", "work_dir": str(tmp_path),
                                     "existing_uploaded_refs": {"protagonist": "white", "protagonist_w_id": "dress"},
                                     "cover_slot": "protagonist_w_id"})
    provider = libtv_cli.LibTvCliProvider()
    result = await provider.invoke(req)
    assert result.data["cover_node"] == "dress" and len(calls) == 2
    req.payload["previous_cover_node"] = "dress"
    await provider.invoke(req)
    assert len(calls) == 2
