"""Build a standalone video prompt from approved words, never from a copy template ID."""

import random
import re
from collections import Counter

from .catalog import VISUAL, choose
from .language import MANDARIN_VOICE, speech_language_issue
from .styles import SIMPLIFY
from .wording import (
    BANGLE_FORM,
    BANGLE_TRAY,
    HUAHUA_INTERACTION,
    bangle_demo_for,
    bangle_wrist,
    check_capacity,
    check_wording,
    first_sentence,
)

# The actual platform supplies attachment indices when it binds files.
NORMALIZE = str.maketrans(
    "濃淺點圖麼覺區問試發細順遠體後較攝稱種調頭來處顏還鏡領著",
    "浓浅点图么觉区问试发细顺远体后较摄称种调头来处颜还镜领着",
)


def visual_choice(text, products, used, rng, visual_id=None):
    words = text.translate(SIMPLIFY).translate(NORMALIZE)
    if visual_id is not None:
        if visual_id not in VISUAL:
            raise ValueError("找不到指定的画面骨架")
        bank = {visual_id: VISUAL[visual_id]}
    else:
        # Use neutral coverage when the final copy supplies no reason for a special action.
        bank = {
            k: v
            for k, v in VISUAL.items()
            if v.get("general") or any(term in words for term in v["keywords"])
        } or VISUAL
    if visual_id is None and not any(
        x.get("enabled", True) and (len(products) > 1 or not x.get("multi")) for x in bank.values()
    ):
        bank = VISUAL
    return choose(bank, words, len(products), used, rng)


def _lines(copy, n):
    # Keep the opening in one continuous take even if later sentences need to share a shot.
    opening_end = len(first_sentence(copy))
    cuts = [m.end() for m in re.finditer(r"[。！？!?，,；：…]+[」”’）]*", copy) if opening_end <= m.end() < len(copy)]
    sentences = [pos for pos in cuts if re.search(r"[。！？!?][」”’）]*$", copy[:pos])]
    if len(sentences) >= n - 1:
        cuts = sentences
    n = min(n, len(cuts) + 1)
    indices = [0]
    for i in range(1, n):
        target = len(copy) * i / n
        stop = min(
            cuts[: len(cuts) - (n - i - 1)],
            key=lambda x: abs(x - target) + (0 if copy[x - 1] in "。！？!?" else len(copy) * 0.05),
        )
        indices.append(stop)
        cuts = [x for x in cuts if x > stop]
    indices.append(len(copy))
    return [copy[a:b] for a, b in zip(indices, indices[1:])]


def video_prompt(copy, *, region, role, products, seconds, seed=None, used=None, rng=None, visual_id=None):
    """The video stage also accepts edited, finalized copy independently of generation."""
    if (
        role not in ("host", "visitor")
        or not isinstance(copy, str)
        or not copy.strip()
        or not isinstance(products, (tuple, list))
        or not products
        or not all(isinstance(p, str) and p.strip() for p in products)
        or not isinstance(seconds, int)
        or seconds < 2
        or not isinstance(region, str)
        or not region.strip()
    ):
        raise ValueError("分镜需要定稿、身份、款式和有效时长")
    check_wording(copy)
    region = region.translate(SIMPLIFY)
    products = tuple(label.translate(SIMPLIFY) for label in products)
    is_hk = region in {"香港", "hk"}
    if issue := speech_language_issue(copy, cantonese=is_hk):
        raise ValueError(issue)
    check_capacity(copy, seconds)
    chosen = visual_choice(
        copy,
        products,
        Counter() if used is None else used,
        rng if rng is not None else random.Random(seed),
        visual_id,
    )
    shots = chosen["shots"]
    speaker = (
        "主理人花花在展厅接待、示范选款。"
        if role == "host"
        else "花花是到店访客，在柜台外侧挑选，不扮演店员。"
    )
    if is_hk:
        audio = "全片只说香港粤语，按定稿逐字说。"
    elif region in {"tw", "台湾"}:
        audio = "全片只说台湾自然国语（中文普通话），按定稿逐字说。参考音频只取花花的音色，画面中的文字不朗读。"
    else:
        audio = MANDARIN_VOICE
    positions = {
        "手镯": "手腕",
        "戒指": "手指",
        "吊坠": "领口",
        "项链": "锁骨",
        "耳饰": "耳侧",
        "胸针": "衣襟",
        "手串": "手腕",
        "手链": "手腕",
    }
    notes = "，".join(
        label + "看" + position
        for label, position in positions.items()
        if label in "、".join(products).translate(SIMPLIFY)
    )
    intro = [
        f"{region} · 拾花集珠宝展厅系列，{seconds} 秒。{speaker}",
        (
            f"花花外貌、穿搭与音色按本次参考素材。使用{region}当前展厅，出现门头时只用同地区当前门头。"
            "现场陈列、光线与空间以实际图片为准。画面干净，无字幕、水印或背景音乐。"
        ),
        "本条展示"
        + "、".join(products)
        + "。依定稿提及顺序展示，优先匹配本次货品图，保持实物比例、颜色和前后连续。",
        f"全片仅花花发声。{audio}{HUAHUA_INTERACTION}",
        chosen["guard"] + (f"出现试戴时，{notes}。" if notes else ""),
    ]
    if re.search(r"[镯鐲]|圈口", copy + "、".join(products)):
        intro.append(bangle_demo_for(bangle_wrist(copy)) + BANGLE_FORM)
        if re.search(r"[盘盤]|成排|[陈陳]列", "".join(shots)):
            intro.append(BANGLE_TRAY)
    # Use fewer dialogue groups for very short copy without discarding any shot directions.
    lines = _lines(copy, min(len(shots), max(1, (seconds - 1) // 2)))
    ends = [round(len(shots) * i / len(lines)) for i in range(len(lines) + 1)]
    elapsed = 0
    accents = [sum(c.isalnum() for c in line) or 1 for line in lines]
    total = sum(accents)
    for i, line in enumerate(lines):
        start = elapsed
        elapsed += accents[i]
        a, b = (round(x * (seconds - 1) / total, 1) for x in (start, elapsed))
        actions = "".join(shots[ends[i] : ends[i + 1]])
        spoken = line.translate(SIMPLIFY).translate(NORMALIZE)
        if "手镯" in spoken and re.search(r"[兩两二]([只隻款个支種种])?手镯", spoken):
            actions += "两只手镯先在同一光照下并排，试戴时只上手一只，另一只留在盘中。"
        if "吊坠" in spoken and "戒指" in spoken:
            actions += "插入吊坠与戒指的同框近景，交代两件的原有配色。"
        if "手镯" in spoken and ("浅" in spoken or "淡" in spoken) and "浓" in spoken:
            actions += "焦点从浓色款移到浅色款，保留清晰的色差。"

        intro.append(f"{a:g}–{b:g} 秒　{actions}\n花花「{line}」")
    intro.append(f"{seconds - 1}–{seconds} 秒　保持末镜构图，花花闭唇自然微笑，无台词。")
    return check_wording("\n\n".join(intro))
