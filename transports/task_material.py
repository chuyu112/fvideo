"""FFmpeg filter plans for local task materials. Rendering and publication stay in MediaProcessPool."""

import math
from dataclasses import dataclass
from fractions import Fraction

from transports.base import NonRetryableTransportError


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

    def __post_init__(self):
        allowed = ("mix",) if self.kind == "audio" else ("cover", "insert")
        if self.kind not in ("image", "video", "audio") or self.mode not in allowed:
            raise NonRetryableTransportError("图片和视频支持覆盖或插入，音频支持叠加")
        values = self.start, self.duration, self.offset, self.gain, self.scale
        if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
            raise NonRetryableTransportError("素材参数须为有限数值")
        if self.start < 0 or not 0 < self.duration <= 3600 or self.offset < 0 or (self.kind == "image" and self.offset):
            raise NonRetryableTransportError("素材入点或时长无效")
        if not -60 <= self.gain <= 12 or not 0.1 <= self.scale <= 10:
            raise NonRetryableTransportError("素材音量范围为 -60 至 +12 dB，缩放范围为 10% 至 1000%")
        if not isinstance(self.sound, bool) or not isinstance(self.mute_original, bool):
            raise NonRetryableTransportError("素材声音开关无效")
        if self.mute_original and self.mode != "mix":
            raise NonRetryableTransportError("仅叠加音频支持关闭整条原声")

    def plan(self, source: dict, material: dict) -> tuple[list[str], dict, bool, float, float]:
        total = source["video_duration_sec"] or source["duration_sec"]
        insert = self.mode == "insert"
        if total <= 0 or self.start > total + 0.001 or (not insert and self.start + self.duration > total + 0.001):
            raise NonRetryableTransportError("素材放置范围超出原片，请调整播放头或素材时长")
        if self.kind != "image":
            available = material[f"{self.kind}_duration_sec"] or material["duration_sec"]
            if self.offset >= available:
                raise NonRetryableTransportError("素材入点已超出素材时长")
        try:
            rate = Fraction(source.get("video_frame_rate") or str(source["fps"]))
            if rate <= 0:
                raise ValueError
        except (ValueError, ZeroDivisionError) as exc:
            raise NonRetryableTransportError("无法确定原片帧率") from exc
        frames = source["video_frames"] or round(total * rate)
        at, span = min(frames, round(self.start * rate)), round(self.duration * rate)
        if not insert:
            span = min(span, frames - at)
        if span < 1 or frames < 1 or span + frames > 2**31 - 1:
            raise NonRetryableTransportError("请在有效范围内加入至少一帧素材")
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
            video += ["-r", str(rate)] if insert else ["-vsync", "0"]

        use_sound = self.mode == "mix" or (insert and self.kind == "video" and self.sound and material["has_audio"])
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
        cover = self.mode == "cover"
        offset = round(self.offset * rate)
        fit = _fit(source, material, self.scale)
        if not cover and self.scale < 1:
            w, h, _ = _canvas(source)
            fit += f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"
        # Repeat the last decoded frame of a short clip, with an exact frame count.
        first = "trim=end_frame=1," if self.kind == "image" else ""
        clip = (f"[1:V:0]{first}setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=-1,fps={rate},"
                f"trim=start_frame={offset}:end_frame={offset+span},{fit},")
        if cover:
            return [
                clip + f"setpts=N+{at}[layer]",
                f"[0:V:0][layer]overlay=x=(W-w)/2:y=(H-h)/2:format={fmt}:"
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
