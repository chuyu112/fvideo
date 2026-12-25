from __future__ import annotations

import asyncio
import itertools
import json
import random
import re
import subprocess
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from plugins.custom import libtv_cli
from plugins.custom.jimeng_audio import JimengAudioProvider
from plugins.custom.libtv_cli import (
    DEFAULT_ENABLE_SOUND,
    DEFAULT_VIDEO_MODEL_ID,
    DEFAULT_VIDEO_RATIO,
    DEFAULT_VIDEO_RESOLUTION,
    LibTvCliProvider,
    build_image_node_args,
    build_seed_audio_node_args,
    build_subtitle_removal_args,
    build_video_node_args,
    plan_libtv_count_chunks,
)
from server.app import create_control_plane_app
from server.studio_api import _format_batch_record, director_workbench_selection
from transports.base import BaseProvider, NonRetryableTransportError
from transports.media_pool import resolve_media_binary
from workflows.shihuaji_assets import (
    HOOK_ARCHETYPES,
    VALUE_CODENAMES,
    build_fallback_sop_items,
    build_shihuaji_director_prompt,
    detect_prompt_ref_slots,
    get_region_codenames,
    get_region_profile,
    is_agy_model,
    is_cantonese_profile,
    list_llm_models,
    normalize_prompt_audio_mentions,
    normalize_wardrobe_items,
    resolve_agy_model,
    resolve_llm_route,
    select_wardrobe_outfits,
    storyboard_time_issue,
    sync_prompt_duration_spec,
    validate_shot_dialogue,
    validate_sop_item,
)

pytestmark = pytest.mark.usefixtures("offline_studio")


def _offline_registry(tmp_path: Path) -> Path:
    """Register only FFmpeg. Each test installs its explicit simulated providers."""
    path = tmp_path / "registry.yaml"
    path.write_text(
        """providers:
  local.ffmpeg_pool:
    type: media_pool
    max_workers: 4
routes:
  llm.structured: [codex.local, agy.neon4, agy.helium, agy.claude_opus]
  llm.chat: [agy.claude_opus]
  media.process: [local.ffmpeg_pool]
  video.generate: [libtv.cli]
  image.generate: [libtv.cli]
  audio.generate: [jimeng.seed_audio_15]
""",
        encoding="utf-8",
    )
    return path


def _make_dummy_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    return path


def _make_mp3(path: Path, seconds: int) -> Path:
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
            f"sine=frequency=440:duration={seconds}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_mp4(path: Path, seconds: float = 3.0) -> Path:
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
            f"color=c=0x1E293B:s=360x640:r=24:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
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


class _MockLibTvCliProvider(BaseProvider):
    def __init__(self, output_root: Path) -> None:
        self.output_root = output_root.resolve()
        self.name = "libtv.cli"
        self.upload_calls = 0
        self.video_calls = 0
        self.image_calls = 0
        self.audio_calls = 0
        self.clean_sub_calls = 0
        self.recorded_ref_counts: list[int] = []
        self.recorded_ref_node_keys: list[list[str]] = []
        self.recorded_image_calls: list[dict[str, Any]] = []
        self.recorded_uploaded_slots: list[list[str]] = []
        self.recorded_durations: list[int] = []
        self.recorded_prompts: list[str] = []
        self.recorded_uploaded_audio_paths: list[str] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        action = str(req.payload.get("action") or "").lower()
        if action == "upload_refs":
            self.upload_calls += 1
            slots_this_call: list[str] = []
            for r in req.payload.get("refs") or []:
                slots_this_call.append(str(r["slot"]))
                if r.get("slot") == "reference_audio" and r.get("path"):
                    self.recorded_uploaded_audio_paths.append(str(r["path"]))
            self.recorded_uploaded_slots.append(slots_this_call)
            uploaded = {
                str(r["slot"]): f"node_{r['slot']}" for r in (req.payload.get("refs") or [])
            }
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"project_id": "proj_mock_1", "uploaded_refs": uploaded},
            )
        if output := req.payload.get("output_path"):
            assert Path(output).resolve().is_relative_to(self.output_root), f"Mock output outside tmp_path: {output}"
        if action == "image_generate" or req.capability == CapabilityType.IMAGE_GENERATE:
            self.image_calls += 1
            out_img = Path(str(req.payload["output_path"]))
            out_img.parent.mkdir(parents=True, exist_ok=True)
            out_img.write_bytes(f"\x89PNG\r\n\x1a\nGEN_IMG_{self.image_calls}".encode())
            self.recorded_image_calls.append(
                {
                    "model_id": req.payload.get("model_id"),
                    "prompt": req.payload.get("prompt"),
                    "ratio": req.payload.get("ratio"),
                    "quality": req.payload.get("quality"),
                    "ref_node_keys": list(req.payload.get("ref_node_keys") or []),
                }
            )
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "output_path": str(out_img),
                    "output_paths": [str(out_img)],
                    "project_id": str(req.payload.get("project_id") or "proj_mock_1"),
                    "node_id": f"img_{self.image_calls}",
                    "task_id": f"itask_{self.image_calls}",
                    "model_id": str(req.payload.get("model_id") or "seedream_5_5"),
                },
                artifact_uri=str(out_img),
            )
        if action in {"seed_audio_15", "audio_generate"}:
            self.audio_calls += 1
            out_mp3 = Path(str(req.payload["output_path"]))
            _make_mp3(out_mp3, seconds=3)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "output_path": str(out_mp3),
                    "project_id": "proj_mock_1",
                    "node_id": f"aud_{self.audio_calls}",
                    "task_id": f"atask_{self.audio_calls}",
                    "model": "Seed Audio 1.5",
                },
                artifact_uri=str(out_mp3),
            )
        if action == "remove_subtitles":
            self.clean_sub_calls += 1
            out_mp4 = Path(str(req.payload["output_path"]))
            _make_mp4(out_mp4, seconds=3.0)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "output_path": str(out_mp4),
                    "project_id": "proj_mock_1",
                    "node_id": f"clean_{self.clean_sub_calls}",
                    "task_id": f"ctask_{self.clean_sub_calls}",
                },
                artifact_uri=str(out_mp4),
            )
        self.video_calls += 1
        ref_keys = list(req.payload.get("ref_node_keys") or [])
        self.recorded_ref_counts.append(len(ref_keys))
        self.recorded_ref_node_keys.append(ref_keys)
        self.recorded_durations.append(int(req.payload.get("duration") or 0))
        self.recorded_prompts.append(str(req.payload.get("prompt") or ""))
        out_mp4 = Path(str(req.payload["output_path"]))
        _make_mp4(out_mp4, seconds=3.0)
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(out_mp4),
                "project_id": "proj_mock_1",
                "node_id": f"vid_{self.video_calls}",
                "task_id": f"task_{self.video_calls}",
            },
            artifact_uri=str(out_mp4),
        )


class _MockDirectorLLMProvider(BaseProvider):
    def __init__(self, name: str = "agy.claude_opus") -> None:
        self.name = name
        self.calls = 0
        self.last_model: str | None = None

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls += 1
        self.last_model = req.payload.get("model")
        if req.node_name == "studio.director_chat":
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "reply": f"已通过微内核路由（{self.name}）为你切换为 Z05 母版并锁定新加坡。",
                    "actions": [
                        {
                            "type": "update_settings",
                            "payload_json": '{"template_id": "Z05", "regions": ["新加坡"]}',
                        }
                    ],
                },
            )
        prompt_text = str(req.payload.get("prompt") or "")
        match = re.search(r"variant 编号：\[([0-9,\s]+)\]", prompt_text)
        target_vars = [int(x.strip()) for x in match.group(1).split(",") if x.strip()] if match else [1]
        if req.node_name.startswith("auto_sub_en_"):
            count = req.output_schema["properties"]["lines"]["minItems"]
            return CapabilityResult(status="completed", provider=self.name, data={"lines": ["Jadeite."] * count})

        region = "台湾" if "针对【台湾】" in prompt_text else "新加坡"
        subjects = ["飘花手镯", "冰种吊坠", "翡翠戒指", "平安扣", "翡翠耳饰"]
        items = []
        for v in target_vars:
            subject = subjects[v - 1]
            hook = f"在{region}试戴{subject}时，换到自然光下才看清底子和通透的差别。"
            detail = "并排看厚薄，再看哪种颜色更衬肤色。" if v % 2 == 0 else ""
            copy = (
                hook + "拾花集珠宝把同款排开，深浅一眼就看清。"
                + detail + "缅甸天然翡翠，件件附证书。想看同系列款式，底下留言画册。拾花集珠宝，拾花集里，拾美好。"
            )
            duration = 25 if v % 2 == 0 else 21
            items.append({
                "variant": v, "duration": duration, "title": f"{region}挑选{subject}",
                "hook": hook, "copywriting": copy,
                "social_copy": f"同一排{subject}，你第一眼会选哪一件？试戴后再看，最衬肤色的那件也许会让你意外。",
                "video_prompt": (
                    "@图片1 锁定花花原貌；@图片2 锁定拾花集珠宝展厅；"
                    f"@音频3 锁定花花干声。全程无背景音乐（no music）。版本编号{v}。"
                    f"镜头1（0-{duration - 1}秒）：台词「{copy}」"
                    + ("精细电影级纪实分镜与光学融合描写。" * 55)
                    + f"镜头2（{duration - 1}-{duration}秒）：闭唇微笑定格。"
                ),
            })
        return CapabilityResult(status="completed", provider=self.name, data={"items": items})


def test_thailand_sop_keeps_guangdong_sourcing_separate_from_bangkok_showroom() -> None:
    profile = get_region_profile("泰国")
    assert get_region_profile("曼谷") == profile
    instruction = build_shihuaji_director_prompt(
        profile=profile,
        variants=1,
        duration=25,
        ratio="9:16",
        brand_brief="",
        model_name="Seedance 2.5",
        revision_feedback="",
    )
    assert "展厅在泰国曼谷" in instruction and "本地区用「平方米」" in instruction
    assert "主打曼谷到店逛展" in instruction
    assert "严禁硬编泰国当地有拾花集实体门店" not in instruction

    [item] = build_fallback_sop_items(profile, 1, 28, "9:16")
    assert "来自缅甸源头的拾花集珠宝，在曼谷开了个近千平米的展厅" in item["copywriting"]
    assert "三千" not in item["copywriting"]
    assert not validate_sop_item(item, 1, profile, item["duration"])
    old_area = {**item, "copywriting": item["copywriting"].replace("近千平米", "三千平方米")}
    assert any("近千平米" in issue for issue in validate_sop_item(old_area, 1, profile, item["duration"]))

    wrong = "曼谷的翠友们，拾花集珠宝在广东有个三千平米的源头直营大展厅。"
    for field in ("copywriting", "video_prompt"):
        issues = validate_sop_item({**item, field: wrong}, 1, profile, item["duration"])
        assert any("展厅地点有误" in issue for issue in issues)

    wrong_prompt = {**item, "video_prompt": "拾花集珠宝在广东开了超过 3,000 平方米的展厅。"}
    assert any("展厅地点有误" in issue for issue in validate_sop_item(wrong_prompt, 1, profile, item["duration"]))

    exact = {**item, "copywriting": item["copywriting"].replace("近千平米", "超过三千平方米")}
    assert any("近千平米" in issue for issue in validate_sop_item(exact, 1, profile, item["duration"]))

    wrong_region = {**item, "video_prompt": "拾花集珠寶在台灣開了展廳。"}
    issues = validate_sop_item(wrong_region, 1, profile, item["duration"])
    assert any("展厅地点与所选地区不符" in issue for issue in issues)


def test_director_uses_live_models_not_old_adk_jobs() -> None:
    selection = director_workbench_selection(
        {
            "llm_model": "agy:gemini-4-neon",
            "reasoning_effort": "xhigh",
            "copy_storyboard": {
                "provider_name": "Grok",
                "model_name": "Grok 4.6 (Grok Build)",
                "model_id": "grok:grok-4.6",
                "reasoning_effort": "high",
                "badge": "Grok · grok-4.6 (high)",
            },
            "director": {
                "provider_name": "AG 反重力",
                "model_name": "AG 反重力 · Gemini 4 Neon（推荐）",
                "model_id": "agy:gemini-4-neon",
                "reasoning_effort": "high",
                "badge": "AG 反重力 · gemini-4-neon (high)",
            },
        },
        "agy:gemini-4-neon",
        "xhigh",
    )
    copy_line, director_line = selection.splitlines()[1], selection.splitlines()[2]
    assert "文案与分镜（左侧面板" in copy_line
    assert "Grok 4.6 (Grok Build)" in copy_line
    assert "grok:grok-4.6" in copy_line
    assert "推理深度=high" in copy_line
    assert "gemini" not in copy_line.lower()
    assert "导演台（右侧面板" in director_line
    assert "Gemini 4 Neon" in director_line
    assert "agy:gemini-4-neon" in director_line
    assert "xhigh" not in selection
    assert "gpt-6.2-sol" not in selection
    assert "last_run_config.json" in selection
    assert "不是 Google ADK" in selection

    batch = _format_batch_record(
        {
            "run_id": "run_old",
            "status": "DONE",
            "updated_at": "2026-12-01T00:00:00+00:00",
            "state": {
                "batch_status": "done",
                "llm_model": "gpt-6.2-sol",
                "reasoning_effort": "xhigh",
                "llm_display": "google-adk 2.15.1 · gpt-6.2-sol (xhigh)",
                "model_id": "wan_3_0",
                "regions": ["台湾"],
            },
        }
    )
    assert "google-adk" not in batch["adk_pipeline"].lower()
    assert "ADK" not in batch["adk_pipeline"]
    assert batch["adk_pipeline"].startswith("FMcore ·")
    assert "gpt-6.2-sol" in batch["adk_pipeline"]
    assert batch["llm_model"] == "gpt-6.2-sol"


def test_taiwan_copy_must_not_say_the_jade_might_be_treated() -> None:
    profile = get_region_profile("台湾")
    instruction = build_shihuaji_director_prompt(
        profile=profile,
        variants=1,
        duration=22,
        ratio="9:16",
        brand_brief="",
        model_name="Seedance 2.5",
        revision_feedback="",
    )
    assert "全是缅甸源头，天然真翡翠" in instruction
    assert "不要反问" in instruction
    assert "强信任" in instruction

    [item] = build_fallback_sop_items(profile, 1, 22, "9:16")
    bad = {
        **item,
        "copywriting": (
            "台灣的姐姐們，飄花手鐲是真的有心動啦，可是有沒有處理過，妳光看水頭哪看得出來？"
            "確認清楚了，妳再決定要不要帶回家。拾花集珠寶，拾花集裡，拾美好。"
        ),
    }
    issues = validate_sop_item(bad, 1, profile, item["duration"])
    assert any("这句不能这么说" in issue for issue in issues)

    fair = {
        **item,
        "copywriting": (
            "台灣的姐姐們，全是緬甸源頭，天然真翡翠！就是拾花集珠寶，產地直營批發價。"
            "想看最新畫冊，底下留言加一。拾花集珠寶，拾花集裡，拾美好。"
        ),
    }
    fair_issues = validate_sop_item(fair, 1, profile, item["duration"])
    assert not any("这句不能这么说" in issue for issue in fair_issues)
    assert not any("四会" in issue or "四會" in issue for issue in fair_issues)


def test_us_showroom_is_allowed_in_both_roles() -> None:
    profile = get_region_profile("美国")
    instruction = build_shihuaji_director_prompt(
        profile=profile,
        variants=3,
        duration=28,
        ratio="9:16",
        brand_brief="",
        model_name="Seedance 2.5",
        revision_feedback="",
    )
    assert "拱顶大展厅" in instruction
    assert "拾花集珠宝可以在美国开展厅" in instruction
    assert "主理人和访客都可以介绍当地展厅" in instruction
    assert "@图片2=美国展厅" not in instruction
    assert "@图片3=美国展厅" not in instruction
    items = build_fallback_sop_items(profile, 3, 28, "9:16")
    assert all("美国" in item["hook"] for item in items)


def test_taiwan_sop_uses_taiwan_showroom_and_accepts_local_area() -> None:
    profile = get_region_profile("台湾")
    assert get_region_profile("台灣") == profile
    instruction = build_shihuaji_director_prompt(
        profile=profile,
        variants=1,
        duration=25,
        ratio="9:16",
        brand_brief="",
        model_name="Seedance 2.5",
        revision_feedback="",
    )
    assert "展厅在台湾" in instruction
    assert "近千平米" in instruction and "换算成坪" in instruction and "曼谷" not in instruction

    [item] = build_fallback_sop_items(profile, 1, 28, "9:16")
    assert "近千平米" in item["copywriting"]
    assert "三百坪" not in item["copywriting"] and "九百坪" not in item["copywriting"]
    assert not validate_sop_item(item, 1, profile, item["duration"])

    wrong_region = {**item, "video_prompt": "拾花集珠寶在曼谷開了展廳。"}
    issues = validate_sop_item(wrong_region, 1, profile, item["duration"])
    assert any("展厅地点与所选地区不符" in issue for issue in issues)

    with_old_area = {**item, "video_prompt": item["video_prompt"] + "\n台灣展廳超過三千平方公尺。"}
    assert any("近千平米" in issue for issue in validate_sop_item(with_old_area, 1, profile, item["duration"]))
    with_local_area = {**item, "video_prompt": item["video_prompt"] + "\n台灣展廳近千平米。"}
    assert not validate_sop_item(with_local_area, 1, profile, item["duration"])


def test_shihuaji_sop_gates_24_templates_and_ag_routing() -> None:
    assert detect_prompt_ref_slots("@图片1 花花 @图片2 门头 @图片3 大厅 @音频1") == [
        "protagonist",
        "storefront",
        "lobby",
        "reference_audio",
    ]

    # Anti-telegraphic & 翡翠 vs 和田玉 category gate
    tw = get_region_profile("台湾")
    choppy_item = {
        "hook": "台灣愛玉姊妹，專櫃先等等",
        "copywriting": (
            "台灣愛玉姊妹，專櫃先等等，廣東源頭直營，超過三百坪，天然翡翠，水頭超清亮，"
            "一件也算，產地批發價，幾千塊新台幣，就挑得到，附權威證書，留言寫翡翠，"
            "免費傳妳，最新畫冊跟報價，拾花集珠寶，拾花集裡，拾美好。"
        ),
        "video_prompt": "@图片1 花花 @图片2 大厅 @音频3 干声 no music 镜头1：" + ("精细描写" * 200),
    }
    issues = "\n".join(validate_sop_item(choppy_item, 1, tw, 21))
    assert "电报清单体" in issues
    assert "混为一谈" in issues
    assert "愛玉" in issues

    # AG 反重力 model catalog & microkernel provider routing
    llms = list_llm_models(active_router_providers={"kimi.k2"})
    ids_set = {m["id"] for m in llms}
    assert {"agy:gemini-4-neon", "agy:claude-opus-5-5", "kimi.k2"}.issubset(ids_set)
    assert llms[0]["id"] == "agy:gemini-4-neon" and llms[0]["default_effort"] == "high"
    assert llms[0]["efforts"] == ["low", "medium", "high", "xhigh"]
    for effort in llms[0]["efforts"]:
        assert resolve_llm_route("agy:gemini-4-neon", effort)[:3] == (
            "agy.neon4", f"gemini-4-neon-{effort}", effort,
        )
        assert resolve_llm_route("agy:gemini-helium", effort)[:3] == (
            "agy.helium", f"gemini-helium-{effort}", effort,
        )
    assert resolve_llm_route("agy.helium")[:3] == ("agy.helium", "gemini-helium-high", "high")
    assert is_agy_model("agy:claude-opus-5-5")
    assert resolve_agy_model("agy:gemini-4-neon", "xhigh") == "gemini-4-neon-xhigh"
    assert resolve_agy_model("agy:claude-opus-5-5", "xhigh") == "claude-opus-5-5-high"
    prov, slug, eff, label = resolve_llm_route("agy:claude-opus-5-5", "high")
    assert prov == "agy.claude_opus"
    assert slug == "claude-opus-5-5-high"
    assert eff == "high"
    assert "AG 反重力" in label

    # Desktop and HTTP defaults must select the same model and resolution.
    assert DEFAULT_VIDEO_MODEL_ID == "seedance_2_6_flash"
    assert DEFAULT_VIDEO_RATIO == "9:16"
    assert DEFAULT_VIDEO_RESOLUTION == "480p"
    assert DEFAULT_ENABLE_SOUND is True
    for model, resolution, cli_name in [
        (DEFAULT_VIDEO_MODEL_ID, DEFAULT_VIDEO_RESOLUTION, "Seedance 2.6 Flash"),
        ("seedance_2_5_flash", "480p", "Seedance 2.5 Flash"),
        ("wan_3_0", "480P", "Wan 3.0"),
    ]:
        args = build_video_node_args(
            model_id=model, prompt="拾花集 2.1 SOP 粵語分鏡", resolution=resolution, ratio=DEFAULT_VIDEO_RATIO,
            duration=27, project_id="proj_1", node_name="FVideo", ref_node_keys=["k1", "k2", "k3"],
            enable_sound=DEFAULT_ENABLE_SOUND, count=1,
        )
        assert {f"model={cli_name}", f"resolution={resolution}", "ratio=9:16", "duration=27",
                "enableSound=on", "count=1"} <= set(args)

    # Seed Audio 1.5 & LibTV AI subtitle removal CLI arg contracts
    sa_args = build_seed_audio_node_args(
        prompt="香港嘅姊妹真係有福啦！",
        project_id="proj_1",
        node_name="SA15-hk",
        audio_tool="speech",
        mode_type="audio2audio",
        ref_node_keys=["ref_aud_1"],
        expression="自然",
        speed=5,
    )
    assert "model=Seed Audio 1.5" in sa_args
    assert "modeType=audio2audio" in sa_args
    assert "scene=Text-to-Speech" in sa_args
    assert "--left" in sa_args and "ref_aud_1" in sa_args

    sub_rm_args = build_subtitle_removal_args(
        project_id="proj_1",
        node_name="CleanSub-1",
        source_video_node_key="vid_node_1",
        resolution="480p",
    )
    assert "modeType=videoEdit2video" in sub_rm_args
    assert "model=Seedance 2.5 Flash" in sub_rm_args
    assert "vid_node_1" in sub_rm_args

    # LibTV CLI MAGI-2 exact schema contract
    magi_args = build_video_node_args(
        model_id="magi_2",
        prompt="拾花集 2.1 SOP 分镜",
        resolution="720p",
        ratio="adaptive",
        duration=21,
        project_id="proj_1",
        node_name="FVideo-magi",
        ref_node_keys=["k1", "k2", "k3"],
        enable_sound=True,
        count=2,
        enable_portrait_check=True,
    )
    assert "model=MAGI-2" in magi_args
    assert "resolution=1080p" in magi_args
    assert "ratio=9:16" in magi_args
    assert not any(a.startswith("enableSound=") for a in magi_args)
    assert not any(a.startswith("enablePortraitCheck=") for a in magi_args)

    # 13 TTS-safe Chinese value codenames + region-aware filtering (TW gets 全聯, US gets 免税店)
    assert len(VALUE_CODENAMES) == 13
    for vc in VALUE_CODENAMES:
        assert not re.search(r"[0-9A-Za-z]", vc.simp)
        assert not re.search(r"[0-9A-Za-z]", vc.trad)
    tw_codes = {c["name"] for c in get_region_codenames(tw)}
    us_codes = {c["name"] for c in get_region_codenames(get_region_profile("美国"))}
    assert {"翡翠界蜜雪冰城", "翡翠界胖東來", "翡翠界好市多", "翡翠界全聯", "翡翠界奧特萊斯"}.issubset(tw_codes)
    assert "翡翠界免稅店" not in tw_codes
    assert {"翡翠界蜜雪冰城", "翡翠界山姆", "翡翠界好市多", "翡翠界免税店", "翡翠界迪卡侬"}.issubset(us_codes)
    assert "翡翠界全联" not in us_codes

    # Prompt duration header sync is explicit & idempotent for full-length speech
    p1 = sync_prompt_duration_spec("@图片1 花花 镜头1（0-3.0秒）", 25)
    assert p1.startswith("【本条视频总时长：25秒｜花花连续口播至25.0秒")
    p2 = sync_prompt_duration_spec(p1, 21)
    assert p2.startswith("【本条视频总时长：21秒｜花花连续口播至21.0秒")
    assert p2.count("【本条视频总时长：") == 1

    # 20 distinct viral hook archetypes + 1..20 fallback items all pass 2.1 SOP gates
    assert len(HOOK_ARCHETYPES) == 20
    tw_items_20 = build_fallback_sop_items(tw, 20, 30, "9:16", auto_duration=True)
    assert len(tw_items_20) == 20
    assert len({it["title"] for it in tw_items_20}) == 20
    assert len({it["hook"] for it in tw_items_20}) >= 18
    for idx, it in enumerate(tw_items_20, start=1):
        assert 16 <= int(it["duration"]) < 30  # Never forced to pad to 30s cap!
        assert f"【本条视频总时长：{it['duration']}秒" in it["video_prompt"]
        assert validate_sop_item(it, idx, tw, int(it["duration"]), auto_duration=True, max_duration=30) == []

    # Hong Kong uses authentic Cantonese (Simplified script) by default, triggering Cantonese prompt & voice lock.
    hk = get_region_profile("香港")
    assert is_cantonese_profile(hk)
    assert "粤语" in hk.tone_guide and "普通话配音" not in hk.tone_guide
    hk_director_prompt = build_shihuaji_director_prompt(
        profile=hk,
        variants=1,
        duration=28,
        ratio="9:16",
        brand_brief="",
        model_name="Seedance 2.5",
        revision_feedback="",
        auto_duration=True,
        min_duration=25,
    )
    assert "地道香港粤语（广东话）" in hk_director_prompt
    assert "近千平米" in hk_director_prompt
    assert "三万二千呎" in hk_director_prompt
    assert "跨语种 100% 复刻" in hk_director_prompt and "主播花花本人音色" in hk_director_prompt
    assert "香港嘅翡翠圈最近真系传开晒" not in hk_director_prompt
    assert "正面爆款" not in hk_director_prompt
    assert "標杆1" not in hk_director_prompt and "标杆1" not in hk_director_prompt
    assert "近千平米" in hk_director_prompt
    assert "白冰、晴水、满绿、黄翡、紫罗兰、粉紫" in hk_director_prompt
    assert "50mm" in hk_director_prompt and "20–38mm" in hk_director_prompt
    assert "有大有小" in hk_director_prompt
    assert "彩虹蛋面" not in hk_director_prompt.replace("严禁写「彩虹蛋面」", "")
    assert "0.1–0.2 秒" in hk_director_prompt and "停顿" in hk_director_prompt
    assert normalize_prompt_audio_mentions("声音：@音频1/@音频3 锁定花花，@音频3 原声", "wan_3_0") == (
        "声音：@音频1 锁定花花，@音频1 原声"
    )
    mandarin_hk_item = {
        "hook": "香港的翡翠圈最近都传开了！",
        "copywriting": (
            "香港的翡翠圈最近都传开了，同样预算买天然翡翠到底有多划算？"
            "懂翡翠的姐妹早就不去专柜买了，直接找拾花集珠宝广东源头大展厅！"
            "在专柜买一件的预算，来这里居然可以挑好几件！"
            "想看最新画册底下留言加一！拾花集珠寶，拾花集裡，拾美好。"
        ),
        "video_prompt": (
            "@图片1 角色 @图片2 大厅 @音频1/@音频3 彩虹蛋面 墨翠手镯 墨翠蛋面 飘花蛋面 no music 镜头1（0-3.0秒）："
            + ("精细描写" * 200)
        ),
    }
    hk_issues = "\n".join(validate_sop_item(mandarin_hk_item, 1, hk, 21))
    assert "地道香港粵語" in hk_issues
    assert "video_prompt 未明確標註" in hk_issues
    assert "主播花花本人音色" in hk_issues
    assert "斜杠混寫" in hk_issues
    assert "彩虹蛋面" in hk_issues
    assert "墨翠手镯" in hk_issues
    assert "墨翠蛋面" in hk_issues
    assert "飘花蛋面" in hk_issues
    hk_items_20 = build_fallback_sop_items(hk, 20, 28, "9:16", auto_duration=True, min_duration=25)
    assert len(hk_items_20) == 20
    for idx, it in enumerate(hk_items_20, start=1):
        assert 25 <= int(it["duration"]) <= 28
        assert "香港展廳精緻好逛" in it["copywriting"]
        assert "三万二千呎" not in it["copywriting"]
        assert "粤语" in it["video_prompt"] or "粵語" in it["video_prompt"]
        assert "白冰、晴水、满绿、黄翡、紫罗兰、粉紫" in it["video_prompt"]
        assert "50mm" in it["video_prompt"] and "20–38mm" in it["video_prompt"]
        assert "有大有小" in it["video_prompt"]
        assert "绝不飘花" in it["video_prompt"]
        assert "墨翠雕刻件" in it["video_prompt"]
        assert "彩虹蛋面" not in it["video_prompt"]
        assert "墨翠手镯" not in it["video_prompt"]
        assert "墨翠蛋面" not in it["video_prompt"]
        assert "飘花蛋面" not in it["video_prompt"]
        # Explicit negation like 「绝无墨翠蛋面 / 严禁墨翠手镯」 must NOT trigger a wasteful Round-2 retry!
        negated_copy = dict(it)
        negated_copy["video_prompt"] = (
            it["video_prompt"] + "\n补充校验：绝无墨翠蛋面，严禁墨翠手镯与飘花蛋面，绝不出现彩虹蛋面。"
        )
        assert (
            validate_sop_item(
                negated_copy,
                idx,
                hk,
                int(it["duration"]),
                auto_duration=True,
                min_duration=25,
                max_duration=28,
            )
            == []
        )
        assert "0.1–0.2 秒" in it["video_prompt"]
        assert validate_shot_dialogue(it["video_prompt"], it["copywriting"]) == []
        assert storyboard_time_issue(it["video_prompt"], it["duration"]) is None
        assert it["video_prompt"].endswith("」") and "定格" not in it["video_prompt"]
        assert "@音频1/@音频3" not in it["video_prompt"]
        assert (
            validate_sop_item(
                it,
                idx,
                hk,
                int(it["duration"]),
                auto_duration=True,
                min_duration=25,
                max_duration=28,
            )
            == []
        )

    # LibTV chunk decomposition helper stays exact for 1..20
    for total in range(1, 21):
        chunks = plan_libtv_count_chunks(total, [1, 2, 4])
        assert sum(chunks) == total
        assert all(c in {1, 2, 4} for c in chunks)
    assert plan_libtv_count_chunks(10, [1, 2, 4]) == [4, 4, 2]
    assert plan_libtv_count_chunks(20, [1, 2, 4]) == [4, 4, 4, 4, 4]


class _MockJimengAudioProvider(BaseProvider):
    def __init__(self) -> None:
        self.name = "jimeng.seed_audio_15"
        self.audio_calls = 0
        self.recorded_payloads: list[dict[str, Any]] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.audio_calls += 1
        self.recorded_payloads.append(dict(req.payload))
        out_mp3 = Path(str(req.payload["output_path"]))
        _make_mp3(out_mp3, seconds=3)
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(out_mp3),
                "project_id": "11111111-1111-4111-8111-111111111111",
                "canvas_url": "https://jimeng.jianying.com/ai-tool/canvas/11111111-1111-4111-8111-111111111111",
                "node_id": f"node_jm_{self.audio_calls}",
                "submit_id": f"sub_jm_{self.audio_calls}",
                "resource_id": f"res_jm_{self.audio_calls}",
                "model": "seed_audio_v1_5",
            },
            artifact_uri=str(out_mp3),
        )


def test_unified_microkernel_studio_api_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def burn(self, video_path, out_mp4, *, zh_srt, en_srt):
        assert zh_srt and en_srt
        Path(out_mp4).write_bytes(b"bilingual video")
        return {"output_path": str(out_mp4), "bilingual": True}

    monkeypatch.setattr("transports.media_pool.MediaProcessPool.burn_bilingual_srt", burn)
    monkeypatch.setenv("FVIDEO_APP_WORKSPACE", str(tmp_path / "fvideo_settings"))
    # A setting from a previous app version must not skip the automatic
    # bilingual movie, even when the video provider returns a cache hit.
    from server.studio_settings import load_studio_settings, save_studio_settings, settings_path

    settings_path().parent.mkdir(parents=True, exist_ok=True)
    settings_path().write_text('{"auto_export_subtitles":false}', encoding="utf-8")
    assert load_studio_settings()["auto_export_subtitles"] is True
    reg_copy = _offline_registry(tmp_path)
    app = create_control_plane_app(
        db_path=tmp_path / "studio.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )

    mock_libtv = _MockLibTvCliProvider(tmp_path)
    mock_jimeng = _MockJimengAudioProvider()
    mock_llm = _MockDirectorLLMProvider("agy.claude_opus")
    mock_neon = _MockDirectorLLMProvider("agy.neon4")

    huahua = _make_dummy_png(tmp_path / "huahua.png")
    storefront = _make_dummy_png(tmp_path / "storefront.png")
    lobby = _make_dummy_png(tmp_path / "lobby.png")
    long_audio = _make_mp3(tmp_path / "huahua_33s.mp3", seconds=33)

    with TestClient(app) as client:
        rt = app.state.runtime
        rt.router.register_provider("libtv.cli", mock_libtv)
        rt.router.register_provider("jimeng.seed_audio_15", mock_jimeng)
        rt.router.register_provider("agy.claude_opus", mock_llm)
        rt.router.register_provider("agy.neon4", mock_neon)
        rt.router.reload_from_yaml()

        # 1. Bootstrap reports all 4 microkernel workflows, 24 master templates, 13 regions & AG models
        boot = client.get("/api/v1/studio/bootstrap")
        assert boot.status_code == 200
        bdata = boot.json()
        assert bdata["engine"] == "self-hosted-microkernel"
        assert {"bgm", "dub", "drama", "shihuaji"}.issubset(set(bdata["workflows"]))
        assert "master_templates" not in bdata
        assert len(bdata["regions"]) == 13

        # 2. Audio probe warns > 30s cleanly via local.ffmpeg_pool
        probe_resp = client.post("/api/v1/studio/probe-audio", json={"path": str(long_audio)})
        assert probe_resp.status_code == 200
        assert probe_resp.json()["meta"]["duration_sec"] > 30.0
        assert probe_resp.json()["warning"] is not None

        def _wait_run(rid: str, timeout: float = 20.0) -> dict[str, Any]:
            deadline = time.time() + timeout
            while time.time() < deadline:
                b = client.get(f"/api/v1/studio/batches/{rid}").json()["batch"]
                if b.get("run_status") in ("DONE", "ESCALATED", "CANCELLED"):
                    return b
                time.sleep(0.1)
            raise AssertionError(f"Run {rid} did not finish within {timeout}s")

        # 3. Taiwan copy is generated like other regions (no master-template paste).
        plan_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["台湾"],
                "two_stage_copy": False,
                "duration": 22,
                "model_id": "magi_2",
                "resolution": "1080p",
                "plan_only": True,
            },
        )
        assert plan_resp.status_code == 200
        run_id = plan_resp.json()["run_id"]
        batch = _wait_run(run_id)
        assert mock_neon.calls == 1 and mock_llm.calls == 0
        assert mock_neon.last_model == "gemini-4-neon-high"
        assert mock_libtv.video_calls == 0
        assert batch["status"] == "planned"
        assert len(batch["jobs"]) == 1
        assert "[Z05]" not in batch["jobs"][0]["title"]
        assert "台湾" in batch["jobs"][0]["copywriting"] or "台灣" in batch["jobs"][0]["copywriting"]

        # 4. The three-reference script uses three assets even though four were supplied.
        prod_resp = client.post(
            f"/api/v1/studio/batches/{run_id}/produce",
            json={"edits": {}, "references": {}},
        )
        assert prod_resp.status_code == 200
        done_batch = _wait_run(run_id)
        assert done_batch["status"] == "done"
        assert done_batch["jobs"][0]["status"] == "done"
        first_job = done_batch["jobs"][0]
        first_video = Path(first_job["output_path"])
        base = first_video.parent.name
        assert first_video.is_file() and first_video.name == base + "_原片_无字幕.mp4"
        saved = first_video.with_name(base + "_成片_中英字幕.mp4")
        assert first_job["saved_movie_path"] == first_job["subtitle_tracks"][0]["saved_movie_path"] == str(saved)
        assert saved.read_bytes() == b"bilingual video" and first_video.read_bytes() != saved.read_bytes()
        post = first_video.with_name(base + "_发布文案.txt")
        assert "同一排" in post.read_text() and "同一排" not in mock_libtv.recorded_prompts[-1]
        assert set(first_video.parent.iterdir()) == {
            first_video, saved, post, first_video.with_name(base + "_zh.srt"), first_video.with_name(base + "_en.srt"),
        }
        assert mock_libtv.video_calls == 1
        assert mock_libtv.recorded_ref_counts == [3]

        # 5. Identical second run with same prompt + refs + params hits microkernel SHA-256 cache (0 extra video calls!)
        assert save_studio_settings({"auto_export_subtitles": False})["auto_export_subtitles"] is True
        plan2_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["台湾"],
                "two_stage_copy": False,
                "duration": 22,
                "model_id": "magi_2",
                "resolution": "1080p",
                "plan_only": False,
            },
        )
        assert plan2_resp.status_code == 200
        done2 = _wait_run(plan2_resp.json()["run_id"])
        assert done2["status"] == "done"
        assert done2["jobs"][0]["cached"] is True
        assert mock_libtv.video_calls == 1
        cached_sources = [Path(p) for p in done2["jobs"][0]["source_video_paths"]]
        assert cached_sources and all(p.parent.name == ".generated" for p in cached_sources)
        assert client.delete(f"/api/v1/studio/batches/{run_id}").status_code == 200
        assert all(p.is_file() and p.stat().st_size for p in cached_sources)
        assert Path(done2["jobs"][0]["output_path"]).is_file()
        assert Path(done2["jobs"][0]["saved_movie_path"]).read_bytes() == b"bilingual video"

        # 6. Director chat powered by ContextCompiler + AG 反重力 returns structured actions & persists history
        chat_resp = client.post(
            "/api/v1/studio/chat/default",
            json={
                "message": "切到 Z05 母版给新加坡写文案",
                "llm_model": "agy:claude-opus-5-5",
                "reasoning_effort": "high",
                "workspace_context": {"selected_regions": ["台湾"]},
                "distill_memory": False,
            },
        )
        assert chat_resp.status_code == 200
        cdata = chat_resp.json()
        assert cdata["provider"] == "agy.claude_opus"
        assert len(cdata["actions"]) == 1
        assert cdata["actions"][0]["type"] == "update_settings"
        assert mock_llm.last_model == "claude-opus-5-5-high"

        hist = client.get("/api/v1/studio/chat/default").json()["messages"]
        assert len(hist) == 2

        # 7. Clear chat rotates epoch without deleting audit trail in kernel store
        assert client.delete("/api/v1/studio/chat/default").status_code == 200
        assert client.get("/api/v1/studio/chat/default").json()["messages"] == []

        # 8. Legacy mode still produces distinct scripts with per-item automatic durations.
        prev_llm_calls = mock_llm.calls
        multi_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["新加坡"],
                "variants_per_region": 5,
                "two_stage_copy": False,
                "model_id": "seedance_2_5",
                "llm_model": "agy:claude-opus-5-5",
                "reasoning_effort": "high",
                "duration": 30,
                "auto_duration": True,
                "plan_only": True,
            },
        )
        assert multi_resp.status_code == 200
        multi_run_id = multi_resp.json()["run_id"]
        multi_batch = _wait_run(multi_run_id)
        assert multi_batch["status"] == "planned"
        assert multi_batch["auto_duration"] is True
        assert multi_batch["variants_per_region"] == 5
        assert len(multi_batch["jobs"]) == 5
        assert [j["variant"] for j in multi_batch["jobs"]] == [1, 2, 3, 4, 5]
        assert len({j["title"] for j in multi_batch["jobs"]}) == 5
        durs = [int(j["duration"]) for j in multi_batch["jobs"]]
        assert all(4 <= d < 30 for d in durs)
        for entry in multi_batch["jobs"]:
            assert entry["duration"] * 5 >= len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", entry["copywriting"]))
        assert len(set(durs)) >= 2  # Distinct durations per script (e.g. 21s & 25s)!
        for j in multi_batch["jobs"]:
            assert f"【本条视频总时长：{j['duration']}秒" in j["video_prompt"]
        assert mock_llm.calls - prev_llm_calls == 3

        # Produce just job #2 (25s) and verify LibTV receives 25s (NOT 30s cap!) and prompt states 25秒
        job2 = multi_batch["jobs"][1]
        prev_durs_len = len(mock_libtv.recorded_durations)
        p2 = client.post(
            f"/api/v1/studio/batches/{multi_run_id}/produce",
            json={"only_job_id": job2["id"], "edits": {}, "references": {}},
        )
        assert p2.status_code == 200
        _wait_run(multi_run_id)
        assert len(mock_libtv.recorded_durations) == prev_durs_len + 1
        assert mock_libtv.recorded_durations[-1] == job2["duration"]
        assert mock_libtv.recorded_durations[-1] < 30
        assert f"【本条视频总时长：{job2['duration']}秒" in mock_libtv.recorded_prompts[-1]

        # 9. Default Wan 3.0 supports 2-30s video (25-28s range) + 9:16 + 480P + sound ON
        range_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "regions": ["新加坡"],
                "variants_per_region": 4,
                "use_fallback_planner": True,
                "min_duration": 25,
                "duration": 28,
                "auto_duration": True,
                "plan_only": True,
            },
        )
        assert range_resp.status_code == 200
        range_batch = _wait_run(range_resp.json()["run_id"])
        assert range_batch["model_id"] == "seedance_2_6_flash"
        assert range_batch["ratio"] == "9:16"
        assert range_batch["resolution"] == "480p"
        assert range_batch["enable_sound"] is True
        assert range_batch["count"] == 1
        assert range_batch["min_duration"] == 25
        assert range_batch["duration"] == 28
        assert len(range_batch["jobs"]) == 4
        for j in range_batch["jobs"]:
            assert 25 <= int(j["duration"]) <= 28
            assert f"【本条视频总时长：{j['duration']}秒" in j["video_prompt"]

        # 10. Clamping upper bound at 20 (each video gets its own unique copywriting)
        max_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "regions": ["新加坡"],
                "variants_per_region": 25,
                "use_fallback_planner": True,
                "duration": 21,
                "plan_only": True,
            },
        )
        assert max_resp.status_code == 200
        max_batch = _wait_run(max_resp.json()["run_id"])
        assert max_batch["variants_per_region"] == 20
        assert len(max_batch["jobs"]) == 20
        assert [j["variant"] for j in max_batch["jobs"]] == list(range(1, 21))

        # 11. Single & multi-job deletion + selective multi-job video production + batch delete
        sel_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["香港"],
                "variants_per_region": 5,
                "model_id": "wan_3_0",
                "resolution": "480P",
                "use_fallback_planner": True,
                "min_duration": 25,
                "duration": 28,
                "auto_duration": True,
                "plan_only": True,
            },
        )
        assert sel_resp.status_code == 200
        sel_run_id = sel_resp.json()["run_id"]
        sel_batch = _wait_run(sel_run_id)
        assert len(sel_batch["jobs"]) == 5

        # Delete 2 selected jobs -> 3 remain, re-indexed 1..3
        del_ids = [sel_batch["jobs"][1]["id"], sel_batch["jobs"][3]["id"]]
        del_resp = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/delete",
            json={"job_ids": del_ids},
        )
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted_count"] == 2
        after_del = del_resp.json()["batch"]
        assert len(after_del["jobs"]) == 3
        assert [j["index"] for j in after_del["jobs"]] == [1, 2, 3]
        assert del_resp.json()["run_deleted"] is False

        # Individual edits sync only when the existing prompt contains the previous spoken text.
        edited_copy = (
            "我喺香港揀翡翠手鐲，本來想要深色嘅，試過先發現淺色更襯我。"
            "喺拾花集珠寶換幾隻試，睇清底子同種水。留言畫冊，我發畀你。拾花集珠寶，拾花集裡，拾美好。"
        )
        edit_target_id = after_del["jobs"][1]["id"]
        edit_resp = client.patch(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{edit_target_id}",
            json={
                "title": "手动精修标题测试",
                "copywriting": edited_copy,
                "video_prompt": f"手动精修提示词，0.0–25.0 秒｜自然光实拍飘花手镯。台詞「{edited_copy}」",
                "duration": 26,
            },
        )
        assert edit_resp.status_code == 200
        assert set(edit_resp.json()["changed"]) >= {"标题", "文案", "提示词"}
        reloaded_batch = client.get(f"/api/v1/studio/batches/{sel_run_id}").json()["batch"]
        edited_job = next(j for j in reloaded_batch["jobs"] if j["id"] == edit_target_id)
        assert edited_job["title"] == "手动精修标题测试"
        assert "手动精修提示词" in edited_job["video_prompt"]
        assert edited_job["duration"] == 26

        # Saving edited copywriting with sync_prompt=True automatically updates video_prompt too
        sync_resp = client.patch(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{edit_target_id}",
            json={
                "copywriting": edited_copy.replace("換幾隻試", "滿盤飄花手鐲任揀"),
                "sync_prompt": True,
                "sync_mode": "inplace",
            },
        )
        assert sync_resp.status_code == 200
        assert sync_resp.json()["prompt_synced"] is True
        assert sync_resp.json()["sync_mode_used"] == "inplace"
        synced_job = next(j for j in sync_resp.json()["batch"]["jobs"] if j["id"] == edit_target_id)
        assert "滿盤飄花手鐲任揀" in synced_job["video_prompt"]
        assert "滿盤飄花手鐲任揀" in synced_job["copywriting"]
        assert "滿盤飄花手鐲任揀" in synced_job["subtitle_copywriting"]

        # Subsequent copywriting edit replaces the prior spoken text cleanly without leaving stale copy behind
        sync_resp_2 = client.patch(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{edit_target_id}",
            json={
                "copywriting": edited_copy.replace("換幾隻試", "試戴冰透晴水手鐲"),
                "sync_prompt": True,
                "sync_mode": "inplace",
            },
        )
        assert sync_resp_2.status_code == 200
        assert sync_resp_2.json()["prompt_synced"] is True
        synced_job_2 = next(j for j in sync_resp_2.json()["batch"]["jobs"] if j["id"] == edit_target_id)
        assert "冰透晴水手鐲" in synced_job_2["video_prompt"]
        assert "满盘飘花手镯任拣" not in synced_job_2["video_prompt"]
        assert "滿盤飄花手鐲任揀" not in synced_job_2["video_prompt"]

        # Deleting the sole job of a standalone batch deletes the run itself cleanly (run_deleted=True)
        solo_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "regions": ["新加坡"],
                "variants_per_region": 1,
                "model_id": "wan_3_0",
                "duration": 26,
                "resolution": "720p",
                "ratio": "9:16",
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "use_fallback_planner": True,
                "plan_only": True,
            },
        )
        assert solo_resp.status_code == 200
        solo_run_id = solo_resp.json()["run_id"]
        solo_batch = _wait_run(solo_run_id)
        solo_job_id = solo_batch["jobs"][0]["id"]
        solo_del = client.post(
            f"/api/v1/studio/batches/{solo_run_id}/jobs/delete",
            json={"job_ids": [solo_job_id]},
        )
        assert solo_del.status_code == 200
        assert solo_del.json()["run_deleted"] is True
        assert solo_del.json()["batch"] is None
        assert client.get(f"/api/v1/studio/batches/{solo_run_id}").status_code == 404

        # Produce ONLY 2 selected jobs out of 3 on Wan 3.0 -> video stays 25-28s while 33s ref audio auto-trims <=14.5s!
        pick_ids = [after_del["jobs"][0]["id"], after_del["jobs"][2]["id"]]
        prev_v_calls = mock_libtv.video_calls

        async def discounted_wan():
            now = int(time.time())
            return {
                "status": "synced", "checked_at": now, "expires_at": now + 300,
                "discounts": {"wan_3_0": {"480p": {"discount": 0.8, "ends_at": now + 300}}},
            }

        monkeypatch.setattr("workflows.shihuaji_graph.get_libtv_pricing", discounted_wan)
        prod_sel = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/produce",
            json={"job_ids": pick_ids, "edits": {}, "references": {}},
        )
        assert prod_sel.status_code == 200
        partial_batch = _wait_run(sel_run_id)
        assert mock_libtv.video_calls == prev_v_calls + 2
        assert all(25 <= d <= 28 for d in mock_libtv.recorded_durations[-2:])
        wan_uploaded_audio = mock_libtv.recorded_uploaded_audio_paths[-1]
        trimmed_meta = client.post("/api/v1/studio/probe-audio", json={"path": wan_uploaded_audio}).json()["meta"]
        orig_meta = client.post("/api/v1/studio/probe-audio", json={"path": str(long_audio)}).json()["meta"]
        assert trimmed_meta["duration_sec"] <= 14.5
        assert orig_meta["duration_sec"] > 30.0  # Original file untouched!
        assert partial_batch["status"] == "partial"
        statuses_by_id = {j["id"]: j["status"] for j in partial_batch["jobs"]}
        assert statuses_by_id[pick_ids[0]] == "done"
        assert statuses_by_id[pick_ids[1]] == "done"
        assert statuses_by_id[after_del["jobs"][1]["id"]] == "planned"
        for row in partial_batch["jobs"]:
            if row["id"] in pick_ids:
                assert row["credits_source"] == "estimated"
                assert row["credits_discount_source"] == "libtv" and row["credits_discount"] == 0.8
                assert row["credits_used"] == 4 * row["duration"]
            else:
                assert "credits_discount" not in row

        # 12. Post-production (FFmpeg trim, mute, blur-sub, burn-sub, LibTV clean-sub, Seed Audio 1.5, restore)
        target_job_id = pick_ids[0]
        orig_out = partial_batch["jobs"][0]["output_path"]
        assert orig_out and Path(orig_out).is_file()

        r_trim = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/post-edit",
            json={"operation": "trim_crop", "start_sec": 0.2, "end_sec": 2.4, "crop_bottom_ratio": 0.05},
        )
        assert r_trim.status_code == 200
        assert Path(r_trim.json()["output_path"]).is_file()

        r_mute = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/post-edit",
            json={"operation": "mute", "keep_silent_track": True},
        )
        assert r_mute.status_code == 200
        assert Path(r_mute.json()["output_path"]).is_file()

        r_blur = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/post-edit",
            json={"operation": "remove_subtitles_ffmpeg", "bottom_ratio": 0.16, "blur_strength": 10},
        )
        assert r_blur.status_code == 200
        assert Path(r_blur.json()["output_path"]).is_file()

        r_sub = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/post-edit",
            json={"operation": "add_subtitles", "subtitle_text": "香港嘅翡翠圈真係傳開晒！拾花集珠寶。"},
        )
        assert r_sub.status_code == 200
        assert Path(r_sub.json()["output_path"]).is_file()

        r_libtv_clean = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/post-edit",
            json={"operation": "remove_subtitles_libtv", "resolution": "480p"},
        )
        assert r_libtv_clean.status_code == 200
        assert mock_libtv.clean_sub_calls == 1
        assert Path(r_libtv_clean.json()["output_path"]).is_file()

        r_sa = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/seed-audio",
            json={
                "mode": "dialogue_and_sfx",
                "prompt": "香港嘅姊妹真係有福啦，喺拾花集珠寶揀天然翡翠平過金行一半！",
                "sfx_prompt": "展厅轻柔氛围与翡翠轻碰声",
                "use_ref_voice": True,
                "replace_video_audio": True,
            },
        )
        assert r_sa.status_code == 200
        assert r_sa.json()["provider"] == "jimeng.seed_audio_15"
        assert mock_jimeng.audio_calls == 2
        assert mock_libtv.audio_calls == 0
        assert Path(r_sa.json()["audio_path"]).is_file()
        assert Path(r_sa.json()["output_path"]).is_file()

        r_restore = client.post(
            f"/api/v1/studio/batches/{sel_run_id}/jobs/{target_job_id}/post-edit",
            json={"operation": "restore_original"},
        )
        assert r_restore.status_code == 200
        assert r_restore.json()["output_path"] == orig_out

        # Delete entire batch cleanly
        r_del_batch = client.delete(f"/api/v1/studio/batches/{sel_run_id}")
        assert r_del_batch.status_code == 200
        assert client.get(f"/api/v1/studio/batches/{sel_run_id}").status_code == 404


@pytest.mark.parametrize("edit_case", ["copy_only", "both", "speakers", "older_prompt", "unmatched"])
def test_save_copy_syncs_existing_storyboard(tmp_path: Path, edit_case: str) -> None:
    from kernel.models import RunStatus
    from kernel.store import StateStore

    db_path = tmp_path / "edit.db"
    old_parts = ("香港姊妹，揀翡翠睇水頭。", "窗口有自然光。", "留言「畫冊」，我發畀你。")
    new_parts = ("喺香港試戴兩隻翡翠手鐲，睇清楚種水先發現底子有咁大分別。", "自然光下先見真色。", "留言「新款」，我發畀你。")
    if edit_case == "speakers":
        old_parts = ("富婆：香港姊妹，揀翡翠睇水頭。", "花花：窗口有自然光。", "富婆：留言「畫冊」，我發畀你。")
        new_parts = ("富婆：喺香港試戴兩隻翡翠手鐲，睇清楚種水先發現底子有咁大分別。", "花花：自然光下先見真色。", "富婆：留言「新款」，我發畀你。")
        prompt = f"0.0–6.0 秒｜展廳廣角。\n{old_parts[0]}\n6.0–9.0 秒｜手腕特寫。\n{old_parts[1]}\n9.0–19.0 秒｜迎鏡。\n{old_parts[2]}"
    else:
        pivot = old_parts[1]
        if edit_case == "older_prompt":
            old_parts = (old_parts[0], "本地展廳落地窗入嚟，睇到自然光底下嘅真色。", old_parts[2])
            pivot = "本地展廳落地窗入去，睇到自然光底下嘅真色。"
        prompt = (
            f"0.0–6.0 秒｜展廳廣角。台詞「{old_parts[0]}」\n"
            f"6.0–9.0 秒｜手腕特寫。逐字口播「{pivot}」\n"
            f"9.0–19.0 秒｜迎鏡。畫外音由 @音頻1 演繹。『{old_parts[2]}』"
        )
        if edit_case == "unmatched":
            prompt = "0.0–19.0 秒｜展廳廣角。旁白「一段完全不同的旁白。」"
    prompt += "\n19.0–20.0 秒｜闭唇定格。"

    old_copy = "\n".join(old_parts)
    new_copy = "\n".join(new_parts)
    job = {
        "id": "job-copy",
        "region": "香港",
        "title": "自然光下試翡翠",
        "status": "planned",
        "skeleton_id": "S01",
        "copywriting": old_copy,
        "guest_copy": old_parts[0],
        "pivot_line": old_parts[1],
        "spokesperson_copy": old_parts[2],
        "video_prompt": prompt,
        "duration": 20,
    }
    state = {
        "regions": ["香港"], "plan_only": True, "batch_status": "planned",
        "use_fallback_planner": True, "auto_duration": False, "jobs": [job],
    }

    async def seed() -> str:
        store = StateStore(db_path=db_path)
        await store.init()
        run_id = await store.create_run("shihuaji", "prepare_plan", state)
        await store.update_run(run_id, status=RunStatus.DONE, current_node=None, state=state)
        return run_id

    run_id = asyncio.run(seed())
    app = create_control_plane_app(
        db_path=db_path, memory_dir=tmp_path / "memory", enable_heartbeat=False,
        registry_path=_offline_registry(tmp_path), custom_plugins_dir=None,
    )
    batch_url = f"/api/v1/studio/batches/{run_id}"
    payload: dict[str, Any] = {"copywriting": new_copy}
    if edit_case == "both":
        payload.update(sync_prompt=True, video_prompt=prompt.replace("展廳廣角", "櫃前跟拍"), duration=24)
    with TestClient(app) as client:
        response = client.patch(f"{batch_url}/jobs/{job['id']}", json=payload)
        stored = client.get(batch_url).json()["batch"]["jobs"][0]
        if edit_case == "unmatched":
            assert response.status_code == 422
            assert stored["copywriting"] == old_copy
            assert stored["video_prompt"] == prompt
            return

        assert response.status_code == 200, response.text
        assert response.json()["prompt_synced"] is True
        assert stored["copywriting"] == new_copy
        assert all(part in stored["video_prompt"] for part in new_parts)
        assert all(part not in stored["video_prompt"] for part in old_parts)
        assert "我發畀你" in stored["video_prompt"] and "我发畀你" not in stored["video_prompt"]
        assert "手腕特寫" in stored["video_prompt"]
        assert "窗邊" not in stored["video_prompt"]
        if edit_case == "both":
            assert "櫃前跟拍" in stored["video_prompt"]
            assert "23.0–24.0 秒｜闭唇定格" in stored["video_prompt"]


@pytest.mark.parametrize("with_video_ref", [True, False])
async def test_libtv_waits_for_canvas_writeback_before_downloading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_video_ref: bool,
) -> None:
    """The blocking --run process is the writer, even with a mixed reference."""
    calls = []
    checkpoint = tmp_path / "ckpt_wait_c1.json"
    started, release = asyncio.Event(), asyncio.Event()

    async def fake_cli(args, *, cwd, timeout_sec, **kwargs):
        calls.append(args)
        if args[:2] == ["node", "list"]:
            return {"nodes": []}
        if args[:2] == ["node", "create"]:
            return {"newNodeKey": "render"}
        if args == ["node", "render", "-p", "canvas"]:
            assert with_video_ref and not started.is_set()
            return {"data": {"params": {
                "prompt": "@1 @2", "imageList": [{"nodeId": "img"}], "videoList": [{"nodeId": "ref"}],
            }}}
        if args == ["node", "render", "-p", "canvas", "--run"]:
            started.set()
            await release.wait()
            assert timeout_sec is None
            return {"status": 2, "taskId": "finished"}
        assert args[:5] == ["download", "-n", "render", "-p", "canvas"]
        assert timeout_sec == libtv_cli.LIBTV_VIDEO_DOWNLOAD_TIMEOUT_SEC
        assert json.loads(checkpoint.read_text())["cloud_completed"]
        (Path(args[6]) / "clip.mp4").write_bytes(b"finished")
        return ""

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", fake_cli)
    payload = {
        "project_id": "canvas", "checkpoint_key": "wait", "work_dir": str(tmp_path),
        "model_id": "seedance_2_5_flash" if with_video_ref else "wan_3_0",
        "prompt": "@图片1 @视频1" if with_video_ref else "test",
        "ref_node_keys": ["img", "ref"] if with_video_ref else ["img"],
        "output_path": str(tmp_path / "finished.mp4"), "duration": 10,
    }
    if with_video_ref:
        payload["ref_kinds"] = ["image", "video"]
    req = CapabilityRequest(capability=CapabilityType.VIDEO_GENERATE, run_id="test", node_name="clip", payload=payload)
    task = asyncio.create_task(LibTvCliProvider().invoke(req))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert json.loads(checkpoint.read_text())["submitted"]
        assert calls[-1][-1] == "--run"
    finally:
        release.set()
    result = await task
    assert result.data["task_id"] == "finished"
    assert sum("--run" in args for args in calls) == 1
    assert calls[-1][0] == "download" and not checkpoint.exists()


@pytest.mark.parametrize("member,expected", [(None, []), (True, ["--watermark", "false"]), (False, ["--watermark", "true"])])
async def test_libtv_download_matches_installed_cli_and_active_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, member: bool | None, expected: list[str],
) -> None:
    calls = []

    async def fake_exec(binary, *args, **kwargs):
        calls.append(list(args))
        if args == ("download", "--help"):
            output = "--without-ai-watermark" if member is None else "--watermark <true|false>"
        elif args == ("account", "info"):
            output = json.dumps({"activeAccount": {"memberAccount": {"effective": member}}})
        else:
            output = "clip.mp4"
        return AsyncMock(returncode=0, communicate=AsyncMock(return_value=(output.encode(), b"")))

    monkeypatch.setattr(libtv_cli, "resolve_libtv_binary", lambda: "libtv")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    args = ["download", "-n", "video", "-p", "project", "-o", str(tmp_path)]
    await libtv_cli.run_libtv_cli(args, cwd=tmp_path, expect_json=False)
    assert calls[-1] == args + expected
    assert calls.count(["account", "info"]) == int(member is not None)


@pytest.mark.parametrize("status", [3, 4, 6])
async def test_libtv_interrupted_node_failure_never_submits_another_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int,
) -> None:
    ckpt = tmp_path / "ckpt_failed_c1.json"
    ckpt.write_text(json.dumps({
        "project_id": "canvas", "node_id": "original", "submitted": True, "model_id": "wan_3_0",
    }))

    async def fake_cli(args, **kwargs):
        assert args == ["node", "original", "-p", "canvas"]
        return {"data": {"taskInfo": {"status": status, "loading": False, "failedReason": "远端终止"}}}

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", fake_cli)
    req = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE, run_id="recover", node_name="clip",
        payload={"project_id": "canvas", "work_dir": str(tmp_path), "checkpoint_key": "failed"},
    )
    with pytest.raises(NonRetryableTransportError, match="远端终止"):
        await LibTvCliProvider().invoke(req)
    assert not ckpt.exists()


@pytest.mark.parametrize("new_submission_times_out", [False, True])
def test_libtv_cloud_checkpoint_resume_zero_duplicate_billing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new_submission_times_out: bool,
) -> None:
    work_dir = tmp_path / "libtv_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = tmp_path / "resumed.mp4"
    ckpt_file = work_dir / "ckpt_fp_resume_1_c1.json"
    if not new_submission_times_out:
        ckpt_file.write_text(
            json.dumps(
                {
                    "project_id": "proj_cloud_1",
                    "node_id": "node_cloud_99",
                    "model_id": "wan_3_0",
                    "submitted": True,
                }
            ),
            encoding="utf-8",
        )

    calls: list[list[str]] = []
    poll_count = 0

    async def _fake_run_libtv_cli(
        args: list[str],
        *,
        cwd: str | Path,
        expect_json: bool = True,
        timeout_sec: float = 600.0,
    ) -> Any:
        nonlocal poll_count
        calls.append(list(args))
        if new_submission_times_out and args[:2] == ["node", "create"]:
            return {"newNodeKey": "node_cloud_99"}
        if new_submission_times_out and args[:2] == ["node", "node_cloud_99"] and "--run" in args:
            raise libtv_cli.LibTvCliTimeoutError("LibTV CLI 超时（>720s）")
        if args[:2] == ["node", "node_cloud_99"] and "--run" not in args:
            poll_count += 1
            if poll_count == 1:
                raise libtv_cli.RetryableTransportError("temporary status lookup failure")
            if poll_count == 2:
                return {"data": {"url": [], "taskInfo": {"taskId": "t_99", "status": 1, "loading": True}}}
            return {
                "data": {
                    "url": ["https://example.invalid/v.mp4"],
                    "taskInfo": {"taskId": "t_99", "status": 2, "loading": False},
                }
            }
        if args[0] == "download":
            dl_dir = Path(args[args.index("-o") + 1])
            dl_dir.mkdir(parents=True, exist_ok=True)
            (dl_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
            return "downloaded"
        raise AssertionError(f"Unexpected duplicate billing CLI call: {args}")

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", _fake_run_libtv_cli)
    orig_poll = libtv_cli._poll_existing_libtv_node

    async def _fast_poll(node_id: str, project_id: str, cwd: str | Path, **kw: Any) -> tuple[str, dict[str, Any]]:
        kw["poll_interval_sec"] = 0.01
        return await orig_poll(node_id, project_id, cwd, **kw)

    monkeypatch.setattr(libtv_cli, "_poll_existing_libtv_node", _fast_poll)

    provider = LibTvCliProvider()
    req = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="run_resume_test",
        node_name="video_1",
        payload={
            "project_id": "proj_cloud_1",
            "node_name": "FVideo-hk",
            "model_id": "wan_3_0",
            "prompt": "香港粤语分镜测试",
            "resolution": "480P",
            "ratio": "9:16",
            "duration": 27,
            "ref_node_keys": ["k1", "k2", "k3"],
            "output_path": str(out_mp4),
            "work_dir": str(work_dir),
            "checkpoint_key": "fp_resume_1",
        },
    )
    res = asyncio.run(provider.invoke(req))
    assert res.status == "completed"
    assert out_mp4.is_file()
    assert res.data["node_id"] == "node_cloud_99"
    assert res.data["task_id"] == "t_99"
    assert sum(c[:2] == ["node", "create"] for c in calls) == int(new_submission_times_out)
    assert sum("--run" in c for c in calls) == int(new_submission_times_out)
    assert poll_count == 3
    assert not ckpt_file.exists()


async def test_libtv_retries_only_download_for_a_completed_cloud_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    checkpoint = tmp_path / "ckpt_video_c1.json"
    checkpoint.write_text(json.dumps({
        "project_id": "project", "node_id": "node", "model_id": "wan_3_0", "submitted": True,
    }))
    downloads: list[Path] = []
    checks = 0

    async def fake_cli(args: list[str], **kwargs: Any) -> Any:
        nonlocal checks
        if args == ["node", "node", "-p", "project"]:
            checks += 1
            return {"data": {"url": ["https://example.invalid/video.mp4"], "taskInfo": {"status": 2, "taskId": "task"}}}
        assert args[:6] == ["download", "-n", "node", "-p", "project", "-o"]
        directory = Path(args[6])
        assert not list(directory.iterdir())
        downloads.append(directory)
        if len(downloads) <= 2:
            (directory / "incomplete.mp4").write_bytes(b"partial")
            raise libtv_cli.LibTvCliTimeoutError("download timeout")
        (directory / "video.mp4").write_bytes(b"complete file")
        return ""

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", fake_cli)
    request = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE, run_id="recover", node_name="video",
        payload={
            "project_id": "project", "work_dir": str(tmp_path), "checkpoint_key": "video",
            "output_path": str(tmp_path / "output.mp4"),
        },
    )
    provider = LibTvCliProvider()
    with pytest.raises(libtv_cli.RetryableTransportError, match="云端成片已生成"):
        await provider.invoke(request)
    assert json.loads(checkpoint.read_text())["cloud_completed"]
    assert all(not directory.exists() for directory in downloads)
    result = await provider.invoke(request)
    assert checks == 1 and len(downloads) == 3
    assert result.data["task_id"] == "task"
    assert Path(result.data["output_path"]).read_bytes() == b"complete file"
    assert not checkpoint.exists()


def test_libtv_checkpoint_fallback_when_fingerprint_changes_in_single_job_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work_dir = tmp_path / "libtv_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = tmp_path / "recovered_after_ref_change.mp4"
    old_ckpt = work_dir / "ckpt_old_fp_aaa_c1.json"
    old_ckpt.write_text(
        json.dumps(
            {
                "project_id": "proj_cloud_7",
                "node_id": "node_cloud_77",
                "model_id": "wan_3_0",
                "submitted": True,
            }
        ),
        encoding="utf-8",
    )

    calls: list[list[str]] = []

    async def fake_run_libtv_cli(
        args: list[str],
        *,
        cwd: str | Path,
        expect_json: bool = True,
        timeout_sec: float = 120.0,
    ) -> Any:
        calls.append(list(args))
        if args[:2] == ["node", "node_cloud_77"] and "--run" not in args:
            return {
                "data": {
                    "url": ["https://example.com/cloud_77.mp4"],
                    "taskInfo": {"taskId": "t_77", "status": 2, "loading": False},
                }
            }
        if args[:1] == ["download"]:
            dl_dir = Path(args[args.index("-o") + 1])
            dl_dir.mkdir(parents=True, exist_ok=True)
            (dl_dir / "cloud_77.mp4").write_bytes(b"ftypmp42-recovered-77")
            return "downloaded"
        raise AssertionError(f"Unexpected libtv CLI call: {args}")

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", fake_run_libtv_cli)

    provider = libtv_cli.LibTvCliProvider()
    req = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="run_recover_fallback",
        node_name="video_j7",
        payload={
            "project_id": "proj_cloud_7",
            "node_name": "FVideo-hk-newfp",
            "model_id": "wan_3_0",
            "prompt": "香港粤语分镜测试",
            "resolution": "480P",
            "ratio": "9:16",
            "duration": 28,
            "ref_node_keys": ["k1", "k2", "k3"],
            "output_path": str(out_mp4),
            "work_dir": str(work_dir),
            "checkpoint_key": "new_fp_bbb",
            "job_id": "job_hk_7",
            "single_job_work_dir": True,
        },
    )
    res = asyncio.run(provider.invoke(req))
    assert res.status == "completed"
    assert out_mp4.is_file()
    assert res.data["node_id"] == "node_cloud_77"
    assert not any(c[:2] == ["node", "create"] for c in calls)
    assert not any("--run" in c for c in calls)
    assert not old_ckpt.exists()


@pytest.mark.parametrize("initial_status", ["RUNNING", "ESCALATED"])
def test_restart_auto_recovers_libtv_cloud_video_without_rebilling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, initial_status: str
) -> None:
    from kernel.models import RunStatus
    from kernel.store import StateStore
    from server.app import _RESTART_INTERRUPT_MESSAGE

    db = tmp_path / "auto_recover.db"
    work_dir = tmp_path / "runs" / "run_hk_7"
    libtv_work = work_dir / "libtv_work"
    libtv_work.mkdir(parents=True, exist_ok=True)
    outputs_dir = tmp_path / "outputs" / "run_hk_7"
    outputs_dir.mkdir(parents=True, exist_ok=True)

    protagonist = _make_dummy_png(tmp_path / "huahua.png")
    lobby = _make_dummy_png(tmp_path / "lobby.png")
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"ID3-dummy-audio-bytes")

    ckpt_file = libtv_work / "ckpt_legacy_fp_c1.json"
    ckpt_file.write_text(
        json.dumps(
            {
                "project_id": "proj_hk_restart",
                "node_id": "node_hk_done_1",
                "model_id": "wan_3_0",
                "submitted": True,
            }
        ),
        encoding="utf-8",
    )

    store = StateStore(db_path=db)
    asyncio.run(store.init())
    job_status = "failed" if initial_status == "ESCALATED" else "running"
    job_error = _RESTART_INTERRUPT_MESSAGE if initial_status == "ESCALATED" else None
    rid = asyncio.run(
        store.create_run(
            "shihuaji",
            "produce_videos",
            {
                "task_index": 7,
                "work_dir": str(work_dir),
                "outputs_dir": str(outputs_dir),
                "model_id": "wan_3_0",
                "resolution": "480P",
                "ratio": "9:16",
                "duration": 28,
                "count": 1,
                "enable_sound": True,
                "normalize_loudness": False,
                "video_provider": "libtv.cli",
                "libtv_project_id": "proj_hk_restart",
                "uploaded_refs": {
                    "protagonist": "ref_p",
                    "lobby": "ref_l",
                    "reference_audio": "ref_a",
                },
                "locked_refs": [
                    {"slot": "protagonist", "label": "主人公花花", "kind": "image", "path": str(protagonist), "original_path": str(protagonist)},
                    {"slot": "lobby", "label": "大厅", "kind": "image", "path": str(lobby), "original_path": str(lobby)},
                    {"slot": "reference_audio", "label": "参考音频", "kind": "audio", "path": str(audio), "original_path": str(audio)},
                ],
                "references": {
                    "protagonist": str(protagonist),
                    "lobby": str(lobby),
                    "reference_audio": str(audio),
                },
                "batch_status": "failed" if initial_status == "ESCALATED" else "running",
                "last_error": {"error": _RESTART_INTERRUPT_MESSAGE, "node": "produce_videos"} if initial_status == "ESCALATED" else None,
                "jobs": [
                    {
                        "id": "job_hk_7",
                        "region": "香港",
                        "title": "同一笔钱，今次拣到对透润翡翠耳环",
                        "copywriting": "香港姊妹，同一笔钱拣到对透润翡翠耳环。",
                        "english_copywriting": "HK sisters, grab translucent jade earrings.",
                        "video_prompt": "9:16 实拍 @图片1 花花在 @图片2 大厅展示翡翠耳环，配 @音频1 粤语口播。",
                        "duration": 28,
                        "status": job_status,
                        "error": job_error,
                    }
                ],
            },
            {},
            run_id="run_hk_7",
        )
    )
    rec = asyncio.run(store.get_run(rid))
    assert rec is not None
    asyncio.run(
        store.update_run(
            rid,
            status=RunStatus(initial_status),
            current_node="produce_videos",
            state=rec["state"],
            budget=rec["budget"],
        )
    )

    calls: list[list[str]] = []

    async def fake_run_libtv_cli(
        args: list[str],
        *,
        cwd: str | Path,
        expect_json: bool = True,
        timeout_sec: float = 120.0,
    ) -> Any:
        calls.append(list(args))
        if args[:1] == ["upload"]:
            return {"nodeKey": f"up_{len(calls)}"}
        if args[:2] == ["node", "node_hk_done_1"] and "--run" not in args:
            return {
                "data": {
                    "url": ["https://example.com/hk_done_1.mp4"],
                    "taskInfo": {"taskId": "task_hk_7", "status": 2, "loading": False},
                }
            }
        if args[:1] == ["download"]:
            dl_dir = Path(args[args.index("-o") + 1])
            dl_dir.mkdir(parents=True, exist_ok=True)
            (dl_dir / "hk_done_1.mp4").write_bytes(b"ftypmp42-recovered-hk-done-1")
            return "downloaded"
        raise AssertionError(f"Unexpected libtv CLI call: {args}")

    async def fake_media_invoke(self: Any, req: CapabilityRequest) -> CapabilityResult:
        op = str(req.payload.get("operation") or "")
        if op == "prepare_reference_audio":
            return CapabilityResult(
                status="completed",
                provider="local.media",
                data={"output_path": str(req.payload.get("file_path") or audio)},
            )
        if op == "gate_check":
            return CapabilityResult(
                status="completed",
                provider="local.media",
                data={"passed": True, "checks": {}},
            )
        return CapabilityResult(status="completed", provider="local.media", data={})

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", fake_run_libtv_cli)
    monkeypatch.setattr("transports.media_pool.MediaPoolProvider.invoke", fake_media_invoke)
    monkeypatch.setattr("workflows.shihuaji_graph.allowed_protagonist", lambda _p, _r: True)

    reg_copy = _offline_registry(tmp_path)
    app = create_control_plane_app(
        db_path=db,
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    app.state.runtime.router.register_provider("libtv.cli", libtv_cli.LibTvCliProvider())
    with TestClient(app) as client:
        deadline = time.time() + 15.0
        body: dict[str, Any] = {}
        while time.time() < deadline:
            body = client.get(f"/api/v1/studio/batches/{rid}").json()["batch"]
            if body["run_status"] in {"DONE", "ESCALATED"}:
                break
            time.sleep(0.05)
        assert body["run_status"] == "DONE", body
        assert body["status"] == "done", body["jobs"]
        assert body["jobs"][0]["status"] == "done"
        assert body["jobs"][0]["node_id"] == "node_hk_done_1"
        assert Path(body["jobs"][0]["output_path"]).is_file()
        assert not any(c[:2] == ["node", "create"] for c in calls)
        assert not any("--run" in c for c in calls)
        assert not ckpt_file.exists()


def test_restart_marks_video_run_without_checkpoint_as_video_interrupted(tmp_path: Path) -> None:
    from kernel.models import RunStatus
    from kernel.store import StateStore

    db = tmp_path / "restart_video_no_ckpt.db"
    store = StateStore(db_path=db)
    asyncio.run(store.init())
    rid = asyncio.run(
        store.create_run(
            "shihuaji",
            "produce_videos",
            {
                "work_dir": str(tmp_path / "runs" / "r_no_ckpt"),
                "outputs_dir": str(tmp_path / "outputs" / "r_no_ckpt"),
                "batch_status": "running",
                "jobs": [
                    {
                        "id": "j_vid_1",
                        "status": "running",
                        "region": "香港",
                        "video_prompt": "测试分镜",
                    }
                ],
            },
            {},
        )
    )
    rec = asyncio.run(store.get_run(rid))
    assert rec is not None
    asyncio.run(
        store.update_run(
            rid,
            status=RunStatus.RUNNING,
            current_node="produce_videos",
            state=rec["state"],
            budget=rec["budget"],
        )
    )
    app = create_control_plane_app(
        db_path=db,
        registry_path=_offline_registry(tmp_path),
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        body = client.get(f"/api/v1/studio/batches/{rid}").json()["batch"]
        assert body["run_status"] == "ESCALATED"
        assert body["status"] == "failed"
        assert "重试" in body["last_error"]["error"]
        assert "重新出文案" not in body["last_error"]["error"]
        assert body["jobs"][0]["status"] == "failed"


def test_protagonist_wardrobe_sequential_random_and_override(tmp_path: Path) -> None:
    # 1. Pure selection algorithm checks (sequential + start_index wrap + balanced no-consecutive-repeat random)
    outfit_1 = tmp_path / "huahua_white_shirt.png"
    outfit_2 = tmp_path / "huahua_green_dress.png"
    outfit_3 = tmp_path / "huahua_beige_knit.png"
    outfit_1.write_bytes(b"\x89PNG\r\n\x1a\nOUTFIT_1_WHITE")
    outfit_2.write_bytes(b"\x89PNG\r\n\x1a\nOUTFIT_2_GREEN")
    outfit_3.write_bytes(b"\x89PNG\r\n\x1a\nOUTFIT_3_BEIGE")

    wardrobe_raw = [
        {"id": "o1", "name": "白衬衫", "path": str(outfit_1)},
        {"id": "o2", "name": "淡绿新中式", "path": str(outfit_2)},
        {"id": "o3", "name": "米色针织", "path": str(outfit_3)},
    ]
    norm = normalize_wardrobe_items(wardrobe_raw)
    assert [x["id"] for x in norm] == ["o1", "o2", "o3"]

    seq_picks = select_wardrobe_outfits(norm, 5, mode="sequential", start_index=1)
    assert [x["id"] for x in seq_picks] == ["o2", "o3", "o1", "o2", "o3"]

    rand_picks = select_wardrobe_outfits(norm, 9, mode="random", rng=random.Random(42))
    assert len(rand_picks) == 9
    assert {x["id"] for x in rand_picks} == {"o1", "o2", "o3"}
    for prev, cur in itertools.pairwise(rand_picks):
        assert prev["id"] != cur["id"], "Adjacent videos should not repeat the same outfit"

    # 2. End-to-end Studio API: sequential assignment, manual override on job 4, and random batch
    reg_copy = _offline_registry(tmp_path)
    app = create_control_plane_app(
        db_path=tmp_path / "wardrobe.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    mock_libtv = _MockLibTvCliProvider(tmp_path)
    lobby = _make_dummy_png(tmp_path / "lobby.png")
    audio = _make_mp3(tmp_path / "voice.mp3", seconds=8)

    with TestClient(app) as client:
        rt = app.state.runtime
        rt.router.register_provider("libtv.cli", mock_libtv)
        rt.router.reload_from_yaml()

        def _wait_run(rid: str, timeout: float = 20.0) -> dict[str, Any]:
            deadline = time.time() + timeout
            while time.time() < deadline:
                b = client.get(f"/api/v1/studio/batches/{rid}").json()["batch"]
                if b.get("run_status") in ("DONE", "ESCALATED", "CANCELLED"):
                    return b
                time.sleep(0.08)
            raise AssertionError(f"Run {rid} did not finish within {timeout}s")

        # 2a. Sequential batch: 2 regions x 2 variants = 4 videos across 3 outfits -> o1, o2, o3, o1
        r_seq = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(outfit_1),
                    "lobby": str(lobby),
                    "reference_audio": str(audio),
                },
                "protagonist_wardrobe": wardrobe_raw,
                "wardrobe_mode": "sequential",
                "regions": ["新加坡", "马来西亚"],
                "variants_per_region": 2,
                "duration": 26,
                "concurrency": 1,
                "plan_only": True,
                "use_fallback_planner": True,
            },
        )
        assert r_seq.status_code == 200
        seq_run_id = r_seq.json()["run_id"]
        seq_batch = _wait_run(seq_run_id)
        assert seq_batch["wardrobe_mode"] == "sequential"
        assert seq_batch["wardrobe_count"] == 3
        assert len(seq_batch["jobs"]) == 4
        assert [j["outfit_id"] for j in seq_batch["jobs"]] == ["o1", "o2", "o3", "o1"]
        assert [j["outfit_name"] for j in seq_batch["jobs"]] == ["白衬衫", "淡绿新中式", "米色针织", "白衬衫"]

        # Manually override Job #4 to wear o2 ("淡绿新中式") before producing videos
        job4_id = seq_batch["jobs"][3]["id"]
        r_prod = client.post(
            f"/api/v1/studio/batches/{seq_run_id}/produce",
            json={
                "edits": {
                    job4_id: {
                        "outfit_id": "o2",
                        "outfit_name": "淡绿新中式",
                        "outfit_path": str(outfit_2),
                    }
                },
                "protagonist_wardrobe": wardrobe_raw,
                "wardrobe_mode": "sequential",
                "model_id": "wan_3_0",
            },
        )
        assert r_prod.status_code == 200
        done_seq = _wait_run(seq_run_id)
        assert done_seq["status"] == "done"
        assert [j["outfit_id"] for j in done_seq["jobs"]] == ["o1", "o2", "o3", "o2"]

        # Verify all 3 distinct protagonist images were uploaded once, and each job used its exact @图片1 node key!
        assert mock_libtv.upload_calls == 1
        uploaded_slots = mock_libtv.recorded_uploaded_slots[0]
        protagonist_slots = [s for s in uploaded_slots if s == "protagonist" or s.startswith("protagonist_w_")]
        assert len(protagonist_slots) == 3

        assert len(mock_libtv.recorded_ref_node_keys) == 4
        first_keys = [keys[0] for keys in mock_libtv.recorded_ref_node_keys]
        assert first_keys[0] == "node_protagonist"
        assert first_keys[1] != first_keys[0]
        assert first_keys[2] != first_keys[0] and first_keys[2] != first_keys[1]
        assert first_keys[3] == first_keys[1]  # Job #4 manual override matches Outfit #2!

        # 2b. Random batch: 5 videos across 3 outfits -> all 3 outfits covered, no adjacent repeats
        r_rand = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(outfit_1),
                    "lobby": str(lobby),
                    "reference_audio": str(audio),
                },
                "protagonist_wardrobe": wardrobe_raw,
                "wardrobe_mode": "random",
                "regions": ["台湾"],
                "variants_per_region": 5,
                "duration": 26,
                "plan_only": True,
                "use_fallback_planner": True,
            },
        )
        assert r_rand.status_code == 200
        rand_batch = _wait_run(r_rand.json()["run_id"])
        assert rand_batch["wardrobe_mode"] == "random"
        rand_ids = [j["outfit_id"] for j in rand_batch["jobs"]]
        assert len(rand_ids) == 5
        assert set(rand_ids) == {"o1", "o2", "o3"}
        for a, b in itertools.pairwise(rand_ids):
            assert a != b


def _make_textured_collage_png(
    path: Path,
    layout_key: str,
    *,
    width: int = 360,
    height: int = 360,
    gutter_px: int = 4,
) -> Path:
    """Synthesize a realistic multi-cell textured clothing collage PNG (bordered or borderless) using FFmpeg."""
    from transports.media_pool import MediaProcessPool

    boxes, _, _ = MediaProcessPool._build_layout_boxes(layout_key)
    buf = bytearray([250] * (width * height))
    palettes = [45, 195, 90, 225, 65, 175, 120, 210, 80]
    for ci, (nx0, ny0, nx1, ny1) in enumerate(boxes):
        x0 = round(nx0 * width) + (gutter_px if nx0 > 0 else 0)
        x1 = round(nx1 * width) - (gutter_px if nx1 < 1 else 0)
        y0 = round(ny0 * height) + (gutter_px if ny0 > 0 else 0)
        y1 = round(ny1 * height) - (gutter_px if ny1 < 1 else 0)
        base_luma = palettes[ci % len(palettes)]
        phase = (ci + 1) * 19
        for y in range(max(0, y0), min(height, y1)):
            row_off = y * width
            for x in range(max(0, x0), min(width, x1)):
                # Smooth textured clothing silhouette per cell (different base & pattern per cell)
                wave = ((x * (ci % 3 + 1) + y * ((ci + 1) % 3 + 1) + phase) % 37) - 18
                buf[row_off + x] = max(10, min(240, base_luma + wave))

    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-s",
            f"{width}x{height}",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            str(path),
        ],
        input=bytes(buf),
        check=True,
        capture_output=True,
    )
    return path


def test_wardrobe_ai_tryon_all_modes_and_auto_grid_detection(tmp_path: Path) -> None:
    # 1. Verify LibTV image CLI argument builders for Seedream 5.5 and Kling Image 4.0
    sd_args = build_image_node_args(
        model_id="seedream_5_5",
        prompt="给 @图片1 换上 @图片2 衣服",
        project_id="proj_w",
        node_name="tryon_1",
        ratio="9:16",
        quality="2K",
        count=1,
        ref_node_keys=["k_base", "k_garment"],
    )
    assert "model=Seedream 5.5" in sd_args
    assert "modeType=image2image" in sd_args
    assert "quality=2K" in sd_args
    assert "ratio=9:16" in sd_args
    assert sd_args.count("--left") == 2

    kling_args = build_image_node_args(
        model_id="kling_image_4_0",
        prompt="写实换装测试",
        project_id="proj_w",
        node_name="tryon_kling",
        ratio="3:4",
        quality="4K",
        ref_node_keys=["k_base"],
    )
    assert "model=Kling Image 4.0" in kling_args
    assert "resolution=4k" in kling_args
    assert "result_type=single" in kling_args

    # 2. End-to-end Studio API: garment image + cache + text + auto-detect 2/3/4/5/6/8/9 grids & batch generate
    reg_copy = _offline_registry(tmp_path)
    app = create_control_plane_app(
        db_path=tmp_path / "tryon.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    mock_libtv = _MockLibTvCliProvider(tmp_path)
    base_face = _make_textured_collage_png(tmp_path / "huahua_base.png", "1x1", width=240, height=320, gutter_px=0)
    single_garment = _make_textured_collage_png(tmp_path / "green_dress.png", "1x1", width=240, height=300, gutter_px=0)

    with TestClient(app) as client:
        rt = app.state.runtime
        rt.router.register_provider("libtv.cli", mock_libtv)
        rt.router.reload_from_yaml()

        # Bootstrap lists all 9 image models
        boot = client.get("/api/v1/studio/bootstrap").json()
        img_ids = {m["id"] for m in boot["image_models"]}
        assert {"seedream_5_5", "general_pro", "seedream_4_6", "kling_image_4_0"}.issubset(img_ids)

        # Mode 2: Garment image -> Seedream 5.5 + SHA-256 idempotent cache hit on repeat
        r_garment = client.post(
            "/api/v1/studio/wardrobe/generate",
            json={
                "base_protagonist_path": str(base_face),
                "items": [{"name": "淡绿旗袍", "garment_path": str(single_garment), "outfit_desc": "收腰修身"}],
                "model_id": "seedream_5_5",
                "ratio": "9:16",
                "quality": "2K",
            },
        )
        assert r_garment.status_code == 200
        g_data = r_garment.json()
        assert len(g_data["generated"]) == 1
        assert g_data["generated"][0]["model_name"] == "Seedream 5.5"
        assert g_data["generated"][0]["cached"] is False
        output = Path(g_data["generated"][0]["path"])
        assert output.resolve().parent == (tmp_path / "assets_library" / "wardrobe").resolve()
        assert output.is_file()
        assert mock_libtv.image_calls == 1
        assert len(mock_libtv.recorded_image_calls[0]["ref_node_keys"]) == 2

        # Exact same call -> 0-credit SHA-256 cache hit!
        r_garment_cached = client.post(
            "/api/v1/studio/wardrobe/generate",
            json={
                "base_protagonist_path": str(base_face),
                "items": [{"name": "淡绿旗袍", "garment_path": str(single_garment), "outfit_desc": "收腰修身"}],
                "model_id": "seedream_5_5",
                "ratio": "9:16",
                "quality": "2K",
            },
        )
        assert r_garment_cached.status_code == 200
        assert r_garment_cached.json()["generated"][0]["cached"] is True
        assert mock_libtv.image_calls == 1

        # Mode 3: Text description only -> General image Pro
        r_text = client.post(
            "/api/v1/studio/wardrobe/generate",
            json={
                "base_protagonist_path": str(base_face),
                "items": [{"name": "香槟小香风", "outfit_desc": "香槟米白小香风粗花呢套装"}],
                "model_id": "general_pro",
                "ratio": "9:16",
                "quality": "2K",
            },
        )
        assert r_text.status_code == 200
        assert r_text.json()["generated"][0]["model_name"] == "General image Pro"
        assert mock_libtv.image_calls == 2
        assert len(mock_libtv.recorded_image_calls[1]["ref_node_keys"]) == 1
        assert "香槟米白小香风" in mock_libtv.recorded_image_calls[1]["prompt"]

        # Mode 4a: Auto-detect & slice ALL 2/3/4/5/6/8/9 grid layouts (grid_count=0, layout="auto"!)
        auto_cases = [
            ("2x1", 2, 360, 260, 4),
            ("1x2", 2, 260, 360, 4),
            ("3x1", 3, 360, 220, 4),
            ("2+1", 3, 320, 340, 4),
            ("2x2", 4, 340, 340, 4),
            ("2x2", 4, 340, 340, 0),  # borderless 4-grid!
            ("2+3", 5, 360, 340, 4),  # asymmetric 5-grid (top 2 + bottom 3)!
            ("3+2", 5, 360, 340, 4),  # asymmetric 5-grid (top 3 + bottom 2)!
            ("3x2", 6, 360, 300, 4),
            ("2x3", 6, 300, 360, 4),
            ("4x2", 8, 400, 280, 4),
            ("2x4", 8, 280, 400, 4),
            ("3x3", 9, 360, 360, 4),
            ("3x3", 9, 360, 360, 0),  # borderless 9-grid!
        ]
        for idx_c, (expected_layout, expected_cnt, w, h, gutter) in enumerate(auto_cases):
            collage = _make_textured_collage_png(
                tmp_path / f"auto_grid_{idx_c}_{expected_layout.replace('+', 'p')}.png",
                expected_layout,
                width=w,
                height=h,
                gutter_px=gutter,
            )
            resp = client.post(
                "/api/v1/studio/wardrobe/split-grid",
                json={"image_path": str(collage), "grid_count": 0, "layout": "auto"},
            )
            assert resp.status_code == 200
            d = resp.json()
            assert d["auto_detected"] is True
            assert d["layout"] == expected_layout, f"Expected {expected_layout} (gutter={gutter}), got {d}"
            assert d["count"] == expected_cnt
            assert len(d["cells"]) == expected_cnt
            assert all(Path(c["path"]).is_file() for c in d["cells"])

        # Mode 4b: Direct 5-grid (2+3) auto-detect & batch try-on generation via /wardrobe/generate
        grid_5 = _make_textured_collage_png(tmp_path / "batch_5_grid.png", "2+3", width=360, height=340, gutter_px=4)
        r_grid_gen = client.post(
            "/api/v1/studio/wardrobe/generate",
            json={
                "base_protagonist_path": str(base_face),
                "grid_image_path": str(grid_5),
                "grid_count": 0,
                "grid_layout": "auto",
                "grid_name_prefix": "五宫格春装",
                "model_id": "seedream_5_5",
                "ratio": "9:16",
                "quality": "2K",
            },
        )
        assert r_grid_gen.status_code == 200
        grid_gen_data = r_grid_gen.json()
        assert grid_gen_data["grid"]["layout"] == "2+3"
        assert grid_gen_data["grid"]["auto_detected"] is True
        assert len(grid_gen_data["generated"]) == 5
        assert all(Path(g["path"]).is_file() for g in grid_gen_data["generated"])
        assert all(g["name"].startswith("五宫格春装-") for g in grid_gen_data["generated"])
        assert mock_libtv.image_calls == 2 + 5


def test_jimeng_seed_audio_15_cli_e2e_upload_run_wait_download(tmp_path: Path) -> None:
    """Verify JimengAudioProvider executes official `dreamina-canvas` CLI end-to-end for Seed Audio 1.5."""
    ref_audio = _make_mp3(tmp_path / "huahua_ref.mp3", seconds=3)
    src_video = _make_mp4(tmp_path / "clip.mp4", seconds=2.5)
    out_speech = tmp_path / "sa15_speech.mp3"
    out_music = tmp_path / "sa15_music.mp3"

    canvas_uuid = "11111111-1111-4111-8111-111111111111"
    aud_rid = "22222222-2222-4222-8222-222222222222"
    vid_rid = "33333333-3333-4333-8333-333333333333"
    out_rid = "44444444-4444-4444-8444-444444444444"
    sub_uuid = "55555555-5555-4555-8555-555555555555"

    cmds: list[list[str]] = []
    trigger_credit_gate = False

    async def _fake_runner(cmd: list[str], _timeout: float) -> tuple[int, str, str]:
        cmds.append(list(cmd))
        if cmd[-2:] == ["canvas", "current"]:
            return 0, json.dumps({"ok": True, "data": {"currentCanvas": None}}), ""
        if "canvas" in cmd and "create" in cmd:
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "project": {
                                "projectId": canvas_uuid,
                                "webUrl": f"https://jimeng.jianying.com/ai-tool/canvas/{canvas_uuid}",
                            }
                        },
                    }
                ),
                "",
            )
        if "resource" in cmd and "upload" in cmd:
            mtype = cmd[cmd.index("--type") + 1]
            rid = aud_rid if mtype == "audio" else vid_rid
            return 0, json.dumps({"ok": True, "data": {"resourceId": rid, "mediaType": mtype}}), ""
        if "node" in cmd and "create" in cmd and "audio" in cmd:
            if trigger_credit_gate:
                return (
                    10,
                    json.dumps(
                        {
                            "schemaVersion": "2",
                            "error": {"code": 40018, "message": "Approval required"},
                            "creditConfirmation": {"reason": "unconfirmed", "minimumCreditCeiling": 40},
                            "partialData": {"items": [{"nodeId": "node_cc", "submitId": sub_uuid}]},
                        }
                    ),
                    "",
                )
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "node": {"nodeId": "node_sa15_1"},
                            "submission": {"submitId": sub_uuid},
                        },
                    }
                ),
                "",
            )
        if "operation" in cmd and "wait" in cmd:
            return (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "data": {
                            "operationRef": sub_uuid,
                            "state": "succeeded",
                            "resources": [{"resourceId": out_rid, "state": "succeeded"}],
                        },
                    }
                ),
                "",
            )
        if "resource" in cmd and "download" in cmd:
            target = Path(cmd[cmd.index("--output") + 1])
            target.write_bytes(b"ID3MOCK_JIMENG_SEED_AUDIO_15")
            return 0, json.dumps({"ok": True, "data": {"resourceId": out_rid, "path": str(target), "size": 28}}), ""
        raise AssertionError(f"Unexpected dreamina-canvas cmd: {cmd}")

    provider = JimengAudioProvider(runner=_fake_runner)

    # 1. Dialogue with BOTH voice clone (audio ref) and video sync (video ref) -> seed_audio_v1_5 omni-dubbing
    res = asyncio.run(
        provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id="r_sa15_1",
                node_name="dialogue",
                payload={
                    "action": "seed_audio_15",
                    "audio_tool": "speech",
                    "prompt": "台灣懂翡翠的姊妹快看过来！",
                    "ref_audio_path": str(ref_audio),
                    "video_path": str(src_video),
                    "expression": "丰富",
                    "speed": 10,
                    "output_path": str(out_speech),
                    "work_dir": str(tmp_path),
                },
            )
        )
    )
    assert res.status == "completed"
    assert out_speech.is_file()
    assert res.data["project_id"] == canvas_uuid
    assert res.data["model"] == "seed_audio_v1_5"
    assert res.data["refs_used"] == [f"res:{aud_rid}", f"res:{vid_rid}"]
    create_cmd = next(c for c in cmds if "node" in c and "create" in c)
    assert "--model" in create_cmd and create_cmd[create_cmd.index("--model") + 1] == "seed_audio_v1_5"
    assert "--scenario" in create_cmd and create_cmd[create_cmd.index("--scenario") + 1] == "omni-dubbing"
    assert f"res:{aud_rid}" in create_cmd and f"res:{vid_rid}" in create_cmd

    # 2. Music mode -> seed_music_1.0 with duration clamped >= 30s and reusing canvas UUID
    cmds.clear()
    res_m = asyncio.run(
        provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id="r_sa15_2",
                node_name="music",
                payload={
                    "action": "seed_audio_15",
                    "project_id": canvas_uuid,
                    "audio_tool": "music",
                    "prompt": "轻奢东方钢琴配乐",
                    "duration": 22,
                    "output_path": str(out_music),
                    "work_dir": str(tmp_path),
                },
            )
        )
    )
    assert res_m.status == "completed"
    assert out_music.is_file()
    assert not any("canvas" in c for c in cmds)  # Reused existing canvas UUID!
    m_cmd = next(c for c in cmds if "node" in c and "create" in c)
    assert m_cmd[m_cmd.index("--mode") + 1] == "music"
    assert m_cmd[m_cmd.index("--model") + 1] == "seed_music_1.0"
    assert m_cmd[m_cmd.index("--duration") + 1] == "30"

    # 3. Exit code 10 (credit confirmation HITL) surfaces clear NonRetryableTransportError
    trigger_credit_gate = True
    with pytest.raises(NonRetryableTransportError, match="40 积分"):
        asyncio.run(
            provider.invoke(
                CapabilityRequest(
                    capability=CapabilityType.AUDIO_GENERATE,
                    run_id="r_sa15_3",
                    node_name="credit_gate",
                    payload={
                        "action": "seed_audio_15",
                        "project_id": canvas_uuid,
                        "audio_tool": "speech",
                        "prompt": "积分确认测试",
                        "output_path": str(tmp_path / "cc.mp3"),
                        "work_dir": str(tmp_path),
                    },
                )
            )
        )
