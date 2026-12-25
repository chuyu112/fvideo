"""Check the exported picture, including pan direction and exact frame boundaries."""

import subprocess

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from transports.base import NonRetryableTransportError
from transports.media_pool import MediaPoolProvider, MediaProcessPool, resolve_media_binary


def _ffmpeg(*args):
    cmd = [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", *args]
    return subprocess.check_output(cmd, timeout=20)


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    path = tmp_path_factory.mktemp("拖动画面") / "定位板.mp4"
    # A white rectangle occupies the centre quarter of each axis. Grey inside
    # the picture distinguishes its edges from the black canvas behind it.
    _ffmpeg("-f", "lavfi", "-i", "color=gray:s=96x160:r=24:d=1,drawbox=x=36:y=60:w=24:h=40:c=white:t=fill",
            "-f", "lavfi", "-i", "anoisesrc=r=48000:d=1:a=0.04:seed=12",
            "-c:v", "libx264", "-c:a", "aac", path)
    return path


async def _render(src, dest, **params):
    result = await MediaPoolProvider().invoke(CapabilityRequest(
        capability=CapabilityType.MEDIA_PROCESS, run_id="fixture", node_name="edit",
        payload=dict(operation="reframe", file_path=str(src), output_path=str(dest), **params),
    ))
    assert result.artifact_uri == str(dest)
    probe = result.data["probe"]
    assert probe["video_frames"] == 24 and probe["fps"] == 24
    assert probe["video_duration_sec"] == pytest.approx(1, abs=0.001)
    raw = _ffmpeg("-i", dest, "-pix_fmt", "gray", "-f", "rawvideo", "-")
    area = probe["width"] * probe["height"]
    assert len(raw) == 24 * area
    return probe, [raw[n:n + area] for n in range(0, len(raw), area)]


def _white_box(frame, width):
    white = [i for i, value in enumerate(frame) if value > 195]
    assert white
    return (white[0] % width, white[0] // width, white[-1] % width + 1, white[-1] // width + 1)


@pytest.mark.parametrize(("scale", "dx", "dy", "box"), [
    (1, -0.25, 0.25, (12, 100, 36, 140)),
    (0.5, 0.25, -0.25, (66, 30, 78, 50)),
    (0.25, 0, 0, (45, 75, 51, 85)),
    (0.1, 0, 0, (47, 78, 49, 82)),
    (2, 0.125, 0, (36, 40, 84, 120)),
    (4, 0, 0, (0, 0, 96, 160)),
    (10, 1.25, 0, (48, 0, 96, 160)),
])
async def test_position_and_scale_keep_original_canvas_and_sound(source, tmp_path, scale, dx, dy, box):
    dest = tmp_path / "画面.mp4"
    probe, frames = await _render(source, dest, frame_scale=scale, frame_x=dx, frame_y=dy)
    assert (probe["width"], probe["height"]) == (96, 160)
    assert probe["audio_duration_sec"] == pytest.approx(1, abs=0.025)
    audio_hash = ["-map", "0:a", "-c", "copy", "-f", "hash", "-hash", "sha256", "-"]
    assert _ffmpeg("-i", dest, *audio_hash) == _ffmpeg("-i", source, *audio_hash)
    for frame in (frames[0], frames[-1]):
        assert _white_box(frame, 96) == pytest.approx(box, abs=1)
        if scale == 0.5:
            # The picture occupies exactly the upper-right quadrant.
            assert 105 < frame[8*96 + 56] < 145
            assert max(frame[80*96:]) < 15
            assert all(max(frame[y*96:y*96 + 48]) < 15 for y in range(80))


async def test_reframe_single_frame_at_fractional_time(source, tmp_path):
    _, frames = await _render(source, tmp_path / "选区.mp4", frame_x=0.25, start_sec=4/24, end_sec=5/24)
    for i, frame in enumerate(frames):
        expected = (60, 60, 84, 100) if i == 4 else (36, 60, 60, 100)
        assert _white_box(frame, 96) == pytest.approx(expected, abs=1)


async def test_reframe_rotated_silent_input_moves_in_display_axes(source, tmp_path):
    rotated = tmp_path / "手机横屏.mp4"
    if b"-display_rotation" in _ffmpeg("-h", "full"):
        _ffmpeg("-display_rotation:v:0", "90", "-i", source, "-c:v", "copy", "-an", rotated)
    else:
        _ffmpeg("-i", source, "-c:v", "copy", "-an", "-metadata:s:v:0", "rotate=90", rotated)
    assert abs((await MediaProcessPool().probe(rotated))["rotation"]) == 90
    probe, frames = await _render(rotated, tmp_path / "旋转后移动.mp4", frame_x=0.25)
    assert (probe["width"], probe["height"], probe["rotation"]) == (160, 96, 0)
    assert not probe["has_audio"]
    assert _white_box(frames[0], 160) == pytest.approx((100, 36, 140, 60), abs=1)


async def test_reframe_4k_max_zoom_crops_before_scaling(tmp_path, monkeypatch):
    src, out = tmp_path / "4K.mp4", tmp_path / "放大十倍.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=gray:s=3840x2160:r=24,"
            "drawbox=x=1728:y=972:w=384:h=216:c=white:t=fill",
            "-frames:v", "1", "-c:v", "libx264", "-preset", "ultrafast", src)
    pool = MediaProcessPool()
    render = pool._render_edit

    async def check_size(inputs, options, *args, **kwargs):
        # Check before launching FFmpeg so a regression cannot allocate a 38K frame.
        transform = options[options.index("-vf") + 1]
        assert transform.startswith("crop=384:216:1728:972:exact=1,scale=3840:2160:")
        return await render(inputs, options, *args, **kwargs)

    monkeypatch.setattr(pool, "_render_edit", check_size)
    result = await pool.reframe(src, out, frame_scale=10)
    probe = result["probe"]
    assert (probe["width"], probe["height"], probe["video_frames"]) == (3840, 2160, 1)
    raw = _ffmpeg("-i", out, "-vf", "scale=32:18", "-pix_fmt", "gray", "-f", "rawvideo", "-")
    assert min(raw) > 245


async def test_reframe_rejects_invalid_or_fully_hidden_picture(source, tmp_path):
    pool = MediaProcessPool()
    before = source.read_bytes()
    for args in (dict(frame_scale=float("inf")), dict(frame_y=float("nan")), dict(frame_x=0.91),
                 dict(frame_scale=0.25, frame_y=-0.526), dict(frame_scale=10.01), dict(frame_scale=0.099),
                 dict(frame_scale=0.1, frame_x=0.501), dict(frame_scale=10, frame_x=-5.401),
                 dict(start_sec=-1), dict(start_sec=0.2, end_sec=0.2), dict(end_sec=2)):
        with pytest.raises(NonRetryableTransportError):
            await pool.reframe(source, tmp_path / "invalid.mp4", **args)
    assert not list(tmp_path.iterdir()) and source.read_bytes() == before
