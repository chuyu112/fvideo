from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts.video_color_fix import (
    JADE_COLOR_PRESETS,
    ColorFixSegment,
    apply_jade_recolor_lab,
    build_color_mask_for_roi,
    extract_frame_rgb,
    lab_to_rgb,
    preview_single_frame,
    probe_video_info,
    render_video_color_fix,
    resolve_target_lab_params,
    rgb_to_lab,
    sample_source_lab_from_frame,
)
from server.color_fix_api import register_color_fix_routes


def test_lab_roundtrip_and_presets():
    rng = np.random.default_rng(42)
    rgb = rng.integers(0, 256, size=(32, 32, 3), dtype=np.uint8)
    back = lab_to_rgb(rgb_to_lab(rgb))
    assert np.max(np.abs(rgb.astype(int) - back.astype(int))) <= 1

    assert len(JADE_COLOR_PRESETS) >= 8
    seg = ColorFixSegment(target_preset="custom", target_hex="#B27FD6", saturation=1.0)
    ta, tb, dl = resolve_target_lab_params(seg)
    assert ta > 15.0
    assert tb < -20.0
    assert -15.0 <= dl <= 15.0


def test_synthetic_bangle_recolor_protects_skin_and_purple_and_highlights():
    # Build synthetic 120x120 image: deep purple bg, warm skin strip, celadon jade disc + white highlight
    img = np.zeros((120, 120, 3), dtype=np.uint8)
    img[:, :] = [70, 22, 120]       # deep purple brocade
    img[15:105, 10:55] = [218, 178, 155]  # warm peach skin
    yy, xx = np.ogrid[:120, :120]
    bangle = ((xx - 78) ** 2 + (yy - 60) ** 2) <= 22**2
    img[bangle] = [148, 172, 155]   # celadon green jade
    spec = ((xx - 74) ** 2 + (yy - 54) ** 2) <= 4**2
    img[spec] = [248, 250, 249]     # crisp white specular highlight

    sampled = sample_source_lab_from_frame(img, [(82 / 119.0, 62 / 119.0)])
    mask, lab = build_color_mask_for_roi(img, sampled["samples"], tolerance=1.0, protect_skin=True, scale_ref=120)

    # Mask covers celadon body AND filled white specular highlight, rejects skin & purple
    assert mask[62, 82] > 0.9
    assert mask[54, 74] > 0.85
    assert mask[60, 25] < 0.05  # skin untouched
    assert mask[10, 10] < 0.05  # purple bg untouched

    out = apply_jade_recolor_lab(lab, mask, tuple(sampled["mean_lab"]), 28.0, -32.0, -6.0, protect_highlights=True)
    # Bangle body turned clearly purple (B > G and R > G)
    r_b, g_b, b_b = [int(v) for v in out[62, 82]]
    assert b_b > g_b + 20 and r_b > g_b + 10
    # Specular highlight stayed very bright near-white
    assert out[54, 74].mean() > 235
    # Skin and purple background untouched
    assert np.allclose(out[60, 25], img[60, 25], atol=2)
    assert np.allclose(out[10, 10], img[10, 10], atol=2)


def test_real_jade_video_single_click_fixes_both_arm_and_closeup(tmp_path: Path):
    sample_video = Path("/Users/liukangkang/Documents/fvideo/workspace/fvideo_app/outputs/jade_runway/东方霓裳_bd4f04bffee8_杂志版_封面版.mp4")
    if not sample_video.is_file():
        pytest.skip("Sample jade video not present on this machine")

    # Click once on the bangle in the close-up frame (t=14.25s, pixel x=410/480, y=468/854)
    seg = ColorFixSegment(
        start_sec=11.3,
        end_sec=15.2,
        sample_time_sec=14.25,
        sample_points=[(410 / 480.0, 468 / 854.0)],
        roi=None,  # NO manual ROI box needed for the whole violet chapter!
        target_preset="lavender_classic",
        tolerance=1.0,
    )

    prev = preview_single_frame(sample_video, 14.25, seg)
    assert prev["ok"] is True
    assert prev["mask_pixels"] > 3000
    assert prev["sampled_rgb"][1] > prev["sampled_rgb"][0]  # celadon green G > R

    out_mp4 = tmp_path / "fixed_test.mp4"
    rep = render_video_color_fix(sample_video, out_mp4, [seg])
    assert rep["ok"] is True
    assert out_mp4.is_file() and out_mp4.stat().st_size > 100_000
    # Should have automatically fixed BOTH raised-arm frames (~36) AND split-screen frames (~38) + dissolve (~2)
    assert rep["modified_frames"] >= 65

    # Verify close-up bangle pixel is now purple (B > G) and skin stayed peachy (R > B)
    fixed_closeup = extract_frame_rgb(out_mp4, 14.25, width=480, height=854)
    r_j, g_j, b_j = [int(v) for v in fixed_closeup[468, 410]]
    assert b_j > g_j + 20 and r_j > g_j + 5
    r_s, g_s, b_s = [int(v) for v in fixed_closeup[330, 350]]  # hand skin
    assert r_s > b_s + 20


def test_color_fix_fastapi_routes(tmp_path: Path):
    sample_video = Path("/Users/liukangkang/Documents/fvideo/workspace/fvideo_app/outputs/jade_runway/东方霓裳_bd4f04bffee8_杂志版_封面版.mp4")
    if not sample_video.is_file():
        pytest.skip("Sample jade video not present on this machine")

    app = FastAPI()
    from fastapi import APIRouter

    router = APIRouter(prefix="/api/v1/studio")
    register_color_fix_routes(
        router,
        project_root=lambda: tmp_path,
        outputs_dir=lambda: tmp_path / "outputs",
        runtime_getter=lambda req: None,
        runway=None,
        format_batch=lambda x: x,
    )
    app.include_router(router)
    client = TestClient(app)

    r_boot = client.get("/api/v1/studio/color-fix/bootstrap")
    assert r_boot.status_code == 200
    assert len(r_boot.json()["presets"]) >= 8

    r_probe = client.post("/api/v1/studio/color-fix/probe", json={"video_path": str(sample_video), "time_sec": 14.25})
    assert r_probe.status_code == 200
    assert r_probe.json()["width"] == 480
    assert len(r_probe.json()["frame_png_b64"]) > 1000

    r_prev = client.post(
        "/api/v1/studio/color-fix/preview",
        json={
            "video_path": str(sample_video),
            "time_sec": 14.25,
            "segment": {
                "start_sec": 11.3,
                "end_sec": 15.2,
                "sample_time_sec": 14.25,
                "sample_points": [[410 / 480.0, 468 / 854.0]],
                "target_preset": "lavender_classic",
            },
        },
    )
    assert r_prev.status_code == 200
    assert r_prev.json()["mask_pixels"] > 3000
