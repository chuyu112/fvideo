"""Unit tests for the clean-slate Stage-1/Stage-2 engine, opening shot pool, and 200-ref image picker."""

from __future__ import annotations

import itertools
import random
from pathlib import Path

from showroom_copy.wording import HUAHUA_INTERACTION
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
    assert "自然国语" in tw_prompt
    for prompt in (tw_prompt, hk_prompt):
        assert "标题 title 和非台词说明用简体中文" in prompt
        assert "对白和旁白（含口播、画外音）直接用繁體中文写作" in prompt
        assert "拾花集珠寶，拾花集裡，拾美好。" in prompt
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
    assert "对白和旁白（含口播、画外音）直接用简体中文写作" in sg_prompt
    assert "新加坡" in sg_prompt
    assert "主理人" in sg_prompt


def test_taiwan_spoken_text_survives_cleanup_storyboard_and_manual_edits() -> None:
    from workflows.shihuaji_assets import (
        complete_stage2_storyboard_voice,
        replace_shot_dialogue,
        sanitize_stage1_copy,
        validate_shot_dialogue,
    )

    profile = get_region_profile("臺灣")
    original = {
        "title": "在台湾挑显气色手镯",
        "guest_copy": "在台灣挑顯氣色的手鐲。",
        "pivot_line": "這隻戴着很襯膚色。",
        "spokesperson_copy": "拾花集珠寶，拾花集裡，拾美好。",
    }
    copy = original["guest_copy"] + original["pivot_line"] + original["spokesperson_copy"]
    cleaned = sanitize_stage1_copy(original, profile)
    assert cleaned["title"] == original["title"]
    assert cleaned["copywriting"] == copy
    assert "copywriting" not in original
    prompt = (
        "【逐镜分镜】\n镜头 1（0–3 秒）：花花在展厅介绍手镯。\n"
        f"花花同步对白：「{original['guest_copy']}」\n"
        "镜头 2（3–9 秒）：手镯特写。\n"
        f"花花画外音：「{original['pivot_line']}{original['spokesperson_copy']}」\n"
        "镜头 3（9–10 秒）：闭唇微笑。\n无台词"
    )
    final = complete_stage2_storyboard_voice(prompt, profile, is_three_ref=False)
    assert not validate_shot_dialogue(final, copy)
    assert validate_shot_dialogue(final.replace("戴着", "戴著"), copy)
    assert validate_shot_dialogue(final.replace("手鐲", "手镯"), copy)
    edited = copy.replace("這隻戴着", "這只戴着")
    updated = replace_shot_dialogue(final, edited)
    assert updated == final.replace("這隻戴着", "這只戴着")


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
    assert "标题、全片设定、画面描述、声音指示等非台词说明用简体中文" in prompt
    for field in ("guest_copy", "pivot_line", "spokesperson_copy"):
        assert item[field] in prompt
    assert "@图片1=" in prompt and "@图片2=门头" in prompt and "@图片3=展厅" in prompt
    assert "@图片4=货品参考图" in prompt and "@图片5=货品参考图" in prompt and "@图片6=货品参考图" in prompt
    assert "@音频1=花花纯净干声" in prompt
    assert "不要 BGM" in prompt
    assert "花花是全片唯一说话人" in prompt
    assert HUAHUA_INTERACTION in prompt
    assert "配角的嘴部必须在画外" not in prompt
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
    for field in ("guest_copy", "pivot_line", "spokesperson_copy"):
        assert item[field] in p_sf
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
    tw_corpus = format_region_hit_corpus("tw", entries, sample_size=4, seed=11)
    sg_corpus = format_region_hit_corpus("sg", entries, sample_size=4, seed=12)
    hk_corpus = format_region_hit_corpus("hk", entries, sample_size=4, seed=13)
    au_corpus = format_region_hit_corpus("au", entries, sample_size=4, seed=14)
    de_corpus = format_region_hit_corpus("de", entries, sample_size=4, seed=15)
    uk_corpus = format_region_hit_corpus("uk", entries, sample_size=4, seed=17)
    kr_corpus = format_region_hit_corpus("kr", entries, sample_size=4, seed=16)
    # 4 regional clusters:
    # - 香港粤语专属池 (hk)
    # - 台新马泰日韩亚洲池 (tw/sg/my/th/jp/kr)
    # - 澳新美加华人池 (au/nz/ca/us)
    # - 英德瑞欧洲华人池 (uk/de/ch/...)
    assert "台新马泰日韩亚洲池" in tw_corpus and "|香港]" not in tw_corpus and "|台湾]" in tw_corpus
    assert "台新马泰日韩亚洲池" in sg_corpus and "|香港]" not in sg_corpus and "|新加坡]" in sg_corpus
    assert "台新马泰日韩亚洲池" in kr_corpus and "|香港]" not in kr_corpus
    assert "香港专属池" in hk_corpus and "|香港]" in hk_corpus
    assert "澳新美加华人池" in au_corpus and "|香港]" not in au_corpus
    assert "英德瑞欧洲华人池" in de_corpus and "|香港]" not in de_corpus
    assert "英德瑞欧洲华人池" in uk_corpus and "|香港]" not in uk_corpus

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


def test_unified_skeleton_library_and_zero_raw_competitor_injection(tmp_path: Path) -> None:
    import json

    from workflows.shihuaji_assets import (
        load_copy_brain_playbook_notes,
        load_hit_originals_101,
        load_skeleton_library,
        sanitize_stage1_copy,
    )

    # Finished-jade corpus after dropping the raw-stone entry and adding three recovered scripts.
    corpus = load_hit_originals_101()
    assert len(corpus) == 101
    corpus_text = "\n".join(str(e.get("text") or "") for e in corpus)
    assert "幾百公斤小料子" not in corpus_text and "赌一把" not in corpus_text
    assert "老苏" not in corpus_text and "老蘇" not in corpus_text

    # 3-level Content Template Library (一级母题 -> 二级母题 -> 可批量内容模板)
    lib = load_skeleton_library()
    sks = lib["skeletons"]
    assert lib["catalogRevision"] == 8
    assert lib["nextCustomSkeletonNumber"] == 35
    assert [t["id"] for t in lib["themes"]] == ["showroom", "drama", "tvc"]
    assert all(len(t.get("blueprintSlots") or []) == 4 for t in lib["themes"])
    assert len(lib["subThemes"]) == 8
    assert len(sks) == 34
    showroom_host = [s for s in sks if s.get("subThemeId") == "showroom.host"]
    showroom_visitor = [s for s in sks if s.get("subThemeId") == "showroom.visitor"]
    drama_tpls = [s for s in sks if s.get("themeId") == "drama"]
    tvc_tpls = [s for s in sks if s.get("themeId") == "tvc"]
    assert len(showroom_host) == 16 and all(s["enabled"] for s in showroom_host)
    assert len(showroom_visitor) == 9 and all(s["enabled"] for s in showroom_visitor)
    assert len(drama_tpls) == 6 and len(tvc_tpls) == 3
    assert all(s.get("dialogueMode") == "single" for s in sks)
    for s in sks:
        assert isinstance(s.get("copyBlueprint"), dict) and s["copyBlueprint"].get("slot_1")
        assert isinstance(s.get("visualBlueprint"), dict) and s["visualBlueprint"].get("shotFormula")

    # Zero competitor names inside the 34 mass-production templates (super-codenames like 蜜雪冰城 ARE allowed!)
    serialized = json.dumps(sks, ensure_ascii=False)
    for bad in ("锦蝉", "錦蟬", "老彭", "张圆圆", "張圓圓", "老苏", "老蘇", "广东四会", "廣東四會", "免费领", "免費領"):
        assert bad not in serialized

    # Legacy local workspace skeletons.json (catalogRevision missing/old) upgrades cleanly while preserving custom S51+
    legacy_local = dict(lib)
    legacy_local.pop("catalogRevision", None)
    legacy_local["mode"] = "sequential"
    custom_s51 = dict(sks[0], id="S51", name="自定义爆款", shortTag="自定义")
    legacy_local["skeletons"] = [dict(sks[0]), custom_s51]
    (tmp_path / "skeletons.json").write_text(json.dumps(legacy_local, ensure_ascii=False), encoding="utf-8")
    upgraded = load_skeleton_library(workspace_dir=tmp_path)
    assert upgraded["catalogRevision"] == 8
    assert upgraded["mode"] == "sequential"
    assert len(upgraded["skeletons"]) == 35
    assert any(s["id"] == "S51" and s["name"] == "自定义爆款" for s in upgraded["skeletons"])

    # A rev-5 custom S27 is retained under the first available custom ID.
    rev5_local = dict(lib)
    rev5_local["catalogRevision"] = 5
    rev5_local["nextCustomSkeletonNumber"] = 28
    custom_s27 = dict(sks[0], id="S27", name="我的自建模板", shortTag="自建")
    rev5_local["skeletons"] = [dict(s) for s in sks[:26]] + [custom_s27]
    (tmp_path / "skeletons.json").write_text(json.dumps(rev5_local, ensure_ascii=False), encoding="utf-8")
    upgraded_r5 = load_skeleton_library(workspace_dir=tmp_path)
    assert upgraded_r5["catalogRevision"] == 8
    assert len(upgraded_r5["skeletons"]) == 35
    assert upgraded_r5["nextCustomSkeletonNumber"] == 36
    assert any(s["id"] == "S27" and s["name"] == "小活也接的匠心服务" for s in upgraded_r5["skeletons"])
    assert any(s["id"] == "S35" and s["name"] == "我的自建模板" for s in upgraded_r5["skeletons"])

    # Copy-only playbook strips visual/camera section from Stage-1
    copy_only_pb = load_copy_brain_playbook_notes(section="copy")
    assert "画面与声音原则" not in copy_only_pb
    assert "不要 BGM" not in copy_only_pb

    # Stage-1 prompt injects the selected 4-slot blueprint directly (NOT raw competitor transcripts!)
    sg = get_region_profile("新加坡")
    s02 = next(s for s in sks if s["id"] == "S02")
    p_sg = build_stage1_copywriter_prompt(
        profile=sg,
        skeleton={**s02, "role_mode": "host"},
        library_meta=lib,
        recent_history=[],
        batch_used_briefs=[],
        duration=26,
        auto_duration=True,
        min_duration=20,
        corpus_seed=77,
    )
    assert "今日抽中批量内容模板：S02 · 告别没法比的孤品专柜｜展厅类 → 主理人类" in p_sg
    assert "0–3s 抓停钩子" in p_sg and "结尾获客收口" in p_sg
    assert "台新马泰日韩亚洲池" in p_sg
    assert "画面与声音原则" not in p_sg
    for raw_marker in ("|台湾]", "|新加坡]", "|香港]", "锦蝉", "錦蟬", "老彭"):
        assert raw_marker not in p_sg

    # The customer story retains silent interaction and one speaking voice.
    s11 = next(s for s in sks if s["id"] == "S11")
    p_s11 = build_stage1_copywriter_prompt(
        profile=sg, skeleton=s11, library_meta=lib, duration=26,
    )
    assert "全部口播由花花一人完成" in p_s11
    assert "富婆：" not in p_s11

    item = {
        "title": "新加坡展厅挑镯",
        "duration": 24,
        "guest_copy": "我在新加坡逛了这么多年商场，头一回见这么多天然手镯摆一块比。",
        "pivot_line": "顾问问我手围和几百新币预算，端盘陪我挑。",
        "spokesperson_copy": "喜欢同系列现货的姐妹留言加一，发你最新翡翠画册，拾花集珠宝，拾花集里，拾美好。",
    }
    p_s11_s2 = build_stage2_storyboard_prompt(
        profile=sg,
        item=item,
        skeleton=s11,
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=False,
        model_id="happywan",
        showcase_refs=[],
    )
    assert "@图片1 花花是全片唯一说话人" in p_s11_s2
    assert "配角的嘴部必须在画外" not in p_s11_s2
    assert "花花开口讲解，配角只做无声反应" in p_s11_s2 and "花花画外音，画面中无人开口" in p_s11_s2
    assert "模板配套镜头公式" in p_s11_s2

    # The advisor can share the frame without taking over the dialogue.
    from workflows.clean_script_engine import SHOWROOM_SCENE_ELEMENTS, assign_fast_15s_flags
    third_person_els = [
        e for e in SHOWROOM_SCENE_ELEMENTS
        if e["id"] in {"sales_advisor", "appraiser_eval", "inlay_master_custom"}
    ]
    s33 = next(s for s in sks if s["id"] == "S33")
    p_s33_s1 = build_stage1_copywriter_prompt(
        profile=sg, skeleton=s33, library_meta=lib, duration=24, showroom_elements=third_person_els,
    )
    assert "服务销售顾问" in p_s33_s1
    p_s33_s2 = build_stage2_storyboard_prompt(
        profile=sg, item=item, skeleton=s33, model_name="HappyWan", ratio="9:16",
        is_three_ref=False, model_id="happywan", showcase_refs=[], showroom_elements=third_person_els,
    )
    assert "顾问下半张脸始终在画外" not in p_s33_s2 and "配角嘴部在画外" not in p_s33_s2
    assert "顾问与花花同框" in p_s33_s2 and "顾问不说话，由花花讲解" in p_s33_s2
    assert item["pivot_line"] in p_s33_s2

    # Universal 15s ultra-fast mode works on ANY template (60–75 chars) & random roll applies to single-speaker batches (n >= 3)
    from workflows.shihuaji_assets import resolve_effective_min_duration
    p_fast_15 = build_stage1_copywriter_prompt(
        profile=sg, skeleton={**s02, "fast_15s": True}, library_meta=lib, duration=26, auto_duration=True, min_duration=15,
    )
    assert "15 秒极速快节奏版" in p_fast_15 and "60–75 字" in p_fast_15
    assert assign_fast_15s_flags(1) == [False]
    assert assign_fast_15s_flags(2) == [False, False]
    # Only eligible showroom slots are picked.
    picked_flags = assign_fast_15s_flags(5, eligible_mask=[True, False, True, False, True], rng=random.Random(7))
    assert sum(picked_flags) == 1 and not picked_flags[1] and not picked_flags[3]
    # Fast mode must still honor the user-specified lower bound.
    assert resolve_effective_min_duration(min_duration=15, max_duration=28, auto_duration=True, is_fast_15s=False) == 20
    assert resolve_effective_min_duration(min_duration=15, max_duration=18, auto_duration=True, is_fast_15s=True) == 15

    # Localized super-codename resolution (real per-region Trad/Simp + local brands, NOT hardcoded fallback!)
    s01 = next(s for s in sks if s["id"] == "S01")
    assert s01["allowSuperCodename"] is True
    p_s01_tw = build_stage1_copywriter_prompt(profile=get_region_profile("台湾"), skeleton=s01, library_meta=lib, duration=26)
    assert "翡翠界蜜雪冰城" in p_s01_tw and "翡翠界全聯" in p_s01_tw and "翡翠界胖東來" in p_s01_tw
    p_s01_hk = build_stage1_copywriter_prompt(profile=get_region_profile("香港"), skeleton=s01, library_meta=lib, duration=26)
    assert "翡翠界山姆" in p_s01_hk and "翡翠界胖東來" in p_s01_hk and "翡翠界胖东来" not in p_s01_hk
    p_s01_jp = build_stage1_copywriter_prompt(profile=get_region_profile("日本"), skeleton=s01, library_meta=lib, duration=26)
    assert "翡翠界唐吉诃德" in p_s01_jp
    p_s01_us = build_stage1_copywriter_prompt(profile=get_region_profile("美国"), skeleton=s01, library_meta=lib, duration=26)
    assert "翡翠界好市多" in p_s01_us and "翡翠界奥特莱斯" in p_s01_us

    # Drama template (S22) uses its own 4-act drama slots (NOT showroom slots!)
    s22 = next(s for s in sks if s["id"] == "S22")
    p_drama = build_stage1_copywriter_prompt(
        profile=sg, skeleton=s22, library_meta=lib, duration=26,
    )
    assert "故事短剧类 → 送礼传家剧" in p_drama
    assert "第一幕 · 人物关系与冲突起势" in p_drama and "第四幕 · 爽点余韵与软带品牌" in p_drama
    assert "0–3s 抓停钩子" not in p_drama

    # The vacation story is narrated by Huahua.
    s27 = next(s for s in sks if s["id"] == "S27")
    p_s27 = build_stage1_copywriter_prompt(profile=sg, skeleton=s27, library_meta=lib, duration=24)
    assert "S27 · 小活也接的匠心服务｜展厅类 → 主理人类" in p_s27
    s30 = next(s for s in sks if s["id"] == "S30")
    p_s30 = build_stage1_copywriter_prompt(profile=sg, skeleton=s30, library_meta=lib, duration=26)
    assert "S30 · 度假老客连线留货｜故事短剧类 → 送礼传家剧" in p_s30
    assert "花花转述当地老客" in p_s30 and "富婆：" not in p_s30

    # TVC template (S24) uses its own 4-shot cinema slots & sparse-narration pacing (NOT showroom broadcast!)
    s24 = next(s for s in sks if s["id"] == "S24")
    p_tvc = build_stage1_copywriter_prompt(
        profile=get_region_profile("英国"), skeleton=s24, library_meta=lib, duration=24,
    )
    assert "TVC类 → 品牌形象大片" in p_tvc
    assert "英德瑞欧洲华人池" in p_tvc
    assert "第一镜 · 开篇视觉意象与氛围定调" in p_tvc and "第四镜 · 克制落版与品牌印记" in p_tvc
    assert "电影级 TVC 留白节奏" in p_tvc and "TVC 风格要求" in p_tvc
    assert "0–3s 抓停钩子" not in p_tvc

    # HK Cantonese pool includes S15 pool-specific Cantonese adaptation note
    hk = get_region_profile("香港")
    s15 = next(s for s in sks if s["id"] == "S15")
    p_hk = build_stage1_copywriter_prompt(
        profile=hk,
        skeleton={**s15, "role_mode": "visitor"},
        library_meta=lib,
        recent_history=[],
        batch_used_briefs=[],
        duration=26,
        auto_duration=True,
        min_duration=20,
    )
    assert "今日抽中批量内容模板：S15 · 专程奔赴也值回票价｜展厅类 → 访客类" in p_hk
    assert "香港粤语专属池" in p_hk
    assert "專程過海" in p_hk
    assert "对白和旁白（含口播、画外音）直接用繁體中文写作" in p_hk

    # AU belongs to Anglo Diaspora pool
    au = get_region_profile("澳大利亚")
    p_au = build_stage1_copywriter_prompt(
        profile=au, skeleton={**s02, "role_mode": "host"}, library_meta=lib, duration=26,
    )
    assert "澳新美加华人池" in p_au

    # Deterministic post-sanitizer silently cleans ban slips & appends closing slogan if omitted
    raw = {
        "title": "新加坡专柜对比！",
        "hook": "新加坡家人们来看展厅！",
        "guest_copy": "新加坡家人们来看展厅挑天然A货！",
        "pivot_line": "几十只手镯摆在一起对着自然光看清种水。",
        "spokesperson_copy": "底下留言888发你最新翡翠图册。",
        "cta_keyword": "888",
    }
    cleaned = sanitize_stage1_copy(raw, sg)
    assert "家人们" not in cleaned["copywriting"] and "A货" not in cleaned["copywriting"]
    assert "888" in cleaned["copywriting"]
    assert "拾花集珠宝，拾花集里，拾美好。" in cleaned["spokesperson_copy"]


def test_showroom_mandatory_wording_and_10_element_random_pool() -> None:
    from workflows.clean_script_engine import (
        SHOWROOM_SCENE_ELEMENTS,
        assign_showroom_element_sets,
    )
    from workflows.shihuaji_assets import load_skeleton_library

    assert len(SHOWROOM_SCENE_ELEMENTS) == 10
    expected_ids = {
        "grand_lobby",
        "browsing_customers",
        "bulk_trays",
        "hero_piece_closeup",
        "sales_advisor",
        "tea_table",
        "tryon_wearing",
        "window_natural_light",
        "appraiser_eval",
        "inlay_master_custom",
    }
    assert {e["id"] for e in SHOWROOM_SCENE_ELEMENTS} == expected_ids

    # Across 4 videos (12 picks), all 10 showroom elements appear cleanly without duplicates inside a video
    sets = assign_showroom_element_sets(4, pick_count=3, rng=random.Random(99))
    assert len(sets) == 4
    seen_all: set[str] = set()
    for s in sets:
        assert len(s) == 3
        ids = {e["id"] for e in s}
        assert len(ids) == 3
        seen_all.update(ids)
    assert seen_all == expected_ids

    lib = load_skeleton_library()
    sks = lib["skeletons"]
    sg = get_region_profile("新加坡")
    s05 = next(s for s in sks if s["id"] == "S05")
    chosen = [
        next(e for e in SHOWROOM_SCENE_ELEMENTS if e["id"] == "bulk_trays"),
        next(e for e in SHOWROOM_SCENE_ELEMENTS if e["id"] == "appraiser_eval"),
        next(e for e in SHOWROOM_SCENE_ELEMENTS if e["id"] == "inlay_master_custom"),
    ]
    p_s1 = build_stage1_copywriter_prompt(
        profile=sg,
        skeleton=s05,
        library_meta=lib,
        duration=24,
        showroom_elements=chosen,
    )
    assert "翡翠展厅 / 专营翡翠展厅 / 拾花集珠宝展厅" not in p_s1
    assert "口播不必每条都写展厅" in p_s1
    assert "批量现货横比" in p_s1
    assert "鉴定师鉴定评估" in p_s1
    assert "镶嵌师傅定制" in p_s1
    assert "本条未抽中茶台" in p_s1

    # TVC template does NOT inject showroom mandatory wording
    s24 = next(s for s in sks if s["id"] == "S24")
    p_tvc = build_stage1_copywriter_prompt(
        profile=sg,
        skeleton=s24,
        library_meta=lib,
        duration=24,
    )
    assert "必写展厅：" not in p_tvc

    # Stage-2 faithfully films the exact 3 drawn showroom elements (and keeps appraiser/inlay/advisor silent)
    item = {
        "title": "新加坡翡翠展厅老客回头",
        "duration": 24,
        "copywriting": "新加坡姐妹逛拾花集珠宝翡翠展厅，满盘现货还有鉴定师鉴定和镶嵌师傅定制，留言加一发画册，拾花集珠宝，拾花集里，拾美好。",
        "guest_copy": "新加坡姐妹逛拾花集珠宝翡翠展厅，满盘现货摆满柜台。",
        "pivot_line": "现场还有专业鉴定师评估和镶嵌师傅定制。",
        "spokesperson_copy": "留言加一发画册，拾花集珠宝，拾花集里，拾美好。",
    }
    p_s2 = build_stage2_storyboard_prompt(
        profile=sg,
        item=item,
        skeleton=s05,
        model_name="Seedance 2.5 Flash",
        ratio="9:16",
        is_three_ref=False,
        model_id="seedance_2_5_flash",
        showcase_refs=[],
        showroom_elements=chosen,
    )
    assert "批量现货横比 + 鉴定师鉴定评估 + 镶嵌师傅定制" in p_s2
    assert "不要安排倒茶、端茶或喝茶动作" in p_s2
    assert "花花是全片唯一说话人" in p_s2
    assert HUAHUA_INTERACTION in p_s2
    assert "配角的嘴部必须在画外" not in p_s2


def test_libtv_primary_backup_model_order_magi2_and_settings_credit_calc(tmp_path: Path) -> None:
    from plugins.custom.libtv_cli import LIBTV_MODELS, estimate_video_credits
    from server.studio_settings import load_studio_settings, save_studio_settings
    from workflows.shihuaji_assets import normalize_prompt_audio_mentions

    libtv_ids = [mid for mid, spec in LIBTV_MODELS.items() if spec["platform"] == "libtv"]
    # Primary models come first: seedance_2_5_flash, magi_2, happywan, happywan_prime -> then backup: seedance_2_5, seedance_2_5_draft, wan_3_0
    assert libtv_ids[:4] == ["seedance_2_5_flash", "magi_2", "happywan", "happywan_prime"]
    assert libtv_ids[4:] == ["seedance_2_5", "seedance_2_5_draft", "wan_3_0"]
    assert LIBTV_MODELS["magi_2"]["tier"] == "primary"
    assert LIBTV_MODELS["magi_2"]["max_ref_audio_sec"] == 30.0
    assert "@音频1" in normalize_prompt_audio_mentions("声音：@音频1/@音频3 锁定花花", "magi_2")

    # Persistent settings: user edits LibTV 1 credit = ¥0.01, MAGI-2 rate = 40/sec, and 5折 (0.5) promo discount
    saved = save_studio_settings(
        {
            "credit_unit_price_cny": {"libtv": 0.01},
            "libtv_package_price_cny": 3200,
            "libtv_package_credits": 92000,
            "model_credit_rates": {"magi_2": {"1080p": 40.0}},
            "model_discounts": {"magi_2": 0.5},
        },
        workspace_dir=tmp_path,
    )
    loaded = load_studio_settings(workspace_dir=tmp_path)
    assert loaded["credit_unit_price_cny"]["libtv"] == 0.01
    assert loaded["libtv_package_price_cny"] == 3200.0
    assert loaded["libtv_package_credits"] == 92000.0
    assert loaded["model_credit_rates"]["magi_2"]["1080p"] == 40.0
    assert loaded["model_discounts"]["magi_2"] == 0.5

    est = estimate_video_credits(
        "magi_2",
        "1080p",
        20,
        1,
        model_credit_rates=saved["model_credit_rates"],
        model_discounts=saved["model_discounts"],
        credit_unit_price_cny=saved["credit_unit_price_cny"],
    )
    assert est["credits"] == 400.0
    assert est["discount"] == 0.5
    assert est["cost_cny"] == 4.0


def test_sync_prompt_voiceover_inplace_all_stage2_formats_and_full_rewrite() -> None:
    from server.studio_api import sync_prompt_voiceover_inplace
    from workflows.shihuaji_assets import apply_skeleton_copy_edits

    old_job = {
        "duration": 24,
        "guest_copy": "泰国有位老客来挑第二只，说刷到我太晚啦！",
        "pivot_line": "我们用自然光看底子，实物看着更冰润。",
        "spokesperson_copy": "来拾花集珠宝展厅，顾问一对一陪你比水头。留言「八八八」，发你最新翡翠图册。拾花集珠宝，拾花集里，拾美好。",
        "copywriting": (
            "泰国有位老客来挑第二只，说刷到我太晚啦！"
            "我们用自然光看底子，实物看着更冰润。"
            "来拾花集珠宝展厅，顾问一对一陪你比水头。留言「八八八」，发你最新翡翠图册。拾花集珠宝，拾花集里，拾美好。"
        ),
    }

    # Format 1: GPT 逐字口播「...」 with Stage-2 inner quote normalization (「八八八」 -> 『八八八』)
    gpt_prompt = (
        "【本条视频总时长：24秒｜全部口播台词在23.0秒前自然说完，最后1.0秒闭唇微笑定格】\n"
        "0.0–7.0 秒，逐字口播「泰国有位老客来挑第二只，说刷到我太晚啦！」花花在大厅迎镜开口。\n"
        "7.0–11.0 秒，逐字口播「我们用自然光看底子，实物看着更冰润。」自然光特写。\n"
        "11.0–23.0 秒，逐字口播「来拾花集珠宝展厅，顾问一对一陪你比水头。留言『八八八』，发你最新翡翠图册。拾花集珠宝，拾花集里，拾美好。」手捧图册收口。"
    )
    edited_copy = old_job["copywriting"].replace("八八八", "六六六").replace("冰润", "清透显白")
    new_job = apply_skeleton_copy_edits(dict(old_job), {"copywriting": edited_copy})
    new_job["duration"] = 25
    synced_gpt, replaced_gpt = sync_prompt_voiceover_inplace(gpt_prompt, old_job, new_job)
    assert replaced_gpt is True
    assert "【本条视频总时长：25秒" in synced_gpt
    assert "实物看着更清透显白" in synced_gpt
    assert "留言『六六六』" in synced_gpt
    assert "八八八" not in synced_gpt
    assert "冰润" not in synced_gpt
    assert "手捧图册收口" in synced_gpt  # Visual directions preserved

    # Format 2: GPT colon + Chinese double quotes + verb prefixes (同步对白：“...” / 画外音：「...」 / 从容说完：「...」)
    colon_prompt = (
        "【本条视频总时长：24秒｜全部口播台词在23.0秒前自然说完，最后1.0秒闭唇微笑定格】\n"
        "0.0–5.0秒，花花同步对白：“旧开场台词。”\n"
        "5.0–13.0秒，此段全程为花花画外音：「旧中段台词，含『嵌套词』内容。」\n"
        "13.0–23.0秒，在23.0秒前从容说完：「旧收口台词。」"
    )
    rewritten_copy = "新加坡姐妹逛拾花集翡翠展厅，顾问拿满盘现货一起比才看出水头差别。自然光下更看得清底子和通透。底下留言「新款」发你高清图册，拾花集珠宝，拾花集里，拾美好。"
    rewritten_job = apply_skeleton_copy_edits(dict(old_job), {"copywriting": rewritten_copy})
    rewritten_job["duration"] = 22
    synced_colon, replaced_colon = sync_prompt_voiceover_inplace(colon_prompt, old_job, rewritten_job)
    assert replaced_colon is True
    assert "旧开场台词" not in synced_colon
    assert "旧中段台词" not in synced_colon
    assert "旧收口台词" not in synced_colon
    assert "新加坡姐妹逛拾花集翡翠展厅" in synced_colon
    assert "『新款』" in synced_colon

    # Format 3: Gemini Neon bullet labeled lines (- 声音与口播（...）：... / - 本段完整口播（...）：...)
    neon_prompt = (
        "【本条视频总时长：24秒｜全部口播台词在23.0秒前自然说完，最后1.0秒闭唇微笑定格】\n"
        "- 声音与口播（@音频1 花花迎镜）：旧的第一段口播。\n"
        "- 本段完整口播（@音频1 花花画外音）：旧的第二段口播。\n"
        "- 本段完整口播（@音频1 花花收口）：旧的第三段口播。"
    )
    synced_neon, replaced_neon = sync_prompt_voiceover_inplace(neon_prompt, old_job, rewritten_job)
    assert replaced_neon is True
    assert "旧的第一段" not in synced_neon
    assert "旧的第二段" not in synced_neon
    assert "旧的第三段" not in synced_neon
    assert "新加坡姐妹逛拾花集翡翠展厅" in synced_neon
    assert "发你高清图册" in synced_neon


def test_studio_api_edit_and_direct_produce_sync_prompt(tmp_path: Path, offline_studio: None) -> None:
    import asyncio

    from fastapi.testclient import TestClient

    from kernel.models import RunStatus
    from server.app import create_control_plane_app

    registry = tmp_path / "registry.yaml"
    registry.write_text("providers: {}\nroutes: {}\n", encoding="utf-8")
    app = create_control_plane_app(
        db_path=tmp_path / "platform.db",
        registry_path=registry,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        rt = app.state.runtime
        orig_prompt = (
            "【本条视频总时长：24秒｜全部口播台词在23.0秒前自然说完，最后1.0秒闭唇微笑定格】\n"
            "0.0–6.0 秒，逐字口播「我在新加坡挑翡翠手镯，看到一排排黑绒盘才发现同圈口也有这么多选择。」花花迎镜开场。\n"
            "6.0–13.0 秒，逐字口播「在拾花集珠宝展厅用自然光看底子和通透。」柜前试戴。\n"
            "13.0–23.0 秒，逐字口播「留言『八八八』领图册。拾花集珠宝，拾花集里，拾美好。」展厅收口。"
        )
        orig_copy = (
            "我在新加坡挑翡翠手镯，看到一排排黑绒盘才发现同圈口也有这么多选择。"
            "在拾花集珠宝展厅用自然光看底子和通透。"
            "留言「八八八」领图册。拾花集珠宝，拾花集里，拾美好。"
        )
        job = {
            "id": "job_sync_1",
            "index": 1,
            "region": "新加坡",
            "variant": 1,
            "duration": 24,
            "title": "新加坡翡翠展厅实看",
            "hook": "我在新加坡挑翡翠手镯，看到一排排黑绒盘才发现同圈口也有这么多选择。",
            "guest_copy": "我在新加坡挑翡翠手镯，看到一排排黑绒盘才发现同圈口也有这么多选择。",
            "pivot_line": "在拾花集珠宝展厅用自然光看底子和通透。",
            "spokesperson_copy": "留言「八八八」领图册。拾花集珠宝，拾花集里，拾美好。",
            "copywriting": orig_copy,
            "video_prompt": orig_prompt,
            "skeleton_id": "S05",
            "status": "planned",
            "adk_stage": "assembled",
        }
        run_id = asyncio.run(
            rt.store.create_run(
                workflow="shihuaji",
                entry_node="lock_references",
                initial_state={
                    "model_id": "seedance_2_5_flash",
                    "duration": 24,
                    "auto_duration": True,
                    "use_fallback_planner": False,
                    "plan_only": True,
                    "jobs": [job],
                },
                budget={},
            )
        )
        asyncio.run(
            rt.store.update_run(
                run_id,
                status=RunStatus.DONE,
                current_node=None,
                state=(asyncio.run(rt.store.get_run(run_id)))["state"],
                budget={},
            )
        )

        # 1. PATCH with sync_prompt=True & sync_mode="inplace" updates prompt immediately without leaving old copy
        new_copy = orig_copy.replace("一排排黑绒盘", "满柜翡翠现货").replace("八八八", "新款")
        resp = client.patch(
            f"/api/v1/studio/batches/{run_id}/jobs/job_sync_1",
            json={"copywriting": new_copy, "sync_prompt": True, "sync_mode": "inplace"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["prompt_synced"] is True
        assert body["sync_mode_used"] == "inplace"
        updated_prompt = body["job"]["video_prompt"]
        assert "满柜翡翠现货" in updated_prompt
        assert "黑绒盘" not in updated_prompt
        assert "留言『新款』" in updated_prompt
        assert "八八八" not in updated_prompt
        assert "花花迎镜开场" in updated_prompt

        # 2. Direct POST /produce with edited copywriting & stale video_prompt auto-syncs prompt before producing
        direct_copy = new_copy.replace("满柜翡翠现货", "几盘天然翡翠手镯")
        prod_resp = client.post(
            f"/api/v1/studio/batches/{run_id}/produce",
            json={
                "only_job_id": "job_sync_1",
                "edits": {
                    "job_sync_1": {
                        "copywriting": direct_copy,
                        "video_prompt": updated_prompt,  # stale prompt before direct edit
                    }
                },
            },
        )
        assert prod_resp.status_code == 200
        rec_after = asyncio.run(rt.store.get_run(run_id))
        final_prompt = rec_after["state"]["jobs"][0]["video_prompt"]
        assert "几盘天然翡翠手镯" in final_prompt
        assert "满柜翡翠现货" not in final_prompt


def test_sanitize_stage1_copy_smooths_bare_region_comma_opening() -> None:
    from workflows.shihuaji_assets import get_region_profile, sanitize_stage1_copy

    sg = get_region_profile("新加坡")
    tw = get_region_profile("台湾")
    th = get_region_profile("泰国")
    hk = get_region_profile("香港")

    out_sg = sanitize_stage1_copy(
        {
            "title": "新加坡，闺蜜真会带路",
            "hook": "新加坡，闺蜜真会带路！",
            "guest_copy": "新加坡，闺蜜真会带路！",
            "pivot_line": "拾花集珠宝展厅一排排黑绒盘摆满货。",
            "spokesperson_copy": "留言加一发图册，拾花集珠宝，拾花集里，拾美好。",
        },
        sg,
    )
    assert out_sg["title"] == "新加坡闺蜜真会带路"
    assert out_sg["guest_copy"] == "新加坡闺蜜真会带路！"

    out_tw = sanitize_stage1_copy(
        {
            "title": "台灣，買翡翠先看自然光",
            "hook": "台灣，買翡翠先看自然光！",
            "guest_copy": "台灣，買翡翠先看自然光！",
            "pivot_line": "拾花集珠寶展廳貨品齊全。",
            "spokesperson_copy": "留言加一，拾花集珠寶，拾花集裡，拾美好。",
        },
        tw,
    )
    assert out_tw["title"] == "在台湾买翡翠先看自然光"
    assert out_tw["guest_copy"] == "在台灣買翡翠先看自然光！"

    out_th = sanitize_stage1_copy(
        {
            "title": "泰国，这镯子真显白",
            "hook": "泰国，这镯子真显白！",
            "guest_copy": "泰国，这镯子真显白！",
            "pivot_line": "拾花集珠宝展厅试戴。",
            "spokesperson_copy": "留言新款，拾花集珠宝，拾花集里，拾美好。",
        },
        th,
    )
    assert out_th["guest_copy"] == "泰国这镯子真显白！"

    out_hk = sanitize_stage1_copy(
        {
            "title": "香港，買翡翠唔好亂揀",
            "hook": "香港，買翡翠唔好亂揀！",
            "guest_copy": "香港，買翡翠唔好亂揀！",
            "pivot_line": "拾花集珠寶展廳實看。",
            "spokesperson_copy": "留言加一，拾花集珠寶，拾花集裡，拾美好。",
        },
        hk,
    )
    assert out_hk["guest_copy"] == "喺香港買翡翠唔好亂揀！"

    # Natural openings like "新加坡姐妹，..." remain completely untouched
    out_keep = sanitize_stage1_copy(
        {
            "title": "新加坡姐妹逛展厅",
            "hook": "新加坡姐妹，这镯子真显白！",
            "guest_copy": "新加坡姐妹，这镯子真显白！",
            "pivot_line": "拾花集珠宝展厅满盘现货。",
            "spokesperson_copy": "留言加一，拾花集珠宝，拾花集里，拾美好。",
        },
        sg,
    )
    assert out_keep["guest_copy"] == "新加坡姐妹，这镯子真显白！"
