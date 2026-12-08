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
