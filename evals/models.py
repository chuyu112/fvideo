from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

DEFAULT_SIDE_EFFECT_CAPABILITIES = [
    "image.generate",
    "video.generate",
    "audio.generate",
    "audio.dub",
]


class TrajectorySpec(BaseModel):
    expected_capabilities: list[str] = Field(default_factory=list)
    forbidden_capabilities: list[str] = Field(default_factory=list)
    expected_node_order: list[str] = Field(default_factory=list)
    required_trace_events: list[str] = Field(default_factory=list)
    forbidden_trace_events: list[str] = Field(default_factory=list)
    tool_input_schemas: dict[str, dict[str, Any]] = Field(default_factory=dict)
    side_effect_capabilities: list[str] = Field(default_factory=lambda: list(DEFAULT_SIDE_EFFECT_CAPABILITIES))
    max_side_effect_calls: int | None = None
    consistent_fields: dict[str, str] = Field(default_factory=dict)


class OutcomeSpec(BaseModel):
    expected_status: str = "DONE"
    required_state_fields: list[str] = Field(default_factory=list)
    expected_state_values: dict[str, Any] = Field(default_factory=dict)
    state_schema: dict[str, Any] | None = None
    forbidden_substrings: list[str] = Field(default_factory=list)
    rubric_criteria: list[str] = Field(default_factory=list)
    min_rubric_score: float = 8.0


class EvalCase(BaseModel):
    case_id: str
    description: str
    scenario: str
    critical: bool = False
    initial_state: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    trajectory: TrajectorySpec = Field(default_factory=TrajectorySpec)
    outcome: OutcomeSpec = Field(default_factory=OutcomeSpec)


class ReleaseGateThresholds(BaseModel):
    min_critical_pass_rate: float = 1.0
    min_overall_pass_rate: float = 1.0
    max_side_effect_errors: int = 0
    max_p95_latency_ms: float = 5000.0
    max_mean_cost_usd: float = 1.0


class EvalTrialResult(BaseModel):
    case_id: str
    trial_index: int
    passed: bool
    outcome_passed: bool
    trajectory_passed: bool
    rubric_score: float | None = None
    latency_ms: float
    cost_usd: float
    side_effect_errors: int = 0
    failures: list[str] = Field(default_factory=list)


class EvalCaseSummary(BaseModel):
    case_id: str
    description: str
    critical: bool
    trials: int
    passed_trials: int
    pass_rate: float
    mean_latency_ms: float
    mean_cost_usd: float
    side_effect_errors: int
    failure_reasons: list[str] = Field(default_factory=list)


class EvalSuiteReport(BaseModel):
    total_cases: int
    trials_per_case: int
    total_trials: int
    critical_cases_pass_rate: float
    overall_pass_rate: float
    side_effect_errors: int
    p95_latency_ms: float
    mean_cost_usd: float
    gate_passed: bool
    gate_failures: list[str] = Field(default_factory=list)
    cases: list[EvalCaseSummary] = Field(default_factory=list)
