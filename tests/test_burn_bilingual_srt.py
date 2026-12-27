"""Offline checks using black frames, silent AAC and two independent subtitle clocks."""

import subprocess
from pathlib import Path

import pytest

from transports.base import NonRetryableTransportError
from transports.media_pool import MediaProcessPool, resolve_media_binary

ZH = "1\n00:00:00,250 --> 00:00:01,200\n翡翠手镯\n"
EN = (
    "1\n00:00:00,700 --> 00:00:01,400\nJADE\n\n"
    "2\n00:00:01,400 --> 00:00:01,800\nJADE JADE JADE JADE JADE JADE JADE JADE JADE JADE\n"
)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    src = tmp_path / "001_原片_无字幕.mp4"
    subprocess.run([
        resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error",
        "-f", "lavfi", "-i", "color=c=black:s=360x640:r=24000/1001:d=2",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
    ], check=True, capture_output=True)
    return src


def _text_bands(path: Path, time: float) -> list[tuple[int, int]]:
    pixels = subprocess.check_output([
        resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-ss", str(time), "-i", str(path),
        "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ])
    assert len(pixels) == 360 * 640
    bands = []
    for y in range(640):
        if max(pixels[y * 360:(y + 1) * 360]) > 100:
            if not bands or y > bands[-1][1] + 2:
                bands.append((y, y))
            else:
                bands[-1] = (bands[-1][0], y)
    return bands


async def test_real_hard_subtitles_keep_independent_timing_and_fixed_english_size(source: Path):
    pool = MediaProcessPool(max_workers=1)
    original = source.read_bytes()
    out = source.parent / "成片's" / "001_成片_中英字幕.mp4"
    response = await pool.burn_bilingual_srt(source, out, zh_srt=ZH, en_srt=EN)
    assert response["output_path"] == response["probe"]["path"] == str(out)
    assert source.read_bytes() == original and list(out.parent.iterdir()) == [out]
    before, after = await pool.probe(source), response["probe"]
    for field in ("width", "height", "video_frame_rate", "video_frames", "audio_codec", "audio_channels"):
        assert after[field] == before[field]
    assert not after["has_subtitles"]
    assert not _text_bands(out, 0.05) and not _text_bands(out, 1.9)
    [chinese] = _text_bands(out, 0.45)
    [english] = _text_bands(out, 1.25)
    assert chinese[1] < english[0]
    assert _text_bands(out, 0.9) == [chinese, english]
    wrapped = _text_bands(out, 1.6)
    assert len(wrapped) >= 2
    assert all(abs((b - a) - (english[1] - english[0])) <= 1 for a, b in wrapped)


async def test_empty_or_unrenderable_tracks_cannot_publish_or_overwrite(source: Path):
    pool = MediaProcessPool()
    out = source.with_name("target.mp4")
    for zh, en in [
        ("", EN), (ZH, ""), (ZH, "malformed"), (ZH.replace("翡翠手镯", "。？！"), EN),
        (ZH, "1\n00:00:05,000 --> 00:00:06,000\nJADE"),
        ("1\n00:00:00,010 --> 00:00:00,020\n玉", EN),  # falls between two frames
    ]:
        with pytest.raises(NonRetryableTransportError):
            await pool.burn_bilingual_srt(source, out, zh_srt=zh, en_srt=en)
        assert not out.exists()
    out.write_bytes(b"previous export")
    with pytest.raises(NonRetryableTransportError):
        await pool.burn_bilingual_srt(source, out, zh_srt=ZH, en_srt=EN)
    assert out.read_bytes() == b"previous export"


async def test_new_delivery_remuxes_mov_and_burns_both_real_tracks(source, tmp_path):
    from types import SimpleNamespace

    from workflows.studio_delivery import export_deliverables, publish_original

    mov = tmp_path / "input.mov"
    subprocess.run([resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-i", str(source),
                    "-c", "copy", str(mov)], check=True)
    source_bytes = mov.read_bytes()
    folder = tmp_path / "outputs"
    job = dict(index=1, region="台湾", title="挑翡翠", id="local", duration=2,
               copywriting="翡翠手镯", english_copywriting="JADE", social_copy="你會選哪一隻翡翠手鐲？")

    async def execute(request, budget):
        assert request.payload["operation"] == "export_bilingual_srt"
        Path(request.payload["zh_srt_path"]).write_text(ZH)
        Path(request.payload["en_srt_path"]).write_text(EN)
        return SimpleNamespace(data={"timing_source": "asr_aligned"})

    ctx = SimpleNamespace(run_id="offline", state={}, executor=SimpleNamespace(execute=execute), budget={})
    src = publish_original(mov, folder, job, 1)
    note = await export_deliverables(ctx, job, [str(src)], None, delivery_root=folder)
    assert "缺少" not in note and "失败" not in note
    assert mov.read_bytes() == source_bytes and src.suffix == ".mp4"
    assert src.read_bytes()[4:12] != source_bytes[4:12]
    assert len(list(src.parent.iterdir())) == 5
    assert _text_bands(src, 1.0) == []
    assert len(_text_bands(Path(job["saved_movie_path"]), 1.0)) >= 2


async def test_repair_from_cache_creates_five_files_and_visible_captions(source, tmp_path):
    from workflows.studio_delivery import repair_deliverables

    folder = tmp_path / "delivery"
    original = source.read_bytes()
    job = dict(index=1, region="台湾", title="挑翡翠", id="local", duration=2, status="done",
               copywriting="翡翠手镯", english_copywriting="JADE", social_copy="你會選哪一隻翡翠手鐲？",
               output_path=str(source), output_paths=[str(source)],
               subtitle_tracks=[{"video_path": str(source), "delivery_error": "分文件夹保存失败"}])
    await repair_deliverables(job, {"outputs_dir": str(folder)})
    assert job["delivery_status"] == "complete"
    raw, movie = Path(job["output_path"]), Path(job["saved_movie_path"])
    assert raw.read_bytes() == source.read_bytes() == original
    assert len(list(raw.parent.iterdir())) == 5
    assert not _text_bands(raw, 1)
    assert len(_text_bands(movie, 1)) >= 2
