"""Local Mandarin reading notes. User edits survive application updates."""
from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path

from showroom_copy.wording import simplified_speech

_DEFAULTS = {"画册": "huà cè", "图册": "tú cè", "缅甸": "miǎn diàn"}
_WRITE_LOCK = threading.Lock()


def lexicon_path() -> Path:
    root = Path(__file__).resolve().parents[1]
    return Path(os.getenv("FVIDEO_WORKSPACE") or root / "workspace/fvideo_app") / "pronunciation_terms.json"


@lru_cache(maxsize=1)
def _valid_syllables() -> set[str]:
    from pypinyin.constants import PINYIN_DICT
    from pypinyin.contrib.tone_convert import to_normal

    return {to_normal(s) for s in {p for readings in PINYIN_DICT.values() for p in readings.split(",")}}


def _word(value: str) -> str:
    word = simplified_speech(value.strip())
    if not re.fullmatch(r"[\u3400-\u9fff]{1,24}", word):
        raise ValueError("请输入 1–24 个汉字。")
    return word


def _reading(word: str, text: str) -> str:
    from pypinyin.contrib.tone_convert import to_normal, to_tone

    parts = unicodedata.normalize("NFC", text.lower()).split()
    if len(parts) != len(word):
        raise ValueError(f"「{word}」需要 {len(word)} 个音节，每个字的拼音用空格分开。")
    result = []
    for part in parts:
        if not re.fullmatch(r"[a-züāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ]{1,7}[1-5]?", part) or len(
            re.findall(r"[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ1-5]", part)
        ) > 1:
            raise ValueError(f"请检查拼音「{part}」，例如 huà cè 或 hua4 ce4。")
        syllable = to_tone(part)
        if to_normal(syllable) not in _valid_syllables():
            raise ValueError(f"「{part}」不是单个拼音音节。")
        result.append(syllable)
    return " ".join(result)


def _changes(path: Path) -> dict[str, str | None]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("易错词库格式有误，请检查 pronunciation_terms.json。")
    entries = {}
    for key, value in raw.items():
        word = _word(key)
        entries[word] = None if value is None else _reading(word, str(value))
    return entries


@lru_cache(maxsize=8)
def _load(path: Path, revision: int) -> dict[str, str]:
    entries = _DEFAULTS | _changes(path)
    return {k: v for k, v in entries.items() if v}


def reading_notes() -> dict[str, str]:
    path = lexicon_path()
    try:
        return _load(path, path.stat().st_mtime_ns)
    except FileNotFoundError:
        return _DEFAULTS


def save_note(word: str, pinyin: str | None) -> dict[str, str]:
    word = _word(word)
    with _WRITE_LOCK:
        path = lexicon_path()
        changes = _changes(path)
        if pinyin is None and word not in _DEFAULTS:
            changes.pop(word, None)
        else:
            changes[word] = None if pinyin is None else _reading(word, pinyin)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(changes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        _load.cache_clear()
        return reading_notes()
