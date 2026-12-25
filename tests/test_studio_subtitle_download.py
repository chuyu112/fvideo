from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.models import CapabilityResult, CapabilityType
from server.studio_api import _prompt_preview, build_studio_router
from transports.media_pool import MediaProcessPool
from workflows.studio_delivery import export_deliverables
from workflows.studio_subtitles import download_subtitles, prepare_subtitles


def example() -> dict:
    return dict(
        id="job", region="臺灣", duration=7, status="planned",
        title="臺灣試戴手鐲", copywriting="这只手镯很透亮。", english_copywriting="This bangle is translucent.",
        video_prompt="镜头 1（0–2 秒）：门外。\n无台词\n镜头 2（2–6 秒）：手鐲。\n花花同步对白：「這隻手鐲很透亮。」",
    )


URL = "/api/v1/studio/batches/batch/jobs/job/subtitles"


@pytest.fixture()
def api():
    job = example()
    state = {"ratio": "9:16", "jobs": [job]}
    prepare_subtitles(job, state)
    rec = {"workflow": "shihuaji", "state": state}
    store = SimpleNamespace(get_run=AsyncMock(return_value=rec))
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store)
    app.include_router(build_studio_router())
    with TestClient(app) as client:
        yield client, job, rec


def test_plan_and_legacy_download_do_not_mutate_jobs_or_need_a_render(api):
    client, job, rec = api
    preview = _prompt_preview(job, rec["state"])
    assert preview["title"] == job["title"] and preview["video_prompt"] == job["video_prompt"]
    assert "手鐲" in preview["subtitle_copywriting"] and "draft_subtitles" not in preview
    before = deepcopy(rec)
    response = client.get(URL)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["timing"] == "estimated" and result["files"] == job["draft_subtitles"]["files"]
    assert "00:00:02,000 --> 00:00:06,000" in result["files"]["zh.srt"]
    ass = result["files"]["subtitles.ass"]
    assert "這隻手鐲" in ass and "PlayResX: 1080" in ass
    assert ass.index("This bangle") < ass.index("這隻手鐲")
    assert r"\pos(540,1390)" in ass and r"\pos(540,1520)" in ass
    assert rec == before
    job.pop("draft_subtitles")
    assert client.get(URL).json() == result
    job["english_copywriting"] = ""
    assert "en.srt" not in client.get(URL).json()["files"]


def test_edited_download_honors_options_and_invalidates_stale_track(api, tmp_path):
    client, job, rec = api
    job.update(region="香港", output_path=str(tmp_path / "demo.mp4"), status="done")
    for lang, body in (("zh", "这只手镯很透亮。"), ("en", "Existing translation.")):
        path = tmp_path / f"demo_{lang}.srt"
        path.write_text(f"1\n00:00:00,750 --> 00:00:05,000\n{body}\n", encoding="utf-8")
        job[f"subtitle_{lang}_path"] = str(path)
    assert client.get(URL).json()["timing"] == "saved"
    job["subtitle_timing_source"] = "asr_aligned"
    before = deepcopy(rec)
    data = client.post(URL, json={"subtitle_text": "這隻手鐲很透亮。", "bilingual": False, "zh_script": "zh_hans",
                                  "zh_y_pos": -320, "en_y_pos": -650, "font_size": 14, "en_font_size": 11}).json()
    assert data["timing"] == "aligned"
    ass = data["files"]["subtitles.ass"]
    assert "0:00:00.75" in ass and r"\pos(540,1280)" in ass and "手鐲" in ass
    assert "Style: Secondary," not in ass and "Existing translation" in data["files"]["en.srt"]
    edit = client.post(URL, json={"subtitle_text": "喺香港拣手镯。", "english_subtitle_text": "Try it here."}).json()
    assert edit["timing"] == "estimated" and "喺香港揀手鐲" in edit["files"]["zh.srt"]
    assert "Try it here" in edit["files"]["en.srt"] and "Existing translation" not in edit["files"]["subtitles.ass"]
    assert rec == before
    job["subtitle_timing_source"] = "proportional"
    assert client.get(URL).json()["timing"] == "estimated"


def test_rebuild_old_caption_cache_without_touching_copy_or_prompt(api):
    client, job, rec = api
    job["draft_subtitles"] = {"key": "old", "files": {"zh.srt": "保留了标点。"}}
    before = deepcopy(rec)
    files = client.get(URL).json()["files"]
    assert files["zh.srt"].endswith("這隻手鐲很透亮\n")
    assert files["en.srt"].endswith("This bangle is translucent\n")
    assert "這隻手鐲很透亮\n" in files["subtitles.ass"]
    assert rec == before


def test_missing_or_invalid_subtitles(api, tmp_path):
    client, job, rec = api
    assert client.get(URL.replace("/job/", "/missing/")).status_code == 404
    assert client.post(URL, json={"font_size": 100}).status_code == 422
    job.update(copywriting="", video_prompt="")
    assert client.get(URL).status_code == 422
    rec["workflow"] = "other"
    assert client.get(URL).status_code == 404


@pytest.mark.asyncio
async def test_legacy_delivery_burns_separate_copies_using_each_candidates_own_timing(tmp_path: Path, monkeypatch):
    job = example()
    sources = [tmp_path / f"candidate{i}.mp4" for i in range(2)]
    for src in sources:
        src.write_bytes(b"source")
    job["output_path"] = str(sources[0])
    calls = []
    burned = {}

    async def burn(self, video_path, out_mp4, *, zh_srt, en_srt):
        burned[Path(video_path)] = (zh_srt, en_srt)
        Path(out_mp4).write_bytes(b"burned " + Path(video_path).name.encode())
        return {"output_path": str(out_mp4), "bilingual": True}

    monkeypatch.setattr(MediaProcessPool, "burn_bilingual_srt", burn)

    async def execute(req, budget):
        assert req.capability == CapabilityType.MEDIA_PROCESS
        payload = req.payload
        calls.append(payload["operation"])
        src = Path(payload["file_path"])
        assert payload["operation"] == "export_bilingual_srt"
        assert payload["asr_result"] == ({"segments": []} if src == sources[0] else None)
        second = 1 if src == sources[0] else 3
        for lang, body in (("zh", "这只手镯很透亮。"), ("en", "A bright bangle.")):
            Path(payload[f"{lang}_srt_path"]).write_text(
                f"1\n00:00:0{second},250 --> 00:00:06,500\n{body}\n", encoding="utf-8",
            )
        return CapabilityResult(provider="offline", data={"timing_source": "asr_aligned"})

    ctx = SimpleNamespace(executor=SimpleNamespace(execute=execute), run_id="run", state={"ratio": "9:16"}, budget={})
    note = await export_deliverables(ctx, job, [str(p) for p in sources], {"segments": []})
    assert calls == ["export_bilingual_srt"] * 2
    assert all(src.read_bytes() == b"source" for src in sources)
    assert job["output_path"] == str(sources[0]) and set(burned) == set(sources)
    assert job["saved_movie_path"] == job["subtitle_tracks"][0]["saved_movie_path"]
    assert not job["clean_master_paths"] and not job["clean_master_path"]
    assert not list(tmp_path.glob("*1080p.mp4"))
    for track, sec in zip(job["subtitle_tracks"], (1, 3), strict=True):
        zh = Path(track["subtitle_zh_path"]).read_text()
        en = Path(track["subtitle_en_path"]).read_text()
        assert zh.splitlines()[1] == en.splitlines()[1] == f"00:00:0{sec},250 --> 00:00:06,500"
        assert zh.endswith("這隻手鐲很透亮\n") and en.endswith("A bright bangle\n")
        source = Path(track["video_path"])
        assert burned[source] == (zh, en)
        assert track["social_copy_path"] == str(tmp_path / f"{source.stem}_发布文案.txt")
        movie = tmp_path / f"{source.stem}_成片_中英字幕.mp4"
        assert track["saved_movie_path"] == str(movie)
        assert movie.read_bytes() == b"burned " + source.name.encode()
        assert set(tmp_path.glob(f"{source.stem}*.srt")) == {
            tmp_path / f"{source.stem}_zh.srt", tmp_path / f"{source.stem}_en.srt",
        }
        assert "A bright bangle" not in zh and "手鐲" not in en
    assert "中英 SRT" in note and "ASS" not in note
    assert not job.get("subtitle_ass_path") and not list(tmp_path.glob("*.ass"))
    assert download_subtitles(job, ctx.state)["files"]["zh.srt"] == Path(job["subtitle_zh_path"]).read_text()


def test_reopening_manually_corrected_srt_keeps_its_own_timeline(api, tmp_path):
    client, job, _ = api
    job.update(output_path=str(tmp_path / "video.mp4"), subtitle_timing_source="saved")
    lines = {"zh": "上手試戴", "en": "Try it on."}
    for lang, text in lines.items():
        path = tmp_path / f"{lang}.srt"
        path.write_text(f"1\n00:00:03,240 --> 00:00:04,840\n{text}\n", encoding="utf-8")
        job[f"subtitle_{lang}_path"] = str(path)
    data = client.post(URL, json={"subtitle_text": lines["zh"], "english_subtitle_text": lines["en"]}).json()
    assert data["timing"] == "saved"
    for lang, text in lines.items():
        assert f"00:00:03,240 --> 00:00:04,840\n{text.rstrip('.')}\n" in data["files"][lang + ".srt"]


@pytest.mark.parametrize(("region", "line"), [
    ("台湾", "台灣的妳戴着很踏實"),
    ("香港", "我喺香港揀咗呢隻手鐲妳睇吓"),
])
def test_native_dialogue_is_unchanged_in_preview_and_export(region, line):
    from server.studio_api import sync_prompt_voiceover_inplace

    heading = "【逐镜分镜】\n镜头 1（0–5 秒）：镜头推近柜台。\n花花画外音："
    original = heading + f"「{line}」\n镜头 2（5–6 秒）：闭唇定格。\n无台词"
    job = dict(region=region, copywriting=line, video_prompt=original, duration=6, status="planned")
    preview = _prompt_preview(job, {})
    assert preview["copywriting"] == preview["subtitle_copywriting"] == line
    assert preview["video_prompt"] == original
    assert line in download_subtitles(job, {})["files"]["zh.srt"]
    edited = line + "再看一次"
    updated, ok = sync_prompt_voiceover_inplace(original, job, dict(job, copywriting=edited))
    assert ok and heading in updated and f"「{edited}」" in updated


def test_script_only_correction_updates_spoken_line_without_touching_instructions():
    from server.studio_api import sync_prompt_voiceover_inplace

    old, new = "台湾柜台就几件没法比", "台灣櫃檯就幾件沒法比"
    prompt = f"画面：镜头推近柜台。\n花花旁白：「{old}」"
    updated, ok = sync_prompt_voiceover_inplace(prompt, {"copywriting": old}, {"copywriting": new})
    assert ok and updated == prompt.replace(old, new)
