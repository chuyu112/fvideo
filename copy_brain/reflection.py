from __future__ import annotations

import difflib
import json
import uuid
from typing import Any

from copy_brain.attribution import compute_strategy_weights
from copy_brain.config import CopyBrainConfig
from copy_brain.guardrails import load_brand_guardrails
from copy_brain.models import EvolutionProposal
from copy_brain.store import CopyBrainStore
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType, utc_now

REFLECTION_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "evidence_summary",
        "proposed_playbook_md",
        "weight_changes",
        "new_skeleton_candidates",
    ],
    "properties": {
        "evidence_summary": {"type": "string", "minLength": 1},
        "proposed_playbook_md": {"type": "string", "minLength": 1},
        "weight_changes": {"type": "object"},
        "new_skeleton_candidates": {"type": "array", "items": {"type": "object"}},
    },
}

_MAX_REFLECTION_SAFETY_RETRIES = 2


async def check_reflection_readiness(
    store: CopyBrainStore,
    config: CopyBrainConfig,
) -> dict[str, Any]:
    """Zero-token check for whether enough new metrics exist to trigger reflection."""
    last_ts = await store.get_last_applied_or_created_reflection_ts()
    new_metrics_count = await store.count_metrics_since(last_ts)
    measured = await store.list_measured_copies_with_scores(limit=1000)
    total_measured = len(measured)
    threshold = int(config.min_new_metrics_for_reflection)
    ready = new_metrics_count >= threshold
    reason = (
        f"new_metrics_count ({new_metrics_count}) >= min_new_metrics_for_reflection ({threshold})"
        if ready
        else f"new_metrics_count ({new_metrics_count}) < min_new_metrics_for_reflection ({threshold})"
    )
    return {
        "ready": ready,
        "new_metrics_count": new_metrics_count,
        "min_new_metrics_for_reflection": threshold,
        "total_measured_copies": total_measured,
        "last_reflection_ts": last_ts,
        "reason": reason,
    }


_NEGATION_PREFIX = (
    "严禁",
    "嚴禁",
    "禁止",
    "禁用",
    "不要",
    "不可",
    "不得",
    "切忌",
    "避免",
    "绝不",
    "絕不",
    "杜绝",
    "杜絕",
    "不得出现",
    "不要说",
    "不能说",
    "勿用",
    "勿写",
)


def _has_unnegated_term(text: str, term: str) -> bool:
    """Return True if `term` appears in `text` outside an explicit prohibition clause."""
    start = 0
    while True:
        idx = text.find(term, start)
        if idx < 0:
            return False
        clause_start = max(
            text.rfind("\n", 0, idx),
            text.rfind("。", 0, idx),
            text.rfind("！", 0, idx),
            text.rfind("？", 0, idx),
            text.rfind("；", 0, idx),
            text.rfind(";", 0, idx),
        )
        prefix = text[clause_start + 1 : idx]
        if not any(neg in prefix for neg in _NEGATION_PREFIX):
            return True
        start = idx + len(term)


def validate_playbook_proposal(
    proposed_md: str,
    config: CopyBrainConfig,
) -> list[str]:
    """
    Validate proposed PLAYBOOK.md against length caps and immutable brand guardrails.
    Allows explicit prohibition reminders (e.g. "严禁说广东源头"), while blocking any
    affirmative recommendation of forbidden origins or jade mix-up terms.
    Returns a list of violations (empty means safe).
    """
    issues: list[str] = []
    text = (proposed_md or "").strip()
    if not text:
        return ["proposed_playbook_md 不能为空"]

    if len(proposed_md) > config.playbook_max_chars:
        issues.append(
            f"proposed_playbook_md 超过最大字符限制 ({len(proposed_md)} > {config.playbook_max_chars})"
        )

    rules = load_brand_guardrails(config.brand_guardrails_file)

    brand_names = [str(b) for b in (rules.get("brand_names") or ["拾花集"]) if str(b).strip()]
    if brand_names and not any(b in text for b in brand_names):
        issues.append(f"提案心法必须保留核心品牌引用（如：{' / '.join(brand_names[:2])}）")

    forbidden_origins = [str(x) for x in (rules.get("forbidden_origins") or []) if str(x).strip()]
    hit_origins = [term for term in forbidden_origins if _has_unnegated_term(text, term)]
    if hit_origins:
        issues.append(f"提案心法包含禁用货源表述：{', '.join(hit_origins)}")

    forbidden_jade = [str(x) for x in (rules.get("forbidden_jade_terms") or []) if str(x).strip()]
    hit_jade = [term for term in forbidden_jade if _has_unnegated_term(text, term)]
    if hit_jade:
        issues.append(f"提案心法违背翡翠独立边界，出现混称用词：{', '.join(hit_jade)}")

    return issues


def _compute_unified_diff(old_text: str, new_text: str, version_before: str) -> str:
    diff_lines = list(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"PLAYBOOK.md ({version_before})",
            tofile="PLAYBOOK.md (proposed)",
        )
    )
    return "".join(diff_lines)


def _build_reflection_prompt(
    *,
    current_playbook: str,
    version_before: str,
    measured_copies: list[dict[str, Any]],
    strategy_weights: dict[str, Any],
    viral_patterns: list[dict[str, Any]],
    max_chars: int,
    safety_feedback: list[str] | None = None,
) -> str:
    feedback_block = ""
    if safety_feedback:
        feedback_block = (
            "\n\n【重要修正要求：上一轮提案未通过品牌红线校验，必须修复以下问题】\n- "
            + "\n- ".join(safety_feedback)
        )

    compact_copies = [
        {
            "copy_id": item.get("copy_id"),
            "region": item.get("region"),
            "platform_target": item.get("platform_target"),
            "content_format": item.get("content_format"),
            "duration_sec": item.get("duration_sec"),
            "title": item.get("title"),
            "hypothesis": item.get("hypothesis"),
            "explore_mode": item.get("explore_mode"),
            "lineage": item.get("lineage"),
            "metrics": item.get("metrics"),
            "attribution": item.get("attribution"),
        }
        for item in measured_copies
    ]

    return (
        "你是 CopyBrain 独立复盘反思进化器（全新隔离上下文）。\n"
        "你的任务是对比「每条文案创作前的 hypothesis（假说）」与「真实归因结果（AttributionScore + 四象限）」，\n"
        "提炼被验证有效的获客规律，降权虚火/低效打法，并生成新版 `PLAYBOOK.md`。\n\n"
        "硬约束：\n"
        f"1. `proposed_playbook_md` 长度必须 <= {max_chars} 字符，结构紧凑高信噪比。\n"
        "2. 必须明确保留品牌「拾花集」（或「拾花集珠宝」），严禁推荐「广东源头 / 四会源头」，"
        "严禁将翡翠与「和田玉 / 爱玉」混称。\n"
        "3. 「道」不变（前端纯获客、leads 与 leads_per_1k_views 第一），"
        "「术」开放迭代（形态与时长不锁死，保留 >=25% 探索）。\n\n"
        f"当前生效 PLAYBOOK.md ({version_before})：\n{current_playbook}\n\n"
        f"已归因文案（含假说 + 血统 + 真实数据 + 四象限）：\n{json.dumps(compact_copies, ensure_ascii=False)}\n\n"
        f"确定性策略权重（Thompson Sampling）：\n{json.dumps(strategy_weights, ensure_ascii=False)}\n\n"
        f"近期 S/A 级参考视频拆解基因与客户原声 VoC：\n{json.dumps(viral_patterns, ensure_ascii=False)}"
        f"{feedback_block}\n\n"
        "请严格按 JSON Schema 返回 `evidence_summary`, `proposed_playbook_md`, "
        "`weight_changes`, `new_skeleton_candidates`。"
    )


async def run_reflection(
    store: CopyBrainStore,
    executor: GuardedExecutor,
    config: CopyBrainConfig,
    *,
    force: bool = False,
    preferred_provider: str | None = None,
    budget_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Compare pre-creation hypotheses against observed attribution outcomes and generate
    an EvolutionProposal governed by `config.evolution_mode` (`approval` | `hybrid` | `auto`).
    """
    readiness = await check_reflection_readiness(store, config)
    if not force and not readiness["ready"]:
        return {
            "triggered": False,
            "readiness": readiness,
            "reason": readiness["reason"],
            "proposal": None,
        }

    budget = budget_state if budget_state is not None else {}
    run_id = f"cb_reflect_{uuid.uuid4().hex[:12]}"
    current_playbook = store.read_playbook()
    ver_before = store.current_playbook_version()

    measured_copies = await store.list_measured_copies_with_scores(limit=100)
    scored_pairs: list[dict[str, Any]] = []
    for item in measured_copies:
        attr = item.get("attribution") or {}
        scored_pairs.append(
            {
                "composite_score": float(attr.get("composite_score", 50.0)),
                "content_format": item.get("content_format", "freeform"),
                "lineage": item.get("lineage") or {},
            }
        )
    strategy_weights = compute_strategy_weights(scored_pairs, explore_ratio=max(0.25, config.explore_ratio))

    all_patterns = await store.list_viral_patterns(limit=50)
    top_patterns = [
        {
            "pattern_id": p.pattern_id,
            "region_hint": p.region_hint,
            "content_format": p.content_format,
            "duration_bucket": p.duration_bucket,
            "comment_proof_grade": p.comment_proof_grade,
            "attention_mechanism": p.attention_mechanism,
            "narrative_tactic": p.narrative_tactic,
            "inquiry_trigger": p.inquiry_trigger,
            "comment_voc_questions": p.comment_voc_questions,
            "abstract_principles": p.abstract_principles,
        }
        for p in all_patterns
        if p.comment_proof_grade in {"S", "A"}
    ][:20]

    safety_feedback: list[str] | None = None
    data: dict[str, Any] = {}
    violations: list[str] = []

    for attempt in range(_MAX_REFLECTION_SAFETY_RETRIES + 1):
        prompt = _build_reflection_prompt(
            current_playbook=current_playbook,
            version_before=ver_before,
            measured_copies=measured_copies,
            strategy_weights=strategy_weights,
            viral_patterns=top_patterns,
            max_chars=config.playbook_max_chars,
            safety_feedback=safety_feedback,
        )
        req = CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id=run_id,
            node_name=f"copy_brain.reflection.attempt_{attempt + 1}",
            payload={
                "stage": "reflection",
                "fresh_context": True,
                "attempt": attempt + 1,
                "prompt": prompt,
                "measured_count": len(measured_copies),
            },
            output_schema=REFLECTION_OUTPUT_SCHEMA,
            preferred_provider=preferred_provider,
            idempotent=False,
        )
        res = await executor.execute(req, budget)
        data = dict(res.data or {})
        proposed_md = str(data.get("proposed_playbook_md") or "")
        violations = validate_playbook_proposal(proposed_md, config)
        if not violations:
            break
        safety_feedback = violations

    proposed_md = str(data.get("proposed_playbook_md") or "")
    evidence_summary = str(data.get("evidence_summary") or "").strip()
    weight_changes = dict(data.get("weight_changes") or {})
    new_skeletons = [dict(x) for x in (data.get("new_skeleton_candidates") or []) if isinstance(x, dict)]
    diff_md = _compute_unified_diff(current_playbook, proposed_md, ver_before)

    # Safety hard stop: never apply unsafe playbooks even in `auto` mode.
    if violations:
        proposal = EvolutionProposal(
            mode_at_creation=config.evolution_mode,
            status="REJECTED",
            playbook_version_before=ver_before,
            playbook_version_after=ver_before,
            evidence_summary=f"[安全护栏拦截] {'; '.join(violations)}\n{evidence_summary}".strip(),
            playbook_diff_md=diff_md,
            proposed_playbook_md=proposed_md,
            weight_changes={**weight_changes, "_safety_violations": violations},
            new_skeleton_candidates=new_skeletons,
            decision_note="; ".join(violations),
            decided_at=utc_now(),
        )
        await store.save_evolution_proposal(proposal)
        return {
            "triggered": True,
            "applied": False,
            "safety_blocked": True,
            "violations": violations,
            "readiness": readiness,
            "proposal": proposal.model_dump(mode="json"),
        }

    mode = config.evolution_mode
    applied = False

    if mode == "approval":
        proposal = EvolutionProposal(
            mode_at_creation="approval",
            status="PENDING",
            playbook_version_before=ver_before,
            playbook_version_after=ver_before,
            evidence_summary=evidence_summary,
            playbook_diff_md=diff_md,
            proposed_playbook_md=proposed_md,
            weight_changes=weight_changes,
            new_skeleton_candidates=new_skeletons,
        )
    elif mode == "hybrid":
        hybrid_weights = {
            **weight_changes,
            "_weight_changes_auto_ready": True,
            "_auto_applied_weights": True,
        }
        proposal = EvolutionProposal(
            mode_at_creation="hybrid",
            status="PENDING",
            playbook_version_before=ver_before,
            playbook_version_after=ver_before,
            evidence_summary=evidence_summary,
            playbook_diff_md=diff_md,
            proposed_playbook_md=proposed_md,
            weight_changes=hybrid_weights,
            new_skeleton_candidates=new_skeletons,
        )
    else:
        total_samples = int(readiness["total_measured_copies"])
        if total_samples >= config.auto_min_samples:
            ver_after = store.save_playbook_version(proposed_md)
            applied = True
            proposal = EvolutionProposal(
                mode_at_creation="auto",
                status="APPLIED",
                playbook_version_before=ver_before,
                playbook_version_after=ver_after,
                evidence_summary=evidence_summary,
                playbook_diff_md=diff_md,
                proposed_playbook_md=proposed_md,
                weight_changes=weight_changes,
                new_skeleton_candidates=new_skeletons,
                decision_note=f"auto-applied with {total_samples} measured copies",
                decided_at=utc_now(),
            )
        else:
            fallback_note = (
                f"样本量不足自动应用（total_measured_copies={total_samples} < "
                f"auto_min_samples={config.auto_min_samples}），已安全降级为 PENDING 等待人工确认。"
            )
            proposal = EvolutionProposal(
                mode_at_creation="auto",
                status="PENDING",
                playbook_version_before=ver_before,
                playbook_version_after=ver_before,
                evidence_summary=f"[{fallback_note}]\n{evidence_summary}".strip(),
                playbook_diff_md=diff_md,
                proposed_playbook_md=proposed_md,
                weight_changes={**weight_changes, "_auto_fallback_reason": fallback_note},
                new_skeleton_candidates=new_skeletons,
                decision_note=fallback_note,
            )

    await store.save_evolution_proposal(proposal)
    return {
        "triggered": True,
        "applied": applied,
        "safety_blocked": False,
        "violations": [],
        "readiness": readiness,
        "proposal": proposal.model_dump(mode="json"),
    }


async def approve_proposal(
    proposal_id: str,
    store: CopyBrainStore,
    config: CopyBrainConfig,
    *,
    note: str = "",
) -> EvolutionProposal:
    proposal = await store.get_evolution_proposal(proposal_id)
    if proposal is None:
        raise FileNotFoundError(f"EvolutionProposal not found: {proposal_id}")
    if proposal.status in {"REJECTED", "ROLLED_BACK", "APPLIED"}:
        raise ValueError(f"Proposal {proposal_id} cannot be approved from status {proposal.status}")

    violations = validate_playbook_proposal(proposal.proposed_playbook_md, config)
    if violations:
        raise ValueError(f"Proposal {proposal_id} failed safety validation: {'; '.join(violations)}")

    ver_after = store.save_playbook_version(proposal.proposed_playbook_md)
    updated = await store.update_evolution_proposal_status(
        proposal_id,
        "APPLIED",
        playbook_version_after=ver_after,
        decided_at=utc_now(),
        decision_note=note or proposal.decision_note,
    )
    assert updated is not None
    return updated


async def reject_proposal(
    proposal_id: str,
    store: CopyBrainStore,
    *,
    note: str = "",
) -> EvolutionProposal:
    proposal = await store.get_evolution_proposal(proposal_id)
    if proposal is None:
        raise FileNotFoundError(f"EvolutionProposal not found: {proposal_id}")
    if proposal.status in {"APPLIED", "ROLLED_BACK"}:
        raise ValueError(f"Proposal {proposal_id} cannot be rejected from status {proposal.status}")

    updated = await store.update_evolution_proposal_status(
        proposal_id,
        "REJECTED",
        decided_at=utc_now(),
        decision_note=note or proposal.decision_note,
    )
    assert updated is not None
    return updated


async def rollback_proposal(
    proposal_id: str,
    store: CopyBrainStore,
) -> EvolutionProposal:
    proposal = await store.get_evolution_proposal(proposal_id)
    if proposal is None:
        raise FileNotFoundError(f"EvolutionProposal not found: {proposal_id}")

    target_ver = proposal.playbook_version_before
    if target_ver == "v0000":
        pb = store.config.playbook_file
        if pb.exists():
            pb.write_text("", encoding="utf-8")
    else:
        store.rollback_playbook(target_ver)

    updated = await store.update_evolution_proposal_status(
        proposal_id,
        "ROLLED_BACK",
        decided_at=utc_now(),
    )
    assert updated is not None
    return updated
