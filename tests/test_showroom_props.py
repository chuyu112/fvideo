"""Offline checks for merchandise, printed props and reusable visual guidance."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from showroom_copy.wording import (
    BANGLE_FORM,
    BANGLE_TRAY,
    BANGLE_WRISTS,
    CATALOG_SPREAD,
    CERTIFICATE_REF,
    PRODUCT_INSPECTION,
    STORYBOARD_GUIDELINES,
    bangle_wrist,
    visual_guidance,
)
from workflows import jade_remix
from workflows import product_showcase_library as library
from workflows import shihuaji_assets as assets
from workflows.clean_script_engine import (
    OPENING_SHOT_SKELETONS,
    load_showcase_reference_200,
    select_showcase_ref_images_200,
)


@pytest.mark.parametrize("legacy_element", [False, True])
def test_saved_blueprints_do_not_direct_the_writer_to_generate_printed_text(legacy_element):
    item = {
        "duration": 15,
        "guest_copy": "这只白底飘绿的手镯戴上真好看。",
        "pivot_line": "每件都有鉴定证书，一物一证。",
        "spokesperson_copy": "留言发你画册。拾花集珠宝，拾花集里，拾美好。",
    }
    skeleton = {"visualBlueprint": {
        "shotFormula": "展柜挑货 → 手鐲與證書特寫 → 展示《拾花集珠寶》圖冊封面 → 花花迎镜收口",
        "productFocus": "鉴定证书清晰细节镜头",
    }}
    beat = {"id": "tryon_and_cert", "name": "上手试戴与证书细节", "guide": "核对鉴定证书细节"}
    elements = [{"id": "appraiser_eval", "name": "证书特写", "visual_guide": "出示鉴定证书"}] if legacy_element else []
    original = deepcopy((item, skeleton, beat, elements))
    prompt = assets.build_stage2_storyboard_prompt(
        profile=assets.get_region_profile("hk"), skeleton=skeleton, model_name="Seedance 2.5 Flash",
        ratio="9:16", is_three_ref=False, showcase_refs=[], opening_shot=OPENING_SHOT_SKELETONS[1],
        item=item, showroom_beat=beat, showroom_elements=elements,
    )
    assert (item, skeleton, beat, elements) == original
    assert item["pivot_line"] in prompt and item["spokesperson_copy"] in prompt
    assert STORYBOARD_GUIDELINES in prompt
    assert "不拍证书正面" in prompt and "纯色无字封底" not in prompt
    assert "门头和展厅已有的招牌" in prompt and "两页都无文字、无留白、无乱码" in prompt
    assert "展柜挑货" in prompt and "花花迎镜收口" in prompt
    assert PRODUCT_INSPECTION in prompt and "白底局部飘绿不能变成通体满绿" in prompt
    assert not any(x in prompt for x in (
        "证书特写", "出示鉴定证书", "证书细节", "鉴定证书清晰", "證書特寫", "圖冊封面", "证书同框",
    ))


def test_catalogue_and_certificate_templates_film_the_item_only():
    bank = Path(__file__).resolve().parents[1] / "assets_library" / "skeletons.json"
    for row in json.loads(bank.read_text(encoding="utf-8"))["skeletons"]:
        blueprint = row.get("visualBlueprint") or {}
        for key in ("shotFormula", "productFocus"):
            guidance = blueprint.get(key) or ""
            assert not CERTIFICATE_REF.search(guidance), row["id"]
            if "画册" in guidance or "图册" in guidance:
                assert all(x in guidance for x in ("左页一张完整翡翠实物照", "右页也一张完整翡翠实物照", "无字")), row["id"]
    for duration in (15, 25):
        guide = assets.build_shot_timeline_guide(duration)
        assert "《拾花集" not in guide
        assert "无字" in guide


def test_jade_reference_keeps_pacing_and_source_while_omitting_document_closeups():
    ref = {
        "id": "P04", "goal": "评论", "axes": ["pace"],
        "pace": "开盒 → 2–4秒 权威证书特写 → 试戴 → 拍画册封面上的品牌字",
        "proof": "鑑定證書同框",
    }
    text = jade_remix.instruction(ref, visual=True)
    assert "开盒" in text and "2–4秒 " + PRODUCT_INSPECTION in text and "试戴" in text
    assert "证书特写" not in text and "品牌字" not in text and "鑑定證書同框" not in text
    assert ref["pace"] in jade_remix.instruction(ref, visual=False)


def test_automatic_picks_skip_documents_in_both_notes_and_titles_without_removing_assets(tmp_path):
    rows = [
        {"id": "a", "title": "手镯", "t2v_prompt_zh": "鉴定证书在背景虚化"},
        {"id": "b", "title": "翡翠與證書", "t2v_prompt_zh": "白手套拿起翡翠"},
        {"id": "c", "title": "鉴定师", "t2v_prompt_zh": "放大镜下的手镯"},
        {"id": "d", "title": "腕表与翡翠", "t2v_prompt_zh": "手腕上的手镯"},
        {"id": "e", "title": "满盘手镯", "t2v_prompt_zh": "密排翡翠手镯微距特写"},
        {"id": "f", "title": "手鐲疊戴", "t2v_prompt_zh": "上手"},
    ]
    for row in rows:
        row.update(file=row["id"] + ".png", category="macro_single")
        (tmp_path / row["file"]).write_bytes(b"fixture")
    (tmp_path / "index.json").write_text(json.dumps({"images": rows}))
    notes = tmp_path / "storyboard_prompts.json"
    notes.write_text(json.dumps({"prompts": rows}))
    assert len(load_showcase_reference_200(tmp_path)) == len(library.load_showcase_prompt_library(notes)["prompts"]) == len(rows)
    images = select_showcase_ref_images_200(ref_dir=tmp_path, copywriting="手镯", count=3)
    shots = library.select_showcase_shots(library_path=notes, count=3, record_usage=False)
    assert {it["id"] for it in images} == {it["id"] for it in shots} == {"c", "e"}


@pytest.mark.parametrize("market,local_cue", [("us", "北美现代摩天楼"), ("uk", "泰晤士河")])
@pytest.mark.parametrize("role", ["host", "visitor"])
def test_overseas_showroom_cast_includes_both_sides_of_counter(market, local_cue, role):
    for opening in OPENING_SHOT_SKELETONS:
        prompt = assets.build_stage2_storyboard_prompt(
            profile=assets.get_region_profile(market), skeleton={"role_mode": role},
            model_name="Seedance 2.5 Flash", ratio="9:16", is_three_ref=False,
            showcase_refs=[], opening_shot=opening,
            showroom_elements=[{"name": "挑货", "visual_guide": "当地销售为本地素人买家递盘"}],
            item={"duration": 23, "guest_copy": "我想试试这只手镯。", "pivot_line": "这只高冰的还泛着柔光。",
                  "spokesperson_copy": "戴上看看。"},
        )
        assert local_cue in prompt and "所有地区的翡翠买家和卖家都设定为华人" in prompt
        assert "华人销售为华人买家递盘" in prompt and "背景看货人群都是华人" in prompt
        assert "本地素人买家" not in prompt
        if opening["id"] == "showroom_crowd":
            assert "华人买家在展柜前挑翡翠，华人销售安静递盘" in prompt
        assert "表面亮斑" in prompt and "这只高冰的还泛着柔光。" in prompt
        assert "本条讲高冰手镯" in prompt


def test_high_ice_bangle_matches_the_same_product_instead_of_padding_with_unrelated_refs(tmp_path):
    rows = [
        {"id": "a", "title": "手镯特写", "t2v_prompt_zh": "浅绿手镯，仅表面有反光。"},
        {"id": "b", "title": "手镯与吊坠", "t2v_prompt_zh": "高冰吊坠，旁边是白底手镯。"},
        {"id": "c", "title": "飘花翡翠手镯", "t2v_prompt_zh": "手持高冰飘花翡翠手镯看透光。"},
        {"id": "d", "title": "高冰飘花手镯", "t2v_prompt_zh": "把手镯摆在证书旁。"},
        {"id": "e", "title": "满绿手镯", "t2v_prompt_zh": "满绿高冰正圈翡翠手镯。"},
    ]
    for row in rows:
        row.update(file=row["id"] + ".png", category="macro_single")
        (tmp_path / row["file"]).write_bytes(b"fixture")
    (tmp_path / "index.json").write_text(json.dumps({"images": rows}))
    notes = tmp_path / "storyboard_prompts.json"
    notes.write_text(json.dumps({"prompts": rows}))
    for text, expected in (("这只高冰的还泛着柔光", {"c", "e"}), ("高冰飘花", {"c"}), ("高冰滿綠", {"e"})):
        params = dict(count=3, copywriting=text, focus_category="手鐲", seed=3)
        picked = select_showcase_ref_images_200(ref_dir=tmp_path, **params)
        shots = library.select_showcase_shots(library_path=notes, record_usage=False, **params)
        assert {p["id"] for p in picked} == {p["id"] for p in shots} == expected
    assert not library.needs_high_ice_bangle("看高冰吊坠和手镯的搭配")
    assert not library.needs_high_ice_bangle("这只手镯不是高冰。")


def test_street_bangle_trays_and_photo_spread_in_a_new_storyboard():
    profile = assets.get_region_profile("tw")
    raw = """【逐镜分镜】
镜头 1（0–3 秒）：台北101前，花花抬腕看表，朋友在旁微笑。
花花画外音：「等朋友时我看了眼手表。」
镜头 2（3–7 秒）：展厅远景，切到绒格里的翡翠手镯近景。
花花画外音：「这排手镯真漂亮。」
镜头 3（7–10 秒）：花花在柜台前展示摊开的翡翠画册。
花花画外音：「想看画册就留言。」
镜头 4（10–11 秒）：花花微笑。
无台词"""
    copy = "等朋友时我看了眼手表。这排手镯真漂亮。想看画册就留言。"
    bound = assets.bind_bangle_demo(raw, copy)
    prompt = assets.complete_stage2_storyboard_voice(bound, profile, is_three_ref=False)
    assert BANGLE_WRISTS in prompt and BANGLE_FORM in prompt
    assert prompt.count(BANGLE_TRAY) == 1 and "一至三只" not in prompt and "一格一只" not in prompt
    assert "各自连续一周" in prompt and "相邻镯子之间露出一线绒面" in prompt
    assert "沿盘面缓慢平移" in prompt and "每只镯子的形状、位置、色带和彼此间距保持不变" in prompt
    assert not assets.wrist_accessory_issue(prompt)
    assert "台北101前，花花手臂自然放松" in prompt
    assert "抬腕看表" not in prompt and "左手若戴表" not in prompt
    assert "花花画外音：「等朋友时我看了眼手表。」" in prompt
    assert prompt.count(CATALOG_SPREAD) == 1
    assert "左页一张完整翡翠实物照" in prompt and "右页也一张完整翡翠实物照" in prompt
    assert not assets.validate_shot_dialogue(prompt, copy)
    assert not assets.storyboard_time_issue(prompt, 11)
    assert assets.complete_stage2_storyboard_voice(prompt, profile, is_three_ref=False) == prompt
    assert not library.skip_automatic_reference({"title": "远景多排手镯", "t2v_prompt_zh": "不叠放，手腕无手表。"})


@pytest.mark.parametrize("visual", [
    "花花迎镜说话。",
    "花花展示平板上的电子图册。",
    "不拍画册，花花在柜前微笑。",
])
def test_catalogue_in_voice_or_digital_catalogue_does_not_add_a_paper_book(visual):
    raw = f"【逐镜分镜】\n镜头 1（0–4 秒）：{visual}\n花花同步对白：「想看图册就留言。」\n镜头 2（4–5 秒）：微笑。\n无台词"
    final = assets.complete_stage2_storyboard_voice(raw, assets.get_region_profile("tw"), is_three_ref=False)
    assert CATALOG_SPREAD not in final and "想看图册就留言。" in final


def test_visual_guide_converts_legacy_actions_without_rewriting_speech():
    original = "街上低頭看手錶 → 展柜挑货 → 递出画册，纯色无字封底朝向镜头"
    guide = visual_guidance(original)
    assert visual_guidance("翻开图册，左页翡翠全貌，右页同件细节") == CATALOG_SPREAD
    assert "看手錶" not in guide and "封底" not in guide and "展柜挑货" in guide
    assert CATALOG_SPREAD in guide
    assert visual_guidance("平板展示电子图册，滑动翻页") == "平板展示电子图册，滑动翻页"
    assert visual_guidance("花花低头看表面光泽") == "花花低头看表面光泽"


def test_separate_watch_and_bangle_can_be_referenced_together():
    safe = {"title": "花花右手戴表，左腕戴一只翡翠手镯"}
    assert not library.skip_automatic_reference(safe)
    assert library.skip_automatic_reference(safe, bangle_hand="右")
    assert library.skip_automatic_reference({"title": "右腕戴着手表和手镯"})
    assert library.skip_automatic_reference({"title": "左手戴表，右手戴镯"})


def test_guest_hand_does_not_change_huahuas_wrist():
    assert bangle_wrist("顾客把手镯戴在右手。") == "左"
    assert bangle_wrist("花花右腕戴着手表，左腕戴镯。") == "左"
    assert bangle_wrist("手镯戴在右手。") == "右"
    assert bangle_wrist("把手表拿掉换成手镯。") == "右"


@pytest.mark.parametrize("visual", [
    "花花右腕戴着手表和一只翡翠手镯。",
    "手镯和手表都戴在右腕，彼此有间隔。",
    "顧客手錶和翡翠手鐲疊戴。",
    "花花在戴表的右腕上套了一只翡翠手镯。",
    "手镯与表带融合成一件饰品。",
    "右腕戴表，右腕又套上手镯。",
])
def test_same_wrist_and_fusion_are_blocked_before_production(visual):
    story = f"【逐镜分镜】\n镜头 1：展厅近景。\n花花画外音：「我来挑手镯。」\n镜头 2：{visual}\n无台词"
    issue = assets.showroom_fact_issue({"video_prompt": story}, assets.get_region_profile("tw"))
    assert issue and "镜头 2" in issue and "不能同腕或融合" in issue


@pytest.mark.parametrize("visual", [
    "右腕戴手表，左腕只戴翡翠手镯。",
    "摘下手表后，同一只手腕再戴手镯。",
    "顾客右腕戴表，花花右腕戴翡翠手镯。",
    "禁止手表和手镯戴在一起。手镯与手表不能融合。",
    "近景俯拍整盘密排的手镯，镜头沿盘面平移。",
])
def test_wrist_guard_allows_separate_items_and_does_not_scan_dialogue(visual):
    prompt = f"【逐镜分镜】\n镜头 1：{visual}\n花花画外音：「手镯和手表戴在一起会磕碰。」"
    assert assets.wrist_accessory_issue(prompt) is None


def test_bangle_and_cabochon_ring_separation_guard():
    from showroom_copy.wording import BANGLE_SEPARATION

    mixed = (
        "【逐镜分镜】\n"
        "镜头 1（0.0–3.0 秒）：切至@图片3展厅浅色检视托盘近景微距，静置刚才试戴的同一只阳绿翡翠手镯与同色阳绿蛋面戒。\n"
        "花花画外音：「都是缅甸天然翡翠。」"
    )
    issue = assets.mixed_bangle_cabochon_tray_issue(mixed)
    assert issue and "镜头 1" in issue and "融合变形" in issue

    # Wearing on hand/wrist and catalog spreads remain allowed
    wearing = (
        "【逐镜分镜】\n"
        "镜头 1（0.0–3.0 秒）：切至@图片3展厅柜前上手叠戴微距特写，左腕只戴阳绿翡翠手镯，左手无名指佩戴阳绿蛋面戒。\n"
        "花花画外音：「上手试戴显白。」\n"
        "镜头 2（3.0–6.0 秒）：展厅台面俯拍特写，摊开的翡翠图册左页手镯、右页绿蛋面戒指。\n"
        "花花画外音：「留言领图册。」"
    )
    assert assets.mixed_bangle_cabochon_tray_issue(wearing) is None

    bound = assets.bind_bangle_demo(wearing, "阳绿手镯配同色蛋面戒显白。")
    assert BANGLE_SEPARATION in bound and "通体纯玉无金属" in bound


def test_storyboard_conciseness_and_storefront_order_guard():
    # Overlong setup (like gemini-helium's 800-1100 char setups) is rejected
    long_setup = "设定。" * 240 + "\n【逐镜分镜】\n镜头 1（0.0–4.0 秒）：展厅近景。\n花花画外音：「挑翡翠。」"
    issue = assets.storyboard_conciseness_issue(long_setup)
    assert issue and "setup 全片设定过长" in issue

    # Overlong per-shot visual is rejected
    long_shot = "【逐镜分镜】\n镜头 1（0.0–4.0 秒）：" + "画面细节。" * 50 + "\n花花画外音：「挑翡翠。」"
    issue = assets.storyboard_conciseness_issue(long_shot)
    assert issue and "画面描述过于冗长" in issue

    # Outdoor storefront after indoor showroom shot is rejected
    jumped = (
        "全片设定简洁。\n【逐镜分镜】\n"
        "镜头 1（0.0–4.0 秒）：硬切至 @图片3 展厅室内挑货。\n花花画外音：「展厅挑货。」\n"
        "镜头 2（4.0–8.0 秒）：硬切至 @图片2 门头外立面。\n花花画外音：「拾花集珠宝。」"
    )
    issue = assets.storyboard_conciseness_issue(jumped)
    assert issue and "室内展厅镜头之后又切回室外门头" in issue

    # Concise, properly ordered storyboard passes
    clean = (
        "9:16 竖屏实拍，总时长 8 秒。\n【逐镜分镜】\n"
        "镜头 1（0.0–4.0 秒）：@图片2 门头外立面中景微推。\n花花画外音：「来到拾花集珠宝。」\n"
        "镜头 2（4.0–8.0 秒）：硬切至 @图片3 展厅室内，花花微笑展示手镯。\n花花同步对白：「自然光下看底子和通透。」"
    )
    assert assets.storyboard_conciseness_issue(clean) is None
