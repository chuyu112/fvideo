"""Local FFmpeg operations for video delivery and existing media tracks."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

_VIDEO = ["-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
_LOUDNESS = "loudnorm=I=-14:LRA=11:TP=-2.5"  # Reserve headroom for AAC encoding.


def _run(args, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed ({result.returncode})\n{result.stderr[-1400:]}")
    return result


def _inputs(*paths):
    args = ["ffmpeg", "-nostdin", "-hide_banner"]
    for path in paths:
        args.extend(["-protocol_whitelist", "file", "-i", str(Path(path).resolve(strict=True))])
    return args


def _render(args, output, *, cwd=None):
    dst = Path(output).absolute()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dst.parent) as temp:
        stage = Path(temp) / dst.name
        _run([*args, "-loglevel", "error", str(stage)], cwd=cwd)
        if not stage.stat().st_size:
            raise RuntimeError("FFmpeg returned an empty file")
        stage.replace(dst)
    return dst


def probe_media(path):
    """Report the first playable video and audio tracks, with millisecond durations."""
    raw = json.loads(
        _run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(Path(path).resolve(strict=True)),
            ]
        ).stdout
    )
    tracks = [s for s in raw["streams"] if not s.get("disposition", {}).get("attached_pic")]
    video = next((s for s in tracks if s["codec_type"] == "video"), {})
    audio = next((s for s in tracks if s["codec_type"] == "audio"), {})
    duration = raw["format"].get("duration", 0)

    def ms(stream):
        return round(float(stream.get("duration", duration)) * 1000) if stream else None

    rate = video.get("avg_frame_rate")
    if rate in (None, "0/0"):
        rate = video.get("r_frame_rate", "0/1")
    width, height = video.get("width"), video.get("height")
    return {
        "duration_ms": round(float(duration) * 1000) or max(ms(video) or 0, ms(audio) or 0),
        "video_duration_ms": ms(video),
        "audio_duration_ms": ms(audio),
        "width": width,
        "height": height,
        "resolution": (width, height) if video else None,
        "fps": float(Fraction(rate)) if rate != "0/0" else 0,
        "has_video": bool(video),
        "has_audio": bool(audio),
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name"),
        "audio_channels": audio.get("channels"),
        "display_aspect_ratio": video.get("display_aspect_ratio"),
    }


def _normalize(inputs, graph):
    """Measure the actual audio graph, then apply that same graph in the second pass."""
    measure = _run(
        [
            *inputs,
            "-filter_complex",
            graph + _LOUDNESS + ":print_format=json[measured]",
            "-map",
            "[measured]",
            "-f",
            "null",
            "-",
        ]
    )
    data = json.loads(measure.stderr[measure.stderr.rindex("{") : measure.stderr.rindex("}") + 1])
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(math.isfinite(float(data[k])) for k in keys):
        raise ValueError("No measurable sound in source audio")
    norm = (
        f"{_LOUDNESS}:measured_I={data['input_i']}:measured_TP={data['input_tp']}"
        f":measured_LRA={data['input_lra']}:measured_thresh={data['input_thresh']}"
        f":offset={data['target_offset']}:linear=true,aformat=sample_rates=48000:channel_layouts=mono|stereo[out]"
    )
    return [*inputs, "-filter_complex", graph + norm]


def render_vertical_480p(source, output, duration_ms=5000):
    """Encode a vertical 9:16 clip without replacing missing audio or stretching time."""
    if Path(source).resolve() == Path(output).resolve():
        raise ValueError("Keep the original video in a separate file")
    info = probe_media(source)
    if not info["has_video"] or not info["has_audio"]:
        raise ValueError("Expected both video and audio tracks in source")
    times = [info["video_duration_ms"], info["audio_duration_ms"], duration_ms]
    if duration_ms <= 0 or max(times) - min(times) > 500:
        raise ValueError(f"Duration mismatch over 500 ms (video, audio, target): {times}")
    if abs(info["width"] / info["height"] - 9 / 16) > 0.025:
        raise ValueError("Expected a 9:16 portrait video")
    end = f"{duration_ms / 1000:.3f}"
    args = _normalize(_inputs(source), f"[0:a:0]atrim=duration={end},")
    # 480x854 with sample aspect 1281/1280 gives exactly 9:16.
    vf = "scale=480:854:flags=lanczos,setsar=sar=1281/1280:max=65535"
    return _render(
        [*args, "-map", "0:V:0", "-map", "[out]", "-vf", vf, "-t", end, *_VIDEO, "-c:a", "aac", "-b:a", "192k"], output
    )


def render_ken_burns(image_path, duration_ms, motion_type, out_mp4, *, fps=24):
    if fps not in (24, 30) or duration_ms <= 0:
        raise ValueError("Require positive duration and 24 or 30 fps")
    info = probe_media(image_path)
    w, h = (1080, 1920) if info["height"] > info["width"] else (1920, 1080)
    frames = max(1, round(duration_ms * fps / 1000))
    progress = f"(1-cos(PI*on/{max(1, frames - 1)}))/2"
    x, y = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    moves = {
        "zoom_in": (f"1+0.12*{progress}", x, y),
        "zoom_out": (f"1.12-0.12*{progress}", x, y),
        "pan_right": ("1.12", f"(iw-iw/zoom)*{progress}", y),
        "pan_left": ("1.12", f"(iw-iw/zoom)*(1-{progress})", y),
        "shake": ("1.03", x + "+4*sin(on*0.7)", y + "+3*sin(on*0.5)"),
    }
    if motion_type not in moves:
        raise ValueError(f"Unknown motion: {motion_type}")
    z, x, y = moves[motion_type]
    vf = (
        f"scale={2 * w}:{2 * h}:force_original_aspect_ratio=increase,crop={2 * w}:{2 * h},format=yuv444p,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={w}x{h}:fps={fps},setsar=1"
    )
    return _render([*_inputs(image_path), "-vf", vf, "-frames:v", str(frames), "-an", *_VIDEO], out_mp4)


def mix_with_ducking(voice_path, bgm_path, sfx_path, out_wav):
    """Mix supplied stems, ducking background by about 12 dB at -16 dB RMS speech."""
    graph = (
        "[0:a]asplit[voice][side];[side]apad[control];"
        "[1:a][control]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=300[ducked];"
        "[voice][ducked][2:a]amix=inputs=3:duration=longest:normalize=0,"
    )
    args = _normalize(_inputs(voice_path, bgm_path, sfx_path), graph)
    return _render([*args, "-map", "[out]", "-c:a", "pcm_s24le"], out_wav)


def burn_subtitles(video_path, srt_path, mask_bottom_ratio, out_mp4):
    """Optionally mask the old captions with a black bottom strip."""
    if not 0 <= mask_bottom_ratio < 1:
        raise ValueError("mask_bottom_ratio must be in [0, 1)")
    mask = ""
    if mask_bottom_ratio:
        mask = f"drawbox=x=0:y=ih*(1-{mask_bottom_ratio}):w=iw:h=ih*{mask_bottom_ratio}:color=black:t=fill,"
    with TemporaryDirectory() as temp:
        # A predictable filename avoids injecting user paths into the filter graph.
        shutil.copyfile(srt_path, Path(temp) / "captions.srt")
        return _render(
            [
                *_inputs(video_path),
                "-map",
                "0:V:0",
                "-map",
                "0:a:0?",
                "-vf",
                mask + "subtitles=captions.srt",
                *_VIDEO,
                "-c:a",
                "copy",
            ],
            out_mp4,
            cwd=temp,
        )
