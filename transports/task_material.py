"""FFmpeg filter plans for local task materials. Rendering and publication stay in MediaProcessPool."""

import math
from dataclasses import dataclass
from fractions import Fraction

from transports.base import NonRetryableTransportError
from transports.media_pool import ffmpeg_fps_mode_args

_EFFECTS = {
    "mono": "hue=s=0",
    "warm": "lutyuv=u=val-10:v=val+7",
    "cool": "lutyuv=u=val+10:v=val-7",
    "blur": "gblur=sigma=5:steps=2",
    "vignette": "vignette=angle=PI/4:dither=0",
}


def _frames(source: dict, start: float, duration: float, insert: bool) -> tuple[Fraction, int, int, int]:
    """Resolve all material ranges against the same frame grid, with an exclusive end."""
    total = source["video_duration_sec"] or source["duration_sec"]
    if total <= 0 or start > total + 0.001 or (not insert and start + duration > total + 0.001):
        raise NonRetryableTransportError("素材放置范围超出原片，请调整播放头或素材时长")
    try:
        rate = Fraction(source.get("video_frame_rate") or str(source["fps"]))
        if rate <= 0:
            raise ValueError
    except (ValueError, ZeroDivisionError) as exc:
        raise NonRetryableTransportError("无法确定原片帧率") from exc
    frames = source["video_frames"] or round(total * rate)
    at, span = min(frames, round(start * rate)), round(duration * rate)
    if not insert:
        span = min(span, frames - at)
    if span < 1 or frames < 1 or span + frames > 2**31 - 1:
        raise NonRetryableTransportError("请在有效范围内加入至少一帧素材")
    return rate, frames, at, span


def effect_options(source: dict, effects: list[tuple[str, float, float]]) -> list[str]:
    filters = []
    for name, start, duration in effects:
        if name not in _EFFECTS:
            raise NonRetryableTransportError("不支持该特效")
        _, _, at, span = _frames(source, start, duration, False)
        filters.append(f"{_EFFECTS[name]}:enable='between(n,{at},{at+span-1})'")
    fmt = "yuv420p" if not (source["width"] % 2 or source["height"] % 2) else "yuv444p"
    return [
        "-map", "0:V:0", "-map", "0:a?", "-vf", ",".join(filters), *ffmpeg_fps_mode_args("passthrough"),
        "-c:v", "libx264", "-crf", "17", "-preset", "fast", "-pix_fmt", fmt,
        "-c:a", "copy", "-movflags", "+faststart",
    ]


def _canvas(meta: dict) -> tuple[int, int, Fraction]:
    w, h = meta["width"], meta["height"]
    try:
        sar = Fraction((meta.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or Fraction(1)
    except (ValueError, ZeroDivisionError):
        sar = Fraction(1)
    if int(meta["rotation"]) % 180 == 90:
        return h, w, 1 / sar
    return w, h, sar


def _fit(source: dict, material: dict, scale: float) -> str:
    """Crop before scaling a full-frame shot. Smaller overlays show the complete material."""
    w, h, sar = _canvas(source)
    mw, mh, msar = _canvas(material)
    step = 1 if (w % 2 or h % 2) else 2
    crop = ""
    if scale >= 1:
        ratio = w * sar / (h * msar)
        # Zoom into the centered source rectangle, keeping the scaler output at canvas size.
        cw = max(1, round(min(mw, mh * ratio) / scale))
        ch = max(1, round(min(mh, mw / ratio) / scale))
        crop = f"crop={cw}:{ch}:exact=1,"
    else:
        ratio = mw * msar / (mh * sar)
        w, h = (max(1, round(bound * scale / step)) * step for bound in (min(w, h * ratio), min(h, w / ratio)))
    return f"{crop}scale={w}:{h}:flags=lanczos,setsar={sar}:max=65535"


@dataclass(frozen=True)
class Material:
    kind: str
    mode: str
    start: float
    duration: float
    offset: float
    gain: float
    sound: bool
    scale: float
    mute_original: bool
    x: float = 0
    y: float = 0

    def __post_init__(self):
        allowed = ("mix", "insert") if self.kind == "audio" else ("cover", "insert", "insert_picture")
        if self.kind not in ("image", "video", "audio") or self.mode not in allowed:
            raise NonRetryableTransportError("图片和视频支持覆盖或插入，音频支持混音或插入")
        values = self.start, self.duration, self.offset, self.gain, self.scale, self.x, self.y
        if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
            raise NonRetryableTransportError("素材参数须为有限数值")
        if abs(self.x) > 0.5 or abs(self.y) > 0.5:
            raise NonRetryableTransportError("图片位置超出画面")
        if (self.x or self.y) and (self.kind != "image" or self.mode != "cover"):
            raise NonRetryableTransportError("仅叠加图片可以调整位置")
        if self.start < 0 or not 0 < self.duration <= 3600 or self.offset < 0 or (self.kind == "image" and self.offset):
            raise NonRetryableTransportError("素材入点或时长无效")
        if not -60 <= self.gain <= 12 or not 0.1 <= self.scale <= 10:
            raise NonRetryableTransportError("素材音量范围为 -60 至 +12 dB，缩放范围为 10% 至 1000%")
        if not isinstance(self.sound, bool) or not isinstance(self.mute_original, bool):
            raise NonRetryableTransportError("素材声音开关无效")
        if self.mute_original and self.kind != "audio":
            raise NonRetryableTransportError("仅音频素材支持关闭主视频声音")

    def plan(self, source: dict, material: dict) -> tuple[list[str], dict, bool, float, float]:
        total = source["video_duration_sec"] or source["duration_sec"]
        insert = self.mode in {"insert", "insert_picture"}
        rate, frames, at, span = _frames(source, self.start, self.duration, insert)
        if self.kind != "image":
            available = material[f"{self.kind}_duration_sec"] or material["duration_sec"]
            if self.offset >= available:
                raise NonRetryableTransportError("素材入点已超出素材时长")
        start, length = float(at / rate), float(span / rate)
        expected = dict(source)
        if insert:
            expected.update(video_duration_sec=total + length, video_frames=frames + span)

        filters = []
        if self.mode == "mix":
            video = ["-map", "0:V:0", "-c:v", "copy"]
        else:
            fmt = "yuv420" if not (source["width"] % 2 or source["height"] % 2) else "yuv444"
            filters.extend(self._picture(source, material, rate, frames, at, span, fmt))
            video = ["-map", "[v]", "-c:v", "libx264", "-crf", "17", "-preset", "fast", "-pix_fmt", fmt + "p"]
            video += ["-r", str(rate)] if insert else ffmpeg_fps_mode_args("passthrough")

        use_sound = self.kind == "audio" or (
            self.mode == "insert" and self.kind == "video" and self.sound and material["has_audio"]
        )
        has_audio = source["has_audio"] or use_sound
        if self.mode == "cover":
            audio = ["-map", "0:a?", "-c:a", "copy"]
        elif has_audio:
            filters.extend(self._audio(source, material, use_sound, round(frames / rate * 48000),
                                       round(start * 48000), round(length * 48000)))
            audio = ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
        else:
            audio = ["-an"]
        args = ["-filter_complex", ";".join(filters), *video, *audio, "-movflags", "+faststart"]
        return args, expected, has_audio, start, length

    def _picture(self, source, material, rate, frames, at, span, fmt):
        if self.kind == "audio":
            # Only the soundtrack ripples. Play every original picture in place,
            # then hold the last frame until the shifted soundtrack ends.
            return [f"[0:V:0]tpad=stop_mode=clone:stop={span},settb={1/rate},setpts=N[v]"]
        cover = self.mode == "cover"
        offset = round(self.offset * rate)
        fit = _fit(source, material, self.scale)
        if not cover and self.scale < 1:
            w, h, _ = _canvas(source)
            fit += f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"
        if self.kind == "image":
            # A still has no reliable source frame rate. Repeat it on the
            # destination time base for exactly the requested number of frames.
            clip = f"[1:V:0]trim=end_frame=1,loop=loop={span-1}:size=1:start=0,settb={1/rate},{fit},"
        else:
            # Infinite padding can keep FFmpeg 7 draining the second input after
            # concat finishes. The source offset was validated, so only pad the span.
            clip = (f"[1:V:0]setpts=PTS-STARTPTS,fps={rate},tpad=stop_mode=clone:stop={span+1},"
                    f"trim=start_frame={offset}:end_frame={offset+span},{fit},")
        if cover:
            x = f"(W-w)/2{self.x:+.8f}*W" if self.x else "(W-w)/2"
            y = f"(H-h)/2{self.y:+.8f}*H" if self.y else "(H-h)/2"
            return [
                clip + f"setpts=N+{at}[layer]",
                f"[0:V:0][layer]overlay=x={x}:y={y}:format={fmt}:"
                f"enable='between(n,{at},{at+span-1})'[v]",
            ]
        parts = [clip + "setpts=N[layer]"]
        labels = "[layer]"
        sar = _canvas(source)[2]
        if at:
            parts.append(f"[0:V:0]trim=end_frame={at},setsar={sar}:max=65535,setpts=PTS-STARTPTS[before]")
            labels = "[before]" + labels
        if at < frames:
            parts.append(f"[0:V:0]trim=start_frame={at},setsar={sar}:max=65535,setpts=PTS-STARTPTS[after]")
            labels += "[after]"
        parts.append(f"{labels}concat=n={len(parts)}:v=1:a=0,settb={1/rate},setpts=N[v]")
        return parts

    def _audio(self, source, material, use_sound, samples, at, span):
        channels = source["audio_channels"] or material["audio_channels"]
        layout = "mono" if channels == 1 else "stereo"
        silence = f"anullsrc=r=48000:cl={layout}"
        fmt = f"aresample=48000:first_pts=0,aformat=channel_layouts={layout}"
        original = f"[0:a:0]{fmt}" if source["has_audio"] and not self.mute_original else silence
        bed = f"{original},apad=whole_len={samples},atrim=end_sample={samples},asetpts=PTS-STARTPTS"
        if self.mode == "insert_picture":
            # Preserve the continuous original soundtrack. Fill only the extra tail.
            return [bed + f",apad=pad_len={span}[a]"]
        if use_sound:
            offset = round(self.offset * 48000)
            layer = (f"[1:a:0]{fmt},atrim=start_sample={offset}:end_sample={offset+span},"
                     f"asetpts=PTS-STARTPTS,volume={self.gain:.4f}dB,apad=whole_len={span}")
        else:
            layer = silence
        layer += f",atrim=end_sample={span},asetpts=PTS-STARTPTS"
        if self.mode == "mix":
            return [bed + "[base]", layer + f",adelay={at}S:all=1[layer]",
                    "[base][layer]amix=inputs=2:duration=first:normalize=0[a]"]

        parts = [layer + "[layer]"]
        if 0 < at < samples:
            parts += [bed + ",asplit[head][tail]", f"[head]atrim=end_sample={at}[before]",
                      f"[tail]atrim=start_sample={at},asetpts=PTS-STARTPTS[after]"]
            labels, count = "[before][layer][after]", 3
        else:
            parts.append(bed + "[base]")
            labels, count = ("[base][layer]" if at else "[layer][base]"), 2
        parts.append(f"{labels}concat=n={count}:v=0:a=1[a]")
        return parts
