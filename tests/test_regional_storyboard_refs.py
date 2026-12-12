"""Image numbering must match the storefront that production resolves for this region."""

from types import SimpleNamespace

import pytest

from workflows import shihuaji


@pytest.mark.parametrize("shared,regional", [(False, True), (True, False), (True, True), (False, False)])
async def test_regional_storefront_numbering(monkeypatch, tmp_path, shared, regional):
    ctx = SimpleNamespace(run_id="test", state={"locked_refs": [{"slot": "storefront"}] if shared else []})
    engine = shihuaji.NarrativeEngine(ctx, {"visualSplit": {}}, tmp_path)
    scenes = {"storefront": "tw.png"} if regional else {}
    agent = SimpleNamespace(pick_scene_references=lambda **kw: scenes)
    monkeypatch.setattr(shihuaji, "get_region_agent", lambda rid: agent if rid == "tw" else None)
    prompts = []

    async def stage(_key, _name, _schema, build_prompt, *_):
        prompts.append(build_prompt(""))
        return {"video_prompt": "测试"}

    async def checkpoint():
        pass

    monkeypatch.setattr(engine, "_stage", stage)
    draft = {
        "key": "r1_v1", "region": "台湾", "skeleton": {}, "role_mode": "visitor",
        "showcase_refs": [{"id": "item1", "path": "item.png", "title": "手鐲"}],
        "copy": {"duration": 18, "guest_copy": "挑手鐲", "pivot_line": "試試圈口", "spokesperson_copy": "剛好"},
    }
    result = await engine.write_storyboard(draft, checkpoint)
    with_front = shared or regional
    assert result["is_three_ref"] == (not with_front)
    assert ("@图片2=门头" in prompts[0]) == with_front
    assert f"@图片{3 if with_front else 2}=展厅" in prompts[0]
    assert f"@图片{4 if with_front else 3}=货品参考图" in prompts[0]


def test_natural_light_does_not_require_a_window():
    from workflows.clean_script_engine import SHOWROOM_SCENE_ELEMENTS, SHOWROOM_INTERACTION_BEATS

    for pool in (SHOWROOM_SCENE_ELEMENTS, SHOWROOM_INTERACTION_BEATS):
        assert any("自然光下看底子和通透" in item["name"] for item in pool)
        assert all("窗边" not in str(item) for item in pool)


@pytest.mark.parametrize("field, phrase", [("title", "線上"), ("copywriting", "网络"), ("video_prompt", "窗邊")])
async def test_generated_wording_retries_once_and_blocks_bad_rewrites(tmp_path, field, phrase):
    from unittest.mock import AsyncMock

    from workflows.shihuaji_assets import get_region_profile, showroom_fact_issue

    invalid = {field: f"在{phrase}看翡翠"}
    valid = {field: "我在台湾挑翡翠原本只想看颜色，换到自然光下看底子和通透才改了主意。"}
    assert "禁用词" in showroom_fact_issue(invalid, get_region_profile("台湾"))
    assert showroom_fact_issue(valid, get_region_profile("台湾")) is None

    execute = AsyncMock()
    ctx = SimpleNamespace(
        run_id="test", state={}, executor=SimpleNamespace(execute=execute),
        store=SimpleNamespace(emit_trace=AsyncMock()), budget=None,
    )
    engine = shihuaji.NarrativeEngine(ctx, {"visualSplit": {}}, tmp_path)

    def run_stage():
        return engine._stage("draft", "生成", {}, lambda feedback: "重写" + feedback, lambda _: [], {}, AsyncMock())

    execute.side_effect = [SimpleNamespace(status="completed", data=data) for data in (invalid, valid)]
    assert await run_stage() == valid
    assert execute.await_count == 2
    assert "禁用词" in execute.await_args.args[0].payload["prompt"]
    execute.side_effect = [SimpleNamespace(status="completed", data=invalid) for _ in range(2)]
    with pytest.raises(shihuaji.NarrativeDraftError, match="禁用词"):
        await run_stage()
    assert execute.await_count == 4
