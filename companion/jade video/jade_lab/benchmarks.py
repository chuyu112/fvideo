"""Measured clip timings and evidence-based comparisons. No model or I/O beyond the local library."""

from __future__ import annotations

import math
import re
import statistics
import unicodedata
from functools import lru_cache

if __package__:
    from . import lab, live_frames, media
else:
    import lab, live_frames, media


# Only used for matching. Never rewrite quoted ASR or OCR evidence.
_TRAD = str.maketrans(
    dict(
        (
            "臺台 灣湾 門门 頭头 廳厅 場场 會会 國国 華华 業业 設设 眾众 熱热 賣卖 開开 來来 買买 這这 "
            "價价 錢钱 塊块 萬万 優优 預预 詢询 報报 說说 費费 聯联 絡络 觸触 讓让 變变 給给 隻只 "
            "櫃柜 鑑鉴 證证 書书 實实 測测 對对 較较 選选 質质 體体 試试 帶带 貨货 點点 "
            "鍊链 鏈链 項项 鐲镯 墜坠 飾饰 釘钉 環环 問问 綠绿 緣缘 與与 針针 錶表 "
            "評评 論论 區区 訊讯 約约 號号 為为 麼么 個个 親亲 龍龙 歲岁 當当 長长 樣样 兒儿 "
            "還还 發发 遠远 媽妈 員员 進进 專专 標标 廣广 義义 貴贵 堅坚 連连 達达 貼贴 "
            "幫帮 禮礼 適适 碼码 階阶 領领 簡简 尋寻 態态 購购 風风 種种 觀观 負负 請请 "
            "導导 線线 護护 膚肤 襯衬 蘆芦 葉叶 鐵铁 後后 錄录 檢检 複复"
        ).split()
    )
)


def _norm(s):
    return unicodedata.normalize("NFKC", s).translate(_TRAD).lower()


_PRODUCTS = {
    "手镯": "手镯|镯子|玉镯|圈口|扁镯|圆镯|bangle",
    "耳饰": "耳饰|耳钉|耳坠|耳环|耳夹|earring",
    "项链": "项链|套链|锁骨链|细链|颈链|necklace",
    "戒指": "戒指|钻戒|指环|戒面|婚戒",
    "平安扣": "平安扣",
    "吊坠": "吊坠|挂件|挂坠|坠子|吊饰|pendant",
    "珠串": "手串|珠串|手链|珠链|串珠",
    "套装": "套装|[一成整]套|套组|配齐|全套",
    "佛公": "佛公|笑佛",
    "葫芦": "葫芦|葫蘆",
    "观音": "观音",
    "翡翠叶": "翡翠叶|翡翠葉",
    "咖啡": "咖啡|拿铁|coffee",
    "茶饮": "奶茶|红茶|茶叶|茶饮|绿茶",
    "护肤": "防晒|面膜|护肤|精华液",
    "穿搭": "穿搭|衬衫|连衣裙|外套",
}
_REGIONS = ("台湾", "香港", "新加坡", "日本")
_TERMS = {
    "人群点名": "姐姐|姐妹|兄弟|新手|[0-9]+后|[0-9]+岁|同行|华人|老板|上班族|家长|翠友|新加坡|台湾|日本|香港",
    "提出问题": r"为什么|怎么|怎样|能买几|哪一?[件只个款]|如何|有没有|多少钱|点解|几多钱|你猜|知道吗|how (?:do|much|to)|why ",
    "产品提及": "|".join(_PRODUCTS.values()) + "|翡翠|珠宝",
    "价格线索": r"价格|价钱|报价|价目|定价|批发价|多少钱|预算|便宜|划算|折扣|优惠|低价|原价|[一二三四五六七八九0-9]折|[0-9]+(?:元|块|万|千|新币|港币)|price",
    "生活类比": "翡翠界|珠宝界|就像挑|比买菜|蜜雪|好市多",
    "地点悬念": "新地标|在传一个地方|猜猜这是哪|想知道位置",
    "核对线索": "试戴|试穿|上手|实测|测量|尺寸|圈口|实拍|证书|鉴定|检测|对比|比较|复检|示范|试喝|试吃|试用|演示|试色|before and after",
    "评论引导": r"评论|留言|底下打|回复|打个(?:一|1|加一|[+＋]1)(?![折件个套只万元百千])|(?<!平安)[抠扣]个?[一二三四五六七八九0-9翡翠+]|comment",
    "询价线索": "询价|问价|报价|价目|私信|私讯|咨询|联系我|发价格|问价格|dm me",
    "到店线索": "预约|到店|来店|地址|店址|位置|路线|导航|来展厅|来逛|来现场|到现场|进店|到柜|visit us",
}
_RULES = {name: re.compile(pattern) for name, pattern in _TERMS.items()}
_ACTIONS = ("评论引导", "询价线索", "到店线索")
_NOTES = {
    "人群点名": "核对目标观众能否立即认出自己的需求。",
    "提出问题": "回看片中何时给出答案。",
    "产品提及": "提到品类的时点，需回看实物何时出现。",
    "价格线索": "核对报价单位、条件和可比规格。",
    "生活类比": "回看观众熟悉的比喻如何落到货品画面。",
    "地点悬念": "看何时揭晓地点，门头和行动是否接得上。",
    "核对线索": "检查画面能否展示所说的细节。",
    "评论引导": "检查留言是否能区分需求。",
    "询价线索": "仅是用词线索，需核对实际咨询记录。",
    "到店线索": "仅是用词线索，需核对可归因到店记录。",
}


def _cache(k, data):
    sha = data.get("sha256", "")
    if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha):
        return None
    prefer = "auto" if k not in lab.LIB else ("yue" if lab.LIB[k]["region"] == "香港" else "zh")
    for language in dict.fromkeys([prefer, data.get("language"), "zh", "yue", "auto"]):
        if language not in ("auto", "zh", "yue"):
            continue
        name = media._asr_cache(sha, language).name
        try:
            row = lab.read(lab.MEDIA / ".speech" / name)
        except (ValueError, OSError):
            continue
        if isinstance(row, dict) and row.get("segments"):
            # A repeated upload may have two language decodes. Don't splice a
            # different version into the caller's transcript.
            joined = "".join(s["text"] for s in row["segments"])
            if data.get("transcript") and _compact(joined) != _compact(data["transcript"]):
                continue
            return row["segments"]
    return None


def _compact(text):
    return re.sub(r"\s+", "", text)


def _words(k, data, duration):
    if data.get("has_audio") is False or data.get("transcript_source") == "静音音轨":
        return [], "silent"
    segments = _cache(k, data)
    shift = float(data.get("audio_offset", 0))
    if segments is None:
        segments = data.get("segments") or []
        # media.json segment times already include the audio stream offset.
        if not any(s.get("words") for s in segments):
            shift = 0
    exact = segments and all(s.get("words") for s in segments)
    if not exact:
        shot_text = [s for s in data.get("shots", []) if s.get("speech")]
        if len(shot_text) > len(segments):
            segments = shot_text
            shift = 0
    tokens = []
    for segment in segments:
        parts = (
            segment["words"]
            if exact
            else [(segment["start"], segment["end"], segment.get("text", segment.get("speech", "")))]
        )
        for a, b, token in parts:
            start, end = float(a) + shift, float(b) + shift
            if end < 0 or start >= duration or not token.strip():
                continue
            tokens.append((max(0.0, start), min(duration, max(start, end)), token))
    if not tokens:
        return [], "missing"
    return tokens, "word" if exact else "segment"


def _within(tokens, start, end):
    return "".join(t for a, b, t in tokens if start <= (a + b) / 2 < end).strip()


def _measures(data, tokens, mode):
    d, shots = data["duration"], data.get("shots") or []
    voice = data.get("transcript") or _within(tokens, 0, d)
    opening = lab.spoken(_within(tokens, 0, 3)) if mode == "word" else None
    density = lab.spoken(voice) / d if voice else None
    if mode == "silent":
        opening = density = 0
    return (
        d,
        len(shots) if shots else None,
        10 * (len(shots) - 1) / d if shots else None,
        shots[0]["end"] if shots else None,
        opening,
        density,
        max(0.0, d - tokens[-1][1]) if mode == "word" else None,
    )


_FIELDS = [
    ("原片时长", "秒", "按视频轨计时。"),
    ("候选镜头", "段", "由逐帧亮度变化估计，闪切和甩镜可能多计。"),
    ("每10秒候选切点", "次", "切点数除以全长再乘十，不把首帧算成切点。"),
    ("首段时长", "秒", "截至首个候选切点，单段素材取全长。"),
    ("前3秒口播", "字", "按词中点归段，去标点。未满三秒时取全片。"),
    ("全片口播密度", "字/秒", "机转字符数除以总时长，含停顿。数字按字符计。"),
    ("末词后余量", "秒", "末词结束至片尾的时长，可能仍有环境声。"),
]


def _phrases(text):
    # Compare actual phrases as well as topics. Ignore frequent brand-only strings.
    x = re.sub(r"[^一-鿿a-z0-9]", "", _norm(text)).replace("锦蝉珠宝", "")
    return {x[i : i + 5] for i in range(len(x) - 4)}


def _features(text):
    text = _norm(text)
    products = {name for name, pat in _PRODUCTS.items() if re.search(pat, text)}
    regions = {name for name in _REGIONS if name in text}
    terms = {name for name, pat in _RULES.items() if pat.search(text)}
    return products, regions, terms


@lru_cache(maxsize=1)
def _library(root, notes, ids):
    rows = []
    for key in ids:
        try:
            clip = lab.read(root / key / "media.json")
        except (OSError, ValueError):
            continue
        record = lab.LIB[key]
        try:
            review = lab.read(notes / (key + ".json"))
        except (OSError, ValueError):
            review = {}
        if review.get("sha256") != clip["sha256"]:
            review = {}
        tokens, mode = _words(key, clip, clip["duration"])
        measures = _measures(clip, tokens, mode)
        title = review.get("title") or record["title"]
        source = review.get("corrected") or clip["transcript"]
        product, region, terms = _features(source + " " + review.get("title", ""))
        region.add(record["region"])
        rows.append(
            dict(
                id=key,
                sha=clip["sha256"],
                title=title,
                author=record["author"],
                cover="/frame/" + key + "/" + clip["shots"][0]["image"],
                measures=measures,
                products=product,
                regions=region,
                terms=terms,
                phrases=_phrases(source),
                focus=_features(review.get("title", ""))[0],
            )
        )
    columns = zip(*(row["measures"] for row in rows))
    medians = [statistics.median(col) if len(col) == 96 and None not in col else None for col in columns]
    return rows, medians or [None] * len(_FIELDS)


def _matches(k, sha, values, text, rows):
    products, regions, terms = _features(text)
    grams = _phrases(text)
    ranked = []
    for row in rows:
        if row["id"] == k or row["sha"] == sha:
            continue
        seen_products = products & row["products"]
        focused = seen_products & row["focus"]
        seen_regions = regions & row["regions"]
        seen_terms = terms & row["terms"] - {"产品提及", "人群点名"}
        theirs = row["measures"]
        dt = abs(values[0] - theirs[0])
        exact = seen_products & {"平安扣", "佛公", "葫芦", "观音", "翡翠叶"}
        score = (
            3 / (1 + dt / 4)
            + 6 * len(seen_products)
            + 9 * len(focused)
            + 3 * len(seen_regions)
            + 12 * len(exact)
        )
        score += 1.5 * len(seen_terms)
        common = grams & row["phrases"]
        closely_related = len(common) / max(1, min(len(grams), len(row["phrases"])))
        reasons = []
        if len(common) >= 4:
            score += min(30, closely_related * 42)
            if closely_related > 0.35:
                reasons.append("口播多处相近，可对照剪辑差异")
        devices = seen_terms & {"生活类比", "地点悬念"}
        if devices:
            score += len(devices) * 6
            reasons.append("同样使用" + "、".join(sorted(devices)))
            seen_terms -= devices
        if seen_products:
            reasons.append("同样涉及" + "、".join(sorted(exact or focused or seen_products)[:3]))
        if seen_regions:
            reasons.append("市场也包括" + "、".join(sorted(seen_regions)))
        if seen_terms:
            reasons.append("共同线索为" + "、".join(sorted(seen_terms)[:2]))
        if values[2] is not None:
            delta = abs(values[2] - theirs[2])
            score += 3 / (1 + delta)
            if delta < 1.5:
                reasons.append(
                    "每10秒候选切点相差不到0.1次" if delta < 0.1 else f"每10秒候选切点相差{delta:.1f}次"
                )
        if values[5] and theirs[5]:
            score += 1 / (1 + abs(values[5] - theirs[5]))
        if dt <= 3 or len(reasons) < 2:
            reasons.append("时长相差不到0.1秒" if dt < 0.1 else f"时长相差{dt:.1f}秒")
        if not seen_products and not seen_terms and not seen_regions:
            reasons.append(f"只对照节奏，参考片首段{theirs[3]:.1f}秒")
        sample = {name: row[name] for name in ("id", "title", "cover", "author")}
        sample["reason"] = "，".join(reasons[:3]) + "。"
        ranked.append((score, row["id"], sample))
    return [row for _, _, row in sorted(ranked, key=lambda x: (-x[0], x[1]))[:3]]


def _events(tokens, mode, frames):
    # Each character points to its source token. A phrase such as 評論區 can
    # span three ASR tokens, while a long pause must not produce a false match.
    events = []

    def find(text, times, source):
        lookup = _norm(text)
        offsets = None
        if len(lookup) != len(text):
            offsets = [i for i, ch in enumerate(text) for _ in _norm(ch)]
            lookup = "".join(_norm(ch) for ch in text)
        for name, pat in _RULES.items():
            for match in pat.finditer(lookup):
                start = offsets[match.start()] if offsets else match.start()
                stop = offsets[match.end() - 1] + 1 if offsets else match.end()
                snippet = text[max(0, start - 5) : stop + 9].strip()
                events.append(
                    dict(
                        name=name, time=round(times[start], 3), text=snippet, note=source + "。" + _NOTES[name]
                    )
                )

    if mode == "word":
        chars, times = [], []
        last = 0
        for a, b, word in tokens:
            if a - last > 1.0:
                chars.append(" ")
                times.append(a)
            chars.append(word)
            times.extend([a] * len(word))
            last = b
        find("".join(chars), times, "原声机转，按首词起点")
    for frame in frames:
        for line in frame["text"].splitlines():
            if line.strip():
                find(line, [frame["time"]] * len(line), "画面识别，按取帧时刻")
    events.sort(key=lambda event: event["time"])
    return events


def _windows(duration):
    if duration <= 3:
        return [("开场与收口", 0.0, duration)]
    if duration <= 8:
        return [("开场", 0.0, 3.0), ("承接与收口", 3.0, duration)]
    split = round(max(8.0, duration - min(5.0, max(3.0, duration * 0.2))), 3)
    windows = [("开场", 0.0, 3.0), ("承接", 3.0, 8.0)]
    if split > 8:
        windows.append(("中段", 8.0, split))
    return windows + [("收口", split, duration)]


def _observe(name, start, end, speech, samples, events, shots, mode, complete, values, medians):
    cues = [e for e in events if start <= e["time"] < end]
    kinds = {e["name"] for e in cues}
    measures = []
    if shots:
        cuts = sum(0 < s["start"] and start <= s["start"] < end for s in shots)
        measures.append(f"{cuts}个候选切点")
    if mode == "word":
        measures.append(f"机转{lab.spoken(speech)}字")
        if start == 0 and end == 3 and medians[4] is not None:
            measures.append(f"96条中位数{medians[4]:g}字")
        if "收口" in name:
            measures.append(f"末词后余{values[6]:.2f}秒")
    elif mode == "segment" and speech:
        measures.append("口播按整段中点归入")
    if samples:
        measures.append(f"{sum(bool(f['text']) for f in samples)}/{len(samples)}帧有识别文字")
    if cues:
        preferred = _ACTIONS if "收口" in name else ("提出问题", "核对线索", "价格线索")
        event = next((cue for cue in cues if cue["name"] in preferred), cues[0])
        measures.append(f"{event['time']:g}秒检出{event['name']}")
    factual = "，".join(measures) + "。" if measures else ""
    if not complete and not samples and not speech and not shots:
        return "等待此段取帧或转写。"
    if "收口" in name:
        asks = [x for x in _ACTIONS if x in kinds]
        if asks:
            why = "出现" + "、".join(asks) + "。"
            why += (
                "核对观众是否清楚下一步去哪里。"
                if "到店线索" in asks
                else "检查留言能否区分款式、预算或真实询价。"
            )
        else:
            why = "现有文字未检出明确行动词，需回看末帧是否给出下一步。"
    elif name == "开场":
        if "提出问题" in kinds:
            why = "开场以提问留人，检查下一段是否及时给出答案。"
        elif "人群点名" in kinds:
            why = "已点出人群或地区，检查观众能否马上听懂留下来的理由。"
        elif "价格线索" in kinds:
            why = "价格先进入注意范围，下一段要能核对对应规格。"
        elif "产品提及" in kinds:
            why = "品类较早出现，核对首屏能否看清它的区别。"
        else:
            why = "文字暂未命中常见开场线索，首屏动作和主体需看图判断。"
    elif "核对线索" in kinds:
        why = "有试用或核对类用词，回看此时是否展示相应实物细节。"
    elif "价格线索" in kinds:
        why = "此段涉及价格，但未识别出核对词。若画面也缺少可比条件，观众可能在这里失去兴趣。"
    elif shots and not cuts:
        why = "这一段未检出切换，需看动作、景别或字幕是否推进信息。"
    else:
        why = "回看这一段是否兑现开场承诺，避免观众等待过久。"
    return factual + why


def _tips(events, values, medians, duration, mode, text):
    if duration < 3:
        return ["片长不足3秒。只替换首帧，保持总长和文字不变，比较完播比例。"]
    if not text:
        return ["只换首帧，比较先露结果和先露过程两版的留存。其余镜头与投放条件保持相同。"]
    products, _, tags = _features(text)
    action = "字幕" if mode in ("silent", "missing") else "口播"
    first = next((e for e in events if e["name"] == "产品提及"), None)
    proof = next((e for e in events if e["name"] == "核对线索"), None)
    if first and first["time"] >= 3:
        opener = f"品类词首次检出在{first['time']:.1f}秒。只换首帧为对应实物近景，比较3秒留存。"
    elif values[4] is not None and medians[4] and values[4] > 1.3 * medians[4]:
        opener = f"前三秒机转{values[4]}字，高于样本中位数。只删掉首句中的次要信息，比较3秒留存。"
    else:
        opener = f"只换首句{action}，比较直接说出结果和先提一个问题两版的3秒留存。"
    tips = [opener]
    if duration >= 8:
        if proof and proof["time"] >= 8:
            tips.append(f"核对词在{proof['time']:.1f}秒才检出。只把对应演示提前到第3至8秒，观察8秒留存。")
        elif "价格线索" in tags:
            tips.append("只换提到价格时的画面，展示同规格的对照细节，比较完播比例。")
        else:
            tips.append("只把第3至8秒的一段说明画面换成同长度的现场演示，比较8秒留存。")
    if "到店线索" in tags:
        tips.append(f"另做一轮，只把收尾{action}改成一个到店时段选择题，比较每千次播放可归因到店人数。")
    else:
        request = next(
            (
                question
                for product, question in [
                    ("手镯", "你平常戴多大圈口？"),
                    ("耳饰", "耳钉还是耳坠？"),
                    ("项链", "你会选短链还是长链？"),
                    ("戒指", "你想看哪个指围？"),
                    ("咖啡", "你平常怎么喝咖啡？"),
                    ("套装", "你想先看哪一件？"),
                ]
                if product in products
            ),
            "你最想先确认哪个细节？",
        )
        tips.append(f"另做一轮，只把收尾{action}换成“{request}”，比较每千次播放有效评论和询价人数。")
    return tips


def evaluate(k: str, data: dict, frames: list[dict], *, complete: bool = True) -> dict:
    """Use only observed text, audio times and edit candidates. No performance estimates."""
    duration = float(data["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("需要有效的原片时长。")
    frames = sorted([f for f in frames if 0 <= f["time"] < duration], key=lambda f: f["time"])
    rows, medians = _library(lab.MEDIA, lab.NOTES, tuple(lab.LIB))
    tokens, mode = _words(k, data, duration)
    values = _measures(data, tokens, mode)
    events = _events(tokens, mode, frames)
    windows, signals, warnings = [], [], []
    if not complete:
        warnings.append("正在采集素材，内容和相似案例会随新证据更新。")
    if mode == "silent":
        warnings.append("音轨缺失或静音，画面文字单独列出。")
    if mode == "segment":
        warnings.append("缺少逐词时间，按语音段或候选镜头中点粗分，不推算单词时刻。")
    if mode == "missing" and complete:
        warnings.append("缺少可定位的口播，语音相关时间指标留空。")
    if frames:
        warnings.append("画面文字来自抽帧识别，可能漏字或误读。识别时刻并非字卡出现的精确时刻。")
    if None in medians:
        warnings.append("部分指标缺少96条完整实测数据，对应中位数留空。")
    if duration < 3:
        warnings.append("片长不足3秒，首段字数只统计实际片长。")
    if data.get("language") not in (None, "zh", "yue", "auto"):
        warnings.append("原片语种与中文样本不同，字符密度不能直接当语速比较。")
    warnings.append("对照值取自96条原片的逐片中位数。留存、掉点、询价和到店均需后台数据验证。")
    for name, start, end in _windows(duration):
        samples = [f for f in frames if start <= f["time"] < end]
        speech = _within(tokens, start, end)
        screen = "\n".join(live_frames.unique_lines(samples))
        observation = _observe(
            name, start, end, speech, samples, events, data.get("shots"), mode, complete, values, medians
        )
        windows.append(
            dict(name=name, start=start, end=end, speech=speech, screen=screen, observation=observation)
        )
    seen = set()
    for event in events:
        closing = event["time"] >= windows[-1]["start"] and event["name"] in _ACTIONS
        key = (event["name"], closing)
        if key not in seen:
            seen.add(key)
            signals.append(event)

    def number(value):
        return round(value, 3) if value is not None else None

    metrics = [
        dict(name=name, value=number(value), unit=unit, baseline=number(baseline), note=note)
        for (name, unit, note), value, baseline in zip(_FIELDS, values, medians)
    ]
    transcript = "" if mode == "silent" else data.get("transcript") or _within(tokens, 0, duration)
    text = "\n".join([transcript] + live_frames.unique_lines(frames)).strip()
    if k not in lab.LIB and not re.search("翡翠|珠宝|玉石|手镯|耳饰|戒指|项链|吊坠|平安扣", _norm(text)):
        warnings.append("参考库为翡翠营销片。若题材不同，只对照开场、展示和收尾节奏。")
    return dict(
        windows=windows,
        metrics=metrics,
        signals=signals,
        matches=_matches(k, data.get("sha256"), values, text, rows),
        tips=_tips(events, values, medians, duration, mode, text),
        warnings=warnings,
    )


def transcript_checks(k, data):
    """Align substantive edits with the original word boundaries, never inventing a timestamp."""
    from difflib import SequenceMatcher

    if not data.get("corrected") or not data.get("transcript"):
        return []
    words, mode = _words(k, data, data["duration"])
    if mode != "word":
        return []
    raw, cues = [], []
    for a, b, word in words:
        for character in word:
            if character.isalnum():
                raw.append(character)
                cues.append((a, b))
    locations = [idx for idx, ch in enumerate(data["corrected"]) if ch.isalnum()]
    edited = [data["corrected"][idx] for idx in locations]
    if not raw or not edited or max(len(edited), len(raw)) > 6000:
        return []
    left = [_norm(x) for x in raw]
    right = [_norm(x) for x in edited]
    matcher = SequenceMatcher(None, left, right, autojunk=False)
    if matcher.ratio() < 0.54:
        # Major rewrites or language changes are not correctable word by word.
        return []
    groups = []
    for kind, i, j, a, b in matcher.get_opcodes():
        if kind == "equal":
            continue
        if groups and i - groups[-1][1] <= 3 and a - groups[-1][3] <= 3:
            groups[-1][1] = j
            groups[-1][3] = b
        else:
            groups.append([i, j, a, b])
    result = []
    for i, j, a, b in groups:
        # Preserve a whole named entity (e.g. 蜜雪冰城) around a one-character edit.
        # For other changes keep the actual mismatch separate from its sentence.
        pad = tail = 0
        if i == j or a == b:
            pad = min(1, i, a)
            tail = min(1, len(raw) - j, len(edited) - b)
        for m in re.finditer(
            "蜜雪冰城|蜜雪|锦蝉珠宝|錦蟬珠寶|拾花集珠[宝寶]|老[苏蘇]翡翠|翡翠界|[张張][圆圓][圆圓]",
            "".join(edited),
        ):
            if m.start() <= a and m.end() >= b and a != b:
                pad = min(a - m.start(), i)
                tail = min(m.end() - b, len(raw) - j)
                break
        text = data["corrected"]
        anchor = locations[min(a, len(locations) - 1)]
        clause = re.compile(r"[。，、！？,.!?；;\n]")
        before = clause.split(text[:anchor])[-1][-18:]
        after = clause.split(text[anchor:])[0][:24]
        at = cues[min(i, len(cues) - 1)][0]
        end = cues[min(max(j - 1, i), len(cues) - 1)][1]
        result.append(
            dict(
                time=round(at, 3),
                end=round(end, 3),
                context=(before + after).strip(),
                heard="".join(raw[i - pad : j + tail])[:60] or "未识别",
                corrected="".join(edited[a - pad : b + tail])[:60] or "去除多余字",
            )
        )
    return result
