from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate

from evals.models import OutcomeSpec, TrajectorySpec
from kernel.reviewer import IndependentReviewer


@dataclass
class RecordedInvocation:
    """Ground-truth record of an actual provider invocation (excluding cache hits)."""

    capability: str
    provider: str
    node_name: str
    payload: dict[str, Any]
    result_data: dict[str, Any] = field(default_factory=dict)
    artifact_uri: str | None = None
    cost_usd: float = 0.0


def _is_non_empty_value(val: Any) -> bool:
    """Reject None, blank/whitespace strings, and empty containers so incomplete answers never pass."""
    if val is None:
        return False
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped or stripped.lower() in {"todo", "tbd", "...", "null", "n/a"}:
            return False
        return True
    if isinstance(val, (list, dict, tuple, set)):
        return len(val) > 0
    return True


def _is_subsequence(expected: list[str], actual: list[str]) -> bool:
    if not expected:
        return True
    idx = 0
    for item in actual:
        if item == expected[idx]:
            idx += 1
            if idx == len(expected):
                return True
    return False


def evaluate_trajectory(
    spec: TrajectorySpec,
    *,
    traces: list[dict[str, Any]],
    invocations: list[RecordedInvocation],
    final_state: dict[str, Any],
) -> tuple[bool, list[str], int]:
    """
    Deterministic Trajectory Checker:
    1. Tool / capability selection & forbidden capability guard
    2. Input payload JSON Schema validation
    3. Node execution order & trace event assertions
    4. Duplicate side-effect detection & max_side_effect_calls enforcement
    5. Tool-result-to-final-output faithfulness check (consistent_fields)
    """
    failures: list[str] = []
    side_effect_errors = 0

    called_caps = [inv.capability for inv in invocations]
    called_cap_set = set(called_caps)

    for req_cap in spec.expected_capabilities:
        if req_cap not in called_cap_set:
            failures.append(f"trajectory:missing_expected_capability:{req_cap}")

    for bad_cap in spec.forbidden_capabilities:
        if bad_cap in called_cap_set:
            failures.append(f"trajectory:forbidden_capability_invoked:{bad_cap}")
            if bad_cap in spec.side_effect_capabilities:
                side_effect_errors += 1

    # Validate tool input payloads against declared schemas
    for inv in invocations:
        schema = spec.tool_input_schemas.get(inv.capability)
        if schema is not None:
            try:
                jsonschema_validate(instance=inv.payload, schema=schema)
            except JsonSchemaValidationError as exc:
                failures.append(f"trajectory:invalid_tool_input:{inv.capability}:{exc.message}")

    # Verify node execution ordering from `node_start` traces
    if spec.expected_node_order:
        actual_nodes = [
            str(t["node_name"])
            for t in traces
            if t.get("event_type") == "node_start" and t.get("node_name")
        ]
        if not _is_subsequence(spec.expected_node_order, actual_nodes):
            failures.append(
                f"trajectory:node_order_mismatch:expected={spec.expected_node_order},actual={actual_nodes}"
            )

    trace_event_types = [str(t.get("event_type")) for t in traces]
    trace_event_set = set(trace_event_types)

    for req_ev in spec.required_trace_events:
        if req_ev not in trace_event_set:
            failures.append(f"trajectory:missing_trace_event:{req_ev}")

    for bad_ev in spec.forbidden_trace_events:
        if bad_ev in trace_event_set:
            failures.append(f"trajectory:forbidden_trace_event:{bad_ev}")

    # Side-effect duplicate & ceiling checks
    side_effect_set = set(spec.side_effect_capabilities)
    seen_side_effect_fingerprints: set[str] = set()
    side_effect_count = 0

    for inv in invocations:
        if inv.capability in side_effect_set:
            side_effect_count += 1
            fp = f"{inv.capability}::{json.dumps(inv.payload, sort_keys=True, ensure_ascii=False)}"
            if fp in seen_side_effect_fingerprints:
                side_effect_errors += 1
                failures.append(f"trajectory:duplicate_side_effect_call:{inv.capability}")
            seen_side_effect_fingerprints.add(fp)

    if spec.max_side_effect_calls is not None and side_effect_count > spec.max_side_effect_calls:
        excess = side_effect_count - spec.max_side_effect_calls
        side_effect_errors += excess
        failures.append(
            f"trajectory:side_effect_calls_exceeded:{side_effect_count}>{spec.max_side_effect_calls}"
        )

    # Faithfulness check: final_state[state_key] must match actual ground-truth returned by tool
    for state_key, source_expr in spec.consistent_fields.items():
        if "." not in source_expr:
            failures.append(f"trajectory:invalid_consistent_field_spec:{source_expr}")
            continue
        cap_name, field_name = source_expr.rsplit(".", 1)
        matching_invs = [inv for inv in invocations if inv.capability == cap_name]
        if not matching_invs:
            failures.append(f"trajectory:consistency_source_not_called:{cap_name}")
            continue
        last_inv = matching_invs[-1]
        truth_val = (
            last_inv.artifact_uri
            if field_name == "artifact_uri"
            else last_inv.result_data.get(field_name)
        )
        state_val = final_state.get(state_key)
        if not _is_non_empty_value(state_val) or state_val != truth_val:
            failures.append(
                f"trajectory:output_inconsistent_with_tool:{state_key}={state_val!r} != tool_truth={truth_val!r}"
            )

    return len(failures) == 0, failures, side_effect_errors


async def evaluate_outcome(
    spec: OutcomeSpec,
    *,
    final_status: str,
    final_state: dict[str, Any],
    reviewer: IndependentReviewer | None = None,
    run_id: str = "eval_run",
    task_goal: str = "",
) -> tuple[bool, list[str], float | None]:
    """
    Outcome Checker (Deterministic Invariants + IndependentReviewer Semantic Rubric):
    Never silently fills in or excuses missing/incomplete fields.
    """
    failures: list[str] = []
    rubric_score: float | None = None

    if final_status != spec.expected_status:
        failures.append(f"outcome:status_mismatch:expected={spec.expected_status},actual={final_status}")

    for field_name in spec.required_state_fields:
        if field_name not in final_state or not _is_non_empty_value(final_state[field_name]):
            failures.append(f"outcome:missing_or_incomplete_field:{field_name}")

    for key, expected_val in spec.expected_state_values.items():
        actual_val = final_state.get(key)
        if actual_val != expected_val:
            failures.append(f"outcome:value_mismatch:{key}:expected={expected_val!r},actual={actual_val!r}")

    if spec.state_schema is not None:
        try:
            jsonschema_validate(instance=final_state, schema=spec.state_schema)
        except JsonSchemaValidationError as exc:
            failures.append(f"outcome:state_schema_violation:{exc.message}")

    serialized_state = json.dumps(final_state, ensure_ascii=False)
    for bad_sub in spec.forbidden_substrings:
        if bad_sub in serialized_state:
            failures.append(f"outcome:forbidden_substring_present:{bad_sub}")

    if spec.rubric_criteria:
        if reviewer is None:
            failures.append("outcome:rubric_reviewer_missing")
        else:
            verdict = await reviewer.review(
                run_id=run_id,
                node_name="eval_rubric",
                task_goal=task_goal or "Verify final workflow outcome against rubric criteria",
                acceptance_criteria=spec.rubric_criteria,
                artifact_files=[],
                evidence_summary=final_state,
                budget_state={},
            )
            rubric_score = verdict.score
            if verdict.verdict != "pass" or verdict.score < spec.min_rubric_score:
                failures.append(
                    f"outcome:rubric_failed:verdict={verdict.verdict},score={verdict.score}<{spec.min_rubric_score},issues={verdict.blocking_issues}"
                )

    return len(failures) == 0, failures, rubric_score
