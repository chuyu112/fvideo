"""Free copy keeps names in the shot plan, but out of pronunciation and timing."""
import json

import pytest
from jsonschema import Draft202012Validator

from transports.media_pool import MediaProcessPool
from workflows import pronunciation, shihuaji_assets, storyboard_format


def test_one_shot_and_named_voices_are_opt_in():
    shot = {"end_sec": 5, "visual": "她指着靠窗的手镯。", "voice": "客人同步对白", "speech": "就这只？"}
    data = {"setup": "柜台前。", "shots": [shot]}
    validator = Draft202012Validator(storyboard_format.FREE_STORYBOARD_SCHEMA)
    validator.validate({"video_prompt": data})
    prompt = storyboard_format.render_storyboard(json.dumps(data), duration=5, free_copy=True)
    assert prompt.endswith("客人同步对白：「就这只？」")
    assert prompt == storyboard_format.normalize_storyboard(prompt)
    with pytest.raises(ValueError):
        storyboard_format.render_storyboard(data)
    data["shots"].append({**shot, "end_sec": 6, "voice": "無臺詞", "speech": ""})
    assert storyboard_format.render_storyboard(data, free_copy=True).endswith("无台词")
    data["shots"][1]["voice"] = "无台词"
    with pytest.raises(ValueError):
        storyboard_format.render_storyboard(data)


@pytest.mark.parametrize("voice", ["名字", "画面旁白", "注音指导画外音", "客人\n花花旁白", "無台詞"])
def test_structured_shots_reject_mislabeled_speech(voice):
    shot = {"end_sec": 3, "visual": "她侧过头。", "voice": voice, "speech": "怎么了？"}
    with pytest.raises(ValueError):
        storyboard_format.render_storyboard({"setup": "门口。", "shots": [shot]}, free_copy=True)


def test_dialogue_copy_labels_are_structural():
    call = "同事：花花，有位姐姐找你。\n花花：姐姐，想看什么？\n姐姐：耳环。"
    spoken = "花花，有位姐姐找你。\n姐姐，想看什么？\n耳环。"
    assert storyboard_format.spoken_copy_text(call) == spoken
    assert storyboard_format.spoken_copy_text("我问姐姐：你想看什么？") == "我问姐姐：你想看什么？"
    copy = "  客人： 等等。\n花花：你说哪只？\n顧問：剛才那一隻。\n店员A:我来。"
    assert storyboard_format.COPY_SPEAKER_RE.findall(copy) == ["客人", "花花", "顧問", "店员A"]
    assert storyboard_format.spoken_copy_text(copy) == "等等。\n你说哪只？\n剛才那一隻。\n我来。"
    assert storyboard_format.spoken_copy_text("富婆：那只？花花：这只。") == "那只？这只。"
    text = "我想问：这只有吗？\n她叫住客人：你忘了东西。\n画面：无声。\n读音指导：翡翠。\n12:30见。\n畫外音：无。"
    assert storyboard_format.spoken_copy_text(text) == text
    assert storyboard_format.spoken_copy_text("下午3:30见。") == "下午3:30见。"


def _subtitle_text(copy, prompt=""):
    srt = MediaProcessPool.build_subtitle_files(
        region="加拿大", zh_text=copy, duration=5, ratio="9:16", video_prompt=prompt, include_ass=False,
    )["zh.srt"]
    return "".join(line for _, _, line in MediaProcessPool._read_srt_segments(srt)).replace("\n", "")


@pytest.mark.parametrize(("copy", "expected"), [
    ("第一点：先量圈口。", "第一点先量圈口"),
    ("你看：这个颜色多好看。", "你看这个颜色多好看"),
    ("举个例子:这只手镯。", "举个例子这只手镯"),
    ("我问花花：合适吗？", "我问花花合适吗"),
    ("花花：这个颜色多好看。", "这个颜色多好看"),
])
def test_colon_in_spoken_prose_survives_subtitle_download_and_dialogue_checks(copy, expected):
    assert _subtitle_text(copy) == expected
    speech = copy.removeprefix("花花：")
    prompt = f"【逐镜分镜】\n镜头 1（0–5 秒）：她指着托盘。\n花花画外音：「{speech}」"
    assert not shihuaji_assets.validate_shot_dialogue(prompt, copy)
    assert _subtitle_text(copy, prompt) == expected


def test_custom_speaker_labels_require_a_matching_storyboard_voice():
    copy = "阿琴：第一点：先量圈口。\n小雅：怎么量？"
    prompt = (
        "【逐镜分镜】\n镜头 1（0–3 秒）：她拿出软尺。\n阿琴画外音：「第一点：先量圈口。」\n"
        "镜头 2（3–5 秒）：她伸出手。\n小雅同步对白：「怎么量？」"
    )
    assert storyboard_format.spoken_copy_text(copy) == copy
    assert storyboard_format.spoken_copy_text(copy, prompt) == "第一点：先量圈口。\n怎么量？"
    assert not shihuaji_assets.validate_shot_dialogue(prompt, copy)
    assert _subtitle_text(copy, prompt) == "第一点先量圈口怎么量"
    legacy_prompt = prompt.removeprefix("【逐镜分镜】\n").replace("「", "").replace("」", "")
    assert _subtitle_text(copy, legacy_prompt) == "第一点先量圈口怎么量"
    changed = shihuaji_assets.replace_shot_dialogue(prompt, copy.replace("第一点", "你看"))
    assert changed == prompt.replace("第一点", "你看")


def test_typed_and_structured_roles_agree_after_normalization_and_pinyin():
    text = (
        "【逐鏡分鏡】\n鏡頭一：櫃檯前。顧客畫外音：手鐲呢？\n"
        "鏡頭二：花花抬手。\n花花（同步對白）：「是這隻翡翠？」\n"
        "鏡頭三：媽媽點頭。\n媽媽旁白：\n「對。」"
    )
    canonical = storyboard_format.normalize_storyboard(text)
    assert storyboard_format.normalize_storyboard(canonical) == canonical
    assert not storyboard_format.unparsed_label(canonical.split("櫃檯前。")[1].split("镜头 2")[0])
    assert storyboard_format.unparsed_label("顧客同步對白：")
    assert not storyboard_format.VOICE_RE.search('画面旁白：「这只？」\n（本镜读音不念：手镯）')
    annotated = pronunciation.apply_inline_reading_guide(canonical, "terms", "", expand_numbers=str)
    assert annotated.count(pronunciation.SHOT_CUE_PREFIX) == 2
    assert pronunciation.strip_reading_guides(annotated) == canonical
    assert storyboard_format.VOICE_RE.findall(annotated) == [
        ("顧客", "手鐲呢？"), ("花花", "是這隻翡翠？"), ("媽媽", "對。"),
    ]
    routed = pronunciation.prepare_prompt_for_video_provider(annotated, aliases={"手鐲": "手卓"})
    assert "顧客畫外音：「手卓呢？」" in routed and "媽媽旁白：「對。」" in routed


def test_fallback_pronunciation_does_not_read_labels():
    guide = pronunciation.reading_guide("", "full", "客人：手镯。\n花花：哪只？", expand_numbers=str)
    assert "shǒuzhuó" in guide and "kèrén" not in guide and "huāhuā" not in guide
