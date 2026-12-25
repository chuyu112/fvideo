"""Offline packaging checks for generated spoken videos, including partial failures."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kernel.models import CapabilityResult, CapabilityType
from transports.media_pool import MediaProcessPool
from workflows.social_post import HASHTAGS, post_path
from workflows.studio_delivery import export_deliverables, publish_original


@pytest.fixture
def delivery(tmp_path):
    job = dict(id="demo", index=12, region="台湾", title="台湾試戴手鐲", duration=6,
               copywriting="試戴翡翠手鐲。", english_copywriting="Try a jade bangle.",
               social_copy="你會選哪一隻？", saved_movie_path="old.mp4")
    provider = tmp_path / "provider.mp4"
    provider.write_bytes(b"clean")
    original = publish_original(provider, tmp_path / "out", job, 1)
    job.update(output_path=str(original), output_paths=[str(original)])
    execute = AsyncMock(return_value=CapabilityResult(provider="offline", data={}))
    ctx = SimpleNamespace(executor=SimpleNamespace(execute=execute), run_id="run", state={"ratio": "9:16"}, budget={})
    return ctx, job, original


@pytest.mark.parametrize("failed", [None, 1, 2])
async def test_each_take_keeps_its_files_even_if_one_render_fails(delivery, monkeypatch, tmp_path, failed):
    ctx, job, original = delivery
    provider = tmp_path / "provider.mp4"
    provider.write_bytes(b"alternative")
    alternative = publish_original(provider, tmp_path / "out", job, 2)
    job["output_paths"].append(str(alternative))
    renders = {}

    async def burn(self, video_path, out_mp4, *, zh_srt, en_srt):
        source = Path(video_path)
        renders[source] = (zh_srt, en_srt)
        if failed and source == (original, alternative)[failed - 1]:
            raise OSError("模拟压制失败")
        Path(out_mp4).write_bytes(b"burned " + source.read_bytes())
        return {"output_path": str(out_mp4), "bilingual": True}

    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)
    note = await export_deliverables(ctx, job, job["output_paths"], None)
    assert ("失败" in note) == bool(failed)
    assert "发布文案" in note and "中英 SRT" in note
    assert set(renders) == {original, alternative}
    assert job["output_path"] == str(original)
    assert job["output_paths"] == [str(original), str(alternative)]
    assert job.get("saved_movie_path") == job["subtitle_tracks"][0].get("saved_movie_path")
    assert [r.args[0].capability for r in ctx.executor.execute.await_args_list] == [CapabilityType.MEDIA_PROCESS] * 2
    for index, (track, content) in enumerate(zip(job["subtitle_tracks"], (b"clean", b"alternative"), strict=True), 1):
        base = "012_台湾_試戴手鐲" + ("" if index == 1 else "_备选02")
        folder = tmp_path / "out" / base
        src = folder / f"{base}_原片_无字幕.mp4"
        movie = folder / f"{base}_成片_中英字幕.mp4"
        zh, en = (folder / f"{base}_{lang}.srt" for lang in ("zh", "en"))
        post = folder / f"{base}_发布文案.txt"
        assert track["video_path"] == str(src) and src.read_bytes() == content
        assert track["subtitle_zh_path"] == str(zh) and track["subtitle_en_path"] == str(en)
        assert renders[src] == (zh.read_text(), en.read_text())
        assert "手鐲" in zh.read_text() and "bangle" in en.read_text()
        assert post_path(src) == post_path(movie) == post
        assert track["social_copy_path"] == str(post) and post.read_text().endswith(HASHTAGS + "\n")
        expected = {src, zh, en, post}
        if index == failed:
            assert not track.get("saved_movie_path") and track["movie_error"] in note
        else:
            assert track["saved_movie_path"] == str(movie) and movie.read_bytes() == b"burned " + content
            expected.add(movie)
        assert set(folder.iterdir()) == expected


@pytest.mark.parametrize("missing", ["zh.srt", "en.srt"])
async def test_no_bilingual_movie_if_either_track_is_missing(delivery, monkeypatch, missing):
    ctx, job, src = delivery
    build = MediaProcessPool.build_subtitle_files

    def omit_track(**kwargs):
        files = build(**kwargs)
        del files[missing]
        return files

    monkeypatch.setattr(MediaProcessPool, "build_subtitle_files", staticmethod(omit_track))
    burn = AsyncMock()
    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)
    note = await export_deliverables(ctx, job, job["output_paths"], None)
    burn.assert_not_called()
    [track] = job["subtitle_tracks"]
    assert track["movie_error"] in note and "中英 SRT" not in note
    assert not track.get("saved_movie_path") and not job.get("saved_movie_path")
    other = "en" if missing == "zh.srt" else "zh"
    assert set(src.parent.iterdir()) == {src, Path(track[f"subtitle_{other}_path"]), post_path(src)}
    assert src.read_bytes() == b"clean" and job["output_path"] == str(src)


async def test_existing_movie_is_neither_overwritten_nor_claimed_as_new(delivery, monkeypatch):
    ctx, job, src = delivery
    movie = src.with_name(src.parent.name + "_成片_中英字幕.mp4")
    movie.write_bytes(b"manual")
    burn = AsyncMock()
    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)
    note = await export_deliverables(ctx, job, job["output_paths"], None)
    burn.assert_not_called()
    assert movie.read_bytes() == b"manual" and src.read_bytes() == b"clean"
    assert not job.get("saved_movie_path") and job["subtitle_tracks"][0]["movie_error"] in note


async def test_finder_layout_uses_one_prefix_for_all_five_files(tmp_path, monkeypatch):
    base = "001_台湾_挑翡翠，专程来试这两只手镯值了"
    provider = tmp_path / "cache.MP4"
    provider.write_bytes(b"clean")
    folder = tmp_path / "deliveries"
    job = dict(id="one", index=1, region="台湾", title="台湾挑翡翠，专程来试这两只手镯值了",
               copywriting="兩隻翡翠手鐲。", english_copywriting="Two jade bangles.", duration=5,
               social_copy="這兩隻手鐲你會選哪一隻？")
    ctx = SimpleNamespace(
        executor=SimpleNamespace(execute=AsyncMock(return_value=CapabilityResult(provider="offline", data={}))),
        run_id="test", state={}, budget={},
    )

    async def burn(self, video, movie, **kwargs):
        Path(movie).write_bytes(b"burned")

    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)
    for suffix in ("", "_v02"):
        src = publish_original(provider, folder, job, 1)
        stem = base + suffix
        assert src.parent == folder / stem
        note = await export_deliverables(ctx, job, [str(src)], None, delivery_root=folder)
        assert "缺少" not in note
        assert set(p.name for p in src.parent.iterdir()) == {
            stem + ending for ending in (
                "_原片_无字幕.mp4", "_成片_中英字幕.mp4", "_发布文案.txt", "_zh.srt", "_en.srt",
            )
        }
    assert not list(folder.glob("*.*"))


def test_simultaneous_deliveries_never_share_a_folder(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    gate = Barrier(6)
    folder = tmp_path / "deliveries"
    first = folder / "008_香港_翡翠"
    first.mkdir(parents=True)

    def publish(n):
        src = tmp_path / f"take{n}.mp4"
        src.write_bytes(str(n).encode())
        gate.wait(timeout=10)
        video = publish_original(src, folder, dict(index=8, region="香港", title="翡翠"), 1)
        assert video.read_bytes() == src.read_bytes()
        assert video.name == video.parent.name + "_原片_无字幕.mp4"
        return video.parent

    with ThreadPoolExecutor(max_workers=6) as pool:
        groups = list(pool.map(publish, range(6)))
    assert set(groups) == {folder / f"008_香港_翡翠_v{n:02d}" for n in range(2, 8)}
    assert not list(first.iterdir())


async def test_folder_failure_never_publishes_in_the_provider_cache(delivery):
    ctx, job, original = delivery
    folder = original.parent.parent
    cache = folder / ".generated"
    cache.mkdir()
    src = cache / "provider.mp4"
    src.write_bytes(b"source")
    job["english_copywriting"] = ""
    note = await export_deliverables(ctx, job, [str(src)], None, delivery_root=folder)
    assert "分文件夹保存失败" in note
    assert list(cache.iterdir()) == [src] and not job["saved_movie_path"]
    ctx.executor.execute.assert_not_awaited()


async def test_absent_translation_reports_missing_files_without_fake_bilingual_copy(delivery):
    ctx, job, src = delivery
    job["english_copywriting"] = ""
    note = await export_deliverables(ctx, job, [str(src)], None, delivery_root=src.parent.parent)
    assert "缺少成片_中英字幕.mp4、en.srt" in note
    assert not list(src.parent.glob("*_en.srt"))
    assert not job["saved_movie_path"] and src.read_bytes() == b"clean"
