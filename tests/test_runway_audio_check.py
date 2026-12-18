"""Signal checks for TVC originals, using only local synthetic noise."""

import asyncio
import subprocess

import pytest

from transports.media_pool import resolve_media_binary
from workflows import runway_media as media


def _ff(*args):
    subprocess.run([resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", *args], check=True, timeout=45)


@pytest.fixture(scope="module")
def tracks(tmp_path_factory):
    work = tmp_path_factory.mktemp("音轨比对")
    paths = [work / f"噪声 {n}.wav" for n in (1, 2)]
    for seed, path in enumerate(paths, 1):
        _ff("-f", "lavfi", "-i", f"anoisesrc=r=44100:a=0.23:d=26.08:seed={seed}",
            "-af", "volume=0:enable='lt(t,0.55)+gte(t,25.35)'", path)
    return paths


def _movie(output, duration, audio, filters, *, extra_track=False):
    _ff("-f", "lavfi", "-i", f"color=gray:s=64x96:r=24:d={duration}", "-i", audio,
        "-map", "0:v", "-map", "1:a", *(["-map", "1:a"] if extra_track else []),
        "-af", filters, "-t", str(duration), "-c:a", "aac", "-b:a", "160k", "-c:v", "libx264", output)


@pytest.mark.parametrize("duration", [2, 5, 26, 27, 45])
def test_matches_aac_after_gain_and_edits(tmp_path, tracks, duration):
    movie = tmp_path / "成片.mp4"
    _movie(movie, duration, tracks[0], media._audio_filter(duration) + ",volume=-4dB")
    media.verify_soundtrack(movie, tracks[0], duration)


@pytest.mark.parametrize(("source", "change", "extra"), [
    (1, "anull", False),
    (0, "adelay=150:all=1", False),
    (0, "volume=0:enable='between(t,2,2.5)'", False),
    (0, "volume=0", False),
    (0, "anull", True),
])
def test_rejects_wrong_delayed_partial_silent_and_extra_audio(tmp_path, tracks, source, change, extra):
    movie = tmp_path / "错配.mp4"
    _movie(movie, 6, tracks[source], media._audio_filter(6) + "," + change, extra_track=extra)
    with pytest.raises(ValueError, match="一条音轨" if extra else "静音|不符"):
        media.verify_soundtrack(movie, tracks[0], 6)


def test_checks_gate_result_before_replacing_previous_export(tmp_path, tracks, monkeypatch):
    source, previous = tmp_path / "片源.mp4", tmp_path / "成片.mp4"
    _movie(source, 2, tracks[1], media._audio_filter(2))
    previous.write_bytes(b"previous")

    async def gate(staged, *_):
        # A loudness repair can return a different file from the first encode.
        assert staged.is_file()
        return source

    monkeypatch.setattr(media, "_check", gate)
    with pytest.raises(ValueError, match="原版配乐不符"):
        media.finish(source, previous, bgm=tracks[0], duration=2, titles=False, order=[1])
    assert previous.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".runway-*"))


@pytest.mark.parametrize("has_audio", [False, True])
def test_silent_export_never_requires_or_includes_audio(tmp_path, tracks, monkeypatch, has_audio):
    source, output = tmp_path / "片源.mp4", tmp_path / "无声成片.mp4"
    if has_audio:
        _movie(source, 2, tracks[0], media._audio_filter(2), extra_track=True)
    else:
        _ff("-f", "lavfi", "-i", "color=gray:s=64x96:r=24:d=2", "-an", "-c:v", "libx264", source)

    def unexpected(*args, **kwargs):
        pytest.fail("A silent export must skip audio validation")

    monkeypatch.setattr(media.MediaProcessPool, "gate_check", unexpected)
    monkeypatch.setattr(media, "verify_soundtrack", unexpected)
    media.finish(source, output, bgm=tracks[1] if has_audio else None, duration=2,
                 titles=False, order=[1], silent_audio=True)
    meta = asyncio.run(media.MediaProcessPool().probe(output))
    assert not meta["has_audio"]
    assert (meta["video_duration_sec"], meta["video_frames"], meta["fps"]) == (2, 48, 24)
    assert (meta["width"], meta["height"]) == (480, 854)


async def test_silent_check_rejects_audio_and_mismatched_video(tmp_path, tracks):
    source, silent = tmp_path / "片源.mp4", tmp_path / "无声.mp4"
    _movie(source, 2, tracks[0], media._audio_filter(2))
    with pytest.raises(ValueError, match="没有音轨"):
        await media._check(source, 2, 64, 96, True)
    _ff("-i", source, "-an", "-c:v", "copy", silent)
    for duration, width in [(3, 64), (2, 480)]:
        with pytest.raises(ValueError, match="帧"):
            await media._check(silent, duration, width, 96, True)
