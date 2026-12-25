"""Measure actual frame intervals and their mixed audio levels locally."""
from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

import media

_MAX_FRAMES = 72000
_FILE = ["-protocol_whitelist", "file"]


def _run(command, output, errors=subprocess.DEVNULL, timeout=120):
    try:
        subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                       check=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("逐帧测量超时，请缩短视频后重试。") from None
    except subprocess.CalledProcessError:
        raise ValueError("无法解码媒体，请检查文件是否完整。") from None
    output.seek(0)


def _probe(path, *args):
    with tempfile.TemporaryFile() as out:
        _run([media._binary("ffprobe"), "-v", "error", *_FILE, *args, "-of", "json", str(path)], out, timeout=30)
        return json.loads(out.read(1024 * 1024))


def _ffmpeg(path, index, *options, level="error"):
    return [media._binary("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-v", level,
            "-threads", "3", "-filter_threads", "1", "-copyts", *_FILE, *options,
            "-i", str(path), "-map", f"0:{index}", "-sn", "-dn"]


def _frames(path, video):
    # pts_time is printed with too few significant digits. Use integer microseconds.
    filt = ("trim=duration=300.001,settb=AVTB,scale=144:256:flags=area:out_range=full,"
            "format=yuv444p,signalstats,metadata=print:key=lavfi.signalstats.YDIF:file=-")
    command = [*_ffmpeg(path, video["index"]), "-an", "-vf", filt, "-vsync", "0",
               "-frames:v", str(_MAX_FRAMES + 1), "-f", "null", "-"]
    times, diff = [], []
    with tempfile.TemporaryFile() as out:
        _run(command, out)
        for line in out:
            match = re.match(rb"frame:(\d+)\s+pts:(-?\d+)", line)
            if not match or int(match[1]) != len(times):
                raise ValueError("视频帧缺少时间戳。")
            pts = int(match[2])
            if not times:
                base = pts
            t = (pts - base) / 1_000_000
            if times and t <= times[-1]:
                raise ValueError("视频帧时间戳不连续或重复。")
            if len(times) >= _MAX_FRAMES or t >= 300:
                raise ValueError("逐帧测量最多支持 300 秒、72000 帧。")
            score = float(out.readline().split(b"=")[-1])
            diff.append(round(score, 2) if times else 0.0)
            times.append(t)
    if not times:
        raise ValueError("没有可读的视频帧。")
    return times, diff, base / 1_000_000


def _priming(path, audio, container):
    # Older FFmpeg can discard the HE-AAC edit twice. Use the actual first
    # packet's skip count, never a constant inferred from the codec or FPS.
    if "mov" in container.split(",") and audio["codec_name"] == "aac":
        packets = _probe(path, "-select_streams", "a:0", "-read_intervals", "%+#1", "-show_packets")
        for packet in packets.get("packets", []):
            for item in packet.get("side_data_list", []):
                if item.get("skip_samples", 0) > 0:
                    return int(item["skip_samples"])
    return 0


def _db(amplitude):
    if math.isfinite(amplitude) and amplitude > 1e-6:
        return round(20 * math.log10(amplitude), 1)
    return None


def _levels(pcm, rate, channels, result, duration):
    """Integrate all channel samples in each half-open frame interval."""
    start = 0
    for index, end in enumerate([*result["times"][1:], duration]):
        stop = round(end * rate)
        remaining = (stop - start) * channels
        count, energy, peak = 0, 0.0, 0.0
        while remaining > 0:
            values = memoryview(pcm.read(min(remaining, 65536) * 4)).cast("f")
            if not values:
                break
            energy += sum(v * v for v in values)
            peak = max(peak, max(map(abs, values)))
            count += len(values)
            remaining -= len(values)
        if count:
            result["rms"][index] = _db(math.sqrt(energy / count))
            result["peak"][index] = _db(peak)
        start = stop


def _audio(path, audio, container, base, duration, result):
    rate, channels = int(audio["sample_rate"]), int(audio["channels"])
    if not 1 <= rate <= 192000 or not 1 <= channels <= 8:
        raise ValueError("不支持的音频规格。")
    skip = _priming(path, audio, container)
    options = []
    if skip:
        options = ["-ignore_editlist", "1"]
        offset = media._num(audio.get("start_time")) - base
        clock = f"atrim=start_sample={skip},asetpts=PTS-STARTPTS+({offset:.6f})/TB"
    else:
        clock = f"asetpts=PTS-({base:.6f})/TB"
    # Meter in parallel so ebur128's internal 48 kHz resampling never moves
    # the per-frame sample boundaries. Keep both stereo channels for RMS/peak.
    filt = (f"{clock},aresample={rate}:async=1:first_pts=0,atrim=end={duration:.6f},"
            "asplit=2[out][meter];[meter]ebur128=peak=true:framelog=verbose,anullsink")
    command = [*_ffmpeg(path, audio["index"], *options, level="info"), "-vn", "-af", filt,
               "-t", f"{duration:.6f}", "-ac", str(min(channels, 2)), "-ar", str(rate), "-f", "f32le", "-"]
    with tempfile.TemporaryFile() as pcm, tempfile.TemporaryFile() as log:
        _run(command, pcm, log)
        log.seek(max(0, log.tell() - 8192))
        summary = log.read().decode("utf-8", "replace").rsplit("Summary:", 1)[-1]

        def metric(name):
            match = re.search(r"\b" + name + r":\s+(-?\d+(?:\.\d+)?)\s", summary)
            return float(match[1]) if match else None

        lufs = metric("I")
        audible = lufs is not None and lufs > -70
        _levels(pcm, rate, min(2, channels), result, duration)
        return dict(codec=audio["codec_name"], rate=rate, channels=channels,
                    lufs=lufs if audible else None, lra=metric("LRA") if audible else None,
                    true_peak=metric("Peak"))


def measure(path: Path) -> dict:
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("需要本地视频文件。")
    info = _probe(path, "-show_entries",
                  "stream=index,codec_type,start_time,duration,sample_rate,channels,codec_name:"
                  "disposition=attached_pic:format=format_name,duration")
    streams = info.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError("文件没有可分析的视频轨。")
    fmt = info.get("format", {})
    duration = media._num(video.get("duration")) or media._num(fmt.get("duration"))
    if not 0 < duration <= 300:
        raise ValueError("需要时长可读且不超过 300 秒的视频。")
    times, diff, base = _frames(path, video)
    if times[-1] >= duration:
        raise ValueError("视频时长与实际帧时间戳不符。")
    result = dict(times=times, diff=diff, rms=[None] * len(times), peak=[None] * len(times),
                  audio=None, duration=round(duration, 3), warning="")
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if audio:
        try:
            result["audio"] = _audio(path, audio, fmt.get("format_name", ""), base, duration, result)
        except (ValueError, RuntimeError, KeyError, OSError):
            result["warning"] = "音轨测量失败，已保留逐帧画面数据。"
    else:
        result["warning"] = "原片没有音轨。"
    return result
