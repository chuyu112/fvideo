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


def _samples(path):
    return array("h", ff("-i", path, "-vn", "-ar", "48000", "-ac", "1", "-f", "s16le", "-"))


def _correlation(a, b, start, stop, offset=0):
    """Compare independently seeded noise patterns, allowing AAC's lossy re-encoding."""
    left = a[round(48000 * start):round(48000 * stop)]
    right = b[round(48000 * (start + offset)):round(48000 * (stop + offset))]
    power = math.sqrt(sum(x*x for x in left) * sum(y*y for y in right))
    return sum(x*y for x, y in zip(left, right, strict=True)) / max(1, power)


async def test_trimmed_recording_can_be_delayed_sped_up_and_attenuated(clips, tmp_path):
    src = clips / "原片.mp4"
    voice = tmp_path / "带静音的补录.wav"
    # Band-limited noise has negative correlation at a half period (9 samples).
    # Speeding it up by resampling would double its pitch and flip that sign.
    ff("-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.5:d=2:seed=28,bandpass=f=2667:t=h:w=500,"
       "volume='if(lt(t,0.4),0,1)':eval=frame", voice)
    settings = dict(patch_audio_path=str(voice), start_sec=0.25, end_sec=1.75, replace_mode="patch_range",
                    voice_in_sec=0.4, voice_out_sec=1.2, voice_offset_sec=0.25, voice_speed=2)
    original = _samples(src)
    levels = []
    for gain in (0, -6):
        out = tmp_path / f"补录{gain}.mp4"
        probe = await edit("patch_video_audio_segment", src, out, **settings, voice_gain_db=gain)
        assert stream_hash(out, "v") == stream_hash(src, "v")
        assert probe["audio_duration_sec"] == pytest.approx(2, abs=0.025)
        # The 0.8 s insert at 2x is audible only between 0.50 and 0.90.
        assert rms(out, 0.32, 0.11) < 5
        assert rms(out, 0.55, 0.10) > 350
        assert rms(out, 0.98, 0.50) < 5
        levels.append(rms(out, 0.65, 0.15))
        decoded = _samples(out)
        assert _correlation(decoded, decoded, 0.65, 0.80, offset=9/48000) < -0.5
        for a, b in [(0.05, 0.18), (1.80, 1.95)]:
            assert _correlation(decoded, original, a, b) > 0.75
    assert levels[1] / levels[0] == pytest.approx(10 ** (-6/20), rel=0.1)


async def test_separate_bed_replaces_old_mix_across_entire_voice_selection(clips, tmp_path):
    src, out = clips / "原片.mp4", tmp_path / "保留背景.mp4"
    bed = tmp_path / "背景.wav"
    ff("-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.2:d=3:seed=16", bed)
    # A 0.2 s insert occupies 0.65-0.85 s. The bed must span the whole selection.
    await edit("patch_video_audio_segment", src, out, patch_audio_path=str(clips / "short.wav"),
               start_sec=0.25, end_sec=1.75, replace_mode="patch_range", voice_offset_sec=0.4,
               background_path=str(bed), background_in_sec=0.75)
    decoded, original, background = _samples(out), _samples(src), _samples(bed)
    assert stream_hash(out, "v") == stream_hash(src, "v")
    for a, b in [(0.05, 0.18), (1.8, 1.95)]:
        assert _correlation(decoded, original, a, b) > 0.75
    for a, b in [(0.3, 0.55), (1.05, 1.65)]:
        assert _correlation(decoded, background, a, b, offset=0.5) > 0.75
        assert abs(_correlation(decoded, original, a, b)) < 0.05
    # During the correction both sources must be audible together.
    assert _correlation(decoded, background, 0.69, 0.81, offset=0.5) > 0.15
    assert _correlation(decoded, _samples(clips / "short.wav"), 0.69, 0.81, offset=-0.65) > 0.75


async def test_voice_selection_rejects_invalid_clip_and_short_background(clips, tmp_path):
    pool = MediaProcessPool()
    src, dest = clips / "原片.mp4", tmp_path / "bad.mp4"
    for options in [
        {"voice_in_sec": 1.0, "voice_out_sec": 0.4},
        {"voice_out_sec": 4},
        {"voice_offset_sec": 1},
        {"voice_speed": 0.4},
        {"voice_speed": float("nan")},
        {"voice_gain_db": 14},
        {"background_path": clips / "short.wav"},
        {"background_path": clips / "long.wav", "background_in_sec": 2.5},
    ]:
        with pytest.raises(NonRetryableTransportError):
            await pool.patch_video_audio_segment(src, clips / "long.wav", dest, start_sec=0.5, end_sec=1.5, **options)
    assert not dest.exists()
