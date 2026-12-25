import re
import shutil
import subprocess

import pytest

from scripts.media_ops import burn_subtitles, mix_with_ducking, probe_media, render_ken_burns, render_vertical_480p

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg needed")


def ffmpeg(*args):
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", *args], capture_output=True, text=True, check=True
    ).stderr


@pytest.mark.parametrize("channels", [1, 2])
def test_vertical_delivery(tmp_path, channels):
    src = tmp_path / "source.mp4"
    dst = tmp_path / "output.mp4"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=720x1280:d=5:r=24",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=c=pink:d=5:a=0.18:seed=31",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-ac",
        str(channels),
        "-c:a",
        "aac",
        src,
    )
    with pytest.raises(ValueError, match="500 ms"):
        render_vertical_480p(src, dst, duration_ms=5501)
    assert not dst.exists()
    assert render_vertical_480p(src, dst) == dst
    meta = probe_media(dst)
    assert meta["resolution"] == (480, 854)
    assert meta["display_aspect_ratio"] == "9:16"
    assert meta["video_codec"] == "h264" and meta["audio_codec"] == "aac"
    assert meta["audio_channels"] == channels
    assert meta["fps"] == 24
    assert meta["video_duration_ms"] == 5000
    assert abs(meta["audio_duration_ms"] - 5000) < 50
    stats = ffmpeg("-i", dst, "-af", "ebur128=peak=true", "-vn", "-f", "null", "-").split("Summary:")[-1]
    assert -16 <= float(re.search(r"I:\s+([-0-9.]+) LUFS", stats)[1]) <= -12
    assert float(re.search(r"Peak:\s+([-0-9.]+) dBFS", stats)[1]) <= -1
    captions = tmp_path / "a'b.srt"
    captions.write_text("1\n00:00:00,100 --> 00:00:02,500\nHello\n", encoding="utf-8")
    subbed = burn_subtitles(dst, captions, 0.12, tmp_path / "subbed.mp4")
    assert probe_media(subbed)["has_audio"]


def test_silent_image_motion(tmp_path):
    image = tmp_path / "image.png"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x180", "-frames:v", "1", image)
    clip = render_ken_burns(image, 500, "zoom_in", tmp_path / "clip.mp4")
    meta = probe_media(clip)
    assert meta["resolution"] == (1920, 1080)
    assert meta["duration_ms"] == 500 and not meta["has_audio"]
    with pytest.raises(ValueError, match="audio"):
        render_vertical_480p(clip, tmp_path / "bad.mp4")


def test_existing_stems(tmp_path):
    stems = [tmp_path / f"{i}.wav" for i in range(3)]
    for seed, stem in enumerate(stems, 1):
        ffmpeg("-f", "lavfi", "-i", f"anoisesrc=d={seed}:a=0.08:seed={seed}", stem)
    mix = mix_with_ducking(*stems, tmp_path / "mixed.wav")
    assert probe_media(mix)["duration_ms"] == 3000
