"""Deterministic media probing, audio duration normalization, and delivery gate checks."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


def find_bin(name: str, extra_paths: list[str] | None = None) -> str | None:
    candidates = [
        str(Path.home() / ".local" / "bin" / name),
        str(Path.home() / ".libtv" / name),
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
    ]
    if extra_paths:
        candidates = extra_paths + candidates
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return shutil.which(name)


def find_codex_bin() -> str | None:
    """Prefer the newer bundled ChatGPT Codex CLI (supports gpt-6.2-sol + xhigh) over older Homebrew CLI."""
    preferred = [
        os.environ.get("FVIDEO_CODEX_BIN", "").strip(),
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
    ]
    return find_bin("codex", extra_paths=[p for p in preferred if p])


def probe_media(path: str | Path) -> dict[str, Any]:
    ffprobe = find_bin("ffprobe")
    if not ffprobe:
        raise RuntimeError("未找到 ffprobe，请确认已安装 ffmpeg/ffprobe")
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"媒体文件不存在：{p}")
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(p),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe 解析失败：{proc.stderr.strip()[:300]}")
    info = json.loads(proc.stdout)
    streams = info.get("streams", [])
    fmt = info.get("format", {})
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _float(val: Any) -> float | None:
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    duration_sec = _float(fmt.get("duration"))
    if duration_sec is None and video_stream:
        duration_sec = _float(video_stream.get("duration"))
    if duration_sec is None and audio_stream:
        duration_sec = _float(audio_stream.get("duration"))

    fps = None
    if video_stream and video_stream.get("r_frame_rate"):
        rate = str(video_stream["r_frame_rate"])
        if "/" in rate:
            num, den = rate.split("/", 1)
            try:
                if float(den) > 0:
                    fps = round(float(num) / float(den), 2)
            except ValueError:
                pass

    return {
        "path": str(p),
        "size_bytes": p.stat().st_size,
        "duration_sec": round(duration_sec, 3) if duration_sec is not None else 0.0,
        "duration_ms": int(round((duration_sec or 0.0) * 1000)),
        "has_video": video_stream is not None,
        "has_audio": audio_stream is not None,
        "width": int(video_stream["width"]) if video_stream and video_stream.get("width") else None,
        "height": int(video_stream["height"]) if video_stream and video_stream.get("height") else None,
        "fps": fps,
        "video_duration_sec": _float(video_stream.get("duration")) if video_stream else None,
        "audio_duration_sec": _float(audio_stream.get("duration")) if audio_stream else None,
    }


def prepare_reference_audio(
    source_path: str | Path,
    work_dir: str | Path,
    min_sec: float = 2.0,
    max_sec: float = 28.0,
) -> dict[str, Any]:
    """Validate reference audio for LibTV Seedance 2.5 / Wan 3.0 (2s-30s rule).

    If longer than max_sec, creates a clean trimmed WAV/MP3 copy in work_dir so the
    original file is never modified and LibTV never rejects the upload.
    """
    meta = probe_media(source_path)
    if not meta["has_audio"]:
        raise RuntimeError("所选参考音频文件不包含有效音轨")
    dur = meta["duration_sec"]
    if dur < min_sec:
        raise RuntimeError(
            f"参考音频时长仅 {dur:.1f} 秒，LibTV 要求参考音频须在 2–30 秒之间，请上传更长音频"
        )
    if dur <= 29.5:
        return {"path": str(source_path), "trimmed": False, "duration_sec": dur}

    ffmpeg = find_bin("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("参考音频超过 30 秒且未找到 ffmpeg 进行自动裁切")
    out_dir = Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    src = Path(source_path)
    trimmed_path = out_dir / f"{src.stem}_trim_{int(max_sec)}s.mp3"
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(src),
        "-t",
        str(max_sec),
        "-vn",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "192k",
        str(trimmed_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not trimmed_path.is_file():
        raise RuntimeError(f"参考音频自动裁切失败：{proc.stderr.strip()[:300]}")
    new_meta = probe_media(trimmed_path)
    return {
        "path": str(trimmed_path),
        "trimmed": True,
        "original_duration_sec": dur,
        "duration_sec": new_meta["duration_sec"],
    }


def gate_check_video(video_path: str | Path) -> dict[str, Any]:
    """Run deterministic delivery checks per AGENTS.md spec."""
    ffmpeg = find_bin("ffmpeg")
    meta = probe_media(video_path)
    issues: list[str] = []
    warnings: list[str] = []

    if meta["size_bytes"] <= 0:
        issues.append("文件大小为 0")
    if not meta["has_video"]:
        issues.append("缺少有效视频轨")
    if not meta["has_audio"]:
        warnings.append("成片不含音轨")

    if meta["video_duration_sec"] is not None and meta["audio_duration_sec"] is not None:
        drift = abs(meta["video_duration_sec"] - meta["audio_duration_sec"])
        if drift > 0.5:
            issues.append(f"音画时长偏差 {drift:.2f}s (>0.5s)")
    else:
        drift = 0.0

    max_silence = 0.0
    integrated_lufs = None
    true_peak = None

    if ffmpeg and meta["has_audio"]:
        # Silence detection (>3.0s)
        sil = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(video_path),
                "-af",
                "silencedetect=noise=-50dB:d=3.0",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        for match in re.finditer(r"silence_duration:\s*([0-9.]+)", sil.stderr):
            val = float(match.group(1))
            if val > max_silence:
                max_silence = val
        if max_silence > 3.0:
            warnings.append(f"检测到 {max_silence:.1f}s 静音段")

        # EBU R128 loudness check
        ebur = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(video_path),
                "-af",
                "ebur128=peak=true",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        i_matches = re.findall(r"I:\s*(-?[0-9.]+)\s*LUFS", ebur.stderr)
        tp_matches = re.findall(r"Peak:\s*(-?[0-9.]+)\s*dBFS", ebur.stderr)
        if i_matches:
            integrated_lufs = float(i_matches[-1])
        if tp_matches:
            true_peak = float(tp_matches[-1])
        if integrated_lufs is not None and not (-16.0 <= integrated_lufs <= -12.0):
            warnings.append(f"响度 {integrated_lufs:.1f} LUFS（推荐 -16 ~ -12 LUFS）")
        if true_peak is not None and true_peak > -1.0:
            warnings.append(f"真峰值 {true_peak:.1f} dBFS (> -1.0)")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "duration_sec": meta["duration_sec"],
        "width": meta["width"],
        "height": meta["height"],
        "fps": meta["fps"],
        "av_drift_sec": round(drift, 3),
        "max_silence_sec": round(max_silence, 2),
        "integrated_lufs": integrated_lufs,
        "true_peak_dbfs": true_peak,
    }


def normalize_video_loudness(video_path: str | Path, out_path: str | Path) -> str:
    """Optional deterministic loudness normalization to -14 LUFS preserving video stream."""
    ffmpeg = find_bin("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg")
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video_path),
        "-c:v",
        "copy",
        "-af",
        "loudnorm=I=-14:TP=-1.0:LRA=11",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"响度标准化失败：{proc.stderr.strip()[:300]}")
    return str(out_path)
