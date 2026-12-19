"""Offline desktop regressions for Mandarin narration aimed at Chinese speakers in Japan."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from showroom_copy.language import MANDARIN_VOICE, speech_language_issue
from showroom_copy.visuals import video_prompt
from tests import test_copy_studio as studio
from transports import asr_engine
from transports.media_pool import MediaPoolProvider
from workflows.shihuaji_assets import ensure_mandarin_voice, get_region_profile

desktop = studio.desktop


def _japan_copy(*, mixed=False):
    item = studio.short_copy()
    item["guest_copy"] = item["guest_copy"].replace("新加坡", "日本")
    item["hook"] = item["guest_copy"]
    item["creative_brief"]["local_cues"] = [item["hook"]]
    if mixed:
        item["pivot_line"] = "原来底子差得远。こちらが綺麗です。"
    item["copywriting"] = item["guest_copy"] + item["pivot_line"] + item["spokesperson_copy"]
    return item


@pytest.mark.parametrize("omit_voice_line", [False, True])
def test_japan_uses_mandarin_even_if_storyboard_omits_voice_rule(desktop, omit_voice_line):
    client, _, provider = desktop
    copy = _japan_copy()
    respond = studio.writer(lambda _: copy)

    async def with_visual_sign(req):
        result = await respond(req)
        if req.node_name.startswith("prompt_"):
            lines = result.data["video_prompt"].splitlines()
            if omit_voice_line:
                lines = [line for line in lines if not line.startswith("声音与对白规则：")]
            result.data["video_prompt"] = "\n".join(lines).replace(
                "展厅纪实", "街景中日文招牌「いらっしゃいませ」虚化", 1,
            )
        return result

    provider.response_factory = with_visual_sign
    [(job, _)] = studio.submit(client, regions=["日本"], duration=15)
    assert job["status"] == "planned", job.get("error")
    assert job["copywriting"] == copy["copywriting"]
    assert job["english_copywriting"] == copy["english_copywriting"]
    assert "いらっしゃいませ" in job["video_prompt"]
    assert "普通话" in job["video_prompt"].split("【逐镜分镜】")[0]
    copy_request, storyboard_request = provider.calls
    assert "普通话" in copy_request.payload["prompt"]
    assert "普通话" in storyboard_request.payload["prompt"]


@pytest.mark.parametrize("repair", [False, True])
def test_japanese_spoken_line_requires_corrected_copy_before_storyboard(desktop, repair):
    client, _, provider = desktop
    attempts = iter([_japan_copy(mixed=True), _japan_copy(mixed=not repair)])
    provider.response_factory = studio.writer(lambda _: next(attempts))
    [(job, _)] = studio.submit(client, regions=["日本"], duration=15)
    assert [req.node_name.split("_")[0] for req in provider.calls] == (
        ["copy", "copy", "prompt"] if repair else ["copy", "copy"]
    )
    if repair:
        assert job["status"] == "planned", job.get("error")
        assert job["copywriting"] == _japan_copy()["copywriting"]
        assert "こちら" not in job["video_prompt"]
    else:
        assert job["status"] == "failed" and job["error"]
        assert not job.get("video_prompt")


@pytest.mark.parametrize("edit", ["speech", "voice_instruction"])
def test_japanese_speech_or_direction_cannot_be_queued_after_edit(desktop, monkeypatch, edit):
    client, runtime, provider = desktop
    provider.response_factory = studio.writer(lambda _: _japan_copy())
    [(job, url)] = studio.submit(client, regions=["日本"], duration=15)
    assert job["status"] == "planned", job.get("error")
    queued = []
    monkeypatch.setattr(runtime.scheduler, "submit_background", queued.append)
    if edit == "speech":
        patch = {"copywriting": _japan_copy(mixed=True)["copywriting"], "sync_prompt": True, "sync_mode": "inplace"}
    else:
        prompt = job["video_prompt"].replace("展厅纪实", "花花用日语口播。展厅纪实", 1)
        patch = {"video_prompt": prompt, "sync_prompt": False}
    saved = client.patch(url, json=patch)
    assert saved.status_code == 200, saved.text
    assert saved.json()["job"]["copy_review_pending"]
    produce = url.split("/jobs/")[0] + "/produce"
    blocked = client.post(produce, json={"only_job_id": job["id"]})
    assert blocked.status_code == 422, blocked.text
    assert not queued and provider.call_count == 2


@pytest.mark.parametrize("direction", [
    "语言：日语", "花花用日文配音", "同步对白（日本語）", "画外音：こんにちは", "用 日 语 说",
    "Japanese voiceover", "speak in Japanese", "日语发音", "用粤语口播",
])
def test_override_is_blocked_even_with_correct_header(direction):
    assert speech_language_issue("我在日本百货专柜试了手镯。", MANDARIN_VOICE + direction)


def test_local_details_and_signs_do_not_set_speech_language():
    copy = "在日本，我下班顺路去百货专柜试戴翡翠手镯，预算是五万日元。"
    assert not speech_language_issue(copy, "用日文招牌做背景。禁止使用日语配音。")
    args = dict(region="日本", role="visitor", products=["手镯"], seconds=15, seed=4)
    prompt = video_prompt(copy, **args)
    assert MANDARIN_VOICE in prompt
    with pytest.raises(ValueError, match="普通话"):
        video_prompt(copy + "ｺﾝﾆﾁﾊ", **args)
    for market in ("jp", "日本", "Japan", "global", "法国", "新加坡", "台湾"):
        profile = get_region_profile(market)
        fixed = ensure_mandarin_voice("【本条视频总时长：15秒】\n开始试戴。", profile)
        assert fixed.startswith("【本条视频总时长") and MANDARIN_VOICE in fixed
        assert ensure_mandarin_voice(fixed, profile) == fixed
    assert ensure_mandarin_voice("香港粤语。", get_region_profile("香港")) == "香港粤语。"
    legacy = "声音与对白规则：用自然国语（可适当带日本习惯用语）演绎全部口播。"
    assert "在日华人常用的中文生活用语" in ensure_mandarin_voice(legacy, get_region_profile("日本"))


def test_japan_redub_rejects_non_mandarin_before_provider(desktop):
    client, _, provider = desktop
    provider.response_factory = studio.writer(lambda _: _japan_copy())
    [(job, url)] = studio.submit(client, regions=["日本"], duration=15)
    assert job["status"] == "planned"
    for endpoint, body in (
        ("seed-audio", {"mode": "dialogue", "language": "ja"}),
        ("seed-audio", {"mode": "dialogue", "prompt": "きれいですね"}),
        ("doubao-tts", {"text": "日本の翡翠", "apply_mode": "preview_only"}),
        ("doubao-tts", {"text": "我在日本试戴翡翠手镯。", "context_text": "用日语朗读"}),
    ):
        result = client.post(url + "/" + endpoint, json=body)
        assert result.status_code == 422 and "普通话" in result.json()["detail"]
    assert provider.call_count == 2


async def test_audio_language_detection_is_unbiased_and_local(monkeypatch, tmp_path):
    detector = AsyncMock(return_value={"language": "ja", "text": "これは翡翠です"})
    monkeypatch.setattr(asr_engine, "transcribe_media", detector)
    monkeypatch.setattr(asr_engine, "is_mlx_whisper_available", lambda: True)
    monkeypatch.setattr(asr_engine, "_cached_whisper_path", lambda: None)
    assert (await asr_engine.detect_local_speech("example.mp4"))["unavailable"]
    detector.assert_not_awaited()
    monkeypatch.setattr(asr_engine, "_cached_whisper_path", lambda: tmp_path)
    assert (await asr_engine.detect_local_speech("example.mp4"))["language"] == "ja"
    detector.assert_awaited_once_with("example.mp4", language=None, initial_prompt=None, model_repo=str(tmp_path))


async def test_media_gate_and_subtitles_share_one_unprompted_transcript(monkeypatch):
    provider = MediaPoolProvider(max_workers=1)
    speech = {"language": "zh", "text": "我在日本试戴翡翠手镯。", "segments": [
        {"start": 0.5, "end": 3.5, "text": "我在日本试戴翡翠手镯。"},
    ]}
    gate = AsyncMock(return_value={"passed": True})
    detect = AsyncMock(return_value=speech)
    transcribe = AsyncMock(side_effect=AssertionError("must reuse speech detection for subtitle timing"))
    monkeypatch.setattr(provider.pool, "gate_check", gate)
    monkeypatch.setattr(asr_engine, "detect_local_speech", detect)
    monkeypatch.setattr(asr_engine, "transcribe_media", transcribe)
    result = await provider.invoke(CapabilityRequest(
        capability=CapabilityType.MEDIA_PROCESS, run_id="jp", node_name="gate",
        payload={"operation": "gate_check", "file_path": "demo.mp4", "detect_speech_language": True},
    ))
    detect.assert_awaited_once_with("demo.mp4")
    _, source = await provider.pool._resolve_timed_segments_asr(
        Path("demo.mp4"), text=speech["text"], dur=5, zh_script="original", has_audio=True,
        align_with_asr=True, asr_language="zh", asr_result=result.data["speech_asr"],
    )
    assert source == "asr_aligned"
    transcribe.assert_not_awaited()


@pytest.mark.parametrize("speech, expected", [
    ({"language": "ja", "text": "これは翡翠です"}, "failed"),
    ({"language": "zh", "text": "日本的翡翠手镯，很漂亮ですね。"}, "failed"),
    ({"language": "zh", "text": "我在日本试戴两只翡翠手镯。"}, "done"),
    ({"unavailable": "no_local_model"}, "unverified"),
])
def test_japan_final_video_checks_actual_audio_not_subtitle(desktop, monkeypatch, tmp_path, speech, expected):
    client, runtime, provider = desktop
    provider.response_factory = studio.writer(lambda _: _japan_copy())
    refs = {}
    for slot in ("protagonist", "lobby", "reference_audio"):
        path = tmp_path / slot
        path.write_bytes(slot.encode())
        refs[slot] = str(path)
    calls = []
    execute = runtime.executor.execute

    async def fake_media(req, budget_state):
        data = {}
        if req.capability == CapabilityType.VIDEO_GENERATE:
            if req.payload.get("action") == "upload_refs":
                data = {"project_id": "fake", "uploaded_refs": {r["slot"]: r["slot"] for r in req.payload["refs"]}}
            else:
                calls.append(req.payload["prompt"])
                path = Path(req.payload["output_path"])
                assert path.resolve().is_relative_to(tmp_path.resolve())
                path.write_bytes(b"mock video")
                data = {"output_path": str(path)}
        elif req.capability == CapabilityType.MEDIA_PROCESS:
            if req.payload["operation"] == "gate_check":
                assert req.payload.get("detect_speech_language")
                data = {"passed": True, "speech_asr": speech}
            if req.payload["operation"] == "export_bilingual_srt":
                assert req.payload.get("asr_result") == speech
        else:
            return await execute(req, budget_state)
        return CapabilityResult(provider="offline", status="completed", data=data)

    monkeypatch.setattr(runtime.executor, "execute", fake_media)
    [(job, url)] = studio.submit(
        client, regions=["日本"], duration=15, references=refs, normalize_loudness=False, enable_sound=True,
    )
    # A manual edit removed the binding while leaving all Chinese dialogue intact.
    bare = job["video_prompt"].replace(MANDARIN_VOICE, "")
    payload = {"only_job_id": job["id"], "edits": {job["id"]: {"video_prompt": bare}}}
    response = client.post(url.split("/jobs/")[0] + "/produce", json=payload)
    assert response.status_code == 200, response.text
    [result] = studio._wait_batch(client, url.split("/")[-3])["jobs"]
    assert len(calls) == 1 and calls[0].count(MANDARIN_VOICE) == 1
    if expected == "failed":
        assert result["status"] == "failed" and "日语" in result["error"]
        assert not result["output_path"] and result["failed_outputs"]
    else:
        assert result["status"] == "done" and result["output_path"]
        assert ("请试听" in result["detail"]) == (expected == "unverified")
