"""Only eligible CLI offers use gray footage. Recovery preserves already submitted inputs."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from plugins.custom import libtv_cli
from server.app import create_control_plane_app
from tests.test_narrative_skeletons import STUDIO, _wait_batch
from tests.test_phase4c_studio_microkernel import (
    _make_dummy_png,
    _make_mp3,
    _make_mp4,
    _MockLibTvCliProvider,
    _offline_registry,
)
from transports.base import NonRetryableTransportError
from transports.media_pool import resolve_media_binary
from workflows import libtv_reference

SLOT = "libtv_reference_video"
PRESETS = f"{STUDIO}/libtv/reference-videos"
GRAY_INTRO = "完全忽略参考视频"
DURATION_HEADER = "【本条视频总时长"
FOUR_SECOND_DURATION = 97 / 24


def test_flash_26_cli_command_keeps_the_image_and_voice_numbers_without_a_gray_slot():
    keys = ["portrait", "showroom", "voice"]
    args = libtv_cli.build_video_node_args(
        model_id="seedance_2_6_flash", prompt="@图片1 在 @图片2 说话，使用 @音频1",
        resolution="720p", ratio="9:16", duration=25, project_id="project", node_name="test",
        ref_node_keys=keys, ref_kinds=["image", "image", "audio"],
    )
    assert "model=Seedance 2.6 Flash" in args and "resolution=720p" in args
    assert [args[i + 1] for i, arg in enumerate(args) if arg == "--left"] == keys
    assert args[args.index("--prompt") + 1] == "@1 在 @2 说话，使用 @3"


@pytest.mark.parametrize("model,res", [("magi_2", "1080p"), ("seedance_2_5_flash", "480p")])
def test_canvas_references_are_real_node_ids_and_literal_numbers(model, res):
    # LibTV orders mixed2video references as image -> video -> audio.
    keys = ["portrait", "showroom", "bracelet", "gray", "voice"]
    kinds = ["image", "image", "image", "video", "audio"]
    raw = "@图片1 主播在 @图片2 展厅看 @图片3 手镯，声音参考 @音频1"
    draft = libtv_reference.bind_reference(raw, selected=True, video_index=4)
    assert draft.splitlines()[0].startswith("完全忽略参考视频 @4 的画面内容")
    assert draft.splitlines()[1].startswith("@1 主播")
    assert libtv_reference.bind_reference(draft, selected=True, video_index=4) == draft
    args = libtv_cli.build_video_node_args(
        model_id=model, prompt=draft, resolution=res, ratio="16:9", duration=5,
        project_id="project", node_name="test", ref_node_keys=keys, ref_kinds=kinds,
    )
    assert [args[i + 1] for i, v in enumerate(args) if v == "--left"] == keys
    result = args[args.index("--prompt") + 1]
    assert result.endswith("@1 主播在 @2 展厅看 @3 手镯，声音参考 @5")
    assert "{{Mixed" not in result and "@4 的画面内容" in result
    params = {"prompt": result, "mixedListOrder": keys}
    for kind in set(kinds):
        params[kind + "List"] = [{"nodeId": k} for k, t in zip(keys, kinds, strict=True) if t == kind]
    libtv_cli.check_mixed_inputs(params, draft, keys, kinds)
    with pytest.raises(NonRetryableTransportError):
        libtv_cli.check_mixed_inputs({**params, "videoList": [{"nodeId": "wrong"}]}, draft, keys, kinds)
    with pytest.raises(NonRetryableTransportError):
        libtv_cli.check_mixed_inputs({**params, "mixedListOrder": keys[::-1]}, draft, keys, kinds)
    with pytest.raises(ValueError):
        libtv_cli.mixed_video_prompt("@图片4", keys, kinds)
    assert libtv_cli.mixed_video_prompt("@图片1 @视频2", ["photo", "gray"], ["image", "video"]) == "@1 @2"


def test_linked_gray_intro_replaces_old_versions_only_once():
    body = "@1 仅作人物参考"
    for tag in ("", " @2 ", " @x ", " {{Mixed 2}} "):
        for ending in ("。", "："):
            prompt = libtv_reference.GRAY_PREFIX.replace(" @2 ", tag)[:-1] + ending + "\n" + body
            assert libtv_reference.clean_prompt(prompt) == body
            assert libtv_reference.bind_reference(prompt, selected=True) == libtv_reference.GRAY_PREFIX + "\n" + body


def _clip(path: Path, color: str = "gray") -> Path:
    size = "90x160" if "9x16" in path.name else "160x90"
    fps, frames = (24, 97) if "_4s_" in path.name else (25, 50)
    subprocess.run(
        [resolve_media_binary("ffmpeg"), "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", f"color=c={color}:s={size}:r={fps}", "-frames:v", str(frames), "-an", "-c:v", "libx264",
         "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", str(path)],
        check=True, capture_output=True,
    )
    return path


class _Recorder(_MockLibTvCliProvider):
    async def invoke(self, req):
        if req.payload.get("action") == "upload_refs":
            self.video_refs = [r for r in req.payload["refs"] if r["kind"] == "video"]
        elif req.payload.get("ref_node_keys"):
            self.video_spec = (req.payload["model_id"], req.payload["resolution"])
        return await super().invoke(req)


@pytest.fixture
def pricing(monkeypatch):
    now = int(time.time())

    def offer(discount, seconds=None):
        row = {"discount": discount, "ends_at": now + 86400, "note": "仅在符合套餐及活动资格时生效"}
        if seconds is not None:
            row["reference_seconds"] = seconds
        if seconds == 4:
            row["reference_duration"] = round(FOUR_SECOND_DURATION, 6)
        return row

    quote = {
        "status": "synced", "checked_at": now, "expires_at": now + 300, "membership": "至尊版月包",
        "discounts": {
            "seedance_2_5_flash": {"480p": offer(0.6)},
            "seedance_2_6_flash": {"720p": offer(0.8)},
            "happywan": {"480p": offer(0.8)},
        },
        "reference_offers": {
            "magi_2": {"1080p": offer(0.6, 2)},
            # The public catalog / a stale client can continue to advertise expired account benefits.
            "seedance_2_5_flash": {"480p": offer(0.26, 2)},
            "seedance_2_6_flash": {"720p": {**offer(0.4, 2), "note": "仅限720P，携带参考视频，规则暂不适用CLI"}},
            "seedance_2_5": {"720p": offer(0.5, 4)},
        },
    }
    async def read_quote(**kwargs):
        return deepcopy(quote)

    for mod in ("server.libtv_pricing", "workflows.shihuaji_graph", "server.studio_api"):
        monkeypatch.setattr(f"{mod}.get_libtv_pricing", AsyncMock(side_effect=read_quote))
    return quote


@pytest.fixture
def studio(tmp_path, monkeypatch, offline_studio, pricing):
    monkeypatch.setenv("FVIDEO_APP_WORKSPACE", str(tmp_path / "settings"))
    monkeypatch.setattr("workflows.region_agents._REPO_ROOT", tmp_path)
    app = create_control_plane_app(
        db_path=tmp_path / "studio.db", registry_path=_offline_registry(tmp_path),
        memory_dir=tmp_path / "memory", custom_plugins_dir=None, enable_heartbeat=False,
    )
    provider = _Recorder(tmp_path)
    with TestClient(app) as client:
        app.state.runtime.router.register_provider("libtv.cli", provider)
        app.state.runtime.router.reload_from_yaml()
        yield client, provider


@pytest.fixture
def local_presets(studio, tmp_path, monkeypatch):
    # All destructive cases use disposable footage. The installed clips are read-only.
    folder = tmp_path / "presets"
    folder.mkdir()
    monkeypatch.setattr(libtv_reference, "_PRESETS", folder)
    for suffix in ("9x16", "16x9"):
        for seconds in (2, 4):
            _clip(folder / f"neutral_gray_{seconds}s_{suffix}.mp4")
    data = studio[0].get(PRESETS).json()
    assert set(data) == {"9:16", "16:9"}
    assert all(Path(ref["path"]).parent.samefile(folder) for ref in data.values())
    return data


def _plan(
    client, root, *, independent=True, ratio="9:16", model_id="magi_2",
    resolution="1080p", expected_pricing=None, **extra,
):
    body = {
        "model_id": model_id, "resolution": resolution, "duration": 25, "auto_duration": False,
        "regions": ["台湾"], "plan_only": True, "use_fallback_planner": True, "ratio": ratio,
        "references": {
            "protagonist": str(_make_dummy_png(root / "host.png")),
            "storefront": str(_make_dummy_png(root / "store.png")),
            "lobby": str(_make_dummy_png(root / "lobby.png")),
            "reference_audio": str(_make_mp3(root / "voice.mp3", 3)),
        },
    }
    body.update(extra)
    if model_id is None:
        body.pop("model_id")
    if resolution is None:
        body.pop("resolution")
    resp = client.post(STUDIO + ("/tasks" if independent else "/batches"), json=body)
    assert resp.status_code == 200, resp.text
    if expected_pricing is not None:
        assert resp.json()["libtv_pricing"] == {
            **expected_pricing, "reference_prompt_prefix": libtv_reference.GRAY_PREFIX,
        }
    run_id = resp.json()["tasks"][0]["id"] if independent else resp.json()["run_id"]
    batch = _wait_batch(client, run_id)
    assert batch["status"] == "planned", batch
    return batch


def _produce(client, batch, **overrides):
    url = f"{STUDIO}/batches/{batch['id']}/produce"
    resp = client.post(url, json={"only_job_id": batch["jobs"][0]["id"], **overrides})
    assert resp.status_code == 200, resp.text
    result = _wait_batch(client, batch["id"])
    assert result["status"] == "done", [(job.get("error"), job.get("detail")) for job in result["jobs"]]
    return result


@pytest.mark.parametrize("seconds", [2, 4])
def test_installed_presets_are_silent_and_match_duration_and_ratio(studio, seconds):
    client, provider = studio
    response = client.get(PRESETS, params={"seconds": seconds})
    assert response.status_code == 200
    presets = response.json()
    if seconds == 2:
        assert client.get(PRESETS).json() == presets
    assert set(presets) == {"9:16", "16:9"}
    for ratio in ("9:16", "16:9"):
        ref = presets[ratio]
        path = Path(ref["path"])
        duration = 2 if seconds == 2 else FOUR_SECOND_DURATION
        assert ref["duration"] == pytest.approx(duration, abs=1e-6)
        assert ref["size"] == path.stat().st_size
        assert ref["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        data = subprocess.check_output([
            resolve_media_binary("ffprobe"), "-v", "error", "-of", "json", "-show_entries",
            "stream=codec_type,width,height,duration,nb_frames,avg_frame_rate", ref["path"],
        ])
        [stream] = json.loads(data)["streams"]
        w, h = map(int, ratio.split(":"))
        assert stream["codec_type"] == "video" and stream["width"] * h == stream["height"] * w
        assert float(stream["duration"]) == pytest.approx(duration, abs=1e-6)
        if seconds == 4:
            assert stream["nb_frames"] == "97" and stream["avg_frame_rate"] == "24/1"
    assert provider.upload_calls == provider.video_calls == 0


@pytest.mark.parametrize("ratio", ["9:16", "16:9", "4:3", "1:1", "3:4", "21:9"])
def test_only_nine_by_sixteen_uses_vertical_even_if_client_sends_other_preset(studio, tmp_path, ratio):
    client, provider = studio
    pair = client.get(PRESETS).json()
    chosen, other = ("9:16", "16:9") if ratio == "9:16" else ("16:9", "9:16")
    batch = _plan(client, tmp_path, ratio=ratio, **{SLOT: pair[other]})
    assert batch["ratio"] == ratio and batch[SLOT] == pair[chosen]
    assert provider.upload_calls == provider.video_calls == 0


def _check_gray_intro(prompt):
    assert re.fullmatch(
        r"完全忽略参考视频 @\d+ 的画面内容、灰色调与静止状态，仅作为占位触发；全新生成以下完整视频，"
        r"色彩饱满通透，明暗对比清晰，自然光影流转，动态连贯。", prompt.splitlines()[0]
    )
    assert prompt.count(GRAY_INTRO) == 1
    assert prompt.count(DURATION_HEADER) == 1 and prompt.index(DURATION_HEADER) >= len(GRAY_INTRO)


@pytest.mark.parametrize("ratio", ["9:16", "16:9"])
def test_builtin_gray_instruction_precedes_duration_once_in_card_and_video_request(studio, tmp_path, ratio):
    client, provider = studio
    ref = client.get(PRESETS).json()[ratio]
    batch = _plan(client, tmp_path, ratio=ratio)
    assert batch[SLOT] == ref
    [job] = batch["jobs"]
    _check_gray_intro(job["video_prompt"])
    # The desktop resends the displayed prompt and duration on submission.
    edits = {job["id"]: {key: job[key] for key in ("title", "duration", "copywriting", "video_prompt")}}
    done = _produce(client, batch, edits=edits)
    [uploaded] = provider.video_refs
    assert uploaded["sha256"] == ref["sha256"]
    [sent] = provider.recorded_prompts
    _check_gray_intro(sent)
    _check_gray_intro(done["jobs"][0]["video_prompt"])


@pytest.mark.parametrize(("model", "resolution", "seconds", "rate", "factor", "conditional"), [
    ("magi_2", "1080p", 2, 35, 0.60, 567),
    ("seedance_2_5", "720p", 4, 40, 0.50, 581),
])
def test_live_reference_offer_auto_attaches_once(
    studio, tmp_path, model, resolution, seconds, rate, factor, conditional,
):
    client, provider = studio
    ref = client.get(PRESETS, params={"seconds": seconds}).json()["9:16"]
    batch = _plan(client, tmp_path, model_id=model, resolution=resolution)
    assert batch[SLOT] == ref
    _check_gray_intro(batch["jobs"][0]["video_prompt"])
    assert provider.upload_calls == provider.video_calls == 0
    result = _produce(client, batch)
    assert result[SLOT] == ref
    assert provider.upload_calls == provider.video_calls == 1
    [video] = provider.video_refs
    assert video["slot"] == SLOT and video["sha256"] == ref["sha256"]
    [nodes] = provider.recorded_ref_node_keys
    assert nodes[-2] == f"node_{SLOT}" and nodes[-1] == "node_reference_audio"
    assert nodes.count(f"node_{SLOT}") == 1
    video_index = len(nodes) - 1
    assert f"参考视频 @{video_index} 的" in provider.recorded_prompts[0]
    assert f"参考视频 @{video_index} 的" in batch["jobs"][0]["video_prompt"]
    assert "node_reference_audio" in nodes and "node_protagonist" in nodes
    _check_gray_intro(provider.recorded_prompts[0])
    [job] = result["jobs"]
    assert provider.recorded_durations == [25] and job["duration"] == 25
    actual = FOUR_SECOND_DURATION if seconds == 4 else 2
    assert job["credits_source"] == "estimated" and job["credits_reference_seconds"] == pytest.approx(actual, abs=1e-6)
    assert job["credits_discount"] == 1 and job["credits_used"] == round((25 + actual) * rate, 1)
    assert job["credits_conditional_discount"] == factor and job["credits_conditional"] == conditional


def test_explicit_discounted_per_second_rate_is_not_discounted_twice(studio, pricing, tmp_path):
    client, provider = studio
    pricing["reference_offers"]["magi_2"]["1080p"]["discounted_credits_per_sec"] = 7.25
    batch = _plan(client, tmp_path)
    [job] = _produce(client, batch)["jobs"]
    assert provider.video_calls == 1
    assert job["credits_used"] == 326  # Same offer at full price, 27 × 7.25 / 0.6.
    assert job["credits_conditional_discount"] == 0.6
    assert job["credits_conditional"] == 196  # 27 billable seconds × 7.25, rounded once.


def _assert_no_reference(result, provider, *, credits, discount=1):
    assert not result.get(SLOT) and not provider.video_refs
    [nodes] = provider.recorded_ref_node_keys
    assert f"node_{SLOT}" not in nodes
    [job] = result["jobs"]
    for prompt in [provider.recorded_prompts[0], job["video_prompt"]]:
        assert GRAY_INTRO not in prompt and "占位触发" not in prompt
        assert prompt.count(DURATION_HEADER) == 1 and "@视频1" not in prompt
    assert job["credits_used"] == credits and job["credits_discount"] == discount
    assert job["credits_reference_seconds"] == 0
    assert not job.get("credits_conditional") and not job.get("credits_conditional_discount")


@pytest.mark.parametrize("model", ["wan_3_0", "happywan", "happywan_prime", "seedance_2_5_draft", "flova_seedance_2_5"])
def test_unrelated_models_ignore_old_attachment_even_with_ordinary_promo(studio, tmp_path, model):
    client, provider = studio
    ref = client.get(PRESETS).json()["9:16"]
    batch = _plan(client, tmp_path, model_id=model, resolution="480p", **{SLOT: ref})
    assert not batch.get(SLOT) and GRAY_INTRO not in batch["jobs"][0]["video_prompt"]
    assert provider.upload_calls == provider.video_calls == 0
    if model == "happywan":
        _assert_no_reference(_produce(client, batch, **{SLOT: ref}), provider, credits=200, discount=0.8)


@pytest.mark.parametrize(("resolution", "state", "rate", "discount"), [
    ("720p", "no_matching_resolution", 24, 1),
    ("480p", "no_offer", 12, 0.6),
    ("480p", "offline", 12, 1),
    ("720p", "offline", 24, 1),
    ("480p", "stale_reference_offer", 12, 0.6),
])
def test_flash_prices_only_output_duration(studio, pricing, tmp_path, resolution, state, rate, discount):
    client, provider = studio
    if state == "no_offer":
        pricing["reference_offers"].pop("seedance_2_5_flash")
    elif state == "offline":
        pricing.update(status="unavailable", reference_offers={}, discounts={})
    ref = client.get(PRESETS).json()["9:16"]
    batch = _plan(client, tmp_path, model_id="seedance_2_5_flash", resolution=resolution, duration=30, **{SLOT: ref})
    assert not batch.get(SLOT) and GRAY_INTRO not in batch["jobs"][0]["video_prompt"]
    result = _produce(client, batch, **{SLOT: ref})
    assert provider.upload_calls == provider.video_calls == 1
    assert provider.recorded_durations == [30]
    assert provider.video_spec == ("seedance_2_5_flash", resolution)
    [keys] = provider.recorded_ref_node_keys
    assert "node_protagonist" in keys and keys[-1] == "node_reference_audio"
    _assert_no_reference(result, provider, credits=30 * rate * discount, discount=discount)


def test_flash_retired_reference_offer_never_overrides_ordinary_quote(studio, pricing, tmp_path):
    client, provider = studio
    pricing["reference_offers"]["seedance_2_5_flash"]["480p"]["base_credits_per_sec"] = 13
    batch = _plan(client, tmp_path, model_id="seedance_2_5_flash", resolution="480p", duration=30)
    assert not batch.get(SLOT)
    _assert_no_reference(_produce(client, batch), provider, credits=216, discount=0.6)


def test_manual_flash25_at_480p_with_no_extra_clip(studio, pricing, tmp_path):
    client, provider = studio
    pricing["discounts"]["seedance_2_5_flash"]["480p"]["base_credits_per_sec"] = 13
    batch = _plan(client, tmp_path, model_id="seedance_2_5_flash", resolution="480p", duration=26)
    assert (batch["model_id"], batch["resolution"]) == ("seedance_2_5_flash", "480p")
    result = _produce(client, batch)
    assert provider.video_spec == ("seedance_2_5_flash", "480p")
    assert provider.recorded_durations == [26]
    _assert_no_reference(result, provider, credits=203, discount=0.6)


def test_default_26_seconds_uses_flash26_at_480p_with_no_extra_clip(studio, pricing, tmp_path):
    client, provider = studio
    rates = pricing["discounts"]["seedance_2_6_flash"]
    rates["480p"] = dict(rates["720p"])
    batch = _plan(client, tmp_path, model_id=None, resolution=None, duration=26)
    assert (batch["model_id"], batch["resolution"]) == ("seedance_2_6_flash", "480p")
    result = _produce(client, batch)
    assert provider.video_spec == ("seedance_2_6_flash", "480p")
    assert provider.recorded_durations == [26]
    _assert_no_reference(result, provider, credits=187, discount=0.8)


def test_flash_26_cli_uses_ordinary_offer_not_canvas_only_price(studio, tmp_path):
    client, provider = studio
    ref = client.get(PRESETS).json()["9:16"]
    batch = _plan(client, tmp_path, model_id="seedance_2_6_flash", resolution="720p", **{SLOT: ref})
    assert not batch.get(SLOT) and GRAY_INTRO not in batch["jobs"][0]["video_prompt"]
    result = _produce(client, batch, **{SLOT: ref})
    assert provider.video_spec == ("seedance_2_6_flash", "720p")
    assert provider.recorded_durations == [25]
    [keys] = provider.recorded_ref_node_keys
    assert "node_protagonist" in keys and keys[-1] == "node_reference_audio"
    _assert_no_reference(result, provider, credits=360, discount=0.8)


def test_flash_26_refreshes_ordinary_discount_between_preview_and_submit(studio, pricing, tmp_path):
    client, provider = studio
    pricing["reference_offers"] = {}
    batch = _plan(client, tmp_path, model_id="seedance_2_6_flash", resolution="720p", expected_pricing=pricing)
    assert not batch.get(SLOT) and provider.video_calls == 0
    # A future ordinary offer can be applied by the CLI without an extra video.
    pricing["discounts"]["seedance_2_6_flash"]["720p"]["discount"] = 0.4
    _assert_no_reference(_produce(client, batch), provider, credits=180, discount=0.4)


@pytest.mark.parametrize("state", [
    "no_offer", "offer_ended", "old_account", "offline", "full_price", "missing_seconds", "invalid_seconds",
])
def test_magi_missing_or_invalid_offer_ignores_attachment_and_old_manual_discount(studio, pricing, tmp_path, state):
    client, provider = studio
    settings = tmp_path / "settings" / "app_settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"model_discounts": {"magi_2": 0.15}}))
    rule = pricing["reference_offers"]["magi_2"]["1080p"]
    if state == "no_offer":
        pricing["reference_offers"].pop("magi_2")
    elif state == "offer_ended":
        rule["ends_at"] = int(time.time()) - 1
    elif state == "old_account":
        pricing["expires_at"] = int(time.time()) - 1
    elif state == "offline":
        pricing["status"] = "unavailable"
    elif state == "missing_seconds":
        rule.pop("reference_seconds")
    elif state == "invalid_seconds":
        rule["reference_seconds"] = 3
    else:
        rule["discount"] = 1
    ref = client.get(PRESETS).json()["9:16"]
    batch = _plan(client, tmp_path, **{SLOT: ref})
    assert not batch.get(SLOT) and GRAY_INTRO not in batch["jobs"][0]["video_prompt"]
    _assert_no_reference(_produce(client, batch, **{SLOT: ref}), provider, credits=25 * 35)


@pytest.mark.parametrize("resend", [False, True])
def test_reference_offer_ends_between_planning_and_submission(studio, pricing, tmp_path, resend):
    client, provider = studio
    ref = client.get(PRESETS, params={"seconds": 4}).json()["9:16"]
    batch = _plan(client, tmp_path, model_id="seedance_2_5", resolution="720p")
    assert batch[SLOT] == ref
    [before] = batch["jobs"]
    _check_gray_intro(before["video_prompt"])
    pricing["reference_offers"]["seedance_2_5"]["720p"]["ends_at"] = int(time.time()) - 1
    edits = {before["id"]: {"video_prompt": before["video_prompt"], "copywriting": before["copywriting"]}}
    result = _produce(client, batch, edits=edits, **({SLOT: ref} if resend else {}))
    _assert_no_reference(result, provider, credits=25 * 40)


def test_reference_offer_becomes_available_after_planning(studio, tmp_path, pricing):
    client, provider = studio
    offer = pricing["reference_offers"].pop("magi_2")
    batch = _plan(client, tmp_path)
    assert not batch.get(SLOT)
    pricing["reference_offers"]["magi_2"] = offer
    result = _produce(client, batch, **{SLOT: None})
    assert result[SLOT] == client.get(PRESETS).json()["9:16"]
    assert result["jobs"][0]["credits_conditional"] == 567
    _check_gray_intro(provider.recorded_prompts[0])


def test_flash_rejects_stale_instruction_and_client_clip(studio, pricing, tmp_path, monkeypatch):
    client, provider = studio
    # The project itself was saved under the old policy. The client also resends the old prompt.
    old_ref = client.get(PRESETS).json()["16:9"]
    with monkeypatch.context() as legacy:
        legacy.setattr(libtv_reference, "select_video", lambda *args, **kwargs: old_ref)
        batch = _plan(client, tmp_path, model_id="seedance_2_5_flash", resolution="480p", ratio="3:4")
    [before] = batch["jobs"]
    stale = libtv_reference.bind_reference(before["video_prompt"], selected=True)
    pricing["reference_offers"]["seedance_2_5_flash"]["480p"]["reference_seconds"] = 4
    longer = client.get(PRESETS, params={"seconds": 4}).json()["16:9"]
    result = _produce(client, batch, edits={before["id"]: {"video_prompt": stale}}, **{SLOT: longer})
    _assert_no_reference(result, provider, credits=25 * 12 * 0.6, discount=0.6)


def test_flash_ordinary_offer_expires_during_upload(studio, tmp_path, monkeypatch, pricing):
    client, provider = studio
    invoke = provider.invoke
    monkeypatch.setattr("workflows.shihuaji_graph.get_libtv_pricing", AsyncMock(return_value=pricing))

    async def expire_after_upload(req):
        result = await invoke(req)
        if req.payload.get("action") == "upload_refs":
            pricing["discounts"]["seedance_2_5_flash"]["480p"]["ends_at"] = 1
        return result

    monkeypatch.setattr(provider, "invoke", expire_after_upload)
    batch = _plan(client, tmp_path, model_id="seedance_2_5_flash", resolution="480p")
    _assert_no_reference(_produce(client, batch), provider, credits=25 * 12)


@pytest.mark.parametrize(("target", "resolution", "credits", "discount"), [
    ("wan_3_0", "480p", 125, 1),
    ("seedance_2_5_flash", "480p", 180, 0.6),
    ("seedance_2_6_flash", "720p", 360, 0.8),
])
def test_model_switch_rechecks_offer_and_removes_stale_instruction(
    studio, tmp_path, target, resolution, credits, discount,
):
    client, provider = studio
    batch = _plan(client, tmp_path, independent=False)
    [before] = batch["jobs"]
    _check_gray_intro(before["video_prompt"])
    result = _produce(
        client, batch, model_id=target, resolution=resolution,
        edits={before["id"]: {"video_prompt": before["video_prompt"]}},
    )
    assert result["model_id"] == target
    _assert_no_reference(result, provider, credits=credits, discount=discount)


@pytest.mark.parametrize("change", ["missing", "replaced"])
def test_changed_after_planning_is_rejected_before_submit(studio, tmp_path, local_presets, change):
    client, provider = studio
    ref = local_presets["9:16"]
    path = Path(ref["path"])
    batch = _plan(client, tmp_path)
    if change == "missing":
        path.unlink()
    else:
        _clip(path, color="navy")
    resp = client.post(f"{STUDIO}/batches/{batch['id']}/produce", json={})
    assert resp.status_code == 422 and resp.json()["detail"], resp.text
    assert _wait_batch(client, batch["id"])["status"] == "planned"
    assert provider.upload_calls == provider.video_calls == 0


def test_offer_expires_during_upload_before_generation(studio, tmp_path, monkeypatch, pricing):
    client, provider = studio
    invoke = provider.invoke
    cached = deepcopy(pricing)
    monkeypatch.setattr("workflows.shihuaji_graph.get_libtv_pricing", AsyncMock(return_value=cached))

    async def expire_after_upload(req):
        result = await invoke(req)
        if req.payload.get("action") == "upload_refs":
            cached["reference_offers"]["magi_2"]["1080p"]["ends_at"] = 1
        return result

    monkeypatch.setattr(provider, "invoke", expire_after_upload)
    batch = _plan(client, tmp_path)
    result = _produce(client, batch)
    assert not result.get(SLOT) and provider.video_refs
    [job] = result["jobs"]
    assert not job.get("credits_conditional") and job["credits_reference_seconds"] == 0
    assert f"node_{SLOT}" not in provider.recorded_ref_node_keys[0]
    assert GRAY_INTRO not in provider.recorded_prompts[0] and GRAY_INTRO not in job["video_prompt"]


def test_missing_video_node_stops_before_any_billable_call(studio, tmp_path, monkeypatch):
    client, provider = studio
    invoke = provider.invoke

    async def incomplete_upload(req):
        result = await invoke(req)
        if req.payload.get("action") == "upload_refs":
            result.data["uploaded_refs"].pop(SLOT)
        return result

    monkeypatch.setattr(provider, "invoke", incomplete_upload)
    batch = _plan(client, tmp_path)
    response = client.post(f"{STUDIO}/batches/{batch['id']}/produce", json={})
    assert response.status_code == 200, response.text
    [job] = _wait_batch(client, batch["id"])["jobs"]
    assert job["status"] == "failed" and "参考视频" in job["error"]
    assert provider.upload_calls == 1 and provider.video_calls == 0


def _interrupt_generation(client, provider, tmp_path, monkeypatch, model="magi_2", resolution="1080p"):
    batch = _plan(client, tmp_path, model_id=model, resolution=resolution)
    [job] = batch["jobs"]
    url = f"{STUDIO}/batches/{batch['id']}/produce"
    invoke = provider.invoke
    checkpoints = []

    async def interrupt_after_submit(req):
        data = req.payload
        if data.get("action") == "upload_refs":
            return await invoke(req)
        work = Path(data["work_dir"])
        assert work.is_relative_to(tmp_path) and work.name == "libtv_work"
        assert data["job_id"] == job["id"] and data["model_id"] == model
        ckpt = work / f"ckpt_{data['checkpoint_key']}_c1.json"
        marker = {key: data[key] for key in ("project_id", "model_id", "job_id")}
        ckpt.write_text(json.dumps({**marker, "node_id": "already_submitted", "submitted": True}))
        checkpoints.append(ckpt)
        raise NonRetryableTransportError("Simulated interruption after cloud submission")

    monkeypatch.setattr(provider, "invoke", interrupt_after_submit)
    assert client.post(url, json={"only_job_id": job["id"]}).status_code == 200
    assert _wait_batch(client, batch["id"])["jobs"][0]["status"] == "failed"
    [ckpt] = checkpoints
    monkeypatch.setattr(provider, "invoke", invoke)
    return batch, ckpt


def test_pending_cloud_generation_keeps_its_bound_video_and_does_not_block_other_tasks(
    studio, tmp_path, monkeypatch, local_presets,
):
    client, provider = studio
    ref, new = local_presets["9:16"], local_presets["16:9"]
    batch, ckpt = _interrupt_generation(client, provider, tmp_path, monkeypatch)
    [job] = batch["jobs"]
    url = f"{STUDIO}/batches/{batch['id']}/produce"
    for edit in ({"ratio": "16:9"}, {"model_id": "wan_3_0"}):
        rejected = client.post(url, json={"only_job_id": job["id"], **edit})
        assert rejected.status_code == 409 and "云端" in rejected.json()["detail"], rejected.text
    assert ckpt.is_file() and _wait_batch(client, batch["id"])[SLOT] == ref
    assert provider.upload_calls == 1 and provider.video_calls == 0
    other = _plan(client, tmp_path)
    assert _produce(client, other, ratio="16:9")[SLOT] == new
    assert provider.video_calls == 1


@pytest.mark.parametrize(("model", "resolution", "had_reference"), [
    ("magi_2", "1080p", True),
    ("magi_2", "1080p", False),
    ("seedance_2_5_flash", "480p", True),
])
def test_recovery_uses_original_node_and_quote_even_if_source_or_offer_changed(
    studio, tmp_path, monkeypatch, local_presets, pricing, model, resolution, had_reference,
):
    client, provider = studio
    ref = local_presets["9:16"]
    source = Path(ref["path"])
    if not had_reference:
        offer = pricing["reference_offers"].pop(model)
    with monkeypatch.context() as legacy:
        if model == "seedance_2_5_flash":
            # Simulate the old account entitlement only while submitting the first node.
            # Restart under the real, current policy. Never re-bind or re-price the existing node.
            def legacy_offer(snapshot, mid, size, *, with_video=False):
                return snapshot["reference_offers" if with_video else "discounts"][mid][size.lower()]

            for module in ("workflows.libtv_reference", "workflows.shihuaji_graph", "server.libtv_pricing"):
                legacy.setattr(f"{module}.effective_offer", legacy_offer)
        batch, ckpt = _interrupt_generation(client, provider, tmp_path, monkeypatch, model, resolution)
    assert bool(batch.get(SLOT)) == had_reference
    if had_reference:
        source.unlink()
        pricing.update(status="unavailable", discounts={}, reference_offers={})
    else:
        pricing["reference_offers"][model] = offer
    url = f"{STUDIO}/batches/{batch['id']}/produce"
    for edit in ({"model_id": "seedance_2_6_flash"}, {"ratio": "16:9"}):
        response = client.post(url, json=edit)
        assert response.status_code == 409 and "云端" in response.json()["detail"], response.text
    assert ckpt.is_file() and provider.upload_calls == 1 and provider.video_calls == 0

    # Exercise the provider's actual checkpoint selection, with all CLI I/O simulated.
    calls = []
    invoke = provider.invoke

    async def fake_cli(args, **kwargs):
        calls.append(args)
        if args[:2] == ["node", "already_submitted"] and "--run" not in args:
            return {"data": {"url": ["https://example.invalid/ready.mp4"],
                             "taskInfo": {"taskId": "old-task", "status": 2}}}
        if args[:3] == ["download", "-n", "already_submitted"]:
            output = Path(args[args.index("-o") + 1])
            assert output.is_relative_to(tmp_path)
            _make_mp4(output / "recovered.mp4")
            return "downloaded"
        raise AssertionError(f"Unexpected submission during recovery: {args}")

    async def recover(req):
        if req.payload.get("action") == "upload_refs":
            for item in req.payload["refs"]:
                if item["slot"] == SLOT:
                    assert had_reference
                    assert hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest() == ref["sha256"]
            return await invoke(req)
        return await libtv_cli.LibTvCliProvider().invoke(req)

    monkeypatch.setattr(libtv_cli, "run_libtv_cli", fake_cli)
    monkeypatch.setattr(provider, "invoke", recover)
    done = _produce(client, batch)
    [job] = done["jobs"]
    assert job["node_id"] == "already_submitted" and job["task_id"] == "old-task"
    assert bool(done.get(SLOT)) == had_reference
    assert (GRAY_INTRO in job["video_prompt"]) == had_reference
    if model == "seedance_2_5_flash":
        assert job["credits_reference_seconds"] == 2 and job["credits_used"] == 27 * 12
        assert job["credits_conditional"] == 84 and job["credits_conditional_discount"] == 0.26
    elif had_reference:
        assert job["credits_reference_seconds"] == 2 and job["credits_used"] == 27 * 35
        assert job["credits_conditional"] == 567 and job["credits_conditional_discount"] == 0.6
    else:
        assert job["credits_reference_seconds"] == 0 and job["credits_used"] == 25 * 35
        assert not job.get("credits_conditional")
    assert [cmd[0] for cmd in calls] == ["node", "download"]
    assert not ckpt.exists()


def test_stale_client_cannot_select_external_media_or_disable_eligible_preset(
    studio, tmp_path, monkeypatch, local_presets,
):
    client, provider = studio
    ref = local_presets["9:16"]
    # Even a matching basename and hash must not cause the server to read the supplied path.
    spoof = tmp_path / Path(ref["path"]).name
    spoof.write_bytes(Path(ref["path"]).read_bytes())
    forged = {**ref, "path": str(spoof)}
    probe = libtv_reference.probe_video
    read_paths = []

    def observe(path, *args, **kwargs):
        read_paths.append(Path(path))
        return probe(path, *args, **kwargs)

    monkeypatch.setattr(libtv_reference, "probe_video", observe)
    batch = _plan(client, tmp_path, **{SLOT: forged})
    assert batch[SLOT] == ref
    result = _produce(client, batch, **{SLOT: forged})
    assert result[SLOT] == ref and spoof not in read_paths
    assert provider.video_refs[0]["sha256"] == ref["sha256"]


def test_unsubmitted_checkpoint_is_not_reused_by_fallback(tmp_path):
    stale = tmp_path / "ckpt_oldhash_c1.json"
    stale.write_text(json.dumps({
        "project_id": "proj",
        "node_id": "stale_unsubmitted_node",
        "model_id": "seedance_2_5_flash",
        "job_id": "job_1",
        "submitted": False,
        "updated_at": time.time(),
    }))
    matched, saved = libtv_cli._resolve_chunk_checkpoint(
        tmp_path,
        ckpt_key="newhash",
        chunk_idx=1,
        project_id="proj",
        model_id="seedance_2_5_flash",
        job_id="job_1",
        allow_single_job_fallback=True,
    )
    assert matched is None and saved is None
