from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from transports.media_pool import MediaProcessPool
from workflows.delivery_names import delivery_base, version_stem
from workflows.social_post import HASHTAGS, post_path, render_post, write_post
from workflows.studio_delivery import export_deliverables, publish_original


def test_post_is_separate_from_spoken_copy_and_has_only_the_requested_tags(tmp_path):
    job = dict(region="台湾", copywriting="我選了手鐲！", social_copy="发布文案：你會選哪一隻？\n#翡翠 #翡翠 #私藏")
    video = tmp_path / "一.mp4"
    path = write_post(video, job, "1\n00:00:00,000 --> 00:00:01,000\n我选了手镯\n")
    assert path.read_text() == f"你會選哪一隻？\n\n{HASHTAGS}\n"
    assert job["copywriting"] == "我選了手鐲！"
    path.write_text("手動更新")
    with pytest.raises(FileExistsError):
        write_post(video, job)
    assert path.read_text() == "手動更新"


def test_new_caption_content_does_not_reuse_an_outdated_post():
    job = dict(region="台湾", copywriting="一隻手鐲", social_copy="這隻手鐲戴上好看嗎？")
    text = render_post(job, "1\n00:00:00,000 --> 00:00:01,000\n挑翡翠吊墜\n")
    body, tags = text.strip().rsplit("\n", 1)
    assert "手鐲" not in body and "吊墜" in body
    assert tags == HASHTAGS


def test_hashtags_match_actual_region_instead_of_hardcoded_taiwan():
    sg = render_post(dict(region="新加坡", copywriting="新加坡挑翡翠手镯，自然光下看底子。"))
    assert sg.strip().endswith("#翡翠 #新加坡 #翡翠手镯 #翡翠吊坠 #翡翠珠宝")
    assert "#台湾" not in sg

    us = render_post(dict(region="美国", copywriting="美国晚宴挑翡翠手镯，显白又衬肤色。"))
    assert us.strip().endswith("#翡翠 #美国 #翡翠手镯 #翡翠吊坠 #翡翠珠宝")
    assert "#台湾" not in us

    hk = render_post(dict(region="香港", copywriting="香港姊妹挑翡翠吊墜。"))
    assert hk.strip().endswith("#翡翠 #香港 #翡翠手镯 #翡翠吊坠 #翡翠珠宝")
    assert "#台湾" not in hk

    tvc = render_post(dict(region="TVC", video_prompt="｜LOOK 1｜极简黑裙 × 帝王绿｜"))
    assert tvc.strip().endswith("#翡翠 #翡翠手镯 #翡翠吊坠 #翡翠珠宝")
    assert "#台湾" not in tvc


async def test_independent_takes_with_captions_disabled_do_not_need_a_provider(tmp_path, monkeypatch):
    burn = AsyncMock(side_effect=AssertionError("captions disabled"))
    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)
    job = dict(index=12, region="台湾", title="選一隻/試試", id="01",
               copywriting="試戴手鐲", social_copy="妳會選哪一隻？", saved_movie_path="old.mp4")
    original = tmp_path / "provider.mp4"
    original.write_bytes(b"source")
    paths = [publish_original(original, tmp_path / "out", job, index) for index in (1, 2)]
    note = await export_deliverables(SimpleNamespace(), job, [str(p) for p in paths], None, captions=False)
    burn.assert_not_called()
    assert not job.get("saved_movie_path") and not any(t.get("saved_movie_path") for t in job["subtitle_tracks"])
    assert "发布文案" in note and paths[0].parent != paths[1].parent
    assert paths[0].stem == "012_台湾_選一隻_試試_原片_无字幕"
    assert paths[1].stem == "012_台湾_選一隻_試試_备选02_原片_无字幕"
    for video, track in zip(paths, job["subtitle_tracks"], strict=True):
        assert video.read_bytes() == original.read_bytes()
        assert video.stem == video.parent.name + "_原片_无字幕"
        post = video.parent / (video.parent.name + "_发布文案.txt")
        assert track["social_copy_path"] == str(post) and post_path(video) == post
        assert set(video.parent.iterdir()) == {video, post}
        assert post.read_text().strip().endswith(HASHTAGS)


def test_keep_task_number_across_versions_and_do_not_reuse_existing_folder(tmp_path):
    job = dict(index=7, title="台湾清透手镯", region="台湾")
    assert delivery_base(job) == "007_台湾_清透手镯"
    original = tmp_path / "007_台湾_清透手镯_原片_无字幕.mp4"
    job["index"] = 6
    base = delivery_base(job, original)
    assert version_stem(tmp_path, base, "成片_中英字幕") == "007_台湾_清透手镯_成片_中英字幕"
    (tmp_path / "007_台湾_清透手镯_成片_中英字幕").mkdir()
    assert version_stem(tmp_path, base, "成片_中英字幕") == "007_台湾_清透手镯_v02_成片_中英字幕"


def test_repeated_publication_versions_the_folder_and_original_together(tmp_path):
    provider = tmp_path / "source.mp4"
    job = dict(index=12, region="台湾", title="清透手镯")
    folder = tmp_path / "out"
    provider.write_bytes(b"first")
    first = publish_original(provider, folder, job, 2)
    provider.write_bytes(b"next")
    second = publish_original(provider, folder, job, 2)
    for path, version in ((first, ""), (second, "_v02")):
        base = "012_台湾_清透手镯_备选02" + version
        assert path == folder / base / f"{base}_原片_无字幕.mp4"
    assert first.read_bytes() == b"first" and second.read_bytes() == b"next"
