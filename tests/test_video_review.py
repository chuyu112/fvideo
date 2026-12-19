"""Tests for independent multimodal video + audio + subtitle review ("审片") and outfit persistence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityResult
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from transports.base import BaseProvider
from workflows.video_review import (
    build_video_review_prompt,
    review_generated_video,
    select_video_reviewer,
)


class _MockVisionReviewer(BaseProvider):
    def __init__(self, name: str, payload: dict[str, Any]) -> None:
        self.name = name
        self.payload = payload
        self.requests: list[CapabilityRequest] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.requests.append(req)
        return CapabilityResult(status="completed", provider=self.name, data=dict(self.payload))


def test_select_video_reviewer_pinned_independently_of_copy_model() -> None:
    from workflows.shihuaji_assets import resolve_llm_route
    assert resolve_llm_route()[:3] == ("agy.helium", "gemini-helium-high", "high")
    for copy in ("agy:gemini-helium", "gpt-6.3-astra", "agy:gemini-4-neon", "grok:grok-4.6"):
        assert select_video_reviewer(copy_llm_model=copy)[:2] == ("codex.local", "gpt-6.3-astra")
    with pytest.raises(ValueError):
        select_video_reviewer(override_model="agy:gemini-4-neon")
    with pytest.raises(ValueError):
        select_video_reviewer(reasoning_effort="high")


@pytest.mark.asyncio
async def test_review_generated_video_checks_visual_audio_and_subtitles(tmp_path: Path, monkeypatch) -> None:
    async def fake_evidence(src, folder):
        sheet = folder / "sheet.jpg"
        sheet.write_bytes(b"sample")
        return [str(sheet)], "本地语音转写，时间单位秒"

    monkeypatch.setattr("workflows.video_review._review_evidence", fake_evidence)
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"fake-mp4-bytes")
    srt = tmp_path / "demo.zh.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:04,500\n台灣姐姐逛完信義商圈挑翡翠手鐲。\n", encoding="utf-8")
    outfit = tmp_path / "outfit.png"
    outfit.write_bytes(b"fake-png")

    prompt = build_video_review_prompt(
        video_path=str(video),
        region="台湾",
        title="试戴手镯",
        copywriting="台湾姐姐逛完信义商圈挑翡翠手镯。",
        duration_sec=25,
        enable_sound=True,
        outfit_path=str(outfit),
        outfit_name="暖象牙白礼服",
        subtitle_files={"zh_srt": str(srt)},
    )
    assert "繁体中文" in prompt
    assert "台灣姐姐逛完信義商圈挑翡翠手鐲" in prompt
    assert "网状纹裂" in prompt and "货证不符" in prompt
    assert "同帧实物和前后镜" in prompt and "右侧辅助轮廓" in prompt
    assert "中心孔与外径的比例" in prompt and "大孔手镯对小孔圆片" in prompt
    assert "白底局部飘绿手镯对通体满绿手镯" in prompt
    assert "证面未入镜不判货证问题" in prompt and "不推断一致或不符" in prompt
    assert "约略时间" in prompt and "【货证不符】" in prompt
    assert "「拾花集珠宝」或「拾花集珠寶」" in prompt and "「拾花集宝」漏了「珠」" in prompt
    assert "【品牌字错误】" in prompt and "看不清时不得猜字" in prompt
    assert "高冰" in prompt and "镯身厚处的透光层次" in prompt and "不凭抽帧鉴定实物等级" in prompt
    assert "右腕戴表、左腕戴镯，或摘表后右腕单戴手镯，均属正常" in prompt
    assert "【表镯融合】" in prompt and "与手表共用表扣" in prompt and "手腕遮挡" in prompt
    assert "【表镯同腕】" in prompt and "即使两件各自完整、互不接触" in prompt
    assert "允许近景展示整盘手镯" in prompt
    assert "【手镯残缺变形】" in prompt and "断圈" in prompt and "粘连" in prompt
    assert "透视椭圆" in prompt and "画面裁边" in prompt and "托架遮挡" in prompt
    assert "【图册内页缺图】" in prompt and "左页空白、右页全是文字" in prompt
    assert "【图册版面错误】" in prompt and "任一页印有文字、页码、乱码或明显留白" in prompt
    assert "仅口播提到画册、手指遮挡或翻页瞬间不判缺图" in prompt
    assert "【实物画面待核】" in prompt

    reg = tmp_path / "registry.yaml"
    reg.write_text(
        json.dumps(
            {
                "providers": {
                    "agy.neon4": {"type": "custom", "enabled": True},
                    "codex.local": {"type": "custom", "enabled": True},
                },
                "routes": {"vision.analyze": ["agy.neon4", "codex.local"]},
                "concurrency_limits": {"agy.neon4": 4, "codex.local": 4},
            }
        ),
        encoding="utf-8",
    )
    store = StateStore(tmp_path / "review.db")
    await store.init()
    router = CapabilityRouter(reg)
    mock = _MockVisionReviewer(
        "codex.local",
        {
            "verdict": "warn",
            "overall_score": 76,
            "visual_score": 72,
            "audio_score": 85,
            "subtitle_score": 74,
            "summary": "人声自然流畅，但 00:12 手镯微距略偏暗且第 2 句字幕晚了约 0.6 秒。",
            "visual_issues": ["00:12 手镯微距光线偏暗"],
            "audio_issues": [],
            "subtitle_issues": ["00:05 第 2 句字幕起止时间延迟约 0.6 秒"],
            "blocking_issues": [],
            "highlights": ["花花脸部与穿搭稳定自然"],
            "recommended_action": "minor_edit",
        },
    )
    router.register_provider("codex.local", mock)
    router.reload_from_yaml()
    executor = GuardedExecutor(store, router)

    report = await review_generated_video(
        executor,
        run_id="run_rev_1",
        job={
            "id": "job_1",
            "region": "台湾",
            "title": "试戴手镯",
            "copywriting": "台湾姐姐逛完信义商圈挑翡翠手镯。",
            "duration": 25,
            "outfit_path": str(outfit),
            "outfit_name": "暖象牙白礼服",
            "subtitle_zh_path": str(srt),
        },
        video_path=str(video),
        copy_llm_model="agy:gemini-4-neon",
        enable_sound=True,
    )
    assert report["status"] == "done"
    assert report["verdict"] == "warn"
    assert report["overall_score"] == 76
    assert report["visual_score"] == 72
    assert report["audio_score"] == 85
    assert report["subtitle_score"] == 74
    assert report["reviewer_provider"] == "codex.local"
    assert len(mock.requests) == 1
    assert mock.requests[0].payload.get("read_only_media") is True
    assert mock.requests[0].payload["model"] == "gpt-6.3-astra"
    assert mock.requests[0].payload["reasoning_effort"] == "max"
    assert mock.requests[0].allow_fallback is False
    assert len(mock.requests[0].payload["image_inputs"]) == 2
    assert str(video) in mock.requests[0].input_files
    assert str(srt) in mock.requests[0].input_files
    assert str(outfit) in mock.requests[0].input_files


@pytest.mark.parametrize(("visual", "blocking", "expected"), [
    ("", "【货证不符】约 00:05 腕上白底局部飘绿，证书主照通体满绿", "fail"),
    ("【货证不符】约 00:08 实物大孔手镯，证书主照是小孔圆片", "", "fail"),
    ("【证面待核】约 00:07 证书主照模糊，无法确定是否货证不符", "", "warn"),
    ("证书背面朝向镜头，没有看到证面", "", "pass"),
    ("【品牌字错误】约 00:13 画册封面为拾花集宝，缺珠字", "", "fail"),
    ("", "【品牌字错误】约 00:13 画册标题下有明显乱码", "fail"),
    ("门头是拾花集珠寶，画册封底无字，未见品牌字错误", "", "pass"),
    ("【种水画面不符】约 00:09 口播说高冰，连续近景中镯身发白，仅表面反光", "", "fail"),
    ("【种水待核】约 00:08 仅见远景，无法判断通透感", "", "warn"),
    ("【表镯融合】约 00:02 街头花花腕上镯身接入手表的表扣", "", "fail"),
    ("【表镯同腕】约 00:04 同一右腕上同时戴表和手镯，两个独立物件间有空隙", "", "fail"),
    ("", "【表镯同腕】约 00:12 顾客左手腕上同时佩戴手表和翡翠手镯", "fail"),
    ("整盘手镯近景，十多只自然排列，内外轮廓清晰", "", "pass"),
    ("【手镯残缺变形】约 00:08 前排左侧手镯明显断圈，露出两个断面", "", "fail"),
    ("", "【手镯残缺变形】约 00:09 中排两只手镯扭曲粘连", "fail"),
    ("【图册内页缺图】约 00:15 摊开停稳的左页空白，右页密集正文，无翡翠大图", "", "fail"),
    ("【实物画面待核】约 00:06 后排疑有缺口，但抽帧无法看清", "", "warn"),
    ("花花右腕戴表、左腕戴镯，未见表镯融合", "", "pass"),
    ("摘表后右腕单戴手镯，未见表镯融合", "", "pass"),
    ("斜拍透视椭圆，左下角裁边，后排部分被托架遮挡，未见断圈", "", "pass"),
    ("仅口播提到翡翠图册，画面未出现图册", "", "pass"),
    ("翻页瞬间短暂留白，停稳后两页都是完整翡翠实物照", "", "pass"),
    ("【图册内页缺图】右页只有镯身局部，左页完整", "", "fail"),
    ("【图册版面错误】右页翡翠照片有一行小字", "", "fail"),
    ("", "【图册版面错误】左页上半段有明显留白，右页有乱码", "fail"),
])
@pytest.mark.asyncio
async def test_prop_review_checks_override_conflicting_high_score(
    tmp_path: Path, monkeypatch, visual: str, blocking: str, expected: str,
) -> None:
    async def evidence(*args):
        return [], "本地模拟抽帧"

    monkeypatch.setattr("workflows.video_review._review_evidence", evidence)
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"mock")
    executor = AsyncMock(spec=GuardedExecutor)
    executor.execute.return_value = CapabilityResult(status="completed", provider="codex.local", data={
        "verdict": "pass", "overall_score": 96, "recommended_action": "accept",
        "summary": "可投放", "blocking_issues": [blocking] if blocking else [],
        "visual_issues": [visual] if visual else [],
    })

    report = await review_generated_video(executor, run_id="test", job={}, video_path=str(video))
    executor.execute.assert_awaited_once()
    assert report["verdict"] == expected
    if expected == "fail":
        assert report["blocking_issues"] == [blocking or visual]
        assert report["summary"] == (blocking or visual)
        assert report["recommended_action"] != "accept"
    else:
        assert not report["blocking_issues"]
    if expected == "warn":
        assert report["summary"] == visual and report["recommended_action"] == "minor_edit"


def test_auto_video_review_defaults_to_manual_and_checks_cross_shot_jade_consistency() -> None:
    from server.studio_settings import default_studio_settings
    from workflows.shihuaji_assets import ensure_pendant_continuity

    assert default_studio_settings()["auto_video_review"] is False

    prompt = build_video_review_prompt(
        video_path="/tmp/demo.mp4",
        region="台湾",
        title="试戴翡翠佛公吊坠",
        copywriting="刚在台湾展厅试戴这件翡翠吊坠。",
        duration_sec=26,
        enable_sound=True,
    )
    assert "跨镜头主角翡翠一致性" in prompt
    assert "绿蛋面" in prompt and "白冰佛公" in prompt

    raw_story = (
        "参考绑定：@图片1为访客花花（全片严格锁定其长相、发型、穿搭与原有佩饰不变）。\n\n"
        "【逐镜分镜】\n"
        "镜头 1（0.0–5.0 秒）：花花在柜前试戴一件翡翠佛公吊坠，贴肤显白。\n"
        "花花同步对白：「这件佛公吊坠很清透。」\n"
    )
    guarded = ensure_pendant_continuity(raw_story)
    assert "【主角翡翠连续性】" in guarded
    assert "鉴定证书旁展示" not in guarded
    assert ensure_pendant_continuity(guarded) == guarded
    legacy = guarded.replace("到尾镜展示", "到鉴定证书旁展示")
    assert ensure_pendant_continuity(legacy) == legacy
    assert "原有佩饰不变" not in guarded
    assert "不叠加原有绿蛋面项链" in guarded
