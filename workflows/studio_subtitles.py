"""Prepare Studio's downloadable captions separately from the editable script and the video."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

from transports.media_pool import MediaProcessPool as Media

logger = logging.getLogger(__name__)


def _inputs(job: dict, state: dict) -> dict[str, Any]:
    return {
        "region": str(job.get("region") or next(iter(state.get("regions") or []), "")),
        "zh_text": str(job.get("copywriting") or "").strip(),
        "en_text": str(job.get("english_copywriting") or "").strip(),
        "duration": float(job.get("duration") or state.get("duration") or 0),
        "ratio": str(job.get("ratio") or state.get("ratio") or "9:16"),
        "video_prompt": str(job.get("video_prompt") or ""),
    }


def _key(values: dict) -> str:
    # Bump when the styled subtitle defaults change. Existing video sidecars stay untouched.
    inputs = {"style": "lanting-tc-demibold-13-10-preserve-dialogue", **values}
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def prepare_subtitles(job: dict, state: dict) -> None:
    """Persist a draft with the plan. Never use a draft as an ASR-aligned sidecar."""
    job.pop("draft_subtitles", None)
    if not job.get("copywriting") or not job.get("video_prompt") or job.get("status") == "done":
        return
    try:
        values = _inputs(job, state)
        job["draft_subtitles"] = {"key": _key(values), "files": Media.build_subtitle_files(**values)}
    except Exception:
        # A caption issue must not abort the paid script generation or discard its result.
        logger.warning("Could not prepare captions for job %s", job.get("id"), exc_info=True)


def read_subtitle_sidecar(job: dict, state: dict, language: str) -> str:
    raw = job.get(f"subtitle_{language}_path")
    if not raw:
        return ""
    try:
        path = Path(raw).resolve(strict=True)
        roots = [Path(p).resolve().parent for p in (job.get("output_path"), job.get("original_output_path")) if p]
        if state.get("outputs_dir"):
            roots.append(Path(state["outputs_dir"]).resolve())
        if not any(path.is_relative_to(root) for root in roots):
            return ""
        if path.suffix.lower() != ".srt" or not path.is_file() or path.stat().st_size > 2_000_000:
            return ""
        text = path.read_text(encoding="utf-8-sig")
        return text if Media._read_srt_segments(text) else ""
    except (OSError, ValueError, RuntimeError, TypeError):
        return ""


def download_subtitles(job: dict, state: dict, options: dict | None = None) -> dict:
    """Read an existing time track, or build an estimate without calling any providers."""
    values = _inputs(job, state)
    options = dict(options or {})
    zh_srt, en_srt = (read_subtitle_sidecar(job, state, lang) for lang in ("zh", "en"))
    if not options and not zh_srt and not en_srt:
        draft = job.get("draft_subtitles") or {}
        if draft.get("key") == _key(values) and draft.get("files"):
            return {"ok": True, "files": {k: v for k, v in draft["files"].items() if k != "bilingual.srt"}, "timing": "estimated"}

    def comparable(text: str) -> str:
        return re.sub(r"\s+", "", Media.subtitle_display_text(Media.convert_chinese_script(text, "zh_hans")))

    zh = options.pop("subtitle_text", None)
    en = options.pop("english_subtitle_text", None)
    saved_zh = "".join(line for _, _, line in Media._read_srt_segments(zh_srt))
    saved_en = "".join(line for _, _, line in Media._read_srt_segments(en_srt))
    if zh is not None and comparable(zh) != comparable(values["zh_text"]) and (
        not saved_zh or comparable(zh) != comparable(saved_zh)
    ):
        values["zh_text"] = zh.strip()
        zh_srt = en_srt = ""
        if not en:
            values["en_text"] = ""
    if en and en.strip() != values["en_text"] and (not en_srt or comparable(en) != comparable(saved_en)):
        values["en_text"] = en.strip()
        en_srt = ""
    source = job.get("subtitle_timing_source")
    timing = "estimated"
    if zh_srt:
        if source in ("asr_aligned", "asr_direct"):
            timing = "aligned"
        elif not source or source == "saved":
            timing = "saved"
    files = Media.build_subtitle_files(**values, **options, zh_srt=zh_srt, en_srt=en_srt)
    return {"ok": True, "files": files, "timing": timing}
