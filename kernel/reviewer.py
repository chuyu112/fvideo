from __future__ import annotations

from typing import Any

from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType, ReviewVerdict

REVIEW_SCHEMA = ReviewVerdict.model_json_schema()


class IndependentReviewer:
    """
    严格遵守 Harness Layer 3：
    绝不复用生成者上下文，强制发起全新隔离请求，按量表产出阻塞缺陷。
    """

    def __init__(self, executor: GuardedExecutor) -> None:
        self.executor = executor

    async def review(
        self,
        *,
        run_id: str,
        node_name: str,
        task_goal: str,
        acceptance_criteria: list[str],
        artifact_files: list[str],
        evidence_summary: dict[str, Any],
        budget_state: dict[str, Any],
        preferred_provider: str | None = None,
    ) -> ReviewVerdict:
        prompt = (
            "你是独立质检评审员。你未参与产物生成，禁止为上游结果辩护，也禁止静默修补缺陷。\n"
            f"原始目标：{task_goal}\n"
            f"验收标准：{acceptance_criteria}\n"
            f"上游证据摘要：{evidence_summary}\n"
            "请逐条核对验收标准并严格按 JSON Schema 返回评审结论。"
        )
        cap = CapabilityType.VISION_ANALYZE if artifact_files else CapabilityType.LLM_STRUCTURED
        req = CapabilityRequest(
            capability=cap,
            run_id=run_id,
            node_name=f"{node_name}.review",
            payload={"prompt": prompt, "fresh_context": True},
            input_files=artifact_files,
            output_schema=REVIEW_SCHEMA,
            preferred_provider=preferred_provider,
            idempotent=False,
        )
        res = await self.executor.execute(req, budget_state)
        return ReviewVerdict.model_validate(res.data)
