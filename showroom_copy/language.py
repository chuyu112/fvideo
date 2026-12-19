"""Speech rules for the Chinese-speaking showroom audience, independent of filming location."""

import re
import unicodedata

LEGACY_MANDARIN_VOICE = (
    "全片对白、旁白和画外音只说中文普通话（国语），从头到尾按中文定稿逐字说。"
    "参考音频只取花花的音色，画面中的文字不朗读。"
)
MANDARIN_VOICE = (
    "全片对白、旁白和画外音只说中文普通话（国语），按中文定稿完整说一遍，保留原词。"
    "参考音频只取花花的音色，画面中的文字不朗读。"
    "像在柜台边和身旁一位朋友聊天，想到自己的经历时语气放松，看到喜欢的款式时声音自然提亮。"
    "按意思连贯地说，轻重有别，句尾自然收住。画面切换时接着上句话说，换镜不换气。"
)
JAPAN_COPY = (
    "面向在日华人，用简体中文写自然的普通话。可以用“通勤”“百货专柜”“日元”等在日华人常用的中文说法，"
    "不夹日语、假名或日语寒暄，不把台词翻成日语。"
)


def copy_language_rule(market: str) -> str:
    traditional = "口播文案、对白、旁白和画外音直接用繁体中文写。标题、画面描述、镜头指示、声音指示和其他说明用简体中文。"
    if market in {"hk", "香港"}:
        return "全篇说地道香港粤语（广东话），保留粤语用词和语气。" + traditional
    if market in {"tw", "台湾", "台灣", "臺灣"}:
        return "全篇说台湾自然国语（中文普通话），保留台湾日常用语。" + traditional
    if market in {"jp", "日本"}:
        return JAPAN_COPY
    return "面向全球华人，全篇说中文普通话（国语）。口播、对白及当地生活和消费场景用简体中文表达。"


# Kana are checked in spoken content only. Japanese signage in the shot description
# and separately stored subtitle translations are not lines for the speaker.
_KANA = re.compile(r"[ぁ-ゖゝ-ゟァ-ヺヽ-ヿㇰ-ㇿ]")
_LANGUAGE = (
    r"日(?:本)?[语語]|日文|Japanese|[英韩韓泰越法德俄西][语語文]|English|Korean|"
    r"当地[语語]言|當地語言|本地[语語]言|当地母语"
)
_SPEECH = (
    r"口播|[对對][白话話]|旁白|[画畫]外音|配音|[发發][声聲音]|[讲講]解|[语語][种種言]|"
    r"[台臺][词詞]|朗[读讀]|[说說][话話]|[语語]音|[声聲]音"
)
_VOICE_DIRECTION = re.compile(
    rf"(?:用|以|[讲講说說读讀]|切[换換](?:成|到)|改成|[翻譯译]成|{_SPEECH})"
    rf"(?:[:=(【「“]|全程|只|使用|[为為是的]|地道|标准|自然|流利|纯正|純正){{0,6}}"
    rf"(?:{_LANGUAGE})(?!招牌|店招|字幕|[标標][牌识識]|看板)"
    rf"|(?:{_LANGUAGE})(?:[)】的]|自然|女声|男声|同步){{0,3}}(?:{_SPEECH}|[说說讲講])"
    r"|(?:^|[（(【])(?:日(?:本)?[语語]|Japanese)(?:$|[）)】])"
    r"|(?:speak(?:s|ing)?|voice[ -]?over|narrat(?:e|ion)|dialogue|language)\s*(?:in\s*|[:=]\s*)?Japanese\b"
    r"|Japanese\s*(?:voice[ -]?over|speech|dialogue|narration)\b",
    re.IGNORECASE | re.MULTILINE,
)
_NEGATED = re.compile(r"(?:不要|不|严禁|禁止|不可|不能|避免|不得|切勿|勿|不允许)(?:再|改|使|采|让花花|花花|把台词)*$")
_CANTONESE_DIRECTION = re.compile(
    rf"(?:用|[说說讲講]|{_SPEECH}[:为為(]?)(?:地道|香港|港式)*"
    rf"(?:[粤粵][语語]|[广廣][东東][话話])|(?:[粤粵][语語]|[广廣][东東][话話])(?:{_SPEECH})"
)
_SPOKEN_LINE = re.compile(
    r"(?:[画畫]外音|[对對]白|[台臺][词詞]|旁白|口播|花花[说說])\s*[:：]\s*[「“\"『]?([^」”\"』\n；;]+)"
)


def contains_kana(text: str) -> bool:
    return bool(_KANA.search(unicodedata.normalize("NFKC", text)))


def speech_language_issue(copy: str, prompt: str = "", *, cantonese: bool = False) -> str | None:
    """Reject foreign speech without treating the market name as a language."""
    target = "香港粤语" if cantonese else "中文普通话（国语）"
    spoken = "\n".join([copy, *_SPOKEN_LINE.findall(prompt)])
    if contains_kana(spoken):
        return f"口播中含日语假名。请用{target}重写台词，保留当地生活细节。"
    for text in (copy, prompt):
        normalized = re.sub(r"[ \t\u200b]+", "", unicodedata.normalize("NFKC", text))
        patterns = (_VOICE_DIRECTION,) if cantonese else (_VOICE_DIRECTION, _CANTONESE_DIRECTION)
        for pattern in patterns:
            for match in pattern.finditer(normalized):
                if not _NEGATED.search(normalized[max(0, match.start() - 12):match.start()]):
                    return f"口播语言指令与{target}冲突。请将全部对白、旁白和画外音改为{target}。"
    return None
