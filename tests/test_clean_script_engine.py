"""Unit tests for the clean-slate Stage-1/Stage-2 engine, opening shot pool, and 200-ref image picker."""

from __future__ import annotations

import itertools
import random
from pathlib import Path

from workflows.clean_script_engine import (
    OPENING_SHOT_SKELETONS,
    SHOWROOM_INTERACTION_BEATS,
    assign_opening_shots,
    assign_role_modes,
    assign_showroom_beats,
    build_clean_stage1_prompt,
    build_clean_stage2_prompt,
    clamp_host_share_tenths,
    load_showcase_reference_200,
    select_showcase_ref_images_200,
)
from workflows.shihuaji_assets import (
    build_stage1_copywriter_prompt,
    build_stage2_storyboard_prompt,
    calculate_stage2_timeline,
    get_region_profile,
    sync_prompt_duration_spec,
)


def test_role_mode_allocation_spans_1_to_9_and_defaults_5_5() -> None:
    assert clamp_host_share_tenths(None) == 5
    assert clamp_host_share_tenths(0) == 1
    assert clamp_host_share_tenths(99) == 9

    for share in range(1, 10):
        modes = assign_role_modes(10, share, rng=random.Random(42))
        assert len(modes) == 10
        assert modes.count("host") == share
        assert modes.count("visitor") == 10 - share


def test_opening_shot_skeletons_exact_three_and_randomly_mixed() -> None:
    ids = [item["id"] for item in OPENING_SHOT_SKELETONS]
    assert ids == ["street_landmark", "showroom_crowd", "storefront_direct"]
    batch = assign_opening_shots(9, rng=random.Random(7))
    assert len(batch) == 9
    assert {b["id"] for b in batch} == set(ids)
    # No adjacent duplicates across chunk boundaries
    for a, b in itertools.pairwise(batch):
        assert a["id"] != b["id"]


def test_showcase_reference_200_picks_2_to_3_real_pngs() -> None:
    all_refs = load_showcase_reference_200()
    assert len(all_refs) == 200
    picked_2 = select_showcase_ref_images_200(count=2, copywriting="这条飘花翡翠手镯种水真好", seed=11)
    picked_3 = select_showcase_ref_images_200(count=3, copywriting="看看这枚冰种平安扣和佛公吊坠", seed=12)
    assert len(picked_2) == 2
    assert len(picked_3) == 3
    for ref in (*picked_2, *picked_3):
        assert Path(ref["path"]).is_file()
        assert ref["id"]
        assert ref["title"]
    assert any("手镯" in ref["title"] or "镯" in ref["title"] for ref in picked_2)


def test_stage1_prompt_regional_languages_and_no_unrequested_bans() -> None:
    hk = get_region_profile("香港")
    tw = get_region_profile("台湾")
    sg = get_region_profile("新加坡")

    hk_prompt = build_stage1_copywriter_prompt(
        profile=hk,
        skeleton={"id": "S01", "role_mode": "host"},
        library_meta={},
        recent_history=[],
        batch_used_briefs=[],
        duration=26,
        auto_duration=True,
        min_duration=20,
    )
    assert "香港粵語" in hk_prompt or "香港粤语" in hk_prompt
    assert "不要用具体城市名" in hk_prompt
    assert "顺其自然" in hk_prompt
    assert "严禁提及展厅" not in hk_prompt
    assert "严禁设计逛展厅" not in hk_prompt
    assert "末尾 1 秒微笑定格" in hk_prompt

    tw_prompt = build_clean_stage1_prompt(
        profile=tw,
        role_mode="visitor",
        hit_corpus_block="[语料]",
        playbook_notes="",
        opening_markers="台灣",
        duration_rule="20–28秒",
        suggested_cta="翡翠",
        slogan="拾花集珠寶，拾花集裡，拾美好。",
    )
    assert "自然國語" in tw_prompt
    assert "访客" in tw_prompt

    sg_prompt = build_clean_stage1_prompt(
        profile=sg,
        role_mode="host",
        hit_corpus_block="[语料]",
        playbook_notes="",
        opening_markers="新加坡",
        duration_rule="20–28秒",
        suggested_cta="加一",
        slogan="拾花集珠宝，拾花集里，拾美好。",
    )
    assert "新加坡" in sg_prompt
    assert "主理人" in sg_prompt


def test_stage2_prompt_has_confirmed_audio_visual_rules_opening_shot_and_refs() -> None:
    tw = get_region_profile("台湾")
    item = {
        "title": "台灣翡翠手鐲推薦",
        "duration": 24,
        "copywriting": (
            "台灣的姐姐看過來，這批天然緬甸翡翠手鐲剛到展廳。"
            "我們自己做源頭直營，水頭清亮價格實在。"
            "喜歡翡翠的姐姐留言加一，發你最新翡翠畫冊，拾花集珠寶，拾花集裡，拾美好。"
        ),
        "guest_copy": "台灣的姐姐看過來，這批天然緬甸翡翠手鐲剛到展廳。",
        "pivot_line": "我們自己做源頭直營，水頭清亮價格實在。",
        "spokesperson_copy": "喜歡翡翠的姐姐留言加一，發你最新翡翠畫冊，拾花集珠寶，拾花集裡，拾美好。",
    }
    timeline = calculate_stage2_timeline(item)
    assert timeline["speak_end_sec"] == 23.0  # 1s smile ending
    refs = select_showcase_ref_images_200(count=3, copywriting=item["copywriting"], seed=3)

    prompt = build_stage2_storyboard_prompt(
        profile=tw,
        item=item,
        skeleton={"id": "S01", "role_mode": "visitor"},
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=False,
        model_id="happywan",
        showcase_refs=refs,
        opening_shot=OPENING_SHOT_SKELETONS[1],
    )
    assert "展厅热闹人气·花花在人群中" in prompt
    assert "@图片1=" in prompt and "@图片2=门头" in prompt and "@图片3=展厅" in prompt
    assert "@图片4=货品参考图" in prompt and "@图片5=货品参考图" in prompt and "@图片6=货品参考图" in prompt
    assert "@音频1=花花纯净干声" in prompt
    assert "不要 BGM" in prompt
    assert "销售和服务员全程闭嘴或不出镜" in prompt
    assert "不自转、不发光" in prompt
    assert "末尾留 1 秒微笑定格" in prompt
    assert "展厅互动重心" in prompt

    synced = sync_prompt_duration_spec(prompt, 24)
    assert "23.0秒前自然说完，最后1.0秒闭唇微笑定格" in synced

    # Verify storefront_direct & street_landmark render cleanly too
    p_sf = build_clean_stage2_prompt(
        profile=get_region_profile("香港"),
        item=item,
        role_mode="host",
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=True,
        model_id="happywan",
        showcase_refs=refs[:2],
        timeline=timeline,
        audio_tag="@音频1",
        duration_header="【本条视频总时长：24秒｜全部口播台词在23.0秒前自然说完，最后1.0秒闭唇微笑定格】",
        opening_shot=OPENING_SHOT_SKELETONS[2],
    )
    assert "花花直接迎镜开口·背后是门头" in p_sf
    assert "香港粤语" in p_sf
    assert "@图片3=货品参考图" in p_sf and "@图片4=货品参考图" in p_sf


def test_hit_originals_hot_reloads_on_mtime_and_director_forwards_host_share(tmp_path: Path) -> None:
    from server.director_tasks import merge_dispatch
    from workflows.shihuaji_assets import load_hit_originals_101

    doc = tmp_path / "hits.md"
    doc.write_text("### #001｜台湾 · test\n> 台灣的姐姐看過來，這批天然翡翠真透。\n", encoding="utf-8")
    assert len(load_hit_originals_101(doc)) == 1
    doc.write_text(
        "### #001｜台湾 · test\n> 台灣的姐姐看過來，這批天然翡翠真透。\n\n"
        "### #002｜香港 · test\n> 香港嘅姊妹睇下呢批翡翠手鐲好潤。\n",
        encoding="utf-8",
    )
    assert len(load_hit_originals_101(doc)) == 2

    merged = merge_dispatch(
        {"market": "台湾", "count": 4, "overrides": {"host_share_tenths": 7}},
        {"host_share_tenths": 5},
    )
    assert merged["request"]["host_share_tenths"] == 7


def test_region_agent_profiles_and_corpus_isolation(tmp_path: Path) -> None:
    from workflows.clean_script_engine import format_region_hit_corpus, load_region_agent_profile
    from workflows.shihuaji_assets import load_hit_originals_101

    tw_rules = load_region_agent_profile("tw")
    hk_rules = load_region_agent_profile("hk")
    sg_rules = load_region_agent_profile("sg")
    fr_rules = load_region_agent_profile("fr")
    assert "台湾万事通 Agent" in tw_rules and "扣888" in tw_rules
    assert "香港万事通 Agent" in hk_rules and "地道香港粤语" in hk_rules
    assert "新加坡万事通 Agent" in sg_rules and "严禁大衣" in sg_rules
    assert "默认兜底" in fr_rules

    entries = load_hit_originals_101()
    tw_corpus = format_region_hit_corpus("tw", entries)
    sg_corpus = format_region_hit_corpus("sg", entries)
    hk_corpus = format_region_hit_corpus("hk", entries)
    assert "台湾专属池" in tw_corpus and "|香港]" not in tw_corpus and "|新加坡]" not in tw_corpus
    assert "新加坡专属池" in sg_corpus and "|香港]" not in sg_corpus and "|台湾]" not in sg_corpus
    assert "香港专属池" in hk_corpus and "|香港]" in hk_corpus

    # Hot reload when a region profile markdown file changes on disk
    custom_dir = tmp_path / "regions"
    custom_dir.mkdir()
    (custom_dir / "tw.md").write_text("# 台湾规则 v1\n", encoding="utf-8")
    assert "v1" in load_region_agent_profile("tw", regions_dir=custom_dir)
    (custom_dir / "tw.md").write_text("# 台湾规则 v2\n", encoding="utf-8")
    assert "v2" in load_region_agent_profile("tw", regions_dir=custom_dir)


def test_showroom_interaction_beats_randomly_rotate_and_cap_tea() -> None:
    beats = assign_showroom_beats(8, rng=random.Random(19))
    assert len(beats) == 8
    tea_count = sum(1 for b in beats if b["id"] == "tea_lounge_brief")
    assert tea_count == 2  # Balanced 1-in-4 (~25%) random appearance
    for a, b in itertools.pairwise(beats):
        assert a["id"] != b["id"]

    tw = get_region_profile("台湾")
    item_no_tea = {
        "title": "台灣翡翠手鐲推薦",
        "duration": 24,
        "copywriting": "台灣的姐姐看過來，這批天然緬甸翡翠手鐲剛到展廳。",
        "guest_copy": "台灣的姐姐看過來。",
        "pivot_line": "這批天然緬甸翡翠手鐲剛到展廳。",
        "spokesperson_copy": "喜歡留言加一，拾花集珠寶，拾花集裡，拾美好。",
    }
    timeline = calculate_stage2_timeline(item_no_tea)
    non_tea_beat = next(b for b in SHOWROOM_INTERACTION_BEATS if b["id"] == "tray_and_window_light")
    p_no_tea = build_clean_stage2_prompt(
        profile=tw,
        item=item_no_tea,
        role_mode="visitor",
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=False,
        model_id="happywan",
        showcase_refs=[],
        timeline=timeline,
        audio_tag="@音频1",
        duration_header="【24秒】",
        showroom_beat=non_tea_beat,
    )
    assert "不要安排倒茶、端茶或喝茶动作" in p_no_tea

    tea_beat = next(b for b in SHOWROOM_INTERACTION_BEATS if b["id"] == "tea_lounge_brief")
    p_tea = build_clean_stage2_prompt(
        profile=tw,
        item=item_no_tea,
        role_mode="visitor",
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=False,
        model_id="happywan",
        showcase_refs=[],
        timeline=timeline,
        audio_tag="@音频1",
        duration_header="【24秒】",
        showroom_beat=tea_beat,
    )
    assert "最多 1 个展厅茶席落座赏翠的轻松镜头" in p_tea
    assert "严禁连续多个镜头反复写倒茶、端茶、喝茶动作" in p_tea

    # If copywriting explicitly mentions 茶, Stage-2 aligns to tea_lounge_brief (capped to 1 brief shot)
    item_with_tea = {**item_no_tea, "copywriting": "台灣姐姐來展廳喝杯熱茶慢慢挑翡翠。"}
    p_aligned = build_clean_stage2_prompt(
        profile=tw,
        item=item_with_tea,
        role_mode="visitor",
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=False,
        model_id="happywan",
        showcase_refs=[],
        timeline=timeline,
        audio_tag="@音频1",
        duration_header="【24秒】",
        showroom_beat=non_tea_beat,
    )
    assert "最多 1 个展厅茶席落座赏翠的轻松镜头" in p_aligned
