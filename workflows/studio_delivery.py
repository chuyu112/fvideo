"""Local Studio delivery. Keep source footage, clean masters and captions independent."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from kernel.graph import ExecutionContext
from kernel.models import CapabilityRequest, CapabilityType
from transports.base import NonRetryableTransportError
from transports.media_pool import MediaProcessPool as Media
from transports.media_pool import resolve_media_binary
from workflows.delivery_names import DELIVERY_SUFFIXES, companion_path, delivery_base, reserve_delivery_folder
from workflows.shihuaji_assets import DEFAULT_LLM_MODEL, DEFAULT_REASONING_EFFORT, resolve_llm_route
from workflows.social_post import write_post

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
            en_lines_raw = [ln.strip() for ln in en.splitlines() if ln.strip()]
            zh_seg_count = len(Media.segment_subtitle_text(zh))
            data = await _process(
                ctx, f"auto_srt_{job['id']}_{index}", src, "export_bilingual_srt",
                text=zh, zh_script=script, secondary_text=en,
                secondary_lines=en_lines_raw if len(en_lines_raw) == zh_seg_count else None,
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
            ratio=ctx.state.get("ratio") or "9:16",
            duration=float(job.get("duration") or ctx.state.get("duration") or 0),
            video_prompt=job.get("video_prompt") or "", zh_srt=zh_srt, en_srt=en_srt, include_ass=False,
        )
        published = {"subtitle_timing_source": timing}
        for name, field in (("zh.srt", "subtitle_zh_path"), ("en.srt", "subtitle_en_path")):
            if name in files:
                target = companion_path(src, field)
                staging = scratch / name
                staging.write_text(files[name], encoding="utf-8")
                os.replace(staging, target)
                published[field] = str(target)
        return published


def publish_original(src: Path, folder: Path, job: dict, index: int) -> Path:
    """Keep the provider cache immutable and isolate each approved take, including repeat exports."""
    base = delivery_base(job)
    if index > 1:
        base += f"_备选{index:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder, prefix=".publishing-") as tmp:
        staged = Path(tmp) / "original.mp4"
        if src.suffix.lower() == ".mp4":
            shutil.copyfile(src, staged)
        else:
            # Keep the original streams. A different container must not just be renamed.
            try:
                subprocess.run(
                    [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-n", "-i", str(src),
                     "-map", "0:v:0", "-map", "0:a?", "-c", "copy", str(staged)],
                    check=True, timeout=120, stderr=subprocess.PIPE,
                )
            except (subprocess.SubprocessError, NonRetryableTransportError) as exc:
                raise OSError("无法无损封装为 MP4，已保留源文件") from exc
        if not staged.stat().st_size:
            raise OSError("原片为空")
        group = reserve_delivery_folder(folder, base)
        target = group / (group.name + DELIVERY_SUFFIXES["video_path"])
        try:
            staged.rename(target)
        except OSError:
            with suppress(OSError):
                group.rmdir()
            raise
    return target


async def _save_bilingual_movie(src: Path, track: dict) -> Path:
    """Burn the two actual sidecars, preserving their independent cue timings."""
    dest = companion_path(src, "saved_movie_path")
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    zh, en = (Path(track[f"subtitle_{lang}_path"]).read_text(encoding="utf-8-sig") for lang in ("zh", "en"))
    if not Media._read_srt_segments(zh) or not Media._read_srt_segments(en):
        raise ValueError("中英文字幕不完整")
    await Media().burn_bilingual_srt(src, dest, zh_srt=zh, en_srt=en)
    if not dest.is_file() or not dest.stat().st_size:
        raise OSError("未生成字幕版视频")
    return dest


def _usable(path: Path) -> bool:
    try:
        return not path.is_symlink() and path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _check_delivery(src: Path, track: dict) -> None:
    missing = []
    for field, suffix in DELIVERY_SUFFIXES.items():
        path = src.parent / (src.parent.name + suffix)
        if track.get(field) != str(path) or not _usable(path):
            missing.append(suffix.lstrip("_"))
    if missing:
        track["delivery_error"] = f"{src.parent.name} 缺少{'、'.join(missing)}"
    else:
        track.pop("delivery_error", None)


def _mark_delivery(job: dict) -> None:
    ready = job["subtitle_tracks"] and not any(
        t.get(key) for t in job["subtitle_tracks"]
        for key in ("delivery_error", "movie_error", "subtitle_error", "social_copy_error")
    )
    job["delivery_status"] = "complete" if ready else "incomplete"


async def export_deliverables(
    ctx: ExecutionContext, job: dict, paths: list[str], first_speech: dict | None, *, captions: bool = True,
    delivery_root: Path | None = None,
) -> str:
    """Run only after the provider delivered footage. A local error must not cause another paid render."""
    job.update(clean_master_path=None, clean_master_paths=[], clean_master_error=None,
               subtitle_zh_path=None, subtitle_en_path=None, subtitle_ass_path=None, subtitle_timing_source=None,
               subtitle_tracks=[], saved_movie_path=None)
    job.pop("draft_subtitles", None)
    copy = str(job.get("copywriting") or "").strip()
    script = Media.subtitle_script_for_region(job.get("region"))
    zh = Media.convert_chinese_script(copy, script) if captions else ""
    en = ""
    def published(src: Path) -> bool:
        # Legacy callers explicitly supply flat paths. A new generation must never
        # write sidecars or a rendered MP4 beside a provider's fallback/cache file.
        return delivery_root is None or (
            src.parent.parent == delivery_root and src.name == src.parent.name + DELIVERY_SUFFIXES["video_path"]
        )

    if zh and any(published(Path(p)) and Path(p).is_file() for p in paths):
        en = await _english(ctx, job, Media.segment_subtitle_text(zh))
    for index, raw in enumerate(paths, start=1):
        src = Path(raw)
        track: dict[str, Any] = {"video_path": raw}
        if not published(src):
            track["delivery_error"] = "分文件夹保存失败，已保留源视频。待补原片、中英字幕成片、发布文案和中英文 SRT"
            job["subtitle_tracks"].append(track)
            continue
        if zh and src.is_file():
            try:
                sidecars = await _captions(ctx, job, src, index, zh, en, script, first_speech if index == 1 else None)
                track.update(sidecars)
                if index == 1:
                    job.update(sidecars)
            except Exception:
                logger.warning("Could not write subtitle files for %s", job["id"], exc_info=True)
                track["subtitle_error"] = "字幕写入失败，可在任务中重新下载"
        if src.is_file():
            try:
                caption = track.get("subtitle_zh_path")
                zh_srt = Path(caption).read_text(encoding="utf-8") if caption else ""
                post = write_post(src, job, zh_srt)
                if post:
                    track["social_copy_path"] = str(post)
                else:
                    track["social_copy_error"] = "发布文案未写入"
            except Exception:
                logger.warning("Could not save publishing text for %s", job["id"], exc_info=True)
                track["social_copy_error"] = "发布文案未写入"
            if zh and track.get("subtitle_zh_path") and track.get("subtitle_en_path"):
                try:
                    movie = await _save_bilingual_movie(src, track)
                    track["saved_movie_path"] = str(movie)
                    # Keep output_path clean for subsequent edits and review.
                    if index == 1:
                        job["saved_movie_path"] = str(movie)
                except Exception:
                    logger.warning("Local bilingual export failed for %s", job["id"], exc_info=True)
                    track["movie_error"] = "中英字幕版压制失败，已保留原片和字幕文件"
            elif zh and not track.get("subtitle_error"):
                track["movie_error"] = "中英文字幕不完整，未生成中英字幕版"
        if delivery_root is not None and captions:
            _check_delivery(src, track)
        job["subtitle_tracks"].append(track)
    if delivery_root is not None and captions:
        _mark_delivery(job)
    note = ""
    if job["subtitle_zh_path"]:
        note += " · 已附中英 SRT 分轨" if job["subtitle_en_path"] else " · 已附中文 SRT"
        if job["subtitle_timing_source"] == "estimated":
            note += "（时间轴为估算）"
    if any(t.get("subtitle_error") for t in job["subtitle_tracks"]):
        note += " · 字幕写入失败，可重新下载"
    if job["saved_movie_path"]:
        note += " · 已保存中英字幕版 MP4"
    for error in dict.fromkeys(t.get("movie_error") for t in job["subtitle_tracks"]):
        if error:
            note += " · " + error
    if any(t.get("social_copy_error") for t in job["subtitle_tracks"]):
        note += " · 发布文案未写入"
    elif any(t.get("social_copy_path") for t in job["subtitle_tracks"]):
        note += " · 已附发布文案"
    for track in job["subtitle_tracks"]:
        if track.get("delivery_error"):
            note += " · " + track["delivery_error"]
    return note


def _repair_sidecars(src: Path, job: dict, state: dict, track: dict) -> None:
    """Only create missing files. Preserve manual text, timing and independent cue boundaries."""
    captions = {}
    for lang in ("zh", "en"):
        key = f"subtitle_{lang}_path"
        path = companion_path(src, key)
        if _usable(path):
            text = path.read_text(encoding="utf-8-sig")
            if not Media._read_srt_segments(text):
                raise ValueError(f"已有 {lang}.srt 无有效字幕，请检查后重试")
            captions[lang] = text
            track[key] = str(path)
    if len(captions) < 2:
        files = Media.build_subtitle_files(
            region=job.get("region", ""), zh_text=job.get("copywriting") or "",
            en_text=job.get("english_copywriting") or "", ratio=state.get("ratio") or "9:16",
            duration=float(job.get("duration") or state.get("duration") or 0),
            video_prompt=job.get("video_prompt") or "", zh_srt=captions.get("zh", ""),
            en_srt=captions.get("en", ""), include_ass=False,
        )
        for lang in ("zh", "en"):
            if lang in captions:
                continue
            text = files.get(f"{lang}.srt", "")
            if not Media._read_srt_segments(text):
                track["subtitle_error"] = "缺少英文，请先在剪辑中补充英文字幕"
                continue
            key = f"subtitle_{lang}_path"
            path = companion_path(src, key)
            with TemporaryDirectory(dir=src.parent, prefix=".repair-") as tmp:
                staged = Path(tmp) / path.name
                staged.write_text(text, encoding="utf-8")
                os.link(staged, path)
            track[key] = str(path)
            if lang == "zh":
                track["subtitle_timing_source"] = "estimated"


async def repair_deliverables(job: dict, state: dict) -> None:
    """Recover approved takes without an executor, provider, ASR or translation request."""
    root = Path(state.get("outputs_dir") or "")
    paths = list(job.get("output_paths") or [job.get("output_path")])
    tracks = job.get("subtitle_tracks") or []
    if (not root.is_absolute() or root.is_symlink() or job.get("status") != "done"
            or job.get("output_path") != paths[0] or job.get("original_output_path") not in (None, "", paths[0])
            or len(paths) != len(tracks) or any(not path or path != t.get("video_path")
                                                for path, t in zip(paths, tracks, strict=True))):
        raise ValueError("当前任务与原片记录不一致，请检查当前版本")
    old_first = paths[0]
    updated = []
    for i, old in enumerate(tracks):
        src = Path(paths[i])
        track = {"video_path": str(src)}
        updated.append(track)
        if not src.is_absolute() or not _usable(src) or src.parent.is_symlink():
            track.update(old, delivery_error="找不到可用的原片，请恢复原文件")
            continue
        if src.parent.parent != root or src.name != src.parent.name + DELIVERY_SUFFIXES["video_path"]:
            if not old.get("delivery_error"):
                raise ValueError("找不到该候选的原始交付目录")
            try:
                src = await asyncio.to_thread(publish_original, src, root, job, i + 1)
            except OSError:
                track.update(old, delivery_error="分文件夹保存失败，请检查磁盘空间和输出目录")
                continue
            track["video_path"] = paths[i] = str(src)
        if old.get("subtitle_timing_source"):
            track["subtitle_timing_source"] = old["subtitle_timing_source"]
        try:
            _repair_sidecars(src, job, state, track)
        except (OSError, ValueError) as exc:
            track["subtitle_error"] = f"字幕补齐失败，{exc}"
        try:
            post = companion_path(src, "social_copy_path")
            if not _usable(post):
                zh = track.get("subtitle_zh_path")
                write_post(src, job, Path(zh).read_text(encoding="utf-8-sig") if zh else "")
            if _usable(post):
                track["social_copy_path"] = str(post)
            else:
                track["social_copy_error"] = "没有与当前字幕匹配的发布文案，请检查口播或补充文案文件"
        except OSError:
            track["social_copy_error"] = "发布文案未写入，请检查文件权限和磁盘空间"
        movie = companion_path(src, "saved_movie_path")
        if _usable(movie) and old.get("saved_movie_path") == str(movie) and not old.get("movie_error"):
            track["saved_movie_path"] = str(movie)
        elif track.get("subtitle_zh_path") and track.get("subtitle_en_path"):
            try:
                track["saved_movie_path"] = str(await _save_bilingual_movie(src, track))
            except FileExistsError:
                track["movie_error"] = "同名成片已存在，请先核对并移走，未覆盖"
            except Exception:
                logger.warning("Local movie repair failed for %s", job["id"], exc_info=True)
                track["movie_error"] = "中英字幕版压制失败，请检查磁盘空间和 FFmpeg"
        _check_delivery(src, track)
    job.update(output_paths=paths, output_path=paths[0], subtitle_tracks=updated)
    if job.get("original_output_path") == old_first:
        job["original_output_path"] = paths[0]
    for field in ("subtitle_zh_path", "subtitle_en_path", "subtitle_timing_source", "saved_movie_path"):
        job[field] = updated[0].get(field)
    _mark_delivery(job)
    if updated != tracks:
        job["video_review"] = None
    job["detail"] = ("已补齐本地交付文件" if job["delivery_status"] == "complete"
                     else " · ".join(t["delivery_error"] for t in updated if t.get("delivery_error")))
