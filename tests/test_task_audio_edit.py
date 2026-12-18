"""Offline task editor checks with FFmpeg frames and synthetic test noise."""

import math
import subprocess
import wave
from array import array
from pathlib import Path

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from transports.base import NonRetryableTransportError
from transports.media_pool import MediaPoolProvider, MediaProcessPool, resolve_media_binary


def ff(*args):
    return subprocess.check_output([resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", *args], timeout=20)


def stream_hash(path, kind):
    return ff("-i", path, "-map", f"0:{kind}:0", "-c", "copy", "-f", "hash", "-hash", "sha256", "-")


def rms(path, begin, duration):
    raw = ff("-i", path, "-ss", str(begin), "-t", str(duration), "-vn", "-ac", "1", "-f", "s16le", "-")
    samples = array("h", raw)
    return math.sqrt(sum(s * s for s in samples) / len(samples))


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("视频剪辑")
    for name, rate in (("原片", 24), ("无声", "30000/1001")):
        sound = ["-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.025:d=2:seed=9"] if name == "原片" else []
        ff("-f", "lavfi", "-i", f"color=black:s=64x96:r={rate}:d=2", *sound,
           "-c:v", "libx264", "-c:a", "aac", d / f"{name}.mp4")
    for name, length in (("short", "0.2"), ("long", "3")):
        # Landscape insert with grey centre and black outer columns. Fitting to width
        # or cropping to an edge would leave black pixels in the portrait output.
        video = (f"color=black:s=192x96:r=30:d={length},drawbox=x=64:y=0:w=64:h=96:color=white:t=fill,"
                 "drawbox=x=64:y=0:w=64:h=96:color=gray:t=fill:enable='gte(t,0.1)'")
        audio = f"anoisesrc=r=48000:a=0.6:d={length}:seed=13"
        ff("-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio,
           "-c:v", "libx264", "-c:a", "aac", d / f"{name}.mp4")
        ff("-f", "lavfi", "-i", audio, d / f"{name}.wav")
    return d


async def edit(op, src, output, **extra):
    req = CapabilityRequest(
        capability=CapabilityType.MEDIA_PROCESS, run_id="fixture", node_name="edit",
        payload={"operation": op, "file_path": str(src), "output_path": str(output), **extra},
    )
    response = await MediaPoolProvider().invoke(req)
    assert response.status == "completed" and response.artifact_uri == str(output)
    assert response.data["probe"]["path"] == str(output)
    return response.data["probe"]


async def test_extract_audio(clips, tmp_path):
    out = tmp_path / "导出.wav"
    probe = await edit("extract_audio", clips / "原片.mp4", out)
    assert probe["audio_codec"] == "pcm_s16le" and not probe["has_video"]
    with wave.open(str(out), "rb") as track:
        assert (track.getnchannels(), track.getframerate(), track.getnframes()) == (2, 48000, 96000)
    assert rms(out, 0.9, 0.25) > 50


@pytest.mark.parametrize("length", ["short", "long"])
async def test_audio_swap_preserves_video_packets(clips, tmp_path, length):
    src, out = clips / "原片.mp4", tmp_path / "音频替换.mp4"
    probe = await edit("replace_audio", src, out, audio_path=str(clips / f"{length}.wav"))
    assert probe["audio_duration_sec"] == pytest.approx(2, abs=0.025)
    assert stream_hash(src, "v") == stream_hash(out, "v")
    assert rms(out, 0.01, 0.13) > 1000
    tail = rms(out, 1.1, 0.5)
    assert tail < 5 if length == "short" else tail > 1000


@pytest.mark.parametrize(("start", "end", "length"), [(12, 36, "short"), (3, 4, "long"), (24, 48, "long"),
                                                        (0, 48, "long")])
async def test_picture_swap_only_changes_requested_frames(clips, tmp_path, start, end, length):
    src, out = clips / "原片.mp4", tmp_path / "替换.mp4"
    probe = await edit("replace_video_range", src, out, replacement_path=str(clips / f"{length}.mp4"),
                       start_sec=start / 24, end_sec=end / 24)
    assert (probe["width"], probe["height"], probe["fps"], probe["video_frames"]) == (64, 96, 24, 48)
    assert stream_hash(src, "a") == stream_hash(out, "a")
    raw = ff("-i", out, "-vf", "scale=8:12", "-pix_fmt", "gray", "-f", "rawvideo", "-")
    frames = [raw[i:i + 96] for i in range(0, len(raw), 96)]
    assert len(frames) == 48
    for i, frame in enumerate(frames):
        if not start <= i < end:
            assert max(frame) < 15
        elif i == start:
            assert min(frame) > 220
        elif i >= start + 4:
            assert min(frame) > 105 and max(frame) < 155


async def test_silent_source_stays_silent_at_fractional_rate(clips, tmp_path):
    probe = await edit("replace_video_range", clips / "无声.mp4", tmp_path / "out.mp4",
                       replacement_path=str(clips / "short.mp4"), start_sec=0.3, end_sec=1.2)
    assert not probe["has_audio"]
    assert (probe["video_frames"], probe["fps"]) == (60, 29.97)
    assert probe["duration_sec"] == pytest.approx(2.002, abs=0.002)


async def test_rejects_nonlocal_and_invalid_input_and_does_not_overwrite(clips, tmp_path):
    src, dst = clips / "原片.mp4", tmp_path / "out.mp4"
    old = src.read_bytes()
    with pytest.raises(NonRetryableTransportError, match="音轨"):
        await edit("extract_audio", clips / "无声.mp4", tmp_path / "out.wav")
    with pytest.raises(NonRetryableTransportError, match="本地"):
        await edit("replace_audio", src, dst, audio_path="https://invalid.example/audio.wav")
    with pytest.raises(NonRetryableTransportError, match="新的"):
        await edit("replace_audio", src, src, audio_path=str(clips / "long.wav"))
    for a, b in [(-1, 1), (1, 1), (1.5, 1.1), (0.1, 3), (0, float("nan"))]:
        with pytest.raises(NonRetryableTransportError):
            await edit("replace_video_range", src, dst, replacement_path=str(src), start_sec=a, end_sec=b)
    assert not list(tmp_path.iterdir()) and src.read_bytes() == old


async def test_failed_render_removes_staging_files(clips, tmp_path, monkeypatch):
    pool = MediaProcessPool()
    run = pool._run_cmd

    async def fail_render(args, **kwargs):
        if Path(args[0]).name.startswith("ffmpeg"):
            Path(args[-1]).write_bytes(b"partial")
            return 1, "", "failed"
        return await run(args, **kwargs)

    monkeypatch.setattr(pool, "_run_cmd", fail_render)
    with pytest.raises(NonRetryableTransportError, match="FFmpeg"):
        await pool.extract_audio(clips / "原片.mp4", tmp_path / "out.wav")
    assert not list(tmp_path.iterdir())


async def test_long_audio_patch_does_not_leak_past_out_point(clips, tmp_path):
    src, out = clips / "原片.mp4", tmp_path / "音频局部替换.mp4"
    await edit("patch_video_audio_segment", src, out, patch_audio_path=str(clips / "long.wav"),
               start_sec=0.3, end_sec=0.8, replace_mode="patch_range")
    assert stream_hash(src, "v") == stream_hash(out, "v")
    assert rms(out, 0.4, 0.25) > 1000
    assert rms(out, 0.9, 1.0) == pytest.approx(rms(src, 0.9, 1.0), rel=0.25)


async def test_frame_cut_preserves_single_frame_gap_and_original_audio(clips, tmp_path):
    out = tmp_path / "cut.mp4"
    probed = await edit("cut_out_ranges", clips / "原片.mp4", out,
                        cut_ranges=[[1/24, 2/24], [3/24, 4/24]])
    assert probed["video_frames"] == 46
    assert probed["audio_duration_sec"] == pytest.approx(46/24, abs=0.025)
