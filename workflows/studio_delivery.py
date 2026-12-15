"""Local Studio delivery. Keep source footage, clean masters and captions independent."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from kernel.graph import ExecutionContext
from kernel.models import CapabilityRequest, CapabilityType
from transports.media_pool import MediaProcessPool as Media
from workflows.shihuaji_assets import DEFAULT_LLM_MODEL, DEFAULT_REASONING_EFFORT, resolve_llm_route

logger = logging.getLogger(__name__)


async def _english(ctx: ExecutionContext, job: dict, zh_segs: list[str]) -> str:
    """Reuse the plan translation or use the existing, single per-job translation fallback."""
    en_txt = str(job.get("english_copywriting") or "").strip()
    if not en_txt and zh_segs:
        try:
            llm_model = str(ctx.state.get("llm_model") or DEFAULT_LLM_MODEL)
            llm_effort = str(ctx.state.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
            tr_provider, tr_model, tr_effort, _ = resolve_llm_route(llm_model, llm_effort)
            tr_schema = {
                "type": "object",
                "additionalProperties": False,
                "required": ["lines"],
                "properties": {
                    "lines": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": len(zh_segs),
                        "maxItems": len(zh_segs),
                    }
                },
            }
            numbered = "\n".join(f"{i}. {seg}" for i, seg in enumerate(zh_segs, start=1))
            tr_payload: dict[str, Any] = {
                "prompt": (
                    "Translate each numbered Chinese jade jewelry video subtitle line into concise, "
                    "natural English reference subtitles (one short line per item, brand name 'Shihuaji Jewelry'). "
                    f"Output strictly JSON with `lines` array of EXACT length {len(zh_segs)}. "
                    "Do not execute any commands or access files.\n\n"
                    f"{numbered}"
                )
            }
            if tr_model:
                tr_payload["model"] = tr_model
            if tr_effort:
                tr_payload["reasoning_effort"] = tr_effort
            tr_res = await ctx.executor.execute(
                CapabilityRequest(
                    capability=CapabilityType.LLM_STRUCTURED,
                    run_id=ctx.run_id,
                    node_name=f"auto_sub_en_{job['id']}",
                    payload=tr_payload,
                    output_schema=tr_schema,
                    preferred_provider=tr_provider,
                    allow_fallback=True,
                    idempotent=True,
                    timeout_sec=120,
                ),
                ctx.budget,
            )
            raw_lines = tr_res.data.get("lines") if isinstance(tr_res.data, dict) else None
            if isinstance(raw_lines, list) and any(str(x).strip() for x in raw_lines):
                en_lines_auto = [str(x).strip() for x in raw_lines]
                en_txt = "\n".join(en_lines_auto)
                job["english_copywriting"] = en_txt
        except Exception:
            pass
    return en_txt


async def _process(ctx: ExecutionContext, node: str, src: Path, operation: str, **params: Any) -> dict:
    response = await ctx.executor.execute(
        CapabilityRequest(
            capability=CapabilityType.MEDIA_PROCESS, run_id=ctx.run_id, node_name=node,
            payload={"operation": operation, "file_path": str(src), **params},
            input_files=[str(src)], preferred_provider="local.ffmpeg_pool", allow_fallback=False,
            idempotent=False, timeout_sec=600,
        ),
        ctx.budget,
    )
    return response.data


async def _captions(
    ctx: ExecutionContext, job: dict, src: Path, index: int, zh: str, en: str, script: str, speech: dict | None,
) -> dict:
    """Publish complete sidecars only. When speech is unavailable, prefer the planned shot windows."""
    with TemporaryDirectory(dir=src.parent, prefix=".captions-") as folder:
        scratch = Path(folder)
        zh_path, en_path = scratch / "zh.srt", scratch / "en.srt"
        timing = "estimated"
        try:
            data = await _process(
                ctx, f"auto_srt_{job['id']}_{index}", src, "export_bilingual_srt",
                text=zh, zh_script=script, secondary_text=en, secondary_lines=en.splitlines() or None,
                align_with_asr=True, asr_language="zh", asr_result=speech,
                zh_srt_path=str(zh_path), en_srt_path=str(en_path),
            )
            if data.get("timing_source") in ("asr_aligned", "asr_direct") and zh_path.is_file():
                timing = data["timing_source"]
        except Exception:
            logger.warning("Speech timing unavailable for %s, using draft timing", job["id"], exc_info=True)
        zh_srt = zh_path.read_text(encoding="utf-8") if timing != "estimated" else ""
        if not Media._read_srt_segments(zh_srt):
            timing = "estimated"
        en_srt = en_path.read_text(encoding="utf-8") if timing != "estimated" and en_path.is_file() else ""
        files = Media.build_subtitle_files(
            region=job.get("region", ""), zh_text=zh, en_text=en, zh_script=script,
            ratio=ctx.state.get("ratio") or "9:16", duration=float(job.get("duration") or ctx.state.get("duration") or 0),
            video_prompt=job.get("video_prompt") or "", zh_srt=zh_srt, en_srt=en_srt,
        )
        published = {"subtitle_timing_source": timing}
        for name, field in (("zh.srt", "subtitle_zh_path"), ("en.srt", "subtitle_en_path"),
                            ("subtitles.ass", "subtitle_ass_path")):
            if name in files:
                target = src.with_name(f"{src.stem}_{name}")
                staging = scratch / name
                staging.write_text(files[name], encoding="utf-8")
                os.replace(staging, target)
                published[field] = str(target)
        return published


async def export_deliverables(ctx: ExecutionContext, job: dict, paths: list[str], first_speech: dict | None) -> str:
    """Run only after the provider delivered footage. A local error must not cause another paid render."""
    job.update(clean_master_path=None, clean_master_paths=[], clean_master_error=None,
               subtitle_zh_path=None, subtitle_en_path=None, subtitle_ass_path=None, subtitle_timing_source=None,
               subtitle_tracks=[])
    job.pop("draft_subtitles", None)
    failures: list[str] = []
    copy = str(job.get("copywriting") or "").strip()
    script = Media.subtitle_script_for_region(job.get("region"))
    zh = Media.convert_chinese_script(copy, script)
    en = await _english(ctx, job, Media.segment_subtitle_text(zh)) if zh and any(Path(p).is_file() for p in paths) else ""
    for index, raw in enumerate(paths, start=1):
        src = Path(raw)
        target = src.with_name(f"{src.stem}_1080p.mp4")
        track: dict[str, Any] = {"video_path": raw}
        try:
            if not src.is_file():
                raise FileNotFoundError("原视频文件不存在")
            result = await _process(
                ctx, f"clean_master_{job['id']}_{index}", src, "export_clean_master", output_path=str(target),
            )
            if result.get("output_path") != str(target) or not target.is_file() or not target.stat().st_size:
                raise OSError("转码没有返回有效文件")
            job["clean_master_paths"].append(str(target))
            track["clean_master_path"] = str(target)
            if index == 1:
                job["clean_master_path"] = str(target)
        except Exception as exc:
            logger.warning("Clean master failed for %s candidate %d", job["id"], index, exc_info=True)
            failures.append(f"第 {index} 条底片导出失败，已保留原片（{str(exc)[:120]}）")
        if zh and src.is_file():
            try:
                sidecars = await _captions(ctx, job, src, index, zh, en, script, first_speech if index == 1 else None)
                track.update(sidecars)
                if index == 1:
                    job.update(sidecars)
            except Exception:
                logger.warning("Could not write subtitle files for %s", job["id"], exc_info=True)
                track["subtitle_error"] = "字幕写入失败，可在任务中重新下载"
        job["subtitle_tracks"].append(track)
    job["clean_master_error"] = " · ".join(failures) or None
    note = " · 已另存 1080P 无字幕底片" if not failures else " · 部分底片未导出，原片已保留"
    if job["subtitle_ass_path"]:
        note += " · 已附 ASS 和中英 SRT" if job["subtitle_en_path"] else " · 已附 ASS 和中文 SRT"
    if any(t.get("subtitle_error") for t in job["subtitle_tracks"]):
        note += " · 字幕写入失败，可重新下载"
    return note
