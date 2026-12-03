"""Parser and loader for the 24 verified 拾花集 2.1 master templates (P01-P12 + Z01-Z12)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DOC_PATH = PROJECT_ROOT / "docs" / "拾花集24条终版提示词合集_老彭12条+张圆圆12条.md"

_CACHE: dict[str, Any] = {"mtime": None, "items": []}


def _detect_ref_mode(video_prompt: str) -> int:
    return 4 if any(tok in video_prompt for tok in ("图片3", "圖片3", "音频4", "音頻4")) else 3


def _parse_templates_file(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(r"## ((?:P|Z)\d{2})｜([^\n]+)\n(.*?)```text\n(.*?)```", flags=re.S)
    items: list[dict[str, Any]] = []
    for tid, title, meta_block, raw_prompt in pattern.findall(text):
        dur_match = re.search(r"\*\*`?(\d+)s`?\*\*", meta_block)
        duration = int(dur_match.group(1)) if dur_match else 21
        prompt = raw_prompt.strip()
        spoken_segments = [s.strip() for s in re.findall(r"\{([^}]+)\}", prompt) if s.strip()]
        hook = spoken_segments[0] if spoken_segments else ""
        copywriting = "".join(spoken_segments)
        series = "老彭系列" if tid.startswith("P") else "张圆圆系列"
        items.append(
            {
                "id": tid.strip(),
                "series": series,
                "title": title.strip(),
                "duration": duration,
                "ref_mode": _detect_ref_mode(prompt),
                "hook": hook,
                "copywriting": copywriting,
                "video_prompt": prompt,
            }
        )
    return items


def load_master_templates(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or TEMPLATES_DOC_PATH
    if not target.is_file():
        return []
    mtime = target.stat().st_mtime
    if target == TEMPLATES_DOC_PATH and _CACHE["mtime"] == mtime and _CACHE["items"]:
        return list(_CACHE["items"])
    parsed = _parse_templates_file(target)
    if target == TEMPLATES_DOC_PATH:
        _CACHE["mtime"] = mtime
        _CACHE["items"] = parsed
    return list(parsed)


def list_master_template_summaries(path: Path | None = None) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "series": item["series"],
            "title": item["title"],
            "duration": item["duration"],
            "ref_mode": item["ref_mode"],
            "hook": item["hook"],
        }
        for item in load_master_templates(path)
    ]


def get_master_template(template_id: str, path: Path | None = None) -> dict[str, Any] | None:
    key = template_id.strip().upper()
    if not key:
        return None
    for item in load_master_templates(path):
        if item["id"].upper() == key:
            return dict(item)
    return None
