from __future__ import annotations

import asyncio
import math
import shutil
import struct
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest

from kernel.graph import ExecutionContext, GraphScheduler, WorkflowGraph
from kernel.guard import GuardedExecutor, QuotaExceededError
from kernel.heartbeat import DualHeartbeatService
from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType, NodeOutcome, RunStatus
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from plugins.custom import jimeng_audio
from server.app import create_control_plane_app
from transports.base import BaseProvider, RetryableTransportError
from transports.media_pool import MediaPoolProvider, MediaProcessPool, resolve_media_binary
from workflows.audio_pipeline import run_commercial_seed_audio_pipeline
from workflows.dub_graph import build_dub_graph


def _make_dummy_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    return path


def _ffmpeg_run(args: list[str]) -> None:
    ffmpeg = resolve_media_binary("ffmpeg")
    proc = subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args], check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr}")


def _tone_energy_at_freq(pcm_samples: list[float], sample_rate: int, freq_hz: float) -> float:
    """Goertzel / single-bin DFT magnitude normalized by sample count."""
    n = len(pcm_samples)
    if n == 0:
        return 0.0
    w = 2.0 * math.pi * freq_hz / sample_rate
    re_sum = 0.0
    im_sum = 0.0
    for idx, s in enumerate(pcm_samples):
        ang = w * idx
        re_sum += s * math.cos(ang)
        im_sum -= s * math.sin(ang)
    return math.hypot(re_sum, im_sum) / n


def _decode_mono_pcm(media_path: Path, sample_rate: int = 8000) -> list[float]:
    ffmpeg = resolve_media_binary("ffmpeg")
    proc = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(media_path),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "-",
        ],
        check=True,
        capture_output=True,
    )
    raw = proc.stdout
    count = len(raw) // 2
    if count == 0:
        return []
    ints = struct.unpack(f"<{count}h", raw[: count * 2])
    return [x / 32768.0 for x in ints]


# =============================================================================
# 01. 拾花集批量出片逐条候选体检与坏片拦截
# =============================================================================
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cand_flags", "expected_job_status", "expected_batch_status", "expected_deliverable_indices", "expected_failed_indices"),
    [
        ([False, True], "done", "partial", [1], [0]),   # 首条坏、次条好
        ([True, False], "done", "partial", [0], [1]),   # 首条好、次条坏
        ([True, True], "done", "done", [0, 1], []),     # 全部合格
        ([False, False], "failed", "failed", [], [0, 1]),  # 全部不合格
    ],
)
async def test_01_shihuaji_per_candidate_gate_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cand_flags: list[bool],
    expected_job_status: str,
    expected_batch_status: str,
    expected_deliverable_indices: list[int],
    expected_failed_indices: list[int],
) -> None:
    db = tmp_path / "gate_shj.db"
    work_dir = tmp_path / "runs" / "r_gate"
    outputs_dir = tmp_path / "outputs" / "r_gate"
    work_dir.mkdir(parents=True, exist_ok=True)
    outputs_dir.mkdir(parents=True, exist_ok=True)

    protagonist = _make_dummy_png(tmp_path / "huahua.png")
    lobby = _make_dummy_png(tmp_path / "lobby.png")
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"ID3-audio")

    c0 = outputs_dir / "cand_0.mp4"
    c1 = outputs_dir / "cand_1.mp4"
    c0.write_bytes(b"ftypmp42-cand-0")
    c1.write_bytes(b"ftypmp42-cand-1")
    cand_paths = [str(c0), str(c1)]

    class _TwoCandidateVideoProvider(BaseProvider):
        name = "libtv.cli"

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            if req.payload.get("action") == "upload_refs":
                return CapabilityResult(
                    status="completed",
                    provider=self.name,
                    data={"project_id": "proj_gate", "uploaded_refs": {"protagonist": "p1", "lobby": "l1", "reference_audio": "a1"}, "uploaded_ref_hashes": {}},
                )
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"output_path": cand_paths[0], "output_paths": list(cand_paths), "node_id": "n1", "task_id": "t1"},
                artifact_uri=cand_paths[0],
            )

    gate_calls: list[str] = []

    async def fake_media_invoke(self: Any, req: CapabilityRequest) -> CapabilityResult:
        op = str(req.payload.get("operation") or "")
        if op == "prepare_reference_audio":
            return CapabilityResult(status="completed", provider="local.ffmpeg_pool", data={"output_path": str(audio)})
        if op == "gate_check":
            fp = str(req.payload["file_path"])
            gate_calls.append(fp)
            idx = cand_paths.index(fp)
            ok = cand_flags[idx]
            return CapabilityResult(
                status="completed",
                provider="local.ffmpeg_pool",
                data={
                    "passed": ok,
                    "blocking_issues": [] if ok else [f"av_drift_exceeded:bad_cand_{idx}"],
                },
            )
        return CapabilityResult(status="completed", provider="local.ffmpeg_pool", data={})

    monkeypatch.setattr("transports.media_pool.MediaPoolProvider.invoke", fake_media_invoke)
    monkeypatch.setattr("workflows.shihuaji_graph.allowed_protagonist", lambda _p, _r: True)

    reg_copy = tmp_path / "registry.yaml"
    shutil.copy2("plugins/registry.yaml", reg_copy)
    app = create_control_plane_app(
        db_path=db,
        registry_path=reg_copy,
        memory_dir=tmp_path / "mem",
        custom_plugins_dir=None,
        enable_heartbeat=False,
    )
    rt = app.state.runtime
    rt.router.register_provider("libtv.cli", _TwoCandidateVideoProvider())

    async with app.router.lifespan_context(app):
        rid = await rt.store.create_run(
            "shihuaji",
            "produce_videos",
            {
                "task_index": 1,
                "work_dir": str(work_dir),
                "outputs_dir": str(outputs_dir),
                "model_id": "wan_3_0",
                "resolution": "480P",
                "ratio": "9:16",
                "duration": 20,
                "count": 2,
                "enable_sound": True,
                "normalize_loudness": False,
                "video_provider": "libtv.cli",
                "locked_refs": [
                    {"slot": "protagonist", "label": "花花", "kind": "image", "path": str(protagonist), "original_path": str(protagonist)},
                    {"slot": "lobby", "label": "大厅", "kind": "image", "path": str(lobby), "original_path": str(lobby)},
                    {"slot": "reference_audio", "label": "音频", "kind": "audio", "path": str(audio), "original_path": str(audio)},
                ],
                "references": {"protagonist": str(protagonist), "lobby": str(lobby), "reference_audio": str(audio)},
                "jobs": [
                    {
                        "id": "job_gate_1",
                        "region": "新加坡",
                        "title": "体检测试",
                        "copywriting": "",
                        "video_prompt": "9:16 实拍 @图片1 在 @图片2，配 @音频1。",
                        "duration": 20,
                        "status": "pending",
                    }
                ],
            },
            {},
            run_id="run_gate_01",
        )
        rt.scheduler.submit_background(rid)
        await rt.scheduler.wait_all()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://cp.local") as client:
            body = (await client.get(f"/api/v1/studio/batches/{rid}")).json()["batch"]

    assert gate_calls == cand_paths
    job = body["jobs"][0]
    assert job["status"] == expected_job_status
    assert body["status"] == expected_batch_status
    expected_deliverables = [cand_paths[i] for i in expected_deliverable_indices]
    assert job.get("source_video_paths", []) == expected_deliverables
    delivered = [Path(p) for p in job["output_paths"]]
    assert [p.read_bytes() for p in delivered] == [Path(p).read_bytes() for p in expected_deliverables]
    assert len({p.parent for p in delivered}) == len(delivered)
    assert all(p.parent.parent == outputs_dir and p.name == p.parent.name + "_原片_无字幕.mp4" for p in delivered)
    assert not job.get("saved_movie_path")  # This gate fixture has no spoken copy.
    assert job["output_path"] == (str(delivered[0]) if delivered else None)
    failed_files = [item["file_path"] for item in job["failed_outputs"]]
    assert failed_files == [cand_paths[i] for i in expected_failed_indices]
    for item in job["failed_outputs"]:
        assert item["blocking_issues"]
    assert [gf["file_path"] for gf in body["gate_failures"]] == failed_files


# =============================================================================
# 02. 商业配音重跑缓存复用、变更失效、坏缓存自愈、稳定 submit_id
# =============================================================================
@pytest.mark.asyncio
async def test_02_commercial_audio_pipeline_idempotent_cache(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "audio_cache.db")
    await store.init()
    router = CapabilityRouter(tmp_path / "reg.yaml")

    src_video = tmp_path / "src.mp4"
    src_video.write_bytes(b"video-content-v1")
    ref_audio = tmp_path / "ref.wav"
    ref_audio.write_bytes(b"ref-audio-v1")

    gen_calls: list[dict[str, Any]] = []
    mix_fail_once = {"fail": True}

    class _MockAudioGen(BaseProvider):
        name = "jimeng.seed_audio_15"

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            gen_calls.append(dict(req.payload))
            out = Path(str(req.payload["output_path"]))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(f"wav-bytes-{len(gen_calls)}".encode("utf-8"))
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"output_path": str(out), "project_id": "proj_1", "submit_id": req.payload.get("submit_id")},
                artifact_uri=str(out),
            )

    class _MockMedia(BaseProvider):
        name = "local.ffmpeg_pool"

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            op = req.payload["operation"]
            if op == "probe":
                return CapabilityResult(status="completed", provider=self.name, data={"duration_sec": 6.0, "has_audio": False})
            if op == "create_silent_proxy":
                p = Path(str(req.payload["output_path"]))
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"silent-proxy-" + str(p).encode("utf-8"))
                return CapabilityResult(status="completed", provider=self.name, data={"output_path": str(p)})
            if op == "qa_audio_track":
                return CapabilityResult(status="completed", provider=self.name, data={"passed": True, "issues": [], "mean_volume_db": -16.0})
            if op == "mix_commercial_tracks":
                if mix_fail_once["fail"]:
                    mix_fail_once["fail"] = False
                    raise RuntimeError("simulated mix failure")
                out = Path(str(req.payload["output_path"]))
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"mixed-mp4")
                return CapabilityResult(status="completed", provider=self.name, data={"output_path": str(out), "mix_mode": "single_track"})
            return CapabilityResult(status="completed", provider=self.name, data={})

    router.register_provider("jimeng.seed_audio_15", _MockAudioGen())
    router.register_provider("local.ffmpeg_pool", _MockMedia())
    router.update_route_hot(CapabilityType.AUDIO_GENERATE.value, ["jimeng.seed_audio_15"])
    router.update_route_hot(CapabilityType.MEDIA_PROCESS.value, ["local.ffmpeg_pool"])
    executor = GuardedExecutor(store, router)

    # 1) First run: audio generates, mix fails
    with pytest.raises(RuntimeError, match="simulated mix failure"):
        await run_commercial_seed_audio_pipeline(
            executor=executor,
            run_id="r1",
            job_tag="tag_run1",
            video_path=str(src_video),
            work_dir=tmp_path / "work_run1",
            output_mp4=tmp_path / "out_1.mp4",
            routing_mode="full_dub",
            dialogue_script="欢迎光临拾花集",
            ref_audio_path=str(ref_audio),
        )
    assert len(gen_calls) == 1
    first_audio_path = Path(gen_calls[0]["output_path"])
    assert first_audio_path.is_file()

    # 2) Re-run same logical inputs in a DIFFERENT work_dir / job_tag -> cache hit, total gen calls still 1!
    res2 = await run_commercial_seed_audio_pipeline(
        executor=executor,
        run_id="r2",
        job_tag="tag_run2",
        video_path=str(src_video),
        work_dir=tmp_path / "work_run2",
        output_mp4=tmp_path / "out_2.mp4",
        routing_mode="full_dub",
        dialogue_script="欢迎光临拾花集",
        ref_audio_path=str(ref_audio),
    )
    assert len(gen_calls) == 1
    assert res2["audio_path"] == str(first_audio_path)

    # 3) Change prompt -> new generation
    await run_commercial_seed_audio_pipeline(
        executor=executor,
        run_id="r3",
        job_tag="tag_run3",
        video_path=str(src_video),
        work_dir=tmp_path / "work_run3",
        output_mp4=tmp_path / "out_3.mp4",
        routing_mode="full_dub",
        dialogue_script="欢迎光临拾花集，新款到货",
        ref_audio_path=str(ref_audio),
    )
    assert len(gen_calls) == 2

    # 4) Change ref audio content -> new generation
    ref_audio.write_bytes(b"ref-audio-v2-modified")
    res4 = await run_commercial_seed_audio_pipeline(
        executor=executor,
        run_id="r4",
        job_tag="tag_run4",
        video_path=str(src_video),
        work_dir=tmp_path / "work_run4",
        output_mp4=tmp_path / "out_4.mp4",
        routing_mode="full_dub",
        dialogue_script="欢迎光临拾花集，新款到货",
        ref_audio_path=str(ref_audio),
    )
    assert len(gen_calls) == 3

    # 5) Delete / zero-byte cached file -> regenerates valid artifact
    Path(res4["audio_path"]).write_bytes(b"")
    res5 = await run_commercial_seed_audio_pipeline(
        executor=executor,
        run_id="r5",
        job_tag="tag_run5",
        video_path=str(src_video),
        work_dir=tmp_path / "work_run5",
        output_mp4=tmp_path / "out_5.mp4",
        routing_mode="full_dub",
        dialogue_script="欢迎光临拾花集，新款到货",
        ref_audio_path=str(ref_audio),
    )
    assert len(gen_calls) == 4
    assert Path(res5["audio_path"]).stat().st_size > 0

    # 6) Verify JimengAudioProvider derives deterministic submit_id when caller omits it
    seen_submit_ids: list[str] = []

    async def fake_jm_runner(cmd: list[str], _timeout: float) -> tuple[int, str, str]:
        if "node" in cmd and "create" in cmd:
            sid = cmd[cmd.index("--submit-id") + 1]
            seen_submit_ids.append(sid)
            return 0, '{"ok": true, "data": {"node": {"nodeId": "n_1"}, "submission": {"submitId": "' + sid + '"}}}', ""
        if "operation" in cmd and "wait" in cmd:
            return 0, '{"ok": true, "data": {"status": "succeeded", "resources": [{"resourceId": "r_1"}]}}', ""
        if "resource" in cmd and "download" in cmd:
            out_path = Path(cmd[cmd.index("--output") + 1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"RIFF-audio")
            return 0, '{"ok": true}', ""
        return 0, '{"ok": true}', ""

    jm = jimeng_audio.JimengAudioProvider(retry_backoffs=(0.01,), runner=fake_jm_runner)
    for idx in range(2):
        await jm.invoke(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id=f"jm_{idx}",
                node_name="audio",
                payload={
                    "project_id": "proj_det",
                    "mode": "music",
                    "prompt": "稳定提交ID测试",
                    "duration": 30,
                    "output_path": str(tmp_path / f"jm_{idx}.wav"),
                    "run": True,
                    "wait_and_download": True,
                },
            )
        )
    assert len(seen_submit_ids) == 2 and seen_submit_ids[0] == seen_submit_ids[1]


# =============================================================================
# 03. 并发请求原子预留配额、同键合并、超时保留提交记录
# =============================================================================
@pytest.mark.asyncio
async def test_03_guard_atomic_quota_and_same_key_coalescing(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "guard_quota.db")
    await store.init()
    router = CapabilityRouter(tmp_path / "reg.yaml")

    invocations: list[str] = []
    mode = {"behavior": "ok"}

    class _SlowVideoProvider(BaseProvider):
        name = "mock.video"

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            invocations.append(str(req.payload.get("prompt")))
            await asyncio.sleep(0.05)
            if mode["behavior"] == "timeout":
                raise RetryableTransportError("LibTV CLI 超时（>600s）")
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"video": f"vid_{len(invocations)}"},
                artifact_uri=f"mock://vid_{len(invocations)}.mp4",
            )

    router.register_provider("mock.video", _SlowVideoProvider())
    router.update_route_hot(CapabilityType.VIDEO_GENERATE.value, ["mock.video"])
    executor = GuardedExecutor(store, router)

    # (A) Same cache key + limit=1 -> 1 invocation, both succeed, waiter gets cached=True, used==1
    budget_same: dict[str, Any] = {"limits": {"hero_video_shots": 1}}
    req_same_1 = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="r_same",
        node_name="v1",
        payload={"prompt": "same_key_prompt"},
        quota_bucket="hero_video_shots",
        idempotent=True,
    )
    req_same_2 = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="r_same",
        node_name="v2",
        payload={"prompt": "same_key_prompt"},
        quota_bucket="hero_video_shots",
        idempotent=True,
    )
    r1, r2 = await asyncio.gather(executor.execute(req_same_1, budget_same), executor.execute(req_same_2, budget_same))
    assert len(invocations) == 1
    assert budget_same["used"]["hero_video_shots"] == 1
    assert sorted([r1.cached, r2.cached]) == [False, True]

    # (B) Different cache keys + limit=1 -> 1 invocation, 1 succeeds, 1 raises QuotaExceededError, used==1
    invocations.clear()
    budget_diff: dict[str, Any] = {"limits": {"hero_video_shots": 1}}
    req_diff_1 = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="r_diff",
        node_name="d1",
        payload={"prompt": "diff_prompt_A"},
        quota_bucket="hero_video_shots",
        idempotent=True,
    )
    req_diff_2 = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="r_diff",
        node_name="d2",
        payload={"prompt": "diff_prompt_B"},
        quota_bucket="hero_video_shots",
        idempotent=True,
    )
    outcomes = await asyncio.gather(
        executor.execute(req_diff_1, budget_diff),
        executor.execute(req_diff_2, budget_diff),
        return_exceptions=True,
    )
    assert len(invocations) == 1
    assert budget_diff["used"]["hero_video_shots"] == 1
    assert sum(isinstance(x, CapabilityResult) for x in outcomes) == 1
    assert sum(isinstance(x, QuotaExceededError) for x in outcomes) == 1

    # (C) Timeout retains submission record & quota; different key blocked; retry of same key reuses reservation
    invocations.clear()
    mode["behavior"] = "timeout"
    budget_to: dict[str, Any] = {"limits": {"hero_video_shots": 1}}
    req_to = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="r_to",
        node_name="t1",
        payload={"prompt": "timeout_prompt_X"},
        quota_bucket="hero_video_shots",
        idempotent=True,
    )
    with pytest.raises(RuntimeError):
        await executor.execute(req_to, budget_to)
    assert budget_to["used"]["hero_video_shots"] == 1
    assert any(sub.get("status") == "timed_out" for sub in budget_to["submissions"].values())

    # Different key cannot steal the retained slot
    with pytest.raises(QuotaExceededError):
        await executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id="r_to",
                node_name="t2",
                payload={"prompt": "other_prompt_Y"},
                quota_bucket="hero_video_shots",
                idempotent=True,
            ),
            budget_to,
        )

    # Retry of SAME key reuses its reservation without incrementing used to 2
    mode["behavior"] = "ok"
    res_retry = await executor.execute(req_to, budget_to)
    assert res_retry.status == "completed"
    assert budget_to["used"]["hero_video_shots"] == 1


# =============================================================================
# 04. 后台重启保留 POLLING 远端任务信息并零重复提交续跑
# =============================================================================
@pytest.mark.asyncio
async def test_04_restart_preserves_polling_and_resumes_zero_resubmit(tmp_path: Path) -> None:
    db = tmp_path / "polling_restart.db"
    store = StateStore(db)
    await store.init()

    # 1) Valid POLLING run with external_task_id
    rid_ok = await store.create_run("async_wf", "wait_cloud", {"step": 1}, {}, run_id="run_poll_ok")
    await store.update_run(
        rid_ok,
        status=RunStatus.POLLING,
        current_node="wait_cloud",
        state={"step": 1},
        poll_meta={"provider": "mock.async_cloud", "external_task_id": "cloud_job_42"},
    )
    # 2) Broken POLLING run missing external_task_id
    rid_bad = await store.create_run("async_wf", "wait_cloud", {"step": 1}, {}, run_id="run_poll_missing_id")
    await store.update_run(
        rid_bad,
        status=RunStatus.POLLING,
        current_node="wait_cloud",
        state={"step": 1},
        poll_meta={"provider": "mock.async_cloud"},
    )

    submit_count = 0
    poll_calls = 0

    class _MockAsyncCloud(BaseProvider):
        name = "mock.async_cloud"

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            nonlocal submit_count
            submit_count += 1
            return CapabilityResult(status="pending_poll", provider=self.name, external_task_id="new_id_should_not_happen")

        async def poll_status(self, external_task_id: str) -> CapabilityResult | None:
            nonlocal poll_calls
            poll_calls += 1
            assert external_task_id == "cloud_job_42"
            if poll_calls == 1:
                return CapabilityResult(status="pending_poll", provider=self.name, external_task_id=external_task_id)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                external_task_id=external_task_id,
                data={"video_uri": "cloud://final_42.mp4"},
                artifact_uri="cloud://final_42.mp4",
            )

    def _build_wf() -> WorkflowGraph:
        g = WorkflowGraph("async_wf", entry_node="wait_cloud")

        @g.node("wait_cloud")
        async def wait_cloud(ctx: ExecutionContext) -> NodeOutcome:
            if ctx.poll_meta and ctx.poll_meta.get("external_task_id"):
                prov = ctx.executor.router._snapshot.providers[ctx.poll_meta["provider"]]
                polled = await prov.poll_status(str(ctx.poll_meta["external_task_id"]))
                if polled is None or polled.status != "completed":
                    return NodeOutcome(pending_poll=True, poll_meta=ctx.poll_meta)
                ctx.state["recovered_uri"] = polled.artifact_uri
                return NodeOutcome(next_node=None)
            res = await ctx.executor.execute(
                CapabilityRequest(capability=CapabilityType.VIDEO_GENERATE, run_id=ctx.run_id, node_name="wait_cloud", payload={}),
                ctx.budget,
            )
            return NodeOutcome(pending_poll=True, poll_meta={"provider": res.provider, "external_task_id": res.external_task_id})

        return g

    app = create_control_plane_app(
        db_path=db,
        registry_path=tmp_path / "no_reg.yaml",
        memory_dir=tmp_path / "mem",
        custom_plugins_dir=None,
        register_builtin_workflows=False,
        enable_heartbeat=False,
    )
    rt = app.state.runtime
    rt.router.register_provider("mock.async_cloud", _MockAsyncCloud())
    rt.router.update_route_hot(CapabilityType.VIDEO_GENERATE.value, ["mock.async_cloud"])
    rt.scheduler.register_graph(_build_wf())

    async with app.router.lifespan_context(app):
        rec_ok = await rt.store.get_run(rid_ok)
        assert rec_ok is not None
        assert rec_ok["status"] == RunStatus.POLLING.value
        assert rec_ok["current_node"] == "wait_cloud"
        assert rec_ok["poll_meta"] == {"provider": "mock.async_cloud", "external_task_id": "cloud_job_42"}

        rec_bad = await rt.store.get_run(rid_bad)
        assert rec_bad is not None
        assert rec_bad["status"] == RunStatus.ESCALATED.value
        assert "缺少远端任务标识" in (rec_bad["state"].get("last_error") or {}).get("error", "")

        # Watchdog tick 1 -> remote still pending
        await rt.heartbeat._watchdog_tick()
        assert (await rt.store.get_run(rid_ok))["status"] == RunStatus.POLLING.value

        # Watchdog tick 2 -> remote completed -> resumes and finishes DONE with 0 re-submissions!
        await rt.heartbeat._watchdog_tick()
        await rt.scheduler.wait_all()
        done_rec = await rt.store.get_run(rid_ok)
        assert done_rec is not None
        assert done_rec["status"] == RunStatus.DONE.value
        assert done_rec["state"]["recovered_uri"] == "cloud://final_42.mp4"
        assert submit_count == 0


# =============================================================================
# 05. 默认注册表下韩综/日漫保留分轨失败拦截（防止静默丢弃背景笑声/音效轨）
# =============================================================================
@pytest.mark.asyncio
async def test_05_dub_separate_stems_blocks_without_route(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "dub_sep.db")
    await store.init()
    router = CapabilityRouter(Path("plugins/registry.yaml"))
    from transports.registry_loader import sync_router_from_registry

    sync_router_from_registry(router, custom_dir=None)
    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor)
    scheduler.register_graph(build_dub_graph())

    for genre in ("variety", "anime"):
        rid = await store.create_run(
            "dub",
            "separate_stems",
            {
                "genre": genre,
                "segments": [{"index": 0, "path": str(tmp_path / "seg0.mp4")}],
            },
            {},
        )
        scheduler.submit_background(rid)
        await scheduler.wait_all()
        rec = await store.get_run(rid)
        assert rec is not None
        assert rec["status"] == RunStatus.ESCALATED.value
        err = (rec["state"].get("last_error") or {}).get("error", "")
        assert "audio.separate" in err


# =============================================================================
# 06. 轮询超时后的最终查询与三态收敛（成功续跑 / 失败保留原因 / 处理中转人工不重复告警）
# =============================================================================
@pytest.mark.asyncio
async def test_06_polling_timeout_final_probe_and_bounded_escalation(tmp_path: Path) -> None:
    base_time = datetime(2026, 12, 10, 0, 0, 0, tzinfo=UTC)

    async def _setup_case(name: str, remote_state: str) -> tuple[StateStore, GraphScheduler, DualHeartbeatService, str, list[tuple[str, dict[str, Any]]], list[int]]:
        db_path = tmp_path / f"hb_{name}.db"
        store = StateStore(db_path)
        await store.init()
        router = CapabilityRouter(tmp_path / f"reg_{name}.yaml")
        executor = GuardedExecutor(store, router)
        scheduler = GraphScheduler(store, executor)

        g = WorkflowGraph("poll_wf", entry_node="cloud_step")

        @g.node("cloud_step")
        async def cloud_step(ctx: ExecutionContext) -> NodeOutcome:
            ctx.state["resumed_after_timeout"] = True
            return NodeOutcome(next_node=None)

        scheduler.register_graph(g)

        rid = await store.create_run("poll_wf", "cloud_step", {}, {}, run_id=f"run_{name}")
        await store.update_run(
            rid,
            status=RunStatus.POLLING,
            current_node="cloud_step",
            state={},
            poll_meta={"provider": "mock.cloud", "external_task_id": f"ext_{name}"},
        )
        async with aiosqlite.connect(db_path) as db:
            await db.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (base_time.isoformat(), rid))
            await db.commit()

        alerts: list[tuple[str, dict[str, Any]]] = []
        probe_counter = [0]

        async def alert_hook(kind: str, detail: dict[str, Any]) -> None:
            alerts.append((kind, detail))

        async def poll_checker(_rec: dict[str, Any]) -> dict[str, Any]:
            probe_counter[0] += 1
            if remote_state == "completed":
                return {"status": "completed"}
            if remote_state == "failed":
                return {"status": "failed", "error": "upstream render rejected"}
            return {"status": "pending"}

        hb = DualHeartbeatService(
            store=store,
            scheduler=scheduler,
            poll_checker=poll_checker,
            alert_hook=alert_hook,
            polling_timeout_sec=1800.0,
        )
        return store, scheduler, hb, rid, alerts, probe_counter

    # Case A: Remote completed -> final probe at 1801s recovers & resumes DONE, 0 stale alerts
    store_a, sched_a, hb_a, rid_a, alerts_a, probes_a = await _setup_case("done", "completed")
    await hb_a._watchdog_tick(now=base_time + timedelta(seconds=1801))
    await sched_a.wait_all()
    rec_a = await store_a.get_run(rid_a)
    assert rec_a is not None and rec_a["status"] == RunStatus.DONE.value
    assert rec_a["state"]["resumed_after_timeout"] is True
    assert probes_a[0] == 1
    assert alerts_a == []

    # Case B: Remote failed -> escalates with error preserved; next tick at 1831s does not spam
    store_b, _, hb_b, rid_b, alerts_b, probes_b = await _setup_case("fail", "failed")
    await hb_b._watchdog_tick(now=base_time + timedelta(seconds=1801))
    await hb_b._watchdog_tick(now=base_time + timedelta(seconds=1831))
    rec_b = await store_b.get_run(rid_b)
    assert rec_b is not None and rec_b["status"] == RunStatus.ESCALATED.value
    assert "upstream render rejected" in rec_b["state"]["last_error"]["error"]
    assert rec_b["poll_meta"]["external_task_id"] == "ext_fail"
    assert probes_b[0] == 1
    assert len(alerts_b) == 1 and alerts_b[0][0] == "polling_failed"

    # Case C: Still pending at 1801s -> bounded escalation to human; tick at 1831s does not spam or resubmit
    store_c, _, hb_c, rid_c, alerts_c, probes_c = await _setup_case("pending", "pending")
    await hb_c._watchdog_tick(now=base_time + timedelta(seconds=1801))
    await hb_c._watchdog_tick(now=base_time + timedelta(seconds=1831))
    rec_c = await store_c.get_run(rid_c)
    assert rec_c is not None and rec_c["status"] == RunStatus.ESCALATED.value
    assert rec_c["poll_meta"]["external_task_id"] == "ext_pending"
    assert probes_c[0] == 1
    assert len(alerts_c) == 1 and alerts_c[0][0] == "stale_polling_detected"


# =============================================================================
# 07. 音画时间轴对齐体检（起点偏移 1.976s MP4、缺失流时长 5s/2s MKV、无法判定拦截、对齐样片通过）
# =============================================================================
@pytest.mark.asyncio
async def test_07_gate_check_av_timeline_alignment_and_mkv_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pool = MediaProcessPool()

    # Sample A: MP4 where video starts at 0s (5s) and audio starts at 1.976s (~5s)
    v5 = tmp_path / "v5.mp4"
    a5 = tmp_path / "a5.wav"
    offset_mp4 = tmp_path / "offset_1976ms.mp4"
    _ffmpeg_run(["-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v5)])
    _ffmpeg_run(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", str(a5)])
    _ffmpeg_run(["-i", str(v5), "-itsoffset", "1.976", "-i", str(a5), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", str(offset_mp4)])

    rep_offset = await pool.gate_check(offset_mp4, max_av_drift_sec=0.5, enforce=False)
    assert rep_offset["passed"] is False
    assert any(issue.startswith("av_drift_exceeded:") for issue in rep_offset["blocking_issues"])
    assert (rep_offset["av_start_drift_sec"] or 0.0) > 1.5

    # Sample B: MKV with 5s video and 2s audio (stream duration fields typically missing in Matroska)
    a2 = tmp_path / "a2.wav"
    short_mkv = tmp_path / "v5_a2.mkv"
    _ffmpeg_run(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", str(a2)])
    _ffmpeg_run(["-i", str(v5), "-i", str(a2), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", str(short_mkv)])

    rep_mkv = await pool.gate_check(short_mkv, max_av_drift_sec=0.5, enforce=False)
    assert rep_mkv["passed"] is False
    assert any(issue.startswith("av_drift_exceeded:") for issue in rep_mkv["blocking_issues"])
    assert (rep_mkv["av_drift_sec"] or 0.0) >= 2.5

    # Sample C: Properly aligned 3s MP4 at -14 LUFS -> PASSED
    aligned_mp4 = tmp_path / "aligned_ok.mp4"
    _ffmpeg_run(
        [
            "-f", "lavfi", "-i", "color=c=navy:s=320x240:r=25:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(aligned_mp4),
        ]
    )
    rep_ok = await pool.gate_check(aligned_mp4, max_av_drift_sec=0.5, enforce=False)
    assert rep_ok["passed"] is True, rep_ok
    assert (rep_ok["av_drift_sec"] or 0.0) <= 0.5

    # Sample D: Indeterminate timeline must fail closed (never report drift=0 and pass)
    async def fake_probe_indeterminate(_path: str | Path) -> dict[str, Any]:
        return {
            "path": str(aligned_mp4),
            "size_bytes": 1024,
            "duration_sec": 3.0,
            "duration_ms": 3000,
            "has_video": True,
            "has_audio": True,
            "video_start_sec": None,
            "video_end_sec": None,
            "video_duration_sec": None,
            "audio_start_sec": None,
            "audio_end_sec": None,
            "audio_duration_sec": None,
        }

    monkeypatch.setattr(pool, "probe", fake_probe_indeterminate)
    rep_indet = await pool.gate_check(aligned_mp4, max_av_drift_sec=0.5, enforce=False)
    assert rep_indet["passed"] is False
    assert any("av_timeline_indeterminate" in i for i in rep_indet["blocking_issues"])


# =============================================================================
# 08. 无声原片叠加配乐(440 Hz)与拟音(1000 Hz)保留双轨分量；仅配乐仍正常出片
# =============================================================================
@pytest.mark.asyncio
async def test_08_mix_commercial_tracks_silent_video_bgm_and_sfx_dual_track(tmp_path: Path) -> None:
    pool = MediaProcessPool()
    silent_v = tmp_path / "silent_3s.mp4"
    bgm_440 = tmp_path / "bgm_440hz.wav"
    sfx_1000 = tmp_path / "sfx_1000hz.wav"
    _ffmpeg_run(["-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(silent_v)])
    _ffmpeg_run(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3", str(bgm_440)])
    _ffmpeg_run(["-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=3", str(sfx_1000)])

    out_dual = tmp_path / "mixed_bgm_sfx.mp4"
    res_dual = await pool.mix_commercial_tracks(
        silent_v,
        out_dual,
        vocal_path=None,
        bgm_path=bgm_440,
        sfx_path=sfx_1000,
    )
    assert res_dual["mix_mode"] == "bgm_sfx"
    assert out_dual.is_file() and out_dual.stat().st_size > 0

    pcm_dual = _decode_mono_pcm(out_dual, sample_rate=8000)
    e440_dual = _tone_energy_at_freq(pcm_dual, 8000, 440.0)
    e1000_dual = _tone_energy_at_freq(pcm_dual, 8000, 1000.0)
    e700_noise = _tone_energy_at_freq(pcm_dual, 8000, 700.0)
    assert e440_dual > e700_noise * 10.0 and e440_dual > 0.01
    assert e1000_dual > e700_noise * 10.0 and e1000_dual > 0.01

    # BGM-only still works normally and has no 1000 Hz component
    out_bgm_only = tmp_path / "mixed_bgm_only.mp4"
    res_bgm = await pool.mix_commercial_tracks(
        silent_v,
        out_bgm_only,
        vocal_path=None,
        bgm_path=bgm_440,
        sfx_path=None,
    )
    assert res_bgm["mix_mode"] == "single_track"
    assert out_bgm_only.is_file() and out_bgm_only.stat().st_size > 0
    pcm_bgm = _decode_mono_pcm(out_bgm_only, sample_rate=8000)
    e440_only = _tone_energy_at_freq(pcm_bgm, 8000, 440.0)
    e1000_only = _tone_energy_at_freq(pcm_bgm, 8000, 1000.0)
    assert e440_only > 0.02
    assert e1000_only < e440_only * 0.05
