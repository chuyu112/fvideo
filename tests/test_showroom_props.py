"""Offline checks for merchandise, printed props and reusable visual guidance."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from showroom_copy.wording import CERTIFICATE_REF, PRODUCT_INSPECTION, STORYBOARD_GUIDELINES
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
    assert "不拍证书正面" in prompt and "纯色无字封底" in prompt
    assert "门头和展厅已有的招牌" in prompt and "只露无字的满版翡翠照片" in prompt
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
                assert "无字" in guidance, row["id"]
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
    ]
    for row in rows:
        row.update(file=row["id"] + ".png", category="macro_single")
        (tmp_path / row["file"]).write_bytes(b"fixture")
    (tmp_path / "index.json").write_text(json.dumps({"images": rows}))
    notes = tmp_path / "storyboard_prompts.json"
    notes.write_text(json.dumps({"prompts": rows}))
    assert len(load_showcase_reference_200(tmp_path)) == len(library.load_showcase_prompt_library(notes)["prompts"]) == 3
    images = select_showcase_ref_images_200(ref_dir=tmp_path, copywriting="手镯", count=3)
    shots = library.select_showcase_shots(library_path=notes, count=3, record_usage=False)
    assert [it["id"] for it in images] == [it["id"] for it in shots] == ["c"]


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
