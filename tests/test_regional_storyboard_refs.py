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
