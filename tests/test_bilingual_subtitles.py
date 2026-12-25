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


@pytest.mark.parametrize(("source", "shown"), [
    ("「手镯」：试试这只，怎么样？！", "手镯试试这只怎么样"),
    ("『這隻』…\n很襯妳。", "這隻\n很襯妳"),
    ("“It's a one-of-a-kind piece,” she said.", "It's a one-of-a-kind piece she said"),
    ("圈口 56.5 毫米，价格 1,280 元！", "圈口 56.5 毫米价格 1,280 元"),
    ("……？！", ""),
])
def test_display_punctuation_is_removed_only_from_visible_text(source, shown):
    assert MediaProcessPool.subtitle_display_text(source) == shown
    assert MediaProcessPool.subtitle_display_text(shown) == shown


@pytest.mark.asyncio
async def test_cleaned_srt_reuses_the_original_speech_times(tmp_path):
    pool = MediaProcessPool()
    assert pool.segment_subtitle_text("价格1,280元，试戴。") == ["价格1,280元", "试戴。"]
    cues, timing = await pool._resolve_timed_segments_asr(
        tmp_path / "test.mp4", text="这只手镯，真漂亮！", dur=6, zh_script="zh_hant",
        align_with_asr=False, asr_language="zh", has_audio=False,
        saved_srt="1\n00:00:00,640 --> 00:00:02,450\n這隻手鐲\n\n2\n00:00:03,230 --> 00:00:04,970\n真漂亮\n",
    )
    assert timing == "saved"
    assert cues == [(0.64, 2.45, "這隻手鐲"), (3.23, 4.97, "真漂亮")]


@pytest.mark.parametrize("region", [
    "TW", "zh-TW", "台湾", "台灣", "臺灣", "中國臺灣", "Taiwan",
    "hk", "zh_HK", "香港", "Hong Kong", "HongKong", "hong-kong",
])
def test_traditional_caption_regions_are_independent_of_copy_script(region: str):
    for requested in (None, "original", "zh_hans", "zh_hant"):
        assert MediaProcessPool.subtitle_script_for_region(region, requested) == "zh_hant"
    assert MediaProcessPool.subtitle_script_for_region("新加坡", "zh_hans") == "zh_hans"
    assert MediaProcessPool.subtitle_script_for_region("越南") == "original"


def test_hong_kong_captions_keep_cantonese_context():
    convert = MediaProcessPool.convert_chinese_script
    caption = convert("你睇吓呢只手镯系咪几靓？佢真系识拣！只要拣同一系列。", "zh_hant")
    assert caption == "你睇吓呢隻手鐲係咪幾靚？佢真係識揀！只要揀同一系列。"
    assert convert(caption, "zh_hant") == caption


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


def test_build_ass_single_tc_and_bilingual_non_overlapping(monkeypatch):
    monkeypatch.delenv('FVIDEO_SUBTITLE_FONT_PATH', raising=False)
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
    assert "Style: Default,Lantinghei SC Demibold,38," in ass_tc
    assert "Style: Secondary," not in ass_tc
    assert "的朋友大家好" in ass_tc
    assert "灣" in ass_tc and "湾" not in ass_tc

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
    assert "Style: Default,Lantinghei SC Demibold,38," in ass_bi
    assert "Style: Secondary,Helvetica Neue,24," in ass_bi
    assert ass_bi.count("&H00FFFFFF,&H00FFFFFF,&H00000000,") == 2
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
    assert dialogues[1].endswith("Hello friends in Taiwan")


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
    assert "Look here ladies in Taiwan\n" in ass_txt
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
async def test_post_edit_add_subtitles_bilingual_auto_translate_api(tmp_path: Path, offline_studio: None):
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

    # Even a stale editor setting must preserve Taiwan captions and the manually supplied English.
    rt.executor.calls.clear()
    resp2 = client.post(
        f"/api/v1/studio/batches/{run_id}/jobs/job_01/post-edit",
        json={
            "operation": "add_subtitles",
            "subtitle_text": "台湾姐妹看过来！这块满绿翡翠超惊艳。",
            "zh_script": "zh_hans",
            "bilingual": True,
            "english_subtitle_text": "Look here, ladies!\nThis vivid green jadeite is stunning.",
            "font_size": 38,
            "en_font_size": 22,
        },
    )
    assert resp2.status_code == 200, resp2.text
    assert "中英双字幕（繁体+EN）" in resp2.json()["job"]["detail"]
    assert resp2.json()["job"]["copywriting"] == "台湾姐妹看过来！这块满绿翡翠超惊艳。"
    assert len(rt.executor.calls) == 1
    assert rt.executor.calls[0].capability == CapabilityType.MEDIA_PROCESS
    assert rt.executor.calls[0].payload["zh_script"] == "zh_hant"
    assert "這塊滿綠翡翠" in rt.executor.calls[0].payload["text"]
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
    assert en_srt.is_file() and "Look here ladies in Singapore\n" in en_srt.read_text(encoding="utf-8")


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
@pytest.mark.parametrize("region,copy,script,expected", [
    ("新加坡", "新加坡的姐姐看过来！这块翡翠超显气色。", "zh_hans", "这块翡翠超显气色"),
    ("臺灣", "台湾的姐姐看过来！这块翡翠超显气色。", "zh_hant", "這塊翡翠超顯氣色"),
    ("hk", "香港姊妹，我喺香港拣咗呢只翡翠手镯。", "zh_hant", "我喺香港揀咗呢隻翡翠手鐲"),
])
async def test_post_edit_export_subtitles_srt_reuses_stage1_english(
    tmp_path: Path, offline_studio: None, region: str, copy: str, script: str, expected: str,
):
    """POST /post-edit export_subtitles_srt reuses job.english_copywriting without redundant LLM calls."""
    store = StateStore(tmp_path / "test_srt.db")
    await store.init()

    class _SrtExecutor(_FakeExecutor):
        async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any] | None = None) -> CapabilityResult:
            self.calls.append(req)
            if req.payload.get("operation") == "transcribe_media":
                return CapabilityResult(
                    provider="stub.asr",
                    data={"text": copy, "segments": [{"start": 0.0, "end": 1.0, "text": copy}]},
                )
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
                "region": region,
                "copywriting": copy,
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
    media = rt.executor.calls[0].payload
    assert media["zh_script"] == script
    assert expected in media["text"]
    assert media["secondary_text"] == initial_state["jobs"][0]["english_copywriting"]
    assert job_out["copywriting"] == copy
    transcript = client.post(f"/api/v1/studio/batches/{run_id}/jobs/job_01/transcribe", json={})
    assert transcript.status_code == 200
    assert expected in transcript.json()["text"]
    assert expected in transcript.json()["segments"][0]["text"]


def test_lanting_tc_demibold_and_system_english_in_jianying_13_10(monkeypatch):
    monkeypatch.delenv("FVIDEO_SUBTITLE_FONT_PATH", raising=False)
    files = MediaProcessPool.build_subtitle_files(
        region="香港", zh_text="你睇吓呢只手镯系咪几靓？", duration=4, ratio="9:16", en_text="Isn't it nice?"
    )
    ass = files["subtitles.ass"]
    assert "Style: Default,Lantinghei SC Demibold,68,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0," in ass
    system_font = "System Font" if Path("/System/Library/Fonts/SFNS.ttf").is_file() else "Helvetica Neue"
    assert f"Style: Secondary,{system_font},47,&H00FFFFFF,&H00FFFFFF,&H00000000," in ass
    assert "你睇吓呢隻手鐲係咪幾靚\n" in ass
    assert "Isn't it nice\n" in ass
    assert r"\pos(540,1390)" in ass and r"\pos(540,1520)" in ass


def test_explicit_font_file_remains_supported(tmp_path, monkeypatch):
    font = tmp_path / "custom.ttf"
    font.touch()
    monkeypatch.setenv("FVIDEO_SUBTITLE_FONT_PATH", str(font))
    monkeypatch.setattr("transports.media_pool._ass_font_family", lambda path, _: "Custom Face")
    assert MediaProcessPool._subtitle_font() == ("Custom Face", font)
    font.unlink()
    assert MediaProcessPool._subtitle_font() == ("Lantinghei SC Demibold", None)


def test_subtitle_download_uses_speech_windows_skips_silent_shots_and_keeps_positions():
    prompt = """【逐镜分镜】
镜头 1（0–2 秒）：门外。
无台词
镜头 2（2–5 秒）：展厅。
花花同步对白：「台湾的朋友看这里。」
镜头 3（5.5–9 秒）：手腕。
花花画外音：「这只手镯透亮。」
镜头 4（9–10 秒）：静止。
无台词"""
    files = MediaProcessPool.build_subtitle_files(
        region="台湾", zh_script="zh_hans", zh_text="花花：台湾的朋友看这里。这只手镯透亮。",
        duration=10, ratio="16:9", video_prompt=prompt, en_text="Look here.\nWhat a bangle!",
        zh_y_pos=-320, en_y_pos=-640, font_size=14, en_font_size=12,
    )
    assert set(files) == {"subtitles.ass", "zh.srt", "en.srt"}
    for name in ("zh.srt", "en.srt"):
        assert files[name].count("-->") == 2
        assert "00:00:02,000 --> 00:00:05,000" in files[name]
        assert "00:00:05,500 --> 00:00:09,000" in files[name]
    assert "臺灣的朋友看這裡\n" in files["zh.srt"]
    assert "這隻手鐲透亮\n" in files["zh.srt"]
    assert "What a bangle\n" in files["en.srt"]
    ass = files["subtitles.ass"]
    assert "PlayResX: 1920\nPlayResY: 1080" in ass
    assert r"\pos(960,720)" in ass and r"\pos(960,900)" in ass
    assert ",73,&H00FFFFFF," in ass and ",57,&H00FFFFFF," in ass
    # A manual edit invalidates the old speech windows. Do not lose the new words.
    edited = MediaProcessPool.build_subtitle_files(
        region="新加坡", zh_text="换一个手镯。", duration=10, ratio="1:1", video_prompt=prompt, zh_srt="bad data"
    )
    assert set(edited) == {"zh.srt", "subtitles.ass"}
    assert "换一个手镯\n" in edited["zh.srt"] and "台湾" not in edited["zh.srt"]
    assert "Style: Secondary," not in edited["subtitles.ass"]


def test_subtitle_download_preserves_independently_aligned_srt_and_multiline_text():
    files = MediaProcessPool.build_subtitle_files(
        region="TW", zh_text="旧文案。", duration=8, ratio="9:16", en_text="unused",
        zh_srt="\ufeff1\r\n00:00:02,035 --> 00:00:02,205\r\n这只手镯\r\n很显白。\r\n",
        en_srt="1\n00:00:01,600 --> 00:00:03,300\nVery bright!\n",
    )
    assert "00:00:02,035 --> 00:00:02,205\n這隻手鐲\n很顯白\n" in files["zh.srt"]
    assert "00:00:01,600 --> 00:00:03,300\nVery bright\n" in files["en.srt"]
    ass = files["subtitles.ass"]
    assert ass.count("Dialogue:") == 2
    assert r"這隻手鐲\N很顯白" + "\n" in ass
    assert "0:00:01.60,0:00:03.30,Secondary" in ass
    assert "unused" not in ass
    with pytest.raises(ValueError):
        MediaProcessPool.build_subtitle_files(region="TW", zh_text="", duration=8, ratio="9:16")


def test_subtitle_download_supports_showroom_prompt_and_short_fallback():
    files = MediaProcessPool.build_subtitle_files(
        region="台湾", zh_text="看这里！这一只是冰种。", duration=6, ratio="9:16",
        video_prompt="0–1.8 秒　展厅内。\n花花「看这里！」\n\n1.8–5 秒　试戴。\n花花「这一只是冰种。」\n\n5–6 秒　无台词。",
    )
    assert "00:00:00,000 --> 00:00:01,800" in files["zh.srt"]
    assert "00:00:01,800 --> 00:00:05,000" in files["zh.srt"]
    short = MediaProcessPool.build_subtitle_files(region="香港", zh_text="一，二，三，四，五。", duration=1, ratio="9:16")
    cues = MediaProcessPool._read_srt_segments(short["zh.srt"])
    assert len(cues) == 5
    assert all(0 <= start < end <= 1 for start, end, _ in cues)


@pytest.mark.asyncio
async def test_post_edit_translate_subtitles_populates_english_without_reencoding(tmp_path: Path, offline_studio: None):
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


def test_split_translation_keeps_certificate_and_comment_at_their_original_cues():
    text = "怕顯老，試戴後很顯白。搭素色上衣。件件有證書。喜歡這款，留言六六六，傳畫冊給你。"
    chunks = MediaProcessPool.segment_subtitle_text(text)
    saved = MediaProcessPool._render_srt_entries([
        {"zh": line, "start_sec": i, "end_sec": i + 1} for i, line in enumerate(chunks)
    ], field="zh")
    en = "Would it age me?\nIt brightens my complexion.\nTry a plain top.\nEach comes certified.\n" \
         "Like this style, comment 666, and I will send you the matching catalog."
    files = MediaProcessPool.build_subtitle_files(region="台湾", zh_text=text, en_text=en, zh_srt=saved,
                                                  duration=len(chunks), ratio="9:16")
    english = MediaProcessPool._read_srt_segments(files["en.srt"])
    assert len(english) == len(chunks)
    assert english[3] == (3.0, 4.0, "Each comes certified")
    assert english[5] == (5.0, 6.0, "comment 666")


def test_english_srt_stays_aligned_by_chinese_sentence_groups_without_drift():
    zh_srt = "\n".join(
        [
            "1\n00:00:00,000 --> 00:00:02,726\n剛在臺灣展廳櫃前試戴這件翡翠吊墜\n",
            "2\n00:00:02,726 --> 00:00:04,600\n一貼皮膚氣色馬上亮了！\n",
            "3\n00:00:04,600 --> 00:00:05,933\n以前怕挑膚色顯老\n",
            "4\n00:00:05,933 --> 00:00:08,100\n沒想到緬甸天然翡翠這麼清透\n",
            "5\n00:00:08,100 --> 00:00:10,200\n搭素色衣服顯白又耐看。\n",
            "6\n00:00:10,200 --> 00:00:12,600\n拾花集珠寶同款掛件放一起\n",
            "7\n00:00:12,600 --> 00:00:14,074\n自然光下看底子和通透\n",
            "8\n00:00:14,074 --> 00:00:15,400\n水頭差別一眼看清。\n",
            "9\n00:00:15,400 --> 00:00:17,200\n件件帶權威證書\n",
            "10\n00:00:17,200 --> 00:00:19,300\n駐場鑲嵌師傅也能現場微調。\n",
            "11\n00:00:19,300 --> 00:00:21,074\n喜歡的姐妹底下留言六六六\n",
            "12\n00:00:21,074 --> 00:00:22,700\n私訊發你最新翡翠圖冊。\n",
            "13\n00:00:22,700 --> 00:00:23,585\n拾花集珠寶\n",
            "14\n00:00:23,585 --> 00:00:24,292\n拾花集裡\n",
            "15\n00:00:24,292 --> 00:00:25,000\n拾美好。\n",
        ]
    )
    en_text = "\n".join(
        [
            "Just tried on this jade pendant at the Taiwan showroom counter, and my complexion brightened instantly!",
            "I used to worry jade might look dated on my skin tone, yet natural Myanmar jade is so translucent—flattering and timeless with plain outfits.",
            "With matching pendants side by side at Shihuaji Jewelry, checking the texture and translucency in natural light makes the clarity difference obvious at a glance.",
            "Every piece comes with an authoritative certificate, and an on-site jeweler can fine-tune the setting.",
            "Love this look? Comment 666 below to receive the latest jade catalog by DM.",
            "Shihuaji Jewelry, gather beauty at Shihuaji.",
        ]
    )
    files = MediaProcessPool.build_subtitle_files(
        region="台湾",
        zh_text="dummy",
        en_text=en_text,
        duration=26.0,
        ratio="9:16",
        zh_srt=zh_srt,
    )
    en_cues = MediaProcessPool._read_srt_segments(files["en.srt"])
    assert en_cues
    # Sentence 4 ("authoritative certificate") must start right at 15.400s, not drift to 19.3s!
    cert_cue = next(c for c in en_cues if "certificate" in c[2])
    assert abs(cert_cue[0] - 15.4) < 0.05
    # Sentence 5 ("Comment 666") must fall within [19.3, 22.7], never crammed into 0.7s at 23.585s!
    cta_cue = next(c for c in en_cues if "666" in c[2])
    assert 19.3 <= cta_cue[0] < cta_cue[1] <= 22.701
    assert (cta_cue[1] - cta_cue[0]) >= 1.5
    # Closing slogan must span [22.7, 25.0]!
    closing = en_cues[-1]
    assert "Shihuaji" in closing[2]
    assert abs(closing[1] - 25.0) < 0.05
    # The whole closing sentence (3 Chinese cues) stays inside [22.7, 25.0].
    tail = [c for c in en_cues if c[0] >= 22.69]
    assert abs(tail[0][0] - 22.7) < 0.05 and " ".join(c[2] for c in tail).startswith("Shihuaji Jewelry")



def test_tw_styled_export_and_srt_preserve_traditional_text_and_independent_languages():
    text = "沒想到這隻翡翠鐲戴起來這麼顯白！"
    en = "This bangle brightens my complexion."
    files = MediaProcessPool.build_subtitle_files(region="台湾", zh_text=text, duration=4, ratio="9:16", en_text=en,
        zh_srt="1\n00:00:00,000 --> 00:00:04,000\n" + text)
    assert text.rstrip("！") + "\n" in files["zh.srt"] and text.rstrip("！") + "\n" in files["subtitles.ass"]
    assert en.rstrip(".") + "\n" in files["en.srt"] and "翡翠鐲" not in files["en.srt"] and "bangle" not in files["zh.srt"]


async def test_short_word_and_quiet_outro_do_not_retime_speech(tmp_path, monkeypatch):
    pool = MediaProcessPool()
    async def pauses(*args, **kwargs):
        return {"intervals": [{"start_sec": 2.0, "end_sec": 2.48}]}
    monkeypatch.setattr(pool, "detect_silence", pauses)
    cues, source = await pool._resolve_timed_segments_asr(
        tmp_path / "test.mp4", text="台湾，翡翠，好！", dur=8, zh_script="zh_hant",
        align_with_asr=True, asr_language="zh", has_audio=True, allow_fallback=False,
        asr_result={"words": [
            {"start": 0.5, "end": 2.0, "word": "台湾"},
            {"start": 2.0, "end": 3.35, "word": "翡翠"},
            {"start": 3.4, "end": 3.64, "word": "好"},
        ]},
    )
    assert source == "asr_aligned"
    assert cues[:2] == [(0.5, 2.0, "臺灣"), (2.48, 3.35, "翡翠")]
    assert cues[-1][0] == 3.4 and cues[-1][1] < 4
