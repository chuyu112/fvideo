"""Local clean-master integration tests. All media is synthetic color and optional silent audio."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from transports.base import NonRetryableTransportError
from transports.media_pool import MediaPoolProvider, MediaProcessPool, ffmpeg_fps_mode_args, resolve_media_binary


def _source(path: Path, size: str, audio: str = "", *, sar: str = "1", subtitles: bool = False) -> Path:
    cmd = [
        resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        f"color=c=black:s={size}:r=24000/1001:d=0.5,setsar={sar}",
    ]
    if audio:
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=0.5"])
    if subtitles:
        srt = path.with_suffix(".srt")
        srt.write_text("1\n00:00:00,000 --> 00:00:00,500\nKeep me separate.\n", encoding="utf-8")
        cmd.extend(["-i", str(srt), "-c:s", "mov_text"])
    if audio:
        cmd.extend(["-c:a", audio])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)])
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _streams(path: Path) -> dict:
    out = subprocess.check_output([
        resolve_media_binary("ffprobe"), "-v", "error", "-show_streams", "-of", "json", str(path),
    ])
    return {stream["codec_type"]: stream for stream in json.loads(out)["streams"]}


def _packets(path: Path, selector: str) -> list:
    out = subprocess.check_output([
        resolve_media_binary("ffprobe"), "-v", "error", "-select_streams", selector,
        "-show_packets", "-show_entries", "packet=pts_time,data_hash", "-show_data_hash", "sha256",
        "-of", "json", str(path),
    ])
    return json.loads(out)["packets"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("size", "sar", "audio", "expected"), [
    ("480x854", "1", "aac", (1080, 1920)),
    ("854x480", "1", "pcm_s16le", (1920, 1080)),
    ("1080x1080", "1", "", (1080, 1080)),
    ("720x576", "16/15", "", (1440, 1080)),
    ("300x400", "1", "", (1080, 1440)),
])
async def test_export_clean_master_keeps_source_streams_and_timing(
    tmp_path: Path, size: str, sar: str, audio: str, expected: tuple[int, int],
):
    source = _source(tmp_path / ("原片.mov" if audio == "pcm_s16le" else "原片.mp4"),
                     size, audio, sar=sar, subtitles=audio == "aac")
    original = source.read_bytes()
    out = tmp_path / "独立底片" / "clean.mp4"
    provider = MediaPoolProvider(max_workers=1)
    result = await provider.invoke(CapabilityRequest(
        capability=CapabilityType.MEDIA_PROCESS, run_id="master", node_name="export",
        payload={"operation": "export_clean_master", "file_path": str(source), "output_path": str(out)},
    ))
    assert result.artifact_uri == result.data["output_path"] == str(out)
    assert source.read_bytes() == original
    assert list(out.parent.iterdir()) == [out]
    assert (result.data["width"], result.data["height"]) == expected
    assert result.data["audio_copied"] is (audio == "aac")
    assert result.data["video_copied"] is (size == "1080x1080")
    assert result.data["has_audio"] is bool(audio)
    before, after = _streams(source), _streams(out)
    assert set(after) == ({"video", "audio"} if audio else {"video"})
    video = after["video"]
    assert (video["width"], video["height"]) == expected
    assert video["codec_name"] == "h264" and video["pix_fmt"] == "yuv420p"
    assert video["sample_aspect_ratio"] == "1:1"
    assert video["avg_frame_rate"] == before["video"]["avg_frame_rate"] == "24000/1001"
    assert video["nb_frames"] == before["video"]["nb_frames"]
    assert float(video["duration"]) == pytest.approx(float(before["video"]["duration"]), abs=0.001)
    if audio:
        assert after["audio"]["codec_name"] == "aac"
        assert float(after["audio"]["duration"]) == pytest.approx(float(before["audio"]["duration"]), abs=0.03)
    if result.data["video_copied"]:
        assert _packets(source, "v") == _packets(out, "v")
    if result.data["audio_copied"]:
        assert _packets(source, "a") == _packets(out, "a")
        assert "subtitle" in before and "Keep me separate." in source.with_suffix(".srt").read_text()
        # The source has black pixels and a subtitle track. Verify the text was not burned in.
        pixels = subprocess.check_output([
            resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-i", str(out),
            "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ])
        assert max(pixels) < 5
    contents = out.read_bytes()
    assert contents.index(b"moov") < contents.index(b"mdat")


@pytest.mark.asyncio
async def test_variable_frame_times_and_audio_offset_survive_rotation(tmp_path: Path):
    ffmpeg = [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error"]
    plain, rotated, out = (tmp_path / name for name in ("raw.mp4", "rotated.mp4", "clean.mp4"))
    subprocess.run([
        *ffmpeg, "-f", "lavfi", "-i", "color=c=black:s=320x180:r=24:d=0.8",
        "-itsoffset", "0.15", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=0.7",
        "-vf", "select='not(eq(mod(n,5),0))'", *ffmpeg_fps_mode_args("vfr"), "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-c:a", "aac", str(plain),
    ], check=True, capture_output=True)
    if b"-display_rotation" in subprocess.check_output([*ffmpeg, "-h", "full"]):
        rotation = ["-display_rotation:v:0", "90", "-i", str(plain)]
    else:
        rotation = ["-i", str(plain), "-metadata:s:v:0", "rotate=90"]
    subprocess.run([*ffmpeg, "-copyts", *rotation, "-c", "copy", str(rotated)], check=True, capture_output=True)
    assert abs((await MediaProcessPool().probe(rotated))["rotation"]) == 90
    master = await MediaProcessPool().export_clean_master(rotated, out)
    assert (master["width"], master["height"]) == (1080, 1920)
    for stream in ("a", "v"):
        pts = sorted(float(p["pts_time"]) for p in _packets(rotated, stream))
        copied = sorted(float(p["pts_time"]) for p in _packets(out, stream))
        assert copied == pytest.approx(pts, abs=0.001)


@pytest.mark.parametrize(("ratio", "expected"), [
    ("480:854", (1080, 1920)), ("854:480", (1920, 1080)), ("4:5", (1080, 1350)),
    ("21:9", (2520, 1080)), ("7:5", (1512, 1080)), ("9:10", (1080, 1200)),
])
def test_clean_master_and_subtitles_share_canvas(ratio: str, expected: tuple[int, int]):
    w, h = map(int, ratio.split(":"))
    assert MediaProcessPool._scale_1080p({"width": w, "height": h})[:2] == expected
    ass = MediaProcessPool.build_subtitle_files(
        region="香港", zh_text="试戴。", duration=3, ratio=ratio,
    )["subtitles.ass"]
    assert f"PlayResX: {expected[0]}\nPlayResY: {expected[1]}" in ass


@pytest.mark.asyncio
async def test_clean_master_rejects_source_aliases_and_preserves_target_on_validation_error(
    tmp_path: Path, monkeypatch,
):
    pool = MediaProcessPool()
    source = _source(tmp_path / "source.mp4", "180x320")
    original = source.read_bytes()
    link = tmp_path / "alias.mp4"
    link.symlink_to(source)
    hard = tmp_path / "hard.mp4"
    hard.hardlink_to(source)
    for alias in (source, link, hard):
        with pytest.raises(NonRetryableTransportError, match="不能覆盖原片"):
            await pool.export_clean_master(source, alias)

    target = tmp_path / "master.mp4"
    target.write_bytes(b"previous")
    real_probe = pool.probe

    async def incorrect_probe(path):
        meta = await real_probe(path)
        if path != source:
            meta["has_subtitles"] = True
        return meta

    monkeypatch.setattr(pool, "probe", incorrect_probe)
    with pytest.raises(NonRetryableTransportError, match="校验"):
        await pool.export_clean_master(source, target)
    assert source.read_bytes() == original and target.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".fvideo-master-*"))


@pytest.mark.asyncio
async def test_cancellation_reaps_real_encoder_before_cleaning_temp_dir(tmp_path: Path, monkeypatch):
    source = _source(tmp_path / "source.mp4", "180x320")
    target = tmp_path / "target.mp4"
    pool = MediaProcessPool(max_workers=1)
    real_exec = asyncio.create_subprocess_exec
    started = asyncio.Event()
    encoder = None

    async def capture_process(*cmd, **kwargs):
        nonlocal encoder
        if cmd[0] == resolve_media_binary("ffmpeg"):
            i = cmd.index("-i")
            encoder = await real_exec(*cmd[:i], "-re", "-stream_loop", "-1", *cmd[i:], **kwargs)
            started.set()
            return encoder
        return await real_exec(*cmd, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture_process)
    task = asyncio.create_task(pool.export_clean_master(source, target))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert encoder.returncode is not None and pool.active_workers == 0
    finally:
        if encoder and encoder.returncode is None:
            encoder.kill()
            await encoder.wait()
    assert source.exists() and not target.exists() and not list(tmp_path.glob(".fvideo-master-*"))


@pytest.mark.asyncio
async def test_manual_export_button_prevents_duplicate_transcoding_and_keeps_originals(tmp_path):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kernel.store import StateStore
    from server.studio_api import build_studio_router

    src = _source(tmp_path / "source.mp4", "480x854")
    src_bytes = src.read_bytes()
    store = StateStore(tmp_path / "studio.db")
    await store.init()
    job = dict(id="draft", status="done", region="台湾", output_path=str(src), source_video_paths=[str(src)])
    await store.create_run("shihuaji", "produce_videos", {"jobs": [job]}, run_id="manual", planned_only=True)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store)
    app.include_router(build_studio_router())
    url = "/api/v1/studio/batches/manual/jobs/draft/clean-master"
    with TestClient(app) as client:
        assert client.get("/api/v1/studio/batches/manual").status_code == 200
        assert not list(tmp_path.glob("*1080p*"))
        # Keep an unrelated file, even if the suggested filename already exists.
        collision = tmp_path / "source_1080p.mp4"
        collision.write_bytes(b"unrelated")
        first = client.post(url, json={})
        assert first.status_code == 200, first.text
        data = first.json()
        out = Path(data["paths"][0])
        assert not data["cached"] and out != src and collision.read_bytes() == b"unrelated"
        assert data["batch"]["jobs"][0]["clean_master_path"] == str(out)
        video = _streams(out)["video"]
        assert (video["width"], video["height"]) == (1080,1920)
        assert src.read_bytes() == src_bytes
        stamp = out.stat().st_mtime_ns
        second = client.post(url, json={}).json()
        assert second["cached"] and out.stat().st_mtime_ns == stamp
        out.unlink()
        assert not client.post(url, json={}).json()["cached"]
        src.rename(tmp_path / "removed.mp4")
        assert client.post(url, json={}).status_code == 409


@pytest.mark.asyncio
async def test_master_uses_each_original_delivery_not_edit_or_cache(tmp_path, monkeypatch):
    from kernel.store import StateStore
    from server.studio_master import save_clean_master

    store = StateStore(tmp_path / "studio.db")
    await store.init()
    generated = tmp_path / "runs" / "job" / "generated"
    outputs = tmp_path / "outputs" / "job"
    generated.mkdir(parents=True)
    sources, deliveries = [], []
    for n in (1, 2):
        source = generated / f"src{n}.mp4"
        source.write_bytes(f"raw {n}".encode())
        sources.append(str(source))
        stem = f"版本{n}_原片_无字幕"
        folder = outputs / stem
        folder.mkdir(parents=True)
        delivery = folder / f"{stem}.mp4"
        delivery.write_bytes(b"normalised")
        deliveries.append(str(delivery))
        for ending in ("_zh.srt", "_en.srt", "_发布文案.txt"):
            sibling = folder / f"{stem}{ending}"
            if n == 2 and ending == "_en.srt":
                sibling.symlink_to(Path(deliveries[0]).with_name("版本1_原片_无字幕_en.srt"))
            else:
                sibling.write_text(f"{n} {ending}")
    edited = outputs / "edited.mp4"
    edited.write_bytes(b"unrelated")
    edited.with_name("edited_zh.srt").write_text("unrelated")
    reserved = outputs / "001_版本1_1080P_无字幕"
    reserved.mkdir()
    other = reserved / "unrelated"
    other.write_bytes(b"keep")
    job = dict(id="job", status="done", output_path=str(edited), source_video_paths=sources,
               output_paths=deliveries, subtitle_zh_path=str(edited.with_name("edited_zh.srt")))
    await store.create_run("shihuaji", "produce_videos", {"jobs": [job], "outputs_dir": str(outputs)},
                           run_id="master", planned_only=True)
    calls = []

    async def render(self, source, target):
        calls.append(source)
        target.write_bytes(source.read_bytes())

    monkeypatch.setattr(MediaProcessPool, "export_clean_master", render)
    _, paths, cached = await save_clean_master(store, "master", "job")
    assert not cached and len(paths) == 2 and len(calls) == 2
    assert set(generated.iterdir()) == {Path(p) for p in sources}
    assert other.read_bytes() == b"keep"
    for n, path in enumerate(map(Path, paths), 1):
        assert path.name.endswith("_1080P_无字幕.mp4")
        assert path.parent == outputs / path.stem and path.parent != reserved
        assert path.read_bytes() == f"raw {n}".encode()
        assert len(list(path.parent.iterdir())) == (4 if n == 1 else 3)
        for ending in ("_zh.srt", "_en.srt", "_发布文案.txt"):
            companion = path.with_name(path.stem + ending)
            if n == 2 and ending == "_en.srt":
                assert not companion.exists()
            else:
                assert companion.read_text() == f"{n} {ending}"
    _, same, cached = await save_clean_master(store, "master", "job")
    assert cached and same == paths
    old = Path(paths[0])
    post = Path(deliveries[0]).with_name("版本1_原片_无字幕_发布文案.txt")
    post.write_text("原片文案手动修订")
    _, changed, cached = await save_clean_master(store, "master", "job")
    updated = Path(changed[0])
    assert not cached and len(calls) == 2 and changed[1] == paths[1]
    assert updated.parent != old.parent
    assert updated.with_name(updated.stem + "_发布文案.txt").read_text() == post.read_text()
    assert old.with_name(old.stem + "_发布文案.txt").read_text() == "1 _发布文案.txt"
    updated.with_name(updated.stem + "_zh.srt").unlink()
    _, repaired, cached = await save_clean_master(store, "master", "job")
    fixed = Path(repaired[0])
    assert not cached and len(calls) == 2 and repaired[1] == paths[1]
    assert fixed.with_name(fixed.stem + "_zh.srt").read_text() == "1 _zh.srt"


@pytest.mark.asyncio
async def test_master_source_changes_roll_back_all_new_folders(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from kernel.store import StateStore
    from server.studio_master import save_clean_master

    store = StateStore(tmp_path / "studio.db")
    await store.init()
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    sources = [outputs / f"src{i}.mp4" for i in range(2)]
    for src in sources:
        src.write_bytes(b"video")
        src.with_name(src.stem + "_zh.srt").write_text("字幕")
    before = set(outputs.iterdir())
    job = dict(id="job", status="done", source_video_paths=list(map(str, sources)))
    await store.create_run("shihuaji", "produce_videos", {"jobs": [job]}, run_id="master", planned_only=True)

    async def render(self, source, target):
        target.write_bytes(source.read_bytes())
        if source == sources[-1]:
            sources[0].with_name("src0_zh.srt").write_text("字幕已被修改")

    monkeypatch.setattr(MediaProcessPool, "export_clean_master", render)
    with pytest.raises(HTTPException) as err:
        await save_clean_master(store, "master", "job")
    assert err.value.status_code == 409
    assert set(outputs.iterdir()) == before
    assert (await store.get_run("master"))["state"]["jobs"] == [job]
