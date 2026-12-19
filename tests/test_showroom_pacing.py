"""Ordinary speech budgets, independent of generation and media providers."""
import pytest

from server.studio_api import _edited_duration
from showroom_copy.pacing import spoken_limit, spoken_range
from showroom_copy.wording import pronunciation_issue
from workflows import shihuaji_assets as assets


@pytest.mark.parametrize("seconds, target", [(15, (71, 75)), (20, (96, 100)), (25, (121, 125)), (30, (146, 150))])
def test_spoken_targets(seconds, target):
    assert spoken_range(seconds) == target
    assert spoken_limit(seconds) == target[1]


def test_auto_duration_and_fixed_limit_include_closing(tmp_path):
    profile = assets.get_region_profile("台湾")
    slogan = "拾花集珠寶，拾花集裡，拾美好。"
    def line(n):
        return "字" * (n - 12) + " ！" + slogan

    assert assets.estimate_copywriting_duration_sec(line(100)) == 20
    assert assets.estimate_copywriting_duration_sec(line(122)) == 25
    assert _edited_duration({"copywriting": line(74), "skeleton_snapshot": {"fast_15s": True}}, 15, 30) == 15
    assert _edited_duration({"copywriting": line(74)}, 15, 15) == 15
    assert not assets.speech_capacity_issue({"copywriting": line(125)}, 25)
    assert "最多 125" in assets.speech_capacity_issue({"copywriting": line(126)}, 25)
    issues = assets.validate_sop_item({"copywriting": line(126)}, 1, profile, 25, auto_duration=True, max_duration=30)
    assert any("最多 125" in e for e in issues)
    library = assets.load_skeleton_library(tmp_path)
    prompt = assets.build_stage1_copywriter_prompt(
        profile=profile, skeleton=library["skeletons"][0], library_meta=library, duration=25, auto_duration=False)
    assert "125 个发声字" in prompt and "每秒 5 字" in prompt


def test_adviser_cannot_take_over_a_tray_handoff_or_product_closeup():
    old = """【逐镜分镜】
镜头 1（0.0–2.5 秒）：顾问与花花同框，顾问递盘。花花画外音，画面中无人开口。
花花画外音：「顾问按手围预算拿货盘，」
镜头 2（2.5–7.0 秒）：手部特写。顾问掌心托起平安扣。花花画外音，画面中无人开口。
花花画外音：「再配一枚平安扣。」
镜头 3（7.0–8.0 秒）：闭唇微笑。
无台词"""
    p = assets.get_region_profile("vn")
    new = assets.complete_stage2_storyboard_voice(old, p, is_three_ref=False)
    handoff = new.split("镜头 1")[1].split("镜头 2")[0]
    assert "花花同步对白" in handoff and "闭唇" in handoff and "无人开口" not in handoff
    assert "花花画外音：「再配一枚平安扣。」" in new and new.count("píng ān kòu") == 1
    assert assets.complete_stage2_storyboard_voice(new, p, is_three_ref=False) == new
    assert not assets.validate_shot_dialogue(new, "顾问按手围预算拿货盘，再配一枚平安扣。")
    assert "píng ān" not in assets.ensure_mandarin_voice(old, assets.get_region_profile("hk"))
    assert "píng ān" not in assets.ensure_mandarin_voice(old.replace("再配一枚平安扣", "看看手镯"), p)
    assert assets.huahua_speaker_issue("", old.replace("顾问递盘", "顾问讲解种水"))


def test_overcrowded_certificate_gets_more_time_without_touching_words():
    line = "件件缅甸天然翡翠，附权威鉴定证书。"
    assert pronunciation_issue(line)
    assert pronunciation_issue("櫃台就幾件沒法比。")
    assert not pronunciation_issue("這是緬甸天然翡翠。每件都附有權威鑑定證書。")
    prompt = f"""【逐镜分镜】
镜头 1（0.0–5.5 秒）：柜前。花花说话。
花花同步对白：「手镯和吊坠放在一起看，」
镜头 2（5.5–8.0 秒）：鉴定台。
花花画外音：「{line}」
镜头 3（8.0–9.0 秒）：闭唇定格。
无台词"""
    paced = assets.pace_spoken_shots(prompt, 9)
    assert not assets.storyboard_time_issue(paced, 9)
    assert not assets.validate_shot_dialogue(paced, "手镯和吊坠放在一起看，" + line)
    shots = list(assets._SHOT_HEADING_RE.finditer(paced))
    assert float(shots[1]["end"]) - float(shots[1]["start"]) >= 3.5
    assert float(shots[-1]["end"]) == 9 and len(shots) == 2
    assert assets.pace_spoken_shots(paced, 9) == paced
    # Non-5x spoken counts must still produce clean 0.1s timestamps (never 3-decimal ms like 3.832).
    import re
    for s in shots:
        assert not re.search(r"\.\d{2,}", f"{s['start']}–{s['end']}"), f"{s['start']}–{s['end']}"


def test_japan_blessing_keeps_full_dialogue_and_reading_separate():
    jp = assets.get_region_profile("jp")
    line = "这只黄翡葫芦，祝你福禄双全。"
    source = f"【逐镜分镜】\n镜头 1（0–3 秒）：葫芦特写。\n花花画外音：「{line}」"
    guided = assets.ensure_mandarin_voice(source, jp)
    assert guided.count("fú lù shuāng quán") == 1 and guided.endswith(source)
    assert assets.ensure_mandarin_voice(guided, jp) == guided
    assert "shuāng" not in assets.ensure_mandarin_voice(guided.replace(line, "这只葫芦。"), jp)


def test_26_seconds_limits_speech_to_130_including_slogan():
    for n in (125, 130, 131):
        words = "字" * (n - 12) + "拾花集珠宝，拾花集里，拾美好。"
        item = {"copywriting": words}
        prompt = f"""【逐镜分镜】
镜头 1（0.0–25.0 秒）：展厅。
花花画外音：「{words}」
镜头 2（25.0–26.0 秒）：闭唇微笑。
无台词"""
        if n <= 130:
            assert not assets.speech_capacity_issue(item, 26)
            retimed = assets.pace_spoken_shots(prompt, 26)
            assert "0.0–26.0" in retimed
            assert "定格" not in retimed and words in retimed
        else:
            assert "最多 130" in assets.speech_capacity_issue(item, 26)
            with pytest.raises(ValueError):
                assets.pace_spoken_shots(prompt, 26)


def test_friend_walk_keeps_the_only_voice_and_the_timing():
    old = """【逐镜分镜】
镜头 1（0.0–4.135 秒）：平视中景轻跟两位相约购物的华人行人并肩走过斑马线。花花画外音，画面中无人开口。
花花画外音：「多虧懂行的朋友帶路。」
镜头 2（4.135–7.5 秒）：花花与顾问并肩走向柜台。
花花同步对白：「再看这一件。」
镜头 3（7.5–8.5 秒）：闭唇微笑。
无台词"""
    new = assets.bind_friend_walk(old)
    assert "@图片1花花和闺蜜" in new and "相约购物的华人行人" not in new
    assert "花花回看她" in new and "短暂对视" in new and "闺蜜全程闭唇无声" in new
    assert new[new.index("花花画外音：「"):] == old[old.index("花花画外音：「"):]
    assert assets.bind_friend_walk(new) == new
    assert not assets.huahua_speaker_issue("", new)
    unrelated = old.replace("多虧懂行的朋友帶路", "這一款我特別喜歡")
    assert assets.bind_friend_walk(unrelated) == unrelated
    solo = old.replace("两位相约购物的华人行人并肩", "花花独自").replace("画面中无人开口", "语气像跟朋友聊天")
    assert assets.bind_friend_walk(solo) == solo
