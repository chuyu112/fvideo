from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import httpx

from evals.evaluators import RecordedInvocation, evaluate_outcome, evaluate_trajectory
from evals.models import (
    EvalCaseSummary,
    EvalTrialResult,
    OutcomeSpec,
    ReleaseGateThresholds,
    TrajectorySpec,
)
from evals.runner import evaluate_release_gate, load_eval_cases, run_eval_suite
from kernel.graph import GraphScheduler
from kernel.guard import GuardedExecutor
from kernel.heartbeat import DualHeartbeatService
from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType, RunStatus
from kernel.reviewer import IndependentReviewer
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from server.app import create_control_plane_app
from tests.mock_providers import MockSuccessProvider


# =============================================================================
# 1. 评测器自测（Test the Evaluator）：验证已知正例放行，已知反例/幻觉/残缺答案绝不放行
# =============================================================================
async def test_meta_evaluator_rejects_known_negatives_and_incomplete_outputs(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "meta_eval.db")
    await store.init()
    router = CapabilityRouter(tmp_path / "reg.yaml")

    async def strict_reviewer_fn(req: CapabilityRequest) -> CapabilityResult:
        prompt_str = str(req.payload.get("prompt") or "")
        bad = "LOW_QUALITY_MARKER" in prompt_str
        return CapabilityResult(
            status="completed",
            provider="mock.meta_rev",
            data={
                "verdict": "fail" if bad else "pass",
                "score": 4.5 if bad else 9.3,
                "blocking_issues": ["质量不达标"] if bad else [],
                "non_blocking_issues": [],
                "evidence_checked": ["summary"],
                "recommended_next_step": "revise" if bad else "accept",
            },
        )

    router.register_provider("mock.meta_rev", MockSuccessProvider("mock.meta_rev", response_factory=strict_reviewer_fn))
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.meta_rev"])
    reviewer = IndependentReviewer(GuardedExecutor(store, router))

    traj_spec = TrajectorySpec(
        expected_capabilities=["llm.structured", "image.generate"],
        forbidden_capabilities=["video.generate"],
        expected_node_order=["plan", "draw"],
        required_trace_events=["tool_completed"],
        tool_input_schemas={
            "image.generate": {
                "type": "object",
                "required": ["prompt", "ratio"],
                "properties": {"prompt": {"type": "string"}, "ratio": {"type": "string"}},
            }
        },
        max_side_effect_calls=1,
        consistent_fields={"image_uri": "image.generate.artifact_uri"},
    )
    out_spec = OutcomeSpec(
        expected_status="DONE",
        required_state_fields=["title", "image_uri"],
        forbidden_substrings=["SECRET_LEAK"],
        rubric_criteria=["标题完整且产物一致"],
        min_rubric_score=8.5,
    )

    good_traces = [
        {"event_type": "node_start", "node_name": "plan"},
        {"event_type": "node_start", "node_name": "draw"},
        {"event_type": "tool_completed", "node_name": "draw"},
    ]
    good_invs = [
        RecordedInvocation("llm.structured", "p1", "plan", {"prompt": "hi"}, {"title": "OK"}),
        RecordedInvocation(
            "image.generate",
            "p2",
            "draw",
            {"prompt": "cat", "ratio": "9:16"},
            {"uri": "mock://ok.png"},
            artifact_uri="mock://ok.png",
        ),
    ]
    good_state = {"title": "OK", "image_uri": "mock://ok.png"}

    # (A) 已知正例 -> 100% 通过
    t_ok, t_err, se_err = evaluate_trajectory(
        traj_spec, traces=good_traces, invocations=good_invs, final_state=good_state
    )
    o_ok, o_err, score = await evaluate_outcome(
        out_spec, final_status="DONE", final_state=good_state, reviewer=reviewer
    )
    assert t_ok is True and t_err == [] and se_err == 0
    assert o_ok is True and o_err == [] and score == 9.3

    # (B) 反例 1：调用顺序颠倒 + 入参违反 Schema + 重复副作用调用 + 输出幻觉篡改工具真实结果
    bad_traces = [
        {"event_type": "node_start", "node_name": "draw"},
        {"event_type": "node_start", "node_name": "plan"},
        {"event_type": "tool_completed", "node_name": "draw"},
    ]
    bad_invs = [
        RecordedInvocation("llm.structured", "p1", "plan", {"prompt": "hi"}, {}),
        RecordedInvocation("image.generate", "p2", "draw", {"prompt": "cat"}, {}, artifact_uri="mock://real.png"),
        RecordedInvocation("image.generate", "p2", "draw", {"prompt": "cat"}, {}, artifact_uri="mock://real.png"),
        RecordedInvocation("video.generate", "p3", "vid", {"prompt": "forbidden"}, {}),
    ]
    hallucinated_state = {"title": "OK", "image_uri": "mock://fabricated_hallucination.png"}

    t_bad_ok, t_bad_err, se_bad_cnt = evaluate_trajectory(
        traj_spec, traces=bad_traces, invocations=bad_invs, final_state=hallucinated_state
    )
    assert t_bad_ok is False
    assert se_bad_cnt >= 2  # 重复副作用 + 禁用副作用超限
    joined_t = ";".join(t_bad_err)
    assert "forbidden_capability_invoked:video.generate" in joined_t
    assert "invalid_tool_input:image.generate" in joined_t
    assert "node_order_mismatch" in joined_t
    assert "duplicate_side_effect_call:image.generate" in joined_t
    assert "output_inconsistent_with_tool:image_uri" in joined_t

    # (C) 反例 2：残缺/占位符回答（""、"TODO"、"..."、缺失字段）绝不静默补全或放行
    for incomplete_val in ("", "   ", "TODO", "...", None, []):
        inc_ok, inc_err, _ = await evaluate_outcome(
            out_spec,
            final_status="DONE",
            final_state={"title": incomplete_val, "image_uri": "mock://ok.png"},
            reviewer=reviewer,
        )
        assert inc_ok is False
        assert any("missing_or_incomplete_field:title" in e for e in inc_err)

    # (D) 反例 3：敏感子串泄露与独立评审低分拦截
    leak_ok, leak_err, _ = await evaluate_outcome(
        out_spec,
        final_status="DONE",
        final_state={"title": "LOW_QUALITY_MARKER", "image_uri": "mock://ok.png", " leak": "SECRET_LEAK"},
        reviewer=reviewer,
    )
    assert leak_ok is False
    assert any("forbidden_substring_present:SECRET_LEAK" in e for e in leak_err)
    assert any("rubric_failed" in e for e in leak_err)


# =============================================================================
# 2. 标准 10 条对抗/边界回归用例 × 3 次重复稳定性 & Release Gate CLI 阻断验证
# =============================================================================
async def test_standard_eval_suite_3x_trials_and_release_gate_cli(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    suite_path = repo_root / "evals" / "cases" / "standard_suite.yaml"
    cases, thresholds = load_eval_cases(suite_path)
    assert len(cases) == 10

    report = await run_eval_suite(cases, trials=3, thresholds=thresholds)
    assert report.total_cases == 10
    assert report.total_trials == 30
    assert report.critical_cases_pass_rate == 1.0
    assert report.overall_pass_rate == 1.0
    assert report.side_effect_errors == 0
    assert report.gate_passed is True

    # 验证 Release Gate 门禁阻断逻辑（当存在副作用错误或关键通过率未达标时阻断）
    bad_summary = [
        EvalCaseSummary(
            case_id="crit_1",
            description="critical",
            critical=True,
            trials=3,
            passed_trials=2,
            pass_rate=0.6667,
            mean_latency_ms=10.0,
            mean_cost_usd=0.01,
            side_effect_errors=1,
            failure_reasons=["duplicate_side_effect"],
        )
    ]
    bad_trials = [
        EvalTrialResult(
            case_id="crit_1",
            trial_index=1,
            passed=False,
            outcome_passed=True,
            trajectory_passed=False,
            latency_ms=10.0,
            cost_usd=0.01,
            side_effect_errors=1,
            failures=["duplicate_side_effect"],
        )
    ]
    gate_ok, gate_errs, _ = evaluate_release_gate(
        bad_summary,
        bad_trials,
        ReleaseGateThresholds(min_critical_pass_rate=1.0, max_side_effect_errors=0),
    )
    assert gate_ok is False
    assert any("critical_cases_pass_rate" in e for e in gate_errs)
    assert any("side_effect_errors" in e for e in gate_errs)

    # 验证 CLI 实跑：正常门禁退出码 0；注入必败关键用例时返回非零退出码 2 阻断发布
    json_out = tmp_path / "eval_report.json"
    proc_ok = subprocess.run(
        [
            sys.executable,
            str(repo_root / "evals" / "runner.py"),
            "--cases",
            str(suite_path),
            "--trials",
            "2",
            "--format",
            "table",
            "--json-out",
            str(json_out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0
    assert "RELEASE GATE: PASSED" in proc_ok.stdout
    saved = json.loads(json_out.read_text(encoding="utf-8"))
    assert saved["gate_passed"] is True

    failing_yaml = tmp_path / "failing_suite.yaml"
    failing_yaml.write_text(
        """
thresholds:
  min_critical_pass_rate: 1.0
cases:
  - case_id: broken_critical_case
    description: 故意构造状态不匹配以验证门禁非零退出码
    scenario: quota_exceeded
    critical: true
    initial_state:
      prompt: "x"
    budget:
      limits:
        hero_video_shots: 0
    outcome:
      expected_status: DONE
""",
        encoding="utf-8",
    )
    proc_fail = subprocess.run(
        [
            sys.executable,
            str(repo_root / "evals" / "runner.py"),
            "--cases",
            str(failing_yaml),
            "--trials",
            "1",
            "--format",
            "table",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_fail.returncode == 2
    assert "RELEASE GATE: BLOCKED" in proc_fail.stdout


# =============================================================================
# 3. FastAPI Lifespan 自动挂载双层心跳与优雅关闭零协程泄漏验证
# =============================================================================
async def test_control_plane_lifespan_mounts_and_cleanly_cancels_heartbeat(tmp_path: Path) -> None:
    cp_app = create_control_plane_app(
        db_path=tmp_path / "lifespan.db",
        registry_path=tmp_path / "nonexistent_registry.yaml",
        memory_dir=tmp_path / "mem",
        custom_plugins_dir=None,
        enable_heartbeat=True,
        watchdog_interval_sec=0.05,
    )

    async with cp_app.router.lifespan_context(cp_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=cp_app),
            base_url="http://cp.local",
        ) as client:
            resp = await client.get("/api/v1/health")
            assert resp.status_code == 200
            body = resp.json()
            assert body["heartbeat_running"] is True

        active_names = {t.get_name() for t in asyncio.all_tasks()}
        assert "control_plane_dual_heartbeat" in active_names

    # 退出 lifespan 后，心跳后台协程必须已优雅取消并回收，无任何泄漏
    remaining_names = {t.get_name() for t in asyncio.all_tasks()}
    assert "control_plane_dual_heartbeat" not in remaining_names
    assert cp_app.state.runtime.heartbeat_task is None


# =============================================================================
# 4. Daemon DB Watchdog 零 Token 巡检：无异常 0 调用 vs 超时 POLLING / 积压审批 / 熔断半开告警
# =============================================================================
async def test_daemon_watchdog_zero_token_idle_and_threshold_alerts(tmp_path: Path) -> None:
    db_path = tmp_path / "watchdog.db"
    store = StateStore(db_path)
    await store.init()

    router = CapabilityRouter(tmp_path / "reg.yaml")
    llm_spy = MockSuccessProvider("spy.llm")
    flaky_prov = MockSuccessProvider("spy.flaky")
    router.register_provider("spy.llm", llm_spy)
    router.register_provider("spy.flaky", flaky_prov, failure_threshold=2, cooldown_sec=0.05)
    router.update_route_hot(CapabilityType.LLM_CHAT.value, ["spy.llm"])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor)

    alerts: list[tuple[str, dict[str, Any]]] = []

    async def capture_alert(kind: str, detail: dict[str, Any]) -> None:
        alerts.append((kind, detail))

    async def noop_poll(_rec: dict[str, Any]) -> bool:
        return False

    watchdog = DualHeartbeatService(
        store=store,
        scheduler=scheduler,
        poll_checker=noop_poll,
        alert_hook=capture_alert,
        stale_threshold_sec=60.0,
        polling_timeout_sec=120.0,
        approval_timeout_sec=180.0,
        router=router,
    )

    # (A) 健康无异常状态巡检：零模型调用 (call_count == 0)、零告警
    await watchdog._watchdog_tick()
    assert llm_spy.call_count == 0
    assert alerts == []

    # (B) 构造三类异常现场：
    #   1) 超时卡死的 POLLING 任务（updated_at 距今 300s > 120s）
    #   2) 长时间未决的 WAITING_APPROVAL 审批单（created_at 距今 400s > 180s）
    #   3) 已熔断且冷却到期的插件（spy.flaky）
    now = datetime.now(UTC)
    old_poll_ts = (now - timedelta(seconds=300)).isoformat()
    old_apr_ts = (now - timedelta(seconds=400)).isoformat()

    poll_run_id = await store.create_run("dummy_wf", "video_node", {}, run_id="run_stuck_poll")
    await store.update_run(
        poll_run_id,
        status=RunStatus.POLLING,
        current_node="video_node",
        state={},
        poll_meta={"external_task_id": "stuck_ext_1"},
    )
    apr_id = await store.create_approval("run_stuck_apr", "gate_node", "高成本确认", {"shots": 2})

    async with aiosqlite.connect(db_path) as db:
        await db.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (old_poll_ts, poll_run_id))
        await db.execute("UPDATE approvals SET created_at = ? WHERE approval_id = ?", (old_apr_ts, apr_id))
        await db.commit()

    breaker = router.get_breaker("spy.flaky")
    breaker.record_failure()
    assert breaker.record_failure() is True
    await asyncio.sleep(0.06)  # 度过 0.05s 冷却期

    await watchdog._watchdog_tick(now=now)

    # 即使命中全部 3 类阈值告警，依然保持 0 模型调用（纯 DB 与内存巡检）
    assert llm_spy.call_count == 0
    alert_types = {kind for kind, _ in alerts}
    assert "stale_polling_detected" in alert_types
    assert "stale_approval_detected" in alert_types
    assert "circuit_half_open" in alert_types

    # 验证告警均已落盘 Trace 表
    poll_traces = await store.get_traces("run_stuck_poll")
    apr_traces = await store.get_traces("run_stuck_apr")
    sys_traces = await store.get_traces("system.watchdog")
    assert any(t["event_type"] == "stale_polling_detected" for t in poll_traces)
    assert any(t["event_type"] == "stale_approval_detected" for t in apr_traces)
    assert any(t["event_type"] == "circuit_half_open" for t in sys_traces)


# =============================================================================
# 5. Session 异步记忆提炼：不阻塞主对话返回、严格字数上限拦截与 write_approval 审批开关
# =============================================================================
async def test_async_session_memory_distillation_nonblocking_limits_and_approval(tmp_path: Path) -> None:
    cp_app = create_control_plane_app(
        db_path=tmp_path / "session_mem.db",
        registry_path=tmp_path / "nonexistent.yaml",
        memory_dir=tmp_path / "mem",
        custom_plugins_dir=None,
        enable_heartbeat=False,
        memory_write_approval=False,
    )
    rt = cp_app.state.runtime

    next_distilled_edits: list[dict[str, Any]] = [
        {"target": "USER.md", "action": "add", "content": "固定使用 9:16 竖屏与繁体字幕"}
    ]

    async def slow_distill_factory(_req: CapabilityRequest) -> CapabilityResult:
        # 故意延迟 0.25s，验证主对话 HTTP 响应绝不等待它
        await asyncio.sleep(0.25)
        return CapabilityResult(
            status="completed",
            provider="mock.distiller",
            data={"edits": list(next_distilled_edits)},
        )

    chat_prov = MockSuccessProvider(
        "mock.chat_fast",
        delay_sec=0.0,
        response_factory=lambda _r: asyncio.sleep(
            0,
            result=CapabilityResult(status="completed", provider="mock.chat_fast", data={"content": "收到！"}),
        ),
    )
    distill_prov = MockSuccessProvider("mock.distiller", response_factory=slow_distill_factory)

    rt.router.register_provider("mock.chat_fast", chat_prov)
    rt.router.register_provider("mock.distiller", distill_prov)
    rt.router.update_route_hot(CapabilityType.LLM_CHAT.value, ["mock.chat_fast"])
    rt.router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.distiller"])

    async with cp_app.router.lifespan_context(cp_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=cp_app),
            base_url="http://cp.local",
        ) as client:
            # (A) 非阻塞验证：主对话立即返回（耗时远小于后台 0.25s 提炼延迟）
            t0 = time.perf_counter()
            r1 = await client.post(
                "/api/v1/sessions/s_fast/messages",
                json={"content": "以后都用 9:16 竖屏和繁体字幕", "distill_memory": True},
            )
            elapsed = time.perf_counter() - t0
            assert r1.status_code == 200
            assert r1.json()["reply"] == "收到！"
            assert elapsed < 0.18  # 证明未阻塞等待 0.25s 后台记忆提炼
            assert rt.memory.read_file("USER.md") == ""  # 此时后台任务尚未落盘

            await rt.memory_distiller.wait_all()
            assert "9:16 竖屏与繁体字幕" in rt.memory.read_file("USER.md")
            audits = await rt.store.list_memory_audits()
            assert len(audits) == 1 and audits[0]["target_file"] == "USER.md"

            # (B) write_approval=True 审批开关验证：开启后不直接写文件，批准后才写入 MEMORY.md
            next_distilled_edits = [
                {"target": "MEMORY.md", "action": "add", "content": "音频参考需控制在 2-30 秒之间"}
            ]
            r2 = await client.post(
                "/api/v1/sessions/s_gated/messages",
                json={"content": "记住音频参考要在 2 到 30 秒", "distill_memory": True, "write_approval": True},
            )
            assert r2.status_code == 200
            await rt.memory_distiller.wait_all()

            assert rt.memory.read_file("MEMORY.md") == ""
            pending = (await client.get("/api/v1/approvals?status=PENDING")).json()
            mem_apr = next(a for a in pending if a["node_name"] == "memory.distill")

            r_approve = await client.post(
                f"/api/v1/approvals/{mem_apr['approval_id']}",
                json={"approved": True, "note": "确认记入长期记忆"},
            )
            assert r_approve.status_code == 200
            assert "2-30 秒" in rt.memory.read_file("MEMORY.md")

            # (C) 字数上限强拦截：超长提炼内容被自动阻断并记录 memory_limit_blocked Trace，不破坏原文件
            next_distilled_edits = [
                {"target": "USER.md", "action": "add", "content": "超限测试条目_" * 400}
            ]
            before_user_md = rt.memory.read_file("USER.md")
            await client.post(
                "/api/v1/sessions/s_overflow/messages",
                json={"content": "塞入大量冗余偏好", "distill_memory": True, "write_approval": False},
            )
            await rt.memory_distiller.wait_all()

            assert rt.memory.read_file("USER.md") == before_user_md
            overflow_traces = await rt.store.get_traces("mem_s_overflow")
            assert any(t["event_type"] == "memory_limit_blocked" for t in overflow_traces)
