"""Tests for the 3 dedicated Regional Expert Agents (台湾/香港/新加坡万事通)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_control_plane_app
from workflows import region_agents as ra
from workflows.shihuaji_assets import (
    build_stage1_copywriter_prompt,
    build_stage2_storyboard_prompt,
    get_region_profile,
    load_hit_originals_101,
)


def test_three_core_region_agents_write_isolated_stage1_and_stage2_prompts() -> None:
    entries = load_hit_originals_101()
    summaries = ra.list_core_region_agents(entries=entries)
    assert [s["region_id"] for s in summaries] == ["tw", "hk", "sg"]
    assert summaries[0]["title"] == "台湾万事通 Agent"
    assert summaries[1]["title"] == "香港万事通 Agent"
    assert summaries[2]["title"] == "新加坡万事通 Agent"
    assert summaries[0]["local_corpus_count"] > 0
    assert summaries[1]["local_corpus_count"] > 0
    assert summaries[2]["local_corpus_count"] > 0

    for rid, expected_title, expected_marker in (
        ("tw", "台湾万事通 Agent", "扣888"),
        ("hk", "香港万事通 Agent", "地道香港粤语"),
        ("sg", "新加坡万事通 Agent", "新加坡"),
    ):
        prof = get_region_profile(rid)
        p1 = build_stage1_copywriter_prompt(
            profile=prof,
            skeleton={"id": "S01", "role_mode": "host"},
            library_meta={},
            duration=24,
        )
        assert expected_title in p1
        assert expected_marker in p1
        # Stage-1 must never leak visual `@图片1` tags
        assert "@图片1" not in p1

        item = {
            "title": "测试翡翠",
            "duration": 22,
            "copywriting": "开头一句测试翡翠。中间一句看种水。结尾留言加一，拾花集珠宝，拾花集里，拾美好。",
            "guest_copy": "开头一句测试翡翠。",
            "pivot_line": "中间一句看种水。",
            "spokesperson_copy": "结尾留言加一，拾花集珠宝，拾花集里，拾美好。",
        }
        p2 = build_stage2_storyboard_prompt(
            profile=prof,
            item=item,
            skeleton={"id": "S01", "role_mode": "visitor"},
            model_name="HappyWan",
            ratio="9:16",
            is_three_ref=False,
            model_id="happywan",
            showcase_refs=[],
        )
        assert f"{prof.name}万事通" in p2


def test_region_agent_wardrobe_filter_and_scene_pool_lock(tmp_path: Path) -> None:
    sf = tmp_path / "assets_library/scenes/tw_storefront.png"
    club = tmp_path / "assets_library/scenes/tw_clubhouse.png"
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_bytes(b"sf")
    club.write_bytes(b"club")

    ra.update_region_agent_config(
        "tw",
        wardrobe_outfit_ids=["outfit_tw_1"],
        scenes={"storefront": ["assets_library/scenes/tw_storefront.png"], "clubhouse": ["assets_library/scenes/tw_clubhouse.png"]},
        root=tmp_path,
    )
    tw_agent = ra.get_region_agent("台湾")
    all_outfits = [
        {"id": "outfit_tw_1", "name": "燕麦亚麻裙"},
        {"id": "outfit_other", "name": "黑色长款羊绒大衣"},
    ]
    filtered_tw = tw_agent.filter_wardrobe_outfits(all_outfits, root=tmp_path)
    assert [o["id"] for o in filtered_tw] == ["outfit_tw_1"]

    picked_scenes = tw_agent.pick_scene_references(seed=1, root=tmp_path)
    assert picked_scenes["storefront"] == str(sf.resolve())
    assert picked_scenes["lobby"] == str(club.resolve())

    # Singapore automatically filters out winter coats/sweaters even without manual outfit pinning
    sg_agent = ra.get_region_agent("新加坡")
    filtered_sg = sg_agent.filter_wardrobe_outfits(all_outfits, root=tmp_path)
    assert [o["id"] for o in filtered_sg] == ["outfit_tw_1"]


def test_studio_region_agents_api_list_and_patch(tmp_path: Path) -> None:
    registry = tmp_path / "registry.yaml"
    registry.write_text("routes:\n  llm.structured: [agy.neon4]\n", encoding="utf-8")
    app = create_control_plane_app(
        db_path=tmp_path / "runs.db",
        registry_path=registry,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        resp = client.get("/api/v1/studio/region-agents")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert [a["region_id"] for a in data["agents"]] == ["tw", "hk", "sg"]
