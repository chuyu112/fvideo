"""Turn the writer's shot list into the single text format used by Studio and video providers."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator

HEADING = "【逐镜分镜】"
HEADING_RE = re.compile(r"(?m)^[ \t]*【逐[镜鏡]分[镜鏡]】[ \t]*$")
TIME_RANGE = r"(?P<start>\d+(?:\.\d+)?)\s*(?:秒|s)?\s*[-–—~～至−]\s*(?P<end>\d+(?:\.\d+)?)\s*(?:秒|s)"
SHOT_RE = re.compile(
    rf"(?m)^[ \t]*(?:[-*#]+[ \t]*)?[镜鏡][头頭][ \t]*(?P<number>\d+)[ \t]*"
    rf"(?:[（(\[][ \t]*{TIME_RANGE}[ \t]*[）)\]][ \t]*)?[：:][ \t]*(?=\S)"
)
_NAME = r"(?:[\u3400-\u9fff]{1,4}[A-Za-z0-9]?|[A-Za-z][A-Za-z0-9]{0,7})"
_VOICE_KIND = r"(?:同步[对對]白|[画畫]外音|旁白)"
_SILENT_LABEL = r"[无無][台臺][词詞]"
# Keep production notes out of the speaker namespace, including when a note
# precedes a quoted example of dialogue.
_SPEAKER = (
    r"(?!(?:[画畫]面|[镜鏡][头頭]|[导導]演|[读讀]音|拼音|注音|[语語][气氣]|[声聲]音|[台臺][词詞]|"
    rf"{_VOICE_KIND}|[对對]白|配音|口播|字幕|[动動]作|[场場]景|提示|指[导導]|[说說]明|[备備]注|"
    r"音[乐樂]|音效|BGM|SFX|[标標][题題]|文案))"
    + _NAME
)
VOICE_RE = re.compile(
    rf"(?m)^[ \t]*(?P<speaker>{_SPEAKER})[ \t]*{_VOICE_KIND}"
    r'[ \t]*[：:][ \t]*[「“"](?P<text>[^\n]+)[」”"][ \t]*$'
)
SILENT_RE = re.compile(rf"(?m)^[ \t]*{_SILENT_LABEL}[。.]?[ \t]*$")

SUPPORTING_ROLE = (
    r"(?:[华華]人)?(?:富婆|[顾顧]客|客人|(?:珠[宝寶]|[销銷]售)?[顾顧][问問]|[销銷]售[员員]?|"
    r"[导導][购購]|店[员員]|服[务務][员員]|[鉴鑑]定[师師]|[镶鑲]嵌[师師]傅|配角)"
)
_KNOWN_ROLE = rf"(?:花花|姐姐|同事|[妈媽][妈媽]|女[儿兒]|{SUPPORTING_ROLE})[A-Za-z0-9]?"


def _speaker_labels(roles: str) -> re.Pattern[str]:
    return re.compile(
        # Existing two-person scripts also put 富婆 and 花花 in the middle of lines.
        r"(?m)(?:^[ \t]*|(?<=[。！？!?…」” \t])(?=(?:花花|富婆)[ \t]*[：:]))"
        r"(?!\S{1,4}\d[：:]\d\d|https?://)"
        rf"({roles})[ \t]*[：:][ \t]*"
    )


COPY_SPEAKER_RE = _speaker_labels(_KNOWN_ROLE)


def copy_speaker_pattern(video_prompt: str = "") -> re.Pattern[str]:
    """Only add names from structured voice lines, never from prose like 你看：."""
    if not video_prompt:
        return COPY_SPEAKER_RE
    prompt = normalize_storyboard(video_prompt, infer_heading=True)
    names = {m["speaker"] for m in VOICE_RE.finditer(prompt)}
    extra = sorted(name for name in names if not re.fullmatch(_KNOWN_ROLE, name))
    return _speaker_labels("|".join([_KNOWN_ROLE, *map(re.escape, extra)])) if extra else COPY_SPEAKER_RE


def spoken_copy_text(text: str, video_prompt: str = "") -> str:
    """Return the original spoken text without structural speaker tags."""
    return copy_speaker_pattern(video_prompt).sub("", text)


# Structured calls only need to supply each cut once. The public job/video_prompt stays a string.
_VOICES = ("花花同步对白", "花花画外音", "无台词")
_SHOT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["end_sec", "visual", "voice", "speech"],
    "properties": {
        "end_sec": {"type": "number"},
        "visual": {"type": "string", "minLength": 1},
        "voice": {"type": "string", "enum": list(_VOICES)},
        "speech": {"type": "string"},
    },
}
STORYBOARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["video_prompt"],
    "properties": {
        "video_prompt": {
            "anyOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["setup", "shots"],
                    "properties": {
                        "setup": {"type": "string", "minLength": 1},
                        "shots": {"type": "array", "items": _SHOT_SCHEMA, "minItems": 2},
                    },
                },
                # Accept existing text writers as well as the new shot-list response.
                {"type": "string", "minLength": 1},
            ]
        }
    },
}


FREE_STORYBOARD_SCHEMA = deepcopy(STORYBOARD_SCHEMA)
_free_shots = FREE_STORYBOARD_SCHEMA["properties"]["video_prompt"]["anyOf"][0]["properties"]["shots"]
_free_shots["minItems"] = 1
_free_shots["items"]["properties"]["voice"] = {
    "type": "string",
    "pattern": rf"^(?:{_NAME}{_VOICE_KIND}|{_SILENT_LABEL})$",
}


def render_storyboard(
    value: str | dict[str, Any], *, duration: int | None = None, free_copy: bool = False,
) -> str:
    """Render without inventing, merging or dropping dialogue, shots, or time windows."""
    if isinstance(value, str):
        value = value.strip()
        if not value.startswith("{"):
            return normalize_storyboard(value, infer_heading=True)
        # Some writers serialize the object inside the JSON string field.
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ValueError("未能读取分镜列表，请返回完整的分镜对象。") from exc
    schema = FREE_STORYBOARD_SCHEMA if free_copy else STORYBOARD_SCHEMA
    if not isinstance(value, dict) or not Draft202012Validator(schema).is_valid({"video_prompt": value}):
        raise ValueError("分镜字段不完整，请逐镜填写结束秒数、画面、说话方式和台词。")
    setup = value["setup"].strip()
    if not setup or _SECTION_RE.search(setup) or _SHOT_START.search(setup):
        raise ValueError("setup 只写全片设定，每个镜头单独放进 shots。")
    parts = [setup, HEADING]
    start = 0.0
    for i, shot in enumerate(value["shots"], 1):
        # Model calculations can carry extra decimals. Round each shared cut only once.
        end = round(shot["end_sec"], 3)
        if duration is not None and end > duration:
            raise ValueError(f"镜头 {i} 超出了本条 {duration} 秒的总时长。")
        if not start < end < float("inf"):
            raise ValueError(f"镜头 {i} 的结束时间要比上一镜晚。")
        picture = shot["visual"].strip()
        voice = shot["voice"]
        line = " ".join(shot["speech"].splitlines()).strip()
        silent = bool(SILENT_RE.fullmatch(voice))
        if silent and _SILENCE.fullmatch(line):
            line = ""
        if not picture or _SHOT_START.search(picture) or _VOICE_START.search(picture):
            raise ValueError(f"镜头 {i} 的 visual 只写画面和动作，台词单独放到 speech。")
        if silent != (not line):
            raise ValueError(f"镜头 {i} 的说话方式和台词不匹配，无台词镜头请把台词留空。")
        audio = f"{voice}：「{line}」" if line else "无台词"
        if not silent and not VOICE_RE.fullmatch(audio):
            raise ValueError(f"镜头 {i} 请用人物名标注说话人。")
        parts.append(f"镜头 {i}（{start}–{float(end)} 秒）：{picture}\n{audio}")
        start = float(end)
    return "\n\n".join(parts)


# Limit repairs to structural markers. A picture and the words to be spoken remain separate.
_SECTION_RE = re.compile(
    r"(?m)^[ \t#>*_]*[【\[]?逐[镜鏡]分[镜鏡][】\]]?[ \t*_:：]*$"
)
_NUMBER = r"(?:\d{1,4}|[一二三四五六七八九十]{1,3})"
_SHOT_START = re.compile(
    rf"(?im)^[ \t#>*_•-]*[【\[]?[ \t]*(?:(?:[镜鏡][头頭]|shot)[ \t]*(?P<n>{_NUMBER})"
    rf"|第[ \t]*(?P<ord>{_NUMBER})[ \t]*[镜鏡](?:[头頭])?)"
    r"(?=$|[ \t:：、.（(【\[|｜*_\]】—-])"
)
_STAMP = r"(?:\d{1,3}[:：])?\d+(?:\.\d+)?"
_LEADING_TIME = re.compile(
    rf"^[ \t*_:：|｜【\[（(]*(?P<start>{_STAMP})\s*(?:秒|s)?\s*[-–—~～至到−－]\s*"
    rf"(?P<end>{_STAMP})\s*(?:秒|s)?(?=$|[\s、，,:：。|｜】\]）)*_])", re.I
)
_INLINE_AUDIO = re.compile(
    rf"(?<=[。！？；;｜|])\s*(?={_SPEAKER}\s*{_VOICE_KIND}\s*[：:]|{_SILENT_LABEL}。?$)"
)
_INTRO_NOTE = re.compile(r"^(?:全片(?:[说說]明|[设設]定)|[说說]明|[备備]注|注)[：:]")
_VOICE_START = re.compile(
    rf"(?m)^[ \t#>*_•-]*(?:[台臺][词詞][ \t：:]*)?[【（(]?({_SPEAKER})[ \t（(]*"
    rf"({_VOICE_KIND})[】）)*_ \t]*[：:][ \t*_]*"
)
_SILENCE = re.compile(r"(?:[台臺][词詞]\s*[：:]\s*)?[无無](?:[台臺][词詞]|口播)[。.]?")
_EXTRA_LABEL = re.compile(
    rf"(?m)^[ \t#>*_•-]*(?:{_SPEAKER})?(?:{_VOICE_KIND}|[台臺][词詞]|口播)\s*[：:]"
)


def unparsed_label(picture_and_sound: str) -> bool:
    picture = SILENT_RE.sub("", VOICE_RE.sub("", picture_and_sound))
    return bool(_SHOT_START.search(picture) or _EXTRA_LABEL.search(picture) or _SECTION_RE.search(picture))


def _number(label: str) -> str:
    if label.isdecimal():
        return str(int(label))
    digits = "一二三四五六七八九"
    if label in digits and len(label) == 1:
        return str(digits.index(label) + 1)
    left, ten, right = label.partition("十")
    if ten and len(left) <= 1 and len(right) <= 1 and "十" not in right:
        return str((digits.index(left) + 1 if left else 1) * 10 + (digits.index(right) + 1 if right else 0))
    return label  # Unclear numbering is rejected by the validator.


def _seconds(stamp: str) -> str:
    minutes, separator, seconds = stamp.replace("：", ":").partition(":")
    if not separator:
        return stamp
    whole, dot, fraction = seconds.partition(".")
    if len(whole) != 2 or int(whole) >= 60:
        return stamp  # Keep invalid timecodes visible for review.
    return f"{int(minutes) * 60 + int(whole)}{dot}{fraction}"


def _shot_line(number: str, tail: str) -> str:
    tail = tail.lstrip(" \t】]*_、.")
    time = _LEADING_TIME.match(tail)
    window = ""
    if time:
        window = f"（{_seconds(time['start'])}–{_seconds(time['end'])} 秒）"
        tail = tail[time.end():].lstrip(" \t)）】]，,")
    tail = tail.lstrip(" \t|｜：:*_—-")
    # Keep a shot title such as “门头开场” even if it was inside the time brackets.
    tail = re.sub(r"^([^：:（(]{1,40})[）)】\]]\s*[：:]", r"\1，", tail)
    return f"镜头 {number}{window}：{tail}"


def _normalize_line(line: str, *, auto_number: int) -> str:
    if VOICE_RE.fullmatch(line) or SILENT_RE.fullmatch(line):
        return line
    if match := _SHOT_START.match(line):
        native = SHOT_RE.match(line)
        if native and (native["start"] or not _LEADING_TIME.match(line[native.end():])):
            return line
        return _shot_line(_number(match["n"] or match["ord"]), line[match.end():])
    if auto_number and _LEADING_TIME.match(line):
        return _shot_line(str(auto_number), line)
    clean = line.strip(" \t*_#•-")
    if _SILENCE.fullmatch(clean):
        return "无台词"
    if match := _VOICE_START.match(clean):
        line_text = clean[match.end():].strip()
        if not line_text or line_text[0] in '「“"':
            return f"{match[1]}{match[2]}：{line_text}"
        return f"{match[1]}{match[2]}：「{line_text}」"
    return line


def normalize_storyboard(prompt: str, *, infer_heading: bool = False) -> str:
    """Accept layout differences without guessing missing words, speakers or times."""
    text = prompt.replace("\r\n", "\n").replace("\r", "\n")
    if infer_heading and "\n" not in text:
        text = text.replace(r"\n", "\n")
    section = _SECTION_RE.search(text)
    if section:
        before, body = text[:section.start()], text[section.end():]
        title = section[0] if HEADING_RE.fullmatch(section[0]) else HEADING
    elif infer_heading and (first := _SHOT_START.search(text)) and _VOICE_START.search(text, first.end()):
        before, body, title = text[:first.start()], "\n" + text[first.start():], HEADING
    else:
        return prompt
    numbered = bool(_SHOT_START.search(body))
    result: list[str] = []
    count = 0
    lines = []
    for raw in body.split("\n"):
        if _SHOT_START.match(raw) or _LEADING_TIME.match(raw):
            lines.extend(_INLINE_AUDIO.split(raw, maxsplit=1))
        else:
            lines.append(raw)
    for original in lines:
        if not count and _INTRO_NOTE.match(original.strip()) and not re.search(
            r'[「“"]|[镜鏡][头頭]\s*\d|[台臺][词詞]|口播|[画畫]外音|[门門][头頭]|\d+\s*秒', original
        ):
            before += original + "\n"
            continue
        line = _normalize_line(original, auto_number=0 if numbered else count + 1)
        shot = _SHOT_START.match(line)
        if shot:
            count += 1
        if result and result[-1].endswith("：") and _SHOT_START.match(result[-1]):
            if not line.strip():
                continue
            if not (shot or _VOICE_START.match(line) or SILENT_RE.match(line) or _EXTRA_LABEL.match(line)):
                result[-1] += re.sub(r"^[画畫]面\s*[：:]\s*", "", line.strip())
                continue
        if result and _VOICE_START.fullmatch(result[-1]) and re.fullmatch(r'[「“"].+[」”"]', line.strip()):
            result[-1] += line.strip()
            continue
        result.append(line)
    return before + title + "\n".join(result)
