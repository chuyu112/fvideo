from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from kernel.context import ContextCompiler
from kernel.graph import ExecutionContext, GraphScheduler, WorkflowGraph
from kernel.guard import GuardedExecutor, QuotaExceededError
from kernel.heartbeat import DualHeartbeatService
from kernel.memory import CuratedMemoryManager, MemoryLimitError
from kernel.models import (
    CanonicalMessage,
    CapabilityRequest,
    CapabilityResult,
    CapabilityType,
    NodeOutcome,
    RunStatus,
)
from kernel.reviewer import IndependentReviewer
from kernel.router import CapabilityRouter
from kernel.skills import SkillLoader, SkillSecurityError
from kernel.store import StateStore
from tests.mock_providers import (
    MockAsyncPollingProvider,
    MockFailingProvider,
    MockSuccessProvider,
)


# =============================================================================
# 验收项 1：100 并发压测（含 POLLING 挂起与唤醒、零数据库锁死、零上下文污染）
# =============================================================================
async def test_100_concurrent_runs_with_polling_and_zero_contamination(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "stress100.db")
    await store.init()

    router = CapabilityRouter(tmp_path / "registry.yaml")
    script_provider = MockSuccessProvider("mock.script", delay_sec=0.002)
    video_provider = MockAsyncPollingProvider("mock.video", polls_until_done=2, submit_delay_sec=0.002)
    router.register_provider("mock.script", script_provider, max_concurrency=25)
    router.register_provider("mock.video", video_provider, max_concurrency=20)
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.script"])
    router.update_route_hot(CapabilityType.VIDEO_GENERATE.value, ["mock.video"])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=100)

    graph = WorkflowGraph("stress_video_pipeline", entry_node="draft_script", max_retries=2)

    @graph.node("draft_script")
    async def draft_script(ctx: ExecutionContext) -> NodeOutcome:
        item_id = ctx.state["item_id"]
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=ctx.run_id,
                node_name="draft_script",
                payload={"item_id": item_id, "region": ctx.state["region"]},
                idempotent=True,
            ),
            ctx.budget,
        )
        ctx.state["script_echo_item"] = res.data["echo"]["item_id"]
        return NodeOutcome(next_node="render_video")

    @graph.node("render_video")
    async def render_video(ctx: ExecutionContext) -> NodeOutcome:
        # 唤醒后继续：已由 poll_checker 写回结果则直接进入下一步
        if ctx.state.get("video_uri"):
            return NodeOutcome(next_node="finalize")
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="render_video",
                payload={"item_id": ctx.state["item_id"]},
                idempotent=False,
            ),
            ctx.budget,
        )
        assert res.status == "pending_poll"
        assert res.external_task_id is not None
        return NodeOutcome(
            pending_poll=True,
            poll_meta={"external_task_id": res.external_task_id, "provider": res.provider},
        )

    @graph.node("finalize")
    async def finalize(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["final_artifact"] = f"done::{ctx.state['item_id']}::{ctx.state['video_uri']}"
        return NodeOutcome(next_node=None)

    scheduler.register_graph(graph)

    async def poll_checker(run_record: dict[str, Any]) -> bool:
        task_id = run_record["poll_meta"]["external_task_id"]
        polled = await video_provider.poll_status(task_id)
        if polled and polled.status == "completed":
            state = dict(run_record["state"])
            state["video_uri"] = polled.artifact_uri
            state["polled_item_id"] = polled.data["item_id"]
            await store.update_run(
                run_record["run_id"],
                status=RunStatus.POLLING,
                current_node=run_record["current_node"],
                state=state,
                budget=run_record["budget"],
                poll_meta=run_record["poll_meta"],
            )
            return True
        return False

    alerts: list[tuple[str, dict[str, Any]]] = []

    async def alert_hook(kind: str, payload: dict[str, Any]) -> None:
        alerts.append((kind, payload))

    heartbeat = DualHeartbeatService(store, scheduler, poll_checker=poll_checker, alert_hook=alert_hook)

    # 并发创建并提交 100 条独立视频任务
    run_ids = await asyncio.gather(
        *[
            store.create_run(
                workflow="stress_video_pipeline",
                entry_node="draft_script",
                initial_state={"item_id": f"video_{i:03d}", "region": f"region_{i % 6}"},
                priority=50 + (i % 10),
            )
            for i in range(100)
        ]
    )
    assert len(run_ids) == 100

    # 通过 Watchdog 首轮派发全部 100 条 QUEUED 任务 -> 进入 POLLING
    await heartbeat._watchdog_tick()
    await scheduler.wait_all()

    polling_runs = await store.list_runs(status=RunStatus.POLLING.value, limit=200)
    assert len(polling_runs) == 100

    # 第 1 次 POLLING 巡检（polls=1 < 2，全部仍保持挂起）
    await heartbeat._watchdog_tick()
    await scheduler.wait_all()
    assert len(await store.list_runs(status=RunStatus.POLLING.value, limit=200)) == 100

    # 第 2 次 POLLING 巡检（polls=2 -> 全部唤醒并完成）
    await heartbeat._watchdog_tick()
    await scheduler.wait_all()

    done_runs = await store.list_runs(status=RunStatus.DONE.value, limit=200)
    assert len(done_runs) == 100
    assert alerts == []
    assert script_provider.max_in_flight <= 25

    # 严格核对每条任务的上下文零交叉污染
    for idx, rid in enumerate(run_ids):
        rec = await store.get_run(rid)
        assert rec is not None
        expected_item = f"video_{idx:03d}"
        assert rec["status"] == RunStatus.DONE.value
        assert rec["state"]["item_id"] == expected_item
        assert rec["state"]["script_echo_item"] == expected_item
        assert rec["state"]["polled_item_id"] == expected_item
        assert rec["state"]["final_artifact"] == f"done::{expected_item}::mock://videos/{expected_item}.mp4"


# =============================================================================
# 验收项 2：幂等缓存（SHA-256 + 文件完整性校验）与配额硬门控
# =============================================================================
async def test_idempotent_cache_and_quota_gate(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "cache_quota.db")
    await store.init()

    router = CapabilityRouter(tmp_path / "registry.yaml")
    artifact_dir = tmp_path / "artifacts"
    provider = MockSuccessProvider("mock.gen", cost_usd=1.25, artifact_dir=artifact_dir)
    router.register_provider("mock.gen", provider, max_concurrency=5)
    router.update_route_hot(CapabilityType.VIDEO_GENERATE.value, ["mock.gen"])

    executor = GuardedExecutor(store, router)
    ref_file = tmp_path / "ref_img.png"
    ref_file.write_bytes(b"fake-png-content-v1")

    budget: dict[str, Any] = {"limits": {"hero_video_shots": 1}, "used": {}}
    req = CapabilityRequest(
        capability=CapabilityType.VIDEO_GENERATE,
        run_id="run_cache_01",
        node_name="hero_shot",
        payload={"prompt": "cinematic opener"},
        input_files=[str(ref_file)],
        idempotent=True,
        artifact_path_field="video_path",
        quota_bucket="hero_video_shots",
        quota_cost=1,
    )

    # 第 1 次执行：真正调用 provider 并扣减 1 配额
    res1 = await executor.execute(req, budget)
    assert res1.cached is False
    assert res1.cost_usd == 1.25
    assert provider.call_count == 1
    assert budget["used"]["hero_video_shots"] == 1
    assert Path(res1.data["video_path"]).exists()

    # 第 2 次相同参数重跑：100% 命中缓存（Mock 调用次数仍为 1，不额外扣配额）
    res2 = await executor.execute(req, budget)
    assert res2.cached is True
    assert res2.cost_usd == 0.0
    assert provider.call_count == 1
    assert budget["used"]["hero_video_shots"] == 1

    # 新参数请求触发配额超限（已用 1/1）-> 立即抛出 QuotaExceededError
    req_exceed = req.model_copy(update={"payload": {"prompt": "second hero shot"}})
    with pytest.raises(QuotaExceededError):
        await executor.execute(req_exceed, budget)
    assert provider.call_count == 1

    # 在图引擎中验证 QuotaExceededError 绝不重试，直接标为 ESCALATED
    scheduler = GraphScheduler(store, executor)
    g = WorkflowGraph("quota_graph", entry_node="gen", max_retries=2)
    attempts = 0

    @g.node("gen")
    async def gen_node(ctx: ExecutionContext) -> NodeOutcome:
        nonlocal attempts
        attempts += 1
        await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="gen",
                payload={"prompt": "over_budget_shot"},
                idempotent=False,
                quota_bucket="hero_video_shots",
                quota_cost=1,
            ),
            ctx.budget,
        )
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g)
    rid = await store.create_run("quota_graph", "gen", {}, budget={"limits": {"hero_video_shots": 0}, "used": {}})
    scheduler.submit_background(rid)
    await scheduler.wait_all()

    rec = await store.get_run(rid)
    assert rec is not None
    assert rec["status"] == RunStatus.ESCALATED.value
    assert attempts == 1  # 配额超限禁止重试

    # 若磁盘产物被删除，缓存自动失效并重新生成（配合充足预算）
    Path(res1.data["video_path"]).unlink()
    budget["limits"]["hero_video_shots"] = 5
    res3 = await executor.execute(req, budget)
    assert res3.cached is False
    assert provider.call_count == 2


# =============================================================================
# 验收项 3：审批断点挂起恢复 & 有界重试（失败 2 次自动 ESCALATED）
# =============================================================================
async def test_approval_pause_resume_and_bounded_retries(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "approval_retry.db")
    await store.init()

    router = CapabilityRouter(tmp_path / "registry.yaml")
    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor)

    # --- A. 审批挂起与恢复 ---
    approval_graph = WorkflowGraph("approval_flow", entry_node="prepare_shots", max_retries=2)

    @approval_graph.node("prepare_shots")
    async def prepare_shots(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["prepared"] = True
        return NodeOutcome(
            next_node="execute_paid_video",
            pause_for_approval=True,
            approval_reason="确认生成 2 个高成本动态镜头",
            approval_payload={"shots": ["shot_1", "shot_2"]},
        )

    @approval_graph.node("execute_paid_video")
    async def execute_paid_video(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["executed_after_approval"] = True
        return NodeOutcome(next_node=None)

    scheduler.register_graph(approval_graph)
    rid = await store.create_run("approval_flow", "prepare_shots", {})
    scheduler.submit_background(rid)
    await scheduler.wait_all()

    rec = await store.get_run(rid)
    assert rec is not None
    assert rec["status"] == RunStatus.WAITING_APPROVAL.value
    assert rec["current_node"] == "execute_paid_video"
    assert rec["state"]["prepared"] is True

    pending_approvals = await store.list_approvals(status="PENDING")
    assert len(pending_approvals) == 1
    aid = pending_approvals[0]["approval_id"]

    resolved = await store.resolve_approval(aid, approved=True, note="LGTM")
    assert resolved is not None and resolved["status"] == "APPROVED"

    scheduler.submit_background(rid)
    await scheduler.wait_all()

    rec_done = await store.get_run(rid)
    assert rec_done is not None
    assert rec_done["status"] == RunStatus.DONE.value
    assert rec_done["state"]["executed_after_approval"] is True

    # --- B. 有界重试 <= 2 次后自动 ESCALATED ---
    retry_graph = WorkflowGraph("flaky_flow", entry_node="always_fail", max_retries=2)
    fail_attempts = 0

    @retry_graph.node("always_fail")
    async def always_fail(ctx: ExecutionContext) -> NodeOutcome:
        nonlocal fail_attempts
        fail_attempts += 1
        raise ValueError(f"upstream crash #{fail_attempts}")

    scheduler.register_graph(retry_graph)
    rid_fail = await store.create_run("flaky_flow", "always_fail", {})
    scheduler.submit_background(rid_fail)
    await scheduler.wait_all()

    rec_fail = await store.get_run(rid_fail)
    assert rec_fail is not None
    assert rec_fail["status"] == RunStatus.ESCALATED.value
    assert fail_attempts == 2
    assert "upstream crash #2" in rec_fail["state"]["last_error"]["error"]

    traces = await store.get_traces(rid_fail)
    trace_types = [t["event_type"] for t in traces]
    assert trace_types.count("node_error") == 2
    assert "run_escalated" in trace_types


# =============================================================================
# 验收项 4：熔断降级（连错 3 次自动熔断切备用）+ 运行时原子热切换 + Schema 校验
# =============================================================================
async def test_circuit_breaker_failover_and_hot_route_switch(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "router_cb.db")
    await store.init()

    router = CapabilityRouter(tmp_path / "registry.yaml")
    primary_bad = MockFailingProvider("mock.primary", mode="error")
    bad_schema_provider = MockFailingProvider("mock.bad_schema", mode="bad_schema")
    backup_ok = MockSuccessProvider("mock.backup")
    v2_ok = MockSuccessProvider("mock.v2", delay_sec=0.01)

    router.register_provider("mock.primary", primary_bad, max_concurrency=5, failure_threshold=3, cooldown_sec=60.0)
    router.register_provider("mock.bad_schema", bad_schema_provider, max_concurrency=5)
    router.register_provider("mock.backup", backup_ok, max_concurrency=5)
    router.register_provider("mock.v2", v2_ok, max_concurrency=5)

    v1 = router.update_route_hot(CapabilityType.LLM_CHAT.value, ["mock.primary", "mock.backup"])
    assert v1 == 1

    executor = GuardedExecutor(store, router)
    budget: dict[str, Any] = {}

    # 连续 3 次调用：每次 primary 失败并自动降级到 backup 成功；第 3 次后 primary 熔断开启
    for i in range(3):
        res = await executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_CHAT,
                run_id=f"cb_run_{i}",
                node_name="chat",
                payload={"turn": i},
                idempotent=False,
            ),
            budget,
        )
        assert res.provider == "mock.backup"

    assert primary_bad.call_count == 3
    assert router.get_breaker("mock.primary").is_open() is True
    assert router.get_status()["providers"]["mock.primary"]["circuit_open"] is True

    # 第 4 次调用：熔断已开启，直接跳过 primary（call_count 仍为 3）命中 backup
    res4 = await executor.execute(
        CapabilityRequest(
            capability=CapabilityType.LLM_CHAT,
            run_id="cb_run_3",
            node_name="chat",
            payload={"turn": 3},
            idempotent=False,
        ),
        budget,
    )
    assert res4.provider == "mock.backup"
    assert primary_bad.call_count == 3
    assert backup_ok.call_count == 4

    # 验证输出 Schema 强校验：bad_schema 返回非法结构会被 Guard 拒绝并自动降级到 backup
    schema = {"type": "object", "required": ["provider", "echo"], "properties": {"provider": {"type": "string"}}}
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.bad_schema", "mock.backup"])
    res_schema = await executor.execute(
        CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id="schema_run",
            node_name="parse",
            payload={"x": 1},
            output_schema=schema,
            idempotent=False,
        ),
        budget,
    )
    assert res_schema.provider == "mock.backup"
    assert bad_schema_provider.call_count == 1

    # 运行时热切路由：update_route_hot 原子递增版本并立即对下次请求生效
    ver_after_hot = router.update_route_hot(CapabilityType.LLM_CHAT.value, ["mock.v2"])
    assert ver_after_hot > v1
    res_hot = await executor.execute(
        CapabilityRequest(
            capability=CapabilityType.LLM_CHAT,
            run_id="hot_run",
            node_name="chat",
            payload={"hot": True},
            idempotent=False,
        ),
        budget,
    )
    assert res_hot.provider == "mock.v2"
    assert v2_ok.call_count == 1


# =============================================================================
# 验收项 5：跨模型上下文编译、有界记忆（超限拦截 + session_search）、三段 Skill 加载、独立质检与双层心跳
# =============================================================================
async def test_context_compiler_bounded_memory_skills_reviewer_and_heartbeat(tmp_path: Path) -> None:
    db_path = tmp_path / "memory_ctx.db"
    store = StateStore(db_path)
    await store.init()

    # --- A. 有界精选记忆 + 超限拦截 + 跨会话检索 ---
    mem = CuratedMemoryManager(memory_dir=tmp_path / "memory", db_path=db_path)
    r_add = mem.apply_edit("USER.md", "add", "偏好 9:16 竖屏电影感与自然口语")
    assert r_add["chars"] > 0
    mem.apply_edit("MEMORY.md", "add", "视频交付前必须检查响度处于 -16 至 -12 LUFS")
    mem.apply_edit("USER.md", "patch", "偏好 9:16/16:9 双规格电影感", old_substring="偏好 9:16 竖屏电影感与自然口语")
    assert "双规格" in mem.read_file("USER.md")

    frozen_snapshot = mem.build_frozen_snapshot()
    assert "<user_profile>" in frozen_snapshot
    assert "<long_term_memory>" in frozen_snapshot

    # 超限必须抛 MemoryLimitError，且原文件内容不被破坏
    with pytest.raises(MemoryLimitError):
        mem.apply_edit("USER.md", "add", "超长文本" * 600)
    assert "双规格" in mem.read_file("USER.md")

    # 写入跨模型历史消息并测试换模型接续 + session_search 召回
    await store.upsert_session("sess_01", active_model="provider.alpha", frozen_memory=frozen_snapshot)
    await store.append_message(
        "sess_01",
        CanonicalMessage(role="user", content="请为台北门头设计一条 10 秒开场钩子", provider_used=None),
    )
    await store.append_message(
        "sess_01",
        CanonicalMessage(
            role="assistant",
            content="已输出台北门头开场分镜",
            artifacts=["workspace/demo/taipei_hook.mp4"],
            provider_used="provider.alpha",
        ),
    )
    # 热切会话模型至 provider.beta，验证历史完整保留
    await store.upsert_session("sess_01", active_model="provider.beta", frozen_memory=frozen_snapshot)
    sess = await store.get_session("sess_01")
    assert sess is not None and sess["active_model"] == "provider.beta"

    recent = await store.get_recent_messages("sess_01", limit=10)
    hits = await mem.session_search("台北门头")
    assert len(hits) == 2

    # --- B. SKILL.md 渐进式三段加载器（Discovery / Activate / Exec + 路径越权拦截） ---
    skills_root = tmp_path / "skills"
    demo_skill = skills_root / "audio_check"
    (demo_skill / "references").mkdir(parents=True)
    (demo_skill / "scripts").mkdir(parents=True)
    (demo_skill / "SKILL.md").write_text(
        "---\nname: audio_check\ndescription: 校验音频时长与响度规范\ntags: [media, qa]\n---\n"
        "# 音频质检指南\n必须保证响度在 -14 LUFS 左右。\n",
        encoding="utf-8",
    )
    (demo_skill / "references" / "spec.md").write_text("True Peak <= -1.0 dBTP", encoding="utf-8")
    (demo_skill / "scripts" / "echo_ok.py").write_text(
        "import sys; print('OK:' + ':'.join(sys.argv[1:]))\n",
        encoding="utf-8",
    )

    loader = SkillLoader(skills_root)
    discovered = loader.discover()
    assert len(discovered) == 1
    assert discovered[0].name == "audio_check"
    assert "audio_check" in loader.build_discovery_prompt()

    activated = loader.activate("audio_check")
    assert "-14 LUFS" in activated.instructions
    assert "True Peak" in loader.read_reference("audio_check", "spec.md")

    with pytest.raises(SkillSecurityError):
        loader.read_reference("audio_check", "../../etc/passwd")

    exec_res = await loader.execute_script("audio_check", "echo_ok.py", ["arg1", "arg2"], timeout_sec=10)
    assert exec_res.exit_code == 0
    assert exec_res.stdout.strip() == "OK:arg1:arg2"
    assert exec_res.timed_out is False

    with pytest.raises(SkillSecurityError):
        await loader.execute_script("audio_check", "../SKILL.md")

    # --- C. ContextCompiler 编译规范与预算控制 ---
    compiler = ContextCompiler(max_recent_messages=16, max_chars_budget=48_000)
    compiled = compiler.compile(
        base_system_prompt="你是执行导演助手。",
        frozen_memory=sess["frozen_memory"],
        active_skill_docs=[activated.render_for_context()],
        structured_task_state={"stage": "review", "completed_shots": 2},
        rolling_summary="早期已锁定主人公与门头素材。",
        recent_messages=recent,
    )
    assert compiled[0]["role"] == "system"
    assert "<user_profile>" in compiled[0]["content"]
    assert "<loaded_skills>" in compiled[0]["content"]
    assert "<current_task_state>" in compiled[0]["content"]
    assert "<earlier_conversation_summary>" in compiled[0]["content"]
    assert len(compiled) == 3
    assert "[Artifacts: workspace/demo/taipei_hook.mp4]" in compiled[2]["content"]

    # --- D. IndependentReviewer 干净上下文独立质检 ---
    router = CapabilityRouter(tmp_path / "registry.yaml")
    seen_payloads: list[dict[str, Any]] = []

    async def review_factory(req: CapabilityRequest) -> CapabilityResult:
        seen_payloads.append(req.payload)
        return CapabilityResult(
            status="completed",
            provider="mock.reviewer",
            data={
                "verdict": "pass",
                "score": 9.2,
                "blocking_issues": [],
                "non_blocking_issues": ["尾帧可延长 0.2s"],
                "evidence_checked": ["duration", "loudness"],
                "recommended_next_step": "accept",
            },
        )

    reviewer_provider = MockSuccessProvider("mock.reviewer", response_factory=review_factory)
    router.register_provider("mock.reviewer", reviewer_provider)
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.reviewer"])
    executor = GuardedExecutor(store, router)
    reviewer = IndependentReviewer(executor)

    verdict = await reviewer.review(
        run_id="rev_01",
        node_name="final_check",
        task_goal="生成 10 秒探店视频",
        acceptance_criteria=["音画同步", "无异常静音"],
        artifact_files=[],
        evidence_summary={"duration_sec": 10.0},
        budget_state={},
    )
    assert verdict.verdict == "pass"
    assert verdict.score == 9.2
    assert seen_payloads[0]["fresh_context"] is True

    # --- E. 双层心跳：空闲心跳（忙时跳过 + [SILENT] 过滤）与卡死看门狗 ---
    scheduler = GraphScheduler(store, executor)
    alerts: list[tuple[str, dict[str, Any]]] = []

    async def noop_poll(_: dict[str, Any]) -> bool:
        return False

    async def capture_alert(kind: str, payload: dict[str, Any]) -> None:
        alerts.append((kind, payload))

    async def beat_handler(s: dict[str, Any]) -> str:
        return "[SILENT]" if s["session_id"] == "sess_silent" else "有 1 条审批待确认"

    await store.upsert_session("sess_silent", active_model="provider.alpha")
    await store.upsert_session("sess_busy", active_model="provider.alpha")
    await store.set_session_busy("sess_busy", True)

    hb = DualHeartbeatService(
        store,
        scheduler,
        poll_checker=noop_poll,
        alert_hook=capture_alert,
        stale_threshold_sec=60,
        session_beat_handler=beat_handler,
        active_hours=(8, 22),
    )
    # 活跃窗口外不触发
    off_hours = datetime(2026, 12, 2, 3, 0, tzinfo=UTC)
    assert await hb.session_heartbeat_tick(now=off_hours) == []

    # 活跃窗口内：busy 跳过、silent 吞掉、仅 sess_01 产出汇报
    on_hours = datetime(2026, 12, 2, 14, 0, tzinfo=UTC)
    delivered = await hb.session_heartbeat_tick(now=on_hours)
    assert [d["session_id"] for d in delivered] == ["sess_01"]

    # 错拍合并：未满 60 秒不会重复触发
    assert await hb.session_heartbeat_tick(now=on_hours + timedelta(seconds=20)) == []


# =============================================================================
# 铁律核查：微内核冻结原则（kernel/ 严禁硬编码任何厂商或多媒体平台名）
# =============================================================================
def test_kernel_freeze_rule_no_vendor_hardcoding() -> None:
    kernel_dir = Path(__file__).resolve().parent.parent / "kernel"
    forbidden = ("kimi", "glm", "grok", "codex", "neon", "libtv", "jimeng", "flova", "seedance", "seedream")
    for py_file in sorted(kernel_dir.glob("*.py")):
        lowered = py_file.read_text(encoding="utf-8").lower()
        for token in forbidden:
            assert token not in lowered, f"违反微内核冻结铁律：{py_file.name} 包含厂商标识 '{token}'"
