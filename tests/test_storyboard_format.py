"""Compatibility of the GPT shot list, edited text, and Studio's existing review gates."""
from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator

from server.studio_api import sync_prompt_voiceover_inplace
from showroom_copy.wording import simplified_speech, simplify_prompt_speech
from workflows import shihuaji_assets as assets
from workflows.storyboard_format import STORYBOARD_SCHEMA, normalize_storyboard, render_storyboard

FIRST = "越南的姐妹挑翡翠手镯，把这两只并排一比就知道哪只更透了。"
VISUAL = "花花在 @图片2 门头前开口，3秒硬切到 @图片3 展厅内。"


def staged():
    return {
        "setup": "@图片1 花花，@图片2 门头，@图片3 展厅。",
        "shots": [
            dict(end_sec=5, visual=VISUAL, voice="花花同步对白", speech=FIRST),
            dict(end_sec=6, visual="闭唇微笑。", voice="无台词", speech=""),
        ],
    }


def test_format_structured_response_and_preserve_timing_and_copy():
    data = staged()
    validator = Draft202012Validator(STORYBOARD_SCHEMA)
    validator.validate({"video_prompt": data})
    canonical = render_storyboard(data)
    assert canonical == render_storyboard(json.dumps(data, ensure_ascii=False))
    assert canonical == normalize_storyboard(canonical)
    assert canonical.endswith("镜头 2（5.0–6.0 秒）：闭唇微笑。\n无台词")
    assert canonical.count(FIRST) == 1 and VISUAL in canonical
    assert not assets.validate_shot_dialogue(canonical, FIRST, keep_opening=True)
    assert not assets.storyboard_time_issue(canonical, 6)
    assert not assets.storefront_scene_issue(canonical)


def test_shared_cut_rounded_once_and_silence_explicit():
    value = staged()
    value["shots"][0]["end_sec"] = 4.66666666667
    value["shots"][1]["speech"] = "無台詞。"
    text = render_storyboard(value, duration=6)
    assert text.count("4.667") == 2 and not assets.storyboard_time_issue(text, 6)
    assert not assets.validate_shot_dialogue(text, FIRST)
    value["shots"][1]["end_sec"] = 4.666667
    with pytest.raises(ValueError, match="要比上一镜晚"):
        render_storyboard(value)
    del value["shots"][1]["end_sec"]
    with pytest.raises(ValueError, match="分镜字段不完整"):
        render_storyboard(value)


@pytest.mark.parametrize("heading", [
    "镜头 1（0–5 秒）\n画面：", "镜头 1（0–5 秒）：\n", "镜头 1：0–5 秒，",
    "鏡頭一｜0.0–5.0 秒｜", "镜头 1（0.0–5.0 秒｜门头迎镜）：", "【镜头01】0–5秒：",
    "第1镜（0至5秒）\n", "### **镜头 1（0–5s）**：", "镜头1（0.0–5.0） ",
    "镜头1（00:00–00:05）：", "镜头1（00:00.0–00:05.0）：",
    "说明：全片保持同一自然光。\n镜头 1（0–5 秒）：",
])
def test_layout_variants_still_pass_every_check_and_can_be_edited(heading):
    raw = (f"**【逐鏡分鏡】**\r\n{heading}{VISUAL}\n花花（同步對白）：{FIRST}\r\n"
           "鏡頭二｜5–6 秒｜定格。\r\n無台詞。")
    canonical = render_storyboard(raw)
    assert canonical == normalize_storyboard(canonical)
    assert VISUAL in canonical and FIRST in canonical
    if "说明" in raw:
        assert "全片保持同一自然光" in canonical
    assert not assets.validate_shot_dialogue(raw, FIRST, keep_opening=True)
    assert not assets.storyboard_time_issue(raw, 6)
    assert not assets.storefront_scene_issue(raw)
    revised = FIRST.replace("并排", "摆在一起")
    after, ok = sync_prompt_voiceover_inplace(raw, {"copywriting": FIRST, "duration": 6},
                                               {"copywriting": revised, "duration": 7})
    assert ok and revised in after and FIRST not in after
    assert not assets.storyboard_time_issue(after, 7)
    assert "@图片2 门头" in after and "@图片3 展厅" in after


def test_numbered_and_time_only_layouts():
    raw = f"【逐镜分镜】\n0–5秒｜{VISUAL}花花画外音：「{FIRST}」\n5–6秒｜定格。无台词"
    assert not assets.validate_shot_dialogue(raw, FIRST, keep_opening=True)
    assert not assets.storyboard_time_issue(raw, 6)
    assert assets.storyboard_time_issue(raw.replace("0–5秒", "0–4秒"), 6)
    implicit = f"镜头1：{VISUAL}\n花花画外音：\n「{FIRST}」\n镜头2：定格。\n无台词"
    assert not assets.validate_shot_dialogue(render_storyboard(implicit), FIRST)
    assert normalize_storyboard(implicit) == implicit  # Do not reinterpret unrelated saved text.


def test_no_hidden_or_misordered_shots_or_voices():
    prompt = render_storyboard(staged())
    for bad in [
        prompt.replace("镜头 2", "镜头 1"), prompt.replace("镜头 1", "镜头 3"),
        prompt.replace("花花同步对白", "花花画外音：额外台词\n花花同步对白"),
        prompt.replace(FIRST, FIRST[4:]), prompt.replace("无台词", "花花画外音：「结尾多说」"),
        prompt + "\n镜头三（6–8秒）\n花花画外音：不属于定稿。",
        prompt.replace(VISUAL, ""), prompt.replace("花花同步对白", "顾问同步对白"),
        prompt.replace("【逐镜分镜】", "【逐镜分镜】\n花花画外音：「别漏这句。」"),
    ]:
        assert assets.validate_shot_dialogue(bad, FIRST, keep_opening=True), bad
    assert assets.storyboard_time_issue(prompt.replace("（0.0–5.0 秒）：", "：0–3秒，"), 6)
    gap = prompt.replace("0.0–5.0 秒", "00:00–00:03").replace("5.0–6.0 秒", "00:05–00:06")
    assert assets.storyboard_time_issue(gap, 6)
    facade = prompt.replace("镜头 1（0.0–5.0 秒）：", "**镜头 1（0.0–5.0 秒）**\n画面：")
    assert assets.storefront_scene_issue(facade.replace(VISUAL, "花花站在门头前，身边摆好展柜。"))
    assert assets.huahua_speaker_issue(FIRST, facade.replace(VISUAL, "顾问和花花一起出镜。")) is None


@pytest.mark.parametrize("visual", [
    "华人销售开口介绍，花花在旁边听。",
    "三人同框，顧問跟讀花花的台詞。",
    "花花递盘，顾客同步对白：「这一只。」",
])
def test_visible_co_stars_cannot_take_over_huahuas_voice(visual):
    data = staged()
    data["shots"][0]["visual"] = visual
    assert "镜头 1" in assets.huahua_speaker_issue(FIRST, render_storyboard(data))
    assert assets.huahua_speaker_issue("华人销售：您试试这只。")


def test_retelling_and_silent_reactions_do_not_add_another_speaker():
    data = staged()
    spoken = "我问销售：能再试试旁边那只吗？"
    data["shots"][0].update(
        visual="花花和华人销售正面同框。销售微笑点头，顾客不说话，禁止配角跟读。",
        speech=spoken,
    )
    assert not assets.huahua_speaker_issue(spoken, render_storyboard(data))


@pytest.mark.parametrize("change", [
    dict(visual=" "), dict(visual="镜头2：错误分镜"), dict(end_sec=-1), dict(voice="无台词"), dict(speech=""),
])
def test_malformed_shot_is_not_silently_filled(change):
    data = staged()
    data["shots"][0].update(change)
    with pytest.raises(ValueError):
        render_storyboard(data)


@pytest.mark.parametrize(("words", "visual", "hand"), [
    ("我挑的这只翡翠手镯更透，还显白耶！", "花花抬起戴表的右手，画面内只有花花的脸。", "左"),
    ("右手试戴翡翠手镯后非常显白。", "花花轻轻举起手腕。", "右"),
    ("我把手表拿掉，换成这只翡翠手镯后真显白。", "花花抬腕看向镜头。", "右"),
    ("我把這只翡翠手鐲戴在右手，妳看是不是更顯白？", "花花迎鏡。", "右"),
    ("这只手镯很显白。", "花花右腕已戴好一只完整的纯玉手镯。", "右"),
    ("右手戴着手表，左手这只手镯真衬手。", "花花抬起左手。", "左"),
    ("我把这只翡翠手镯戴在左手上，戴起来特别显白。", "花花左腕已经戴好手镯。", "左"),
    ("我把這只翡翠手鐲戴在左手，妳看是不是更顯白？", "花花迎鏡。", "左"),
    ("台湾的姐姐问我戴上这只翡翠手镯到底有多显白。", "花花在展厅迎镜。", "左"),
    ("這只翡翠手鐲上班戴剛好。", "花花在柜台微笑。", "左"),
])
def test_gesture_matches_the_spoken_effect(words, visual, hand):
    value = staged()
    value["shots"][0].update(visual=visual, voice="花花画外音", speech=words)
    prompt = assets.bind_bangle_demo(render_storyboard(value), words)
    shots = prompt.partition("【逐镜分镜】")[2]
    if hand == "左":
        assert "右腕保留手表，左腕只戴一只完整的纯玉手镯" in prompt
        assert "摘下右腕的手表" not in prompt
    else:
        assert "右腕只戴一只完整的纯玉手镯，左腕光腕" in prompt
        assert "右腕保留手表" not in prompt
    other = "右" if hand == "左" else "左"
    assert f"{hand}腕停在同侧锁骨下方的胸前" in shots
    assert f"{other}手和{other}腕留在画外" in shots and "手指松弛" in shots
    assert "抬起戴表" not in shots and "只有花花的脸" not in shots
    assert "镯身前弧清晰入镜，后弧被手腕自然遮挡" in shots and f"花花同步对白：「{words}」" in shots
    assert not assets.validate_shot_dialogue(prompt, words, keep_opening=True)
    assert not assets.storyboard_time_issue(prompt, 6)
    assert assets.bind_bangle_demo(prompt, words) == prompt


def test_guest_remains_the_wearer_across_cuts():
    value = staged()
    value["shots"][:1] = [
        dict(end_sec=3, visual="只拍女客试戴的手腕特写。", voice="花花画外音", speech="她试戴翡翠手镯后很显白。"),
        dict(end_sec=5, visual="花花指向同一只手镯。", voice="花花画外音", speech="右手更显白。"),
    ]
    raw = render_storyboard(value)
    updated = assets.bind_bangle_demo(raw, "她试戴翡翠手镯后很显白。右手更显白。")
    assert updated.partition("【逐镜分镜】")[2] == raw.partition("【逐镜分镜】")[2]
    assert assets.bind_bangle_demo(raw, "这只吊坠很显白。") == raw
    assert assets.bind_bangle_demo(raw, "这只翡翠戒指衬手。") == raw


def test_saved_try_on_pose_is_updated_without_rewriting_dialogue_or_product_cuts():
    words = "我看上這只手鐲，清透又秀氣，上班戴剛好。每件都附鑑定證書。拾花集珠寶。"
    raw = """【试戴连续性】花花右腕保留手表，左腕戴手镯。她抬腕迎镜说话。
【读音指导，不念提示】shǒuzhuó
【逐镜分镜】
镜头 1（0–2 秒）：花花画外音，单件特写，@图片4手镯平放在黑绒盘上。
花花画外音：「我看上這只手鐲，」
镜头 2（2–5 秒）：@1花花已戴好@图片4手镯。花花本人右腕保留手表，左腕只戴这一只。她轻抬左腕靠近脸侧迎镜说话。
花花同步对白：「清透又秀氣，上班戴剛好。」
镜头 3（5–7 秒）：腕部微距，@1花花右腕保留手表，左腕戴@图片4手镯。
花花画外音：「每件都附鑑定證書。」
镜头 4（7–9 秒）：@1花花左腕戴@图片4手镯，双手自然轻叠。
花花同步对白：「拾花集珠寶。」
镜头 5（9–10 秒）：闭唇微笑。
无台词"""
    updated = assets.bind_bangle_demo(raw, words)
    assert updated.count("【试戴连续性】") == 1
    assert "【读音指导，不念提示】shǒuzhuó" in updated
    shots = updated.partition("【逐镜分镜】")[2]
    assert shots.count("@图片4") == 4 and "单件特写，@图片4手镯平放在黑绒盘上。" in shots
    assert "脸侧" not in shots and "手表" not in shots and "双手自然轻叠" not in shots
    assert shots.count("左腕停在同侧锁骨下方的胸前") == 1
    assert "只拍花花戴镯的左腕。" in shots and "双臂自然分开垂在身侧" in shots
    assert [v[0] for v in assets._SHOT_SPEECH_RE.finditer(raw)] == [v[0] for v in assets._SHOT_SPEECH_RE.finditer(updated)]
    assert not assets.validate_shot_dialogue(updated, words)
    assert not assets.storyboard_time_issue(updated, 10)
    assert not assets.wrist_accessory_issue(updated)
    assert assets.bind_bangle_demo(updated, words) == updated


def test_product_and_customer_stay_in_voiceover_then_host_shows_right_wrist():
    raw = """【逐镜分镜】
镜头 1（0–2 秒）：花花画外音，手镯微距，整圈平放在托盘。
花花画外音：「我戴上這只手鐲很顯白。」
镜头 2（2–4 秒）：花花看着顾客试戴，顾客双手自然轻叠。
花花画外音：「她上班戴剛好。」
镜头 3（4–7 秒）：花花已戴好手镯，抬起戴着翡翠手镯的右腕至脸侧。
花花同步对白：「我把手鐲戴在右手。」
镜头 4（7–8 秒）：闭唇微笑。
无台词"""
    words = "我戴上這只手鐲很顯白。她上班戴剛好。我把手鐲戴在右手。"
    prompt = assets.bind_bangle_demo(raw, words)
    assert raw[raw.index("镜头 1"):raw.index("镜头 3")] in prompt
    assert "右腕停在同侧锁骨下方" in prompt and "左手和左腕留在画外" in prompt
    assert "至脸侧" not in prompt
    assert not assets.validate_shot_dialogue(prompt, words)


def test_visible_bangle_with_pronoun_only_in_presenters_line():
    value = staged()
    value["shots"][:1] = [
        dict(end_sec=3, visual="花花在茶席戴好绿色翡翠手镯。",
             voice="花花画外音", speech="我边喝茶边试，挑了这只更透，"),
        dict(end_sec=5, visual="花花对着镜头抬起戴着手表的左手。", voice="花花同步对白", speech="还显白耶！"),
    ]
    prompt = assets.bind_bangle_demo(render_storyboard(value), "我边喝茶边试，挑了这只更透，还显白耶！")
    assert "戴着手表的左手" not in prompt and "左腕停在同侧锁骨下方的胸前" in prompt
    assert "花花同步对白：「还显白耶！」" in prompt
    profile = assets.get_region_profile("台湾")
    final = assets.complete_stage2_storyboard_voice(prompt, profile, is_three_ref=False)
    assert "花花正脸和正在演示的动作" in final and "只露出花花的嘴部" not in final
    legacy = final.replace(assets._HUAHUA_FRAMING, "同步对白只对花花的口型，画面只露出花花的嘴部。")
    assert assets.complete_stage2_storyboard_voice(legacy, profile, is_three_ref=False) == final


@pytest.mark.parametrize(("region", "original"), [
    ("香港", "我喺香港揀咗呢隻翡翠手鐲，妳睇吓係咪幾靚呀？"),
    ("台湾", "在台灣試戴這只飄綠手鐲，妳看是不是更顯白？"),
    ("越南", "在越南挑翡翠手镯，你把这两只放一起就看懂了。"),
])
def test_spoken_characters_and_regional_prompt_script_preserve_language(region, original):
    data = staged()
    data["shots"][0].update(speech=original, visual="花花在店内，品牌招牌显示「拾花集珠宝」。")
    raw = render_storyboard(data)
    final = assets.complete_stage2_storyboard_voice(raw, assets.get_region_profile(region), is_three_ref=False)
    assert f"花花同步对白：「{original}」" in final
    assert "品牌招牌显示「拾花集珠宝」" in final
    assert ("地道香港粤语" in final) == (region == "香港")
    assert ("普通话" in final) != (region == "香港")
    assert "繁体粤语" not in final
    assert not assets.validate_shot_dialogue(final, original, keep_opening=True)
    assert assets.validate_shot_dialogue(final.replace(original, "我換了另一句。"), original)
    assert data["shots"][0]["speech"] == original


def test_legacy_spoken_text_and_nested_quotes():
    source = (
        "聲音總控：地道香港繁體粵語（廣東話）。\n花花旁白：「我發畀你。」\n花花畫外音：「妳揀咗邊隻？」\n"
        "7.0–8.5 秒「留言『畫冊』，我發給妳。」\n8.5–9.2秒｜近景。台詞「拾花集珠寶。」\n"
        "花花說到「妳看」時抬手。\n「妳看」落在亮出手鐲時。\n花花：「台灣的姐姐。」"
    )
    out = simplify_prompt_speech(source)
    assert "地道香港粤语（广东话）" in out and "繁体粤语" not in out
    assert "花花旁白：「我发畀你。」" in out and "花花画外音：「你拣咗边只？」" in out
    assert "7.0–8.5 秒「留言『画册』，我发给你。」" in out and "台词「拾花集珠宝。」" in out
    assert out.count("「你看」") == 2 and "花花：「台湾的姐姐。」" in out
    assert simplified_speech("計程車") == "计程车"  # no regional vocabulary substitution
    assert simplify_prompt_speech(out) == out


def test_hk_voice_instructions_and_quoted_copy_are_distinct():
    prompt = (
        "聲音：用地道香港粵語，以繁體中文書寫台詞。\n"
        "繁體中文旁白：「妳識唔識睇繁體字？」\n"
        "花花同步對白：「我睇得明繁體字！」\n"
        "畫面保留店招「拾花集珠寶」。"
    )
    assert simplify_prompt_speech(prompt) == (
        "声音：用地道香港粤语，以简体中文书写台词。\n"
        "简体中文旁白：「你识唔识睇繁体字？」\n"
        "花花同步对白：「我睇得明繁体字！」\n"
        "畫面保留店招「拾花集珠寶」。"
    )
