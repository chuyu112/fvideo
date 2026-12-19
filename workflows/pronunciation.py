"""Deterministic Mandarin pronunciation hints, separate from speech and captions."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from showroom_copy.wording import simplified_speech
from workflows.storyboard_format import SILENT_RE, VOICE_RE

PronunciationMode = Literal["off", "terms", "full"]
GUIDE = "【读音指导，不念提示】"
GUIDE_LINE = re.compile(r"(?m)^[ \t]*" + re.escape(GUIDE) + r"[^\n]*(?:\n|$)")


def saved_mode(job: dict, state: dict) -> PronunciationMode:
    """Pre-setting tasks keep the pronunciation policy reflected in their saved prompt."""
    return job.get("pronunciation_mode") or state.get("pronunciation_mode") or (
        "terms" if GUIDE in (job.get("video_prompt") or "") else "off"
    )


# Keep phrase readings local. A global pypinyin dictionary would also change other workflows.
_TERMS = {
    "图册": "tú cè", "画册": "huà cè", "拾花集": "shí huā jí", "奥特莱斯": "ào tè lái sī",
    "平安扣": "píng ān kòu", "福禄双全": "fú lù shuāng quán", "葫芦": "hú lu",
    "没法比": "méi fǎ bǐ", "缅甸天然翡翠": "miǎn diàn tiān rán fěi cuì",
    "权威鉴定证书": "quán wēi jiàn dìng zhèng shū", "鉴定证书": "jiàn dìng zhèng shū",
    "缅甸": "miǎn diàn", "翡翠": "fěi cuì", "珠宝": "zhū bǎo", "镶嵌": "xiāng qiàn",
    "种水": "zhǒng shuǐ", "圈口": "quān kǒu", "水头": "shuǐ tóu", "行家": "háng jia",
    "厚薄": "hòu bó", "底子": "dǐ zi", "手镯": "shǒu zhuó", "手串": "shǒu chuàn",
    "蛋面": "dàn miàn", "吊坠": "diào zhuì", "耳坠": "ěr zhuì", "戒指": "jiè zhi",
    "晴水": "qíng shuǐ", "墨翠": "mò cuì", "紫罗兰": "zǐ luó lán", "帝王绿": "dì wáng lǜ",
    "冰种": "bīng zhǒng", "糯种": "nuò zhǒng", "玻璃种": "bō li zhǒng",
    "貔貅": "pí xiū", "福禄": "fú lù", "手围": "shǒu wéi", "比较": "bǐ jiào",
}
_READINGS = {
    **_TERMS, "透亮": "tòu liang", "有精神": "yǒu jīng shen",
    "这只": "zhè zhī", "那只": "nà zhī", "哪只": "nǎ zhī",
    "一只": "yī zhī", "几只": "jǐ zhī", "两只": "liǎng zhī",
    "懂行": "dǒng háng", "好几只": "hǎo jǐ zhī", "不好意思": "bù hǎo yì si",
    "朋友": "péng you", "秀气": "xiù qi",
    "喜欢": "xǐ huan", "姐姐": "jiě jie", "看看": "kàn kan", "下来": "xià lai",
    "戴着": "dài zhe", "看着": "kàn zhe", "挑选": "tiāo xuǎn", "挑款": "tiāo kuǎn",
}
_TERM_RE, _PHRASE_RE = (
    re.compile("|".join(sorted(words, key=len, reverse=True))) for words in (_TERMS, _READINGS)
)
_HAN = re.compile(r"[\u3400-\u9fff]+")


# Preserve domain words that the built-in pypinyin segmenter splits into characters.
_GROUPS = re.compile("(" + "|".join(sorted(
    (set(_READINGS) - {"缅甸天然翡翠", "权威鉴定证书"}) | set("权威 顾问 通透 台湾 新加坡 马来西亚 大家 以前 多亏 多试 这本 请看 带路 天然 高冰 清透 刚好 试戴 上班 自然光 每件 最新 加一 留言 私讯 还是 最后 底下 慢慢 展厅 姐妹 这么多 好大 一间 美好".split()),
    key=lambda w: (-len(w), w),
)) + ")")
_VOWEL = re.compile("[aāáǎàeēéěèoōóǒò]")


def _syllables(match: re.Match[str]) -> str:
    try:
        from pypinyin import Style, lazy_pinyin
        from pypinyin.core import Pinyin
    except ImportError as exc:
        raise RuntimeError("全程拼音缺少 pypinyin，请更新 FVideo 的 Python 依赖。") from exc
    text = match[0]
    sounds = lazy_pinyin(text, style=Style.TONE, errors=lambda chars: list(chars))
    for word in _PHRASE_RE.finditer(text):
        sounds[word.start():word.end()] = _READINGS[word[0]].split()
    # Give 一 and 不 their spoken tones, keeping citation tones for third-tone pairs.
    for i, char in enumerate(text[:-1]):
        if char not in "一不" or (i and text[i - 1] == "第") or text[i:i + 2] == "一一":
            continue
        following = sounds[i + 1]
        if re.search("[àèìòùǜ]", following):
            sounds[i] = "yí" if char == "一" else "bú"
        elif char == "一" and re.search("[āēīōūǖáéíóúǘǎěǐǒǔǚ]", following):
            sounds[i] = "yì"
    # Compute tones in context first. Spaces separate words, never individual beats.
    segmenter = Pinyin()
    words = []
    offset = 0
    for i, chunk in enumerate(_GROUPS.split(text)):
        if not chunk:
            continue
        for word in ([chunk] if i % 2 else segmenter.seg(chunk)):
            syllables = sounds[offset:offset + len(word)]
            words.append("".join(("'" if j and _VOWEL.match(x) else "") + x for j, x in enumerate(syllables)))
            offset += len(word)
    return " ".join(words)


def reading_guide(
    prompt: str, mode: PronunciationMode, fallback: str, *, expand_numbers: Callable[[str], str],
) -> str:
    if mode == "off":
        return ""
    # A cut may fall mid-sentence. Keep the phonetic reference continuous across cuts.
    text = "".join(m["text"] for m in VOICE_RE.finditer(prompt))
    if not text and not SILENT_RE.search(prompt):
        text = fallback
    text = simplified_speech(" ".join(text.split()))
    if mode == "terms":
        terms = dict.fromkeys(m[0] for m in _TERM_RE.finditer(text))
        cues = " / ".join(f"{word}读 {_TERMS[word]}" for word in terms)
    elif mode == "full":
        speech = expand_numbers(text)
        cues = _HAN.sub(_syllables, speech) if _HAN.search(speech) else ""
    else:
        raise ValueError("不支持的口播注音模式")
    if not cues:
        return ""
    return (
        GUIDE + "拼音只供核对读音，空格不代表停顿。只说一次中文台词，按意思自然连读，"
        "虚词轻带，重点稍重，整句有起伏。只在意思说完时短换气，切镜时语气接上。" + cues
    )
