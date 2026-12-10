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


def test_unified_20_archetype_skeleton_library_and_zero_raw_competitor_injection(tmp_path: Path) -> None:
    import json
    from workflows.shihuaji_assets import (
        load_copy_brain_playbook_notes,
        load_hit_originals_101,
        load_skeleton_library,
        sanitize_stage1_copy,
    )

    # Curated source corpus keeps exact 69 valid finished-jade scripts (zero rough-stone/gambling)
    corpus = load_hit_originals_101()
    assert len(corpus) == 69
    corpus_text = "\n".join(str(e.get("text") or "") for e in corpus)
    assert "幾百公斤小料子" not in corpus_text and "赌一把" not in corpus_text

    # 3-level Content Template Library (一级母题 -> 二级母题 -> 可批量内容模板)
    lib = load_skeleton_library()
    sks = lib["skeletons"]
    assert lib["catalogRevision"] == 5
    assert lib["nextCustomSkeletonNumber"] == 27
    assert [t["id"] for t in lib["themes"]] == ["showroom", "drama", "tvc"]
    assert all(len(t.get("blueprintSlots") or []) == 4 for t in lib["themes"])
    assert len(lib["subThemes"]) == 8
    assert len(sks) == 26
    showroom_host = [s for s in sks if s.get("subThemeId") == "showroom.host"]
    showroom_visitor = [s for s in sks if s.get("subThemeId") == "showroom.visitor"]
    drama_tpls = [s for s in sks if s.get("themeId") == "drama"]
    tvc_tpls = [s for s in sks if s.get("themeId") == "tvc"]
    assert len(showroom_host) == 11 and all(s["enabled"] for s in showroom_host)
    assert len(showroom_visitor) == 9 and all(s["enabled"] for s in showroom_visitor)
    assert len(drama_tpls) == 3 and len(tvc_tpls) == 3
    for s in sks:
        assert isinstance(s.get("copyBlueprint"), dict) and s["copyBlueprint"].get("slot_1")
        assert isinstance(s.get("visualBlueprint"), dict) and s["visualBlueprint"].get("shotFormula")

    # Zero competitor names or outdated rules inside the 26 mass-production templates
    serialized = json.dumps(sks, ensure_ascii=False)
    for bad in ("锦蝉", "錦蟬", "老彭", "张圆圆", "蜜雪冰城", "广东四会", "廣東四會", "免费领", "免費領"):
        assert bad not in serialized

    # Legacy local workspace skeletons.json (catalogRevision missing/old) upgrades cleanly while preserving custom S51+
    legacy_local = dict(lib)
    legacy_local.pop("catalogRevision", None)
    legacy_local["mode"] = "sequential"
    custom_s51 = dict(sks[0], id="S51", name="自定义爆款", shortTag="自定义")
    legacy_local["skeletons"] = [dict(sks[0]), custom_s51]
    (tmp_path / "skeletons.json").write_text(json.dumps(legacy_local, ensure_ascii=False), encoding="utf-8")
    upgraded = load_skeleton_library(workspace_dir=tmp_path)
    assert upgraded["catalogRevision"] == 5
    assert upgraded["mode"] == "sequential"
    assert len(upgraded["skeletons"]) == 27
    assert any(s["id"] == "S51" and s["name"] == "自定义爆款" for s in upgraded["skeletons"])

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

    # Dual-speaker Rich Lady x Huahua template (S11): Stage-1 & Stage-2 clearly separate 富婆： vs 花花：
    s11 = next(s for s in sks if s["id"] == "S11")
    p_dual_s1 = build_stage1_copywriter_prompt(
        profile=sg, skeleton=s11, library_meta=lib, duration=26,
    )
    assert "主理人花花 × 富婆双人对戏" in p_dual_s1
    assert "富婆：" in p_dual_s1 and "花花：" in p_dual_s1

    dual_item = {
        "title": "新加坡展厅富婆对戏",
        "duration": 24,
        "copywriting": (
            "富婆：我在新加坡逛了这么多年商场，头一回见这么多天然手镯摆一块比。"
            "花花：姐您到窗边自然光看水头，拾花集珠宝专营缅甸天然翡翠，每件带权威证书。"
            "花花：喜欢同系列现货的姐妹留言加一，发你最新翡翠画册，拾花集珠宝，拾花集里，拾美好。"
        ),
        "guest_copy": "富婆：我在新加坡逛了这么多年商场，头一回见这么多天然手镯摆一块比。",
        "pivot_line": "花花：姐您到窗边自然光看水头，拾花集珠宝专营缅甸天然翡翠，每件带权威证书。",
        "spokesperson_copy": "花花：喜欢同系列现货的姐妹留言加一，发你最新翡翠画册，拾花集珠宝，拾花集里，拾美好。",
    }
    p_dual_s2 = build_stage2_storyboard_prompt(
        profile=sg,
        item=dual_item,
        skeleton=s11,
        model_name="HappyWan",
        ratio="9:16",
        is_three_ref=False,
        model_id="happywan",
        showcase_refs=[],
    )
    assert "双人对白分工明确" in p_dual_s2
    assert "标有「富婆：」的台词" in p_dual_s2
    assert "标有「花花：」的全部台词" in p_dual_s2
    assert "模板配套镜头公式" in p_dual_s2

    # Drama template (S22) uses its own 4-act drama slots (NOT showroom slots!)
    s22 = next(s for s in sks if s["id"] == "S22")
    p_drama = build_stage1_copywriter_prompt(
        profile=sg, skeleton=s22, library_meta=lib, duration=26,
    )
    assert "故事短剧类 → 送礼传家剧" in p_drama
    assert "第一幕 · 人物关系与冲突起势" in p_drama and "第四幕 · 爽点余韵与软带品牌" in p_drama
    assert "0–3s 抓停钩子" not in p_drama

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

    # AU belongs to Anglo Diaspora pool
    au = get_region_profile("澳大利亚")
    p_au = build_stage1_copywriter_prompt(
        profile=au, skeleton={**s02, "role_mode": "host"}, library_meta=lib, duration=26,
    )
    assert "澳新美加华人池" in p_au

    # Deterministic post-sanitizer silently cleans ban slips & appends closing slogan if omitted
    raw = {
        "title": "新加坡专柜同款对比？",
        "hook": "新加坡姐姐别再网购了！",
        "guest_copy": "新加坡姐姐别线上下单买同款，来展厅省一半挑天然A货！",
        "pivot_line": "几十只手镯摆在一起对着自然光看清种水。",
        "spokesperson_copy": "底下留言888免费发你最新翡翠图册。",
        "cta_keyword": "888",
    }
    cleaned = sanitize_stage1_copy(raw, sg)
    assert "免费" not in cleaned["copywriting"]
    assert "省一半" not in cleaned["copywriting"]
    assert "同款" not in cleaned["copywriting"]
    assert "线上下单" not in cleaned["copywriting"]
    assert "网购" not in cleaned["title"] and "网购" not in cleaned["hook"]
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
    assert "必写展厅：口播正文必须明确说出「翡翠展厅 / 专营翡翠展厅 / 拾花集珠宝展厅」" in p_s1
    assert "批量满盘货盘" in p_s1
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
    assert "批量满盘货盘 + 鉴定师鉴定评估 + 镶嵌师傅定制" in p_s2
    assert "不要安排倒茶、端茶或喝茶动作" in p_s2
    assert "销售顾问、鉴定师、镶嵌师傅与挑货顾客在画面中全程闭嘴不出声" in p_s2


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

    # Persistent settings: user edits LibTV 1 credit = ¥0.01 and MAGI-2 rate = 40/sec
    saved = save_studio_settings(
        {
            "credit_unit_price_cny": {"libtv": 0.01},
            "model_credit_rates": {"magi_2": {"1080p": 40.0}},
        },
        workspace_dir=tmp_path,
    )
    loaded = load_studio_settings(workspace_dir=tmp_path)
    assert loaded["credit_unit_price_cny"]["libtv"] == 0.01
    assert loaded["model_credit_rates"]["magi_2"]["1080p"] == 40.0

    est = estimate_video_credits(
        "magi_2",
        "1080p",
        20,
        1,
        model_credit_rates=saved["model_credit_rates"],
        credit_unit_price_cny=saved["credit_unit_price_cny"],
    )
    assert est["credits"] == 800.0
    assert est["cost_cny"] == 8.0
