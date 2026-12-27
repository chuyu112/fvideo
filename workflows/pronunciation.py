"""Deterministic Mandarin pronunciation hints, separate from speech and captions."""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Literal

from showroom_copy.wording import simplified_speech
from workflows.pronunciation_lexicon import reading_notes
from workflows.storyboard_format import HEADING_RE, SILENT_RE, VOICE_RE, spoken_copy_text

PronunciationMode = Literal["off", "terms", "full"]
GUIDE = "【读音指导，不念提示】"
GUIDE_LINE = re.compile(r"(?m)^[ \t]*" + re.escape(GUIDE) + r"[^\n]*(?:\n|$)")
SHOT_CUE_PREFIX = "（本镜读音不念："
SHOT_CUE_LINE_RE = re.compile(r"(?m)^[ \t]*（本镜读音不念：[^\n]*）\n?")
_EXTRA_PINYIN_LINE_RE = re.compile(r"(?m)^[ \t]*[（(](?:本[镜鏡])?(?:[读讀]音|注音|拼音)[不勿]?[念讀]?[：:][^)）\n]*[)）]\n?")
_SHOT_CUE_LINE_RE = SHOT_CUE_LINE_RE
SHORT_INLINE_GUIDE = (
    GUIDE + "各镜台词正上方括号内的拼音只供核对读音，整行备注不念。标音和空格不代表停顿。"
    "仅按意思自然连读中文台词，虚词轻带，重点稍重，切镜时语气接上。"
)
_DEFAULT_ALIASES_PATH = Path(__file__).resolve().parent.parent / "assets_library" / "pronunciation_aliases.json"
_ALIAS_CACHE: tuple[str, int, dict[str, str]] | None = None
_CANTONESE_REGION_EXACT = frozenset({
    "hk", "zhhk", "hongkong", "香港", "中国香港", "中國香港",
    "香港粤语", "香港粵語", "港粤", "港粵", "粤语", "粵語",
    "广东话", "廣東話", "cantonese", "hkcantonese",
})
_CANTONESE_REGION_SUB_RE = re.compile(r"香港|[粤粵][语語]|[广廣][东東][话話]|cantonese", re.I)
_CANTONESE_PROMPT_RE = re.compile(r"香港[粤粵][语語]|纯[粤粵][语語]|純[粤粵][语語]|[广廣][东東][话話]|全片只[说說]香港[粤粵][语語]")


def is_cantonese_region_or_prompt(region: str = "", prompt: str = "") -> bool:
    """Return True if the target region or prompt specifies Hong Kong Cantonese."""
    raw = str(region or "").strip()
    if raw:
        normalized = re.sub(r"[\s_\-()（）]+", "", raw).casefold()
        if normalized in _CANTONESE_REGION_EXACT or _CANTONESE_REGION_SUB_RE.search(raw):
            return True
    if prompt and _CANTONESE_PROMPT_RE.search(prompt):
        return True
    return False


def saved_mode(job: dict, state: dict) -> PronunciationMode:
    """Pre-setting tasks keep the pronunciation policy reflected in their saved prompt.

    Hong Kong Cantonese jobs are always forced to ``off`` so Mandarin pinyin can never leak.
    """
    if job:
        if is_cantonese_region_or_prompt(str(job.get("region") or ""), str(job.get("video_prompt") or "")):
            return "off"
    else:
        regions = [str(r) for r in (state.get("regions") or []) if str(r).strip()]
        if regions and all(is_cantonese_region_or_prompt(r) for r in regions):
            return "off"
    return job.get("pronunciation_mode") or state.get("pronunciation_mode") or (
        "terms" if GUIDE in (job.get("video_prompt") or "") else "off"
    )


# Keep phrase readings local. A global pypinyin dictionary would also change other workflows.
_TERMS = {
    "拾花集": "shí huā jí", "奥特莱斯": "ào tè lái sī",
    "平安扣": "píng ān kòu", "福禄双全": "fú lù shuāng quán", "葫芦": "hú lu",
    "没法比": "méi fǎ bǐ",
    "权威鉴定证书": "quán wēi jiàn dìng zhèng shū", "鉴定证书": "jiàn dìng zhèng shū",
    "翡翠": "fěi cuì", "珠宝": "zhū bǎo", "镶嵌": "xiāng qiàn",
    "种水": "zhǒng shuǐ", "圈口": "quān kǒu", "水头": "shuǐ tóu", "行家": "háng jia",
    "厚薄": "hòu bó", "底子": "dǐ zi", "手镯": "shǒu zhuó", "手串": "shǒu chuàn",
    "蛋面": "dàn miàn", "吊坠": "diào zhuì", "耳坠": "ěr zhuì", "戒指": "jiè zhi",
    "晴水": "qíng shuǐ", "墨翠": "mò cuì", "紫罗兰": "zǐ luó lán", "帝王绿": "dì wáng lǜ",
    "冰种": "bīng zhǒng", "糯种": "nuò zhǒng", "玻璃种": "bō li zhǒng",
    "貔貅": "pí xiū", "福禄": "fú lù", "手围": "shǒu wéi", "比较": "bǐ jiào",
}
_READINGS = {
    **_TERMS, "缅甸": "miǎn diàn", "透亮": "tòu liang", "有精神": "yǒu jīng shen",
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
    (set(_READINGS) - {"权威鉴定证书"}) | set("权威 顾问 通透 台湾 新加坡 马来西亚 大家 以前 多亏 多试 这本 请看 带路 天然 高冰 清透 刚好 试戴 上班 自然光 每件 最新 加一 留言 私讯 还是 最后 底下 慢慢 展厅 姐妹 这么多 好大 一间 美好".split()),
    key=lambda w: (-len(w), w),
)) + ")")
_VOWEL = re.compile("[aāáǎàeēéěèoōóǒò]")


@lru_cache(maxsize=8)
def _note_pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    # Capture whole notes before applying generic segmentation, longest first.
    return re.compile("(" + "|".join(sorted(words, key=len, reverse=True)) + ")")


def _segments(text: str, notes: dict[str, str]):
    chunks = _note_pattern(tuple(notes)).split(text) if notes else [text]
    for i, chunk in enumerate(chunks):
        if chunk:
            yield chunk, notes.get(chunk) if i % 2 else None


# Only these exact lexicon entries get character-level pronunciation notes.
_CHARACTER_NOTES = frozenset({"画册", "图册", "缅甸"})


def _joined(syllables: list[str]) -> str:
    return "".join(("'" if j and _VOWEL.match(x) else "") + x for j, x in enumerate(syllables))


def _annotated_note(word: str, reading: str) -> str:
    if word not in _CHARACTER_NOTES:
        return _joined(reading.split())
    return "".join(f"{char}（{sound}）" for char, sound in zip(word, reading.split(), strict=True))


def _syllables(match: re.Match[str], notes: dict[str, str]) -> str:
    try:
        from pypinyin import Style, lazy_pinyin
        from pypinyin.core import Pinyin
    except ImportError as exc:
        raise RuntimeError("全程拼音缺少 pypinyin，请更新 FVideo 的 Python 依赖。") from exc
    text = match[0]
    sounds = lazy_pinyin(text, style=Style.TONE, errors=lambda chars: list(chars))
    segments = list(_segments(text, notes))
    offset = 0
    for chunk, reading in segments:
        if reading:
            sounds[offset:offset + len(chunk)] = reading.split()
        else:
            for word in _PHRASE_RE.finditer(chunk):
                sounds[offset + word.start():offset + word.end()] = _READINGS[word[0]].split()
        offset += len(chunk)
    # Give 一 and 不 their spoken tones, keeping citation tones for third-tone pairs.
    for i, char in enumerate(text[:-1]):
        if char not in "一不" or (i and text[i - 1] == "第") or text[i:i + 2] == "一一":
            continue
        following = sounds[i + 1]
        if re.search("[àèìòùǜ]", following):
            sounds[i] = "yí" if char == "一" else "bú"
        elif char == "一" and re.search("[āēīōūǖáéíóúǘǎěǐǒǔǚ]", following):
            sounds[i] = "yì"
    # Read custom pronunciations in context without introducing breaks within words.
    segmenter = Pinyin()
    words = []
    offset = 0
    for section, reading in segments:
        if reading:
            words.append(_annotated_note(section, reading))
            offset += len(section)
            continue
        for i, chunk in enumerate(_GROUPS.split(section)):
            if not chunk:
                continue
            for word in ([chunk] if i % 2 else segmenter.seg(chunk)):
                syllables = sounds[offset:offset + len(word)]
                words.append(_joined(syllables))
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
        text = spoken_copy_text(fallback)
    cues = _shot_pinyin_cue(text, mode, expand_numbers=expand_numbers)
    if not cues:
        return ""
    return (
        GUIDE + "拼音只供核对读音，整行备注不念。标音和空格不代表停顿，只说一次中文台词，按意思自然连读，"
        "虚词轻带，重点稍重，整句有起伏。只在意思说完时短换气，切镜时语气接上。" + cues
    )


def load_speech_aliases(aliases_path: Path | None = None) -> dict[str, str]:
    """Hot-reload Mandarin homophone alias table from `assets_library/pronunciation_aliases.json`."""
    global _ALIAS_CACHE
    path = aliases_path or _DEFAULT_ALIASES_PATH
    if not path.is_file():
        return {}
    key = str(path.resolve())
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return {}
    if _ALIAS_CACHE is not None and _ALIAS_CACHE[0] == key and _ALIAS_CACHE[1] == mtime_ns:
        return dict(_ALIAS_CACHE[2])
    merged: dict[str, str] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("mandarin_speech_aliases") if isinstance(raw, dict) else None
        if isinstance(entries, dict):
            for src, dst in entries.items():
                s, d = str(src or "").strip(), str(dst or "").strip()
                if s and d:
                    merged[s] = d
    except (OSError, ValueError):
        pass
    _ALIAS_CACHE = (key, mtime_ns, merged)
    return dict(merged)


def _apply_aliases(text: str, aliases: dict[str, str]) -> str:
    if not aliases or not text:
        return text
    pat = re.compile("|".join(re.escape(k) for k in sorted(aliases, key=len, reverse=True)))
    return pat.sub(lambda m: aliases[m[0]], text)


def _shot_pinyin_cue(
    speech_text: str,
    mode: PronunciationMode,
    *,
    expand_numbers: Callable[[str], str] | None = None,
) -> str:
    clean = simplified_speech(" ".join(speech_text.split()))
    if not clean:
        return ""
    notes = reading_notes()
    if mode == "full":
        expanded = expand_numbers(clean) if expand_numbers else clean
        return _HAN.sub(lambda m: _syllables(m, notes), expanded) if _HAN.search(expanded) else ""
    if mode == "terms":
        terms = {}
        for chunk, reading in _segments(clean, notes):
            if reading:
                terms[chunk] = reading
            else:
                for m in _TERM_RE.finditer(chunk):
                    terms[m[0]] = _TERMS[m[0]]
        return " / ".join(
            _annotated_note(word, reading) if word in _CHARACTER_NOTES else f"{word}读 {_joined(reading.split())}"
            for word, reading in terms.items()
        )
    raise ValueError("不支持的口播注音模式")


def strip_reading_guides(prompt: str) -> str:
    """Remove both top-level and per-shot managed pronunciation lines cleanly."""
    cleaned = SHOT_CUE_LINE_RE.sub("", GUIDE_LINE.sub("", prompt))
    return _EXTRA_PINYIN_LINE_RE.sub("", cleaned)


def apply_inline_reading_guide(
    prompt: str,
    mode: PronunciationMode,
    fallback: str,
    *,
    expand_numbers: Callable[[str], str],
) -> str:
    """Attach per-shot pinyin right above each spoken line (outside quotes) when a storyboard exists.

    Falls back to a single top-of-prompt guide only for legacy non-storyboard prompts.
    """
    cleaned = strip_reading_guides(prompt)
    if mode == "off" or not cleaned.strip():
        return cleaned
    heading = HEADING_RE.search(cleaned)
    if not heading:
        cue = reading_guide(cleaned, mode, fallback, expand_numbers=expand_numbers)
        return f"{cue}\n{cleaned}" if cue else cleaned

    before = cleaned[:heading.start()]
    body = cleaned[heading.start():]
    attached = False

    def _insert_cue(match: re.Match[str]) -> str:
        nonlocal attached
        cue = _shot_pinyin_cue(match["text"], mode, expand_numbers=expand_numbers)
        if cue:
            attached = True
            return f"{SHOT_CUE_PREFIX}{cue}）\n{match[0]}"
        return match[0]

    annotated_body = VOICE_RE.sub(_insert_cue, body)
    if attached:
        return f"{before}{SHORT_INLINE_GUIDE}\n{annotated_body}"
    return cleaned


def prepare_prompt_for_video_provider(
    prompt: str,
    *,
    mode: PronunciationMode = "terms",
    is_cantonese: bool = False,
    spoken_copy: str = "",
    expand_numbers: Callable[[str], str] | None = None,
    aliases: dict[str, str] | None = None,
) -> str:
    """Compile a clean stored storyboard into the final prompt sent to the video provider:

    1. Ensure per-shot pinyin sits right above each shot's dialogue line (outside quotes).
    2. Apply explicitly configured homophone aliases ONLY inside spoken dialogue quotes,
       leaving UI copywriting, saved storyboards, visuals, and subtitles untouched.
    """
    if not prompt:
        return prompt
    if is_cantonese or is_cantonese_region_or_prompt(prompt=prompt):
        return strip_reading_guides(prompt)
    working = strip_reading_guides(prompt)
    heading = HEADING_RE.search(working)
    if not heading:
        # Legacy jobs may carry a single stale guide without per-shot lines.
        if mode == "off" or spoken_copy or VOICE_RE.search(prompt):
            return apply_inline_reading_guide(
                prompt, mode, spoken_copy, expand_numbers=expand_numbers or str,
            )
        return prompt
    active_aliases = load_speech_aliases() if aliases is None else aliases

    before = working[:heading.start()]
    body = working[heading.start():]

    attached_inline = False
    reverse_aliases = {v: k for k, v in active_aliases.items() if v != k}
    if mode in ("full", "terms"):
        def _annotate_voice(match: re.Match[str]) -> str:
            nonlocal attached_inline
            original_line = match[0]
            raw_speech = match["text"]
            canonical_speech = _apply_aliases(raw_speech, reverse_aliases)
            cue = _shot_pinyin_cue(canonical_speech, mode, expand_numbers=expand_numbers)
            spoken_for_model = _apply_aliases(canonical_speech, active_aliases)
            if spoken_for_model != raw_speech:
                start_rel = match.start("text") - match.start()
                end_rel = match.end("text") - match.start()
                original_line = original_line[:start_rel] + spoken_for_model + original_line[end_rel:]
            if cue:
                attached_inline = True
                return f"{SHOT_CUE_PREFIX}{cue}）\n{original_line}"
            return original_line

        body = VOICE_RE.sub(_annotate_voice, body)
    elif active_aliases:
        def _alias_only(match: re.Match[str]) -> str:
            original_line = match[0]
            raw_speech = match["text"]
            spoken_for_model = _apply_aliases(raw_speech, active_aliases)
            if spoken_for_model == raw_speech:
                return original_line
            start_rel = match.start("text") - match.start()
            end_rel = match.end("text") - match.start()
            return original_line[:start_rel] + spoken_for_model + original_line[end_rel:]

        body = VOICE_RE.sub(_alias_only, body)

    if attached_inline:
        before += SHORT_INLINE_GUIDE + "\n"
    return before + body
