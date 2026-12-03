from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
from pathlib import Path
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
)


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
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        shutil.which(name),
    ]
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    raise NonRetryableTransportError(f"Required media binary not found: {name}")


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
                    out_b.decode("utf-8", errors="replace"),
                    err_b.decode("utf-8", errors="replace"),
                )
            finally:
                self.active_workers -= 1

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
                str(p),
            ]
        )
        if code != 0:
            raise NonRetryableTransportError(f"ffprobe failed (exit {code}): {stderr.strip()[:300]}")

        raw = json.loads(stdout)
        streams = raw.get("streams") or []
        fmt = raw.get("format") or {}
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

        def _to_float(val: Any) -> float | None:
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        dur = _to_float(fmt.get("duration"))
        v_dur = _to_float(v_stream.get("duration")) if v_stream else None
        a_dur = _to_float(a_stream.get("duration")) if a_stream else None
        if dur is None:
            dur = v_dur if v_dur is not None else (a_dur or 0.0)

        fps: float | None = None
        if v_stream and v_stream.get("r_frame_rate"):
            parts = str(v_stream["r_frame_rate"]).split("/")
            if len(parts) == 2 and float(parts[1]) > 0:
                fps = round(float(parts[0]) / float(parts[1]), 2)

        return {
            "path": str(p),
            "size_bytes": p.stat().st_size,
            "duration_sec": round(dur, 3),
            "duration_ms": round(dur * 1000),
            "has_video": v_stream is not None,
            "has_audio": a_stream is not None,
            "width": int(v_stream["width"]) if v_stream and v_stream.get("width") else None,
            "height": int(v_stream["height"]) if v_stream and v_stream.get("height") else None,
            "fps": fps,
            "video_duration_sec": round(v_dur, 3) if v_dur is not None else None,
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
    ) -> dict[str, Any]:
        meta = await self.probe(media_path)
        blocking_issues: list[str] = []

        if meta["size_bytes"] <= 0:
            blocking_issues.append("file_size_zero")
        if not meta["has_video"]:
            blocking_issues.append("missing_video_stream")
        if not meta["has_audio"]:
            blocking_issues.append("missing_audio_stream")

        av_drift = 0.0
        if meta["video_duration_sec"] is not None and meta["audio_duration_sec"] is not None:
            av_drift = round(abs(meta["video_duration_sec"] - meta["audio_duration_sec"]), 3)
            if av_drift > max_av_drift_sec:
                blocking_issues.append(f"av_drift_exceeded:{av_drift}s>{max_av_drift_sec}s")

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
            "silence": silence_info,
            "loudness": loudness_info,
        }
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
        if dur <= 30.0:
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

    async def normalize_video_loudness(
        self,
        video_path: str | Path,
        out_mp4: str | Path,
        *,
        target_lufs: float = -14.0,
        true_peak: float = -1.5,
    ) -> dict[str, Any]:
        """Copy video stream and normalize audio track to EBU R128 target loudness."""
        src = Path(video_path)
        out = Path(out_mp4)
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            resolve_media_binary("ffmpeg"),
            "-y",
            "-hide_banner",
            "-i",
            str(src),
            "-c:v",
            "copy",
            "-af",
            f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(out),
        ]
        code, _, stderr = await self._run_cmd(cmd, timeout_sec=180.0)
        if code != 0 or not out.is_file() or out.stat().st_size == 0:
            raise NonRetryableTransportError(f"normalize_video_loudness failed: {stderr.strip()[:300]}")
        meta = await self.probe(out)
        return {"output_path": str(out), "duration_sec": meta.get("duration_sec", 0.0)}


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
            )
        elif op == "strip_audio":
            data = await self.pool.strip_audio(file_path, req.payload["output_path"])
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
        elif op == "normalize_video_loudness":
            data = await self.pool.normalize_video_loudness(
                file_path,
                req.payload["output_path"],
                target_lufs=float(req.payload.get("target_lufs", -14.0)),
                true_peak=float(req.payload.get("true_peak", -1.5)),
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
