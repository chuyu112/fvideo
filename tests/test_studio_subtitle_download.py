from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.models import CapabilityResult, CapabilityType
from server.studio_api import _prompt_preview, build_studio_router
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
    assert preview["title"] == "台湾试戴手镯" and "手鐲" not in preview["video_prompt"]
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


def test_missing_or_invalid_subtitles(api, tmp_path):
    client, job, rec = api
    assert client.get(URL.replace("/job/", "/missing/")).status_code == 404
    assert client.post(URL, json={"font_size": 100}).status_code == 422
    job.update(copywriting="", video_prompt="")
    assert client.get(URL).status_code == 422
    rec["workflow"] = "other"
    assert client.get(URL).status_code == 404


@pytest.mark.asyncio
async def test_delivery_all_candidates_each_keep_their_own_timing_and_no_burn(tmp_path: Path):
    job = example()
    sources = [tmp_path / f"candidate{i}.mp4" for i in range(2)]
    for src in sources:
        src.write_bytes(b"source")
    job["output_path"] = str(sources[0])
    calls = []

    async def execute(req, budget):
        assert req.capability == CapabilityType.MEDIA_PROCESS
        payload = req.payload
        calls.append(payload["operation"])
        src = Path(payload["file_path"])
        if payload["operation"] == "export_clean_master":
            if src == sources[1]:
                raise OSError("local encoding failure")
            Path(payload["output_path"]).write_bytes(b"master")
            return CapabilityResult(provider="offline", data={"output_path": payload["output_path"]})
        assert payload["operation"] == "export_bilingual_srt"
        assert payload["asr_result"] == ({"segments": []} if src == sources[0] else None)
        second = 1 if src == sources[0] else 3
        for lang, body in (("zh", "这只手镯很透亮。"), ("en", "A bright bangle.")):
            Path(payload[f"{lang}_srt_path"]).write_text(
                f"1\n00:00:0{second},250 --> 00:00:06,500\n{body}\n", encoding="utf-8",
            )
        return CapabilityResult(provider="offline", data={"timing_source": "asr_aligned"})

    ctx = SimpleNamespace(executor=SimpleNamespace(execute=execute), run_id="run", state={"ratio": "9:16"}, budget={})
    await export_deliverables(ctx, job, [str(p) for p in sources], {"segments": []})
    assert calls == ["export_clean_master", "export_bilingual_srt"] * 2
    assert all(src.read_bytes() == b"source" for src in sources)
    assert job["clean_master_paths"] == [job["clean_master_path"]] and "第 2 条" in job["clean_master_error"]
    for track, sec in zip(job["subtitle_tracks"], (1, 3), strict=True):
        ass = Path(track["subtitle_ass_path"]).read_text()
        assert f"0:00:0{sec}.25" in ass and "手鐲" in ass and "A bright bangle." in ass
        assert ass.index("A bright bangle") < ass.index("這隻手鐲")
    assert download_subtitles(job, ctx.state)["files"]["subtitles.ass"] == Path(job["subtitle_ass_path"]).read_text()
