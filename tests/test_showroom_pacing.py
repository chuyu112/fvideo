"""Ordinary speech budgets, independent of generation and media providers."""
import subprocess
import sys
from pathlib import Path

import pytest

from server.studio_api import _edited_duration
from showroom_copy.pacing import spoken_limit, spoken_range
from showroom_copy.wording import pronunciation_issue
from workflows import shihuaji_assets as assets


def test_video_lab_can_load_studio_rules_by_path(tmp_path):
    # VideoLabService launches jade_lab outside the Studio package and virtualenv.
    python = "/usr/bin/python3" if sys.platform == "darwin" else sys.executable
    rules = Path(__file__).resolve().parents[1] / "showroom_copy" / "wording.py"
    probe = """
import runpy, sys
rules = runpy.run_path(sys.argv[1])
assert rules["OPENING_LINE_RULE"]
assert "showroom_copy" not in sys.modules
limit = int(sys.argv[2])
rules["check_capacity"]("字" * limit, 15)
try:
    rules["check_capacity"]("字" * (limit + 1), 15)
except ValueError:
    pass
else:
    raise AssertionError("Video Lab missed Studio's speech limit")
"""
    subprocess.run([python, "-I", "-S", "-c", probe, str(rules), str(spoken_limit(15))],
                   cwd=tmp_path, check=True, timeout=10)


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
    from workflows.pronunciation import strip_reading_guides
    jp = assets.get_region_profile("jp")
    line = "这只黄翡葫芦，祝你福禄双全。"
    source = f"【逐镜分镜】\n镜头 1（0–3 秒）：葫芦特写。\n花花画外音：「{line}」"
    guided = assets.ensure_mandarin_voice(source, jp)
    assert guided.count("fú lù shuāng quán") == 1 and strip_reading_guides(guided).endswith(source)
    assert "（本镜读音不念：葫芦读 hú lu / 福禄双全读 fú lù shuāng quán）\n花花画外音：「这只黄翡葫芦，祝你福禄双全。」" in guided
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


def test_companion_clone_risk_rejects_friend_two_shot_and_allows_solo():
    two_shot = """【逐镜分镜】
镜头 1（0.0–4.2 秒）：斜前方双人中景跟拍 @1 花花与初次出场的华人闺蜜并肩漫步。花花开口讲解，配角只做无声反应。
花花同步对白：「全靠懂行朋友带路。」
镜头 2（4.2–8.0 秒）：切镜至 @图片3 展厅，花花单人看货。
花花同步对白：「再看这一件。」"""
    issue = assets.companion_clone_risk_issue(two_shot)
    assert issue is not None and "双胞胎" in issue
    assert assets.bind_friend_walk(two_shot) == two_shot

    solo = """【逐镜分镜】
镜头 1（0.0–4.2 秒）：阳光通透的街区实拍，@图片1 花花独自漫步边走边聊，语气像跟朋友聊天一样轻松自然。
花花同步对白：「全靠懂行朋友带路。」
镜头 2（4.2–6.0 秒）：切镜至展厅，花花与华人顾问同框，顾问在侧边闭唇递盘。
花花同步对白：「顾问按预算拿货盘。」
镜头 3（6.0–8.0 秒）：腕部微距特写，只拍华人闺蜜佩戴手镯的左腕。花花画外音，画面中无人开口。
花花画外音：「一只温润。」"""
    assert assets.companion_clone_risk_issue(solo) is None


def test_punctuation_pause_weights_and_voice_consistency_and_fragment_guards():
    # 1. Punctuation pauses allocate slightly more time to sentences with full-stop breaks (idempotent & 0.1s rounded)
    p_pause = """【逐镜分镜】
镜头 1（0.0–5.0 秒）：展厅实景，花花画外音，画面中无人开口。
花花画外音：「十个字不带句号停顿啊」
镜头 2（5.0–10.0 秒）：货盘特写，花花画外音，画面中无人开口。
花花画外音：「十个字。带两句！停顿。」"""
    paced = assets.pace_spoken_shots(p_pause, 10)
    shots = list(assets._SHOT_HEADING_RE.finditer(paced))
    d1 = float(shots[0]["end"]) - float(shots[0]["start"])
    d2 = float(shots[1]["end"]) - float(shots[1]["start"])
    assert d2 > d1 and abs((d1 + d2) - 10.0) < 0.01
    assert assets.pace_spoken_shots(paced, 10) == paced

    # 2. Voice vs visual contradictions are rejected immediately
    bad_sync_on_vo = """【逐镜分镜】
镜头 1（0.0–5.0 秒）：室外门头外景 @图片2，镜头微幅稳推。花花画外音，画面中无人开口。
花花同步对白：「就在拾花集珠宝展厅，」
镜头 2（5.0–10.0 秒）：展厅内 @图片1 花花正脸迎镜微笑。
花花同步对白：「拾花集珠宝，拾花集里，拾美好。」"""
    err = assets.storyboard_voice_and_pacing_issue(bad_sync_on_vo, 10)
    assert err is not None and "自相矛盾" in err

    bad_sync_on_overhead = """【逐镜分镜】
镜头 1（0.0–5.0 秒）：展厅桌面俯拍特写，摊平的翡翠图册静止停稳。
花花同步对白：「留言发你最新翡翠画册。」
镜头 2（5.0–10.0 秒）：展厅内 @图片1 花花正脸迎镜微笑。
花花同步对白：「拾花集珠宝，拾花集里，拾美好。」"""
    err2 = assets.storyboard_voice_and_pacing_issue(bad_sync_on_overhead, 10)
    assert err2 is not None and "不能标「花花同步对白」" in err2

    bad_vo_on_talking = """【逐镜分镜】
镜头 1（0.0–5.0 秒）：展厅内中近景，@图片1 花花正脸迎镜，花花开口讲解，配角只做无声反应。
花花画外音：「顾问按手围和预算一对一拿货盘。」
镜头 2（5.0–10.0 秒）：展厅内 @图片1 花花正脸迎镜微笑。
花花同步对白：「拾花集珠宝，拾花集里，拾美好。」"""
    err3 = assets.storyboard_voice_and_pacing_issue(bad_vo_on_talking, 10)
    assert err3 is not None and "对白与旁白错位" in err3

    # 3. Multiple fragmented micro-shots (<1.6s) in a 26s video are rejected (exact gemini-helium bug reproduction)
    fragmented = """【逐镜分镜】
镜头 1（0.0–4.6 秒）：新加坡滨海湾晴朗街景。花花画外音，画面中无人开口。
花花画外音：「新加坡想买实在翡翠，这家翡翠界蜜雪冰城让你挑过瘾！」
镜头 2（4.6–6.0 秒）：硬切室外门头外景 @图片2。花花画外音，画面中无人开口。
花花画外音：「就在拾花集珠宝，」
镜头 3（6.0–7.2 秒）：硬切室内展厅大厅 @图片3，后方一位华人销售轻捧托盘静候。花花画外音，画面中无人开口。
花花画外音：「展厅近千平米。」
镜头 4（7.2–14.0 秒）：展厅满盘手镯近景。花花画外音，画面中无人开口。
花花画外音：「狮城专柜只摆几只，很难放一起比。缅甸源头直营，只做天然翡翠。」
镜头 5（14.0–20.0 秒）：展厅柜台前 @图片1 花花正脸迎镜讲解。
花花同步对白：「顾问按手围和新币预算一对一拿货盘，自然光下看底子和通透显气色。」
镜头 6（20.0–26.0 秒）：展厅内 @图片1 花花正脸微笑收口。
花花同步对白：「每件配权威鉴定证书，评论区留翡翠发画册。拾花集珠宝，拾花集里，拾美好。」"""
    err_frag = assets.storyboard_voice_and_pacing_issue(fragmented, 26)
    assert err_frag is not None and ("过短碎镜头" in err_frag or "镜头过碎" in err_frag)

    # 4. Background silent staff in a wide VO shot should NOT get redundant advisor suffix
    wide_vo = """【逐镜分镜】
镜头 1（0.0–5.0 秒）：展厅大厅 @图片3，后方一位华人销售轻捧托盘静候。花花画外音，画面中无人开口。
花花画外音：「就在拾花集珠宝，展厅近千平米。」
镜头 2（5.0–10.0 秒）：展厅内 @图片1 花花正脸迎镜微笑。
花花同步对白：「拾花集珠宝，拾花集里，拾美好。」"""
    bound = assets.bind_advisor_shots(wide_vo)
    assert bound == wide_vo
