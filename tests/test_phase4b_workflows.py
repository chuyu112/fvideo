from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kernel.graph import GraphScheduler
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType, RunStatus
from kernel.router import CapabilityRouter
from kernel.skills import SkillLoader
from kernel.store import StateStore
from server.app import create_control_plane_app
from transports.base import BaseProvider
from transports.media_pool import MediaPoolProvider, resolve_media_binary
from workflows import register_all_workflows
from workflows.schemas import validate_dub_speech_rates


def _make_test_video(path: Path, duration_sec: float = 3.0, freq: int = 440) -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x1E293B:s=640x360:r=24:d={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration={duration_sec}",
            "-af",
            "volume=-14dB",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_test_wav(path: Path, duration_sec: float = 3.0, freq: int = 520) -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration={duration_sec}",
            "-af",
            "volume=-14dB",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "44100",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_test_png(path: Path, color: str = "0x334155") -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=640x360:d=1",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


class _MockVisionProvider(BaseProvider):
    def __init__(self, *, review_verdicts: list[dict[str, Any]] | None = None) -> None:
        self.name = "mock.vision"
        self.analyze_calls = 0
        self.review_calls = 0
        self._review_verdicts = list(review_verdicts or [])

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if req.node_name.endswith(".review"):
            self.review_calls += 1
            idx = min(self.review_calls - 1, len(self._review_verdicts) - 1)
            verdict = (
                self._review_verdicts[idx]
                if self._review_verdicts
                else {
                    "verdict": "pass",
                    "score": 9.0,
                    "blocking_issues": [],
                    "non_blocking_issues": [],
                    "evidence_checked": ["beat_sync", "clean_audio"],
                    "recommended_next_step": "accept",
                }
            )
            return CapabilityResult(status="completed", provider=self.name, data=verdict)

        self.analyze_calls += 1
        if req.node_name.startswith("analyze_dialogue"):
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "lines": [
                        {
                            "line_id": "L1",
                            "start_sec": 0.0,
                            "end_sec": 2.0,
                            "duration_sec": 2.0,
                            "speaker_id": "spk_1",
                            "emotion": "excited",
                            "original_text": "No way, look at this surprise right here!",
                            "visual_context": "host reacting with wide smile",
                        }
                    ],
                    "has_hard_subtitles": True,
                },
            )

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "cuts": [{"timestamp_sec": 1.2, "description": "硬切至近景"}],
                "foley_events": [
                    {"timestamp_sec": 0.8, "action": "推门进入", "sfx_cue": "木门轻响", "intensity": 6},
                    {"timestamp_sec": 2.1, "action": "物件轻放", "sfx_cue": "清脆落桌声", "intensity": 5},
                ],
                "mood_curve": [
                    {
                        "start_sec": 0.0,
                        "end_sec": 1.5,
                        "mood": "铺垫好奇",
                        "intensity": 5,
                        "music_directive": "轻盈钢琴起奏",
                    },
                    {
                        "start_sec": 1.5,
                        "end_sec": 3.0,
                        "mood": "明亮推进",
                        "intensity": 7,
                        "music_directive": "节奏渐推后自然收尾",
                    },
                ],
                "music_style": "现代轻奢极简钢琴与弦乐",
            },
        )


class _MockAudioProvider(BaseProvider):
    def __init__(self, tmp_dir: Path, *, use_async_poll: bool = False) -> None:
        self.name = "mock.audio"
        self.tmp_dir = tmp_dir
        self.use_async_poll = use_async_poll
        self.gen_calls = 0
        self.dub_calls = 0
        self.sep_calls = 0
        self.last_dub_payload: dict[str, Any] = {}
        self._pending_outputs: dict[str, str] = {}

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if req.capability == CapabilityType.AUDIO_SEPARATE:
            self.sep_calls += 1
            vocals = _make_test_wav(self.tmp_dir / f"vocals_{self.sep_calls}.wav", duration_sec=3.0, freq=480)
            bg = _make_test_wav(self.tmp_dir / f"bg_{self.sep_calls}.wav", duration_sec=3.0, freq=220)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"vocals_path": str(vocals), "background_path": str(bg)},
                artifact_uri=str(vocals),
            )

        if req.capability == CapabilityType.AUDIO_DUB:
            self.dub_calls += 1
            self.last_dub_payload = dict(req.payload)
            out_wav = Path(req.payload.get("output_path") or (self.tmp_dir / f"dub_{self.dub_calls}.wav"))
            _make_test_wav(out_wav, duration_sec=3.0, freq=540)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"audio_path": str(out_wav)},
                artifact_uri=str(out_wav),
            )

        self.gen_calls += 1
        out_wav = Path(req.payload.get("output_path") or (self.tmp_dir / f"gen_{self.gen_calls}.wav"))
        _make_test_wav(out_wav, duration_sec=3.0, freq=500 + self.gen_calls * 20)
        if self.use_async_poll and self.gen_calls == 1:
            tid = f"audio_task_{self.gen_calls}"
            self._pending_outputs[tid] = str(out_wav)
            return CapabilityResult(
                status="pending_poll",
                provider=self.name,
                external_task_id=tid,
                poll_after_sec=1,
            )
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={"audio_path": str(out_wav)},
            artifact_uri=str(out_wav),
        )

    async def poll_status(self, external_task_id: str) -> CapabilityResult | None:
        out_path = self._pending_outputs.get(external_task_id)
        if not out_path:
            return None
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={"audio_path": out_path},
            artifact_uri=out_path,
        )


class _MockLLMProvider(BaseProvider):
    def __init__(self, *, drama_hero_count: int = 1) -> None:
        self.name = "mock.llm"
        self.calls = 0
        self.drama_hero_count = drama_hero_count

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls += 1
        if req.node_name.startswith("translate_seg_"):
            attempt = int(req.payload.get("attempt", 0))
            if attempt == 0:
                # Deliberately too fast: 16 chars / 2.0s = 8.0 cps (> 4.8) -> must be rejected by code!
                return CapabilityResult(
                    status="completed",
                    provider=self.name,
                    data={"translations": [{"line_id": "L1", "zh_text": "天哪完全不敢相信眼前竟然出现这么夸张的惊喜"}]},
                )
            # Fixed on attempt 1: 8 chars / 2.0s = 4.0 cps (right inside 3.5..4.8!)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"translations": [{"line_id": "L1", "zh_text": "天哪快看这个惊喜"}]},
            )

        if req.node_name == "breakdown_script":
            shots: list[dict[str, Any]] = [
                {
                    "shot_id": "shot_01",
                    "visual_prompt": "主角在古巷雨夜回眸，电影感冷暖光影",
                    "hero_shot": False,
                    "motion_type": "zoom_in",
                    "weight": 1.0,
                    "character_names": ["林晚"],
                    "scene_name": "古巷雨夜",
                    "subtitle": "那一夜的雨一直下到天明。",
                }
            ]
            for h_idx in range(1, self.drama_hero_count + 1):
                shots.append(
                    {
                        "shot_id": f"shot_hero_{h_idx:02d}",
                        "visual_prompt": f"高潮镜头 #{h_idx}：飞檐凌空跃起特写",
                        "hero_shot": True,
                        "motion_type": "zoom_in",
                        "weight": 1.0,
                        "character_names": ["林晚"],
                        "scene_name": "古巷雨夜",
                        "subtitle": f"命运的转折第{h_idx}刻到来。",
                    }
                )
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "title": "雨夜孤灯",
                    "characters": [{"name": "林晚", "appearance": "黑衣侠女高清人设图", "voice_style": "清冷果断"}],
                    "scenes": [{"name": "古巷雨夜", "description": "青石板湿润反光的古风长巷"}],
                    "props": [],
                    "segments": [
                        {
                            "segment_id": "seg_01",
                            "dialogue_script": "那一夜的雨一直下到天明，命运的转折就此到来。",
                            "emotion": "悬疑紧张",
                            "bgm_cue": "低沉古筝与细雨声",
                            "shots": shots,
                        }
                    ],
                },
            )

        return CapabilityResult(status="completed", provider=self.name, data={"ok": True})


class _MockVisualGenProvider(BaseProvider):
    def __init__(self, tmp_dir: Path) -> None:
        self.name = "mock.visual_gen"
        self.tmp_dir = tmp_dir
        self.image_calls = 0
        self.video_calls = 0

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if req.capability == CapabilityType.IMAGE_GENERATE:
            self.image_calls += 1
            out_png = Path(req.payload.get("output_path") or (self.tmp_dir / f"img_{self.image_calls}.png"))
            _make_test_png(out_png)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"image_path": str(out_png)},
                artifact_uri=str(out_png),
            )

        self.video_calls += 1
        out_mp4 = Path(req.payload.get("output_path") or (self.tmp_dir / f"hero_{self.video_calls}.mp4"))
        # Produce silent video segment matching standard Ken Burns clips for clean concat
        raw_mp4 = _make_test_video(self.tmp_dir / f"hero_raw_{self.video_calls}.mp4", duration_sec=1.5)
        ffmpeg = resolve_media_binary("ffmpeg")
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-i", str(raw_mp4), "-c:v", "copy", "-an", str(out_mp4)],
            check=True,
            capture_output=True,
        )
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={"video_path": str(out_mp4)},
            artifact_uri=str(out_mp4),
        )


def test_skills_progressive_discovery_and_activation() -> None:
    loader = SkillLoader("skills")
    discovered = loader.discover()
    names = {m.name for m in discovered}
    assert {"bgm_scoring", "dub_variety_anime", "drama_style"}.issubset(names)

    catalog = loader.build_discovery_prompt()
    assert "bgm_scoring" in catalog
    assert "dub_variety_anime" in catalog
    assert "drama_style" in catalog

    activated = loader.activate("bgm_scoring")
    assert "时间轴" in activated.instructions
    assert "3.5 ~ 4.8" in loader.activate("dub_variety_anime").instructions
    assert "Ken Burns" in loader.activate("drama_style").instructions


@pytest.mark.asyncio
async def test_bgm_workflow_e2e_polling_review_revision_gate_and_cache(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "bgm.db")
    await store.init()

    src_video = _make_test_video(tmp_path / "source.mp4", duration_sec=3.0)
    vision = _MockVisionProvider(
        review_verdicts=[
            {
                "verdict": "fail",
                "score": 5.5,
                "blocking_issues": ["结尾处节奏过急，需提前自然淡出"],
                "non_blocking_issues": [],
                "evidence_checked": ["preview_r0"],
                "recommended_next_step": "revise",
            },
            {
                "verdict": "pass",
                "score": 8.8,
                "blocking_issues": [],
                "non_blocking_issues": [],
                "evidence_checked": ["preview_r1"],
                "recommended_next_step": "accept",
            },
        ]
    )
    audio = _MockAudioProvider(tmp_path / "audio_mock", use_async_poll=True)
    media_pool = MediaPoolProvider(max_workers=2)

    router = CapabilityRouter(registry_path=tmp_path / "unused.yaml")
    for prov in (vision, audio, media_pool):
        router.register_provider(prov.name, prov)
    router.update_route_hot(CapabilityType.VISION_ANALYZE.value, [vision.name])
    router.update_route_hot(CapabilityType.AUDIO_GENERATE.value, [audio.name])
    router.update_route_hot(CapabilityType.MEDIA_PROCESS.value, [media_pool.name])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=10)
    register_all_workflows(scheduler, skills_dir="skills")

    run_id = await store.create_run(
        "bgm",
        scheduler.graphs["bgm"].entry_node,
        {"input_video": str(src_video), "work_dir": str(tmp_path / "run1")},
        budget={},
    )
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    # Round 0 audio generation entered async POLLING cleanly
    mid = await store.get_run(run_id)
    assert mid is not None
    assert mid["status"] == RunStatus.POLLING.value
    assert mid["current_node"] == "generate_audio"

    # Simulate Watchdog waking up the completed polling task -> review fail -> revise -> review pass -> gate_check
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    done = await store.get_run(run_id)
    assert done is not None
    assert done["status"] == RunStatus.DONE.value
    assert vision.analyze_calls == 1
    assert vision.review_calls == 2  # Round 0 fail + Round 1 pass
    assert audio.gen_calls == 2  # Round 0 + Round 1 revised prompt
    assert done["state"]["review_round"] == 1
    assert done["state"]["gate_report"]["passed"] is True
    final_mp4 = Path(done["state"]["final_output_path"])
    assert final_mp4.is_file() and final_mp4.stat().st_size > 0
    lufs = done["state"]["gate_report"]["loudness"]["integrated_lufs"]
    assert -16.0 <= lufs <= -12.0

    # Second identical run must hit SHA-256 cache for analyze_video (0 extra vision analyze calls)
    vision_before = vision.analyze_calls
    run2 = await store.create_run(
        "bgm",
        scheduler.graphs["bgm"].entry_node,
        {"input_video": str(src_video), "work_dir": str(tmp_path / "run2")},
        budget={},
    )
    scheduler.submit_background(run2)
    await scheduler.wait_all()
    done2 = await store.get_run(run2)
    assert done2 is not None and done2["status"] == RunStatus.DONE.value
    assert vision.analyze_calls == vision_before  # 100% cache hit!


@pytest.mark.asyncio
async def test_bgm_workflow_pauses_for_human_after_max_2_review_revisions(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "bgm_esc.db")
    await store.init()

    src_video = _make_test_video(tmp_path / "source_esc.mp4", duration_sec=2.5)
    always_fail = {
        "verdict": "fail",
        "score": 4.0,
        "blocking_issues": ["情绪张力持续不匹配"],
        "non_blocking_issues": [],
        "evidence_checked": ["preview"],
        "recommended_next_step": "revise",
    }
    vision = _MockVisionProvider(review_verdicts=[always_fail, always_fail, always_fail])
    audio = _MockAudioProvider(tmp_path / "audio_esc", use_async_poll=False)
    media_pool = MediaPoolProvider(max_workers=2)

    router = CapabilityRouter(registry_path=tmp_path / "unused.yaml")
    for prov in (vision, audio, media_pool):
        router.register_provider(prov.name, prov)
    router.update_route_hot(CapabilityType.VISION_ANALYZE.value, [vision.name])
    router.update_route_hot(CapabilityType.AUDIO_GENERATE.value, [audio.name])
    router.update_route_hot(CapabilityType.MEDIA_PROCESS.value, [media_pool.name])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=10)
    register_all_workflows(scheduler, skills_dir="skills")

    run_id = await store.create_run(
        "bgm",
        scheduler.graphs["bgm"].entry_node,
        {"input_video": str(src_video), "work_dir": str(tmp_path / "run_esc")},
        budget={},
    )
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    rec = await store.get_run(run_id)
    assert rec is not None
    assert rec["status"] == RunStatus.WAITING_APPROVAL.value
    assert rec["state"]["review_round"] == 2
    assert rec["state"]["review_escalated"] is True
    assert vision.review_calls == 3  # Initial + 2 bounded revisions -> stop & escalate to human


@pytest.mark.asyncio
async def test_dub_workflow_speech_rate_validation_bg_mix_and_genre_routing(tmp_path: Path) -> None:
    # Pure deterministic formula unit check first
    bad = validate_dub_speech_rates(
        [{"line_id": "1", "duration_sec": 2.0}],
        [{"line_id": "1", "zh_text": "这句话实在太长了绝对会变成机关枪语速"}],
    )
    assert len(bad) == 1 and bad[0]["reason"] == "too_fast"
    good = validate_dub_speech_rates(
        [{"line_id": "1", "duration_sec": 2.0}],
        [{"line_id": "1", "zh_text": "这波反转太绝啦"}],
    )
    assert good == []

    store = StateStore(db_path=tmp_path / "dub.db")
    await store.init()

    src_video = _make_test_video(tmp_path / "variety.mp4", duration_sec=3.0)
    vision = _MockVisionProvider()
    llm = _MockLLMProvider()
    audio = _MockAudioProvider(tmp_path / "dub_audio")
    media_pool = MediaPoolProvider(max_workers=2)

    router = CapabilityRouter(registry_path=tmp_path / "unused.yaml")
    for prov in (vision, llm, audio, media_pool):
        router.register_provider(prov.name, prov)
    router.update_route_hot(CapabilityType.VISION_ANALYZE.value, [vision.name])
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, [llm.name])
    router.update_route_hot(CapabilityType.AUDIO_SEPARATE.value, [audio.name])
    router.update_route_hot(CapabilityType.AUDIO_DUB.value, [audio.name])
    router.update_route_hot(CapabilityType.MEDIA_PROCESS.value, [media_pool.name])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=10)
    register_all_workflows(scheduler, skills_dir="skills")

    # 1. Korean Variety genre: must separate stems, reject fast attempt 0 -> pass attempt 1 -> omni-dubbing + bg mix
    run_var = await store.create_run(
        "dub",
        scheduler.graphs["dub"].entry_node,
        {"input_video": str(src_video), "genre": "variety", "work_dir": str(tmp_path / "dub_var")},
        budget={},
    )
    scheduler.submit_background(run_var)
    await scheduler.wait_all()

    rec_var = await store.get_run(run_var)
    assert rec_var is not None
    assert rec_var["status"] == RunStatus.DONE.value
    assert llm.calls == 2  # Attempt 0 rejected by 3.5-4.8 cps formula, Attempt 1 passed!
    assert audio.sep_calls == 1
    assert rec_var["state"]["dub_route_mode"] == "omni_dubbing_with_bg_mix"
    assert audio.last_dub_payload["scenario"] == "omni-dubbing"
    assert Path(rec_var["state"]["srt_path"]).is_file()
    assert rec_var["state"]["gate_report"]["passed"] is True

    # 2. Interview genre: routes directly to video_translate
    run_int = await store.create_run(
        "dub",
        scheduler.graphs["dub"].entry_node,
        {"input_video": str(src_video), "genre": "interview", "work_dir": str(tmp_path / "dub_int")},
        budget={},
    )
    scheduler.submit_background(run_int)
    await scheduler.wait_all()

    rec_int = await store.get_run(run_int)
    assert rec_int is not None
    assert rec_int["status"] == RunStatus.DONE.value
    assert rec_int["state"]["dub_route_mode"] == "video_translate"
    assert audio.last_dub_payload["mode"] == "video_translate"


@pytest.mark.asyncio
async def test_drama_workflow_asset_reuse_audio_first_hero_approval_and_quota_block(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "drama.db")
    await store.init()

    # Pre-seed character asset in structured_facts so sync_global_assets must reuse it (0 image calls for 林晚!)
    cached_char_png = _make_test_png(tmp_path / "existing_linwan.png", color="0x0F172A")
    await store.put_fact(
        "assets.characters",
        "林晚",
        {"name": "林晚", "artifact_path": str(cached_char_png), "prompt": "cached"},
    )

    llm = _MockLLMProvider(drama_hero_count=1)
    audio = _MockAudioProvider(tmp_path / "drama_audio")
    vis_gen = _MockVisualGenProvider(tmp_path / "drama_vis")
    media_pool = MediaPoolProvider(max_workers=2)

    router = CapabilityRouter(registry_path=tmp_path / "unused.yaml")
    for prov in (llm, audio, vis_gen, media_pool):
        router.register_provider(prov.name, prov)
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, [llm.name])
    router.update_route_hot(CapabilityType.AUDIO_GENERATE.value, [audio.name])
    router.update_route_hot(CapabilityType.IMAGE_GENERATE.value, [vis_gen.name])
    router.update_route_hot(CapabilityType.VIDEO_GENERATE.value, [vis_gen.name])
    router.update_route_hot(CapabilityType.MEDIA_PROCESS.value, [media_pool.name])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=10)
    register_all_workflows(scheduler, skills_dir="skills")

    run_id = await store.create_run(
        "drama",
        scheduler.graphs["drama"].entry_node,
        {
            "novel_text": "雨夜古巷，林晚执剑立于檐下，命运齿轮骤然转动。",
            "work_dir": str(tmp_path / "drama_run"),
            "width": 640,
            "height": 360,
        },
        budget={"limits": {"hero_video_shots": 3}},
    )
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    # Must pause at approve_hero_shots BEFORE calling expensive video.generate!
    paused = await store.get_run(run_id)
    assert paused is not None
    assert paused["status"] == RunStatus.WAITING_APPROVAL.value
    assert paused["current_node"] == "generate_hero_shots"
    assert vis_gen.video_calls == 0  # Zero paid hero video calls before approval!
    # Character 林晚 reused from structured_facts; only scene 古巷雨夜 + 1 standard shot frame generated = 2 images
    assert vis_gen.image_calls == 2
    assert paused["state"]["resolved_assets"]["characters"]["林晚"] == str(cached_char_png)
    # Audio-first timeline locked exact ms onto every shot
    shots = paused["state"]["script"]["segments"][0]["shots"]
    assert all(s.get("duration_ms", 0) >= 500 for s in shots)

    # Approve hero shots -> generates 1 hero shot -> pauses at human_preview_checkpoint
    approvals = await store.list_approvals(status="PENDING")
    assert len(approvals) == 1
    await store.resolve_approval(approvals[0]["approval_id"], True, "批准生成 1 个高潮镜头")
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    preview_wait = await store.get_run(run_id)
    assert preview_wait is not None
    assert preview_wait["status"] == RunStatus.WAITING_APPROVAL.value
    assert preview_wait["current_node"] == "mix_assemble_and_gate"
    assert vis_gen.video_calls == 1
    assert preview_wait["budget"]["used"]["hero_video_shots"] == 1

    # Approve preview checkpoint -> mixes with sidechain ducking + loudnorm + gate_check -> DONE
    approvals2 = await store.list_approvals(status="PENDING")
    assert len(approvals2) == 1
    await store.resolve_approval(approvals2[0]["approval_id"], True, "预览满意，继续合片")
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    done = await store.get_run(run_id)
    assert done is not None
    assert done["status"] == RunStatus.DONE.value
    assert done["state"]["gate_report"]["passed"] is True
    assert Path(done["state"]["final_output_path"]).is_file()

    # Quota block verification: 4 hero shots with strict limit 3 -> ESCALATED immediately (0 retries, 0 video calls)
    llm_over = _MockLLMProvider(drama_hero_count=4)
    router.register_provider(llm_over.name, llm_over)
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, [llm_over.name])
    video_calls_before = vis_gen.video_calls
    run_over = await store.create_run(
        "drama",
        scheduler.graphs["drama"].entry_node,
        {
            "novel_text": "测试超配额剧本",
            "work_dir": str(tmp_path / "drama_over"),
            "strict_hero_quota_error": True,
        },
        budget={"limits": {"hero_video_shots": 3}},
    )
    scheduler.submit_background(run_over)
    await scheduler.wait_all()

    over = await store.get_run(run_over)
    assert over is not None
    assert over["status"] == RunStatus.ESCALATED.value
    assert "配额上限" in str((over["state"].get("last_error") or {}).get("error"))
    assert vis_gen.video_calls == video_calls_before


def test_control_plane_registers_phase4b_workflows_rest(tmp_path: Path) -> None:
    registry_copy = tmp_path / "registry.yaml"
    shutil.copy2("plugins/registry.yaml", registry_copy)
    cp_app = create_control_plane_app(
        db_path=tmp_path / "cp.db",
        registry_path=registry_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )
    with TestClient(cp_app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        hdata = health.json()
        assert hdata["status"] == "ok"
        assert {"bgm", "dub", "drama"}.issubset(set(hdata["workflows"]))

        wfs = client.get("/api/v1/workflows")
        assert wfs.status_code == 200
        wf_map = {w["name"]: w for w in wfs.json()}
        assert wf_map["bgm"]["entry_node"] == "probe_and_strip"
        assert wf_map["dub"]["entry_node"] == "probe_and_slice"
        assert wf_map["drama"]["entry_node"] == "breakdown_script"
