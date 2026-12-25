"""Check the video, audio, timing and loudness of one local delivery file."""

import argparse
import json
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path


def _run(*args: str) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise ValueError(f"{args[0]} failed: {result.stderr.strip()[-450:]}")
    return result


def _stream(streams: list[dict], kind: str) -> dict:
    for stream in streams:
        if stream["codec_type"] == kind and not stream.get("disposition", {}).get("attached_pic"):
            return stream
    raise ValueError(f"missing {kind} stream")


def _duration_ms(stream: dict) -> float:
    # The container duration can hide a short audio track. Check each track separately.
    duration = float(stream.get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"invalid or missing {stream['codec_type']} duration")
    return duration * 1000


def _audio_metrics(path: Path, video: dict, audio: dict) -> dict:
    # Decode both mapped streams so damaged packets or empty tracks fail the gate.
    log = _run(
        "ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-v", "info", "-xerror",
        "-abort_on", "empty_output_stream", "-i", str(path),
        "-map", f"0:{video['index']}", "-map", f"0:{audio['index']}",
        "-af", "silencedetect=noise=-60dB:d=0.1,ebur128=peak=true:framelog=verbose",
        "-f", "null", "-",
    ).stderr
    summary = log.rsplit("Summary:", 1)[-1]
    integrated = re.search(r"^\s*I:\s*([-+\d.]+)\s+LUFS", summary, re.M)
    peak = re.search(r"^\s*Peak:\s*(-inf|[-+\d.]+)\s+dB(?:FS|TP)", summary, re.M)
    if not integrated or not peak:
        raise ValueError("missing EBU R128 measurements")
    silent = re.findall(r"silence_duration:\s*([\d.eE+-]+)", log)
    if log.count("silence_start:") != len(silent):
        raise ValueError("incomplete silence detection")
    return {
        "lufs": float(integrated[1]),
        "true_peak_dbtp": None if peak[1] == "-inf" else float(peak[1]),
        "max_silence_s": max(map(float, silent), default=0.0),
    }


def check(path: Path, duration_ms: int | None = None, width: int | None = None, height: int | None = None) -> dict:
    errors: list[str] = []
    report = {"ok": False, "errors": errors}
    try:
        path = path.resolve()
        if not path.is_file() or path.stat().st_size <= 0:
            raise ValueError("missing or empty file")
        streams = json.loads(_run(
            "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)
        ).stdout)["streams"]
        video, audio = _stream(streams, "video"), _stream(streams, "audio")
        v_ms, a_ms = _duration_ms(video), _duration_ms(audio)
        fps = float(Fraction(video["avg_frame_rate"]))
        if fps <= 0 or min(video["width"], video["height"]) <= 0:
            raise ValueError("invalid video geometry or frame rate")
        report.update(
            width=video["width"], height=video["height"], fps=fps,
            video_ms=round(v_ms, 3), audio_ms=round(a_ms, 3), av_delta_ms=round(abs(v_ms - a_ms), 3),
        )
        if abs(v_ms - a_ms) > 500 + 1e-6:
            errors.append("audio/video duration difference exceeds 500 ms")
        if duration_ms is not None and abs(v_ms - duration_ms) > 1000 / fps + 0.001:
            errors.append(f"video duration differs from {duration_ms} ms by more than one frame")
        for key, expected in (("width", width), ("height", height)):
            if expected is not None and report[key] != expected:
                errors.append(f"expected {key} {expected}")
        report.update(_audio_metrics(path, video, audio))
        if report["max_silence_s"] > 3.0:
            errors.append("silence exceeds 3 seconds")
        if not -16 <= report["lufs"] <= -12:
            errors.append("integrated loudness outside [-16, -12] LUFS")
        if report["true_peak_dbtp"] is None:
            errors.append("silent track has no finite true peak")
        elif report["true_peak_dbtp"] > -1:
            errors.append("true peak exceeds -1 dBTP")
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        errors.append(str(exc))
    report["ok"] = not errors
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--duration-ms", type=int)
    parser.add_argument("--width", type=int)
    parser.add_argument("--height", type=int)
    args = parser.parse_args()
    report = check(args.video, args.duration_ms, args.width, args.height)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
