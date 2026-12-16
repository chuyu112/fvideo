"""Offline regression tests for the US private-showroom ad in Studio."""

import pytest

from workflows import shihuaji_assets as assets

_SCREENSHOT = (
    "在美国赴晚宴，刚下车就得从领口里捞翡翠吊坠，多尴尬呀！"
    "在展厅试戴，我把链子调短一点，让这颗满绿蛋面刚好落在锁骨下方。"
    "留言「翡翠」，发你画册。拾花集珠宝，拾花集里，拾美好。"
)
_GALA = (
    "美国的慈善晚宴上，满绿翡翠和高冰翡翠哪一种更压得住场？"
    "来拾花集私享展厅，同预算的两款可以并排试戴。"
    "留言「晚宴」，发你晚宴款画册。拾花集珠宝，拾花集里，拾美好。"
)


def _review(copy, **metadata):
    return assets.copy_issues(
        {"copywriting": copy, **metadata}, assets.get_region_profile("美国"),
        role_mode="host", max_duration=15,
    )


@pytest.mark.parametrize("copy", [
    _SCREENSHOT,
    (
        "在美国出席慈善晚宴，翡翠项链老是藏进领口里怎么办？"
        "我在展厅把链扣往前挪一格，这下抬手也不怕吊坠跑偏。"
        "留言「翡翠」，发你画册。拾花集珠宝，拾花集里，拾美好。"
    ),
    (
        "在美國出席慈善晚宴，翡翠項鍊老是藏進領口裡怎麼辦？"
        "我在展廳把鍊扣往前挪一格，這下抬手也不怕吊墜跑偏。"
        "留言「翡翠」，發你畫冊。拾花集珠寶，拾花集裡，拾美好。"
    ),
], ids=["reported-us-ad", "reworded", "traditional"])
def test_s10_rejects_chain_adjustment_even_with_a_gala_and_album(copy):
    assert _review(copy, skeleton_id="S10")


def test_s10_reviews_the_actual_spoken_opening_after_an_edit():
    # A prior, better hook kept by the editor must not hide a weak spoken opening.
    assert _review(_SCREENSHOT, skeleton_id="S10", hook=assets.first_sentence(_GALA))


def test_s10_accepts_a_real_choice_with_an_in_store_comparison():
    assert not _review(_GALA, skeleton_id="S10")


@pytest.mark.parametrize(("copy", "reason"), [
    (_GALA.replace("美国的慈善晚宴", "美国的晚宴"), "当地场合"),
    (_GALA.replace("同预算的两款可以并排试戴", "我把链条调短了一点"), "为什么来拾花集"),
    (_GALA.replace("留言「晚宴」，发你晚宴款画册", "留言「翡翠」，发你画册"), "画册"),
])
def test_us_s10_does_not_let_one_good_line_excuse_the_rest(copy, reason):
    assert any(reason in issue for issue in _review(copy, skeleton_snapshot={"id": "S10"}))


def test_private_show_can_use_sourcing_and_a_different_occasion():
    copy = (
        "在美国跨州参加女儿的婚礼，同样的预算能选到什么翡翠？"
        "拾花集源头直营，出发前就能先挑几款。留言婚礼看妈妈款画册。拾花集珠宝，拾花集里，拾美好。"
    )
    assert not _review(copy, skeleton_id="S10")
    assert not _review(_SCREENSHOT, skeleton_id="S10", skeleton_snapshot={"jadeReference": {"id": "ref"}})


@pytest.mark.parametrize("metadata", [{}, {"skeleton_id": "S09"}])
def test_a_regular_try_on_tip_does_not_need_a_private_showroom_pitch(metadata):
    copy = (
        "在美国挑翡翠吊坠，试戴时别忘了先看它落在什么位置。"
        "我把链子缩短一点，吊坠刚好落在锁骨下方。"
        "留言「翡翠」，发你画册。拾花集珠宝，拾花集里，拾美好。"
    )
    assert not _review(copy, **metadata)


def test_us_s10_short_writer_receives_local_scene_and_store_advantages(tmp_path):
    library = assets.load_skeleton_library(tmp_path)
    template = next(s for s in library["skeletons"] if s["id"] == "S10")
    prompt = assets.build_stage1_copywriter_prompt(
        profile=assets.get_region_profile("美国"), skeleton=template, library_meta=library,
        duration=15, auto_duration=False, opening_shot={"id": "street_landmark"},
        showroom_elements=[{"name": "实物展示", "copy_hint": "顾问陪同"}],
    )
    assert any(scene in prompt for scene in ("慈善晚宴", "筹款晚宴"))
    assert "源头直营" in prompt
    assert any(stock in prompt for stock in ("几万件", "近千款"))
    assert "日常动作和挑翡翠" not in prompt and "口播不必每条都写展厅" not in prompt
    assert "画册里能继续比较" in prompt
    assert "本条可选的" not in prompt
