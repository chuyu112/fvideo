"""Local deterministic video partial color-fix engine (CIE Lab qualifier + temporal smoothing).

Zero GPU/AI cost: uses NumPy + SciPy + FFmpeg to recolor a sampled color region
(e.g., a jade bangle generated in celadon green instead of lavender violet) across
one or more time segments of a video while preserving luminance, specular highlights,
skin tones, and cross-dissolve transitions.
"""

from __future__ import annotations

import base64
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage

# --- Built-in Jade Color Presets (CIE Lab target_a, target_b, delta_L, display hex) ---

JADE_COLOR_PRESETS: list[dict[str, Any]] = [
    {
        "id": "lavender_light",
        "name": "冰粉春紫",
        "subtitle": "清透浅紫罗兰",
        "hex": "#C8A6DA",
        "target_a": 20.0,
        "target_b": -22.0,
        "delta_L": -2.0,
    },
    {
        "id": "lavender_classic",
        "name": "典雅紫罗兰",
        "subtitle": "正统翡翠春紫",
        "hex": "#B27FD6",
        "target_a": 28.0,
        "target_b": -32.0,
        "delta_L": -6.0,
    },
    {
        "id": "lavender_royal",
        "name": "浓韵皇家紫",
        "subtitle": "浓郁紫罗兰",
        "hex": "#9958CE",
        "target_a": 36.0,
        "target_b": -42.0,
        "delta_L": -11.0,
    },
    {
        "id": "imperial_green",
        "name": "帝王绿",
        "subtitle": "浓郁正翠绿",
        "hex": "#1B9E5A",
        "target_a": -42.0,
        "target_b": 22.0,
        "delta_L": -10.0,
    },
    {
        "id": "apple_green",
        "name": "冰阳绿",
        "subtitle": "明亮鲜嫩翠绿",
        "hex": "#58C878",
        "target_a": -34.0,
        "target_b": 26.0,
        "delta_L": -2.0,
    },
    {
        "id": "celadon_water",
        "name": "冰晴水",
        "subtitle": "清淡青绿水头",
        "hex": "#9CC0B2",
        "target_a": -10.0,
        "target_b": 3.0,
        "delta_L": 2.0,
    },
    {
        "id": "sky_blue",
        "name": "天空蓝",
        "subtitle": "清透冰蓝水",
        "hex": "#82B8DC",
        "target_a": -9.0,
        "target_b": -22.0,
        "delta_L": 0.0,
    },
    {
        "id": "red_jade",
        "name": "红翡朱砂",
        "subtitle": "温润暖红翡",
        "hex": "#C85A4A",
        "target_a": 38.0,
        "target_b": 24.0,
        "delta_L": -6.0,
    },
    {
        "id": "yellow_jade",
        "name": "黄翡流金",
        "subtitle": "明润蜜糖黄翡",
        "hex": "#D8A842",
        "target_a": 8.0,
        "target_b": 46.0,
        "delta_L": 0.0,
    },
]

PRESET_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in JADE_COLOR_PRESETS}


# --- CIE Lab Conversion (exact sRGB D65, vectorized NumPy) ---

_M_RGB2XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_M_XYZ2RGB = np.linalg.inv(_M_RGB2XYZ)
_D65 = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)


def _srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * (c ** (1.0 / 2.4)) - 0.055)


def rgb_to_lab(rgb_u8: np.ndarray) -> np.ndarray:
    rgb = _srgb_to_linear(rgb_u8.astype(np.float64) / 255.0)
    xyz = rgb @ _M_RGB2XYZ.T
    xyz_n = xyz / _D65
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    f = np.where(xyz_n > eps, np.cbrt(np.maximum(xyz_n, 0.0)), (kappa * xyz_n + 16.0) / 116.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    xr = np.where(fx**3 > eps, fx**3, (116.0 * fx - 16.0) / kappa)
    yr = np.where(L > kappa * eps, ((L + 16.0) / 116.0) ** 3, L / kappa)
    zr = np.where(fz**3 > eps, fz**3, (116.0 * fz - 16.0) / kappa)
    xyz = np.stack([xr, yr, zr], axis=-1) * _D65
    rgb_lin = xyz @ _M_XYZ2RGB.T
    srgb = _linear_to_srgb(rgb_lin)
    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Invalid hex color: {hex_color}")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def rgb_tuple_to_lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    arr = np.array([[list(rgb)]], dtype=np.uint8)
    lab = rgb_to_lab(arr)[0, 0]
    return float(lab[0]), float(lab[1]), float(lab[2])


def _smoothstep(e0: float, e1: float, x: np.ndarray | float) -> np.ndarray | float:
    t = np.clip((x - e0) / (e1 - e0 + 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


# --- Video Probing & Frame I/O via FFmpeg ---


def probe_video_info(video_path: str | Path) -> dict[str, Any]:
    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError(f"视频文件不存在：{path}")
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,nb_frames,duration:format=duration",
            "-of",
            "json",
            str(path),
        ],
        text=True,
    )
    info = json.loads(out)
    streams = info.get("streams") or []
    if not streams:
        raise RuntimeError("未在文件中检测到有效视频轨")
    st = streams[0]
    w = int(st["width"])
    h = int(st["height"])
    rate_str = str(st.get("r_frame_rate") or "24/1")
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        fps = float(num) / max(float(den), 1.0)
    else:
        fps = float(rate_str)
    dur_raw = st.get("duration") or (info.get("format") or {}).get("duration") or 0
    duration = float(dur_raw)
    nb_frames_raw = st.get("nb_frames")
    frame_count = int(nb_frames_raw) if nb_frames_raw and str(nb_frames_raw).isdigit() else max(1, int(round(duration * fps)))
    return {
        "path": str(path),
        "filename": path.name,
        "width": w,
        "height": h,
        "fps": round(fps, 4),
        "fps_raw": rate_str,
        "duration": round(duration, 4),
        "frame_count": frame_count,
    }


def extract_frame_rgb(video_path: str | Path, time_sec: float, width: int | None = None, height: int | None = None) -> np.ndarray:
    if width is None or height is None:
        meta = probe_video_info(video_path)
        width, height = meta["width"], meta["height"]
        time_sec = max(0.0, min(time_sec, max(0.0, meta["duration"] - 0.02)))
    else:
        time_sec = max(0.0, time_sec)
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{time_sec:.4f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
    )
    expected = width * height * 3
    if len(raw) < expected:
        # Fallback: decode from start if fast seek lands past last keyframe
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(video_path),
                "-ss",
                f"{max(0.0, time_sec - 0.05):.4f}",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
        )
    if len(raw) < expected:
        raise RuntimeError(f"无法读取 {time_sec:.2f}s 处的视频帧")
    return np.frombuffer(raw[:expected], dtype=np.uint8).reshape(height, width, 3).copy()


def encode_rgb_to_png_bytes(rgb: np.ndarray) -> bytes:
    h, w, _ = rgb.shape
    proc = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-i",
            "-",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out, err = proc.communicate(rgb.astype(np.uint8).tobytes())
    if proc.returncode != 0:
        raise RuntimeError(f"PNG 编码失败：{err.decode('utf-8', 'ignore')}")
    return out


def encode_rgb_to_data_url(rgb: np.ndarray) -> str:
    b64 = base64.b64encode(encode_rgb_to_png_bytes(rgb)).decode("ascii")
    return f"data:image/png;base64,{b64}"


# --- Segment Specification & Core Qualifier Algorithm ---


@dataclass
class ColorFixSegment:
    start_sec: float = 0.0
    end_sec: float = 0.0
    sample_time_sec: float = 0.0
    sample_points: list[tuple[float, float]] = field(default_factory=list)
    roi: tuple[float, float, float, float] | None = None  # normalized (x0, y0, x1, y1)
    target_preset: str = "lavender_classic"
    target_hex: str | None = None
    tolerance: float = 1.0       # 0.4 .. 2.0
    saturation: float = 1.0      # 0.3 .. 1.8
    lightness_shift: float = 0.0 # -18 .. +18
    protect_skin: bool = True
    protect_highlights: bool = True
    compensate_dissolve: bool = True
    # Cached sampled source Lab statistics (populated from sample frame)
    source_samples_lab: list[tuple[float, float, float]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ColorFixSegment:
        pts_raw = data.get("sample_points") or []
        pts: list[tuple[float, float]] = []
        for p in pts_raw:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                pts.append((float(p[0]), float(p[1])))
            elif isinstance(p, dict) and "x" in p and "y" in p:
                pts.append((float(p["x"]), float(p["y"])))
        roi_raw = data.get("roi")
        roi: tuple[float, float, float, float] | None = None
        if isinstance(roi_raw, (list, tuple)) and len(roi_raw) == 4:
            x0, y0, x1, y1 = [float(v) for v in roi_raw]
            x0, x1 = max(0.0, min(x0, x1)), min(1.0, max(x0, x1))
            y0, y1 = max(0.0, min(y0, y1)), min(1.0, max(y0, y1))
            if (x1 - x0) >= 0.01 and (y1 - y0) >= 0.01:
                roi = (x0, y0, x1, y1)
        elif isinstance(roi_raw, dict) and all(k in roi_raw for k in ("x0", "y0", "x1", "y1")):
            x0, x1 = max(0.0, min(float(roi_raw["x0"]), float(roi_raw["x1"]))), min(1.0, max(float(roi_raw["x0"]), float(roi_raw["x1"])))
            y0, y1 = max(0.0, min(float(roi_raw["y0"]), float(roi_raw["y1"]))), min(1.0, max(float(roi_raw["y0"]), float(roi_raw["y1"])))
            if (x1 - x0) >= 0.01 and (y1 - y0) >= 0.01:
                roi = (x0, y0, x1, y1)
        return cls(
            start_sec=float(data.get("start_sec", 0.0)),
            end_sec=float(data.get("end_sec", 0.0)),
            sample_time_sec=float(data.get("sample_time_sec", data.get("start_sec", 0.0))),
            sample_points=pts,
            roi=roi,
            target_preset=str(data.get("target_preset") or "lavender_classic"),
            target_hex=(str(data["target_hex"]).strip() if data.get("target_hex") else None),
            tolerance=float(np.clip(float(data.get("tolerance", 1.0)), 0.35, 2.2)),
            saturation=float(np.clip(float(data.get("saturation", 1.0)), 0.25, 1.8)),
            lightness_shift=float(np.clip(float(data.get("lightness_shift", 0.0)), -20.0, 20.0)),
            protect_skin=bool(data.get("protect_skin", True)),
            protect_highlights=bool(data.get("protect_highlights", True)),
            compensate_dissolve=bool(data.get("compensate_dissolve", True)),
        )


def resolve_target_lab_params(seg: ColorFixSegment) -> tuple[float, float, float]:
    """Return (target_a, target_b, delta_L) scaled by user saturation & lightness_shift."""
    if seg.target_preset == "custom" and seg.target_hex:
        L_t, a_t, b_t = rgb_tuple_to_lab(hex_to_rgb(seg.target_hex))
        # Derive gentle lightness bias relative to typical midtone jade (L ~ 65)
        delta_L = float(np.clip((L_t - 65.0) * 0.32, -14.0, 8.0)) + seg.lightness_shift
        return a_t * seg.saturation, b_t * seg.saturation, delta_L
    preset = PRESET_BY_ID.get(seg.target_preset) or PRESET_BY_ID["lavender_classic"]
    return (
        float(preset["target_a"]) * seg.saturation,
        float(preset["target_b"]) * seg.saturation,
        float(preset["delta_L"]) + seg.lightness_shift,
    )


def sample_source_lab_from_frame(frame_rgb: np.ndarray, sample_points: list[tuple[float, float]]) -> dict[str, Any]:
    """Sample local 5x5 Lab clusters at normalized click points."""
    h, w, _ = frame_rgb.shape
    if not sample_points:
        return {"samples": [], "mean_lab": [65.0, -7.0, 3.0], "mean_rgb": [150, 168, 155]}

    lab_samples: list[tuple[float, float, float]] = []
    rgb_samples: list[np.ndarray] = []
    radius = max(3, int(round(min(w, h) * 0.007)))
    for nx, ny in sample_points:
        cx = int(np.clip(round(nx * (w - 1)), 0, w - 1))
        cy = int(np.clip(round(ny * (h - 1)), 0, h - 1))
        patch = frame_rgb[max(0, cy - radius) : min(h, cy + radius + 1), max(0, cx - radius) : min(w, cx + radius + 1)]
        patch_lab = rgb_to_lab(patch).reshape(-1, 3)
        patch_rgb_flat = patch.reshape(-1, 3)
        # Prefer the true body color over washed-out specular highlight pixels in the local patch
        chromas = np.hypot(patch_lab[:, 1], patch_lab[:, 2])
        if len(chromas) >= 6:
            c_thresh = float(np.percentile(chromas, 55))
            body_idx = chromas >= c_thresh
            if np.any(body_idx):
                patch_lab = patch_lab[body_idx]
                patch_rgb_flat = patch_rgb_flat[body_idx]
        med_lab = np.median(patch_lab, axis=0)
        lab_samples.append((float(med_lab[0]), float(med_lab[1]), float(med_lab[2])))
        rgb_samples.append(np.median(patch_rgb_flat, axis=0))

    mean_lab = np.mean(np.array(lab_samples, dtype=np.float64), axis=0)
    mean_rgb = np.clip(np.round(np.mean(np.array(rgb_samples, dtype=np.float64), axis=0)), 0, 255).astype(int)
    return {
        "samples": lab_samples,
        "mean_lab": [round(float(v), 2) for v in mean_lab],
        "mean_rgb": [int(v) for v in mean_rgb],
    }


def _roi_pixel_bounds(roi: tuple[float, float, float, float] | None, w: int, h: int) -> tuple[int, int, int, int]:
    if roi is None:
        return 0, h, 0, w
    x0 = int(np.clip(np.floor(roi[0] * w), 0, w - 1))
    y0 = int(np.clip(np.floor(roi[1] * h), 0, h - 1))
    x1 = int(np.clip(np.ceil(roi[2] * w), x0 + 1, w))
    y1 = int(np.clip(np.ceil(roi[3] * h), y0 + 1, h))
    return y0, y1, x0, x1


def build_color_mask_for_roi(
    roi_rgb: np.ndarray,
    source_samples_lab: list[tuple[float, float, float]],
    *,
    tolerance: float = 1.0,
    protect_skin: bool = True,
    scale_ref: int = 480,
) -> tuple[np.ndarray, np.ndarray]:
    """Build a soft, anti-aliased mask for pixels matching source_samples_lab in CIE Lab."""
    lab = rgb_to_lab(roi_rgb)
    h, w, _ = roi_rgb.shape
    if not source_samples_lab:
        return np.zeros((h, w), dtype=np.float64), lab

    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    ab = np.stack([a, b], axis=-1)

    # Compute minimum chromatic distance to any sampled source point
    min_chroma_dist = np.full((h, w), 1e9, dtype=np.float64)
    min_hue_angle_deg = np.full((h, w), 180.0, dtype=np.float64)
    sample_L_min = 100.0
    sample_L_max = 0.0
    source_is_skin = False

    px_chroma = np.hypot(a, b)
    px_angle = np.arctan2(b, a)

    for sL, sa, sb in source_samples_lab:
        sample_L_min = min(sample_L_min, sL)
        sample_L_max = max(sample_L_max, sL)
        if sa > 5.0 and sb > 7.0 and sL > 42.0:
            source_is_skin = True
        d_ab = np.hypot(a - sa, b - sb)
        min_chroma_dist = np.minimum(min_chroma_dist, d_ab)
        s_chroma = float(np.hypot(sa, sb))
        if s_chroma > 3.0:
            s_angle = float(np.arctan2(sb, sa))
            diff_rad = np.abs(np.arctan2(np.sin(px_angle - s_angle), np.cos(px_angle - s_angle)))
            min_hue_angle_deg = np.minimum(min_hue_angle_deg, np.degrees(diff_rad))
        else:
            min_hue_angle_deg = np.minimum(min_hue_angle_deg, 0.0)

    # Adaptive thresholds based on sample chroma & user tolerance
    mean_sa = float(np.mean([s[1] for s in source_samples_lab]))
    mean_sb = float(np.mean([s[2] for s in source_samples_lab]))
    mean_sc = float(np.hypot(mean_sa, mean_sb))

    # For low-chroma jade (like pale celadon C* ~ 6..12), chromaticity distance must be tight so
    # it doesn't grab gray walls/eyes; hue angle ensures strictly green vs purple/warm skin!
    base_ab_thresh = max(8.5, min(26.0, mean_sc * 1.15 + 5.0)) * tolerance
    hue_thresh_deg = (34.0 if mean_sc < 14.0 else 38.0) * (0.75 + 0.25 * tolerance)
    min_chroma_floor = max(3.2 if mean_sc >= 4.0 else 1.8, mean_sc * 0.38 / max(tolerance, 0.7))

    # Lightness gate: allow darker shadows & brighter midtones around sampled jade, reject crushed black
    L_lo = max(14.0, sample_L_min - 42.0 * tolerance)
    L_hi = min(98.5, sample_L_max + 36.0 * tolerance)

    core = (
        (min_chroma_dist <= base_ab_thresh)
        & (min_hue_angle_deg <= hue_thresh_deg)
        & (px_chroma >= min_chroma_floor)
        & (L >= L_lo)
        & (L <= L_hi)
    )

    # Optional skin protection (skipped automatically if the user intentionally sampled a skin-like hue)
    if protect_skin and not source_is_skin:
        skin_like = (a > 4.0) & (b > 7.0) & (L > 40.0)
        core = core & (~skin_like)

    if not np.any(core):
        return np.zeros((h, w), dtype=np.float64), lab

    # Scale morphology kernels proportionally to video resolution (1x at 480p, 2x at 1080p)
    res_scale = max(1.0, min(w, h) / float(max(scale_ref, 1)))
    min_comp_px = max(8, int(round(10 * (res_scale**2))))

    labeled, ncomp = ndimage.label(core)
    if ncomp == 0:
        return np.zeros((h, w), dtype=np.float64), lab

    sizes = ndimage.sum(core, labeled, range(1, ncomp + 1))
    keep_mask = np.zeros((h, w), dtype=bool)
    max_size = float(np.max(sizes))
    # Keep components that are meaningful (either >= 6% of largest component or >= min_comp_px)
    size_cutoff = max(min_comp_px, int(round(max_size * 0.04)))
    for idx, sz in enumerate(sizes, start=1):
        if sz >= size_cutoff:
            keep_mask |= labeled == idx

    if not np.any(keep_mask):
        return np.zeros((h, w), dtype=np.float64), lab

    close_iters = max(1, int(round(1.5 * res_scale)))
    main_core = ndimage.binary_closing(keep_mask, iterations=close_iters)
    main_core = ndimage.binary_fill_holes(main_core)

    dilate_iters = max(3, int(round(4.0 * res_scale)))
    band = ndimage.binary_dilation(main_core, iterations=dilate_iters)

    # Soft color probability in the edge band (prevents halo & skin/background spill)
    ab_prob = 1.0 - _smoothstep(base_ab_thresh * 0.85, base_ab_thresh * 1.85, min_chroma_dist)
    hue_prob = 1.0 - _smoothstep(hue_thresh_deg * 0.85, hue_thresh_deg * 1.65, min_hue_angle_deg)
    not_black = _smoothstep(max(6.0, L_lo - 8.0), max(16.0, L_lo + 4.0), L)
    color_prob = (0.45 * ab_prob + 0.55 * (ab_prob * hue_prob)) * not_black

    if protect_skin and not source_is_skin:
        not_skin = 1.0 - _smoothstep(3.0, 9.0, a) * _smoothstep(6.0, 12.0, b) * _smoothstep(36.0, 50.0, L)
        color_prob = color_prob * not_skin

    dist = ndimage.distance_transform_edt(~main_core)
    spatial_w = 1.0 - _smoothstep(0.3 * res_scale, dilate_iters * 0.9, dist)

    # Inside core (including filled white specular highlights), trust main_core strongly
    raw_mask = np.where(main_core, np.maximum(0.9, color_prob), color_prob * spatial_w)
    raw_mask = np.where(band, raw_mask, 0.0)

    sigma = max(0.7, 0.9 * res_scale)
    soft_mask = ndimage.gaussian_filter(raw_mask, sigma=sigma)
    band_soft = ndimage.gaussian_filter(band.astype(np.float64), sigma=sigma * 1.15)
    soft_mask = np.clip(soft_mask * band_soft, 0.0, 1.0)
    return soft_mask, lab


def apply_jade_recolor_lab(
    lab: np.ndarray,
    mask: np.ndarray,
    source_mean_lab: tuple[float, float, float],
    target_a: float,
    target_b: float,
    delta_L: float,
    *,
    protect_highlights: bool = True,
) -> np.ndarray:
    """Apply translucent jade color remapping in CIE Lab while preserving volume & specular gloss."""
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    _, sa0, sb0 = source_mean_lab

    if protect_highlights:
        spec_keep = 1.0 - _smoothstep(76.0, 93.5, L)
    else:
        spec_keep = np.ones_like(L)

    mid_weight = _smoothstep(10.0, 34.0, L) * (0.28 + 0.72 * spec_keep)

    # Preserve subtle natural stone veining / mottling relative to source median chroma
    a_var = (a - sa0) * 0.30
    b_var = (b - sb0) * 0.30

    new_L = np.clip(L + delta_L * mid_weight, 0.0, 100.0)
    new_a = target_a * mid_weight + a_var * 0.45
    new_b = target_b * mid_weight + b_var * 0.45

    if protect_highlights:
        # Keep specular edges softly tinted in target hue direction instead of original color
        hint_a = np.sign(target_a) * min(2.0, abs(target_a) * 0.06)
        hint_b = np.sign(target_b) * min(2.0, abs(target_b) * 0.06)
        hi = spec_keep < 0.25
        new_a = np.where(hi, hint_a, new_a)
        new_b = np.where(hi, hint_b, new_b)

    m = mask[..., None]
    out_lab = lab * (1.0 - m) + np.stack([new_L, new_a, new_b], axis=-1) * m
    return lab_to_rgb(out_lab)


def make_mask_overlay_rgb(frame_rgb: np.ndarray, full_mask: np.ndarray, roi: tuple[float, float, float, float] | None = None) -> np.ndarray:
    """Blend a vivid cyan-magenta selection overlay on top of the original frame for user inspection."""
    out = frame_rgb.astype(np.float64).copy()
    m = np.clip(full_mask, 0.0, 1.0)[..., None]
    tint = np.array([235.0, 65.0, 255.0], dtype=np.float64)
    out = out * (1.0 - 0.58 * m) + tint * (0.58 * m)
    # Draw crisp 1px edge contour where mask crosses 0.45
    binary = full_mask >= 0.45
    edge = ndimage.binary_dilation(binary, iterations=1) ^ binary
    out[edge] = np.array([80.0, 255.0, 230.0], dtype=np.float64)
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def preview_single_frame(
    video_path: str | Path,
    time_sec: float,
    segment: ColorFixSegment,
) -> dict[str, Any]:
    """Compute single-frame before/after/mask preview in ~50ms."""
    meta = probe_video_info(video_path)
    w, h = meta["width"], meta["height"]
    frame_rgb = extract_frame_rgb(video_path, time_sec, width=w, height=h)

    # Sample source Lab from the user's designated sample_time_sec (or current time if equal)
    if abs(segment.sample_time_sec - time_sec) < 0.02 or not segment.sample_points:
        sample_frame = frame_rgb
    else:
        sample_frame = extract_frame_rgb(video_path, segment.sample_time_sec, width=w, height=h)

    sampled = sample_source_lab_from_frame(sample_frame, segment.sample_points)
    source_samples_lab = sampled["samples"]
    mean_lab = tuple(sampled["mean_lab"])

    y0, y1, x0, x1 = _roi_pixel_bounds(segment.roi, w, h)
    roi_rgb = frame_rgb[y0:y1, x0:x1]
    mask_roi, lab_roi = build_color_mask_for_roi(
        roi_rgb,
        source_samples_lab,
        tolerance=segment.tolerance,
        protect_skin=segment.protect_skin,
        scale_ref=min(w, h),
    )

    target_a, target_b, delta_L = resolve_target_lab_params(segment)
    after_rgb = frame_rgb.copy()
    if np.any(mask_roi > 0.01):
        after_rgb[y0:y1, x0:x1] = apply_jade_recolor_lab(
            lab_roi,
            mask_roi,
            mean_lab,
            target_a,
            target_b,
            delta_L,
            protect_highlights=segment.protect_highlights,
        )

    full_mask = np.zeros((h, w), dtype=np.float64)
    full_mask[y0:y1, x0:x1] = mask_roi
    mask_overlay = make_mask_overlay_rgb(frame_rgb, full_mask, segment.roi)

    mask_px = int((mask_roi > 0.35).sum())
    return {
        "ok": True,
        "width": w,
        "height": h,
        "time_sec": round(time_sec, 4),
        "sampled_rgb": sampled["mean_rgb"],
        "sampled_lab": sampled["mean_lab"],
        "mask_pixels": mask_px,
        "coverage_pct": round(mask_px / max(1, w * h) * 100.0, 3),
        "before_png_b64": base64.b64encode(encode_rgb_to_png_bytes(frame_rgb)).decode("ascii"),
        "after_png_b64": base64.b64encode(encode_rgb_to_png_bytes(after_rgb)).decode("ascii"),
        "mask_png_b64": base64.b64encode(encode_rgb_to_png_bytes(mask_overlay)).decode("ascii"),
    }


def render_video_color_fix(
    input_path: str | Path,
    output_path: str | Path,
    segments: list[ColorFixSegment],
    *,
    crf: int = 16,
) -> dict[str, Any]:
    """Render full repaired MP4 applying all color-fix segments with temporal smoothing & dissolve compensation."""
    src = Path(input_path)
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    meta = probe_video_info(src)
    w, h, fps = meta["width"], meta["height"], meta["fps"]

    # Decode entire video to RGB24 array once (fast & deterministic; ~750MB for 26s@480p)
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(src),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
    )
    frame_bytes = w * h * 3
    n_frames = len(raw) // frame_bytes
    if n_frames == 0:
        raise RuntimeError("视频解码失败：未读取到有效画面帧")
    frames = np.frombuffer(raw[: n_frames * frame_bytes], dtype=np.uint8).reshape(n_frames, h, w, 3).copy()

    total_modified_frames = 0
    segment_reports: list[dict[str, Any]] = []

    for seg_idx, seg in enumerate(segments):
        if not seg.sample_points:
            continue
        f_start = max(0, int(np.floor(seg.start_sec * fps)))
        f_end = min(n_frames - 1, int(np.ceil(seg.end_sec * fps)))
        if f_end < f_start:
            f_start, f_end = f_end, f_start
        sample_idx = int(np.clip(round(seg.sample_time_sec * fps), 0, n_frames - 1))

        sampled = sample_source_lab_from_frame(frames[sample_idx], seg.sample_points)
        source_samples_lab = sampled["samples"]
        mean_lab = tuple(sampled["mean_lab"])
        target_a, target_b, delta_L = resolve_target_lab_params(seg)
        y0, y1, x0, x1 = _roi_pixel_bounds(seg.roi, w, h)

        # Pass 1: compute raw per-frame masks & detect hard scene cuts
        masks: dict[int, np.ndarray] = {}
        labs: dict[int, np.ndarray] = {}
        mask_counts: dict[int, int] = {}
        scene_cuts: set[int] = set()

        for i in range(f_start, f_end + 1):
            if i > f_start:
                diff = float(np.abs(frames[i].astype(np.float32) - frames[i - 1].astype(np.float32)).mean())
                if diff > 18.0:
                    scene_cuts.add(i)
            m, lab = build_color_mask_for_roi(
                frames[i, y0:y1, x0:x1],
                source_samples_lab,
                tolerance=seg.tolerance,
                protect_skin=seg.protect_skin,
                scale_ref=min(w, h),
            )
            masks[i] = m
            labs[i] = lab
            mask_counts[i] = int((m > 0.35).sum())

        # Pass 2: temporal smoothing within continuous shots (never blur across scene cuts!)
        smooth_masks: dict[int, np.ndarray] = {}
        for i in range(f_start, f_end + 1):
            m_curr = masks[i]
            m_prev = masks[i - 1] if (i - 1 in masks and i not in scene_cuts and mask_counts.get(i - 1, 0) > 0) else m_curr
            m_next = masks[i + 1] if (i + 1 in masks and (i + 1) not in scene_cuts and mask_counts.get(i + 1, 0) > 0) else m_curr
            if mask_counts[i] > 0:
                smooth_masks[i] = 0.2 * m_prev + 0.6 * m_curr + 0.2 * m_next
            else:
                smooth_masks[i] = m_curr

        # Keep clean originals before applying in-place so dissolve compensation can compute exact deltas
        orig_slice = {i: frames[i].copy() for i in range(f_start, f_end + 1)}

        # Pass 3: apply Lab recoloring to all active frames
        seg_modified = 0
        active_indices: list[int] = []
        for i in range(f_start, f_end + 1):
            if mask_counts[i] > 0:
                frames[i, y0:y1, x0:x1] = apply_jade_recolor_lab(
                    labs[i],
                    smooth_masks[i],
                    mean_lab,
                    target_a,
                    target_b,
                    delta_L,
                    protect_highlights=seg.protect_highlights,
                )
                seg_modified += 1
                active_indices.append(i)

        # Pass 4: cross-dissolve tail compensation (when mask drops sharply over 1..4 dissolve frames)
        if seg.compensate_dissolve and active_indices:
            last_active = active_indices[-1]
            # Look up to 4 frames ahead for a cross-dissolve landing into the next shot
            lookahead_end = min(n_frames - 1, max(f_end, last_active + 4))
            if last_active + 1 <= lookahead_end and mask_counts.get(last_active, 0) >= 80:
                orig_last_full = orig_slice[last_active].astype(np.float64)
                delta_roi = frames[last_active, y0:y1, x0:x1].astype(np.float64) - orig_slice[last_active][y0:y1, x0:x1].astype(np.float64)
                # Find the settled target frame right after the dissolve
                settled_idx = min(n_frames - 1, last_active + 3)
                for cand in range(last_active + 1, min(n_frames, last_active + 5)):
                    if cand == n_frames - 1:
                        settled_idx = cand
                        break
                    step_diff = float(np.abs(frames[cand].astype(np.float32) - frames[cand - 1].astype(np.float32)).mean())
                    if cand > last_active + 1 and step_diff < 12.0:
                        settled_idx = cand
                        break
                settled_full = frames[settled_idx].astype(np.float64)
                # Use pixels outside the recolored mask to estimate exact linear cross-dissolve alpha
                outside_mask = np.ones((h, w), dtype=bool)
                outside_mask[y0:y1, x0:x1] = smooth_masks[last_active] < 0.05
                denom = (orig_last_full - settled_full)[outside_mask]
                denom_sq = float(np.sum(denom * denom))
                if denom_sq > 1e5:
                    for k in range(last_active + 1, settled_idx):
                        if mask_counts.get(k, 0) >= mask_counts[last_active] * 0.45:
                            continue
                        curr_full = (orig_slice[k] if k in orig_slice else frames[k]).astype(np.float64)
                        num = (curr_full - settled_full)[outside_mask]
                        alpha = float(np.clip(np.sum(num * denom) / denom_sq, 0.0, 1.0))
                        # Verify linear-blend residual is reasonable (genuine dissolve, not unrelated cut)
                        pred = alpha * orig_last_full + (1.0 - alpha) * settled_full
                        err = float(np.abs((curr_full - pred)[outside_mask]).mean())
                        if 0.12 <= alpha <= 0.92 and err < 14.0:
                            fixed_roi = curr_full[y0:y1, x0:x1] + alpha * delta_roi
                            frames[k, y0:y1, x0:x1] = np.clip(np.round(fixed_roi), 0, 255).astype(np.uint8)
                            seg_modified += 1

        total_modified_frames += seg_modified
        segment_reports.append(
            {
                "index": seg_idx,
                "start_frame": f_start,
                "end_frame": f_end,
                "modified_frames": seg_modified,
                "sampled_rgb": sampled["mean_rgb"],
                "target_preset": seg.target_preset,
            }
        )

    # Encode back to H.264 MP4 copying original audio losslessly
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{w}x{h}",
        "-r",
        meta["fps_raw"],
        "-i",
        "-",
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        "-c:v",
        "libx264",
        "-crf",
        str(crf),
        "-preset",
        "medium",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(dst),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    _, err = proc.communicate(frames.tobytes())
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 渲染失败：{err.decode('utf-8', 'ignore')}")

    return {
        "ok": True,
        "input_path": str(src),
        "output_path": str(dst),
        "width": w,
        "height": h,
        "fps": fps,
        "duration": meta["duration"],
        "total_frames": n_frames,
        "modified_frames": total_modified_frames,
        "segments": segment_reports,
    }


def _parse_point(raw: str, w: int | None = None, h: int | None = None) -> tuple[float, float]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise ValueError(f"坐标格式应为 x,y（支持 0~1 归一化或像素坐标），收到：{raw}")
    x, y = float(parts[0]), float(parts[1])
    if x > 1.0 or y > 1.0:
        if not w or not h:
            raise ValueError("使用像素坐标时需要视频宽高信息")
        x = x / max(1.0, float(w - 1))
        y = y / max(1.0, float(h - 1))
    return max(0.0, min(1.0, x)), max(0.0, min(1.0, y))


def _parse_roi(raw: str | None, w: int, h: int) -> tuple[float, float, float, float] | None:
    if not raw:
        return None
    parts = [float(p.strip()) for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError(f"ROI 格式应为 x0,y0,x1,y1，收到：{raw}")
    x0, y0, x1, y1 = parts
    if max(x0, y0, x1, y1) > 1.0:
        x0, x1 = x0 / w, x1 / w
        y0, y1 = y0 / h, y1 / h
    return (max(0.0, min(x0, x1)), max(0.0, min(y0, y1)), min(1.0, max(x0, x1)), min(1.0, max(y0, y1)))


def _cli() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="本地零算力视频局部改色工具（CIE Lab 色彩限定器 + 高光/肤色保护 + 叠化补偿）"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("presets", help="列出内置翡翠标准色卡")

    p_probe = sub.add_parser("probe", help="探测视频信息并可选导出参考帧")
    p_probe.add_argument("--input", required=True, help="输入视频路径")
    p_probe.add_argument("--time", type=float, default=None, help="可选：导出该时间点（秒）的 PNG 帧")
    p_probe.add_argument("--out-png", default=None, help="导出帧路径")

    def _add_common_color_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--point", action="append", default=[], help="取色点 x,y（0~1 归一化或像素坐标，可传多次）")
        sp.add_argument("--roi", default=None, help="可选局部范围框 x0,y0,x1,y1（0~1 归一化或像素坐标）")
        sp.add_argument("--preset", default="lavender_classic", help="目标翡翠色卡 ID，或 custom")
        sp.add_argument("--hex", dest="target_hex", default=None, help="当 --preset custom 时的目标色 #RRGGBB")
        sp.add_argument("--tolerance", type=float, default=1.0, help="色域容差（0.4~2.0，默认 1.0）")
        sp.add_argument("--saturation", type=float, default=1.0, help="目标饱和度倍率（0.3~1.8，默认 1.0）")
        sp.add_argument("--lightness", type=float, default=0.0, help="明度偏移（-15~+15，默认 0）")
        sp.add_argument("--no-protect-skin", action="store_true", help="关闭肤色保护")
        sp.add_argument("--no-protect-highlights", action="store_true", help="关闭高光保护")

    p_prev = sub.add_parser("preview", help="单帧预览改色效果与选区遮罩")
    p_prev.add_argument("--input", required=True)
    p_prev.add_argument("--time", type=float, required=True, help="预览时间点（秒）")
    p_prev.add_argument("--sample-time", type=float, default=None, help="取色帧时间点（默认同 --time）")
    p_prev.add_argument("--out-dir", required=True, help="输出 before/after/mask/compare.png 的目录")
    _add_common_color_args(p_prev)

    p_ren = sub.add_parser("render", help="渲染整段/整条修复视频")
    p_ren.add_argument("--input", required=True)
    p_ren.add_argument("--output", required=True)
    p_ren.add_argument("--start", type=float, default=0.0, help="生效起始秒数")
    p_ren.add_argument("--end", type=float, default=None, help="生效结束秒数（默认视频末尾）")
    p_ren.add_argument("--sample-time", type=float, default=None, help="取色帧时间点（秒）")
    p_ren.add_argument("--segments-json", default=None, help="可选：多片段 JSON 配置文件路径（覆盖单段参数）")
    p_ren.add_argument("--crf", type=int, default=16, help="H.264 编码质量（默认 16）")
    p_ren.add_argument("--no-dissolve", action="store_true", help="关闭末尾叠化转场补偿")
    _add_common_color_args(p_ren)

    args = parser.parse_args()

    if args.cmd == "presets":
        print(json.dumps(JADE_COLOR_PRESETS, ensure_ascii=False, indent=2))
        return

    if args.cmd == "probe":
        meta = probe_video_info(args.input)
        if args.time is not None and args.out_png:
            rgb = extract_frame_rgb(args.input, args.time, meta["width"], meta["height"])
            Path(args.out_png).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out_png).write_bytes(encode_rgb_to_png_bytes(rgb))
            meta["exported_png"] = args.out_png
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return

    meta = probe_video_info(args.input)
    w, h = meta["width"], meta["height"]

    if args.cmd == "preview":
        if not args.point:
            raise SystemExit("preview 至少需要传一个 --point x,y")
        pts = [_parse_point(p, w, h) for p in args.point]
        seg = ColorFixSegment(
            start_sec=args.time,
            end_sec=args.time,
            sample_time_sec=args.sample_time if args.sample_time is not None else args.time,
            sample_points=pts,
            roi=_parse_roi(args.roi, w, h),
            target_preset="custom" if args.target_hex else args.preset,
            target_hex=args.target_hex,
            tolerance=args.tolerance,
            saturation=args.saturation,
            lightness_shift=args.lightness,
            protect_skin=not args.no_protect_skin,
            protect_highlights=not args.no_protect_highlights,
        )
        res = preview_single_frame(args.input, args.time, seg)
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for key, fname in [("before_png_b64", "before.png"), ("after_png_b64", "after.png"), ("mask_png_b64", "mask.png")]:
            (out_dir / fname).write_bytes(base64.b64decode(res[key]))
        # Build side-by-side compare.png via ffmpeg hstack
        subprocess.check_call(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(out_dir / "before.png"),
                "-i", str(out_dir / "after.png"),
                "-i", str(out_dir / "mask.png"),
                "-filter_complex", "hstack=inputs=3",
                str(out_dir / "compare.png"),
            ]
        )
        summary = {k: v for k, v in res.items() if not k.endswith("_b64")}
        summary["compare_png"] = str(out_dir / "compare.png")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return

    if args.cmd == "render":
        if args.segments_json:
            raw_segs = json.loads(Path(args.segments_json).read_text(encoding="utf-8"))
            segs = [ColorFixSegment.from_dict(item) for item in raw_segs]
        else:
            if not args.point:
                raise SystemExit("render 至少需要传一个 --point x,y 或 --segments-json")
            pts = [_parse_point(p, w, h) for p in args.point]
            end_s = args.end if args.end is not None else meta["duration"]
            sample_s = args.sample_time if args.sample_time is not None else (args.start + end_s) * 0.5
            segs = [
                ColorFixSegment(
                    start_sec=args.start,
                    end_sec=end_s,
                    sample_time_sec=sample_s,
                    sample_points=pts,
                    roi=_parse_roi(args.roi, w, h),
                    target_preset="custom" if args.target_hex else args.preset,
                    target_hex=args.target_hex,
                    tolerance=args.tolerance,
                    saturation=args.saturation,
                    lightness_shift=args.lightness,
                    protect_skin=not args.no_protect_skin,
                    protect_highlights=not args.no_protect_highlights,
                    compensate_dissolve=not args.no_dissolve,
                )
            ]
        rep = render_video_color_fix(args.input, args.output, segs, crf=args.crf)
        print(json.dumps(rep, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli()

