"""Local FFmpeg subtitle removal. Rectangles refer to the displayed, upright picture."""

from __future__ import annotations

import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from transports.base import NonRetryableTransportError
from transports.media_pool import MediaProcessPool, ffmpeg_fps_mode_args, resolve_media_binary

Rect = tuple[float, float, float, float]


def _region(rect: Rect, width: int, height: int, *, border: int) -> tuple[int, int, int, int]:
    if not isinstance(rect, (tuple, list)) or len(rect) != 4 or not all(
        type(n) in (int, float) and 0 <= n <= 1 for n in rect
    ):
        raise NonRetryableTransportError("字幕区域需要四个 0 到 1 之间的数值")
    x, y, w, h = rect
    if not w or not h or x + w > 1 + 1e-9 or y + h > 1 + 1e-9:
        raise NonRetryableTransportError("字幕区域超出画面或为空")
    # Align the crop with the 4:2:0 chroma grid. Delogo needs clean samples
    # on every side, including one complete chroma pixel at a picture edge.
    left = max(border, 2 * round(x * width / 2))
    top = max(border, 2 * round(y * height / 2))
    right = min(width - border, 2 * round((x + w) * width / 2))
    bottom = min(height - border, 2 * round((y + h) * height / 2))
    if min(right - left, bottom - top) < 8:
        raise NonRetryableTransportError("字幕区域太小，请将选区扩大到至少 8 × 8 像素")
    return left, top, right - left, bottom - top


def _filter(mode: str, rect: Rect, width: int, height: int, strength: int) -> str:
    if width % 2 or height % 2:
        raise NonRetryableTransportError("当前视频宽高包含奇数，无法在保持尺寸的同时导出 4:2:0 画面")
    x, y, w, h = _region(rect, width, height, border=0 if mode == "blur" else 2)
    source = "[0:V:0]format=yuv420p,"
    if mode == "delogo":
        return f"{source}delogo=x={x}:y={y}:w={w}:h={h}[out]"
    if mode == "blur":
        # Bound the radius separately for the smaller chroma planes.
        radius = min(strength, min(w, h) // 2)
        return (
            f"{source}split[base][region];[region]crop={w}:{h}:{x}:{y},"
            f"boxblur={radius}:2:{max(1, radius // 2)}:2[patch];"
            f"[base][patch]overlay={x}:{y}[out]"
        )

    # Remove broad white regions (e.g. counters and clothing) from the candidate
    # mask by morphological opening. Expand the remaining thin strokes to include
    # their dark outline and shadow, then feather the mask on each frame.
    # Only the crop and a two-pixel sampling border go through the expensive filters.
    pad = min(9, max(4, 1 + round(min(width, height) / 115)))
    grow, shrink = "dilation," * pad, "erosion," * pad
    nearby = "erosion," * (pad // 2)
    return (
        f"{source}split[base][region];[region]crop={w + 4}:{h + 4}:{x - 2}:{y - 2},split=3[raw][fix][key];"
        # A thin bright highlight alone is not a glyph. Require a local
        # contrast edge close enough to be a stroke, outline or shadow.
        "[key]split[sample][color];[sample]extractplanes=y,split[center][neighbors];"
        f"[neighbors]{nearby}null[dark];[center][dark]blend=all_mode=subtract,"
        "lut=y='if(gt(val,55),255,0)'[contrast];"
        # Luma and chroma are independent: retain dim antialiased strokes
        # without picking up highlights on skin with a similar RGB distance.
        "[color]format=yuv444p,geq=lum='if(gt(lum(X,Y),146)*lt(abs(cb(X,Y)-128)+abs(cr(X,Y)-128),17),255,0)'"
        ":cb=128:cr=128,extractplanes=y,split[white][objects];"
        f"[objects]{shrink}{grow}negate[keep];"
        "[white][keep]blend=all_mode=multiply[strokes];"
        f"[strokes][contrast]blend=all_mode=multiply,{grow}split[hard][feather];"
        # Normalized convolution. Exclude glyphs and their dark outlines from
        # the weighted average. Sample the immediate surroundings of each stroke
        # rather than stretching the four edges of the selection over the text.
        "[hard]negate[valid];[fix]format=gbrp[colors];"
        "[colors][valid]alphamerge,format=gbrap16le,premultiply=inplace=1,"
        f"gblur=sigma={pad}:steps=2,unpremultiply=inplace=1,format=yuv420p[patch];"
        "[feather]gblur=sigma=1.8:steps=2,lut=y='min(255,val*1.24)',split[luma][down];"
        # maskedmerge uses a separate mask plane for each input plane. Reuse
        # the same downscaled mask for U and V to prevent colored glyph outlines.
        "[down]scale=iw/2:ih/2:flags=area[uv];[luma][uv]mergeplanes=0x001010:yuv420p[mask];"
        f"[raw][patch][mask]maskedmerge,crop={w}:{h}:2:2[clean];[base][clean]overlay={x}:{y}[out]"
    )


def _display_size(meta: dict) -> tuple[int, int]:
    size = meta["width"], meta["height"]
    return size[::-1] if round(meta["rotation"] / 90) % 2 else size


def _validate_export(before: dict, after: dict, *, soft: bool, copy_audio: bool) -> None:
    if (
        not after["has_video"] or after["has_subtitles"] or before["has_audio"] != after["has_audio"]
        or _display_size(before) != _display_size(after)
        or (before["video_frames"] and before["video_frames"] != after["video_frames"])
        or (soft and before["video_codec"] != after["video_codec"])
        or (copy_audio and before["audio_codec"] != after["audio_codec"])
    ):
        raise NonRetryableTransportError("去字幕后的视频尺寸、帧数或音轨校验失败")
    for key in ("video_duration_sec", "audio_duration_sec"):
        if before[key] is not None and (after[key] is None or abs(before[key] - after[key]) > 0.08):
            raise NonRetryableTransportError("去字幕后音视频时长不一致")
    if before["has_audio"]:
        def offset(meta: dict) -> float:
            return (meta["audio_start_sec"] or 0.0) - (meta["video_start_sec"] or 0.0)

        if abs(offset(before) - offset(after)) > 0.08:
            raise NonRetryableTransportError("去字幕后音画起点偏差过大")


async def remove_subtitles(
    pool: MediaProcessPool, source: Path, target: Path, *, mode: str, rect: Rect,
    blur_strength: int = 12, preview_sec: float | None = None,
) -> dict:
    """Preview a filtered frame or atomically publish a new, validated MP4."""
    src, dst = Path(source), Path(target)
    preview = preview_sec is not None
    if mode not in ("white", "delogo", "blur", "soft") and not (preview and mode == "original"):
        raise NonRetryableTransportError("不支持的去字幕模式")
    if preview and (type(preview_sec) not in (int, float) or not 0 <= preview_sec < math.inf):
        raise NonRetryableTransportError("预览时间无效")
    if type(blur_strength) is not int or not 1 <= blur_strength <= 50:
        raise NonRetryableTransportError("模糊强度应为 1 到 50 之间的整数")
    if dst.suffix.lower() != (".png" if preview else ".mp4") or os.path.lexists(dst):
        raise NonRetryableTransportError("需指定新的 PNG 预览或 MP4 成片路径，不能覆盖已有文件")
    meta = await pool.probe(src)
    duration = meta["video_duration_sec"] or meta["duration_sec"]
    if not meta["has_video"] or not duration or not math.isfinite(duration) or duration <= 0:
        raise NonRetryableTransportError("请选择含有效画面的视频")
    soft = mode == "soft"
    if soft and not meta["has_subtitles"]:
        raise NonRetryableTransportError("未检测到独立字幕轨。如果文字已压入画面，请改用白字修补或区域修补。")

    cmd = [resolve_media_binary("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-xerror"]
    if preview:
        last_frame = max(0.0, duration - 1.01 / (meta["fps"] or 24))
        preview_sec = min(preview_sec, last_frame)
        cmd += ["-ss", f"{preview_sec:.6f}"]
    else:
        cmd.append("-copyts")
    cmd += ["-protocol_whitelist", "file", "-i", str(src.resolve()), "-sn", "-dn"]
    if soft or mode == "original":
        cmd += ["-map", "0:V:0"]
    else:
        width, height = _display_size(meta)
        graph = _filter(mode, rect, width, height, blur_strength)
        cmd += ["-filter_complex", graph, "-map", "[out]"]
    # Older MP4 muxers cannot copy uncompressed MOV audio. Soft track removal
    # always remuxes without transcoding; unsupported streams fail explicitly.
    copy_audio = soft or not str(meta["audio_codec"]).startswith("pcm_")
    if preview:
        cmd += ["-an", "-frames:v", "1", "-c:v", "png", "-f", "image2", "-update", "1"]
    else:
        cmd += ["-map", "0:a?"]
        if soft:
            cmd += ["-c:v", "copy"]
        else:
            cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", *ffmpeg_fps_mode_args("passthrough")]
            if meta["video_time_base"]:
                cmd += ["-enc_time_base:v", meta["video_time_base"]]
        cmd.extend(["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "192k"])
        cmd += ["-movflags", "+faststart"]

    result = {"output_path": str(dst)}
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".fvideo-clean-", dir=dst.parent) as tmp:
            pending = Path(tmp) / ("frame.png" if preview else "video.mp4")
            code, _, error = await pool._run_cmd([*cmd, str(pending.resolve())], timeout_sec=60 if preview else 600)
            if code or not pending.is_file() or not pending.stat().st_size:
                raise NonRetryableTransportError(f"FFmpeg 去字幕失败：{error.strip()[-400:] or '没有生成画面'}")
            if preview:
                result.update(seconds=preview_sec, duration=duration, has_subtitles=meta["has_subtitles"])
            else:
                rendered = await pool.probe(pending)
                _validate_export(meta, rendered, soft=soft, copy_audio=copy_audio)
                result["probe"] = {**rendered, "path": str(dst)}
            os.link(pending, dst)
    except OSError as exc:
        raise NonRetryableTransportError(f"无法写入去字幕文件，未覆盖原文件：{exc}") from exc
    return result
