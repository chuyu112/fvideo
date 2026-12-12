"""Shared content rules for showroom drafts. Keep source cases and asset names intact."""

import re

SHOWROOM_WORDING = (
    "拾花集珠宝可以在全球各地开展厅，主理人和访客都可以介绍当地展厅。具体开业时间和地址以本批资料为准。"
    "标题、口播和分镜都围绕展厅内选货、试戴或展示。不要提互联网或远程购买渠道。"
    "如需说光线，用“自然光下看底子和通透”，不指定靠窗的位置。"
)
_FORBIDDEN = re.compile(r"[线線綫]上|[网網][络絡路上]|窗[边邊邉]")
_SPACING = re.compile(r"[\s\u200b-\u200d\ufeff]+")


def wording_issue(text):
    if _FORBIDDEN.search(_SPACING.sub("", text)):
        return "出现禁用词，请改写。" + SHOWROOM_WORDING
    return None


def check_wording(text):
    issue = wording_issue(text)
    if issue:
        raise ValueError(issue)
    return text


def draft_wording_issue(item):
    # Inspect deliverables, not old skeleton snapshots, attachment paths or usage history.
    for key in ("title", "hook", "cta_keyword", "copywriting", "english_copywriting", "creative_brief", "video_prompt"):
        issue = wording_issue(str(item.get(key) or ""))
        if issue:
            return issue
    parts = ("guest_copy", "pivot_line", "spokesperson_copy")
    return wording_issue("".join(str(item.get(key) or "") for key in parts))


MIN_OPENING_CHARS = 20
OPENING_LINE_RULE = (
    "首句把国家或地区自然放进一整句有内容的长句里，建议 24 到 36 个发声字，"
    f"至少 {MIN_OPENING_CHARS} 字。开头直接说一件出人意料的事、选择上的反差或能给顾客的实惠，"
    "同一句交代具体发生了什么、为什么值得听。可用逗号连接完整意思，一口气说完。"
    "不单独喊地名或称呼，不寒暄，不用短句、空话或只报有大事的悬念开头。"
    "提到几件事就要在全文逐件兑现。展厅开业可接顾客能挑到什么，不虚构日期、活动、价格。"
)

_STOP = re.compile(r"[。！？!?…；;\n\r]|(?<![0-9])\.(?![0-9])")
_GREETING = re.compile(
    r"^(?:[\u3400-\u9fff]{0,8}的?)?(?:姐[姐妹]|姊妹|姐妹|朋友|翠友|家人|各位|大家|老[板闆])"
    r"(?:[們们]|仔|呀|啊|好|早|[你妳您]好|大家好|早[安晨])*[，,、：:！!。\s]*$"
)
_GENERIC = re.compile(
    r"^(?:各位|大家|嗨|哈[囉啰喽]|[你妳您]好|姐[姐妹](?:[你妳您]好|早安)|[\w]{1,7}的?姐[姐妹][們们]?大家好)"
    r"(?:[，,、：:！!。\s]|$)|^姐[姐妹][你妳您]好"
)
_DETAIL = re.compile(
    r"翡翠|拾花集|展[厅廳]|手[镯鐲串链鏈鍊]|玉[镯鐲]|吊[坠墜]|[项項][链鏈鍊]|戒[指面]|耳[环環饰飾釘钉]|胸[針针]|"
    r"平安扣|[观觀]音|佛公|[镯鐲]子|[预預]算|[顏颜]色|[飘飄]花|通透|圈口|底子|[显顯]白|[試试]戴|上[身手]|"
    r"[揀挑選选买買]到|[戴襯衬配]上|[省差]了|[價价]差|[开開][幕業业]|[專专][櫃柜]|[顯显]得"
)


def first_sentence(text):
    """Keep the entire connected sentence, including commas and its closing punctuation."""
    text = text.strip()
    stop = _STOP.search(text)
    return text[:stop.end()].strip() if stop else text


def opening_issue(text):
    opening = first_sentence(text)
    clauses = [part.strip(" 「」“”『』") for part in re.split(r"[，,：:]", opening)]
    lead = clauses[0]
    if _GREETING.fullmatch(lead) or _GENERIC.search(opening):
        return "第一句不要用称呼或问候开场，直接讲发生了什么、顾客能得到什么。"
    if sum(ch.isalnum() for ch in opening) < MIN_OPENING_CHARS:
        return f"第一句太短，请把看点和结果连起来说成至少 {MIN_OPENING_CHARS} 个发声字的完整长句。"
    if any(sum(ch.isalnum() for ch in part) < 4 for part in clauses):
        return "第一句切得太碎，请把地区、看点和结果连起来说。"
    if not _DETAIL.search(opening) or re.search(r"(?:大事|消息|秘密|事情|好事|惊喜|驚喜|一件事|告[訴诉]大家|一定要看|千[万萬][别別]错过)[了啦啊呀！!。]*$", opening):
        return "第一句缺少具体看点，请直接讲清展厅发生了什么、选款的反差或实惠。"
    return None
