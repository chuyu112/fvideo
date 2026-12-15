"""Deterministic checks shared by the Studio writer, editor and render queue."""

import copy
import re

import pytest

from workflows import shihuaji_assets as assets
from workflows.region_agents import get_region_agent, resolve_region_id


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    return assets.load_skeleton_library(tmp_path_factory.mktemp("copy_library"))


@pytest.mark.parametrize("name", ["法国", "德国", "迪拜", "韩国", "Mauritius"])
def test_custom_markets_never_match_code_substrings(name, library):
    profile = assets.get_region_profile(name)
    assert profile.id.startswith("custom_")
    assert resolve_region_id(profile.id) == profile.id
    assert get_region_agent(profile.id).region_id not in {"us", "au"}
    prompt = assets.build_stage1_copywriter_prompt(
        profile=profile, skeleton=library["skeletons"][0], library_meta=library, duration=25,
    )
    assert f"{name}万事通 Agent" in prompt
    assert "美国万事通" not in prompt and "美元" not in prompt
    assert "custom_" not in prompt


@pytest.mark.parametrize(("alias", "code"), [
    ("澳洲", "au"), ("Australia", "au"), ("臺灣", "tw"), ("大馬", "my"), ("泰國曼谷", "th"),
    ("Hong Kong", "hk"), ("紐西蘭", "nz"), ("usa", "us"),
])
def test_market_aliases_match_writing_and_scene_agents(alias, code):
    assert assets.get_region_profile(alias).id == code
    assert get_region_agent(alias).region_id == code


def test_review_uses_full_first_sentence_and_real_role():
    tw = assets.get_region_profile("tw")
    good = "我在臺灣試戴兩只翡翠手鐲，顏色很像卻只有一只襯膚色。"
    assert not assets.copy_issues({"copywriting": good}, tw)
    assert not assets.copy_issues({"copywriting": good + "香港朋友陪我來臺灣展廳。"}, tw)
    assert not assets.copy_issues({"copywriting": good}, assets.get_region_profile("global"))
    for bad in ("我是這家店的老闆。", "展廳位於香港。", "展廳三千平米。", "微信下單。", "靠窗看貨。"):
        assert assets.copy_issues({"copywriting": good + bad}, tw, role_mode="visitor")
    wrong = good.replace("臺灣", "香港")
    assert assets.copy_issues({"copywriting": wrong, "hook": good}, tw)
    assert assets.copy_issues({"copywriting": good, "video_prompt": "新加坡展厅"}, tw)
    assert not assets.copy_issues({"copywriting": good + "項鍊剛好落在鎖骨線上。"}, tw)
    assert assets.copy_issues({"copywriting": good, "guest_copy": good,
                               "pivot_line": "？！", "spokesperson_copy": "收尾。"}, tw)
    assert assets.copy_issues({"copywriting": good * 6}, tw, max_duration=15)


def test_regional_first_sentence_is_specific_and_spoken_as_one_line():
    profile = assets.get_region_profile("tw")
    first = "在台灣逛夜市一攤接一攤，妳試過坐著挑翡翠也能一盤接一盤嗎？"
    assert not assets.copy_issues({"copywriting": first}, profile)
    weak = "台湾姐姐，翡翠难买，她来找到我"
    assert assets.copy_issues({"copywriting": weak + "。"}, profile)
    assert assets.copy_issues({"copywriting": weak + "，让我帮她挑一只翡翠手镯。"}, profile)
    for prefix in ("台湾姐姐，", "台灣姐姐看過來，", "台灣的姐妹們先別滑走，", "台灣好消息！", "今天我來跟大家介紹"):
        assert assets.copy_issues({"copywriting": prefix + first}, profile)
    a, b = first.split("，")
    prompt = (f"【逐镜分镜】\n镜头 1：夜市。\n花花画外音：「{a}，」\n"
              f"镜头 2：柜台。\n花花画外音：「{b}」\n镜头 3：定格。\n无台词")
    assert assets.validate_shot_dialogue(prompt, first, keep_opening=True)
    continuous = f"【逐镜分镜】\n镜头 1：夜市切柜台。\n花花画外音：「{first}」\n镜头 2：定格。\n无台词"
    assert not assets.validate_shot_dialogue(continuous, first, keep_opening=True)


def test_taiwan_names_the_audience_broadly_and_the_place_precisely():
    profile = assets.get_region_profile("tw")
    for place in ("台灣", "台湾信义", "台灣西門町", "台灣101", "臺灣迪化街", "台灣駁二藝術特區", "台灣逢甲夜市"):
        copy = f"在{place}挑翡翠手鐲我先把袖口放下來，才知道哪只會卡住袖子。"
        assert not assets.copy_issues({"copywriting": copy, "video_prompt": "高雄街道近景"}, profile)
    for copy in (
        "台灣姐姐找我挑翡翠手鐲時，開口就讓我把整盤最綠的那幾只全挑出去。",
        "台灣的姐姐約我去台北101吃飯時，我一抬手她就問這只翡翠手鐲哪裡買的。",
        "台灣姐姐找我買翡翠，第一個要求竟然是打字時手鐲不要敲到桌面。",
        "台灣的哥哥逛台北饒河街夜市時看中一枚翡翠戒指，想知道怎麼量戒圍。",
    ):
        assert not assets.copy_issues({"copywriting": copy}, profile)
        assert assets.sanitize_stage1_copy({"copywriting": copy}, profile)["copywriting"] == assets.simplified_speech(copy)
    for who in ("台北姐姐", "高雄哥哥", "臺中的姐姐", "台南的哥哥"):
        copy = f"{who}找我買翡翠，第一個要求竟然是手鐲不能卡在袖口。"
        assert assets.copy_issues({"copywriting": copy}, profile)


def test_fast_duration_respects_user_floor_and_reserves_one_second():
    for minimum in (14, 15, 16):
        assert assets.resolve_effective_min_duration(
            min_duration=minimum, max_duration=16, auto_duration=True, is_fast_15s=True,
        ) == minimum
    assert assets.estimate_copywriting_duration_sec("字" * 60, min_duration=15, max_duration=15) == 15
    assert assets.estimate_copywriting_duration_sec("字" * 112) == 21


def test_short_prompts_are_sized_to_the_selected_duration(library):
    original = copy.deepcopy(library)
    for profile in assets.PRESET_REGIONS:
        for sk in library["skeletons"]:
            if not sk["enabled"]:
                continue
            prompt = assets.build_stage1_copywriter_prompt(
                profile=profile, skeleton=sk, library_meta=library, duration=15, auto_duration=False,
            )
            assert "固定 15 秒" in prompt and "60–75 字" in prompt
            assert "4 段结构" not in prompt
            shot = assets.build_stage2_storyboard_prompt(
                profile=profile, skeleton=sk, model_name="Seedance 2.5", is_three_ref=False,
                ratio="9:16", showcase_refs=[],
                item={"guest_copy": "试翡翠", "pivot_line": "看颜色", "spokesperson_copy": "挑圈口", "duration": 15},
            )
            assert not re.search(r"\d+–(?:1[6-9]|[2-9]\d)s", prompt + shot)
            for stale in ("上万件", "九个最后", "几百美金起", "专柜买一件的预算", "窗边", "窗邊"):
                assert stale not in prompt + shot
    assert original == library
    for duration in (4, 6, 8):
        prompt = assets.build_stage1_copywriter_prompt(
            profile=assets.get_region_profile("sg"), skeleton=library["skeletons"][0],
            library_meta=library, duration=duration, auto_duration=False,
        )
        assert f"固定 {duration} 秒" in prompt and "60–75 字" not in prompt
        if duration < 7:
            assert "拾美好" not in prompt
            clean = assets.sanitize_stage1_copy(
                {"guest_copy": "在新加坡拾花集", "pivot_line": "我挑翡翠手镯", "spokesperson_copy": "先看底子和通透。"},
                assets.get_region_profile("sg"), add_slogan=False,
            )
            assert "拾美好" not in clean["copywriting"]


def test_prompt_does_not_reuse_retired_guidance_or_overwrite_history(library):
    old = copy.deepcopy(library["skeletons"][0])
    old["copyBlueprint"]["slot_3"] = "窗边看货"
    old["visualBlueprint"]["shotFormula"] = "展柜近景 → 站在窗邊 → 试戴戒指"
    old["visualBlueprint"]["productFocus"] = "窗光下放大手镯"
    old_elements = [{"name": "旧灯光", "copy_hint": "落地窗邊试戴", "visual_guide": "落地窗光照射手镯"}]
    history = [{"trigger": "靠窗看货"}, {"trigger": "比较厚度"}]
    profile = assets.get_region_profile("tw")
    prompt = assets.build_stage1_copywriter_prompt(
        profile=profile, skeleton=old, library_meta=library, duration=24, recent_history=history,
        showroom_elements=old_elements, batch_used_briefs=[{"opening": "到窗边逛展"}],
    )
    shot = assets.build_stage2_storyboard_prompt(
        profile=profile, skeleton=old, model_name="Seedance 2.5", is_three_ref=False, ratio="9:16",
        showcase_refs=[{"title": "窗边看手镯"}], showroom_elements=old_elements,
        showroom_beat={"id": "old", "name": "靠窗", "guide": "落地窗边试戴"},
        item={"guest_copy": "试翡翠", "pivot_line": "看颜色", "spokesperson_copy": "挑圈口", "duration": 24},
    )
    assert "窗" not in prompt + shot
    assert "展柜近景" in shot and "试戴戒指" in shot
    assert "@图片4=货品参考图" in shot
    assert "比较厚度" in prompt
    assert old["copyBlueprint"]["slot_3"] == "窗边看货"
    assert history[0]["trigger"] == "靠窗看货"


def test_shot_ranges_must_be_complete_ordered_and_continuous():
    prompt = "【逐镜分镜】\n镜头 1（0–7秒）：手镯。\n镜头 2（7–8秒）：定格。"
    assert assets.storyboard_time_issue(prompt, 8) is None
    assert assets.storyboard_time_issue(prompt, 7)
    for bad in ["6–8秒", "7.1–8秒", "7–6秒", "7–50秒"]:
        assert assets.storyboard_time_issue(prompt.replace("7–8秒", bad), 8)
    assert assets.storyboard_time_issue(prompt.replace("（7–8秒）", ""), 8)
    assert assets.storyboard_time_issue("【逐镜分镜】\n镜头 1：手镯。\n镜头 2：定格。", 8) is None
    assert assets.storyboard_time_issue("旧格式 0–25 秒。", 8) is None


@pytest.mark.parametrize("role", ["host", "visitor"])
@pytest.mark.parametrize("duration", [4, 8, 15, 28])
def test_fallback_variants_follow_slot_and_role(role, duration):
    profile = assets.get_region_profile("hk")
    jobs = [assets.build_fallback_sop_items(profile, 1, duration, "9:16", role_mode=role, variant_start=i)[0]
            for i in range(1, 6)]
    assert len({j["copywriting"] for j in jobs}) == 5
    for i, job in enumerate(jobs, start=1):
        assert job["variant"] == i
        assert job["role_mode"] == role
        assert ("主理人身份" if role == "host" else "访客身份") in job["video_prompt"]
        assert not assets.copy_issues(job, profile, max_duration=job["duration"])
        assert not assets.validate_shot_dialogue(job["video_prompt"], job["copywriting"])
        assert not assets.storyboard_time_issue(job["video_prompt"], job["duration"])


def test_jade_texture_wording_blocked_in_video_prompt():
    from showroom_copy.wording import draft_wording_issue, jade_texture_issue

    assert jade_texture_issue("柔和反光映出清透底子与内部细腻纹理，背景干净虚化。")
    assert jade_texture_issue("保留翡翠天然纹理和光泽")
    assert jade_texture_issue("镜头掠过清晰的绿花纹路")
    assert jade_texture_issue("冰透底子中的丝状绿花，保留真实反光与内部纹理")
    assert jade_texture_issue("表面无纹裂与石纹")
    assert jade_texture_issue("柔和反光映出清透底子与水头，玉质细腻温润，色韵柔和晕开。") is None
    assert jade_texture_issue("穿米白真丝连衣裙在展厅试戴手镯") is None
    assert jade_texture_issue("大理石纹理柜台与木纹展桌上的黑绒托盘") is None
    assert draft_wording_issue({"title": "翡翠手镯", "video_prompt": "拍翡翠内部细腻纹理"})
    assert draft_wording_issue({"title": "翡翠手镯", "video_prompt": "水头清透、玉质纯净细腻"}) is None
