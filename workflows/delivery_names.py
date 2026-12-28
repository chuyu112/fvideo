"""Use the visible task number, not a take number or a provider id, for all companion files."""
from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

ORIGINAL = "_原片_无字幕"
BILINGUAL = "_成片_中英字幕"
DELIVERY_SUFFIXES = {
    "video_path": ORIGINAL + ".mp4",
    "saved_movie_path": BILINGUAL + ".mp4",
    "social_copy_path": "_发布文案.txt",
    "subtitle_zh_path": "_zh.srt",
    "subtitle_en_path": "_en.srt",
}


def companion_stem(video: Path) -> str:
    """Only the two automatically delivered versions share caption and post files."""
    base = video.parent.name
    if video.stem in {base + ORIGINAL, base + BILINGUAL}:
        return base
    return video.stem


def companion_path(video: Path, field: str) -> Path:
    return video.with_name(companion_stem(video) + DELIVERY_SUFFIXES[field])


def delivery_base(job: dict, original: Path | None = None) -> str:
    if original and re.fullmatch(r"\d{3,}_.+_原片_无字幕", original.stem):
        # Preserve the first exported number and title if a task is reordered.
        return original.stem.removesuffix(ORIGINAL)[:60]
    try:
        number = max(1, int(job.get("index") or 1))
    except (TypeError, ValueError):
        number = 1
    region = str(job.get("region") or "").strip()
    title = str(job.get("title") or (original.stem if original else "")).strip().removesuffix(ORIGINAL)
    if region and title.startswith(region):
        title = title[len(region):].lstrip(" _·｜|-")
    origin = job.get("task_origin") or ""
    label = "_".join(part for part in (origin, region, title) if part)
    label = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', "_", label).strip(" ._")[:36] or "视频"
    return f"{number:03d}_{label}"


def _versions(base: str, ending: str) -> Iterator[str]:
    for version in range(1, 10001):
        suffix = "" if version == 1 else f"_v{version:02d}"
        yield f"{base}{suffix}" + (f"_{ending}" if ending else "")


def version_stem(folder: Path, base: str, ending: str) -> str:
    """Keep the first name short and leave earlier versions (even empty folders) alone."""
    for stem in _versions(base, ending):
        if not os.path.lexists(folder / stem):
            return stem
    raise OSError("没有可用的版本号")


def reserve_delivery_folder(folder: Path, base: str) -> Path:
    """Claim the whole set at once, even when two workers publish the same title."""
    folder.mkdir(parents=True, exist_ok=True)
    for stem in _versions(base, ""):
        target = folder / stem
        try:
            target.mkdir()
        except FileExistsError:
            continue
        return target
    raise OSError("没有可用的版本号")
