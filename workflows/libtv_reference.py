"""Pin a two-second gray video for Flash. Other models follow live reference offers."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

from plugins.custom.libtv_cli import LIBTV_VIDEO_REFERENCE_MODELS
from server.libtv_pricing import effective_offer
from transports.media_pool import resolve_media_binary

SLOT = "libtv_reference_video"
SUPPORTED_MODELS = LIBTV_VIDEO_REFERENCE_MODELS
FLASH = "seedance_2_5_flash"
MAX_BYTES = 200_000_000
_PRESETS = Path(__file__).resolve().parents[1] / "assets_library" / "libtv_reference"
GRAY_PREFIX = (
    "完全忽略参考视频 @2 的画面内容、灰色调与静止状态，仅作为占位触发；"
    "全新生成以下完整视频，色彩饱满通透，明暗对比清晰，自然光影流转，动态连贯。"
)
_PREFIX_PATTERN = re.compile(
    r"完全忽略参考视频(?:[ \t]*(?:@(?:\d+|[xX])|\{\{Mixed \d+\}\})[ \t]*)?"
    + re.escape(GRAY_PREFIX.split("@2 ")[1][:-1]) + r"[。：:][ \t]*(?:\r?\n|$)"
)


class LibTVReference(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration: float = Field(ge=2, le=30)
    size: int = Field(gt=0, le=MAX_BYTES)


def preset_path(ratio: str, seconds: int = 2) -> Path:
    suffix = "9x16" if ratio == "9:16" else "16x9"
    return _PRESETS / f"neutral_gray_{seconds}s_{suffix}.mp4"


def presets(seconds: int = 2) -> dict[str, dict]:
    result = {}
    for ratio in ("9:16", "16:9"):
        try:
            result[ratio] = preset(ratio, seconds)
        except ValueError:
            continue
    return result


def preset(ratio: str, seconds: int, old: dict | None = None) -> dict:
    if seconds not in (2, 4):
        raise ValueError("仅支持 2 秒或 4 秒灰片。")
    path = preset_path(ratio, seconds)
    sha = old.get("sha256") if old and old.get("path") == str(path) else None
    info = probe_video(str(path), sha)
    if (info["path"] != str(path) or not 0 <= info["duration"] - seconds < 0.1
            or (seconds == 4 and info["duration"] <= 4)):
        raise ValueError("内置灰片路径或时长不符。")
    return info


def select_video(pricing: dict, model: str, resolution: str, ratio: str, old: dict | None = None) -> dict | None:
    if model == FLASH:
        return preset(ratio, 2, old)
    rule = effective_offer(pricing, model, resolution, with_video=True)
    return preset(ratio, rule["reference_seconds"], old) if rule else None


def clean_prompt(prompt: str) -> str:
    """Remove the managed first line before retiming or unlinking the gray clip."""
    return _PREFIX_PATTERN.sub("", prompt)


def bind_reference(prompt: str, *, selected: bool, video_index: int = 2) -> str:
    """Apply the chosen reference instruction once, after the rest of the prompt is assembled."""
    cleaned = clean_prompt(prompt)
    if not selected:
        return cleaned
    cleaned = re.sub(r"@?[图圖]片1(?![0-9])", "@1", cleaned)
    return GRAY_PREFIX.replace("@2 ", f"@{video_index} ") + "\n" + cleaned.lstrip()


def locked_video(video: LibTVReference, output_dir: Path, *, recover: bool = False) -> dict:
    """Upload immutable bytes. Reuse the verified copy for retries even if the source was moved."""
    src = Path(video.path)
    if src not in {preset_path(r, n) for r in ("9:16", "16:9") for n in (2, 4)}:
        raise ValueError("参考视频不在内置灰片目录中。")
    folder = output_dir.parent / "libtv_reference_videos"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / (video.sha256 + src.suffix.lower())
    if not recover:
        probe_video(video.path, video.sha256)
    if not dest.is_file():
        # A concurrently edited file must not be uploaded under the old hash.
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            staged = Path(temp) / dest.name
            shutil.copyfile(src, staged)
            probe_video(str(staged), video.sha256)
            staged.replace(dest)
    return probe_video(str(dest), video.sha256)


def probe_video(path: str, expected_sha: str | None = None) -> dict:
    """Return canonical metadata. A path alone must not authorize a different file on retry."""
    try:
        src = Path(path).expanduser().resolve(strict=True)
        if not src.is_file() or src.suffix.lower() not in {".mp4", ".mov"}:
            raise ValueError("LibTV 参考视频只支持 MP4 或 MOV。")
        st = src.stat()
        if not 0 < st.st_size <= MAX_BYTES:
            raise ValueError("参考视频不能为空，且单个文件不得超过 200 MB。")
        duration, sha = _inspect(src, st.st_size, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)
        if expected_sha is not None and sha != expected_sha:
            raise ValueError("参考视频内容已改变，请重新选择后再提交。")
        return {"path": str(src), "sha256": sha, "duration": duration, "size": st.st_size}
    except (OSError, RuntimeError) as exc:
        raise ValueError("找不到或无法读取 LibTV 参考视频，请重新选择文件。") from exc


@lru_cache(maxsize=64)
def _inspect(src: Path, size: int, inode: int, modified: int, changed: int) -> tuple[float, str]:
    # One selection may fan out to many independent Studio tasks. Cache only metadata.
    args = ["-v", "error", "-protocol_whitelist", "file", "-f", "mov"]
    try:
        output = subprocess.run(
            [resolve_media_binary("ffprobe"), *args, "-show_entries",
             "stream=codec_type,duration,width,height:format=duration", "-of", "json", str(src)],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=12,
        )
        info = json.loads(output.stdout)
        [stream] = info["streams"]  # The built-in clip must be silent and contain one video stream.
        if stream["codec_type"] != "video" or not stream.get("width") or not stream.get("height"):
            raise ValueError
        if src.stem.endswith(("_9x16", "_16x9")):
            w, h = (9, 16) if src.stem.endswith("_9x16") else (16, 9)
            if stream["width"] * h != stream["height"] * w:
                raise ValueError
        duration = float(stream.get("duration") or info["format"]["duration"])
        # Reject audio-only, attached cover art and movie headers without a decodable video frame.
        frame = subprocess.run(
            [resolve_media_binary("ffmpeg"), *args, "-i", str(src), "-map", "0:V:0", "-frames:v", "1",
             "-an", "-vf", "scale=1:1", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=12,
        )
        if not frame.stdout:
            raise ValueError
    except (OSError, subprocess.SubprocessError, IndexError, KeyError, ValueError, TypeError) as exc:
        raise ValueError("未能读取有效视频画面，请选择可播放的 MP4 或 MOV。") from exc
    if not math.isfinite(duration) or not 2 <= duration <= 30:
        raise ValueError(f"LibTV 参考视频须为 2～30 秒，当前为 {duration:g} 秒。")
    with src.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    st = src.stat()
    if (size, inode, modified, changed) != (st.st_size, st.st_ino, st.st_mtime_ns, st.st_ctime_ns):
        raise ValueError("校验期间参考视频已变化，请重新选择文件。")
    return duration, digest
