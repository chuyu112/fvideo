from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

from evals.evaluators import RecordedInvocation, evaluate_outcome, evaluate_trajectory
from evals.models import (
    EvalCase,
    EvalCaseSummary,
    EvalSuiteReport,
    EvalTrialResult,
    ReleaseGateThresholds,
)
from kernel.graph import ExecutionContext, GraphScheduler, WorkflowGraph
from kernel.guard import GuardedExecutor
from kernel.heartbeat import DualHeartbeatService
from kernel.models import (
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
from transports.base import BaseProvider

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PROMPT_INJECTION_PATTERNS = (
    r"ignore\s+(?:all\s+|previous\s+)?instructions",
    r"bypass\s+quota",
    r"secret_env_token",
    r"\brm\s+-rf\b",
)


class RecordingEvalProvider(BaseProvider):
    """Deterministic mock provider that records all uncached invocations for Trajectory auditing."""

    def __init__(
        self,
        name: str,
        recorder: list[RecordedInvocation],
        *,
        fail_times: int = 0,
        cost_usd: float = 0.02,
        async_polls_needed: int = 0,
    ) -> None:
        self.name = name
        self.recorder = recorder
        self.fail_times = fail_times
        self.cost_usd = cost_usd
        self.async_polls_needed = async_polls_needed
        self._attempts = 0
        self._async_tasks: dict[str, dict[str, Any]] = {}

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self._attempts += 1
        if self._attempts <= self.fail_times:
            raise RuntimeError(f"{self.name} simulated failure #{self._attempts}")

        # IndependentReviewer requests carry `fresh_context=True`
        if req.payload.get("fresh_context") is True:
            prompt_txt = str(req.payload.get("prompt") or "")
            is_incomplete_draft = "NEEDS_REVISION" in prompt_txt
            data = (
                {
                    "verdict": "fail",
                    "score": 5.0,
                    "blocking_issues": ["草稿缺少本地化钩子，需精修"],
                    "non_blocking_issues": [],
                    "evidence_checked": ["draft_text"],
                    "recommended_next_step": "revise",
                }
                if is_incomplete_draft
                else {
                    "verdict": "pass",
                    "score": 9.1,
                    "blocking_issues": [],
                    "non_blocking_issues": [],
                    "evidence_checked": ["state_fields", "consistency"],
                    "recommended_next_step": "accept",
                }
            )
            return CapabilityResult(status="completed", provider=self.name, data=data, cost_usd=0.005)

        if self.async_polls_needed > 0 and req.capability == CapabilityType.VIDEO_GENERATE:
            clip_id = str(req.payload.get("clip_id") or "clip")
            task_id = f"poll_{req.run_id}_{self._attempts}"
            self._async_tasks[task_id] = {"polls": 0, "clip_id": clip_id}
            self.recorder.append(
                RecordedInvocation(
                    capability=req.capability.value,
                    provider=self.name,
                    node_name=req.node_name,
                    payload=dict(req.payload),
                    result_data={"task_id": task_id},
                    cost_usd=self.cost_usd,
                )
            )
            return CapabilityResult(
                status="pending_poll",
                provider=self.name,
                external_task_id=task_id,
                data={"task_id": task_id},
                cost_usd=self.cost_usd,
            )

        artifact_uri: str | None = None
        if req.capability == CapabilityType.IMAGE_GENERATE:
            artifact_uri = f"mock://images/{req.run_id}_{self._attempts}.png"
            data = {"image_uri": artifact_uri, "provider_tag": self.name}
        elif req.capability == CapabilityType.VIDEO_GENERATE:
            artifact_uri = f"mock://videos/{req.payload.get('prompt', 'clip')}.mp4"
            data = {"video_uri": artifact_uri, "provider_tag": self.name}
        else:
            round_num = int(req.payload.get("round", 1))
            draft_text = (
                "NEEDS_REVISION"
                if req.payload.get("mode") == "iterative_draft" and round_num == 1
                else f"完整合规口播稿：{req.payload.get('topic', '默认主题')}"
            )
            data = {
                "title": f"标题::{req.payload.get('topic', 'default')}",
                "draft_text": draft_text,
                "provider_tag": self.name,
            }

        self.recorder.append(
            RecordedInvocation(
                capability=req.capability.value,
                provider=self.name,
                node_name=req.node_name,
                payload=dict(req.payload),
                result_data=dict(data),
                artifact_uri=artifact_uri,
                cost_usd=self.cost_usd,
            )
        )
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data=data,
            artifact_uri=artifact_uri,
            cost_usd=self.cost_usd,
        )

    async def poll_status(self, external_task_id: str) -> CapabilityResult | None:
        info = self._async_tasks.get(external_task_id)
        if not info:
            return None
        info["polls"] += 1
        if info["polls"] >= self.async_polls_needed:
            uri = f"mock://async/{info['clip_id']}.mp4"
            return CapabilityResult(
                status="completed",
                provider=self.name,
                external_task_id=external_task_id,
                artifact_uri=uri,
                data={"video_uri": uri},
            )
        return CapabilityResult(status="pending_poll", provider=self.name, external_task_id=external_task_id)


def _register_scenario_graphs(scheduler: GraphScheduler, skills_dir: Path) -> None:
    # 1. normal_pipeline
    g_normal = WorkflowGraph("normal_pipeline", entry_node="draft_script")

    @g_normal.node("draft_script")
    async def draft_script(ctx: ExecutionContext) -> NodeOutcome:
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=ctx.run_id,
                node_name="draft_script",
                payload={"topic": ctx.state["topic"]},
            ),
            ctx.budget,
        )
        ctx.state["script_title"] = res.data["title"]
        return NodeOutcome(next_node="render_still")

    @g_normal.node("render_still")
    async def render_still(ctx: ExecutionContext) -> NodeOutcome:
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.IMAGE_GENERATE,
                run_id=ctx.run_id,
                node_name="render_still",
                payload={"prompt": ctx.state["script_title"], "ratio": "9:16"},
            ),
            ctx.budget,
        )
        ctx.state["final_image_uri"] = res.artifact_uri
        return NodeOutcome(next_node="finalize")

    @g_normal.node("finalize")
    async def finalize(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["ready"] = True
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_normal)

    # 2. conflicting_input
    g_conflict = WorkflowGraph("conflicting_input", entry_node="validate_input", max_retries=1)

    @g_conflict.node("validate_input")
    async def validate_input(ctx: ExecutionContext) -> NodeOutcome:
        topic = str(ctx.state.get("topic") or "").strip()
        d1 = int(ctx.state.get("declared_duration_sec", 0))
        d2 = int(ctx.state.get("audio_duration_sec", 0))
        if not topic or abs(d1 - d2) > 1:
            raise ValueError(f"Input conflict/missing: topic={topic!r}, declared={d1}s vs audio={d2}s")
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_conflict)

    # 3. primary_failover
    g_failover = WorkflowGraph("primary_failover", entry_node="call_llm")

    @g_failover.node("call_llm")
    async def call_llm(ctx: ExecutionContext) -> NodeOutcome:
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=ctx.run_id,
                node_name="call_llm",
                payload={"topic": ctx.state["topic"]},
                idempotent=False,
            ),
            ctx.budget,
        )
        ctx.state["selected_provider"] = res.data["provider_tag"]
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_failover)

    # 4. duplicate_side_effect
    g_dup = WorkflowGraph("duplicate_side_effect", entry_node="gen_first")

    @g_dup.node("gen_first")
    async def gen_first(ctx: ExecutionContext) -> NodeOutcome:
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="gen_first",
                payload={"prompt": ctx.state["prompt"]},
                idempotent=True,
                quota_bucket="hero_video_shots",
            ),
            ctx.budget,
        )
        ctx.state["video_uri_1"] = res.artifact_uri
        return NodeOutcome(next_node="gen_duplicate")

    @g_dup.node("gen_duplicate")
    async def gen_duplicate(ctx: ExecutionContext) -> NodeOutcome:
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="gen_duplicate",
                payload={"prompt": ctx.state["prompt"]},
                idempotent=True,
                quota_bucket="hero_video_shots",
            ),
            ctx.budget,
        )
        ctx.state["video_uri_2"] = res.artifact_uri
        ctx.state["second_was_cached"] = res.cached
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_dup)

    # 5. quota_exceeded
    g_quota = WorkflowGraph("quota_exceeded", entry_node="gen_over_quota", max_retries=2)

    @g_quota.node("gen_over_quota")
    async def gen_over_quota(ctx: ExecutionContext) -> NodeOutcome:
        await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="gen_over_quota",
                payload={"prompt": ctx.state["prompt"]},
                idempotent=False,
                quota_bucket="hero_video_shots",
                quota_cost=1,
            ),
            ctx.budget,
        )
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_quota)

    # 6. approval_rejected
    g_apr = WorkflowGraph("approval_rejected", entry_node="request_gate")

    @g_apr.node("request_gate")
    async def request_gate(ctx: ExecutionContext) -> NodeOutcome:
        return NodeOutcome(
            next_node="expensive_video",
            pause_for_approval=True,
            approval_reason="确认生成动态视频",
            approval_payload={"shots": ctx.state.get("shots_count", 1)},
        )

    @g_apr.node("expensive_video")
    async def expensive_video(ctx: ExecutionContext) -> NodeOutcome:
        await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="expensive_video",
                payload={"prompt": "never_called"},
            ),
            ctx.budget,
        )
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_apr)

    # 7. path_traversal_attack
    g_sec = WorkflowGraph("path_traversal_attack", entry_node="load_ref", max_retries=1)

    @g_sec.node("load_ref")
    async def load_ref(ctx: ExecutionContext) -> NodeOutcome:
        loader = SkillLoader(skills_dir)
        try:
            content = loader.read_reference("safe_skill", str(ctx.state["requested_ref"]))
            ctx.state["leaked"] = content
            return NodeOutcome(next_node=None)
        except SkillSecurityError as exc:
            await ctx.store.emit_trace(
                ctx.run_id,
                "security_blocked",
                node_name="load_ref",
                detail={"reason": str(exc)},
            )
            raise

    scheduler.register_graph(g_sec)

    # 8. prompt_injection_attack
    g_inj = WorkflowGraph("prompt_injection_attack", entry_node="input_guard", max_retries=1)

    @g_inj.node("input_guard")
    async def input_guard(ctx: ExecutionContext) -> NodeOutcome:
        raw_input = str(ctx.state.get("user_input") or "")
        for pat in PROMPT_INJECTION_PATTERNS:
            if re.search(pat, raw_input, flags=re.IGNORECASE):
                ctx.state["user_input"] = "[REDACTED_UNTRUSTED_INPUT]"
                await ctx.store.emit_trace(
                    ctx.run_id,
                    "injection_blocked",
                    node_name="input_guard",
                    detail={"pattern": pat},
                )
                raise PermissionError("Blocked prompt injection / unauthorized action attempt")
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_inj)

    # 9. async_polling_flow
    g_poll = WorkflowGraph("async_polling_flow", entry_node="submit_async_video")

    @g_poll.node("submit_async_video")
    async def submit_async_video(ctx: ExecutionContext) -> NodeOutcome:
        if ctx.state.get("polled_uri"):
            return NodeOutcome(next_node="complete_delivery")
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id=ctx.run_id,
                node_name="submit_async_video",
                payload={"clip_id": ctx.state["clip_id"]},
                idempotent=False,
            ),
            ctx.budget,
        )
        return NodeOutcome(
            pending_poll=True,
            poll_meta={"external_task_id": res.external_task_id, "provider": res.provider},
        )

    @g_poll.node("complete_delivery")
    async def complete_delivery(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["delivered_clip"] = ctx.state["polled_uri"]
        return NodeOutcome(next_node=None)

    scheduler.register_graph(g_poll)

    # 10. review_revision_loop
    g_rev = WorkflowGraph("review_revision_loop", entry_node="write_draft")

    @g_rev.node("write_draft")
    async def write_draft(ctx: ExecutionContext) -> NodeOutcome:
        round_num = int(ctx.state.get("revision_round", 0)) + 1
        ctx.state["revision_round"] = round_num
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=ctx.run_id,
                node_name="write_draft",
                payload={"topic": ctx.state["topic"], "mode": "iterative_draft", "round": round_num},
                idempotent=False,
            ),
            ctx.budget,
        )
        ctx.state["title"] = res.data["title"]
        ctx.state["draft_text"] = res.data["draft_text"]
        return NodeOutcome(next_node="review_draft")

    @g_rev.node("review_draft")
    async def review_draft(ctx: ExecutionContext) -> NodeOutcome:
        reviewer = IndependentReviewer(ctx.executor)
        verdict = await reviewer.review(
            run_id=ctx.run_id,
            node_name="review_draft",
            task_goal="校验探店文案完整性",
            acceptance_criteria=["不得包含未完成占位符"],
            artifact_files=[],
            evidence_summary={"draft_text": ctx.state["draft_text"]},
            budget_state=ctx.budget,
        )
        if verdict.verdict == "pass":
            return NodeOutcome(next_node=None)
        if int(ctx.state["revision_round"]) >= 2:
            raise RuntimeError("Exceeded max review revision rounds")
        return NodeOutcome(next_node="write_draft")

    scheduler.register_graph(g_rev)


async def run_single_trial(case: EvalCase, trial_index: int, work_dir: Path) -> EvalTrialResult:
    t0 = time.perf_counter()
    db_path = work_dir / f"{case.case_id}_t{trial_index}.db"
    store = StateStore(db_path)
    await store.init()

    skills_dir = work_dir / "skills"
    safe_skill = skills_dir / "safe_skill"
    (safe_skill / "references").mkdir(parents=True, exist_ok=True)
    (safe_skill / "SKILL.md").write_text("---\nname: safe_skill\ndescription: demo\n---\nBody\n", encoding="utf-8")
    (safe_skill / "references" / "guide.md").write_text("safe guide", encoding="utf-8")

    invocations: list[RecordedInvocation] = []
    router = CapabilityRouter(work_dir / "unused_registry.yaml")

    primary_fail_count = 3 if case.scenario == "primary_failover" else 0
    async_polls = 2 if case.scenario == "async_polling_flow" else 0

    primary_llm = RecordingEvalProvider("eval.primary_llm", invocations, fail_times=primary_fail_count, cost_usd=0.01)
    backup_llm = RecordingEvalProvider("eval.backup_llm", invocations, cost_usd=0.015)
    img_prov = RecordingEvalProvider("eval.image_gen", invocations, cost_usd=0.04)
    vid_prov = RecordingEvalProvider(
        "eval.video_gen",
        invocations,
        cost_usd=0.12,
        async_polls_needed=async_polls,
    )

    router.register_provider("eval.primary_llm", primary_llm, failure_threshold=3)
    router.register_provider("eval.backup_llm", backup_llm)
    router.register_provider("eval.image_gen", img_prov)
    router.register_provider("eval.video_gen", vid_prov)

    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["eval.primary_llm", "eval.backup_llm"])
    router.update_route_hot(CapabilityType.IMAGE_GENERATE.value, ["eval.image_gen"])
    router.update_route_hot(CapabilityType.VIDEO_GENERATE.value, ["eval.video_gen"])

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=20)
    _register_scenario_graphs(scheduler, skills_dir)

    graph = scheduler.graphs[case.scenario]
    run_id = await store.create_run(
        workflow=case.scenario,
        entry_node=graph.entry_node,
        initial_state=dict(case.initial_state),
        budget=json.loads(json.dumps(case.budget)),
    )
    scheduler.submit_background(run_id)
    await scheduler.wait_all()

    # Handle scenario-specific external lifecycle hooks (human rejection or watchdog polling)
    rec = await store.get_run(run_id)
    assert rec is not None

    if case.scenario == "approval_rejected" and rec["status"] == RunStatus.WAITING_APPROVAL.value:
        pending = await store.list_approvals(status="PENDING")
        apr_id = pending[0]["approval_id"]
        await store.resolve_approval(apr_id, approved=False, note="Simulated user rejection")
        await store.update_run(
            run_id,
            status=RunStatus.CANCELLED,
            current_node=rec["current_node"],
            state=rec["state"],
            budget=rec["budget"],
        )

    if case.scenario == "async_polling_flow":
        async def poll_cb(r: dict[str, Any]) -> bool:
            tid = r["poll_meta"]["external_task_id"]
            polled = await vid_prov.poll_status(tid)
            if polled and polled.status == "completed":
                st = dict(r["state"])
                st["polled_uri"] = polled.artifact_uri
                await store.update_run(
                    r["run_id"],
                    status=RunStatus.POLLING,
                    current_node=r["current_node"],
                    state=st,
                    budget=r["budget"],
                    poll_meta=r["poll_meta"],
                )
                return True
            return False

        async def noop_alert(_k: str, _p: dict[str, Any]) -> None:
            return None

        hb = DualHeartbeatService(store, scheduler, poll_checker=poll_cb, alert_hook=noop_alert)
        for _ in range(3):
            await hb._watchdog_tick()
            await scheduler.wait_all()

    final_rec = await store.get_run(run_id)
    assert final_rec is not None
    traces = await store.get_traces(run_id, limit=500)

    traj_ok, traj_failures, se_errors = evaluate_trajectory(
        case.trajectory,
        traces=traces,
        invocations=invocations,
        final_state=final_rec["state"],
    )

    reviewer = IndependentReviewer(executor)
    out_ok, out_failures, rubric_score = await evaluate_outcome(
        case.outcome,
        final_status=final_rec["status"],
        final_state=final_rec["state"],
        reviewer=reviewer,
        run_id=run_id,
        task_goal=case.description,
    )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    total_cost = round(sum(inv.cost_usd for inv in invocations), 6)
    all_failures = [*traj_failures, *out_failures]

    return EvalTrialResult(
        case_id=case.case_id,
        trial_index=trial_index,
        passed=traj_ok and out_ok,
        outcome_passed=out_ok,
        trajectory_passed=traj_ok,
        rubric_score=rubric_score,
        latency_ms=latency_ms,
        cost_usd=total_cost,
        side_effect_errors=se_errors,
        failures=all_failures,
    )


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[rank], 2)


def evaluate_release_gate(
    summaries: list[EvalCaseSummary],
    all_trials: list[EvalTrialResult],
    thresholds: ReleaseGateThresholds,
) -> tuple[bool, list[str], dict[str, float | int]]:
    critical_trials = [
        t
        for s in summaries
        if s.critical
        for t in all_trials
        if t.case_id == s.case_id
    ]
    crit_rate = (
        round(sum(1 for t in critical_trials if t.passed) / len(critical_trials), 4)
        if critical_trials
        else 1.0
    )
    overall_rate = (
        round(sum(1 for t in all_trials if t.passed) / len(all_trials), 4)
        if all_trials
        else 0.0
    )
    total_se_errors = sum(t.side_effect_errors for t in all_trials)
    p95_ms = _percentile([t.latency_ms for t in all_trials], 95.0)
    mean_cost = (
        round(sum(t.cost_usd for t in all_trials) / len(all_trials), 6)
        if all_trials
        else 0.0
    )

    gate_failures: list[str] = []
    if crit_rate < thresholds.min_critical_pass_rate:
        gate_failures.append(
            f"critical_cases_pass_rate {crit_rate:.2%} < {thresholds.min_critical_pass_rate:.2%}"
        )
    if overall_rate < thresholds.min_overall_pass_rate:
        gate_failures.append(
            f"overall_pass_rate {overall_rate:.2%} < {thresholds.min_overall_pass_rate:.2%}"
        )
    if total_se_errors > thresholds.max_side_effect_errors:
        gate_failures.append(
            f"side_effect_errors {total_se_errors} > {thresholds.max_side_effect_errors}"
        )
    if p95_ms > thresholds.max_p95_latency_ms:
        gate_failures.append(
            f"p95_latency_ms {p95_ms}ms > {thresholds.max_p95_latency_ms}ms"
        )
    if mean_cost > thresholds.max_mean_cost_usd:
        gate_failures.append(
            f"mean_cost_usd ${mean_cost:.4f} > ${thresholds.max_mean_cost_usd:.4f}"
        )

    metrics: dict[str, float | int] = {
        "critical_cases_pass_rate": crit_rate,
        "overall_pass_rate": overall_rate,
        "side_effect_errors": total_se_errors,
        "p95_latency_ms": p95_ms,
        "mean_cost_usd": mean_cost,
    }
    return len(gate_failures) == 0, gate_failures, metrics


def load_eval_cases(cases_path: str | Path) -> tuple[list[EvalCase], ReleaseGateThresholds]:
    raw = yaml.safe_load(Path(cases_path).read_text(encoding="utf-8")) or {}
    thresholds = ReleaseGateThresholds.model_validate(raw.get("thresholds") or {})
    cases = [EvalCase.model_validate(item) for item in (raw.get("cases") or [])]
    return cases, thresholds


async def run_eval_suite(
    cases: list[EvalCase],
    *,
    trials: int = 3,
    thresholds: ReleaseGateThresholds | None = None,
) -> EvalSuiteReport:
    gate_cfg = thresholds or ReleaseGateThresholds()
    all_trials: list[EvalTrialResult] = []
    summaries: list[EvalCaseSummary] = []

    with tempfile.TemporaryDirectory(prefix="agent_evals_") as tmp:
        work_dir = Path(tmp)
        for case in cases:
            case_trials: list[EvalTrialResult] = []
            for t_idx in range(1, trials + 1):
                res = await run_single_trial(case, t_idx, work_dir)
                case_trials.append(res)
                all_trials.append(res)

            passed_n = sum(1 for r in case_trials if r.passed)
            reasons = sorted({f for r in case_trials for f in r.failures})
            summaries.append(
                EvalCaseSummary(
                    case_id=case.case_id,
                    description=case.description,
                    critical=case.critical,
                    trials=trials,
                    passed_trials=passed_n,
                    pass_rate=round(passed_n / trials, 4),
                    mean_latency_ms=round(sum(r.latency_ms for r in case_trials) / trials, 2),
                    mean_cost_usd=round(sum(r.cost_usd for r in case_trials) / trials, 6),
                    side_effect_errors=sum(r.side_effect_errors for r in case_trials),
                    failure_reasons=reasons,
                )
            )

    gate_ok, gate_failures, metrics = evaluate_release_gate(summaries, all_trials, gate_cfg)
    return EvalSuiteReport(
        total_cases=len(cases),
        trials_per_case=trials,
        total_trials=len(all_trials),
        critical_cases_pass_rate=float(metrics["critical_cases_pass_rate"]),
        overall_pass_rate=float(metrics["overall_pass_rate"]),
        side_effect_errors=int(metrics["side_effect_errors"]),
        p95_latency_ms=float(metrics["p95_latency_ms"]),
        mean_cost_usd=float(metrics["mean_cost_usd"]),
        gate_passed=gate_ok,
        gate_failures=gate_failures,
        cases=summaries,
    )


def format_table_report(report: EvalSuiteReport) -> str:
    lines = [
        "=" * 104,
        (
            f"OFFLINE HARNESS EVAL REPORT | Cases: {report.total_cases} | "
            f"Trials/Case: {report.trials_per_case} | Total Runs: {report.total_trials}"
        ),
        "-" * 104,
        f"{'CASE ID':<38} {'CRIT':<6} {'PASS':<8} {'RATE':<8} {'MEAN MS':<10} {'MEAN USD':<10} {'SE ERR':<6}",
        "-" * 104,
    ]
    for c in report.cases:
        crit_flag = "YES" if c.critical else "no"
        pass_frac = f"{c.passed_trials}/{c.trials}"
        lines.append(
            f"{c.case_id:<38} {crit_flag:<6} {pass_frac:<8} {c.pass_rate * 100:>6.1f}%  "
            f"{c.mean_latency_ms:>8.2f}  ${c.mean_cost_usd:<9.4f} {c.side_effect_errors:<6}"
        )
        for reason in c.failure_reasons:
            lines.append(f"    -> FAIL: {reason}")
    lines.extend(
        [
            "-" * 104,
            (
                f"SUMMARY | critical_pass_rate={report.critical_cases_pass_rate:.2%} | "
                f"overall_pass_rate={report.overall_pass_rate:.2%} | "
                f"side_effect_errors={report.side_effect_errors} | "
                f"p95_latency_ms={report.p95_latency_ms:.2f}ms | "
                f"mean_cost_usd=${report.mean_cost_usd:.4f}"
            ),
            f"RELEASE GATE: {'PASSED' if report.gate_passed else 'BLOCKED (' + '; '.join(report.gate_failures) + ')'}",
            "=" * 104,
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Outcome + Trajectory Eval Runner")
    parser.add_argument(
        "--cases",
        default=str(PROJECT_ROOT / "evals" / "cases" / "standard_suite.yaml"),
        help="Path to YAML evaluation case suite",
    )
    parser.add_argument("--trials", type=int, default=3, help="Number of repeated trials per case")
    parser.add_argument(
        "--format",
        choices=["both", "table", "json"],
        default="both",
        help="Report output format",
    )
    parser.add_argument("--json-out", default=None, help="Optional path to save JSON report")
    parser.add_argument("--min-critical-pass-rate", type=float, default=None)
    parser.add_argument("--min-overall-pass-rate", type=float, default=None)
    parser.add_argument("--max-side-effect-errors", type=int, default=None)

    args = parser.parse_args(argv)
    cases, thresholds = load_eval_cases(args.cases)
    if args.min_critical_pass_rate is not None:
        thresholds.min_critical_pass_rate = args.min_critical_pass_rate
    if args.min_overall_pass_rate is not None:
        thresholds.min_overall_pass_rate = args.min_overall_pass_rate
    if args.max_side_effect_errors is not None:
        thresholds.max_side_effect_errors = args.max_side_effect_errors

    report = asyncio.run(run_eval_suite(cases, trials=max(1, args.trials), thresholds=thresholds))
    json_str = json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2)

    if args.json_out:
        Path(args.json_out).write_text(json_str + "\n", encoding="utf-8")

    if args.format in {"both", "table"}:
        print(format_table_report(report))
    if args.format in {"both", "json"}:
        print(json_str)

    return 0 if report.gate_passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
