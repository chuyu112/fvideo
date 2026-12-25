"""Real FFmpeg tests. No network, accounts, fonts or user media are needed."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from transports.base import NonRetryableTransportError
from transports.media_pool import MediaProcessPool, resolve_media_binary
from transports.subtitle_removal import remove_subtitles

RECT = (0.15, 0.45, 0.7, 0.40)


def ffmpeg(*args) -> bytes:
    return subprocess.run(
        [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", *map(str, args)],
        capture_output=True, check=True,
    ).stdout


@pytest.fixture
def src(tmp_path: Path) -> Path:
    video = tmp_path / "带字幕 it's 01.mp4"
    # A white E with dark outline only in the first half. Keep a bright marker
    # outside the rectangle, and a colored detail inside but away from the glyph.
    filters = [
        "drawbox=x=12:y=10:w=32:h=30:c=white:t=fill",
        "drawbox=x=205:y=115:w=30:h=20:c=blue:t=fill",
        "drawbox=x=60:y=107:w=28:h=28:c=white:t=fill:enable='gte(t,0.5)'",
    ]
    for size, color in ((2, "black"), (0, "white")):
        for x, y, w, h in [(110, 105, 4, 30), (110, 105, 24, 4), (110, 117, 18, 4), (110, 131, 24, 4)]:
            filters.append(
                f"drawbox=x={x-size}:y={y-size}:w={w+2*size}:h={h+2*size}:c={color}:t=fill:enable='lt(t,0.5)'"
            )
    ffmpeg(
        "-f", "lavfi", "-i", "color=c=#835342:s=320x180:r=24:d=1",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1",
        "-vf", ",".join(filters), "-c:v", "libx264", "-crf", "16", "-c:a", "aac", video,
    )
    return video


def _gray(src: Path, sec: float = 0) -> bytes:
    return ffmpeg("-ss", sec, "-i", src, "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-")


def _stream_hash(src: Path, stream: str) -> bytes:
    return ffmpeg("-i", src, "-map", stream, "-c", "copy", "-f", "hash", "-")


@pytest.mark.parametrize("mode", ["white", "delogo", "blur"])
async def test_rectangular_removal_matches_preview_and_keeps_audio_and_source(src, mode):
    pool = MediaProcessPool()
    original = src.read_bytes()
    out = src.parent / "输出" / "去字幕.mp4"
    result = await remove_subtitles(pool, src, out, mode=mode, rect=RECT)
    assert result["output_path"] == result["probe"]["path"] == str(out)
    assert result["probe"]["video_frames"] == 24
    assert not result["probe"]["has_subtitles"]
    assert src.read_bytes() == original and list(out.parent.iterdir()) == [out]
    assert _stream_hash(src, "0:a") == _stream_hash(out, "0:a")
    before, after = _gray(src, 0.2), _gray(out, 0.2)
    assert len(before) == len(after) == 320 * 180
    assert before[118 * 320 + 112] > 230
    assert max(after[y * 320 + x] for y in range(103, 137) for x in range(108, 136)) < 140
    assert after[22 * 320 + 21] > 240
    png = src.parent / "预览.png"
    await remove_subtitles(pool, src, png, mode=mode, rect=RECT, preview_sec=0.2)
    image = _gray(png)
    assert len(image) == len(after) and abs(image[118 * 320 + 112] - after[118 * 320 + 112]) < 8
    detail = 124 * 320 + 220
    if mode == "white":
        assert abs(before[detail] - after[detail]) < 8
        assert abs(_gray(out, 0.8)[detail] - _gray(src, 0.8)[detail]) < 8
        assert _gray(out, 0.8)[121 * 320 + 74] > 235  # keep a broad white object on caption-free frames
        assert abs(after[118 * 320 + 109] - before[100 * 320 + 110]) < 20  # outline repaired
    elif mode == "delogo":
        assert after[detail] > before[detail] + 30


async def test_track_removal_is_lossless_and_requires_a_track(src):
    pool = MediaProcessPool()
    srt = src.with_suffix(".srt")
    srt.write_text("1\n00:00:00,150 --> 00:00:00,850\n可关闭的字幕\n", encoding="utf-8")
    mux, out = src.parent / "soft.mp4", src.parent / "clean.mp4"
    ffmpeg("-i", src, "-i", srt, "-map", "0", "-map", "1", "-c", "copy", "-c:s", "mov_text", mux)
    with pytest.raises(NonRetryableTransportError, match="未检测"):
        await remove_subtitles(pool, src, out, mode="soft", rect=RECT)
    result = await remove_subtitles(pool, mux, out, mode="soft", rect=RECT)
    assert not result["probe"]["has_subtitles"]
    for stream in ("0:a", "0:v"):
        assert _stream_hash(mux, stream) == _stream_hash(out, stream)


async def test_rotated_clip_no_audio_and_first_and_last_preview(src):
    pool = MediaProcessPool()
    rotated, out = src.parent / "rotate.mp4", src.parent / "clean.mp4"
    # Newer FFmpeg ignores legacy rotate metadata when stream-copying.
    if b"-display_rotation" in ffmpeg("-hide_banner", "-h", "full"):
        ffmpeg("-display_rotation:v:0", 90, "-i", src, "-c:v", "copy", "-an", rotated)
    else:
        ffmpeg("-i", src, "-c:v", "copy", "-an", "-metadata:s:v:0", "rotate=90", rotated)
    # Counterclockwise 90°, from (x=110, y=118) to (x=118, y=209).
    rect = (0.45, 0.15, 0.40, 0.7)
    for i, t in enumerate((0.0, 1.0)):
        frame = src.parent / f"{i}.png"
        await remove_subtitles(pool, rotated, frame, mode="original", rect=rect, preview_sec=t)
        assert (_gray(frame)[209 * 180 + 118] > 230) == (t == 0)
    result = await remove_subtitles(pool, rotated, out, mode="white", rect=rect)
    assert not result["probe"]["has_audio"]
    assert _gray(out)[209 * 180 + 118] < 130
    assert (result["probe"]["width"], result["probe"]["height"]) == (180, 320)


async def test_invalid_regions_modes_and_destinations_do_not_publish(src):
    pool = MediaProcessPool()
    out = src.parent / "bad.mp4"
    for args in [
        {"rect": (0, 0, float("nan"), 1)}, {"rect": (0, 0, 0, 1)}, {"rect": (0.9, 0, 0.3, 0.5)},
        {"rect": (0, 0, 0.001, 0.1)}, {"mode": "original"}, {"mode": "invalid"},
        {"mode": "blur", "blur_strength": 999}, {"preview_sec": -1.0},
    ]:
        with pytest.raises(NonRetryableTransportError):
            await remove_subtitles(pool, src, out, **({"rect": RECT, "mode": "white"} | args))
    assert not out.exists()
    out.symlink_to(src.parent / "missing")
    with pytest.raises(NonRetryableTransportError):
        await remove_subtitles(pool, src, out, mode="blur", rect=RECT)
    backup = src.read_bytes()
    with pytest.raises(NonRetryableTransportError):
        await remove_subtitles(pool, src, src, mode="delogo", rect=RECT)
    assert src.read_bytes() == backup


async def test_bottom_band_high_radius_and_concurrent_publication(src):
    out = src.parent / "output" / "bottom.mp4"
    pool = MediaProcessPool()
    results = await asyncio.gather(*(
        remove_subtitles(pool, src, out, mode="blur", rect=(0, 0.94, 1, 0.06), blur_strength=25)
        for _ in range(2)
    ), return_exceptions=True)
    assert sum(isinstance(r, NonRetryableTransportError) for r in results) == 1
    assert sum(isinstance(r, dict) for r in results) == 1
    assert list(out.parent.iterdir()) == [out]
