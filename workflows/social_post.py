"""Plain-text publishing copy. Never send the post or hashtags to the video or subtitle renderer."""
from __future__ import annotations

import re
from pathlib import Path

from transports.media_pool import MediaProcessPool as Media
from workflows.delivery_names import companion_path

HASHTAGS = "#翡翠 #台湾 #翡翠手镯 #翡翠吊坠 #翡翠珠宝"
_REGION_TAG_MAP = {
    "tw": "台湾", "台湾": "台湾", "台灣": "台湾",
    "sg": "新加坡", "新加坡": "新加坡",
    "hk": "香港", "香港": "香港",
    "my": "马来西亚", "马来西亚": "马来西亚", "馬來西亞": "马来西亚",
    "vn": "越南", "越南": "越南",
    "th": "泰国", "泰国": "泰国", "泰國": "泰国",
    "ca": "加拿大", "加拿大": "加拿大",
    "au": "澳大利亚", "澳大利亚": "澳大利亚", "澳大利亞": "澳大利亚", "澳洲": "澳大利亚",
    "us": "美国", "美国": "美国", "美國": "美国",
    "uk": "英国", "英国": "英国", "英國": "英国",
    "jp": "日本", "日本": "日本",
    "nz": "新西兰", "新西兰": "新西兰", "新西蘭": "新西兰", "纽西兰": "新西兰", "紐西蘭": "新西兰",
    "global": "全球华人", "全球华人": "全球华人", "全球華人": "全球华人",
}


def hashtags_for_region(region: str | None) -> str:
    raw = str(region or "").strip()
    if not raw or raw.upper() == "TVC":
        return "#翡翠 #翡翠手镯 #翡翠吊坠 #翡翠珠宝"
    tag = _REGION_TAG_MAP.get(raw.lower()) or _REGION_TAG_MAP.get(raw) or raw
    return f"#翡翠 #{tag} #翡翠手镯 #翡翠吊坠 #翡翠珠宝"
SOCIAL_BRIEF = (
    "另写 social_copy，供这条视频发布到社交平台，使用本地读者日常的中文和当地繁简体。"
    "开头用一句完整自然的话点出片里最吸引人的具体选择、反差或难得的好处。"
    "正文只围绕这条视频里的一个细节展开，让读者知道为什么值得看，最后提一个容易回答的问题，"
    "或沿用原片的留言关键词和领取内容。分两三段，约 60 到 120 字，保留自然标点。"
    "不照抄口播、分镜或品牌口号，不编造级别、价格、库存、地点或顾客经历。"
    "只输出正文，不写字段标题、时间码和话题标签。不要把发布文案写进口播、字幕或视频提示词。"
)


def post_path(video: Path) -> Path:
    return companion_path(video, "social_copy_path")


def _compare(text: str) -> str:
    return re.sub(r"[\W_]+", "", Media.convert_chinese_script(text, "zh_hans"))


def _local_post(source: str) -> str:
    """Edited captions and older tasks may have no matching writer draft. Use only surviving details."""
    text = _compare(source)
    if not re.search(r"翡翠|玉镯|手镯|镯子|平安扣|吊坠|飘花|拾花集|戒指|耳环|耳钉", text):
        return ""
    if re.search("手镯|玉镯|镯|圈口", text):
        if "清透" in text and re.search("气色|显白|手白|肤色", text):
            intro = "担心戴翡翠手镯会显老？看看这只清透的镯子上手后，手背的肤色有什么变化。"
        elif re.search("两只|两款|这两|一只.*一只", text):
            intro = "如果只能留一只，你会选视频里的哪只翡翠手镯？"
        else:
            intro = "挑翡翠手镯，你第一眼看颜色，还是更在意戴上手的感觉？"
        if "浅绿" in text and "清亮" in text:
            detail = "一只水头清亮，一只浅绿温润。先选出你最喜欢的，再看看上手后会不会改主意。"
        elif "圈口" in text:
            detail = "挑到喜欢的颜色，记得再试试圈口。手腕轻轻一转，戴起来舒不舒服，自己最清楚。"
        else:
            detail = "想想你最常穿的那套衣服，换成这只手镯来搭，你会想天天戴吗？"
    elif re.search("吊坠|平安扣", text):
        piece = "平安扣" if "平安扣" in text else "翡翠吊坠"
        intro = f"这枚{piece}，你会配一条细链，还是一根素绳？"
        detail = "把平常最爱穿的那件衣服想一想，领口的高低、衣服的颜色，都会影响你想怎么搭。"
    else:
        piece = next((p for p in ("戒指", "耳环", "耳钉", "飘花") if p in text), "翡翠")
        intro = f"挑{piece}的时候，哪一个细节会让你忍不住多看一眼？"
        detail = "先看颜色，再看光落在翡翠上的样子。看到最后，你最喜欢的还是第一眼看中的那件吗？"
    match = re.search(r"(?:留言|底下留|评论区留|留)(?:言)?(六六六|666|八八八|888|加一|新款|翡翠|图册|画册)", text)
    if match and re.search("图册|画册", text):
        book = "画册" if "画册" in text else "图册"
        detail += f"\n\n想看更多款式，留言「{match[1]}」，我把翡翠{book}发给你。"
    return f"{intro}\n\n{detail}"


def render_post(job: dict, zh_srt: str = "") -> str:
    """Use the model's companion post only while the spoken content still matches."""
    planned = str(job.get("copywriting") or "").strip()
    spoken = "".join(line for _, _, line in Media._read_srt_segments(zh_srt)) or planned
    body = str(job.get("social_copy") or "").strip()
    body = re.sub(r"[#＃][\w-]*", "", body).strip()
    body = re.sub(r"^(?:发布文案|發布文案|正文|social_copy)\s*[:：]\s*", "", body)
    if (not body or not planned or _compare(spoken) != _compare(planned)
            or _compare(body) == _compare(spoken) or "-->" in body or len(body) > 500):
        body = _local_post(spoken)
    if not spoken and job.get("region") == "TVC":
        # TVC is silent. Only use the actual ordered jade palette from the approved looks.
        colors = re.findall(r"｜LOOK [0-9]+｜[^｜\n]+ × ([^｜\n]{1,20})｜", str(job.get("video_prompt") or ""))
        if colors:
            opening = (f"从{colors[0]}到{colors[-1]}，哪一套让你想按下暂停？" if len(colors) > 1
                       else f"一身造型都围绕{colors[0]}来搭，你最先注意到哪件翡翠？")
            body = (f"{opening}\n\n看看耳畔、锁骨和手腕上呼应的颜色。"
                    "如果只选一件带进日常穿搭，你会选耳坠、吊坠，还是手镯？")
    if not body:
        return ""
    body = Media.convert_chinese_script(body, Media.subtitle_script_for_region(job.get("region")))
    tags = hashtags_for_region(job.get("region"))
    return f"{body.strip()}\n\n{tags}\n"


def write_post(video: Path, job: dict, zh_srt: str = "") -> Path | None:
    text = render_post(job, zh_srt)
    if not text:
        return None
    target = post_path(video)
    with target.open("x", encoding="utf-8") as stream:
        try:
            stream.write(text)
            stream.flush()
        except OSError:
            target.unlink(missing_ok=True)
            raise
    return target
