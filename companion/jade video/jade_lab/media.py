"""Offline clip inspection. Parent process requires only Python 3.9 and ffmpeg."""
from __future__ import annotations

import bisect
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "media"
BINS = Path.home() / ".local/bin"
VERSION = 1
WHISPER = "MLX Whisper large-v3-turbo · 本机自动转写"
_ASR_VERSION = "1"


def _binary(name):
    path = shutil.which(name) or BINS/name
    if not Path(path).is_file():
        raise RuntimeError(f"本机缺少 {name}，请检查 PATH 或 ~/.local/bin。")
    return str(path)


def _save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False, suffix=".part") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(f.name, path)


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _model():
    if os.getenv("JADE_WHISPER_DIR"):
        folders = [Path(os.environ["JADE_WHISPER_DIR"]).expanduser()]
    else:
        hf_home = Path(os.getenv("HF_HOME", Path.home() / ".cache/huggingface"))
        folders = sorted((hf_home / "hub/models--mlx-community--whisper-large-v3-turbo/snapshots").glob("*"))
    for folder in folders:
        if (folder / "weights.safetensors").is_file() and (folder / "config.json").is_file():
            return str(folder)
    raise RuntimeError("本机没有可用的 MLX Whisper large-v3-turbo 权重。")


def _asr_cache(sha, lang):
    return DATA / ".speech" / f"{sha}-{lang}-v{_ASR_VERSION}.json"


def _decode(path, sha, lang):
    """Runs in the isolated MLX interpreter only. Never resolves a model online."""
    import mlx_whisper
    import numpy as np
    pcm = subprocess.run([_binary("ffmpeg"), "-v", "error", "-nostdin",
                          "-protocol_whitelist", "file", "-i", str(path),
                          "-map", "0:a:0", "-vn", "-sn", "-dn", "-t", "300",
                          "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=90).stdout
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if not samples.size:
        raise RuntimeError("音轨未能解码。")
    cfg = {}
    if lang == "yue":
        cfg.update(language="yue", initial_prompt="翡翠、手鐲、吊墜、蛋面、珠串、平安扣、錦蟬珠寶。")
    elif lang == "zh":
        cfg.update(language="zh", initial_prompt="翡翠，手镯、吊坠、蛋面、珠串、平安扣、锦蝉珠宝。")
    out = mlx_whisper.transcribe(samples, path_or_hf_repo=_model(),
                                 temperature=0.0, word_timestamps=True,
                                 condition_on_previous_text=False, **cfg)
    # Whisper occasionally stops at a pause before a closing call to action.
    # Retry the untranscribed tail without a prompt, retaining confident speech
    # only. This does not change any timestamps in the original decode.
    if out["segments"]:
        offset = float(out["segments"][-1]["end"])
        rest = samples[round(offset*16000):]
        if len(rest) > 3*16000 and np.max(np.abs(rest)) > .005:
            retry = mlx_whisper.transcribe(
                rest, path_or_hf_repo=_model(), language=out["language"],
                temperature=0.0, word_timestamps=True, condition_on_previous_text=False)
            for segment in retry["segments"]:
                if segment["no_speech_prob"] > .35 or segment["avg_logprob"] < -.8:
                    continue
                if segment["text"].strip() == out["segments"][-1]["text"].strip():
                    continue
                for part in [segment, *segment.get("words", [])]:
                    part["start"] += offset
                    part["end"] += offset
                out["segments"].append(segment)
    segments = []
    for s in out["segments"]:
        word_list = []
        for w in s.get("words", []):
            if w.get("word"):
                word_list.append([round(float(w["start"]), 3), round(float(w["end"]), 3), w["word"]])
        if s["text"].strip():
            segments.append(dict(start=round(float(s["start"]), 3), end=round(float(s["end"]), 3),
                                 text=s["text"].strip(), words=word_list))
    obj = {"language": out.get("language", lang), "segments": segments}
    _save(_asr_cache(sha, lang), obj)
    return obj


def _env():
    return dict(os.environ, HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
                PATH=str(BINS)+os.pathsep+os.environ.get("PATH", ""))


def _mlx_cmd():
    if os.getenv("JADE_MLX_PYTHON"):
        return [str(Path(os.environ["JADE_MLX_PYTHON"]).expanduser())]
    return [_binary("uv"), "run", "--offline", "--no-project", "--python", "3.12",
            "--with", "mlx-whisper==0.4.3", "python"]


def _speech(path, sha, lang, duration):
    cache = _asr_cache(sha, lang)
    existing = _read(cache)
    if existing is not None:
        return existing
    _model()
    if os.environ.get("JADE_INSIDE_MLX") == "1":
        return _decode(path, sha, lang)
    try:
        subprocess.run(_mlx_cmd()+[__file__, "--asr", str(path), sha, lang], env=dict(_env(), JADE_ASR_OUTPUT_DIR=str(DATA)),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       timeout=max(120, duration * 4))
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("本地语音识别失败，请核对音轨、MLX 环境及模型缓存。") from exc
    observed = _read(cache)
    if not observed:
        raise RuntimeError("语音识别结果读取失败。")
    return observed


def _run(args, timeout=240):
    try:
        return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              check=True, timeout=timeout, text=True).stdout
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("视频读取超时，请换用较短或分辨率较低的视频。") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError("本地解码器无法读取这个视频，请检查文件是否损坏。") from exc


def _num(value, default=0):
    try:
        value = float(Fraction(str(value)))
        return value if math.isfinite(value) else default
    except (TypeError, ValueError, ZeroDivisionError):
        return default


def _probe(path):
    raw = _run([_binary("ffprobe"), "-v", "error", "-protocol_whitelist", "file",
                "-show_streams", "-show_format", "-of", "json", str(path)], 45)
    info = json.loads(raw)
    streams = info.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video" and
                  not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError("文件没有可分析的视频轨。")
    duration = round(_num(video.get("duration")) or _num(info["format"].get("duration")), 3)
    if duration <= 0:
        raise ValueError("无法测量视频时长。")
    if duration > 300:
        raise ValueError("单次分析支持最多 300 秒。")
    fps = _num(video.get("avg_frame_rate")) or _num(video.get("r_frame_rate"))
    w, h = int(video["width"]), int(video["height"])
    angle = _num(video.get("tags", {}).get("rotate"))
    for item in video.get("side_data_list", []):
        angle = _num(item.get("rotation"), angle)
    if abs(angle) % 180 == 90:
        w, h = h, w
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    info = dict(duration=duration, width=w, height=h, fps=round(fps, 3),
                has_audio=audio is not None)
    if audio:
        offset = round(_num(audio.get("start_time")) - _num(video.get("start_time")), 3)
        if offset:
            info["audio_offset"] = offset
    return info, video["index"]


def _ffmpeg(path, index):
    return [_binary("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error",
            "-threads", "3", "-filter_threads", "1", "-protocol_whitelist", "file",
            "-i", str(path), "-map", f"0:{index}", "-an", "-sn", "-dn"]


def _measure(path, index, duration, fps):
    # Per-frame mean absolute luma difference after area resampling. The local
    # noise floor adapts to rapid camera motion and repeated title animations.
    filt = ("scale=112:144:flags=area,format=yuv420p,signalstats,"
            "metadata=print:key=lavfi.signalstats.YDIF:file=-")
    raw = _run(_ffmpeg(path, index) + ["-vf", filt, "-f", "null", "-"])
    rows = re.findall(r"frame:(\d+)\s+pts:\S+\s+pts_time:(\S+)\s+lavfi.signalstats.YDIF=(\S+)", raw)
    if not rows:
        raise ValueError("没有可读的视频帧。")
    base = float(rows[0][1])
    times = [round(max(0.0, float(r[1]) - base), 3) for r in rows]
    values = [float(r[2]) for r in rows]
    if not fps:
        fps = len(times) / duration
    radius = max(6, round(fps * 0.65))
    peaks = []
    for i, score in enumerate(values):
        if score < 18 or times[i] < 0.16 or duration - times[i] < 0.16:
            continue
        around = sorted(values[max(0, i-radius):max(0, i-1)] + values[i+2:i+radius+1])
        q = around[round((len(around)-1)*.85)] if around else 0
        threshold = min(38, max(18, q * 1.4 + 6))
        if score >= threshold:
            peaks.append((score, i))
    cuts = [0, len(times)]
    points = [0.0, duration]
    for score, i in sorted(peaks, reverse=True):
        t = times[i]
        j = bisect.bisect_left(points, t)
        if 0 < j < len(points) and min(t - points[j-1], points[j]-t) >= .159:
            cuts.insert(j, i)
            points.insert(j, t)
    shots = []
    for j, (a, b) in enumerate(zip(cuts, cuts[1:])):
        # Select a real frame near the middle, away from cuts and fast motion.
        center = (points[j] + points[j+1]) / 2
        lower, upper = a+int((b-a)*.32), min(b, a+int((b-a)*.68)+1)
        i = min(range(lower, upper), key=lambda k: abs(times[k]-center) / (points[j+1]-points[j])
                + min(values[k], 35) / 180)
        if times[i] >= points[j+1]:
            i = a
        shots.append(dict(start=points[j], end=points[j+1], frame=times[i], image=f"{j+1:02d}.jpg",
                          speech="", frame_index=int(rows[i][0]), change=round(values[a], 2)))
    return shots


def _thumbnails(path, index, folder, shots):
    expr = "+".join("eq(n,%d)" % s["frame_index"] for s in shots)
    filt = (f"select='{expr}',scale=w='min(512,iw)':h='min(640,ih)':"
            "force_original_aspect_ratio=decrease:flags=lanczos,setsar=1")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        _run(_ffmpeg(path, index) + ["-vf", filt, "-vsync", "0", "-q:v", "3", "-threads", "1",
                                     str(Path(tmp) / "%02d.jpg")])
        if not all((Path(tmp) / s["image"]).is_file() for s in shots):
            raise RuntimeError("个别镜头画面损坏，未生成完整缩略图。")
        for shot in shots:
            os.replace(Path(tmp) / shot["image"], folder / shot["image"])


def _folder(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-zA-Z_-]{1,128}", key):
        raise ValueError("素材编号无效。")
    return DATA / key


def _visual(path, key, sha, progress):
    folder = _folder(key)
    folder.mkdir(parents=True, exist_ok=True)
    cached = _read(folder / "visual.json")
    if (cached and cached.get("sha256") == sha and cached.get("media_version") == VERSION and
            all((folder / s["image"]).is_file() for s in cached["shots"])):
        progress(52, "已读取本地镜头缓存")
        return cached
    progress(5, "检查视频与音轨")
    info, index = _probe(path)
    progress(14, "逐帧测量画面变化")
    shots = _measure(path, index, info["duration"], info["fps"])
    progress(36, f"已定位 {len(shots)} 个候选镜头，正在取帧")
    _thumbnails(path, index, folder, shots)
    info.update(shots=shots, media_version=VERSION, sha256=sha, warnings=[], segments=[],
                transcript="", transcript_source="等待转写")
    _save(folder / "visual.json", info)
    progress(52, f"已提取 {len(shots)} 张原片画面")
    return info


def _silent(path):
    try:
        result = subprocess.run([_binary("ffmpeg"), "-hide_banner", "-nostdin",
                                 "-protocol_whitelist", "file", "-i", str(path),
                                 "-vn", "-map", "0:a:0", "-af", "volumedetect",
                                 "-f", "null", "-"], stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, timeout=45)
        m = re.search(r"max_volume:\s*(-?[\d.]+) dB", result.stderr)
        return bool(m and float(m[1]) < -68)
    except (OSError, subprocess.SubprocessError):
        return False


def _align(info, result):
    shots = info["shots"]
    duration = info["duration"]
    offset = info.get("audio_offset", 0)
    ends = [s["end"] for s in shots]
    info["language"] = result["language"]
    for source in result["segments"]:
        text = source["text"].strip()
        if not text:
            continue
        if source["end"] + offset < 0 or source["start"] + offset > duration:
            continue
        start = min(max(source["start"] + offset, 0), max(0, duration - .001))
        end = min(max(source["end"] + offset, start+.001), duration)
        start, end = round(start, 3), round(end, 3)
        info["segments"].append(dict(start=start, end=end, text=text))
        words = source.get("words") or [[source["start"], source["end"], text]]
        for a, b, token in words:
            index = min(bisect.bisect_right(ends, (a+b)/2 + offset), len(shots)-1)
            shots[index]["speech"] += token
    for shot in shots:
        shot["speech"] = shot["speech"].strip()
    sep = "" if result["language"] in ("zh", "yue", "ja") else " "
    info["transcript"] = sep.join(seg["text"] for seg in info["segments"])
    info["transcript_source"] = WHISPER
    if not info["transcript"]:
        info["warnings"].append("没有识别到清晰口播，请以原片和画面文字为准。")


def _language(path, key):
    mapped = _read(ROOT / "data/mapping.json") or {}
    if key in mapped and (ROOT.parent/mapped[key]).resolve() == path:
        return "yue" if "香港" in path.parent.name else "zh"
    return "auto"


def analyze(path: Path, key: str, progress=lambda percent, label: None) -> dict:
    """Measure a local clip, export thumbnails, and align speech to shots.

    All timestamps are seconds in video presentation order. The application
    assigns one safe key per upload. No network or external API is used here.
    """
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("请选择一个本地视频文件。")
    _folder(key)
    progress(0, "核对原片")
    sha = _digest(path)
    info = _visual(path, key, sha, progress)
    if not info["has_audio"]:
        info["transcript_source"] = "无音轨"
        info["warnings"].append("原片无音轨，分镜仅按画面变化拆分。")
    elif _silent(path):
        info["transcript_source"] = "静音音轨"
        info["warnings"].append("音轨近乎静音，未生成口播。")
    else:
        progress(60, "本地识别口播与逐词时间")
        lang = _language(path, key)
        try:
            result = _speech(path, sha, lang, info["duration"])
        except (RuntimeError, OSError) as exc:
            info["transcript_source"] = "语音识别未完成"
            info["warnings"].append(str(exc))
        else:
            progress(88, "逐词对齐分镜")
            _align(info, result)
    _save(_folder(key) / "media.json", info)
    progress(100, "分镜与口播已保存")
    return info


def _batch():
    mapping = _read(ROOT / "data/mapping.json")
    if not mapping:
        raise SystemExit("缺少 data/mapping.json")
    failed = []
    for key, relpath in mapping.items():
        try:
            info = analyze(ROOT.parent / relpath, key)
            print(key, len(info["shots"]), len(info["transcript"]), info["transcript_source"], flush=True)
            if info["transcript_source"] == "语音识别未完成":
                failed.append(key)
        except Exception as exc:
            failed.append(key)
            print(key, "失败", exc, file=sys.stderr)
    if failed:
        raise SystemExit("未完成 " + ", ".join(failed))


if __name__ == "__main__":
    if sys.argv[1:] == ["--batch"]:
        subprocess.run(_mlx_cmd() + [__file__, "--batch-worker"],
                       env=dict(_env(), JADE_INSIDE_MLX="1"), check=True)
    elif sys.argv[1:] == ["--batch-worker"]:
        _batch()
    elif len(sys.argv) == 5 and sys.argv[1] == "--asr":
        DATA = Path(os.environ.get("JADE_ASR_OUTPUT_DIR",DATA))
        _decode(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
    else:
        raise SystemExit("python3 -m jade_lab.media --batch")
