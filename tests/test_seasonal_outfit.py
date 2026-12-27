import json
from datetime import UTC, datetime

import pytest

from workflows import studio_outfit
from workflows.free_copy import contexts
from workflows.studio_outfit import outfit_issues, plan_outfits, seasonal_pool


def ref(name, **extra):
    return {"id": name, "name": name, "path": f"{name}.png", **extra}


def test_same_instant_opposite_seasons_rotation_and_resume():
    regions = ["加拿大", "新西兰", "新加坡"]
    winter = [ref("羽绒大衣"), ref("羊绒大衣")]
    summer = [ref("真丝无袖裙"), ref("短袖衬衫")]
    state = {
        "free_copy": True,
        "local_contexts": contexts(regions, now=datetime(2026, 12, 25, tzinfo=UTC)),
        "wardrobe_refs": winter + summer,
        "wardrobe_start_index": 1,
    }
    planned = plan_outfits(state, regions, 2)
    assert [x["outfit_name"] for x in planned.values()] == [
        "羊绒大衣", "羽绒大衣", "短袖衬衫", "真丝无袖裙", "短袖衬衫", "真丝无袖裙",
    ]
    state["local_contexts"] = contexts(regions, now=datetime(2027, 6, 25, tzinfo=UTC))
    assert plan_outfits(state, regions, 2) is planned
    state.pop("draft_outfits")
    redrawn = plan_outfits(state, regions, 2)
    assert redrawn["r1_v1"]["outfit_name"] == "短袖衬衫"
    assert redrawn["r2_v1"]["outfit_name"] == "羊绒大衣"
    assert redrawn["r3_v1"]["outfit_name"] == "短袖衬衫"


def test_only_approved_references_can_supply_visuals(tmp_path, monkeypatch):
    monkeypatch.setattr(studio_outfit, "_ROOT", tmp_path)
    file = tmp_path / "assets_library/wardrobe.json"
    file.parent.mkdir()
    rows = [ref("A", occasion="加拿大秋冬"), ref("B", occasion="日本秋冬"),
            ref("C", occasion="加拿大秋冬"), ref("D", occasion="加拿大秋冬")]
    file.write_text(json.dumps({"outfits": rows}))
    refs = [ref("A"), ref("B"), ref("C"), ref("D", recommendation_weight="0")]
    context = {"season": "冬季", "region_id": "ca"}
    assert seasonal_pool(refs, context) == [ref("A"), ref("C")]
    assert seasonal_pool([ref("B")], context) == [ref("B")]
    assert seasonal_pool([ref("A"), ref("C")], context) == [ref("A"), ref("C")]
    assert seasonal_pool([], context) == []
    file.write_text("{")
    assert seasonal_pool(refs, context) == refs[:3]


@pytest.mark.parametrize("season", ["热带全年温暖", "夏季", "雨季", "旱季"])
def test_keep_wool_out_of_tropics_without_changing_explicit_pin(season):
    heavy, light = ref("双面羊毛外套"), ref("轻薄亚麻衬衣")
    context = {"region_id": "sg", "season": season}
    assert seasonal_pool([heavy, light], context) == [light]
    assert seasonal_pool([heavy], context) == [heavy]


def test_legacy_order_and_free_speech():
    state = {"wardrobe_refs": [ref("无袖裙"), ref("冬季大衣")],
             "local_contexts": {"加拿大": {"region_id": "ca", "season": "冬季"}}}
    assert plan_outfits(state, ["加拿大"], 1)["r1_v1"]["outfit_name"] == "无袖裙"
    job = {"outfit_name": "黑色无袖连衣裙", "title": "白衬衫", "copywriting": "我的白色衬衫。",
           "english_copywriting": "My white shirt.",
           "video_prompt": "镜头 1：花花抬手。\n客人画外音：「我的白色衬衫。」"}
    assert outfit_issues(job)
    assert not outfit_issues({**job, "skeleton_id": "FREE"})
    assert not outfit_issues({**job, "skeleton": {"id": "FREE"}})
    assert outfit_issues({**job, "skeleton_id": "FREE", "video_prompt": "花花穿白色衬衫。"})
