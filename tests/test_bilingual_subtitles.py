"""Tests for FFmpeg bilingual subtitles (Simplified/Traditional Chinese + English)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType, RunStatus
from kernel.store import StateStore
from server.studio_api import build_studio_router
from transports.media_pool import MediaProcessPool


def test_convert_chinese_script_sc_tc_and_original():
    src_sc = "台湾姐妹来看看这块满绿翡翠手镯，品质绝对震撼！"
    src_tc = "台灣姐妹來看看這塊滿綠翡翠手鐲，品質絕對震撼！"

    assert MediaProcessPool.convert_chinese_script(src_sc, "original") == src_sc
    tc_out = MediaProcessPool.convert_chinese_script(src_sc, "zh_hant")
    assert "灣" in tc_out
    assert "手鐲" in tc_out
    assert "品質" in tc_out

    sc_out = MediaProcessPool.convert_chinese_script(src_tc, "zh_hans")
    assert "台湾" in sc_out
    assert "手镯" in sc_out
    assert "品质" in sc_out


def test_segment_and_align_secondary_lines():
    zh = "姐妹们看过来！这块冰糯种翡翠手镯，戴在手上超显白。"
    segs = MediaProcessPool.segment_subtitle_text(zh)
    assert len(segs) == 3

    # Exact 1-to-1 match via explicit list
    aligned_exact = MediaProcessPool._align_secondary_lines(
        len(segs),
        secondary_lines=["Look here, ladies!", "This icy jadeite bangle,", "looks radiant on the wrist."],
    )
    assert aligned_exact == [
        "Look here, ladies!",
        "This icy jadeite bangle,",
        "looks radiant on the wrist.",
    ]

    # Auto-align from multi-line string with fewer lines
    aligned_fewer = MediaProcessPool._align_secondary_lines(
        3,
        secondary_text="Look here, ladies!\nThis icy jadeite bangle looks radiant on the wrist.",
    )
    assert len(aligned_fewer) == 3
    assert aligned_fewer[0] == "Look here, ladies!"
    assert aligned_fewer[1] != ""

    # Auto-align from single paragraph with punctuation
    aligned_para = MediaProcessPool._align_secondary_lines(
        3,
        secondary_text="Look here, ladies! This icy jadeite bangle. Looks radiant on the wrist.",
    )
    assert len(aligned_para) == 3
    assert "Look here" in aligned_para[0]


def test_build_ass_single_tc_and_bilingual_non_overlapping():
    zh_text = "台湾的朋友大家好！今天带大家看一件传家级翡翠挂件。"

    # 1) Single-language Traditional Chinese
    ass_tc = MediaProcessPool._build_ass_from_copywriting(
        zh_text,
        duration_sec=8.0,
        play_res_x=720,
        play_res_y=1280,
        font_size=38,
        margin_v=110,
        zh_script="zh_hant",
    )
    assert "Style: Default,PingFang TC,38," in ass_tc
    assert "Style: Secondary," not in ass_tc
    assert "的朋友大家好" in ass_tc
    assert "灣" in ass_tc
    assert "傳家級翡翠掛件" in ass_tc

    # 2) Bilingual: Simplified Chinese on top + English underneath with distinct MarginV
    ass_bi = MediaProcessPool._build_ass_from_copywriting(
        zh_text,
        duration_sec=8.0,
        play_res_x=720,
        play_res_y=1280,
        font_size=38,
        margin_v=110,
        zh_script="zh_hans",
        secondary_lines=[
            "Hello friends in Taiwan!",
            "Today let's view an heirloom jadeite pendant.",
        ],
        en_font_size=24,
    )
    assert "Style: Default,PingFang SC,38," in ass_bi
    assert "Style: Secondary,Helvetica Neue,24," in ass_bi
    # Default MarginV must sit above Secondary MarginV so lines never collide
    default_line = next(ln for ln in ass_bi.splitlines() if ln.startswith("Style: Default,"))
    secondary_line = next(ln for ln in ass_bi.splitlines() if ln.startswith("Style: Secondary,"))
    default_mv = int(default_line.split(",")[-2])
    secondary_mv = int(secondary_line.split(",")[-2])
    assert secondary_mv == 110
    assert default_mv > secondary_mv + 40

    dialogues = [ln for ln in ass_bi.splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogues) == 4  # 2 ZH + 2 EN
    # Verify synchronized start/end timestamps per pair
    zh0_parts = dialogues[0].split(",")
    en0_parts = dialogues[1].split(",")
    assert zh0_parts[1:3] == en0_parts[1:3]
    assert zh0_parts[3] == "Default"
    assert en0_parts[3] == "Secondary"
    assert "Hello friends in Taiwan!" in dialogues[1]


@pytest.mark.asyncio
async def test_real_ffmpeg_burn_bilingual_subtitles(tmp_path: Path):
    """End-to-end FFmpeg smoke test burning Traditional Chinese + English onto a real 2s MP4."""
    pool = MediaProcessPool(max_workers=1)
    src_mp4 = tmp_path / "src.mp4"
    out_mp4 = tmp_path / "out_bisub.mp4"

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x1E2A24:s=720x1280:d=2:r=24",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(src_mp4),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="ignore")

    res = await pool.burn_styled_subtitles(
        src_mp4,
        out_mp4,
        text="台湾姐妹看过来！这条冰绿手镯超显气色。",
        font_size=38,
        margin_v=110,
        mask_bottom_ratio=0.14,
        zh_script="zh_hant",
        secondary_lines=[
            "Look here, ladies in Taiwan!",
            "This icy green bangle brightens your complexion.",
        ],
        en_font_size=24,
    )

    assert out_mp4.is_file() and out_mp4.stat().st_size > 10_000
    assert res["subtitle_mode"] == "burned_bilingual_ass"
    assert res["zh_script"] == "zh_hant"
    assert res["bilingual"] is True

    ass_file = Path(res["ass_path"])
    assert ass_file.is_file()
    ass_txt = ass_file.read_text(encoding="utf-8")
    assert "姐妹看過來" in ass_txt
    assert "這條冰綠手鐲" in ass_txt
    assert "Look here, ladies in Taiwan!" in ass_txt
    assert "Style: Secondary," in ass_txt


class _FakeExecutor:
    """Stub executor recording LLM auto-translation & burn_styled_subtitles calls."""

    def __init__(self) -> None:
        self.calls: list[CapabilityRequest] = []

    async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any] | None = None) -> CapabilityResult:
        self.calls.append(req)
        if req.capability == CapabilityType.LLM_STRUCTURED:
            min_items = int(((req.output_schema or {}).get("properties") or {}).get("lines", {}).get("minItems", 1))
            return CapabilityResult(
                provider="stub.llm",
                data={"lines": [f"English subtitle line {i + 1}." for i in range(min_items)]},
            )
        if req.capability == CapabilityType.MEDIA_PROCESS and req.payload.get("operation") == "burn_styled_subtitles":
            out_path = Path(req.payload["output_path"])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"fake-mp4-bytes")
            return CapabilityResult(
                provider="local.media_pool",
                data={
                    "output_path": str(out_path),
                    "probe": {"duration_sec": 6.0},
                    "subtitle_mode": "burned_bilingual_ass" if req.payload.get("secondary_text") else "burned_ass",
                },
            )
        raise AssertionError(f"Unexpected capability call: {req.capability} {req.payload}")


class _FakeRuntime:
    def __init__(self, store: StateStore) -> None:
        self.store = store
        self.executor = _FakeExecutor()


@pytest.mark.asyncio
async def test_post_edit_add_subtitles_bilingual_auto_translate_api(tmp_path: Path):
    """POST /post-edit with bilingual=True & blank EN triggers 1-to-1 LLM translation + TC conversion."""
    store = StateStore(tmp_path / "test.db")
    await store.init()
    rt = _FakeRuntime(store)

    src_video = tmp_path / "clip.mp4"
    src_video.write_bytes(b"src-video")
    initial_state = {
        "llm_model": "gpt-5.4",
        "reasoning_effort": "medium",
        "jobs": [
            {
                "id": "job_01",
                "index": 1,
                "region": "台湾",
                "copywriting": "台湾姐妹看过来！这块满绿翡翠超惊艳。",
                "output_path": str(src_video),
                "status": "done",
            }
        ],
    }
    run_id = await store.create_run(
        workflow="shihuaji_batch",
        entry_node="completed",
        initial_state=initial_state,
        run_id="run_bisub_test",
    )
    await store.update_run(run_id, status=RunStatus.DONE, current_node="completed", state=initial_state)

    app = FastAPI()
    app.state.runtime = rt
    app.include_router(build_studio_router())
    client = TestClient(app)

    # 1) Bilingual with empty english_subtitle_text -> auto-translates 1-to-1 via LLM
    resp = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={
            "operation": "add_subtitles",
            "zh_script": "zh_hant",
            "bilingual": True,
            "font_size": 40,
            "en_font_size": 24,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "中英双字幕（繁体+EN）" in body["job"]["detail"]

    assert len(rt.executor.calls) == 2
    llm_call, media_call = rt.executor.calls
    assert llm_call.capability == CapabilityType.LLM_STRUCTURED
    assert "姐妹看過來" in llm_call.payload["prompt"]
    assert "這塊滿綠翡翠" in llm_call.payload["prompt"]
    assert media_call.capability == CapabilityType.MEDIA_PROCESS
    assert media_call.payload["zh_script"] == "zh_hant"
    assert media_call.payload["en_font_size"] == 24
    assert len(media_call.payload["secondary_lines"]) == 2
    assert media_call.payload["secondary_lines"][0] == "English subtitle line 1."

    # 2) Bilingual with manual english_subtitle_text & zh_hans -> skips LLM, burns SC+EN
    rt.executor.calls.clear()
    resp2 = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={
            "operation": "add_subtitles",
            "subtitle_text": "台灣姐妹看過來！這塊滿綠翡翠超驚豔。",
            "zh_script": "zh_hans",
            "bilingual": True,
            "english_subtitle_text": "Look here, ladies!\nThis vivid green jadeite is stunning.",
            "font_size": 38,
            "en_font_size": 22,
        },
    )
    assert resp2.status_code == 200, resp2.text
    assert "中英双字幕（简体+EN）" in resp2.json()["job"]["detail"]
    assert len(rt.executor.calls) == 1
    assert rt.executor.calls[0].capability == CapabilityType.MEDIA_PROCESS
    assert rt.executor.calls[0].payload["zh_script"] == "zh_hans"
    assert "Look here, ladies!" in rt.executor.calls[0].payload["secondary_text"]


@pytest.mark.asyncio
async def test_upscale_480p_and_720p_to_1080p_30fps_and_export_paired_srt(tmp_path: Path):
    """480p/720p portrait videos upscale cleanly to 1080x1920 30fps and export paired _zh.srt + _en.srt."""
    pool = MediaProcessPool(max_workers=1)
    src_480 = tmp_path / "clip_480p.mp4"
    norm_1080 = tmp_path / "clip_480p_norm.mp4"

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x1E2A24:s=480x854:d=2:r=24",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(src_480),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="ignore")

    norm_res = await pool.normalize_video_loudness(src_480, norm_1080, upscale_1080p=True, target_fps=30)
    assert norm_1080.is_file()
    assert norm_res["width"] == 1080
    assert norm_res["height"] == 1920
    assert norm_res["fps"] == 30.0
    assert norm_res["upscaled_1080p"] is True

    srt_res = await pool.export_bilingual_srt(
        norm_1080,
        text="新加坡的姐姐看过来！这条冰绿手镯超显气色。",
        zh_script="zh_hans",
        secondary_text="Look here, ladies in Singapore!\nThis icy green bangle brightens your complexion.",
        align_with_asr=False,
    )
    zh_srt = Path(srt_res["zh_srt_path"])
    en_srt = Path(srt_res["en_srt_path"])
    assert zh_srt.parent == norm_1080.parent
    assert en_srt.parent == norm_1080.parent
    assert zh_srt.name == "clip_480p_norm_zh.srt"
    assert en_srt.name == "clip_480p_norm_en.srt"
    assert zh_srt.is_file() and "新加坡的姐姐看过来" in zh_srt.read_text(encoding="utf-8")
    assert en_srt.is_file() and "Look here, ladies in Singapore!" in en_srt.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_jianying_9x16_preset_burns_1080p_at_neg430_and_neg560(tmp_path: Path):
    """Jianying 9:16 preset scales 480p to 1080x1920 30fps and positions ZH at -430 (Y=1390) and EN at -560 (Y=1520)."""
    pool = MediaProcessPool(max_workers=1)
    src_480 = tmp_path / "src_480p.mp4"
    out_1080 = tmp_path / "out_1080p_bisub.mp4"

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x16201C:s=480x854:d=2:r=24",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(src_480),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="ignore")

    res = await pool.burn_styled_subtitles(
        src_480,
        out_1080,
        text="新加坡的姐姐看过来！这条冰绿手镯超显气色。",
        font_size=13,
        en_font_size=11,
        zh_script="zh_hans",
        secondary_lines=[
            "Look here, ladies in Singapore!",
            "This icy green bangle brightens your complexion.",
        ],
        upscale_1080p=True,
        target_fps=30,
        preset_style="jianying_9x16",
        zh_y_pos=-430,
        en_y_pos=-560,
        export_srt_files=True,
    )
    assert out_1080.is_file()
    assert res["probe"]["width"] == 1080
    assert res["probe"]["height"] == 1920
    assert res["probe"]["fps"] == 30.0
    assert Path(res["zh_srt_path"]).name == "out_1080p_bisub_zh.srt"
    assert Path(res["en_srt_path"]).name == "out_1080p_bisub_en.srt"

    ass_txt = Path(res["ass_path"]).read_text(encoding="utf-8")
    assert "PlayResX: 1080" in ass_txt
    assert "PlayResY: 1920" in ass_txt
    assert "{\\an5\\pos(540,1390)}" in ass_txt
    assert "{\\an5\\pos(540,1520)}" in ass_txt


@pytest.mark.asyncio
async def test_post_edit_export_subtitles_srt_reuses_stage1_english(tmp_path: Path):
    """POST /post-edit export_subtitles_srt reuses job.english_copywriting without redundant LLM calls."""
    store = StateStore(tmp_path / "test_srt.db")
    await store.init()

    class _SrtExecutor(_FakeExecutor):
        async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any] | None = None) -> CapabilityResult:
            self.calls.append(req)
            if req.capability == CapabilityType.MEDIA_PROCESS and req.payload.get("operation") == "export_bilingual_srt":
                vp = Path(req.payload["file_path"])
                zh_p = vp.with_name(f"{vp.stem}_zh.srt")
                en_p = vp.with_name(f"{vp.stem}_en.srt")
                zh_p.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
                en_p.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
                return CapabilityResult(
                    provider="local.media_pool",
                    data={
                        "output_path": str(vp),
                        "zh_srt_path": str(zh_p),
                        "en_srt_path": str(en_p),
                        "timing_source": "proportional",
                    },
                )
            return await super().execute(req, budget_state)

    rt = _FakeRuntime(store)
    rt.executor = _SrtExecutor()  # type: ignore[assignment]
    src_video = tmp_path / "demo_1080p.mp4"
    src_video.write_bytes(b"fake-video")
    initial_state = {
        "llm_model": "gpt-5.4",
        "reasoning_effort": "medium",
        "jobs": [
            {
                "id": "job_01",
                "index": 1,
                "region": "新加坡",
                "copywriting": "新加坡的姐姐看过来！这块翡翠超显气色。",
                "english_copywriting": "Look here, ladies in Singapore!\nThis jadeite brightens your glow.",
                "output_path": str(src_video),
                "status": "done",
            }
        ],
    }
    run_id = await store.create_run(
        workflow="shihuaji_batch", entry_node="completed", initial_state=initial_state, run_id="run_srt_export"
    )
    await store.update_run(run_id, status=RunStatus.DONE, current_node="completed", state=initial_state)

    app = FastAPI()
    app.state.runtime = rt
    app.include_router(build_studio_router())
    client = TestClient(app)

    resp = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={"operation": "export_subtitles_srt", "bilingual": True, "zh_script": "zh_hans"},
    )
    assert resp.status_code == 200, resp.text
    job_out = resp.json()["job"]
    assert job_out["output_path"] == str(src_video)
    assert job_out["subtitle_zh_path"] == str(tmp_path / "demo_1080p_zh.srt")
    assert job_out["subtitle_en_path"] == str(tmp_path / "demo_1080p_en.srt")
    # Skipped LLM translation because Stage-1 already generated english_copywriting!
    assert len(rt.executor.calls) == 1
    assert rt.executor.calls[0].capability == CapabilityType.MEDIA_PROCESS


def test_traditional_chinese_avoids_simplified_only_xinqingnian_font():
    # Traditional Chinese text must resolve to uniform PingFang TC (not Simplified-only 新青年体)
    font_tc, dir_tc = MediaProcessPool._resolve_xinqingnian_font(
        "original", text="幾千塊到幾萬塊台幣就很有質感"
    )
    assert font_tc == "PingFang TC"
    assert dir_tc is None

    font_tc2, _ = MediaProcessPool._resolve_xinqingnian_font("zh_hant", text="简单测试")
    assert font_tc2 == "PingFang TC"

    ass_tc = MediaProcessPool._build_ass_from_copywriting(
        "幾千塊到幾萬塊台幣就很有質感",
        duration_sec=4.0,
        play_res_x=1080,
        play_res_y=1920,
        font_size=68,
        zh_script="zh_hant",
        preset_style="jianying_9x16",
        zh_font_name=font_tc,
    )
    # PingFang TC uses Bold=-1 for uniform heavy weight
    assert "Style: Default,PingFang TC,68,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1," in ass_tc


@pytest.mark.asyncio
async def test_post_edit_translate_subtitles_populates_english_without_reencoding(tmp_path: Path):
    store = StateStore(tmp_path / "test_tr.db")
    await store.init()
    rt = _FakeRuntime(store)
    src_video = tmp_path / "old_task.mp4"
    src_video.write_bytes(b"fake-video")
    initial_state = {
        "llm_model": "gpt-5.4",
        "reasoning_effort": "medium",
        "jobs": [
            {
                "id": "job_01",
                "index": 1,
                "region": "台湾",
                "copywriting": "幾千塊到幾萬塊台幣就很有質感。戴在手上超顯白。",
                "output_path": str(src_video),
                "status": "done",
            }
        ],
    }
    run_id = await store.create_run(
        workflow="shihuaji_batch", entry_node="completed", initial_state=initial_state, run_id="run_tr_only"
    )
    await store.update_run(run_id, status=RunStatus.DONE, current_node="completed", state=initial_state)

    app = FastAPI()
    app.state.runtime = rt
    app.include_router(build_studio_router())
    client = TestClient(app)

    resp = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={
            "operation": "translate_subtitles",
            "subtitle_text": "幾千塊到幾萬塊台幣就很有質感。戴在手上超顯白。",
            "zh_script": "zh_hant",
            "bilingual": True,
        },
    )
    assert resp.status_code == 200, resp.text
    job_out = resp.json()["job"]
    assert job_out["english_copywriting"] == "English subtitle line 1.\nEnglish subtitle line 2."
    # Only ran LLM translation; zero FFmpeg video re-encoding!
    assert len(rt.executor.calls) == 1
    assert rt.executor.calls[0].capability == CapabilityType.LLM_STRUCTURED
