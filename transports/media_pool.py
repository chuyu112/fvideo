from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import unicodedata
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
)

# Disambiguate common Cantonese phrases. Single-character substitutions would
# also change unrelated words such as 系列, 系統 and 只要.
_CANTONESE_CAPTION_FORMS = {
    "呢只": "呢隻", "嗰只": "嗰隻", "系咪": "係咪", "真系": "真係", "唔系": "唔係",
    "睇吓": "睇吓", "试吓": "試吓", "試吓": "試吓",
}

_MAC_SYSTEM_FONT = Path("/System/Library/Fonts/SFNS.ttf")
# libass/CoreText resolves the full face name to FZLTZHK--GBK1-0 (兰亭黑-简 中黑, GBK covers both SC & TC).
_ZH_SUBTITLE_FONT = "Lantinghei SC Demibold"
_BUNDLED_FONT_DIR = Path(__file__).resolve().parents[1] / "assets_library" / "fonts"
_CUSTOM_SUBTITLE_FONTS: dict[str, tuple[str, ...]] = {
    "新青年体": ("新青年体-文跃新青年体.ttf",),
    "大黑简繁": ("励字大黑简繁.ttf",),
}


@lru_cache(maxsize=8)
def _ass_font_family(path: Path, mtime_ns: int) -> str | None:
    """libass matches the OpenType family (name ID 1), not the filename."""
    try:
        with path.open("rb") as fp:
            _, tables = struct.unpack(">IH", fp.read(6))
            fp.seek(12)
            for _ in range(tables):
                tag, _, offset, size = struct.unpack(">4sIII", fp.read(16))
                if tag == b"name":
                    fp.seek(offset)
                    names = fp.read(min(size, 1 << 20))
                    break
            else:
                return None
        _, count, base = struct.unpack_from(">3H", names)
        family = None
        for i in range(count):
            platform, _, lang, kind, length, pos = struct.unpack_from(">6H", names, 6 + i * 12)
            if platform not in (0, 3) or kind != 1:
                continue
            name = names[base + pos : base + pos + length].decode("utf-16-be").strip()
            if name and not re.search(r"[,\x00-\x1f]", name):
                family = name
                if lang == 0x804:  # Simplified Chinese family if present.
                    break
        return family
    except (OSError, struct.error, UnicodeError):
        return None


class GateCheckFailedError(NonRetryableTransportError):
    """Raised when deterministic media gate_check blocks an invalid delivery artifact."""

    def __init__(self, message: str, report: dict[str, Any]) -> None:
        super().__init__(message)
        self.report = report


def resolve_media_binary(name: str) -> str:
    env_override = os.environ.get(f"{name.upper()}_BIN")
    candidates = [
        env_override,
        str(Path.home() / ".local" / "bin" / name),
        f"/opt/homebrew/opt/ffmpeg-full/bin/{name}",
        f"/usr/local/opt/ffmpeg-full/bin/{name}",
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        shutil.which(name),
    ]
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    raise NonRetryableTransportError(f"Required media binary not found: {name}")


@lru_cache(maxsize=8)
def _ffmpeg_supports_fps_mode(binary: str) -> bool:
    try:
        out = subprocess.check_output(
            [binary, "-hide_banner", "-h", "long"],
            stderr=subprocess.STDOUT,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return b"-fps_mode" in out


def ffmpeg_fps_mode_args(mode: str = "passthrough", binary: str | None = None) -> list[str]:
    """Return FFmpeg frame sync flags compatible with both FFmpeg 4.x (-vsync) and 5.1+/9.x (-fps_mode)."""
    ffmpeg = binary or resolve_media_binary("ffmpeg")
    modern = {"0": "passthrough", "1": "cfr", "2": "vfr"}.get(mode, mode)
    legacy = {"passthrough": "0", "cfr": "1", "vfr": "2"}.get(mode, mode)
    if _ffmpeg_supports_fps_mode(ffmpeg):
        return ["-fps_mode", modern]
    return ["-vsync", legacy]


class MediaProcessPool:
    """
    Isolated local FFmpeg / FFprobe worker pool with strict semaphore concurrency control.
    Prevents local CPU-heavy media jobs from starving the async control-plane event loop.
    """

    def __init__(self, max_workers: int | None = None, default_timeout_sec: float = 120.0) -> None:
        workers = max_workers if max_workers is not None else int(os.environ.get("MEDIA_MAX_WORKERS", "4"))
        self.max_workers = max(1, workers)
        self.default_timeout_sec = default_timeout_sec
        self._sem = asyncio.Semaphore(self.max_workers)
        self.active_workers = 0
        self.peak_workers = 0

    async def _run_cmd(self, cmd: list[str], *, timeout_sec: float | None = None) -> tuple[int, str, str]:
        timeout = timeout_sec or self.default_timeout_sec
        async with self._sem:
            self.active_workers += 1
            self.peak_workers = max(self.peak_workers, self.active_workers)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
                try:
                    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                except (TimeoutError, asyncio.CancelledError) as exc:
                    if proc.returncode is None and proc.pid:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    await proc.communicate()
                    if isinstance(exc, asyncio.CancelledError):
                        raise
                    raise RetryableTransportError(f"Media command timed out after {timeout}s") from exc

                return (
                    proc.returncode if proc.returncode is not None else -1,
                    out_b.decode("utf-8", errors="replace"),
                    err_b.decode("utf-8", errors="replace"),
                )
            finally:
                self.active_workers -= 1

    async def _run_cmd_bytes(self, cmd: list[str], *, timeout_sec: float | None = None) -> tuple[int, bytes, str]:
        timeout = timeout_sec or self.default_timeout_sec
        async with self._sem:
            self.active_workers += 1
            self.peak_workers = max(self.peak_workers, self.active_workers)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
                try:
                    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                except TimeoutError as exc:
                    if proc.returncode is None and proc.pid:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    await proc.communicate()
                    raise RetryableTransportError(f"Media command timed out after {timeout}s") from exc

                return (
                    proc.returncode if proc.returncode is not None else -1,
                    out_b,
                    err_b.decode("utf-8", errors="replace"),
                )
            finally:
                self.active_workers -= 1

    async def _probe_stream_intervals(self, media_path: str | Path) -> dict[str, tuple[float, float]]:
        """Measure actual [start_sec, end_sec] timeline coverage per stream via ffprobe packet scan."""
        ffprobe = resolve_media_binary("ffprobe")
        code, stdout, _ = await self._run_cmd(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_entries",
                "packet=codec_type,pts_time,dts_time,duration_time",
                "-protocol_whitelist", "file",
                str(media_path),
            ]
        )
        if code != 0 or not stdout:
            return {}
        try:
            raw = json.loads(stdout)
        except json.JSONDecodeError:
            return {}

        starts: dict[str, float] = {}
        ends: dict[str, float] = {}
        for pkt in raw.get("packets") or []:
            ctype = str(pkt.get("codec_type") or "")
            if ctype not in {"video", "audio"}:
                continue
            raw_ts = pkt.get("pts_time")
            if raw_ts is None:
                raw_ts = pkt.get("dts_time")
            try:
                t0 = float(raw_ts)
            except (TypeError, ValueError):
                continue
            try:
                pdur = max(0.0, float(pkt.get("duration_time")))
            except (TypeError, ValueError):
                pdur = 0.0
            t1 = t0 + pdur
            if ctype not in starts or t0 < starts[ctype]:
                starts[ctype] = t0
            if ctype not in ends or t1 > ends[ctype]:
                ends[ctype] = t1

        intervals: dict[str, tuple[float, float]] = {}
        for ctype in ("video", "audio"):
            if ctype in starts and ctype in ends and ends[ctype] >= starts[ctype]:
                intervals[ctype] = (starts[ctype], ends[ctype])
        return intervals

    async def probe(self, media_path: str | Path) -> dict[str, Any]:
        p = Path(media_path)
        if not p.is_file():
            raise NonRetryableTransportError(f"Media file does not exist: {p}")
        ffprobe = resolve_media_binary("ffprobe")
        code, stdout, stderr = await self._run_cmd(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                "-protocol_whitelist", "file",
                str(p),
            ]
        )
        if code != 0:
            raise NonRetryableTransportError(f"ffprobe failed (exit {code}): {stderr.strip()[:300]}")

        raw = json.loads(stdout)
        streams = raw.get("streams") or []
        fmt = raw.get("format") or {}
        v_stream = next(
            (s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")),
            None,
        )
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

        def _to_float(val: Any) -> float | None:
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        dur = _to_float(fmt.get("duration"))
        v_start = _to_float(v_stream.get("start_time")) if v_stream else None
        a_start = _to_float(a_stream.get("start_time")) if a_stream else None
        v_dur = _to_float(v_stream.get("duration")) if v_stream else None
        a_dur = _to_float(a_stream.get("duration")) if a_stream else None
        v_end = (v_start + v_dur) if (v_start is not None and v_dur is not None) else None
        a_end = (a_start + a_dur) if (a_start is not None and a_dur is not None) else None

        needs_packet_probe = (
            (v_stream is not None and (v_start is None or v_dur is None))
            or (a_stream is not None and (a_start is None or a_dur is None))
        )
        if needs_packet_probe:
            pkt_intervals = await self._probe_stream_intervals(p)
            if v_stream is not None and "video" in pkt_intervals:
                ps, pe = pkt_intervals["video"]
                if v_start is None:
                    v_start = ps
                if v_dur is None:
                    v_dur = max(0.0, pe - ps)
                if v_end is None:
                    v_end = pe
            if a_stream is not None and "audio" in pkt_intervals:
                ps, pe = pkt_intervals["audio"]
                if a_start is None:
                    a_start = ps
                if a_dur is None:
                    a_dur = max(0.0, pe - ps)
                if a_end is None:
                    a_end = pe

        if dur is None:
            dur = v_dur if v_dur is not None else (a_dur or 0.0)

        fps: float | None = None
        if v_stream and v_stream.get("r_frame_rate"):
            parts = str(v_stream["r_frame_rate"]).split("/")
            if len(parts) == 2 and float(parts[1]) > 0:
                fps = round(float(parts[0]) / float(parts[1]), 2)

        video = v_stream or {}
        rotation = next(
            (s["rotation"] for s in video.get("side_data_list") or [] if "rotation" in s),
            (video.get("tags") or {}).get("rotate", 0),
        )
        return {
            "path": str(p),
            "size_bytes": p.stat().st_size,
            "duration_sec": round(dur, 3),
            "duration_ms": round(dur * 1000),
            "has_video": v_stream is not None,
            "has_audio": a_stream is not None,
            "has_subtitles": any(s.get("codec_type") == "subtitle" for s in streams),
            "video_codec": video.get("codec_name"),
            "pixel_format": video.get("pix_fmt"),
            "video_frames": int(video["nb_frames"]) if str(video.get("nb_frames")).isdigit() else None,
            "video_time_base": video.get("time_base"),
            "video_frame_rate": video.get("avg_frame_rate") or video.get("r_frame_rate"),
            "sample_aspect_ratio": video.get("sample_aspect_ratio"),
            "rotation": _to_float(rotation) or 0.0,
            "audio_codec": (a_stream or {}).get("codec_name"),
            "audio_channels": (a_stream or {}).get("channels"),
            "width": int(v_stream["width"]) if v_stream and v_stream.get("width") else None,
            "height": int(v_stream["height"]) if v_stream and v_stream.get("height") else None,
            "fps": fps,
            "video_start_sec": round(v_start, 3) if v_start is not None else None,
            "video_end_sec": round(v_end, 3) if v_end is not None else None,
            "video_duration_sec": round(v_dur, 3) if v_dur is not None else None,
            "audio_start_sec": round(a_start, 3) if a_start is not None else None,
            "audio_end_sec": round(a_end, 3) if a_end is not None else None,
            "audio_duration_sec": round(a_dur, 3) if a_dur is not None else None,
        }

    async def detect_silence(
        self,
        media_path: str | Path,
        *,
        noise_db: float = -50.0,
        min_duration_sec: float = 0.5,
    ) -> dict[str, Any]:
        meta = await self.probe(media_path)
        if not meta["has_audio"]:
            return {"intervals": [], "max_silence_sec": 0.0, "has_audio": False}

        ffmpeg = resolve_media_binary("ffmpeg")
        code, _, stderr = await self._run_cmd(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(media_path),
                "-af",
                f"silencedetect=noise={noise_db}dB:d={min_duration_sec}",
                "-f",
                "null",
                "-",
            ]
        )
        if code != 0:
            raise NonRetryableTransportError(f"ffmpeg silencedetect failed: {stderr[-300:]}")

        intervals: list[dict[str, float]] = []
        open_start: float | None = None
        for line in stderr.splitlines():
            m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
            if m_start:
                open_start = float(m_start.group(1))
            m_end = re.search(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", line)
            if m_end:
                end_v = float(m_end.group(1))
                dur_v = float(m_end.group(2))
                intervals.append(
                    {
                        "start_sec": round(open_start if open_start is not None else max(0.0, end_v - dur_v), 3),
                        "end_sec": round(end_v, 3),
                        "duration_sec": round(dur_v, 3),
                    }
                )
                open_start = None

        if open_start is not None and meta["duration_sec"] > open_start:
            trailing = round(meta["duration_sec"] - open_start, 3)
            if trailing >= min_duration_sec:
                intervals.append(
                    {
                        "start_sec": round(open_start, 3),
                        "end_sec": meta["duration_sec"],
                        "duration_sec": trailing,
                    }
                )

        max_sil = max((item["duration_sec"] for item in intervals), default=0.0)
        return {"intervals": intervals, "max_silence_sec": round(max_sil, 3), "has_audio": True}

    async def measure_loudness(self, media_path: str | Path) -> dict[str, Any]:
        meta = await self.probe(media_path)
        if not meta["has_audio"]:
            raise NonRetryableTransportError("Cannot measure loudness on media without audio stream")

        ffmpeg = resolve_media_binary("ffmpeg")
        code, _, stderr = await self._run_cmd(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(media_path),
                "-af",
                "ebur128=peak=true",
                "-f",
                "null",
                "-",
            ]
        )
        if code != 0:
            raise NonRetryableTransportError(f"ffmpeg ebur128 failed: {stderr[-300:]}")

        i_matches = re.findall(r"I:\s*(-?[0-9.]+)\s*LUFS", stderr)
        tp_matches = re.findall(r"Peak:\s*(-?[0-9.]+)\s*dBFS", stderr)
        if not i_matches:
            raise NonRetryableTransportError("ebur128 did not report integrated loudness")

        return {
            "integrated_lufs": round(float(i_matches[-1]), 2),
            "true_peak_dbtp": round(float(tp_matches[-1]), 2) if tp_matches else None,
        }

    async def gate_check(
        self,
        media_path: str | Path,
        *,
        max_av_drift_sec: float = 0.5,
        max_silence_sec: float = 3.0,
        lufs_range: tuple[float, float] = (-16.0, -12.0),
        max_true_peak_dbtp: float = -1.0,
        enforce: bool = False,
        repair_loudness: bool = False,
    ) -> dict[str, Any]:
        meta = await self.probe(media_path)
        blocking_issues: list[str] = []

        if meta["size_bytes"] <= 0:
            blocking_issues.append("file_size_zero")
        if not meta["has_video"]:
            blocking_issues.append("missing_video_stream")
        if not meta["has_audio"]:
            blocking_issues.append("missing_audio_stream")

        av_drift: float | None = 0.0
        av_start_drift: float | None = None
        av_end_drift: float | None = None
        av_duration_drift: float | None = None
        if meta["has_video"] and meta["has_audio"]:
            v_start = meta.get("video_start_sec")
            v_end = meta.get("video_end_sec")
            v_dur = meta.get("video_duration_sec")
            a_start = meta.get("audio_start_sec")
            a_end = meta.get("audio_end_sec")
            a_dur = meta.get("audio_duration_sec")
            if None in (v_start, v_end, v_dur, a_start, a_end, a_dur):
                av_drift = None
                blocking_issues.append("av_timeline_indeterminate:missing_stream_start_or_duration")
            else:
                av_start_drift = round(abs(float(v_start) - float(a_start)), 3)
                av_end_drift = round(abs(float(v_end) - float(a_end)), 3)
                av_duration_drift = round(abs(float(v_dur) - float(a_dur)), 3)
                av_drift = round(max(av_start_drift, av_end_drift, av_duration_drift), 3)
                if av_drift > max_av_drift_sec:
                    blocking_issues.append(
                        f"av_drift_exceeded:{av_drift}s>{max_av_drift_sec}s"
                        f"(start={av_start_drift}s,end={av_end_drift}s,dur={av_duration_drift}s)"
                    )

        silence_info: dict[str, Any] = {"max_silence_sec": 0.0, "intervals": []}
        loudness_info: dict[str, Any] = {"integrated_lufs": None, "true_peak_dbtp": None}

        if meta["has_audio"]:
            silence_det_floor = min(0.5, max_silence_sec)
            silence_info = await self.detect_silence(media_path, min_duration_sec=silence_det_floor)
            if silence_info["max_silence_sec"] > max_silence_sec:
                blocking_issues.append(
                    f"abnormal_silence:{silence_info['max_silence_sec']}s>{max_silence_sec}s"
                )

            loudness_info = await self.measure_loudness(media_path)
            lufs = loudness_info["integrated_lufs"]
            tp = loudness_info["true_peak_dbtp"]
            if lufs is None or not (lufs_range[0] <= lufs <= lufs_range[1]):
                blocking_issues.append(
                    f"loudness_out_of_range:{lufs}LUFS not in [{lufs_range[0]},{lufs_range[1]}]"
                )
            if tp is not None and tp > max_true_peak_dbtp:
                blocking_issues.append(f"true_peak_exceeded:{tp}dBTP>{max_true_peak_dbtp}dBTP")

        report = {
            "passed": len(blocking_issues) == 0,
            "blocking_issues": blocking_issues,
            "probe": meta,
            "av_drift_sec": av_drift,
            "av_start_drift_sec": av_start_drift,
            "av_end_drift_sec": av_end_drift,
            "av_duration_drift_sec": av_duration_drift,
            "silence": silence_info,
            "loudness": loudness_info,
        }
        lufs = loudness_info["integrated_lufs"]
        if (
            repair_loudness
            and blocking_issues
            and all(issue.startswith(("loudness_out_of_range:", "true_peak_exceeded:")) for issue in blocking_issues)
            and isinstance(lufs, (int, float))
            and math.isfinite(lufs)
        ):
            source = Path(media_path)
            corrected = source.with_name(f"{source.stem}_lufs.mp4")
            try:
                with TemporaryDirectory(prefix=".loudness_", dir=source.parent) as temporary:
                    candidate = Path(temporary) / corrected.name
                    await self.normalize_video_loudness(
                        source, candidate,
                        target_lufs=sum(lufs_range) / 2,
                        true_peak=max_true_peak_dbtp - 1.0,
                    )
                    checked = await self.gate_check(
                        candidate, max_av_drift_sec=max_av_drift_sec,
                        max_silence_sec=max_silence_sec, lufs_range=lufs_range,
                        max_true_peak_dbtp=max_true_peak_dbtp,
                    )
                    if checked["passed"]:
                        os.replace(candidate, corrected)
                        checked["probe"]["path"] = str(corrected)
                        checked["loudness_repair"] = {"original_path": str(source), "original_lufs": lufs}
                        return checked
                    report["loudness_repair_issues"] = checked["blocking_issues"]
            except (RetryableTransportError, NonRetryableTransportError, OSError) as exc:
                report["loudness_repair_error"] = str(exc)
        if enforce and not report["passed"]:
            raise GateCheckFailedError(
                f"Media gate_check blocked artifact: {'; '.join(blocking_issues)}",
                report=report,
            )
        return report

    async def strip_audio(self, video_path: str | Path, out_mp4: str | Path) -> dict[str, Any]:
        src = Path(video_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")
        code, _, stderr = await self._run_cmd(
            [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-c:v", "copy", "-an", str(dst)]
        )
        if code != 0 or not dst.is_file():
            raise NonRetryableTransportError(f"ffmpeg strip_audio failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta}

    async def demux_audio(
        self,
        video_path: str | Path,
        out_wav: str | Path,
        *,
        sample_rate: int = 48000,
        channels: int = 2,
    ) -> dict[str, Any]:
        """Stage 1.2: Losslessly extract original vocal/audio track as 48kHz stereo PCM WAV."""
        src = Path(video_path)
        dst = Path(out_wav)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        src_meta = await self.probe(src)
        if not src_meta.get("has_audio"):
            return {"output_path": None, "has_audio": False, "probe": src_meta}
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-vn",
            "-c:a",
            "pcm_s16le",
            "-ar",
            str(int(sample_rate)),
            "-ac",
            str(int(channels)),
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg demux_audio failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "has_audio": True, "probe": meta}

    async def create_silent_proxy(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        max_width: int = 720,
        crf: int = 28,
        preset: str = "veryfast",
    ) -> dict[str, Any]:
        """Stage 1.3: Export a 720p silent proxy MP4 (`-an`) for Seed Audio 1.5 to prevent ghost voice bleed."""
        src = Path(video_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")
        w_cap = max(240, int(max_width))
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-an",
            "-vf",
            f"scale='min({w_cap},iw)':-2",
            "-c:v",
            "libx264",
            "-preset",
            str(preset),
            "-crf",
            str(int(crf)),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=180.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg create_silent_proxy failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        if meta.get("has_audio"):
            raise NonRetryableTransportError("Silent proxy unexpectedly retained an audio stream")
        return {"output_path": str(dst), "probe": meta}

    async def qa_audio_track(
        self,
        audio_path: str | Path,
        *,
        expected_duration_sec: float | None = None,
        warn_duration_drift_sec: float = 0.3,
        max_duration_drift_sec: float = 1.0,
        min_mean_volume_db: float = -60.0,
        max_peak_volume_db: float = -0.5,
    ) -> dict[str, Any]:
        """
        Stage 4: Automated audio QA gate before mixing.
        Detects empty/silent tracks (`mean_volume < -60dB`), clipping (`max_volume > -0.5dB`),
        and duration drift (`<= 0.3s` ideal, `> 1.0s` reject for retry).
        """
        src = Path(audio_path)
        if not src.is_file() or src.stat().st_size == 0:
            return {
                "passed": False,
                "issues": ["file_missing_or_empty"],
                "warnings": [],
                "duration_sec": 0.0,
                "duration_diff_sec": None,
                "mean_volume_db": None,
                "max_volume_db": None,
                "is_empty": True,
                "needs_pre_attenuation": False,
                "recommended_attenuation_db": 0.0,
            }
        meta = await self.probe(src)
        issues: list[str] = []
        warnings: list[str] = []
        dur = float(meta.get("duration_sec") or 0.0)
        if not meta.get("has_audio") or dur <= 0.0:
            issues.append("missing_audio_stream")

        dur_diff: float | None = None
        if expected_duration_sec is not None and expected_duration_sec > 0:
            dur_diff = round(abs(dur - float(expected_duration_sec)), 3)
            if dur_diff > float(max_duration_drift_sec):
                issues.append(f"duration_drift_exceeded:{dur_diff}s>{max_duration_drift_sec}s")
            elif dur_diff > float(warn_duration_drift_sec):
                warnings.append(f"duration_minor_drift:{dur_diff}s")

        ffmpeg = resolve_media_binary("ffmpeg")
        code, _, stderr = await self._run_cmd(
            [ffmpeg, "-hide_banner", "-i", str(src), "-af", "volumedetect", "-f", "null", "-"]
        )
        if code != 0:
            raise NonRetryableTransportError(f"ffmpeg volumedetect failed: {stderr[-300:]}")

        mean_m = re.search(r"mean_volume:\s*(-?[0-9.]+)\s*dB", stderr)
        max_m = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", stderr)
        mean_db = round(float(mean_m.group(1)), 2) if mean_m else None
        max_db = round(float(max_m.group(1)), 2) if max_m else None

        is_empty = mean_db is None or mean_db < float(min_mean_volume_db)
        if is_empty:
            issues.append(f"empty_or_silent_track:mean={mean_db}dB<{min_mean_volume_db}dB")

        needs_pre_atten = max_db is not None and max_db > float(max_peak_volume_db)
        rec_atten_db = round(-(max_db + 1.5), 2) if (needs_pre_atten and max_db is not None) else 0.0
        if needs_pre_atten:
            warnings.append(f"clipping_risk:max={max_db}dB>{max_peak_volume_db}dB;pre_gain={rec_atten_db}dB")

        return {
            "passed": len(issues) == 0,
            "issues": issues,
            "warnings": warnings,
            "duration_sec": round(dur, 3),
            "duration_diff_sec": dur_diff,
            "mean_volume_db": mean_db,
            "max_volume_db": max_db,
            "is_empty": is_empty,
            "needs_pre_attenuation": needs_pre_atten,
            "recommended_attenuation_db": rec_atten_db,
            "probe": meta,
        }

    async def gate_sfx_windows(
        self,
        sfx_path: str | Path,
        out_wav: str | Path,
        *,
        windows: list[tuple[float, float]] | list[list[float]],
        pad_before_sec: float = 0.2,
        pad_after_sec: float = 0.3,
    ) -> dict[str, Any]:
        """Section 5 fault tolerance: hard-gate an SFX track to keep only [start-0.2s, end+0.3s] action windows."""
        src = Path(sfx_path)
        dst = Path(out_wav)
        if not src.is_file():
            raise NonRetryableTransportError(f"SFX audio not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        kept: list[tuple[float, float]] = []
        for win in windows:
            if len(win) >= 2:
                s = max(0.0, float(win[0]) - float(pad_before_sec))
                e = max(s + 0.05, float(win[1]) + float(pad_after_sec))
                kept.append((round(s, 3), round(e, 3)))

        if kept:
            expr = "+".join(f"between(t,{s:.3f},{e:.3f})" for s, e in kept)
            af = f"volume='if(gt({expr},0),1,0)':eval=frame"
        else:
            af = "volume=0"

        ffmpeg = resolve_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-af",
            af,
            "-c:a",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg gate_sfx_windows failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "windows_kept": kept, "probe": meta}

    async def mix_commercial_tracks(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        vocal_path: str | Path | None = None,
        bgm_path: str | Path | None = None,
        sfx_path: str | Path | None = None,
        single_audio_path: str | Path | None = None,
        vocal_lufs: float = -16.0,
        bgm_lufs: float = -16.0,
        sfx_lufs: float = -18.0,
        bgm_volume_db: float = -14.0,
        sfx_volume_db: float = -8.0,
        bgm_pre_gain_db: float = 0.0,
        sfx_pre_gain_db: float = 0.0,
        single_pre_gain_db: float = 0.0,
        duck_threshold: float = 0.03,
        duck_ratio: float = 4.0,
        duck_attack_ms: float = 30.0,
        duck_release_ms: float = 350.0,
        enable_ducking: bool = True,
        vocal_highpass_hz: int = 80,
    ) -> dict[str, Any]:
        """
        Stage 5: Commercial 3-track (DUAL_PASS) / 2-track (BGM_ONLY) / 1-track (SINGLE_PASS & FULL_DUB)
        loudness-normalized mix with vocal sidechain ducking, `normalize=0`, `alimiter`, and `-c:v copy`.
        """
        v_src = Path(video_path)
        dst = Path(out_mp4)
        if not v_src.is_file():
            raise NonRetryableTransportError(f"Master video not found: {v_src}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        v_meta = await self.probe(v_src)
        dur = max(0.2, float(v_meta.get("duration_sec") or 1.0))

        has_vocal = bool(vocal_path and Path(vocal_path).is_file())
        has_bgm = bool(bgm_path and Path(bgm_path).is_file())
        has_sfx = bool(sfx_path and Path(sfx_path).is_file())
        has_single = bool(single_audio_path and Path(single_audio_path).is_file())

        inputs: list[str] = ["-i", str(v_src)]
        mix_mode = "single"

        def _pre_gain(db: float) -> str:
            return f"volume={db:.2f}dB," if abs(db) >= 0.05 else ""

        pad_trim = f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS"
        fmt_norm = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"

        do_duck = bool(enable_ducking) and float(duck_ratio) > 1.0

        if has_vocal and has_bgm and has_sfx:
            mix_mode = "dual_pass"
            inputs.extend(["-i", str(vocal_path), "-i", str(bgm_path), "-i", str(sfx_path)])
            if do_duck:
                fc = (
                    f"[1:a]highpass=f={int(vocal_highpass_hz)},{pad_trim},"
                    f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,{fmt_norm},asplit=2[v_mix][v_sc];"
                    f"[2:a]{_pre_gain(bgm_pre_gain_db)}{pad_trim},"
                    f"loudnorm=I={bgm_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={bgm_volume_db:.1f}dB[bgm_base];"
                    f"[bgm_base][v_sc]sidechaincompress=threshold={duck_threshold}:ratio={duck_ratio}"
                    f":attack={duck_attack_ms}:release={duck_release_ms}[bgm_ducked];"
                    f"[3:a]{_pre_gain(sfx_pre_gain_db)}{pad_trim},"
                    f"loudnorm=I={sfx_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={sfx_volume_db:.1f}dB[sfx_lvl];"
                    "[v_mix][bgm_ducked][sfx_lvl]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95[a_out]"
                )
            else:
                fc = (
                    f"[1:a]highpass=f={int(vocal_highpass_hz)},{pad_trim},"
                    f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,{fmt_norm}[v_mix];"
                    f"[2:a]{_pre_gain(bgm_pre_gain_db)}{pad_trim},"
                    f"loudnorm=I={bgm_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={bgm_volume_db:.1f}dB[bgm_base];"
                    f"[3:a]{_pre_gain(sfx_pre_gain_db)}{pad_trim},"
                    f"loudnorm=I={sfx_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={sfx_volume_db:.1f}dB[sfx_lvl];"
                    "[v_mix][bgm_base][sfx_lvl]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95[a_out]"
                )
        elif has_vocal and has_bgm:
            mix_mode = "bgm_only"
            inputs.extend(["-i", str(vocal_path), "-i", str(bgm_path)])
            if do_duck:
                fc = (
                    f"[1:a]highpass=f={int(vocal_highpass_hz)},{pad_trim},"
                    f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,{fmt_norm},asplit=2[v_mix][v_sc];"
                    f"[2:a]{_pre_gain(bgm_pre_gain_db)}{pad_trim},"
                    f"loudnorm=I={bgm_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={bgm_volume_db:.1f}dB[bgm_base];"
                    f"[bgm_base][v_sc]sidechaincompress=threshold={duck_threshold}:ratio={duck_ratio}"
                    f":attack={duck_attack_ms}:release={duck_release_ms}[bgm_ducked];"
                    "[v_mix][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95[a_out]"
                )
            else:
                fc = (
                    f"[1:a]highpass=f={int(vocal_highpass_hz)},{pad_trim},"
                    f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,{fmt_norm}[v_mix];"
                    f"[2:a]{_pre_gain(bgm_pre_gain_db)}{pad_trim},"
                    f"loudnorm=I={bgm_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={bgm_volume_db:.1f}dB[bgm_base];"
                    "[v_mix][bgm_base]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95[a_out]"
                )
        elif has_vocal and has_sfx:
            mix_mode = "vocal_sfx"
            inputs.extend(["-i", str(vocal_path), "-i", str(sfx_path)])
            fc = (
                f"[1:a]highpass=f={int(vocal_highpass_hz)},{pad_trim},"
                f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,{fmt_norm}[v_mix];"
                f"[2:a]{_pre_gain(sfx_pre_gain_db)}{pad_trim},"
                f"loudnorm=I={sfx_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={sfx_volume_db:.1f}dB[sfx_lvl];"
                "[v_mix][sfx_lvl]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                "alimiter=limit=0.95[a_out]"
            )
        elif has_bgm and has_sfx:
            mix_mode = "bgm_sfx"
            inputs.extend(["-i", str(bgm_path), "-i", str(sfx_path)])
            fc = (
                f"[1:a]{_pre_gain(bgm_pre_gain_db)}{pad_trim},"
                f"loudnorm=I={bgm_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={bgm_volume_db:.1f}dB[bgm_base];"
                f"[2:a]{_pre_gain(sfx_pre_gain_db)}{pad_trim},"
                f"loudnorm=I={sfx_lufs}:TP=-1.5:LRA=11,{fmt_norm},volume={sfx_volume_db:.1f}dB[sfx_lvl];"
                "[bgm_base][sfx_lvl]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,alimiter=limit=0.95[a_out]"
            )
        else:
            chosen = single_audio_path if has_single else (bgm_path or sfx_path or vocal_path)
            if not chosen or not Path(chosen).is_file():
                raise NonRetryableTransportError("mix_commercial_tracks requires at least one valid audio track")
            mix_mode = "single_track"
            pre_db = single_pre_gain_db if has_single else (bgm_pre_gain_db if has_bgm else sfx_pre_gain_db)
            inputs.extend(["-i", str(chosen)])
            fc = (
                f"[1:a]{_pre_gain(pre_db)}{pad_trim},"
                f"loudnorm=I={vocal_lufs}:TP=-1.5:LRA=11,alimiter=limit=0.95[a_out]"
            )

        ffmpeg = resolve_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            *inputs,
            "-filter_complex",
            fc,
            "-map",
            "0:v:0",
            "-map",
            "[a_out]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            "-movflags",
            "+faststart",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=180.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg mix_commercial_tracks failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "mix_mode": mix_mode, "enable_ducking": do_duck, "probe": meta}

    async def mux_audio_video(
        self,
        video_path: str | Path,
        audio_path: str | Path,
        out_mp4: str | Path,
        *,
        normalize_loudness: bool = True,
        target_lufs: float = -14.0,
        true_peak: float = -1.5,
    ) -> dict[str, Any]:
        v_src = Path(video_path)
        a_src = Path(audio_path)
        dst = Path(out_mp4)
        if not v_src.is_file():
            raise NonRetryableTransportError(f"Video file not found: {v_src}")
        if not a_src.is_file():
            raise NonRetryableTransportError(f"Audio file not found: {a_src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")

        v_meta = await self.probe(v_src)
        dur = max(0.2, float(v_meta["duration_sec"] or 1.0))

        # Two-pass/linear loudnorm + pad/trim so A/V duration drift stays <= 0.1s and loudness lands near -14 LUFS
        af_parts = [f"apad=whole_dur={dur:.3f}", f"atrim=0:{dur:.3f}", "asetpts=PTS-STARTPTS"]
        if normalize_loudness:
            af_parts.append(f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11")
        af = ",".join(af_parts)

        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(v_src),
            "-i",
            str(a_src),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-af",
            af,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-t",
            f"{dur:.3f}",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not dst.is_file():
            raise NonRetryableTransportError(f"ffmpeg mux_audio_video failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta}

    async def slice_video(
        self,
        video_path: str | Path,
        out_dir: str | Path,
        *,
        segment_sec: float = 60.0,
    ) -> dict[str, Any]:
        src = Path(video_path)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        meta = await self.probe(src)
        total_dur = max(0.1, float(meta["duration_sec"] or 0.1))
        seg_len = max(5.0, float(segment_sec))
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")

        segments: list[dict[str, Any]] = []
        cursor = 0.0
        idx = 0
        while cursor < total_dur - 0.05:
            idx += 1
            chunk_dur = min(seg_len, total_dur - cursor)
            seg_path = target_dir / f"seg_{idx:03d}.mp4"
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-ss",
                f"{cursor:.3f}",
                "-i",
                str(src),
                "-t",
                f"{chunk_dur:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                str(seg_path),
            ]
            code, _, stderr = await self._run_cmd(cmd)
            if code != 0 or not seg_path.is_file():
                raise NonRetryableTransportError(f"ffmpeg slice_video failed on seg {idx}: {stderr[-300:]}")
            seg_meta = await self.probe(seg_path)
            segments.append(
                {
                    "index": idx,
                    "path": str(seg_path),
                    "start_sec": round(cursor, 3),
                    "end_sec": round(cursor + seg_meta["duration_sec"], 3),
                    "duration_sec": seg_meta["duration_sec"],
                }
            )
            cursor += chunk_dur
        return {"segments": segments, "source_duration_sec": total_dur}

    async def render_ken_burns(
        self,
        image_path: str | Path,
        duration_ms: int,
        out_mp4: str | Path,
        *,
        motion_type: str = "zoom_in",
        width: int = 1280,
        height: int = 720,
        fps: int = 24,
    ) -> dict[str, Any]:
        src = Path(image_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Image file not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")

        dur_sec = max(0.5, duration_ms / 1000.0)
        total_frames = max(12, round(dur_sec * fps))
        if motion_type == "zoom_out":
            z_expr = f"max(1.0,1.15-0.15*on/{total_frames})"
            x_expr = "iw/2-(iw/zoom/2)"
            y_expr = "ih/2-(ih/zoom/2)"
        elif motion_type == "pan_right":
            z_expr = "1.12"
            x_expr = f"(iw-iw/zoom)*on/{total_frames}"
            y_expr = "ih/2-(ih/zoom/2)"
        elif motion_type == "pan_left":
            z_expr = "1.12"
            x_expr = f"(iw-iw/zoom)*(1-on/{total_frames})"
            y_expr = "ih/2-(ih/zoom/2)"
        else:  # zoom_in default
            z_expr = f"min(1.15,1.0+0.15*on/{total_frames})"
            x_expr = "iw/2-(iw/zoom/2)"
            y_expr = "ih/2-(ih/zoom/2)"

        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={total_frames}:s={width}x{height}:fps={fps},"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loop",
            "1",
            "-i",
            str(src),
            "-vf",
            vf,
            "-t",
            f"{dur_sec:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not dst.is_file():
            raise NonRetryableTransportError(f"ffmpeg render_ken_burns failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta}

    @staticmethod
    def _build_layout_boxes(layout_key: str) -> tuple[list[tuple[float, float, float, float]], int, int]:
        """
        Return normalized cell boxes `[(x0, y0, x1, y1), ...]` in `[0, 1] x [0, 1]` plus `(cols_hint, rows_hint)`.
        Supports uniform `CxR` (2x1, 1x2, 3x1, 1x3, 2x2, 3x2, 2x3, 4x2, 2x4, 3x3),
        row-grouped `A+B` (2+1, 1+2, 2+3, 3+2), and column-grouped `A|B` (1|2, 2|1, 2|3, 3|2).
        """
        key = layout_key.strip().lower()
        m_rect = re.fullmatch(r"(\d+)\s*[x×]\s*(\d+)", key)
        if m_rect:
            cols = max(1, min(6, int(m_rect.group(1))))
            rows = max(1, min(6, int(m_rect.group(2))))
            boxes: list[tuple[float, float, float, float]] = []
            for r in range(rows):
                for c in range(cols):
                    boxes.append((c / cols, r / rows, (c + 1) / cols, (r + 1) / rows))
            return boxes, cols, rows

        m_row = re.fullmatch(r"(\d+)\+(\d+)", key)
        if m_row:
            top_c = max(1, min(5, int(m_row.group(1))))
            bot_c = max(1, min(5, int(m_row.group(2))))
            boxes = []
            for c in range(top_c):
                boxes.append((c / top_c, 0.0, (c + 1) / top_c, 0.5))
            for c in range(bot_c):
                boxes.append((c / bot_c, 0.5, (c + 1) / bot_c, 1.0))
            return boxes, max(top_c, bot_c), 2

        m_col = re.fullmatch(r"(\d+)\|(\d+)", key)
        if m_col:
            left_r = max(1, min(5, int(m_col.group(1))))
            right_r = max(1, min(5, int(m_col.group(2))))
            boxes = []
            for r in range(left_r):
                boxes.append((0.0, r / left_r, 0.5, (r + 1) / left_r))
            for r in range(right_r):
                boxes.append((0.5, r / right_r, 1.0, (r + 1) / right_r))
            return boxes, 2, max(left_r, right_r)

        return [(0.0, 0.0, 0.5, 0.5), (0.5, 0.0, 1.0, 0.5), (0.0, 0.5, 0.5, 1.0), (0.5, 0.5, 1.0, 1.0)], 2, 2

    @staticmethod
    def _analyze_gray_grid_layout(
        gray: bytes,
        aw: int,
        ah: int,
        orig_w: int,
        orig_h: int,
        target_count: int = 0,
        allow_single: bool = False,
    ) -> dict[str, Any]:
        """
        Deterministic computer-vision grid layout detector for 2/3/4/5/6/8/9-grid clothing collages.
        Combines solid gutter detection (low line std) + borderless seam jump detection (full-span gradient spike).
        """

        def _line_stats(
            vertical: bool, b0: int, b1: int, s0: int, s1: int
        ) -> tuple[list[float], list[float], list[float]]:
            b_len = max(1, b1 - b0)
            s_len = max(1, s1 - s0)
            stds: list[float] = [0.0] * s_len
            diffs: list[float] = [0.0] * s_len
            means: list[float] = [0.0] * s_len
            prev_vals: list[int] | None = None
            for si in range(s_len):
                pos = s0 + si
                if vertical:
                    vals = [gray[y * aw + pos] for y in range(b0, b1)]
                else:
                    row_off = pos * aw
                    vals = list(gray[row_off + b0 : row_off + b1])
                mean_v = sum(vals) / b_len
                var_v = sum((v - mean_v) * (v - mean_v) for v in vals) / b_len
                means[si] = mean_v
                stds[si] = math.sqrt(var_v)
                if prev_vals is not None:
                    diffs[si] = sum(abs(a - b) for a, b in zip(vals, prev_vals)) / b_len
                prev_vals = vals
            return stds, diffs, means

        def _band_coverage(vertical: bool, b0: int, b1: int, pos: int, thresh: float) -> float:
            if pos <= 0:
                return 0.0
            b_len = max(1, b1 - b0)
            hits = 0
            if vertical:
                for y in range(b0, b1):
                    idx = y * aw + pos
                    if abs(gray[idx] - gray[idx - 1]) > thresh:
                        hits += 1
            else:
                r1 = pos * aw
                r0 = (pos - 1) * aw
                for x in range(b0, b1):
                    if abs(gray[r1 + x] - gray[r0 + x]) > thresh:
                        hits += 1
            return hits / b_len

        # 1. Detect outer uniform frame margins (up to 8% per edge) on textured images
        full_x_std, _, full_x_mean = _line_stats(True, 0, ah, 0, aw)
        full_y_std, _, full_y_mean = _line_stats(False, 0, aw, 0, ah)
        overall_std = max(median(full_x_std), median(full_y_std))
        ix0, ix1, iy0, iy1 = 0, aw, 0, ah
        if overall_std > 6.0:
            max_mx = max(1, int(aw * 0.08))
            max_my = max(1, int(ah * 0.08))
            while ix0 < max_mx and full_x_std[ix0] < 3.5 and abs(full_x_mean[ix0] - full_x_mean[0]) < 12.0:
                ix0 += 1
            while (
                aw - ix1 < max_mx
                and full_x_std[ix1 - 1] < 3.5
                and abs(full_x_mean[ix1 - 1] - full_x_mean[aw - 1]) < 12.0
            ):
                ix1 -= 1
            while iy0 < max_my and full_y_std[iy0] < 3.5 and abs(full_y_mean[iy0] - full_y_mean[0]) < 12.0:
                iy0 += 1
            while (
                ah - iy1 < max_my
                and full_y_std[iy1 - 1] < 3.5
                and abs(full_y_mean[iy1 - 1] - full_y_mean[ah - 1]) < 12.0
            ):
                iy1 -= 1
        if ix1 - ix0 < max(12, aw // 2):
            ix0, ix1 = 0, aw
        if iy1 - iy0 < max(12, ah // 2):
            iy0, iy1 = 0, ah

        def _axis_fit_map(vertical: bool, b0: int, b1: int, s0: int, s1: int) -> dict[int, float]:
            span = max(1, s1 - s0)
            stds, diffs, _ = _line_stats(vertical, b0, b1, s0, s1)
            sorted_stds = sorted(stds) if stds else [0.0]
            ref_std = sorted_stds[int(0.85 * (len(sorted_stds) - 1))]
            rad = max(2, round(span * 0.028))

            def _seam_at(frac: float) -> float:
                center = round(frac * span)
                lo = max(1, center - rad)
                hi = min(span - 1, center + rad)
                if hi < lo:
                    return 0.0

                # Signal A: uniform solid gutter / divider strip
                gutter_score = 0.0
                if ref_std > 6.5:
                    win_stds = stds[lo : hi + 1]
                    min_s = min(win_stds)
                    thresh_s = max(3.5, 0.25 * ref_std)
                    if min_s < thresh_s:
                        gutter_score = max(0.0, min(1.0, 1.0 - min_s / max(6.0, 0.34 * ref_std)))

                # Signal B: sharp cross-boundary jump across the band (borderless collages)
                jump_score = 0.0
                peak_si = max(range(lo, hi + 1), key=lambda i: diffs[i])
                peak_d = diffs[peak_si]
                bg_lo = max(1, center - 4 * rad)
                bg_hi = min(span - 1, center + 4 * rad)
                bg_vals = [diffs[i] for i in range(bg_lo, bg_hi + 1) if i < lo or i > hi]
                local_base = median(bg_vals) if bg_vals else (median(diffs[1:]) if len(diffs) > 1 else 1.0)
                ratio_d = peak_d / max(1.8, local_base)
                if peak_d > 5.0 and ratio_d > 1.65:
                    cov = _band_coverage(vertical, b0, b1, s0 + peak_si, max(6.0, 1.35 * local_base))
                    if cov > 0.30:
                        amp = max(0.0, min(1.0, (ratio_d - 1.4) / 2.8))
                        cov_f = max(0.0, min(1.0, cov / 0.65))
                        jump_score = amp * cov_f

                return max(gutter_score, jump_score)

            s_half = _seam_at(0.5)
            s_t1 = _seam_at(1.0 / 3.0)
            s_t2 = _seam_at(2.0 / 3.0)
            s_q1 = _seam_at(0.25)
            s_q3 = _seam_at(0.75)

            s3_min = min(s_t1, s_t2)
            s3_avg = 0.5 * (s_t1 + s_t2)
            s4_min = min(s_q1, s_half, s_q3)
            s4_avg = (s_q1 + s_half + s_q3) / 3.0
            s_quarter_pair = min(s_q1, s_q3)

            strongest = max(s_half, s3_min, s4_min)
            return {
                1: 0.86 - 1.50 * strongest,
                2: s_half - 0.85 * max(0.0, s_quarter_pair - 0.28),
                3: 0.85 * s3_min + 0.15 * s3_avg,
                4: 0.85 * s4_min + 0.15 * s4_avg,
            }

        fx = _axis_fit_map(True, iy0, iy1, ix0, ix1)
        fy = _axis_fit_map(False, ix0, ix1, iy0, iy1)

        mid_y = (iy0 + iy1) // 2
        mid_x = (ix0 + ix1) // 2
        top_x = _axis_fit_map(True, iy0, mid_y, ix0, ix1)
        bot_x = _axis_fit_map(True, mid_y, iy1, ix0, ix1)
        left_y = _axis_fit_map(False, ix0, mid_x, iy0, iy1)
        right_y = _axis_fit_map(False, mid_x, ix1, iy0, iy1)

        eff_w = max(1.0, (ix1 - ix0) / aw * orig_w)
        eff_h = max(1.0, (iy1 - iy0) / ah * orig_h)

        def _aspect_bonus(layout_key: str) -> float:
            boxes, _, _ = MediaProcessPool._build_layout_boxes(layout_key)
            errs = []
            for x0, y0, x1, y1 in boxes:
                tw = max(1.0, (x1 - x0) * eff_w)
                th = max(1.0, (y1 - y0) * eff_h)
                errs.append(abs(math.log((tw / th) / 0.78)))
            avg_err = sum(errs) / max(1, len(errs))
            return max(-0.06, 0.06 - 0.05 * avg_err)

        # Regime A (unified single/multi-garment auto-detection):
        # On clean studio backdrops (uniform corners), count distinct separated garment objects directly!
        if allow_single and target_count == 0:
            studio_det = MediaProcessPool._detect_studio_garment_objects(gray, aw, ah)
            if studio_det is not None:
                return studio_det

        # Evaluate 2-row and 2-col uniform grids using half-band scores on the exact same scale as asymmetric grids
        score_2x2 = 0.5 * (
            (fy[2] + 0.5 * (top_x[2] + bot_x[2])) + (fx[2] + 0.5 * (left_y[2] + right_y[2]))
        )
        candidates: list[tuple[str, int, float]] = [
            # Uniform rectangular layouts (2, 3, 4, 6, 8, 9)
            ("2x1", 2, fx[2] + fy[1] + 0.04),
            ("1x2", 2, fx[1] + fy[2] + 0.04),
            ("3x1", 3, fx[3] + fy[1] + 0.04),
            ("1x3", 3, fx[1] + fy[3] + 0.04),
            ("4x1", 4, fx[4] + fy[1] + 0.04),
            ("1x4", 4, fx[1] + fy[4] + 0.04),
            ("2x2", 4, score_2x2 + 0.04),
            ("3x2", 6, fy[2] + 0.5 * (top_x[3] + bot_x[3]) + 0.04),
            ("2x3", 6, fx[2] + 0.5 * (left_y[3] + right_y[3]) + 0.04),
            ("4x2", 8, fy[2] + 0.5 * (top_x[4] + bot_x[4]) + 0.04),
            ("2x4", 8, fx[2] + 0.5 * (left_y[4] + right_y[4]) + 0.04),
            ("3x3", 9, fx[3] + fy[3] + 0.04),
            # Row-asymmetric layouts (3-grid: 2+1 / 1+2, 5-grid: 2+3 / 3+2)
            ("2+1", 3, fy[2] + 0.5 * (top_x[2] + bot_x[1])),
            ("1+2", 3, fy[2] + 0.5 * (top_x[1] + bot_x[2])),
            ("2+3", 5, fy[2] + 0.5 * (top_x[2] + bot_x[3])),
            ("3+2", 5, fy[2] + 0.5 * (top_x[3] + bot_x[2])),
            # Column-asymmetric layouts (3-grid: 1|2 / 2|1, 5-grid: 2|3 / 3|2)
            ("1|2", 3, fx[2] + 0.5 * (left_y[1] + right_y[2])),
            ("2|1", 3, fx[2] + 0.5 * (left_y[2] + right_y[1])),
            ("2|3", 5, fx[2] + 0.5 * (left_y[2] + right_y[3])),
            ("3|2", 5, fx[2] + 0.5 * (left_y[3] + right_y[2])),
        ]
        if allow_single:
            # Conservative bonus on 1x1 so single-garment photos are never falsely sliced in half
            candidates.insert(0, ("1x1", 1, fx[1] + fy[1] + 0.08))

        if target_count in {1, 2, 3, 4, 5, 6, 8, 9}:
            filtered = [c for c in candidates if c[1] == target_count] or candidates
        else:
            filtered = candidates

        scored = sorted(
            [(key, cnt, raw_s + _aspect_bonus(key)) for key, cnt, raw_s in filtered],
            key=lambda item: item[2],
            reverse=True,
        )
        best_key, best_count, best_score = scored[0]
        second_score = scored[1][2] if len(scored) > 1 else (best_score - 0.5)
        margin = best_score - second_score
        if best_score >= 1.15 and margin >= 0.12:
            confidence = "high"
        elif best_score >= 0.75:
            confidence = "medium"
        else:
            confidence = "low"

        return {
            "layout": best_key,
            "count": best_count,
            "score": round(best_score, 3),
            "confidence": confidence,
            "content_box": (ix0 / aw, iy0 / ah, ix1 / aw, iy1 / ah),
        }

    @staticmethod
    def _detect_studio_garment_objects(gray: bytes, aw: int, ah: int) -> dict[str, Any] | None:
        """
        Detect 1 (single) vs N (2..9) distinct garments on a uniform studio/ecommerce backdrop.
        Handles centered single garments (1x1), horizontal strips (2x1/3x1/4x1), and clean grids (2x2/3x2/3x3),
        including white-on-cream dresses via combined luminance + local edge energy.
        """
        if aw < 32 or ah < 32:
            return None

        # Sample 4 interior corner patches (3% inset to skip thin frame borders)
        mx = max(2, int(aw * 0.03))
        my = max(2, int(ah * 0.03))
        patch_r = 2
        corner_centers = [
            (mx, my),
            (aw - 1 - mx, my),
            (mx, ah - 1 - my),
            (aw - 1 - mx, ah - 1 - my),
        ]
        corner_means: list[float] = []
        corner_stds: list[float] = []
        for cx, cy in corner_centers:
            vals = [
                gray[y * aw + x]
                for y in range(max(0, cy - patch_r), min(ah, cy + patch_r + 1))
                for x in range(max(0, cx - patch_r), min(aw, cx + patch_r + 1))
            ]
            m = sum(vals) / len(vals)
            s = math.sqrt(sum((v - m) * (v - m) for v in vals) / len(vals))
            corner_means.append(m)
            corner_stds.append(s)

        if max(corner_stds) > 6.0 or (max(corner_means) - min(corner_means)) > 24.0:
            return None

        bg_luma = median(corner_means)
        bg_tol = max(7.0, min(15.0, max(corner_stds) * 3.0 + 6.5))

        # Build foreground mask (luminance deviation OR crisp local edge energy for light-on-light garments)
        fg = bytearray(aw * ah)
        fg_total = 0
        for y in range(1, ah - 1):
            row_off = y * aw
            up_off = (y - 1) * aw
            dn_off = (y + 1) * aw
            for x in range(1, aw - 1):
                v = gray[row_off + x]
                # Skip bright white divider gutters (pure 253..255 bars separating gray cells)
                if bg_luma < 246.0 and v >= 251:
                    continue
                if abs(v - bg_luma) > bg_tol:
                    fg[row_off + x] = 1
                    fg_total += 1
                    continue
                gx = abs(v - gray[row_off + x - 1]) + abs(v - gray[row_off + x + 1])
                gy = abs(v - gray[up_off + x]) + abs(v - gray[dn_off + x])
                if gx + gy > 18:
                    fg[row_off + x] = 1
                    fg_total += 1

        fg_frac = fg_total / float(aw * ah)
        # If almost everything is foreground (dense textured photo collage without studio backdrop), defer to seam logic
        if fg_frac < 0.02 or fg_frac > 0.78:
            return None

        def _find_bands(
            profile: list[float],
            min_val: float,
            max_gap: int,
            min_len: int,
            hard_breaks: set[int] | None = None,
        ) -> list[tuple[int, int]]:
            breaks = hard_breaks or set()
            active = [v >= min_val and (i not in breaks) for i, v in enumerate(profile)]
            raw_spans: list[tuple[int, int]] = []
            start: int | None = None
            for i, on in enumerate(active):
                if on and start is None:
                    start = i
                elif not on and start is not None:
                    raw_spans.append((start, i))
                    start = None
            if start is not None:
                raw_spans.append((start, len(active)))
            if not raw_spans:
                return []
            merged: list[tuple[int, int]] = [raw_spans[0]]
            for s, e in raw_spans[1:]:
                ps, pe = merged[-1]
                has_break = any(b in breaks for b in range(pe, s))
                if (not has_break) and (s - pe <= max_gap):
                    merged[-1] = (ps, e)
                else:
                    merged.append((s, e))
            return [(s, e) for s, e in merged if (e - s) >= min_len]

        # 1. Find vertical row bands of garments (respecting explicit white divider lines)
        row_prof = [sum(fg[y * aw : (y + 1) * aw]) / float(aw) for y in range(ah)]
        row_breaks: set[int] = set()
        if bg_luma < 246.0:
            for y in range(ah):
                row_vals = gray[y * aw : (y + 1) * aw]
                if sum(1 for v in row_vals if v >= 249) / float(aw) > 0.85:
                    row_prof[y] = 0.0
                    row_breaks.add(y)
        row_bands = _find_bands(
            row_prof,
            min_val=0.015,
            max_gap=max(2, int(ah * 0.02)),
            min_len=max(8, int(ah * 0.12)),
            hard_breaks=row_breaks,
        )
        if not row_bands or len(row_bands) > 4:
            return None

        # 2. Within each row band, find distinct horizontal garment objects
        row_cells: list[list[tuple[float, float, float, float]]] = []
        for r_idx, (ry0, ry1) in enumerate(row_bands):
            band_h = max(1, ry1 - ry0)
            col_prof = [sum(fg[y * aw + x] for y in range(ry0, ry1)) / float(band_h) for x in range(aw)]
            col_breaks: set[int] = set()
            if bg_luma < 246.0:
                for x in range(aw):
                    if sum(1 for y in range(ry0, ry1) if gray[y * aw + x] >= 249) / float(band_h) > 0.85:
                        col_prof[x] = 0.0
                        col_breaks.add(x)
            # Require >= 8% vertical occupancy in a column so soft floor shadows never bridge adjacent garments
            col_bands = _find_bands(
                col_prof,
                min_val=0.08,
                max_gap=max(2, int(aw * 0.018)),
                min_len=max(8, int(aw * 0.06)),
                hard_breaks=col_breaks,
            )
            if not col_bands or len(col_bands) > 5:
                return None

            # Expand each garment box to clean midpoints between neighbors (never clips sleeves/hems!)
            r_top = 0.0 if r_idx == 0 else 0.5 * (row_bands[r_idx - 1][1] + ry0) / ah
            r_bot = 1.0 if r_idx == len(row_bands) - 1 else 0.5 * (ry1 + row_bands[r_idx + 1][0]) / ah

            band_boxes: list[tuple[float, float, float, float]] = []
            for ci, (cx0, cx1) in enumerate(col_bands):
                c_left = 0.0 if ci == 0 else 0.5 * (col_bands[ci - 1][1] + cx0) / aw
                c_right = 1.0 if ci == len(col_bands) - 1 else 0.5 * (cx1 + col_bands[ci + 1][0]) / aw
                band_boxes.append((round(c_left, 4), round(r_top, 4), round(c_right, 4), round(r_bot, 4)))
            row_cells.append(band_boxes)

        counts_per_row = [len(rc) for rc in row_cells]
        total_objs = sum(counts_per_row)
        if total_objs == 1:
            return {
                "layout": "1x1",
                "count": 1,
                "score": 1.9,
                "confidence": "high",
                "content_box": (0.0, 0.0, 1.0, 1.0),
                "boxes": [(0.0, 0.0, 1.0, 1.0)],
            }
        if total_objs > 9:
            return None

        if len(set(counts_per_row)) == 1:
            layout_key = f"{counts_per_row[0]}x{len(counts_per_row)}"
        elif len(counts_per_row) == 2:
            layout_key = f"{counts_per_row[0]}+{counts_per_row[1]}"
        else:
            layout_key = f"{max(counts_per_row)}x{len(counts_per_row)}"

        flat_boxes = [box for rc in row_cells for box in rc]
        return {
            "layout": layout_key,
            "count": total_objs,
            "score": 1.9,
            "confidence": "high",
            "content_box": (0.0, 0.0, 1.0, 1.0),
            "boxes": flat_boxes,
        }

    async def detect_image_grid_layout(
        self,
        image_path: str | Path,
        *,
        target_count: int = 0,
        allow_single: bool = False,
    ) -> dict[str, Any]:
        """Auto-detect single (1x1) or 2/3/4/5/6/8/9-grid clothing collage layout via FFmpeg seam analysis."""
        src = Path(image_path)
        if not src.is_file():
            raise NonRetryableTransportError(f"Grid image file not found: {src}")
        meta = await self.probe(src)
        orig_w = int(meta.get("width") or 0)
        orig_h = int(meta.get("height") or 0)
        if orig_w <= 0 or orig_h <= 0:
            raise NonRetryableTransportError(f"Unable to read image dimensions: {src}")

        scale = min(1.0, 360.0 / max(orig_w, orig_h))
        aw = max(16, round(orig_w * scale))
        ah = max(16, round(orig_h * scale))
        ffmpeg = resolve_media_binary("ffmpeg")
        code, raw_gray, stderr = await self._run_cmd_bytes(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(src),
                "-vf",
                f"scale={aw}:{ah}",
                "-frames:v",
                "1",
                "-pix_fmt",
                "gray",
                "-f",
                "rawvideo",
                "pipe:1",
            ]
        )
        if code != 0 or len(raw_gray) < aw * ah:
            raise NonRetryableTransportError(f"ffmpeg grayscale decode failed: {stderr[-250:]}")

        return self._analyze_gray_grid_layout(
            raw_gray[: aw * ah],
            aw,
            ah,
            orig_w,
            orig_h,
            target_count=target_count,
            allow_single=allow_single,
        )

    async def split_image_grid(
        self,
        image_path: str | Path,
        out_dir: str | Path,
        *,
        grid_count: int = 0,
        layout: str = "auto",
        trim_ratio: float = 0.02,
        name_prefix: str = "",
        allow_single: bool = False,
    ) -> dict[str, Any]:
        """
        Deterministically detect and slice a clothing image into individual PNG garment images.
        - When `allow_single=True` and `grid_count == 0` and `layout == "auto"`, single-garment images
          resolve to `1x1` (`count == 1`, returning original image directly without cropping).
        """
        src = Path(image_path)
        if not src.is_file():
            raise NonRetryableTransportError(f"Grid image file not found: {src}")
        meta = await self.probe(src)
        width = int(meta.get("width") or 0)
        height = int(meta.get("height") or 0)
        if width <= 0 or height <= 0:
            raise NonRetryableTransportError(f"Unable to read image dimensions: {src}")

        raw_layout = str(layout or "auto").strip().lower()
        auto_detected = False
        detect_confidence = "manual"
        content_box = (0.0, 0.0, 1.0, 1.0)

        custom_boxes: list[tuple[float, float, float, float]] | None = None
        if re.fullmatch(r"\d+\s*(?:[x×+|\|])\s*\d+", raw_layout):
            eff_layout = re.sub(r"\s+", "", raw_layout).replace("×", "x")
        else:
            auto_detected = True
            target_cnt = int(grid_count or 0)
            det = await self.detect_image_grid_layout(
                src,
                target_count=target_cnt,
                allow_single=bool(allow_single and target_cnt == 0),
            )
            eff_layout = str(det["layout"])
            detect_confidence = str(det["confidence"])
            content_box = tuple(det.get("content_box") or (0.0, 0.0, 1.0, 1.0))  # type: ignore[assignment]
            raw_boxes = det.get("boxes")
            if isinstance(raw_boxes, list) and raw_boxes:
                custom_boxes = [tuple(b) for b in raw_boxes]  # type: ignore[misc]

        prefix = name_prefix.strip() or src.stem or "服装"
        if eff_layout == "1x1":
            return {
                "source_path": str(src),
                "source_width": width,
                "source_height": height,
                "cols": 1,
                "rows": 1,
                "layout": "1x1",
                "count": 1,
                "auto_detected": auto_detected,
                "confidence": detect_confidence,
                "cells": [
                    {
                        "index": 1,
                        "name": prefix,
                        "path": str(src),
                        "width": width,
                        "height": height,
                    }
                ],
                "output_path": str(src),
            }

        if custom_boxes is not None:
            boxes = custom_boxes
            cols_hint = max(1, len({round(b[0], 2) for b in boxes}))
            rows_hint = max(1, len({round(b[1], 2) for b in boxes}))
        else:
            boxes, cols_hint, rows_hint = self._build_layout_boxes(eff_layout)
        total_cells = len(boxes)
        eff_trim = max(0.0, min(0.12, float(trim_ratio)))
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", prefix)[:24] or "grid"
        safe_layout_tag = eff_layout.replace("|", "v").replace("+", "p")

        bx0, by0, bx1, by1 = content_box
        base_x = bx0 * width
        base_y = by0 * height
        eff_w = max(1.0, (bx1 - bx0) * width)
        eff_h = max(1.0, (by1 - by0) * height)

        ffmpeg = resolve_media_binary("ffmpeg")
        split_labels = "".join(f"[s{i}]" for i in range(total_cells))
        filter_parts = [f"[0:v]split={total_cells}{split_labels}"]
        map_args: list[str] = []
        cells: list[dict[str, Any]] = []

        for idx, (nx0, ny0, nx1, ny1) in enumerate(boxes):
            raw_x0 = max(0, min(width - 1, round(base_x + nx0 * eff_w)))
            raw_x1 = max(raw_x0 + 1, min(width, round(base_x + nx1 * eff_w)))
            raw_y0 = max(0, min(height - 1, round(base_y + ny0 * eff_h)))
            raw_y1 = max(raw_y0 + 1, min(height, round(base_y + ny1 * eff_h)))
            cell_w = max(1, raw_x1 - raw_x0)
            cell_h = max(1, raw_y1 - raw_y0)
            pad_x = min(int(cell_w * eff_trim), max(0, (cell_w - 16) // 2))
            pad_y = min(int(cell_h * eff_trim), max(0, (cell_h - 16) // 2))
            x = raw_x0 + pad_x
            y = raw_y0 + pad_y
            cw = max(1, cell_w - 2 * pad_x)
            ch = max(1, cell_h - 2 * pad_y)

            cell_path = target_dir / f"{safe_stem}_g{safe_layout_tag}_{idx + 1:02d}.png"
            filter_parts.append(f"[s{idx}]crop={cw}:{ch}:{x}:{y}[o{idx}]")
            map_args.extend(["-map", f"[o{idx}]", "-frames:v", "1", str(cell_path)])
            cells.append(
                {
                    "index": idx + 1,
                    "name": f"{prefix}-{idx + 1}",
                    "path": str(cell_path),
                    "width": cw,
                    "height": ch,
                }
            )

        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-filter_complex",
            ";".join(filter_parts),
            *map_args,
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not all(Path(c["path"]).is_file() for c in cells):
            raise NonRetryableTransportError(f"ffmpeg split_image_grid failed: {stderr[-300:]}")
        return {
            "source_path": str(src),
            "source_width": width,
            "source_height": height,
            "cols": cols_hint,
            "rows": rows_hint,
            "layout": eff_layout,
            "count": total_cells,
            "auto_detected": auto_detected,
            "confidence": detect_confidence,
            "cells": cells,
            "output_path": cells[0]["path"],
        }

    async def mix_with_ducking(
        self,
        voice_path: str | Path,
        out_wav: str | Path,
        *,
        bgm_path: str | Path | None = None,
        sfx_path: str | Path | None = None,
        target_lufs: float = -14.0,
        true_peak: float = -1.5,
    ) -> dict[str, Any]:
        v_src = Path(voice_path)
        dst = Path(out_wav)
        if not v_src.is_file():
            raise NonRetryableTransportError(f"Voice audio not found: {v_src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")

        inputs = ["-i", str(v_src)]
        has_bgm = bool(bgm_path and Path(bgm_path).is_file())
        has_sfx = bool(sfx_path and Path(sfx_path).is_file())
        if has_bgm:
            inputs.extend(["-i", str(bgm_path)])
        if has_sfx:
            inputs.extend(["-i", str(sfx_path)])

        if not has_bgm and not has_sfx:
            fc = f"[0:a]loudnorm=I={target_lufs}:TP={true_peak}:LRA=11[outa]"
        elif has_bgm and not has_sfx:
            # Sidechain ducking: voice compresses bgm (~-12dB during speech), then mix & loudnorm
            fc = (
                "[0:a]asplit=2[v_main][v_sc];"
                "[1:a]volume=0.5[bgm_pre];"
                "[bgm_pre][v_sc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=250:makeup=1[bgm_duck];"
                "[v_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
                f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11[outa]"
            )
        elif has_sfx and not has_bgm:
            fc = (
                "[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
                f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11[outa]"
            )
        else:
            fc = (
                "[0:a]asplit=2[v_main][v_sc];"
                "[1:a]volume=0.5[bgm_pre];"
                "[bgm_pre][v_sc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=250:makeup=1[bgm_duck];"
                "[v_main][bgm_duck][2:a]amix=inputs=3:duration=first:dropout_transition=2:normalize=0,"
                f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11[outa]"
            )

        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            *inputs,
            "-filter_complex",
            fc,
            "-map",
            "[outa]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "44100",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not dst.is_file():
            raise NonRetryableTransportError(f"ffmpeg mix_with_ducking failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta}

    async def concat_videos(self, video_paths: list[str | Path], out_mp4: str | Path) -> dict[str, Any]:
        if not video_paths:
            raise NonRetryableTransportError("concat_videos requires at least one video path")
        dst = Path(out_mp4)
        dst.parent.mkdir(parents=True, exist_ok=True)
        resolved = [Path(p).resolve() for p in video_paths]
        for p in resolved:
            if not p.is_file():
                raise NonRetryableTransportError(f"Concat input missing: {p}")

        if len(resolved) == 1:
            shutil.copy2(resolved[0], dst)
            meta = await self.probe(dst)
            return {"output_path": str(dst), "probe": meta}

        ffmpeg = resolve_media_binary("ffmpeg")
        list_file = dst.with_suffix(".concat.txt")
        lines = [f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in resolved]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(dst),
            ]
            # Handle silent video streams cleanly when inputs have no audio
            first_meta = await self.probe(resolved[0])
            if not first_meta["has_audio"]:
                cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(list_file),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(dst),
                ]
            code, _, stderr = await self._run_cmd(cmd)
            if code != 0 or not dst.is_file():
                raise NonRetryableTransportError(f"ffmpeg concat_videos failed: {stderr[-300:]}")
        finally:
            list_file.unlink(missing_ok=True)

        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta}

    async def burn_subtitles(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        srt_path: str | Path | None = None,
        mask_bottom_ratio: float = 0.0,
    ) -> dict[str, Any]:
        v_src = Path(video_path)
        dst = Path(out_mp4)
        if not v_src.is_file():
            raise NonRetryableTransportError(f"Video file not found: {v_src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")

        has_mask = mask_bottom_ratio > 0.0
        has_srt = bool(srt_path and Path(srt_path).is_file())

        if not has_mask and not has_srt:
            shutil.copy2(v_src, dst)
            meta = await self.probe(dst)
            return {"output_path": str(dst), "probe": meta}

        filters: list[str] = []
        if has_mask:
            ratio = min(0.35, max(0.05, float(mask_bottom_ratio)))
            filters.append(
                f"drawbox=x=0:y=ih*(1-{ratio:.3f}):w=iw:h=ih*{ratio:.3f}:color=black@0.72:t=fill"
            )
        if has_srt:
            escaped_srt = str(Path(srt_path).resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            filters.append(f"subtitles='{escaped_srt}'")

        vf = ",".join(filters)
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(v_src),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd)
        if code != 0 or not dst.is_file():
            # Fallback if local ffmpeg build lacks libass (`subtitles` filter):
            # apply bottom mask (if any) and embed SRT natively as an MP4 mov_text subtitle track.
            if has_srt:
                fallback_cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-i",
                    str(v_src),
                    "-i",
                    str(srt_path),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a?",
                    "-map",
                    "1:0",
                    *(["-vf", filters[0]] if has_mask else []),
                    "-c:v",
                    "libx264" if has_mask else "copy",
                    *(["-preset", "ultrafast", "-pix_fmt", "yuv420p"] if has_mask else []),
                    "-c:a",
                    "copy",
                    "-c:s",
                    "mov_text",
                    str(dst),
                ]
                code2, _, stderr2 = await self._run_cmd(fallback_cmd)
                if code2 != 0 or not dst.is_file():
                    raise NonRetryableTransportError(f"ffmpeg burn_subtitles fallback failed: {stderr2[-300:]}")
                meta = await self.probe(dst)
                return {
                    "output_path": str(dst),
                    "probe": meta,
                    "subtitle_mode": "embedded_mov_text",
                    "srt_path": str(srt_path),
                }
            raise NonRetryableTransportError(f"ffmpeg burn_subtitles failed: {stderr[-300:]}")

        meta = await self.probe(dst)
        return {
            "output_path": str(dst),
            "probe": meta,
            "subtitle_mode": "burned" if has_srt else "masked_only",
            "srt_path": str(srt_path) if has_srt else None,
        }


    async def prepare_reference_audio(
        self,
        audio_path: str | Path,
        out_dir: str | Path,
        *,
        max_sec: float = 29.0,
    ) -> dict[str, Any]:
        """Ensure reference audio is within 2..30s for mixed2video; trim cleanly to max_sec if longer."""
        src = Path(audio_path)
        meta = await self.probe(src)
        dur = float(meta.get("duration_sec") or 0.0)
        if dur < 1.5:
            raise NonRetryableTransportError(f"参考音频时长过短（{dur:.1f}s），至少需要 2 秒")
        if dur <= max_sec:
            return {"output_path": str(src), "trimmed": False, "duration_sec": dur}
        out_root = Path(out_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        out_file = out_root / f"{src.stem}_trimmed_{int(max_sec)}s.mp3"
        cmd = [
            resolve_media_binary("ffmpeg"),
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-t",
            f"{max_sec:.2f}",
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(out_file),
        ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=120.0)
        if code != 0 or not out_file.is_file() or out_file.stat().st_size == 0:
            raise NonRetryableTransportError(f"prepare_reference_audio failed: {stderr.strip()[:300]}")
        trimmed_meta = await self.probe(out_file)
        return {
            "output_path": str(out_file),
            "trimmed": True,
            "duration_sec": float(trimmed_meta.get("duration_sec") or max_sec),
        }

    @staticmethod
    def _resolve_1080p_target(width: float | None, height: float | None) -> tuple[int, int]:
        """Keep the display ratio and an even long edge, snapping e.g. 480x854 to 9:16."""
        if not width or not height or min(width, height) <= 0:
            return (1080, 1080)
        ratio = max(width, height) / min(width, height)
        long_side = 1920 if math.isclose(ratio, 16 / 9, rel_tol=0.005) else round(540 * ratio) * 2
        return (1080, long_side) if height > width else (long_side, 1080)

    @staticmethod
    def _scale_1080p(meta: dict[str, Any]) -> tuple[int, int, str]:
        """Match FFmpeg's autorotation and account for non-square input pixels."""
        x, y = float(meta.get("width") or 0), float(meta.get("height") or 0)
        if x <= 0 or y <= 0:
            raise NonRetryableTransportError("缺少有效的视频画面尺寸")
        sar = re.fullmatch(r"(\d+):(\d+)", str(meta.get("sample_aspect_ratio") or ""))
        if sar and int(sar[1]) and int(sar[2]):
            x *= int(sar[1]) / int(sar[2])
        if round(float(meta.get("rotation") or 0) / 90) % 2:
            x, y = y, x
        w, h = MediaProcessPool._resolve_1080p_target(x, y)
        # For encoder-rounded 9:16 sources scale uniformly, then trim the few extra edge pixels.
        factor = max(w / x, h / y)
        sw, sh = round(x * factor / 2) * 2, round(y * factor / 2) * 2
        scale = f"scale={sw}:{sh}:flags=lanczos"
        if (sw, sh) != (w, h):
            scale += f",crop={w}:{h}"
        return w, h, f"{scale},setsar=1"

    @staticmethod
    def _subtitle_font() -> tuple[str, Path | None]:
        """Use the installed face unless the user explicitly configured a local font file."""
        override = os.environ.get("FVIDEO_SUBTITLE_FONT_PATH", "").strip()
        if override:
            path = Path(override).expanduser()
            if path.is_file() and (family := _ass_font_family(path, path.stat().st_mtime_ns)):
                return family, path
        return _ZH_SUBTITLE_FONT, None

    @classmethod
    def _resolve_subtitle_font(cls, font_family: str) -> tuple[str, Path | None]:
        families = {"宋体": "Songti SC", "苹方": "PingFang SC", "楷体": "Kaiti SC"}
        if font_family in families:
            return families[font_family], None
        filenames = _CUSTOM_SUBTITLE_FONTS.get(font_family)
        if filenames:
            search_dirs = [_BUNDLED_FONT_DIR, Path.home() / "Library" / "Fonts"]
            for name in filenames:
                for base in search_dirs:
                    cand = base / name
                    if cand.is_file() and (family := _ass_font_family(cand, cand.stat().st_mtime_ns)):
                        return family, cand
            jy_cache = Path.home() / "Movies" / "JianyingPro" / "User Data" / "Cache" / "effect"
            if jy_cache.is_dir():
                for name in filenames:
                    for cand in jy_cache.glob(f"*/*/{name}"):
                        if cand.is_file() and (family := _ass_font_family(cand, cand.stat().st_mtime_ns)):
                            return family, cand
            raise NonRetryableTransportError(f"找不到字体文件：{font_family}（{filenames[0]}）")
        return cls._subtitle_font()

    async def export_clean_master(self, video_path: str | Path, out_mp4: str | Path) -> dict[str, Any]:
        """Export only the source picture and optional audio. Publish after FFprobe validation."""
        src, dst = Path(video_path), Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"找不到原片：{src}")
        if dst.suffix.lower() != ".mp4" or dst.is_dir():
            raise NonRetryableTransportError("1080P 底片需要独立的 MP4 文件路径")
        if src.resolve() == dst.resolve() or (dst.exists() and src.samefile(dst)):
            raise NonRetryableTransportError("1080P 底片不能覆盖原片")
        source = await self.probe(src)
        w, h, scale = self._scale_1080p(source)
        copy_video = (
            (source["width"], source["height"]) == (w, h)
            and source["video_codec"] == "h264"
            and source["pixel_format"] == "yuv420p"
            and source["sample_aspect_ratio"] == "1:1"
            and not source["rotation"]
        )
        copy_audio = source["audio_codec"] == "aac"
        cmd = [
            resolve_media_binary("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-xerror",
            "-copyts", "-i", str(src.resolve()), "-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn",
            "-map_metadata", "-1", "-map_chapters", "-1",
        ]
        if copy_video:
            cmd.extend(["-c:v", "copy"])
        else:
            # No fps, -r, or -shortest. Preserve fractional frame rates and varying frame intervals.
            cmd.extend([
                "-vf", scale, "-c:v", "libx264", "-preset", "slow", "-crf", "18",
                "-pix_fmt", "yuv420p", *ffmpeg_fps_mode_args("passthrough"),
            ])
            if source["video_time_base"]:
                cmd.extend(["-enc_time_base:v", source["video_time_base"]])
        if source["has_audio"]:
            cmd.extend(["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")

        dst.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".fvideo-master-", dir=dst.parent) as scratch:
            pending = Path(scratch) / "clean.mp4"
            cmd.extend(["-movflags", "+faststart", str(pending)])
            code, _, stderr = await self._run_cmd(cmd, timeout_sec=600.0)
            if code or not pending.is_file() or not pending.stat().st_size:
                raise NonRetryableTransportError(f"1080P 底片导出失败：{stderr.strip()[-600:]}")
            result = await self.probe(pending)
            if (
                (result["width"], result["height"]) != (w, h)
                or result["video_codec"] != "h264"
                or result["pixel_format"] != "yuv420p"
                or result["sample_aspect_ratio"] != "1:1"
                or result["rotation"]
                or result["has_subtitles"]
                or result["has_audio"] != source["has_audio"]
                or (result["has_audio"] and result["audio_codec"] != "aac")
                or result["duration_sec"] <= 0
            ):
                raise NonRetryableTransportError("1080P 底片的画面尺寸、编码或音轨校验未通过")
            if source["video_frames"] and result["video_frames"] != source["video_frames"]:
                raise NonRetryableTransportError("1080P 底片与原片帧数不一致")
            # Compare individual streams rather than container duration, which may include subtitles.
            for key in ("video_duration_sec", "audio_duration_sec"):
                if source[key] is not None and (result[key] is None or abs(source[key] - result[key]) > 0.08):
                    raise NonRetryableTransportError("1080P 底片与原片音视频时长不一致")
            if source["has_audio"]:
                def av_offset(meta: dict[str, Any]) -> float:
                    return (meta["video_start_sec"] or 0.0) - (meta["audio_start_sec"] or 0.0)

                if abs(av_offset(source) - av_offset(result)) > 0.08:
                    raise NonRetryableTransportError("1080P 底片与原片音画起点偏差过大")
            pending.replace(dst)
        return {
            "output_path": str(dst), "width": w, "height": h, "fps": result["fps"],
            "duration_sec": result["duration_sec"], "has_audio": result["has_audio"],
            "video_copied": copy_video, "audio_copied": copy_audio,
        }

    async def normalize_video_loudness(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        target_lufs: float = -14.0,
        true_peak: float = -1.5,
        upscale_1080p: bool = False,
        target_fps: int = 30,
    ) -> dict[str, Any]:
        """Normalize audio track to EBU R128 target loudness; optionally upscale 480p/720p to 1080p 30fps."""
        src = Path(video_path)
        out = Path(out_mp4)
        out.parent.mkdir(parents=True, exist_ok=True)
        src_meta = await self.probe(src)
        has_audio = bool(src_meta.get("has_audio", True))

        cmd = [
            resolve_media_binary("ffmpeg"),
            "-y",
            "-hide_banner",
            "-i",
            str(src),
        ]
        if upscale_1080p:
            _, _, scale = self._scale_1080p(src_meta)
            fps = max(24, int(target_fps or 30))
            cmd.extend(
                [
                    "-vf",
                    f"{scale},fps={fps}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "medium",
                    "-pix_fmt",
                    "yuv420p",
                    "-crf",
                    "23",
                    "-maxrate",
                    "6M",
                    "-bufsize",
                    "12M",
                    "-r",
                    str(fps),
                ]
            )
        else:
            cmd.extend(["-c:v", "copy"])

        if has_audio:
            cmd.extend(
                [
                    "-af",
                    # Some FFmpeg builds emit non-finite samples when normalizing silence.
                    f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11,"
                    "aeval='if(isnan(val(ch))+isinf(val(ch)),0,val(ch))':c=same",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                ]
            )
        else:
            cmd.append("-an")

        cmd.extend(["-movflags", "+faststart", str(out)])
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=300.0 if upscale_1080p else 180.0)
        if code != 0 or not out.is_file() or out.stat().st_size == 0:
            raise NonRetryableTransportError(f"normalize_video_loudness failed: {stderr.strip()[-600:]}")
        meta = await self.probe(out)
        return {
            "output_path": str(out),
            "duration_sec": meta.get("duration_sec", 0.0),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "fps": meta.get("fps"),
            "upscaled_1080p": bool(upscale_1080p),
        }

    async def _edit_input(self, path: str | Path, stream: str) -> tuple[Path, dict[str, Any]]:
        if not path or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", str(path)):
            raise NonRetryableTransportError("请选择本地媒体文件")
        src = Path(path).expanduser().resolve()
        if not src.is_file() or not src.stat().st_size:
            raise NonRetryableTransportError(f"找不到有效的本地文件：{src.name}")
        meta = await self.probe(src)
        if not meta[f"has_{stream}"]:
            track = "音轨" if stream == "audio" else "视频轨"
            raise NonRetryableTransportError(f"{src.name} 没有{track}")
        return src, meta

    async def _render_edit(
        self, inputs: list[Path], options: list[str], output: str | Path, *,
        video: dict[str, Any] | None = None, audio: bool = True,
    ) -> dict[str, Any]:
        """Only publish a complete, verified file. Leave the original and prior exports intact."""
        dst = Path(output).absolute()
        ext = ".mp4" if video else ".wav"
        if dst.suffix.lower() != ext or dst.exists() or dst.is_symlink():
            raise NonRetryableTransportError(f"请指定新的 {ext} 输出文件")
        dst.parent.mkdir(exist_ok=True, parents=True)
        cmd = [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-xerror"]
        for src in inputs:
            cmd.extend(["-protocol_whitelist", "file", "-i", str(src)])
        with TemporaryDirectory(dir=dst.parent, prefix=".fvideo-edit-") as temp:
            staged = Path(temp) / ("export" + ext)
            code, _, err = await self._run_cmd([*cmd, *options, str(staged)], timeout_sec=240)
            if code or not staged.is_file() or not staged.stat().st_size:
                raise NonRetryableTransportError(f"FFmpeg 处理失败：{err[-300:]}")
            probe = await self.probe(staged)
            if probe["has_audio"] != audio or probe["has_video"] != bool(video) or probe["duration_sec"] <= 0:
                raise NonRetryableTransportError("导出文件缺少有效的音视频轨道")
            if video:
                before = video["video_duration_sec"] or video["duration_sec"]
                after = probe["video_duration_sec"] or probe["duration_sec"]
                if abs(after - before) > 0.05 or (
                    video["video_frames"] and probe["video_frames"] and video["video_frames"] != probe["video_frames"]
                ):
                    raise NonRetryableTransportError("剪辑后的画面帧数或时长发生变化，已保留原片")
            staged.replace(dst)
        return {"output_path": str(dst), "probe": {**probe, "path": str(dst)}}

    async def extract_audio(self, video_path: str | Path, out_wav: str | Path) -> dict[str, Any]:
        """Export the complete first audio track, without splitting or mixing it."""
        src, meta = await self._edit_input(video_path, "audio")
        options = ["-map", "0:a:0", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
        if meta["audio_duration_sec"]:
            options.extend(["-t", str(meta["audio_duration_sec"])])
        return await self._render_edit([src], options, out_wav)

    async def replace_audio(
        self, video_path: str | Path, audio_path: str | Path, out_mp4: str | Path,
    ) -> dict[str, Any]:
        """Copy picture packets and conform the new sound to the picture, without looping."""
        src, meta = await self._edit_input(video_path, "video")
        track, _ = await self._edit_input(audio_path, "audio")
        duration = meta["video_duration_sec"] or meta["duration_sec"]
        options = [
            "-map", "0:V:0", "-map", "1:a:0", "-c:v", "copy",
            "-af", f"asetpts=PTS-STARTPTS,apad=whole_dur={duration},atrim=duration={duration}",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", "-movflags", "+faststart",
        ]
        return await self._render_edit([src, track], options, out_mp4, video=meta)

    async def reframe(
        self, video_path: str | Path, out_mp4: str | Path, *,
        frame_scale: float = 1.0, frame_x: float = 0.0, frame_y: float = 0.0,
        start_sec: float = 0.0, end_sec: float | None = None,
    ) -> dict[str, Any]:
        """Position the picture on its original canvas, optionally inside [start, end)."""
        values = (frame_scale, frame_x, frame_y, start_sec, end_sec if end_sec is not None else 0)
        if not all(type(v) in (int, float) and math.isfinite(v) for v in values) or not 0.10 <= frame_scale <= 10:
            raise NonRetryableTransportError("画面参数错误，缩放范围为 10% 到 1000%")
        limit = (1 + frame_scale) / 2 - min(0.1, frame_scale / 2)
        if max(abs(frame_x), abs(frame_y)) > limit:
            raise NonRetryableTransportError("画面参数错误，偏移超出可视范围")
        src, meta = await self._edit_input(video_path, "video")
        duration = meta["video_duration_sec"] or meta["duration_sec"]
        if end_sec is None:
            end_sec = duration
        if not 0 <= start_sec < end_sec <= duration + 0.001 or start_sec >= duration:
            raise NonRetryableTransportError(f"选区参数错误，起止时间须在 0 到 {duration} 秒内")
        end_sec = min(end_sec, duration)
        w, h = meta["width"], meta["height"]
        rotated = int(meta["rotation"]) % 180 == 90
        if rotated:  # ffmpeg applies the display rotation before filtering.
            w, h = h, w
        sar = str(meta.get("sample_aspect_ratio") or "")
        if not re.fullmatch(r"[1-9]\d*:[1-9]\d*", sar):
            sar = "1:1"
        sw, sh = sar.split(":")
        sar = f"{sh}/{sw}" if rotated else f"{sw}/{sh}"
        subsample = 1 if w % 2 or h % 2 else 2
        fmt = "yuv420" if subsample == 2 else "yuv444"

        def axis(length: int, offset: float) -> tuple[int, int, int, int]:
            # Crop to the visible area before scaling. At 1000% a centred 4K
            # canvas needs only the middle 384 x 216 pixels of the input.
            origin = length * (offset + (1 - frame_scale) / 2)
            extent = origin + frame_scale * length
            start = max(0, round(origin / subsample) * subsample)
            stop = min(length, round(extent / subsample) * subsample)
            start = min(start, length - subsample)
            stop = max(start + subsample, stop)
            # Chroma-aligned placement must not crop a fully visible edge,
            # especially when one output pixel represents ten input pixels.
            left = min(length - 1, max(0, round(-origin / frame_scale)))
            right = max(left + 1, min(length, round((length - origin) / frame_scale)))
            return left, right - left, start, stop - start

        x, cw, dx, dw = axis(w, frame_x)
        y, ch, dy, dh = axis(h, frame_y)
        transform = (
            f"crop={cw}:{ch}:{x}:{y}:exact=1,scale={dw}:{dh}:flags=lanczos,"
            f"pad={w}:{h}:{dx}:{dy}:color=black,setsar={sar}:max=65535"
        )
        if start_sec == 0 and end_sec == duration:
            filters = ["-map", "0:V:0", "-vf", transform]
        else:
            # Timestamps can be recurring decimals, e.g. frame 4 at 24 fps.
            # Move both thresholds back one microsecond to include only the in point.
            first = max(0, start_sec - 0.000001)
            stop = end_sec - 0.000001
            if stop <= first:
                raise NonRetryableTransportError("选区参数错误，请选择至少一帧画面")
            graph = (
                f"[0:V:0]split[main][src];[src]{transform}[patch];"
                f"[main][patch]overlay=format={fmt}:enable='gte(t,{first:.6f})*lt(t,{stop:.6f})'[v]"
            )
            filters = ["-filter_complex", graph, "-map", "[v]"]
        options = [
            *filters, "-map", "0:a?", *ffmpeg_fps_mode_args("passthrough"), "-c:v", "libx264", "-crf", "17", "-preset", "fast",
            "-pix_fmt", fmt + "p", "-c:a", "copy", "-movflags", "+faststart",
        ]
        result = await self._render_edit([src], options, out_mp4, video=meta, audio=meta["has_audio"])
        return {**result, "start_sec": start_sec, "end_sec": end_sec,
                "frame_scale": frame_scale, "frame_x": frame_x, "frame_y": frame_y}

    async def replace_video_range(
        self, video_path: str | Path, replacement_path: str | Path, out_mp4: str | Path, *,
        start_sec: float, end_sec: float,
    ) -> dict[str, Any]:
        """Use the original frame clock and audio; overlay only the selected half-open interval."""
        src, meta = await self._edit_input(video_path, "video")
        duration = meta["video_duration_sec"] or meta["duration_sec"]
        if not all(type(t) in (int, float) and math.isfinite(t) for t in (start_sec, end_sec)):
            raise NonRetryableTransportError("请指定有效的起止时间")
        if not 0 <= start_sec < end_sec <= duration + 0.001 or start_sec >= duration:
            raise NonRetryableTransportError(f"替换区间须在 0 到 {duration} 秒内，结束时间须大于开始时间")
        end_sec = min(end_sec, duration)
        # A time such as frame 4 at 24 fps is a recurring decimal. Round both
        # endpoints just below the frame (one AVTB tick) so the out point is excluded.
        first = max(0, int(start_sec * 1_000_000) - 1)
        stop = int(end_sec * 1_000_000) - 1
        if stop <= first:
            raise NonRetryableTransportError("请选择至少一帧画面")
        patch, _ = await self._edit_input(replacement_path, "video")
        w, h = meta["width"], meta["height"]
        if int(meta["rotation"]) % 180 == 90:
            w, h = h, w
        # FFmpeg's framesync samples the insert on each source frame. A shorter
        # insert holds its final frame up to the out point. Its sound is never mapped.
        limit = f"end_frame={meta['video_frames']}" if meta["video_frames"] else f"duration={duration}"
        graph = (
            f"[1:V:0]setpts=PTS-STARTPTS,trim=duration={end_sec - start_sec:.9f},"
            f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,"
            f"settb=AVTB,setpts=PTS+{first}[patch];"
            f"[0:V:0][patch]overlay=eof_action=repeat:repeatlast=1:"
            f"enable='gte(t,{first / 1_000_000:.6f})*lt(t,{stop / 1_000_000:.6f})',trim={limit}[v]"
        )
        options = [
            "-filter_complex", graph, "-map", "[v]", "-map", "0:a?", *ffmpeg_fps_mode_args("passthrough"),
            "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart",
        ]
        result = await self._render_edit([src, patch], options, out_mp4, video=meta, audio=meta["has_audio"])
        return {**result, "start_sec": start_sec, "end_sec": end_sec}

    async def add_material(
        self, video_path: str | Path, material_path: str | Path, out_mp4: str | Path, *,
        material_kind: str, material_mode: str, start_sec: float, material_duration: float,
        material_in_sec: float = 0.0, material_gain_db: float = 0.0, material_sound: bool = False,
        material_scale: float = 1.0, material_mute_original: bool = False,
        material_x: float = 0, material_y: float = 0,
    ) -> dict[str, Any]:
        """Render a timeline overlay, ripple insertion or audio mix onto a new version."""
        from transports.task_material import Material

        clip = Material(material_kind, material_mode, start_sec, material_duration, material_in_sec,
                        material_gain_db, material_sound, material_scale, material_mute_original, material_x, material_y)
        source, meta = await self._edit_input(video_path, "video")
        asset, info = await self._edit_input(material_path, "audio" if material_kind == "audio" else "video")
        if material_kind == "audio":
            info["audio_duration_sec"] = await self._playable_audio_duration(asset, info)
        options, expected, audio, start, length = clip.plan(meta, info)
        result = await self._render_edit([source, asset], options, out_mp4, video=expected, audio=audio)
        return {**result, "start_sec": start, "material_duration": length,
                "material_kind": material_kind, "material_mode": material_mode}

    async def mute_video(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        keep_silent_track: bool = True,
    ) -> dict[str, Any]:
        """Mute video audio (either strip audio stream or replace with silent AAC track for player compatibility)."""
        src = Path(video_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg = resolve_media_binary("ffmpeg")
        if keep_silent_track:
            # -shortest can stop silent AAC early when the copied video has B-frames.
            # Bound just the generated input and preserve every packet of video.
            meta = await self.probe(src)
            duration = meta["video_duration_sec"] or meta["duration_sec"]
            if not duration or duration <= 0:
                raise NonRetryableTransportError("无法读取视频时长")
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-i",
                str(src),
                "-f",
                "lavfi",
                "-t",
                str(duration),
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(dst),
            ]
        else:
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-i",
                str(src),
                "-c:v",
                "copy",
                "-an",
                "-movflags",
                "+faststart",
                str(dst),
            ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=180.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg mute_video failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta, "muted": True}

    async def trim_and_crop(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        start_sec: float = 0.0,
        end_sec: float | None = None,
        crop_top_ratio: float = 0.0,
        crop_bottom_ratio: float = 0.0,
    ) -> dict[str, Any]:
        """Trim start/end seconds and optionally crop top/bottom margins cleanly via FFmpeg."""
        src = Path(video_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src_meta = await self.probe(src)
        total_dur = float(src_meta.get("duration_sec") or 0.0)
        s = max(0.0, float(start_sec))
        e = float(end_sec) if end_sec is not None and float(end_sec) > 0 else total_dur
        if total_dur > 0:
            e = min(total_dur, e)
        if e <= s + 0.2:
            raise NonRetryableTransportError(f"剪裁区间无效：起始 {s:.1f}s 必须小于结束 {e:.1f}s")

        top_r = max(0.0, min(0.35, float(crop_top_ratio)))
        bot_r = max(0.0, min(0.35, float(crop_bottom_ratio)))
        if top_r + bot_r >= 0.65:
            raise NonRetryableTransportError("上下裁切比例合计不可超过 65%")

        vf_parts: list[str] = []
        if top_r > 0.0 or bot_r > 0.0:
            keep_h = max(0.35, 1.0 - top_r - bot_r)
            vf_parts.append(f"crop=iw:trunc(ih*{keep_h:.4f}/2)*2:0:trunc(ih*{top_r:.4f}/2)*2")

        ffmpeg = resolve_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-ss",
            f"{s:.3f}",
            "-to",
            f"{e:.3f}",
            "-i",
            str(src),
            *(["-vf", ",".join(vf_parts)] if vf_parts else []),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            *(["-c:a", "aac", "-b:a", "192k"] if src_meta.get("has_audio") else ["-an"]),
            "-movflags",
            "+faststart",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=240.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg trim_and_crop failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta, "start_sec": s, "end_sec": e}

    @staticmethod
    def parse_cut_ranges(
        cut_ranges: list[tuple[float, float]] | list[list[float]] | None = None,
        cut_ranges_text: str = "",
    ) -> list[tuple[float, float]]:
        """Parse cut ranges from either [[start, end], ...] or text like '4.2-5.8, 10-11.5'."""
        parsed: list[tuple[float, float]] = []
        if cut_ranges:
            for item in cut_ranges:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    a, b = float(item[0]), float(item[1])
                    if b > a:
                        parsed.append((max(0.0, a), b))
        if cut_ranges_text and cut_ranges_text.strip():
            for token in re.split(r"[,;\n，；]+", cut_ranges_text.strip()):
                tok = token.strip()
                if not tok:
                    continue
                m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*$", tok)
                if m:
                    a, b = float(m.group(1)), float(m.group(2))
                    if b > a:
                        parsed.append((max(0.0, a), b))
        return parsed

    async def cut_out_ranges(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        cut_ranges: list[tuple[float, float]] | list[list[float]] | None = None,
        cut_ranges_text: str = "",
    ) -> dict[str, Any]:
        """Remove one or more unwanted time ranges (e.g. AI glitch frames) and seamlessly stitch the rest."""
        src = Path(video_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        src_meta = await self.probe(src)
        dur = float(src_meta.get("duration_sec") or 0.0)
        if dur <= 0.1:
            raise NonRetryableTransportError("Source video duration is too short to cut")

        raw_cuts = self.parse_cut_ranges(cut_ranges=cut_ranges, cut_ranges_text=cut_ranges_text)
        if not raw_cuts:
            raise NonRetryableTransportError("请指定至少一个有效的剪除时间段（例如 4.2-5.8）")

        # Keep one-frame edits and the single frames between non-adjacent cuts.
        min_span = 0.5 / max(1, float(src_meta.get("fps") or 24))

        clamped = sorted((max(0.0, min(dur, a)), max(0.0, min(dur, b))) for a, b in raw_cuts)
        merged_cuts: list[tuple[float, float]] = []
        for a, b in clamped:
            if b - a < min_span:
                continue
            if merged_cuts and a <= merged_cuts[-1][1] + min_span:
                merged_cuts[-1] = (merged_cuts[-1][0], max(merged_cuts[-1][1], b))
            else:
                merged_cuts.append((a, b))
        if not merged_cuts:
            raise NonRetryableTransportError("剪除区间超出视频时长或过短")

        # Build complementary keep ranges
        keep_ranges: list[tuple[float, float]] = []
        cursor = 0.0
        for a, b in merged_cuts:
            if a - cursor >= min_span:
                keep_ranges.append((cursor, a))
            cursor = max(cursor, b)
        if dur - cursor >= min_span:
            keep_ranges.append((cursor, dur))
        if not keep_ranges:
            raise NonRetryableTransportError("剪除区间覆盖了整个视频，没有可保留的画面片段")

        has_audio = bool(src_meta.get("has_audio"))
        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        for idx, (k0, k1) in enumerate(keep_ranges):
            filter_parts.append(f"[0:v]trim=start={k0:.8f}:end={k1:.8f},setpts=PTS-STARTPTS[v{idx}]")
            if has_audio:
                filter_parts.append(f"[0:a]atrim=start={k0:.8f}:end={k1:.8f},asetpts=PTS-STARTPTS[a{idx}]")
                concat_inputs.append(f"[v{idx}][a{idx}]")
            else:
                concat_inputs.append(f"[v{idx}]")

        n_seg = len(keep_ranges)
        if has_audio:
            filter_parts.append(f"{''.join(concat_inputs)}concat=n={n_seg}:v=1:a=1[outv][outa]")
        else:
            filter_parts.append(f"{''.join(concat_inputs)}concat=n={n_seg}:v=1:a=0[outv]")

        ffmpeg = resolve_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[outv]",
            *(["-map", "[outa]"] if has_audio else ["-an"]),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            *(["-c:a", "aac", "-b:a", "192k"] if has_audio else []),
            "-movflags",
            "+faststart",
            str(dst),
        ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=240.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg cut_out_ranges failed: {stderr[-300:]}")
        out_meta = await self.probe(dst)
        removed_sec = round(sum(b - a for a, b in merged_cuts), 3)
        return {
            "output_path": str(dst),
            "probe": out_meta,
            "cut_ranges": [[round(a, 3), round(b, 3)] for a, b in merged_cuts],
            "keep_ranges": [[round(a, 3), round(b, 3)] for a, b in keep_ranges],
            "removed_sec": removed_sec,
        }

    async def merge_videos(
        self,
        video_paths: list[str | Path],
        out_mp4: str | Path,
    ) -> dict[str, Any]:
        """Merge multiple videos into one MP4, auto-normalizing resolution, aspect ratio, fps, and audio."""
        if len(video_paths) < 2:
            raise NonRetryableTransportError("merge_videos 需要至少 2 段视频才能合并")
        resolved = [Path(p).resolve() for p in video_paths]
        for p in resolved:
            if not p.is_file():
                raise NonRetryableTransportError(f"待合并视频不存在: {p}")

        dst = Path(out_mp4)
        dst.parent.mkdir(parents=True, exist_ok=True)
        metas = [await self.probe(p) for p in resolved]
        first = metas[0]
        target_w = max(2, int(first.get("width") or 720) // 2 * 2)
        target_h = max(2, int(first.get("height") or 1280) // 2 * 2)
        raw_fps = float(first.get("fps") or 24.0)
        target_fps = max(24, min(30, round(raw_fps))) if raw_fps > 0 else 24
        any_audio = any(bool(m.get("has_audio")) for m in metas)

        ffmpeg = resolve_media_binary("ffmpeg")
        cmd: list[str] = [ffmpeg, "-y", "-hide_banner"]
        for p in resolved:
            cmd.extend(["-i", str(p)])

        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        for idx, m in enumerate(metas):
            clip_dur = max(0.1, float(m.get("duration_sec") or 1.0))
            filter_parts.append(
                f"[{idx}:v]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,"
                f"setsar=1,fps={target_fps},format=yuv420p[v{idx}]"
            )
            if any_audio:
                if m.get("has_audio"):
                    filter_parts.append(
                        f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                        f"aresample=async=1:first_pts=0[a{idx}]"
                    )
                else:
                    filter_parts.append(
                        f"anullsrc=r=48000:cl=stereo,atrim=0:{clip_dur:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                    )
                concat_inputs.append(f"[v{idx}][a{idx}]")
            else:
                concat_inputs.append(f"[v{idx}]")

        n_clips = len(resolved)
        if any_audio:
            filter_parts.append(f"{''.join(concat_inputs)}concat=n={n_clips}:v=1:a=1[outv][outa]")
        else:
            filter_parts.append(f"{''.join(concat_inputs)}concat=n={n_clips}:v=1:a=0[outv]")

        cmd.extend([
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[outv]",
            *(["-map", "[outa]"] if any_audio else ["-an"]),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            *(["-c:a", "aac", "-b:a", "192k"] if any_audio else []),
            "-movflags",
            "+faststart",
            str(dst),
        ])
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=360.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg merge_videos failed: {stderr[-300:]}")
        out_meta = await self.probe(dst)
        return {
            "output_path": str(dst),
            "probe": out_meta,
            "clip_count": n_clips,
            "clips": [str(p) for p in resolved],
        }

    async def _playable_audio_duration(self, path: Path, meta: dict[str, Any]) -> float:
        """Measure MP3 after removing encoder delay and end padding, as in playback."""
        if meta.get("audio_codec") != "mp3":
            return float(meta.get("audio_duration_sec") or meta["duration_sec"])
        code, _, log = await self._run_cmd([
            resolve_media_binary("ffmpeg"), "-nostdin", "-nostats", "-v", "info", "-xerror",
            "-protocol_whitelist", "file", "-i", str(path), "-map", "0:a:0",
            "-af", "aresample=48000,astats=measure_perchannel=none:measure_overall=Number_of_samples",
            "-f", "null", "-",
        ], timeout_sec=120)
        samples = re.findall(r"Number of samples:\s*(\d+)", log)
        if code or not samples or not int(samples[-1]):
            raise NonRetryableTransportError(f"无法读取 {path.name} 的有效录音时长")
        return int(samples[-1]) / 48000

    async def patch_video_audio_segment(
        self,
        video_path: str | Path,
        patch_audio_path: str | Path,
        out_mp4: str | Path,
        *,
        start_sec: float = 0.0,
        end_sec: float | None = None,
        replace_mode: str = "patch_range",
        patch_volume_db: float = 0.0,
        voice_in_sec: float = 0.0,
        voice_out_sec: float | None = None,
        voice_offset_sec: float = 0.0,
        voice_speed: float = 1.0,
        voice_gain_db: float = 0.0,
        background_path: str | Path | None = None,
        background_in_sec: float = 0.0,
    ) -> dict[str, Any]:
        """Patch a time range of a video's audio (e.g. re-recording a few lines via Doubao TTS 2.0),
        replace the full audio track, or mix voiceover over original audio."""
        values = (start_sec, end_sec if end_sec is not None else 0, patch_volume_db, voice_in_sec,
                  voice_out_sec if voice_out_sec is not None else 0, voice_offset_sec, voice_speed,
                  voice_gain_db, background_in_sec)
        if not all(type(v) in (int, float) and math.isfinite(v) for v in values):
            raise NonRetryableTransportError("录音覆盖参数必须是有限数值")
        if not 0.5 <= voice_speed <= 2 or not -18 <= voice_gain_db <= 12:
            raise NonRetryableTransportError("录音速度须为 0.5 到 2 倍，增益须为 -18 到 +12 dB")
        if min(voice_in_sec, voice_offset_sec, background_in_sec) < 0:
            raise NonRetryableTransportError("录音入点、延迟和背景音入点不能为负")
        if background_in_sec and background_path is None:
            raise NonRetryableTransportError("请先选择背景音文件")
        src, vid_meta = await self._edit_input(video_path, "video")
        aud, aud_meta = await self._edit_input(patch_audio_path, "audio")
        inputs = [src, aud]
        vid_dur = float(vid_meta.get("video_duration_sec") or vid_meta["duration_sec"])
        patch_dur = float(aud_meta.get("audio_duration_sec") or aud_meta["duration_sec"])
        has_audio = bool(vid_meta.get("has_audio"))
        mode = (replace_mode or "patch_range").strip().lower()
        t0 = max(0.0, min(vid_dur - 0.05, float(start_sec or 0.0)))
        vol_filter = f",volume={patch_volume_db:.1f}dB" if abs(patch_volume_db) > 0.05 else ""
        delay_ms = max(0, round(t0 * 1000))

        if mode == "replace_full":
            fc = (
                f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo{vol_filter},"
                f"apad=whole_dur={vid_dur:.3f},atrim=0:{vid_dur:.3f},asetpts=PTS-STARTPTS[outa]"
            )
            effective_end = min(vid_dur, patch_dur)
        elif mode == "mix_full" and has_audio:
            fc = (
                f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=-10dB[orig];"
                f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo{vol_filter},"
                f"adelay={delay_ms}|{delay_ms}[patch];"
                f"[orig][patch]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                f"atrim=0:{vid_dur:.3f},asetpts=PTS-STARTPTS[outa]"
            )
            effective_end = min(vid_dur, t0 + patch_dur)
        else:
            # Trim the insert before delaying it. Sample boundaries keep the next
            # word intact, even when the supplied recording exceeds the selection.
            if mode == "patch_range" and (not 0 <= start_sec < vid_dur or (
                end_sec is not None and not start_sec < end_sec <= vid_dur + 0.001
            )):
                raise NonRetryableTransportError("语音覆盖范围超出当前视频，请重新选择入点和出点")
            # A player may report either the MP3 container end or its gapless
            # decoded end. Accept both and trim to the real decoded samples.
            playable = await self._playable_audio_duration(aud, aud_meta)
            if voice_out_sec is not None and voice_out_sec > max(playable, patch_dur) + 0.001:
                raise NonRetryableTransportError("录音出点超出录音时长")
            source_end = playable if voice_out_sec is None else min(voice_out_sec, playable)
            if not voice_in_sec < source_end:
                raise NonRetryableTransportError("请在录音内选择有效入点和出点")
            t0 = float(start_sec) if mode == "patch_range" else t0
            length = (source_end - voice_in_sec) / voice_speed
            requested_end = end_sec if mode == "patch_range" and end_sec is not None else t0 + voice_offset_sec + length
            effective_end = min(vid_dur, requested_end)
            if t0 + voice_offset_sec >= effective_end:
                raise NonRetryableTransportError("录音插入时间须在视频选区内")
            a, b, total, insert, clip_in, clip_out = (
                round(t * 48000) for t in (t0, effective_end, vid_dur, t0 + voice_offset_sec, voice_in_sec, source_end)
            )
            span = min(b - insert, round(length * 48000))
            if span <= 0 or clip_in >= clip_out:
                raise NonRetryableTransportError("请选择有效录音和非空选区")
            fade = min(0.01, span / 96000)
            fade_out_st = span / 48000 - fade
            layout = "mono" if vid_meta.get("audio_channels") == 1 else "stereo"
            audio_fmt = f"aformat=sample_rates=48000:channel_layouts={layout}"
            # Keep any intentional leading silence on a source with delayed audio.
            bed = (f"[0:a]aresample=48000:first_pts=0,{audio_fmt},asetpts=PTS-STARTPTS,"
                   if has_audio else "anullsrc=r=48000:cl=stereo,")
            tempo = f",atempo={voice_speed:.8f}" if voice_speed != 1 else ""
            gain = f",volume={voice_gain_db:.4f}dB" if voice_gain_db else ""
            mix = "[patch]"
            background = ""
            if background_path is not None:
                bg, bg_meta = await self._edit_input(background_path, "audio")
                bg_duration = await self._playable_audio_duration(bg, bg_meta)
                if background_in_sec + (b - a) / 48000 > bg_duration + 0.001:
                    raise NonRetryableTransportError("背景音剩余时长不足以覆盖整个选区")
                inputs.append(bg)
                bg_in = round(background_in_sec * 48000)
                background = (
                    f"[2:a]{audio_fmt},atrim=start_sample={bg_in}:end_sample={bg_in+b-a},"
                    f"asetpts=PTS-STARTPTS,adelay={a}S:all=1[bg];"
                )
                mix += "[bg]amix=inputs=2:duration=longest:normalize=0,"
            fc = (
                f"{bed}apad=whole_len={total},atrim=end_sample={total},"
                f"aeval='if(between(n,{a},{b-1}),0,val(ch))':c=same[orig];"
                f"[1:a]{audio_fmt},atrim=start_sample={clip_in}:end_sample={clip_out},"
                f"asetpts=PTS-STARTPTS{tempo}{vol_filter}{gain},atrim=end_sample={span},"
                f"afade=t=in:d={fade:.6f},afade=t=out:st={fade_out_st:.6f}:d={fade:.6f},"
                f"adelay={insert}S:all=1[patch];{background}"
                # Protect only the replacement mix. Compensate look-ahead latency
                # to keep the original audio and the insertion on their exact samples.
                # FFmpeg 4.4 lacks latency=1. attack=5 ms at 48 kHz buffers 240
                # samples including the current one, so flush and skip 239 samples.
                f"{mix}apad=pad_len=239,alimiter=limit=0.74:level=0:attack=5,"
                "atrim=start_sample=239,asetpts=PTS-STARTPTS[replacement];"
                "[orig][replacement]amix=inputs=2:duration=first:normalize=0[outa]"
            )

        options = [
            "-filter_complex", fc, "-map", "0:V:0", "-map", "[outa]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        ]
        result = await self._render_edit(inputs, options, out_mp4, video=vid_meta)
        return {
            **result,
            "replace_mode": mode,
            "start_sec": round(t0, 3),
            "end_sec": round(effective_end, 3),
            "patch_duration_sec": round(patch_dur, 3),
        }

    async def concat_audio_with_pause(
        self,
        audio_paths: list[str | Path],
        out_audio: str | Path,
        *,
        pause_ms: int = 350,
    ) -> dict[str, Any]:
        """Concatenate multiple dialogue audio clips with clean silence pauses between turns."""
        if not audio_paths:
            raise NonRetryableTransportError("concat_audio_with_pause 需要至少 1 段音频")
        resolved = [Path(p).resolve() for p in audio_paths]
        for p in resolved:
            if not p.is_file():
                raise NonRetryableTransportError(f"待拼接音频不存在: {p}")
        dst = Path(out_audio)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if len(resolved) == 1:
            shutil.copy2(resolved[0], dst)
            meta = await self.probe(dst)
            return {"output_path": str(dst), "probe": meta, "turn_count": 1}

        pause_sec = max(0.0, min(3.0, pause_ms / 1000.0))
        ffmpeg = resolve_media_binary("ffmpeg")
        cmd: list[str] = [ffmpeg, "-y", "-hide_banner"]
        for p in resolved:
            cmd.extend(["-i", str(p)])

        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        for idx in range(len(resolved)):
            filter_parts.append(f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{idx}]")
            concat_inputs.append(f"[a{idx}]")
            if pause_sec >= 0.02 and idx < len(resolved) - 1:
                filter_parts.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{pause_sec:.3f},asetpts=PTS-STARTPTS[p{idx}]")
                concat_inputs.append(f"[p{idx}]")

        filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(concat_inputs)}:v=0:a=1[outa]")
        is_wav = dst.suffix.lower() == ".wav"
        cmd.extend([
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[outa]",
            *(["-c:a", "pcm_s16le"] if is_wav else ["-c:a", "libmp3lame", "-b:a", "192k"]),
            str(dst),
        ])
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=180.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg concat_audio_with_pause failed: {stderr[-300:]}")
        meta = await self.probe(dst)
        return {"output_path": str(dst), "probe": meta, "turn_count": len(resolved)}

    async def blur_subtitle_region(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        bottom_ratio: float = 0.16,
        blur_strength: int = 12,
    ) -> dict[str, Any]:
        """Compatibility for older scripts using a single bottom percentage."""
        from transports.subtitle_removal import remove_subtitles

        ratio = max(0.06, min(0.35, float(bottom_ratio)))
        data = await remove_subtitles(
            self, Path(video_path), Path(out_mp4), mode="blur",
            rect=(0.0, 1.0 - ratio, 1.0, ratio), blur_strength=max(3, min(25, int(blur_strength))),
        )
        return {**data, "bottom_ratio": ratio}

    @staticmethod
    def subtitle_script_for_region(region: str | None, requested: str | None = None) -> str:
        """Resolve caption script independently of the spoken script and prompt."""
        name = re.sub(r"[\s_-]+", "", str(region or "").lower()).replace("臺", "台").replace("灣", "湾")
        if name in {
            "tw", "hk", "zhtw", "zhhk", "台湾", "香港", "taiwan", "hongkong",
            "中国台湾", "中國台湾", "中国香港", "中國香港",
        }:
            return "zh_hant"
        return str(requested or "original").strip().lower()

    @staticmethod
    def convert_chinese_script(text: str, zh_script: str = "original") -> str:
        """Convert Chinese subtitle text to Simplified (`zh_hans`) or Traditional (`zh_hant`)."""
        mode = str(zh_script or "original").strip().lower()
        if not text or mode in {"", "original", "auto", "keep"}:
            return text
        try:
            import zhconv
        except ImportError:
            return text
        if mode in {"zh_hans", "zh-cn", "sc", "simplified", "简体"}:
            return str(zhconv.convert(text, "zh-cn"))
        if mode in {"zh_hant", "zh-tw", "zh-hk", "tc", "traditional", "繁体", "繁體"}:
            # Legacy simplified copy still needs a caption projection. Re-converting
            # native dialogue can change the author's spelling (e.g. 台灣 -> 臺灣).
            if zhconv.issimp(text, full=True) is not True:
                return text
            return str(zhconv.convert(text, "zh-hant", _CANTONESE_CAPTION_FORMS))
        return text

    @staticmethod
    def segment_subtitle_text(text: str) -> list[str]:
        """Split Chinese/Cantonese copywriting cleanly into balanced <=16-char caption lines."""
        cleaned = (text or "").strip()
        if not cleaned:
            raise NonRetryableTransportError("字幕文案不能为空")

        # A line break from an edited SRT is a deliberate cue boundary.
        raw_chunks = [
            c.strip() for c in re.split(r"[\r\n]+|(?<=[。！？?!，,；;])(?!(?<=\d,)\d)", cleaned) if c.strip()
        ]
        chunks: list[str] = []
        for seg in raw_chunks:
            seg = seg.rstrip("，,；;")
            if not seg:
                continue
            if len(seg) <= 16:
                chunks.append(seg)
            else:
                # Avoid a 13-character cue followed by a 2-3 character flash.
                step = math.ceil(len(seg) / math.ceil(len(seg) / 13))
                for i in range(0, len(seg), step):
                    part = seg[i : i + step].strip()
                    if part:
                        chunks.append(part)
        return chunks or [cleaned[:16]]

    @staticmethod
    def _group_primary_sentences(primary_chunks: list[str]) -> list[tuple[int, int]]:
        """Group timed Chinese subtitle chunks into full sentences using terminal punctuation."""
        if not primary_chunks:
            return []
        groups: list[tuple[int, int]] = []
        start = 0
        end_re = re.compile(r"[。！？!?…]+[」』”\"'】）)]*$")
        for idx, chunk in enumerate(primary_chunks):
            if end_re.search((chunk or "").strip()):
                groups.append((start, idx + 1))
                start = idx + 1
        if start < len(primary_chunks):
            groups.append((start, len(primary_chunks)))
        return groups

    @staticmethod
    def _split_english_into_slots(text: str, count: int) -> list[str]:
        """Split a single English sentence into `count` balanced clause/word slots."""
        cleaned = re.sub(r"\s+", " ", (text or "").strip())
        if count <= 0:
            return []
        if not cleaned:
            return [""] * count
        if count == 1:
            return [cleaned]
        slots = [cleaned]
        clause_re = re.compile(r"(?<=[.!?;,:])\s+|(?<=[—–])\s*")
        clauses = [part.strip() for part in clause_re.split(cleaned) if part.strip()]
        if len(clauses) == count:
            return clauses
        while len(slots) < count:
            longest_idx = max(range(len(slots)), key=lambda i: len(slots[i].split()))
            candidate = slots[longest_idx]
            sub = [c.strip() for c in clause_re.split(candidate) if c.strip()]
            if len(sub) >= 2:
                # Choose the punctuation split closest to equal character weight.
                total_len = sum(len(x) for x in sub)
                best_k = 1
                best_diff = float("inf")
                acc = 0
                for k in range(1, len(sub)):
                    acc += len(sub[k - 1])
                    diff = abs(acc - (total_len - acc))
                    if diff < best_diff:
                        best_diff = diff
                        best_k = k
                left = " ".join(sub[:best_k]).strip()
                right = " ".join(sub[best_k:]).strip()
                slots[longest_idx : longest_idx + 1] = [left, right]
                continue
            words = candidate.split()
            if len(words) >= 2:
                mid = len(words) // 2
                slots[longest_idx : longest_idx + 1] = [
                    " ".join(words[:mid]),
                    " ".join(words[mid:]),
                ]
            else:
                slots.append("")
        return slots[:count]

    @staticmethod
    def _split_english_for_window(
        sentence: str,
        duration_sec: float,
        *,
        max_chars: int = 58,
        max_words: int = 11,
    ) -> list[str]:
        """Split an English sentence into natural subtitle cues fitting its spoken window."""
        cleaned = re.sub(r"\s+", " ", (sentence or "").strip())
        if not cleaned:
            return []
        words = cleaned.split()
        if (len(cleaned) <= max_chars and len(words) <= max_words) or duration_sec <= 2.4:
            return [cleaned]
        needed = max(math.ceil(len(cleaned) / max_chars), math.ceil(len(words) / max_words))
        max_by_time = max(1, int(duration_sec // 0.9))
        target = max(1, min(4, needed, max_by_time))
        parts = [p for p in MediaProcessPool._split_english_into_slots(cleaned, target) if p.strip()]
        return parts or [cleaned]

    @staticmethod
    def _extract_english_units(
        *,
        secondary_lines: list[str] | None = None,
        secondary_text: str = "",
        expected_groups: int = 0,
    ) -> list[str]:
        """Extract ordered English sentences/lines from explicit lines or paragraph text."""
        if secondary_lines:
            cleaned = [re.sub(r"\s+", " ", str(s or "").strip()) for s in secondary_lines if str(s or "").strip()]
            if cleaned:
                if expected_groups > 0 and len(cleaned) == expected_groups:
                    return cleaned
                if len(cleaned) > 1 or not secondary_text.strip():
                    return cleaned
        raw = (secondary_text or "").strip()
        if not raw:
            return []
        explicit_lines = [re.sub(r"\s+", " ", ln.strip()) for ln in raw.splitlines() if ln.strip()]
        if expected_groups > 0 and len(explicit_lines) == expected_groups:
            return explicit_lines
        if len(explicit_lines) > 1:
            return explicit_lines
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
        if expected_groups > 0 and len(sentences) == expected_groups:
            return sentences
        return sentences or explicit_lines

    @staticmethod
    def _build_aligned_english_cues(
        zh_entries: list[dict[str, Any]],
        *,
        secondary_text: str = "",
        secondary_lines: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Build sentence-synchronized English cues that never drift across Chinese sentences."""
        if not zh_entries:
            return []
        raw_lines = (
            [re.sub(r"\s+", " ", str(s or "").strip()) for s in secondary_lines if str(s or "").strip()]
            if secondary_lines
            else [re.sub(r"\s+", " ", ln.strip()) for ln in (secondary_text or "").splitlines() if ln.strip()]
        )
        # Case 1: Exact 1-to-1 per Chinese cue (e.g., per-cue translation).
        if raw_lines and len(raw_lines) == len(zh_entries):
            return [
                {"start_sec": e["start_sec"], "end_sec": e["end_sec"], "en": line}
                for e, line in zip(zh_entries, raw_lines, strict=True)
                if line
            ]

        primary_chunks = [str(e.get("zh") or "") for e in zh_entries]
        groups = MediaProcessPool._group_primary_sentences(primary_chunks)
        en_units = MediaProcessPool._extract_english_units(
            secondary_lines=secondary_lines,
            secondary_text=secondary_text,
            expected_groups=len(groups),
        )
        if not en_units:
            return []

        cues: list[dict[str, Any]] = []
        # Case 2: Exact sentence-level alignment (1 English sentence per Chinese sentence group).
        if groups and len(en_units) == len(groups):
            for (g_start, g_end), en_sent in zip(groups, en_units, strict=True):
                win_start = float(zh_entries[g_start]["start_sec"])
                win_end = float(zh_entries[g_end - 1]["end_sec"])
                win_dur = max(0.25, win_end - win_start)
                parts = MediaProcessPool._split_english_for_window(en_sent, win_dur)
                weights = [max(1, len(p)) for p in parts]
                total_w = sum(weights)
                cursor = win_start
                consumed = 0
                for idx_p, (part, w) in enumerate(zip(parts, weights, strict=True)):
                    consumed += w
                    stop = win_end if idx_p == len(parts) - 1 else round(win_start + win_dur * consumed / total_w, 3)
                    stop = max(round(cursor + 0.05, 3), min(win_end, stop))
                    cues.append({"start_sec": round(cursor, 3), "end_sec": round(stop, 3), "en": part})
                    cursor = stop
            return cues

        # Case 3: Fallback when sentence counts differ — distribute proportionally by char weight
        # across the overall speech span instead of crowding lines into tiny trailing Chinese cues.
        span_start = float(zh_entries[0]["start_sec"])
        span_end = float(zh_entries[-1]["end_sec"])
        span_dur = max(0.5, span_end - span_start)
        all_parts: list[str] = []
        total_chars = max(1, sum(len(u) for u in en_units))
        for unit in en_units:
            est_dur = span_dur * max(1, len(unit)) / total_chars
            all_parts.extend(MediaProcessPool._split_english_for_window(unit, est_dur))
        if not all_parts:
            return []
        weights = [max(1, len(p)) for p in all_parts]
        total_w = sum(weights)
        cursor = span_start
        consumed = 0
        for idx_p, (part, w) in enumerate(zip(all_parts, weights, strict=True)):
            consumed += w
            stop = span_end if idx_p == len(all_parts) - 1 else round(span_start + span_dur * consumed / total_w, 3)
            stop = max(round(cursor + 0.05, 3), min(span_end, stop))
            cues.append({"start_sec": round(cursor, 3), "end_sec": round(stop, 3), "en": part})
            cursor = stop
        return cues

    @staticmethod
    def _align_secondary_lines(
        target_count: int,
        *,
        secondary_lines: list[str] | None = None,
        secondary_text: str = "",
        primary_chunks: list[str] | None = None,
    ) -> list[str]:
        """Align English (or any secondary language) subtitle lines 1-to-1 with primary chunks."""
        if target_count <= 0:
            return []
        if secondary_lines:
            cleaned = [re.sub(r"\s+", " ", str(s or "").strip()) for s in secondary_lines]
            if any(cleaned):
                if len(cleaned) == target_count:
                    return cleaned
                if not primary_chunks:
                    if len(cleaned) >= target_count:
                        return cleaned[:target_count]
                    return cleaned + [""] * (target_count - len(cleaned))
                if not secondary_text:
                    secondary_text = "\n".join(s for s in cleaned if s)
        raw = (secondary_text or "").strip()
        if not raw:
            return []
        explicit_lines = [re.sub(r"\s+", " ", ln.strip()) for ln in raw.splitlines() if ln.strip()]
        if len(explicit_lines) == target_count:
            return explicit_lines
        # Sentence-group-aware alignment when primary Chinese chunks are available.
        if primary_chunks and len(primary_chunks) == target_count:
            groups = MediaProcessPool._group_primary_sentences(primary_chunks)
            en_units = MediaProcessPool._extract_english_units(
                secondary_lines=secondary_lines,
                secondary_text=raw,
                expected_groups=len(groups),
            )
            # Older translations sometimes split one two-clause sentence into
            # two lines. Only join them when there is a single matching boundary.
            if len(en_units) == len(groups) + 1:
                candidates = [
                    i for i, (start, stop) in enumerate(groups)
                    if stop - start == 2 and all(
                        not re.search(r"(?<=[.!?;,:])\s+", line) for line in en_units[i:i + 2]
                    )
                ]
                if len(candidates) == 1:
                    i = candidates[0]
                    en_units[i:i + 2] = [" ".join(en_units[i:i + 2])]
            if groups and len(en_units) == len(groups):
                aligned: list[str] = []
                for (g_start, g_end), en_sent in zip(groups, en_units, strict=True):
                    aligned.extend(MediaProcessPool._split_english_into_slots(en_sent, g_end - g_start))
                if len(aligned) == target_count:
                    return aligned
        if len(explicit_lines) > 1:
            clauses = explicit_lines
        else:
            clauses = [c.strip() for c in re.split(r"(?<=[.!?;,])\s+", raw) if c.strip()]
        if len(clauses) == target_count:
            return clauses
        # Proportionally distribute words across target_count slots so timing stays smooth
        words = raw.split()
        if not words:
            return [""] * target_count
        if len(clauses) > target_count:
            out: list[str] = []
            for idx in range(target_count):
                s_i = round(idx * len(clauses) / target_count)
                e_i = round((idx + 1) * len(clauses) / target_count)
                out.append(" ".join(clauses[s_i:e_i]).strip())
            return out
        # len(clauses) < target_count: preserve existing line/clause boundaries by
        # iteratively splitting the longest multi-word clause at punctuation or midpoint.
        slots = list(clauses)
        while len(slots) < target_count:
            longest_idx = max(range(len(slots)), key=lambda i: len(slots[i].split()))
            candidate = slots[longest_idx]
            sub_clauses = [c.strip() for c in re.split(r"(?<=[.!?;,])\s+", candidate) if c.strip()]
            if len(sub_clauses) >= 2:
                mid = len(sub_clauses) // 2
                left = " ".join(sub_clauses[:mid]).strip()
                right = " ".join(sub_clauses[mid:]).strip()
                slots[longest_idx : longest_idx + 1] = [left, right]
                continue
            c_words = candidate.split()
            if len(c_words) >= 2:
                mid = len(c_words) // 2
                slots[longest_idx : longest_idx + 1] = [
                    " ".join(c_words[:mid]),
                    " ".join(c_words[mid:]),
                ]
            else:
                slots.append("")
        return slots[:target_count]

    @staticmethod
    def _format_srt_time(sec: float) -> str:
        total_ms = max(0, round(sec * 1000))
        ms = total_ms % 1000
        total_s = total_ms // 1000
        s = total_s % 60
        total_m = total_s // 60
        m = total_m % 60
        h = total_m // 60
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    @staticmethod
    def _caption_boundaries(chunks: list[str], text: str, zh_script: str) -> list[str]:
        # SRT display text is punctuation-free. Recover sentence boundaries
        # only for an exact cue-by-cue match, never across a user edit.
        pool = MediaProcessPool
        planned = pool.segment_subtitle_text(pool.convert_chinese_script(text, zh_script))
        if len(chunks) == len(planned) and all(
            re.sub(r"[\W_]", "", a) == re.sub(r"[\W_]", "", b)
            for a, b in zip(chunks, planned, strict=True)
        ):
            return planned
        return chunks

    @staticmethod
    def _build_timed_bilingual_entries(
        text: str,
        duration_sec: float,
        *,
        zh_script: str = "original",
        secondary_text: str = "",
        secondary_lines: list[str] | None = None,
        timed_segments: list[tuple[float, float, str]] | None = None,
    ) -> list[dict[str, Any]]:
        """Build 1-to-1 synchronized ZH + EN caption timeline entries."""
        if timed_segments:
            chunks = [seg for _, _, seg in timed_segments]
            if secondary_text or secondary_lines:
                chunks = MediaProcessPool._caption_boundaries(chunks, text, zh_script)
        else:
            converted = MediaProcessPool.convert_chinese_script(text, zh_script)
            chunks = MediaProcessPool.segment_subtitle_text(converted)
        en_lines = MediaProcessPool._align_secondary_lines(
            len(chunks),
            secondary_lines=secondary_lines,
            secondary_text=secondary_text,
            primary_chunks=chunks,
        )
        entries: list[dict[str, Any]] = []
        if timed_segments:
            for idx, (t0, t1, seg) in enumerate(timed_segments):
                entries.append(
                    {
                        "index": idx + 1,
                        "start_sec": round(max(0.0, float(t0)), 3),
                        "end_sec": round(min(duration_sec, max(float(t0) + 0.25, float(t1))), 3),
                        "zh": seg,
                        "en": en_lines[idx] if idx < len(en_lines) else "",
                    }
                )
            return entries

        speak_span = min(duration_sec, max(1.5, duration_sec - (1.4 if duration_sec > 5.0 else 0.2)))
        weights = [max(2, len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", c))) for c in chunks]
        total_w = max(1, sum(weights))
        # A minimum of 350 ms per cue can exhaust a short clip before the last line.
        durations = [max(0.35, speak_span * w / total_w) for w in weights]
        scale = min(1.0, duration_sec / sum(durations))
        cursor = 0.0
        for idx, (seg, seg_dur) in enumerate(zip(chunks, durations, strict=True)):
            t0 = cursor
            t1 = min(duration_sec, cursor + seg_dur * scale)
            cursor = t1
            entries.append(
                {
                    "index": idx + 1,
                    "start_sec": round(t0, 3),
                    "end_sec": round(t1, 3),
                    "zh": seg,
                    "en": en_lines[idx] if idx < len(en_lines) else "",
                }
            )
        return entries

    @staticmethod
    def subtitle_display_text(text: str) -> str:
        """Remove punctuation only after cue timing and translation. Keep numbers and English words intact."""
        result = []
        for index, char in enumerate(text):
            if unicodedata.category(char).startswith("P") or char in "~～":
                prev = text[index - 1] if index else " "
                after = text[index + 1] if index + 1 < len(text) else " "
                number = prev.isnumeric() and (char in "%％" or (after.isnumeric() and char in ".,:：/-–~～"))
                word = prev.isascii() and prev.isalpha() and after.isascii() and after.isalpha()
                if not number and not (word and char in "'’-"):
                    if word:
                        result.append(" ")
                    continue
            result.append(char)
        return "\n".join(line.strip() for line in "".join(result).splitlines() if line.strip())

    @staticmethod
    def _render_srt_entries(entries: list[dict[str, Any]], *, field: str = "zh") -> str:
        blocks: list[str] = []
        seq = 1
        for item in entries:
            body = MediaProcessPool.subtitle_display_text(str(item.get(field) or ""))
            if not body:
                continue
            t0 = MediaProcessPool._format_srt_time(float(item["start_sec"]))
            t1 = MediaProcessPool._format_srt_time(float(item["end_sec"]))
            blocks.append(f"{seq}\n{t0} --> {t1}\n{body}\n")
            seq += 1
        return "\n".join(blocks)

    @staticmethod
    def _read_srt_segments(srt: str) -> list[tuple[float, float, str]]:
        """Use only a complete, valid SRT. Never silently lose a malformed cue."""
        times = r"(\d{1,4}):([0-5]\d):([0-5]\d)[,.](\d{3})"
        cues = []
        srt = (srt or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
        for block in re.split(r"\n[ \t]*\n+", srt):
            lines = block.strip().splitlines()
            if lines and lines[0].strip().isdigit():
                lines.pop(0)
            if len(lines) < 2 or not (match := re.fullmatch(rf"{times}\s*-->\s*{times}", lines[0].strip())):
                return []
            h, m, s, ms, h2, m2, s2, ms2 = map(int, match.groups())
            start = h * 3600 + m * 60 + s + ms / 1000
            end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000
            if start >= end:
                return []
            cues.append((start, end, "\n".join(lines[1:])))
        return cues

    @staticmethod
    def _subtitle_shot_segments(
        video_prompt: str, text: str, duration: float, zh_script: str,
    ) -> list[tuple[float, float, str]]:
        """Honor speech windows and leave silent shots blank, unless the script has since changed."""
        if not video_prompt:
            return []
        from workflows.storyboard_format import SHOT_RE, TIME_RANGE, VOICE_RE, normalize_storyboard

        prompt = normalize_storyboard(video_prompt, infer_heading=True)
        shots = list(SHOT_RE.finditer(prompt))
        voice = VOICE_RE
        if not shots:
            # showroom_copy.visuals writes unnumbered windows followed by 花花「...」.
            shots = list(re.finditer(rf"(?m)^[ \t]*{TIME_RANGE}[ \t　:：]+", prompt))
            voice = re.compile(r'(?m)^[ \t]*(?:花花|富婆)[ \t]*[「“"](?P<text>[^\n]+)[」”"][ \t]*$')
        windows = []
        last_end = 0.0
        for i, shot in enumerate(shots):
            if not shot["start"] or not shot["end"]:
                return []
            start, end = float(shot["start"]), float(shot["end"])
            if not last_end <= start < end <= duration:
                return []
            last_end = end
            limit = shots[i + 1].start() if i + 1 < len(shots) else len(prompt)
            speech = "".join(v["text"].strip() for v in voice.finditer(prompt, shot.end(), limit))
            if speech:
                windows.append((start, end, speech))

        def words(value: str) -> str:
            return re.sub(r"[\W_]+", "", MediaProcessPool.convert_chinese_script(value, zh_script))

        if text and words(text) != words("".join(line for _, _, line in windows)):
            return []
        cues = []
        for start, end, line in windows:
            parts = MediaProcessPool.segment_subtitle_text(MediaProcessPool.convert_chinese_script(line, zh_script))
            weight = sum(map(len, parts))
            cursor = start
            consumed = 0
            for part in parts:
                consumed += len(part)
                stop = round(start + (end - start) * consumed / weight, 3)
                if stop <= cursor:
                    return []
                cues.append((cursor, stop, part))
                cursor = stop
        return cues

    @staticmethod
    def _jianying_font_sizes(font_size: int, en_font_size: int | None, w: int, h: int) -> tuple[int, int]:
        """Support Jianying's 13/10 sizes and the older 720p-based sizes."""
        scale = min(w, h) / 1080.0
        zh = max(36, round(font_size * scale * (5.23 if font_size <= 24 else 1.5 * 1.18)))
        en = int(en_font_size or 0)
        return zh, max(24, round(en * scale * (4.73 if en <= 22 else 1.5 * 1.2) if en else zh * 0.76))

    @staticmethod
    def build_subtitle_files(
        *,
        region: str,
        zh_text: str,
        en_text: str = "",
        bilingual: bool = True,
        duration: float,
        ratio: str,
        video_prompt: str = "",
        zh_srt: str = "",
        en_srt: str = "",
        zh_script: str = "original",
        font_size: int = 13,
        en_font_size: int = 10,
        zh_y_pos: int = -430,
        en_y_pos: int = -560,
        include_ass: bool = True,
    ) -> dict[str, str]:
        """Build editable SRTs and a styled ASS in memory without rendering or translating."""
        from workflows.storyboard_format import spoken_copy_text

        pool = MediaProcessPool
        zh_script = pool.subtitle_script_for_region(region, zh_script)
        text = spoken_copy_text(zh_text or "", video_prompt).strip()
        zh = pool._read_srt_segments(zh_srt)
        en = pool._read_srt_segments(en_srt)
        if not zh:
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("请提供有效的视频时长")
            zh = pool._subtitle_shot_segments(video_prompt, text, duration, zh_script)
        if zh:
            entries = [
                {"start_sec": a, "end_sec": b, "zh": pool.convert_chinese_script(line, zh_script)}
                for a, b, line in zh
            ]
        elif text:
            entries = pool._build_timed_bilingual_entries(text, duration, zh_script=zh_script)
        else:
            raise ValueError("没有可用的中文字幕文案")
        if en:
            # A post-edited English track can legitimately have independent cue boundaries.
            entries.extend({"start_sec": a, "end_sec": b, "en": line} for a, b, line in en)
            entries.sort(key=lambda e: e["start_sec"])
        elif en_text and en_text.strip():
            # Keep identical (start_sec, end_sec) with each Chinese cue while aligning strictly
            # inside Chinese sentence groups so English never drifts AND Jianying never flips tracks.
            zh_only = [e for e in entries if e.get("zh")]
            chunks = [str(e["zh"]) for e in zh_only]
            lines = pool._align_secondary_lines(
                len(zh_only),
                secondary_text=en_text,
                primary_chunks=pool._caption_boundaries(chunks, text, zh_script),
            )
            for entry, line in zip(zh_only, lines, strict=True):
                entry["en"] = line

        files = {"zh.srt": pool._render_srt_entries(entries)}
        if en_body := pool._render_srt_entries(entries, field="en"):
            files["en.srt"] = en_body
        if not include_ass:
            return files

        w, h = 1080, 1920
        if match := re.fullmatch(r"\s*(\d{1,4})\s*[:：/x×]\s*(\d{1,4})\s*", ratio or ""):
            x, y = map(int, match.groups())
            if 0 < x and 0 < y and 0.25 <= x / y <= 4:
                w, h = pool._resolve_1080p_target(x, y)
        zh_fs, en_fs = pool._jianying_font_sizes(font_size, en_font_size, w, h)
        # Jianying stacks simultaneous captions from the bottom up in file order.
        # Keep the explicit ASS positions for renderers that support them.
        ass_entries = []
        if bilingual:
            ass_entries.extend(dict(e, zh="") for e in entries if e.get("en"))
        ass_entries.extend(dict(e, en="") for e in entries if e.get("zh"))
        ass_entries.sort(key=lambda e: e["start_sec"])
        ass = pool._build_ass_from_copywriting(
            "".join(e.get("zh", "") for e in entries), duration, entries=ass_entries,
            play_res_x=w, play_res_y=h, preset_style="jianying_9x16", zh_script=zh_script,
            font_size=zh_fs, en_font_size=en_fs, zh_y_pos=zh_y_pos, en_y_pos=en_y_pos,
        )
        files["subtitles.ass"] = ass
        return files

    @staticmethod
    def _build_ass_from_copywriting(
        text: str,
        duration_sec: float,
        *,
        play_res_x: int = 720,
        play_res_y: int = 1280,
        font_size: int = 38,
        margin_v: int = 110,
        zh_script: str = "original",
        secondary_text: str = "",
        secondary_lines: list[str] | None = None,
        en_font_size: int | None = None,
        timed_segments: list[tuple[float, float, str]] | None = None,
        preset_style: str = "legacy",
        zh_font_name: str | None = None,
        zh_y_pos: int = -430,
        en_y_pos: int = -560,
        entries: list[dict[str, Any]] | None = None,
        separate_tracks: bool = False,
        subtitle_color: str = "#FFFFFF",
        outline_color: str = "#000000",
        outline_width: float | None = None,
        background_color: str = "#000000",
        background_opacity: float = 0,
    ) -> str:
        """Auto-segment copywriting into crisp single- or bilingual (ZH SC/TC + EN) ASS subtitles."""
        if entries is None:
            entries = MediaProcessPool._build_timed_bilingual_entries(
                text,
                duration_sec,
                zh_script=zh_script,
                secondary_text=secondary_text,
                secondary_lines=secondary_lines,
                timed_segments=timed_segments,
            )
        has_secondary = any(bool(e.get("en")) for e in entries)
        primary_font = zh_font_name or MediaProcessPool._subtitle_font()[0]
        # A synthetic bold flag selects Heavy instead of the requested Demibold.
        zh_bold_flag = -1 if primary_font.startswith(("PingFang", "Heiti")) else 0
        jianying = preset_style == "jianying_9x16"
        system_font = "System Font" if jianying and _MAC_SYSTEM_FONT.is_file() else "Helvetica Neue"

        def ass_color(rgb: str, alpha: int = 0) -> str:
            if not isinstance(rgb, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", rgb):
                raise NonRetryableTransportError("字幕颜色须使用 #RRGGBB 格式")
            return f"&H{alpha:02X}{rgb[5:7]}{rgb[3:5]}{rgb[1:3]}".upper()

        if outline_width is not None and (type(outline_width) not in (float, int) or not 0 <= outline_width <= 8):
            raise NonRetryableTransportError("字幕描边宽度须在 0 到 8 之间")
        if type(background_opacity) not in (float, int) or not 0 <= background_opacity <= 1:
            raise NonRetryableTransportError("字幕背景不透明度须在 0 到 1 之间")
        primary = ass_color(subtitle_color)
        outline = ass_color(outline_color)
        background = ass_color(background_color, round((1 - background_opacity) * 255))
        if not background_opacity:
            background = "&H64000000" if jianying else "&H90000000"
        colors = f"{primary},{primary},{outline},{background}"

        def border(default_width: float) -> str:
            width = default_width if outline_width is None else outline_width
            # libass BorderStyle 4 draws BackColour behind the outlined text.
            # Its Shadow field sets box padding without moving the glyphs.
            return f"4,{width},{4 + width}" if background_opacity else f"1,{width},0"

        def _fmt_ass_time(sec: float) -> str:
            total_cs = max(0, round(sec * 100))
            cs = total_cs % 100
            total_s = total_cs // 100
            s = total_s % 60
            total_m = total_s // 60
            m = total_m % 60
            h = total_m // 60
            return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

        zh_position = en_position = ""
        if jianying:
            eff_en_fs = max(20, int(en_font_size) if en_font_size else round(font_size * 0.76))
            # Jianying 9:16 coordinate mapping (center=0, downward negative on 1080x1920 reference)
            cx = round(play_res_x / 2.0)
            zh_cy = round((play_res_y / 2.0) - (zh_y_pos * (play_res_y / 1920.0)))
            en_cy = round((play_res_y / 2.0) - (en_y_pos * (play_res_y / 1920.0)))
            zh_cy = max(40, min(play_res_y - 40, zh_cy))
            en_cy = max(40, min(play_res_y - 40, en_cy))
            side_margin = max(40, round(140 * (play_res_x / 1080.0)))
            zh_outline = round(max(2.5, 4.5 * (play_res_x / 1080.0)), 1)
            en_outline = round(max(2.0, 3.5 * (play_res_x / 1080.0)), 1)

            zh_position = f"{{\\an5\\pos({cx},{zh_cy})}}"
            en_position = f"{{\\an5\\pos({cx},{en_cy})}}"
            if separate_tracks:
                # Anchor the adjacent edges. Additional lines grow away from the
                # other language, with the same font size for every cue.
                split = (zh_cy + en_cy) // 2
                zh_bottom = min(zh_cy + font_size // 2, split - 10)
                en_top = max(en_cy - eff_en_fs // 2, split + 10)
                zh_position = f"{{\\an2\\pos({cx},{zh_bottom})}}"
                en_position = f"{{\\an8\\pos({cx},{en_top})}}"
            styles = [
                f"Style: Default,{primary_font},{font_size},{colors},"
                f"{zh_bold_flag},0,0,0,100,100,1,0,{border(zh_outline)},5,{side_margin},{side_margin},0,1"
            ]
            if has_secondary:
                styles.append(
                    f"Style: Secondary,{system_font},{eff_en_fs},{colors},"
                    f"0,0,0,0,100,100,0,0,{border(en_outline)},5,{side_margin},{side_margin},0,1"
                )

        else:
            eff_en_fs = max(16, int(en_font_size) if en_font_size else round(font_size * 0.62))
            primary_margin_v = margin_v + round(eff_en_fs * 1.9) + 12 if has_secondary else margin_v
            styles = [
                f"Style: Default,{primary_font},{font_size},{colors},"
                f"{zh_bold_flag},0,0,0,100,100,1,0,{border(3)},2,36,36,{primary_margin_v},1"
            ]
            if has_secondary:
                styles.append(
                    f"Style: Secondary,{system_font},{eff_en_fs},{colors},"
                    f"0,0,0,0,100,100,0.4,0,{border(2)},2,36,36,{margin_v},1"
                )

        header = (
            "[Script Info]\n"
            "ScriptType: v4.00+\n"
            f"PlayResX: {play_res_x}\n"
            f"PlayResY: {play_res_y}\n"
            f"WrapStyle: {0 if jianying else 2}\n"
            "ScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            + "\n".join(styles)
            + "\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        )
        lines = [header]
        for item in entries:
            t0_s = _fmt_ass_time(float(item["start_sec"]))
            t1_s = _fmt_ass_time(float(item["end_sec"]))
            for field, style, pos, left, right in (
                ("zh", "Default", zh_position, "（", "）"),
                ("en", "Secondary", en_position, "(", ")"),
            ):
                if body := MediaProcessPool.subtitle_display_text(str(item.get(field) or "")):
                    safe = body.replace("\\", "\\\\").replace("{", left).replace("}", right)
                    safe = r"\N".join(safe.splitlines())
                    lines.append(f"Dialogue: 0,{t0_s},{t1_s},{style},,0,0,0,,{pos}{safe}\n")
        return "".join(lines)

    @staticmethod
    def _voiced_proportional_segments(
        chunks: list[str], gaps: list[dict[str, float]], dur: float,
    ) -> list[tuple[float, float, str]]:
        """Spread chunks over the audible parts of the clip by text length, skipping real silences."""
        if not chunks or dur <= 0:
            return []
        voiced: list[tuple[float, float]] = []
        cursor = 0.0
        for gap in sorted(gaps, key=lambda g: g["start_sec"]):
            if gap["start_sec"] > cursor:
                voiced.append((cursor, gap["start_sec"]))
            cursor = max(cursor, gap["end_sec"])
        if cursor < dur:
            voiced.append((cursor, dur))
        voiced = [(a, b) for a, b in voiced if b - a > 0.05]
        total = sum(b - a for a, b in voiced)
        if total < 1.0:
            return []

        def real_time(t: float) -> float:
            for a, b in voiced:
                if t <= b - a:
                    return a + t
                t -= b - a
            return voiced[-1][1]

        weights = [max(1, len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", c))) for c in chunks]
        whole = sum(weights)
        out: list[tuple[float, float, str]] = []
        done = 0
        for chunk, w in zip(chunks, weights, strict=True):
            start = real_time(total * done / whole)
            done += w
            end = real_time(total * done / whole)
            out.append((round(start, 3), round(max(end, start + 0.2), 3), chunk))
        return out

    async def _resolve_timed_segments_asr(
        self,
        src: Path,
        *,
        text: str,
        dur: float,
        zh_script: str,
        align_with_asr: bool,
        asr_language: str | None,
        has_audio: bool,
        allow_fallback: bool = True,
        asr_result: dict[str, Any] | None = None,
        saved_srt: str = "",
    ) -> tuple[list[tuple[float, float, str]] | None, str]:
        saved = self._read_srt_segments(saved_srt) if saved_srt else []

        def comparable(value: str) -> str:
            display = self.subtitle_display_text(self.convert_chinese_script(value, zh_script))
            return "".join(display.split())

        if (saved and saved[-1][1] <= dur + 0.01
                and all(b <= c for (_, b, _), (c, _, _) in zip(saved, saved[1:]))
                and comparable(text) == "".join(comparable(s) for _, _, s in saved)):
            return ([(a, b, self.convert_chinese_script(s, zh_script)) for a, b, s in saved], "saved")
        if not align_with_asr or not has_audio:
            return (None, "proportional")
        try:
            from transports.asr_engine import align_chunks_to_asr, is_mlx_whisper_available, transcribe_media

            if asr_result and asr_result.get("unavailable") and allow_fallback:
                return (None, "proportional_no_asr")
            has_speech = asr_result and (asr_result.get("words") or asr_result.get("segments"))
            if not has_speech and allow_fallback and not is_mlx_whisper_available():
                return (None, "proportional_no_asr")

            converted = self.convert_chinese_script(text, zh_script) if (text or "").strip() else ""
            # Transcribe the actual speech first. Prompting with the full script can cause
            # Whisper to repeat it in a single truncated segment with broken word times.
            asr_res = asr_result if has_speech else await transcribe_media(src, language=asr_language)
            if converted:
                chunks = self.segment_subtitle_text(converted)
                aligned = align_chunks_to_asr(chunks, asr_res, dur)
                if aligned:
                    try:
                        gaps = (await self.detect_silence(src, noise_db=-35.0, min_duration_sec=0.15))["intervals"]
                    except Exception:
                        gaps = []
                    # A short cue or a long outro must not shift every spoken word.
                    # Move an onset out of a measured pause, leaving other anchors intact.
                    result = []
                    for start, end, line in aligned:
                        for gap in gaps:
                            if gap["start_sec"] - 0.06 <= start < gap["end_sec"] <= end - 0.3:
                                start = gap["end_sec"]
                                break
                        result.append((start, end, line))
                    if any(b > c for (_, b, _), (c, _, _) in zip(result, result[1:])) or (
                        result[-1][1] < dur - 1.5 and len("".join(chunks)) > 12 * result[-1][1]
                    ):
                        return (self._voiced_proportional_segments(chunks, gaps, dur), "proportional_fallback")
                    return (result, "asr_aligned")
                return (None, "proportional_fallback")
            direct: list[tuple[float, float, str]] = []
            for seg in asr_res.get("segments") or []:
                st = self.convert_chinese_script(str(seg.get("text") or "").strip(), zh_script)
                if st:
                    direct.append((float(seg.get("start") or 0.0), float(seg.get("end") or 0.0), st))
            if direct:
                return (direct, "asr_direct")
            return (None, "proportional_fallback")
        except Exception:
            if not allow_fallback:
                raise
            return (None, "proportional_fallback")

    async def export_bilingual_srt(
        self,
        video_path: str | Path,
        *,
        text: str,
        zh_script: str = "original",
        secondary_text: str = "",
        secondary_lines: list[str] | None = None,
        align_with_asr: bool = True,
        asr_language: str | None = "zh",
        zh_srt_path: str | Path | None = None,
        en_srt_path: str | Path | None = None,
        asr_result: dict[str, Any] | None = None,
        saved_srt: str = "",
    ) -> dict[str, Any]:
        """Export paired ZH + EN .srt files alongside the video so Finder shows all 3 files together."""
        src = Path(video_path)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        meta = await self.probe(src)
        dur = float(meta.get("duration_sec") or 10.0)
        has_audio = bool(meta.get("has_audio", True))

        timed_segments, timing_source = await self._resolve_timed_segments_asr(
            src,
            text=text,
            dur=dur,
            zh_script=zh_script,
            align_with_asr=align_with_asr,
            asr_language=asr_language,
            has_audio=has_audio,
            allow_fallback=True,
            asr_result=asr_result,
            saved_srt=saved_srt,
        )
        entries = self._build_timed_bilingual_entries(
            text,
            dur,
            zh_script=zh_script,
            secondary_text=secondary_text,
            secondary_lines=secondary_lines,
            timed_segments=timed_segments,
        )
        zh_dst = Path(zh_srt_path) if zh_srt_path else src.with_name(f"{src.stem}_zh.srt")
        en_dst = Path(en_srt_path) if en_srt_path else src.with_name(f"{src.stem}_en.srt")
        zh_dst.parent.mkdir(parents=True, exist_ok=True)
        zh_srt = self._render_srt_entries(entries, field="zh")
        zh_dst.write_text(zh_srt, encoding="utf-8")

        en_srt = self._render_srt_entries(entries, field="en")
        written_en: str | None = None
        if en_srt.strip():
            en_dst.parent.mkdir(parents=True, exist_ok=True)
            en_dst.write_text(en_srt, encoding="utf-8")
            written_en = str(en_dst)

        return {
            "output_path": str(src),
            "zh_srt_path": str(zh_dst),
            "en_srt_path": written_en,
            "timing_source": timing_source,
            "duration_sec": dur,
            "segment_count": len(entries),
            "entries": entries,
        }

    async def burn_bilingual_srt(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        zh_srt: str,
        en_srt: str,
    ) -> dict[str, Any]:
        """Burn two independently timed SRT tracks without realigning or modifying the original."""
        src, dst = Path(video_path), Path(out_mp4)
        if dst.suffix.lower() != ".mp4" or dst.exists() or dst.is_symlink():
            raise NonRetryableTransportError("中英字幕成片需要新的 MP4 文件路径，不能覆盖已有文件")
        source = await self.probe(src)
        duration = source["video_duration_sec"] or source["duration_sec"]
        if not source["has_video"] or not duration or duration <= 0:
            raise NonRetryableTransportError("中英字幕成片需要有效的视频画面")

        # Test actual presentation times, including variable-rate footage. An
        # interval inside the container duration can still fall between frames.
        async def frame_times(path: Path) -> list[float]:
            code, stdout, _ = await self._run_cmd([
                resolve_media_binary("ffprobe"), "-v", "error", "-select_streams", "V:0",
                "-show_entries", "packet=pts_time", "-of", "json", "-protocol_whitelist", "file",
                str(path.resolve()),
            ])
            packets = json.loads(stdout).get("packets", []) if not code else []
            times = sorted(float(p["pts_time"]) for p in packets if "pts_time" in p)
            if not times:
                raise NonRetryableTransportError("无法核对字幕对应的视频帧时间")
            return times

        frames = await frame_times(src)
        entries = []
        for field, label, body in (("zh", "中文", zh_srt), ("en", "英文", en_srt)):
            visible = False
            for start, end, text in self._read_srt_segments(body):
                if not self.subtitle_display_text(text):
                    continue
                # ASS rounds to centiseconds and excludes the end timestamp.
                index = bisect_left(frames, round(start * 100) / 100)
                if index < len(frames) and frames[index] < round(end * 100) / 100:
                    visible = True
                    entries.append({"start_sec": start, "end_sec": end, field: text})
            if not visible:
                raise NonRetryableTransportError(f"{label}字幕为空、格式错误或未覆盖任何视频帧")

        # A virtual canvas keeps the typography proportional even for 480p.
        # The actual frame dimensions and timing are left untouched.
        w, h, _ = self._scale_1080p(source)
        zh_size, en_size = self._jianying_font_sizes(13, 10, w, h)
        family, font = self._subtitle_font()
        ass = self._build_ass_from_copywriting(
            "", duration, entries=sorted(entries, key=lambda e: e["start_sec"]), play_res_x=w, play_res_y=h,
            preset_style="jianying_9x16", zh_font_name=family, font_size=zh_size, en_font_size=en_size,
            separate_tracks=True,
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".fvideo-sub-", dir=dst.parent) as scratch, TemporaryDirectory() as tmp:
            pending = Path(scratch) / "video.mp4"
            script = Path(tmp) / "bilingual.ass"
            script.write_text(ass, encoding="utf-8")
            fonts = Path(tmp) / "fonts"
            fonts.mkdir()
            for path in {font, _MAC_SYSTEM_FONT}:
                if path and path.is_file():
                    (fonts / path.name).symlink_to(path.resolve())
            vf = f"ass='{script}':fontsdir='{fonts}'"
            cmd = [
                resolve_media_binary("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-xerror",
                "-copyts", "-i", str(src.resolve()), "-map", "0:V:0", "-map", "0:a?", "-sn", "-dn",
                "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                *ffmpeg_fps_mode_args("passthrough"), "-c:a", "copy",
            ]
            if source["video_time_base"]:
                cmd.extend(["-enc_time_base:v", source["video_time_base"]])
            cmd.extend(["-movflags", "+faststart", str(pending)])
            code, _, err = await self._run_cmd(cmd, timeout_sec=600.0)
            if code or not pending.is_file() or not pending.stat().st_size:
                raise NonRetryableTransportError(f"中英字幕烧录失败：{err.strip()[-500:]}")
            result = await self.probe(pending)
            rendered = await frame_times(pending)
            if len(frames) != len(rendered) or any(abs(a - b) > 0.001 for a, b in zip(frames, rendered, strict=True)):
                raise NonRetryableTransportError("中英字幕成片与原片的视频帧时间不一致")
            size = source["width"], source["height"]
            if round(source["rotation"] / 90) % 2:
                size = size[::-1]
            if (
                (result["width"], result["height"]) != size or result["rotation"]
                or result["video_codec"] != "h264" or result["has_subtitles"]
                or (source["video_frames"] and result["video_frames"] != source["video_frames"])
                or result["has_audio"] != source["has_audio"] or result["audio_codec"] != source["audio_codec"]
                or any(source[key] is not None and (result[key] is None or abs(source[key] - result[key]) > 0.08)
                       for key in ("video_duration_sec", "audio_duration_sec", "video_start_sec", "audio_start_sec"))
            ):
                raise NonRetryableTransportError("中英字幕成片的画面、时间或音轨校验失败")
            try:
                os.link(pending, dst)  # Atomic publish, also refuses files created during rendering.
            except FileExistsError as exc:
                raise NonRetryableTransportError("中英字幕成片已存在，未覆盖") from exc
        return {
            "output_path": str(dst), "probe": {**result, "path": str(dst)},
            "subtitle_mode": "burned_bilingual_ass", "bilingual": True, "timing_source": "saved",
        }

    async def burn_styled_subtitles(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        text: str,
        font_size: int = 38,
        font_family: str = "黑体",
        margin_v: int = 110,
        mask_bottom_ratio: float = 0.0,
        zh_script: str = "original",
        secondary_text: str = "",
        secondary_lines: list[str] | None = None,
        en_font_size: int | None = None,
        align_with_asr: bool = False,
        asr_language: str | None = "zh",
        upscale_1080p: bool = False,
        target_fps: int = 30,
        preset_style: str = "legacy",
        zh_y_pos: int = -430,
        en_y_pos: int = -560,
        export_srt_files: bool = True,
        saved_srt: str = "",
        subtitle_color: str = "#FFFFFF",
        outline_color: str = "#000000",
        outline_width: float | None = None,
        background_color: str = "#000000",
        background_opacity: float = 0,
    ) -> dict[str, Any]:
        """Auto-time copywriting into single- or bilingual (ZH SC/TC + EN) ASS captions and burn via FFmpeg libass.

        When `upscale_1080p=True`, scales 480p/720p source to 1080x1920 30fps (H.264 yuv420p CRF23 maxrate 6M)
        BEFORE burning vector libass captions so text stays razor-sharp across WeChat Channels/IG/FB/TikTok.
        """
        src = Path(video_path)
        dst = Path(out_mp4)
        if not src.is_file():
            raise NonRetryableTransportError(f"Source video not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        meta = await self.probe(src)
        dur = float(meta.get("duration_sec") or 10.0)
        src_w = int(meta.get("width") or 720)
        src_h = int(meta.get("height") or 1280)
        has_audio = bool(meta.get("has_audio", True))

        if upscale_1080p:
            w, h, scale = self._scale_1080p(meta)
        else:
            w, h = src_w, src_h

        if preset_style == "jianying_9x16":
            scale_fs, scale_en_fs = self._jianying_font_sizes(font_size, en_font_size, w, h)
        else:
            scale_fs = max(22, round(font_size * (min(w, h) / 720.0)))
            scale_en_fs = (
                max(16, round(int(en_font_size) * (min(w, h) / 720.0)))
                if en_font_size
                else max(16, round(scale_fs * 0.62))
            )
        zh_font_name, custom_font = self._resolve_subtitle_font(font_family)

        scale_mv = max(36, round(margin_v * (h / 1280.0)))

        timed_segments, timing_source = await self._resolve_timed_segments_asr(
            src,
            text=text,
            dur=dur,
            zh_script=zh_script,
            align_with_asr=align_with_asr,
            asr_language=asr_language,
            has_audio=has_audio,
            allow_fallback=True,
            saved_srt=saved_srt,
        )

        entries = self._build_timed_bilingual_entries(
            text,
            dur,
            zh_script=zh_script,
            secondary_text=secondary_text,
            secondary_lines=secondary_lines,
            timed_segments=timed_segments,
        )
        ass_path = dst.with_suffix(".ass")
        ass_content = self._build_ass_from_copywriting(
            text,
            dur,
            entries=entries,
            play_res_x=w,
            play_res_y=h,
            font_size=scale_fs,
            margin_v=scale_mv,
            zh_script=zh_script,
            en_font_size=scale_en_fs,
            preset_style=preset_style,
            zh_font_name=zh_font_name,
            zh_y_pos=zh_y_pos,
            en_y_pos=en_y_pos,
            subtitle_color=subtitle_color,
            outline_color=outline_color,
            outline_width=outline_width,
            background_color=background_color,
            background_opacity=background_opacity,
        )
        zh_srt_written: str | None = None
        en_srt_written: str | None = None
        if export_srt_files:
            zh_srt_dst = dst.with_name(f"{dst.stem}_zh.srt")
            zh_srt_dst.write_text(self._render_srt_entries(entries, field="zh"), encoding="utf-8")
            zh_srt_written = str(zh_srt_dst)
            en_srt_body = self._render_srt_entries(entries, field="en")
            if en_srt_body.strip():
                en_srt_dst = dst.with_name(f"{dst.stem}_en.srt")
                en_srt_dst.write_text(en_srt_body, encoding="utf-8")
                en_srt_written = str(en_srt_dst)

        ass_path.write_text(ass_content, encoding="utf-8")

        filters: list[str] = []
        if upscale_1080p:
            fps = max(24, int(target_fps or 30))
            filters.append(scale)
            filters.append(f"fps={fps}")
        if mask_bottom_ratio > 0.0:
            ratio = min(0.35, max(0.05, float(mask_bottom_ratio)))
            filters.append(f"drawbox=x=0:y=ih*(1-{ratio:.3f}):w=iw:h=ih*{ratio:.3f}:color=black@0.70:t=fill")
        escaped_ass = str(ass_path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        ffmpeg = resolve_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-vf",
            ",".join(filters),
            "-c:v",
            "libx264",
            "-preset",
            "medium" if upscale_1080p else "fast",
            "-crf",
            "23" if upscale_1080p else "20",
            "-pix_fmt",
            "yuv420p",
        ]
        if upscale_1080p:
            cmd.extend(["-maxrate", "6M", "-bufsize", "12M", "-r", str(max(24, int(target_fps or 30)))])
        if has_audio:
            cmd.extend(["-c:a", "copy"])
        else:
            cmd.append("-an")
        cmd.extend(["-movflags", "+faststart", str(dst)])

        # CoreText handles the installed Chinese face. Expose Apple's hidden UI font to libass.
        with TemporaryDirectory(prefix="fvideo-subfonts-") as tmp:
            fonts = [custom_font] if custom_font else []
            if preset_style == "jianying_9x16" and _MAC_SYSTEM_FONT.is_file():
                fonts.append(_MAC_SYSTEM_FONT)
            for font in set(fonts):
                (Path(tmp) / font.name).symlink_to(font.resolve())
            ass_filter = f"ass='{escaped_ass}'"
            if fonts:
                escaped_fonts = tmp.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
                ass_filter += f":fontsdir='{escaped_fonts}'"
            cmd[cmd.index("-vf") + 1] = ",".join([*filters, ass_filter])
            code, _, stderr = await self._run_cmd(cmd, timeout_sec=300.0 if upscale_1080p else 240.0)
        if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise NonRetryableTransportError(f"ffmpeg burn_styled_subtitles failed: {stderr[-300:]}")
        out_meta = await self.probe(dst)
        is_bilingual = bool((secondary_text or "").strip() or (secondary_lines and any(secondary_lines)))
        return {
            "output_path": str(dst),
            "ass_path": str(ass_path),
            "zh_srt_path": zh_srt_written,
            "en_srt_path": en_srt_written,
            "probe": out_meta,
            "subtitle_mode": "burned_bilingual_ass" if is_bilingual else "burned_ass",
            "zh_script": zh_script,
            "bilingual": is_bilingual,
            "timing_source": timing_source,
            "upscaled_1080p": bool(upscale_1080p),
            "preset_style": preset_style,
        }


class MediaPoolProvider(BaseProvider):
    """Capability provider wrapper exposing MediaProcessPool under `media.process`."""

    def __init__(self, name: str = "local.ffmpeg_pool", max_workers: int | None = None) -> None:
        self.name = name
        self.pool = MediaProcessPool(max_workers=max_workers)

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        op = str(req.payload.get("operation") or "probe")
        file_path = req.payload.get("file_path") or (req.input_files[0] if req.input_files else None)
        if not file_path:
            raise NonRetryableTransportError("MediaPoolProvider requires 'file_path' or input_files[0]")

        if op == "probe":
            data = await self.pool.probe(file_path)
        elif op == "detect_silence":
            data = await self.pool.detect_silence(
                file_path,
                noise_db=float(req.payload.get("noise_db", -50.0)),
                min_duration_sec=float(req.payload.get("min_duration_sec", 0.5)),
            )
        elif op == "measure_loudness":
            data = await self.pool.measure_loudness(file_path)
        elif op == "gate_check":
            raw_range = req.payload.get("lufs_range", [-16.0, -12.0])
            data = await self.pool.gate_check(
                file_path,
                max_av_drift_sec=float(req.payload.get("max_av_drift_sec", 0.5)),
                max_silence_sec=float(req.payload.get("max_silence_sec", 3.0)),
                lufs_range=(float(raw_range[0]), float(raw_range[1])),
                max_true_peak_dbtp=float(req.payload.get("max_true_peak_dbtp", -1.0)),
                enforce=bool(req.payload.get("enforce", True)),
                repair_loudness=bool(req.payload.get("repair_loudness", False)),
            )
            if req.payload.get("detect_speech_language"):
                from transports.asr_engine import detect_local_speech

                # Studio treats loudness-only findings as warnings and still needs the language check.
                data["speech_asr"] = await detect_local_speech(file_path)
        elif op == "strip_audio":
            data = await self.pool.strip_audio(file_path, req.payload["output_path"])
        elif op == "demux_audio":
            data = await self.pool.demux_audio(
                file_path,
                req.payload["output_path"],
                sample_rate=int(req.payload.get("sample_rate", 48000)),
                channels=int(req.payload.get("channels", 2)),
            )
        elif op == "create_silent_proxy":
            data = await self.pool.create_silent_proxy(
                file_path,
                req.payload["output_path"],
                max_width=int(req.payload.get("max_width", 720)),
                crf=int(req.payload.get("crf", 28)),
                preset=str(req.payload.get("preset", "veryfast")),
            )
        elif op == "qa_audio_track":
            data = await self.pool.qa_audio_track(
                file_path,
                expected_duration_sec=(
                    float(req.payload["expected_duration_sec"])
                    if req.payload.get("expected_duration_sec") is not None
                    else None
                ),
                warn_duration_drift_sec=float(req.payload.get("warn_duration_drift_sec", 0.3)),
                max_duration_drift_sec=float(req.payload.get("max_duration_drift_sec", 1.0)),
                min_mean_volume_db=float(req.payload.get("min_mean_volume_db", -60.0)),
                max_peak_volume_db=float(req.payload.get("max_peak_volume_db", -0.5)),
            )
        elif op == "gate_sfx_windows":
            data = await self.pool.gate_sfx_windows(
                file_path,
                req.payload["output_path"],
                windows=list(req.payload.get("windows") or []),
                pad_before_sec=float(req.payload.get("pad_before_sec", 0.2)),
                pad_after_sec=float(req.payload.get("pad_after_sec", 0.3)),
            )
        elif op == "mix_commercial_tracks":
            data = await self.pool.mix_commercial_tracks(
                file_path,
                req.payload["output_path"],
                vocal_path=req.payload.get("vocal_path"),
                bgm_path=req.payload.get("bgm_path"),
                sfx_path=req.payload.get("sfx_path"),
                single_audio_path=req.payload.get("single_audio_path"),
                vocal_lufs=float(req.payload.get("vocal_lufs", -16.0)),
                bgm_lufs=float(req.payload.get("bgm_lufs", -16.0)),
                sfx_lufs=float(req.payload.get("sfx_lufs", -18.0)),
                bgm_volume_db=float(req.payload.get("bgm_volume_db", -14.0)),
                sfx_volume_db=float(req.payload.get("sfx_volume_db", -8.0)),
                bgm_pre_gain_db=float(req.payload.get("bgm_pre_gain_db", 0.0)),
                sfx_pre_gain_db=float(req.payload.get("sfx_pre_gain_db", 0.0)),
                single_pre_gain_db=float(req.payload.get("single_pre_gain_db", 0.0)),
                duck_threshold=float(req.payload.get("duck_threshold", 0.03)),
                duck_ratio=float(req.payload.get("duck_ratio", 4.0)),
                duck_attack_ms=float(req.payload.get("duck_attack_ms", 30.0)),
                duck_release_ms=float(req.payload.get("duck_release_ms", 350.0)),
                enable_ducking=bool(req.payload.get("enable_ducking", True)),
                vocal_highpass_hz=int(req.payload.get("vocal_highpass_hz", 80)),
            )
        elif op == "mux_audio_video":
            data = await self.pool.mux_audio_video(
                file_path,
                req.payload["audio_path"],
                req.payload["output_path"],
                normalize_loudness=bool(req.payload.get("normalize_loudness", True)),
                target_lufs=float(req.payload.get("target_lufs", -14.0)),
                true_peak=float(req.payload.get("true_peak", -1.5)),
            )
        elif op == "slice_video":
            data = await self.pool.slice_video(
                file_path,
                req.payload["output_dir"],
                segment_sec=float(req.payload.get("segment_sec", 60.0)),
            )
        elif op == "render_ken_burns":
            data = await self.pool.render_ken_burns(
                file_path,
                int(req.payload.get("duration_ms", 3000)),
                req.payload["output_path"],
                motion_type=str(req.payload.get("motion_type", "zoom_in")),
                width=int(req.payload.get("width", 1280)),
                height=int(req.payload.get("height", 720)),
                fps=int(req.payload.get("fps", 24)),
            )
        elif op == "mix_with_ducking":
            data = await self.pool.mix_with_ducking(
                file_path,
                req.payload["output_path"],
                bgm_path=req.payload.get("bgm_path"),
                sfx_path=req.payload.get("sfx_path"),
                target_lufs=float(req.payload.get("target_lufs", -14.0)),
                true_peak=float(req.payload.get("true_peak", -1.5)),
            )
        elif op == "concat_videos":
            video_list = req.payload.get("video_paths") or req.input_files
            data = await self.pool.concat_videos(video_list, req.payload["output_path"])
        elif op == "burn_subtitles":
            data = await self.pool.burn_subtitles(
                file_path,
                req.payload["output_path"],
                srt_path=req.payload.get("srt_path"),
                mask_bottom_ratio=float(req.payload.get("mask_bottom_ratio", 0.0)),
            )
        elif op == "prepare_reference_audio":
            data = await self.pool.prepare_reference_audio(
                file_path,
                req.payload["output_dir"],
                max_sec=float(req.payload.get("max_sec", 29.0)),
            )
        elif op == "export_clean_master":
            data = await self.pool.export_clean_master(file_path, req.payload["output_path"])
        elif op == "normalize_video_loudness":
            data = await self.pool.normalize_video_loudness(
                file_path,
                req.payload["output_path"],
                target_lufs=float(req.payload.get("target_lufs", -14.0)),
                true_peak=float(req.payload.get("true_peak", -1.5)),
                upscale_1080p=bool(req.payload.get("upscale_1080p", False)),
                target_fps=int(req.payload.get("target_fps", 30)),
            )
        elif op == "extract_audio":
            data = await self.pool.extract_audio(file_path, req.payload["output_path"])
        elif op == "replace_audio":
            data = await self.pool.replace_audio(file_path, req.payload.get("audio_path"), req.payload["output_path"])
        elif op == "reframe":
            data = await self.pool.reframe(
                file_path, req.payload["output_path"], frame_scale=req.payload.get("frame_scale", 1.0),
                frame_x=req.payload.get("frame_x", 0.0), frame_y=req.payload.get("frame_y", 0.0),
                start_sec=req.payload.get("start_sec", 0.0), end_sec=req.payload.get("end_sec"),
            )
        elif op == "replace_video_range":
            data = await self.pool.replace_video_range(
                file_path, req.payload.get("replacement_path"), req.payload["output_path"],
                start_sec=req.payload.get("start_sec"), end_sec=req.payload.get("end_sec"),
            )
        elif op == "add_material":
            data = await self.pool.add_material(
                file_path, req.payload.get("material_path"), req.payload["output_path"],
                material_kind=req.payload.get("material_kind"), material_mode=req.payload.get("material_mode"),
                start_sec=req.payload.get("start_sec", 0.0), material_duration=req.payload.get("material_duration"),
                material_in_sec=req.payload.get("material_in_sec", 0.0),
                material_gain_db=req.payload.get("material_gain_db", 0.0),
                material_sound=req.payload.get("material_sound", False),
                material_scale=req.payload.get("material_scale", 1.0),
                material_mute_original=req.payload.get("material_mute_original", False),
                material_x=req.payload.get("material_x", 0), material_y=req.payload.get("material_y", 0),
            )
        elif op == "mute_video":
            data = await self.pool.mute_video(
                file_path,
                req.payload["output_path"],
                keep_silent_track=bool(req.payload.get("keep_silent_track", True)),
            )
        elif op == "trim_and_crop":
            data = await self.pool.trim_and_crop(
                file_path,
                req.payload["output_path"],
                start_sec=float(req.payload.get("start_sec", 0.0)),
                end_sec=req.payload.get("end_sec"),
                crop_top_ratio=float(req.payload.get("crop_top_ratio", 0.0)),
                crop_bottom_ratio=float(req.payload.get("crop_bottom_ratio", 0.0)),
            )
        elif op == "cut_out_ranges":
            data = await self.pool.cut_out_ranges(
                file_path,
                req.payload["output_path"],
                cut_ranges=req.payload.get("cut_ranges"),
                cut_ranges_text=str(req.payload.get("cut_ranges_text") or ""),
            )
        elif op == "merge_videos":
            data = await self.pool.merge_videos(
                list(req.payload.get("video_paths") or []),
                req.payload["output_path"],
            )
        elif op == "patch_video_audio_segment":
            data = await self.pool.patch_video_audio_segment(
                file_path,
                req.payload["patch_audio_path"],
                req.payload["output_path"],
                start_sec=float(req.payload.get("start_sec", 0.0)),
                end_sec=req.payload.get("end_sec"),
                replace_mode=str(req.payload.get("replace_mode") or "patch_range"),
                patch_volume_db=float(req.payload.get("patch_volume_db", 0.0)),
                voice_in_sec=req.payload.get("voice_in_sec", 0.0),
                voice_out_sec=req.payload.get("voice_out_sec"),
                voice_offset_sec=req.payload.get("voice_offset_sec", 0.0),
                voice_speed=req.payload.get("voice_speed", 1.0),
                voice_gain_db=req.payload.get("voice_gain_db", 0.0),
                background_path=req.payload.get("background_path"),
                background_in_sec=req.payload.get("background_in_sec", 0.0),
            )
        elif op == "concat_audio_with_pause":
            data = await self.pool.concat_audio_with_pause(
                list(req.payload.get("audio_paths") or []),
                req.payload["output_path"],
                pause_ms=int(req.payload.get("pause_ms", 350)),
            )
        elif op == "remove_subtitles_ffmpeg":
            from transports.subtitle_removal import remove_subtitles

            data = await remove_subtitles(
                self.pool, Path(file_path), Path(req.payload["output_path"]),
                mode=req.payload["mode"], rect=tuple(req.payload["rect"]),
                blur_strength=int(req.payload.get("blur_strength", 12)),
            )
        elif op == "blur_subtitle_region":
            data = await self.pool.blur_subtitle_region(
                file_path,
                req.payload["output_path"],
                bottom_ratio=float(req.payload.get("bottom_ratio", 0.16)),
                blur_strength=int(req.payload.get("blur_strength", 12)),
            )
        elif op == "export_bilingual_srt":
            raw_sec_lines = req.payload.get("secondary_lines")
            data = await self.pool.export_bilingual_srt(
                file_path,
                text=str(req.payload.get("text") or ""),
                zh_script=str(req.payload.get("zh_script") or "original"),
                secondary_text=str(req.payload.get("secondary_text") or ""),
                secondary_lines=[str(x) for x in raw_sec_lines] if isinstance(raw_sec_lines, list) else None,
                align_with_asr=bool(req.payload.get("align_with_asr", True)),
                asr_language=str(req.payload.get("asr_language") or "zh"),
                asr_result=req.payload.get("asr_result"),
                saved_srt=str(req.payload.get("saved_srt") or ""),
                zh_srt_path=req.payload.get("zh_srt_path"),
                en_srt_path=req.payload.get("en_srt_path"),
            )
        elif op == "burn_styled_subtitles":
            raw_sec_lines = req.payload.get("secondary_lines")
            data = await self.pool.burn_styled_subtitles(
                file_path,
                req.payload["output_path"],
                text=str(req.payload.get("text") or ""),
                font_size=int(req.payload.get("font_size", 38)),
                font_family=str(req.payload.get("font_family", "黑体")),
                subtitle_color=req.payload.get("subtitle_color", "#FFFFFF"),
                outline_color=req.payload.get("outline_color", "#000000"),
                outline_width=req.payload.get("outline_width"),
                background_color=req.payload.get("background_color", "#000000"),
                background_opacity=req.payload.get("background_opacity", 0),
                margin_v=int(req.payload.get("margin_v", 110)),
                mask_bottom_ratio=float(req.payload.get("mask_bottom_ratio", 0.0)),
                zh_script=str(req.payload.get("zh_script") or "original"),
                secondary_text=str(req.payload.get("secondary_text") or ""),
                secondary_lines=[str(x) for x in raw_sec_lines] if isinstance(raw_sec_lines, list) else None,
                en_font_size=int(req.payload["en_font_size"]) if req.payload.get("en_font_size") else None,
                align_with_asr=bool(req.payload.get("align_with_asr", False)),
                asr_language=str(req.payload.get("asr_language") or "zh"),
                saved_srt=str(req.payload.get("saved_srt") or ""),
                upscale_1080p=bool(req.payload.get("upscale_1080p", False)),
                target_fps=int(req.payload.get("target_fps", 30)),
                preset_style=str(req.payload.get("preset_style") or "legacy"),
                zh_y_pos=int(req.payload.get("zh_y_pos", -430)),
                en_y_pos=int(req.payload.get("en_y_pos", -560)),
                export_srt_files=bool(req.payload.get("export_srt_files", True)),
            )
        elif op == "transcribe_media":
            from transports.asr_engine import transcribe_media

            data = await transcribe_media(
                file_path,
                language=str(req.payload.get("language") or "zh") or None,
                initial_prompt=str(req.payload.get("initial_prompt") or "") or None,
            )
        elif op == "split_image_grid":
            data = await self.pool.split_image_grid(
                file_path,
                req.payload["output_dir"],
                grid_count=int(req.payload.get("grid_count", 0)),
                layout=str(req.payload.get("layout", "auto")),
                trim_ratio=float(req.payload.get("trim_ratio", 0.02)),
                name_prefix=str(req.payload.get("name_prefix", "")),
                allow_single=bool(req.payload.get("allow_single", False)),
            )
        else:
            raise NonRetryableTransportError(f"Unsupported media operation: {op}")

        out_uri = data.get("output_path") if isinstance(data, dict) else None
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data=data,
            artifact_uri=str(out_uri or file_path),
        )
