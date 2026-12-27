"""The free writer takes one location. Its local date is shared with wardrobe selection."""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from showroom_copy.pacing import TARGET_RATE
from workflows import storyboard_format
from workflows.free_references import SKILL, selected_examples
from workflows.region_agents import resolve_region_id

MAX_SECONDS = 30
COPY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "copywriting"],
    "properties": {k: {"type": "string", "minLength": 1} for k in ("title", "copywriting")},
}

# A country without a named city uses one representative timezone. Keep actual
# offsets (including daylight saving and historical changes) in the system tzdb.
_ZONES = {
    "ca": "America/Toronto", "us": "America/New_York", "nz": "Pacific/Auckland",
    "au": "Australia/Sydney", "tw": "Asia/Taipei", "sg": "Asia/Singapore",
    "hk": "Asia/Hong_Kong", "my": "Asia/Kuala_Lumpur", "th": "Asia/Bangkok",
    "vn": "Asia/Ho_Chi_Minh", "jp": "Asia/Tokyo", "uk": "Europe/London",
    "kr": "Asia/Seoul", "es": "Europe/Madrid", "cn": "Asia/Shanghai",
}
# An explicit timezone (e.g. Perth) takes precedence over its country default.
_CITIES = (
    ("ca", "America/Vancouver", "温哥华 溫哥華 Vancouver"),
    ("ca", "America/Edmonton", "卡尔加里 卡加利 埃德蒙顿 Calgary Edmonton"),
    ("ca", "America/Winnipeg", "温尼伯 Winnipeg"),
    ("ca", "America/Halifax", "哈利法克斯 Halifax"),
    ("ca", "America/St_Johns", "纽芬兰 Newfoundland"),
    ("ca", "", "加拿大 多伦多 多倫多 蒙特利尔 渥太华 Toronto Montreal Ottawa"),
    ("us", "America/Los_Angeles", "洛杉矶 洛杉磯 西雅图 旧金山 舊金山 三藩市 LosAngeles Seattle SanFrancisco"),
    ("us", "America/Chicago", "芝加哥 休斯敦 休斯顿 达拉斯 Chicago Houston Dallas"),
    ("us", "America/Denver", "丹佛 Denver"),
    ("us", "America/Phoenix", "凤凰城 Phoenix"),
    ("us", "Pacific/Honolulu", "夏威夷 檀香山 Hawaii Honolulu"),
    ("us", "", "美国 美國 纽约 紐約 波士顿 迈阿密 NewYork Boston Miami"),
    ("nz", "", "新西兰 新西蘭 奥克兰 奧克蘭 惠灵顿 基督城 Auckland Wellington Christchurch"),
    ("au", "Australia/Perth", "珀斯 Perth"), ("au", "Australia/Brisbane", "布里斯班 Brisbane"),
    ("au", "Australia/Adelaide", "阿德莱德 Adelaide"), ("au", "Australia/Darwin", "达尔文 Darwin"),
    ("au", "", "澳大利亚 澳洲 悉尼 雪梨 墨尔本 墨爾本 Sydney Melbourne"),
    ("tw", "", "台湾 台灣 臺灣 台北 臺北 高雄 台中 台南 Taipei"),
    ("hk", "", "香港 HongKong"), ("sg", "", "新加坡 Singapore"),
    ("th", "", "泰国 曼谷 清迈 普吉 Bangkok"), ("my", "", "马来西亚 吉隆坡 槟城 KualaLumpur"),
    ("vn", "", "越南 河内 胡志明市 Hanoi"), ("jp", "", "日本 东京 東京 大阪 京都 北海道 Tokyo Osaka"),
    ("kr", "", "韩国 韓國 首尔 首爾 釜山 Korea Seoul"),
    ("uk", "", "英国 英國 伦敦 倫敦 London"), ("es", "", "西班牙 马德里 巴塞罗那 Madrid Barcelona"),
    ("cn", "", "中国 北京 上海 深圳 广州 北京市 云南"),
    ("fr", "Europe/Paris", "法国 巴黎 Paris"), ("it", "Europe/Rome", "意大利 罗马 米兰"),
    ("de", "Europe/Berlin", "德国 柏林 法兰克福"), ("pt", "Europe/Lisbon", "葡萄牙 里斯本"),
    ("id", "Asia/Jakarta", "印尼 雅加达"), ("ph", "Asia/Manila", "菲律宾 马尼拉"),
    ("za", "Africa/Johannesburg", "南非 开普敦"), ("br", "America/Sao_Paulo", "巴西 圣保罗"),
    ("ar", "America/Argentina/Buenos_Aires", "阿根廷 布宜诺斯艾利斯"),
)


def local_context(region: str, place: str = "", *, now: datetime | None = None) -> dict[str, str]:
    """Resolve the target date without making a weather or location network request."""
    instant = now or datetime.now(UTC)
    rid = resolve_region_id(region)
    label = place.strip() or region.strip()
    key = "".join(label.casefold().split())
    zone = _ZONES.get(rid)
    if place.strip() or not zone:
        matches = [(bool(z), len(alias), name, z or _ZONES.get(name)) for name, z, aliases in _CITIES
                   for alias in aliases.casefold().split() if alias in key]
        if matches:
            _, _, rid, zone = max(matches)
    local = instant.astimezone(ZoneInfo(zone)) if zone else instant.astimezone()
    if not zone:
        season = "当地时节"
    elif rid in {"sg", "my", "vn", "th", "id", "ph"} or zone in {"Pacific/Honolulu", "Australia/Darwin"}:
        season = "热带全年温暖"
    else:
        offset = 2 if rid in {"nz", "au", "za", "br", "ar"} else 0
        season = ("冬季", "春季", "夏季", "秋季")[(local.month // 3 + offset) % 4]
    return {
        "place": label, "region_id": rid, "date": local.date().isoformat(), "season": season,
        "timezone": zone or "device", "time": local.strftime("%H:%M"),
    }


def contexts(regions: list[str], place: str = "", *, now: datetime | None = None) -> dict[str, dict[str, str]]:
    moment = now or datetime.now(UTC)
    return {r: local_context(r, place if len(regions) == 1 else "", now=moment) for r in regions}


def skeleton() -> dict[str, str]:
    # Compatibility identifier for older history, editor and resume paths. No template is selected.
    return {"id": "FREE", "name": "自由文案", "shortTag": "自由文案", "family": "free"}


def instructions() -> str:
    return SKILL.read_text(encoding="utf-8").split("---", 2)[-1].strip()


def setting(context: dict[str, str]) -> str:
    if context["timezone"] == "device":
        return f"地点　{context['place']}。设备参考日期　{context['date']}，按目标地理解时节。"
    return f"地点　{context['place']}。当地时间　{context['date']} {context['time']}，{context['season']}。"


def natural_duration(spoken: str, characters: int, ceiling: int = MAX_SECONDS) -> int:
    """Estimate delivery from the actual lines, leaving room for breaths and reactions."""
    pauses = re.findall(r"[。！？!?…\n]+|[，、,；]+", spoken.strip())
    pause_time = sum(0.18 if p[0] in "，、,；" else 0.4 for p in pauses)
    seconds = math.ceil(characters / TARGET_RATE + pause_time)
    return min(MAX_SECONDS, ceiling, max(4, seconds))


# Check the channel, not the story. Ages, prices and sizes are ordinary numbers.
_PRIVATE = re.compile(
    r"私[信讯訊聊]|私我|[发發][我給给你您她他]*私消息|站[内內]信|[后後]台[找聯联敲私]|"
    r"(?:加|留|报|報|[发發]我|[联聯]系)(?:一下|下|个|個|上)?(?:我的?|你的?|您的?|花花的?)?"
    r"(?:微信|手机号|手機號|电话|電話|WhatsApp|Line\b|[联聯][系絡]方式)|"
    r"(?<![a-z])[DP]M(?![a-z])", re.I,
)
_CODE = re.compile(
    r"(?:(?<!平安)[扣抠摳]|[评評][论論][区區]?|留言|底下|打出|打[个個]|回[复覆]|刷[个個])"
    r"[里裏裡底下写寫打上个個留言:]*([0-9一二三四五六七八九零〇]+)"
    r"(?![0-9一二三四五六七八九零〇]|[下句声聲起个個颗顆只件天位条條对對次款岁歲元万萬块塊号號寸码碼]|圈口|公[分厘])"
)


def channel_issue(*fields: str) -> str | None:
    for field in fields:
        text = unicodedata.normalize("NFKC", str(field or ""))
        compact = re.sub(r"[\s\u200b-\u200f\ufeff「」『』“”\"'·]+", "", text)
        if _PRIVATE.search(compact):
            return "请只邀请观众在评论区或底下留言，去掉其他联系渠道和联系方式。"
        for match in _CODE.finditer(compact):
            if match[1] not in {"111", "888", "一一一", "八八八"}:
                return "可以直接在评论区聊需求。若用数字口令，只选 111 或 888。"
    return None


def delivery_issue(item: dict[str, Any]) -> str | None:
    if item.get("skeleton_id") != "FREE":
        return None
    if int(item.get("duration") or 0) > MAX_SECONDS:
        return f"自由文案最长 {MAX_SECONDS} 秒，请调整后再生成。"
    return channel_issue(item.get("title", ""), item.get("copywriting", ""), item.get("video_prompt", ""))


def prompt(
    context: dict[str, str], feedback: str = "", *, ceiling: int = MAX_SECONDS,
    plan: dict[str, Any] | None = None,
) -> str:
    limit = f"本条视频最多 {ceiling} 秒，按自然语速给画面和停顿留时间。\n" if ceiling < MAX_SECONDS else ""
    brief = ""
    if plan:
        brief = (
            f"{selected_examples(plan)}"
            f"已选题目　{plan['subject']}\n写给　{plan['audience']}\n"
            f"值得拍的原因　{plan['reason']}\n希望听到的留言（设想）　{plan['reply']}\n"
            "把入选的开头和看点写进正文。对照上面的原话，先听听是谁在说、谁会接、观众在等哪一句。"
            "保留其中最抓人的做法，写出属于这次的具体话和动作。不要念参考分析、评论统计或冒充真实顾客见证。"
            "如果改成谁来摆几件货请人选都一样，就回到开头重想。"
            "花花直接招呼为自己做选择的姐姐。最吸引人的话往前说，听第一遍就知道这条值得看在哪儿。"
            "选题里绕弯的铺垫、牵强的场景，可以换掉或删掉。镜头能看懂的动作，留给画面。"
            "按题目选合适的翡翠。聊逛展体验也可以，不必另加热门单品或尺寸问题。"
            "让她有理由在评论区开口。比如她想来现场挑、亲自试戴，最想先问的可能就是展厅在哪儿。\n"
        )
    return (
        f"{instructions()}\n\n{setting(context)}\n{limit}{brief}"
        "交付 JSON，title 是标题，copywriting 是完整中文口播。若需标明说话人，可分行标「角色名：」。"
        + (f"\n请调整　{feedback}" if feedback else "")
    )


def storyboard_prompt(item: dict[str, Any], ratio: str, feedback: str = "") -> str:
    plan = item.get("topic_plan") or {}
    reason = plan.get("reason")
    examples = selected_examples(plan)
    if examples:
        examples += "只借与定稿相符的表演、动作和停顿。别把定稿里没有的原例台词、人物、商品或活动带进镜头。\n"
    context = (
        f"选题缘由（不念出、不加字幕，定稿已舍弃的情节不要再补拍）　{reason}\n" if reason else ""
    )
    wrist_note = (
        "手表与手镯不能同腕或融合，右腕戴表时左腕戴镯，也可先摘表再在右腕戴镯。\n"
        if re.search(r"镯|鐲|圈口|手[表錶]|腕[表錶]|戴[表錶]|手串|手[链鏈]", item["copywriting"])
        else ""
    )
    return (
        f"将下面的文案拍成 {ratio}、{item['duration']} 秒的短视频。{setting(item['local_context'])}\n"
        f"{examples}{context}"
        "花花的样貌和穿搭沿用@图片1，场景顺应当地时节。按原稿安排人物、情绪和镜头，自由留白。"
        "分镜只负责呈现定稿，口播按顺序逐字保留，角色标签不念。没有标说话人时默认为花花。"
        "「第一点：」「你看：」这类冒号前的口播也要照念。\n"
        "室外门头和室内展厅分开拍，画面硬切时口播可以连续。按定稿展示货品，别让无关单品抢镜。\n"
        f"{wrist_note}"
        "用动作、停顿和反应拍清楚原稿最吸引人的地方，不补编生活场景或选购难处。"
        "让有同样需要的观众愿意开口。只在评论区接话，不新增导流字幕、联系方式或承诺。\n"
        "邀请到展厅时，把展厅全景拍清楚，别只在人物背后露一角。给观众时间看清实物。提到不同款式，镜头对准相应的货。"
        "邀请姐姐现场试戴时，拍姐姐本人挑选、试戴的效果，花花在旁招呼或递货。"
        "若邀请观众留言看某样东西，让她先看见值得问的细节，邀请时画面和承诺对得上。"
        "展示可以和对白同时进行，时机和长短按故事决定。\n"
        "选一个观众最有共鸣的瞬间，在该镜的 visual 里拍出邀请观众点小心心的动作，给观众留一拍回应。"
        "想清楚这颗心表达了什么，动作和时机由你设计。"
        "原稿有点赞邀请就配合那句拍，没有就只用画面表达。不要遮挡翡翠或打断留言邀请。\n"
        "输出 video_prompt 对象。setup 为全片设定。shots 按顺序列出镜头，end_sec 为结束秒数，"
        "从零连续覆盖至片尾。visual 写画面，voice 写角色名加同步对白或画外音，speech 写此镜的原话。"
        "无台词时 voice 写无台词且 speech 为空串。\n"
        f"定稿\n{item['copywriting']}" + (f"\n请修复分镜　{feedback}" if feedback else "")
    )


_HEART = re.compile(
    r"小心心|比(?:了?一?[个個])?心|[点點][赞讚贊]|[❤♡♥🫶]"
    r"|[点點按戳送亮].{0,5}(?:[红紅爱愛]心|心心)|[红紅爱愛]心.{0,6}(?:亮起|跳[动動]|[闪閃]烁|[点點]亮)"
)


def ensure_heart_shot(prompt: str) -> str:
    """Backfill a missed visual cue in a newly generated shot, never in speech or user edits."""
    shots = list(storyboard_format.SHOT_RE.finditer(prompt))
    candidates = []
    for i, shot in enumerate(shots):
        end = shots[i + 1].start() if i + 1 < len(shots) else len(prompt)
        body = prompt[shot.end():end]
        voice = storyboard_format.VOICE_RE.search(body)
        marker = voice or storyboard_format.SILENT_RE.search(body)
        if not marker:
            continue
        visual = body[:marker.start()].rstrip()
        if _HEART.search(visual):
            return prompt
        line = voice["text"] if voice else ""
        # Follow a spoken invitation first. Otherwise favour a look to camera
        # before the invitation to comment, without moving an existing cut.
        rank = (
            bool(_HEART.search(line)), not re.search(r"留言|[评評][论論]|底下|扣", line),
            bool(re.search(r"好看[吗嗎]|喜[欢歡][吗嗎]|值不值|[你您][呢覺觉]|[对對]不[对對]", line)),
            bool(re.search(r"看向镜头|直视镜头|望向镜头|对视|花花", visual)),
            -abs(i - (len(shots) - 1) / 2),
        )
        candidates.append((rank, shot.end() + len(visual)))
    if not candidates:
        return prompt
    _, pos = max(candidates)
    if re.search(r"(?:无|無|不要|不用|不加|禁止)(?:任何)?(?:点赞|點讚|爱心|愛心|红心|紅心)?(?:动画|動畫|特效)", prompt):
        cue = " 展示清楚后，花花用拇指和食指轻轻比心，给想点小心心的姐姐留一拍，不加动画。"
    else:
        cue = " 画面留白处浮现一颗手绘红心，指尖轻点后亮起，停一拍邀请观众点小心心，避开人脸和翡翠。"
    return prompt[:pos] + cue + prompt[pos:]
