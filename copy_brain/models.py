from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from kernel.models import utc_now

CommentProofGrade = Literal["S", "A", "B", "C", "NONE"]
DurationBucket = Literal["<=15s", "16-30s", "31-60s", ">60s"]
ArchetypeFlag = Literal["viral_winner", "super_converter", "empty_views", "underperformer"]
ReferenceStatus = Literal["NEW", "ANALYZING", "DONE", "FAILED"]
ProposalStatus = Literal["PENDING", "APPROVED", "REJECTED", "APPLIED", "ROLLED_BACK"]


class ReferenceBundle(BaseModel):
    """Normalized reference input bundle (single video, split-screen, or video + comment screenshots)."""

    bundle_id: str
    file_hash: str
    source_type: Literal["local", "gdrive"] = "local"
    source_uri: str
    video_path: str | None = None
    comment_screenshots: list[str] = Field(default_factory=list)
    region_hint: str = ""
    duration_sec: float | None = None

    @property
    def all_files(self) -> list[str]:
        files: list[str] = []
        if self.video_path:
            files.append(self.video_path)
        files.extend(self.comment_screenshots)
        return files


class ViralPatternCard(BaseModel):
    """Abstracted deconstruction card with comment-section empirical proof (no verbatim scripts)."""

    pattern_id: str = Field(default_factory=lambda: f"pat_{uuid.uuid4().hex[:12]}")
    file_hash: str
    region_hint: str = ""
    content_format: str
    duration_bucket: DurationBucket = "16-30s"
    attention_mechanism: str
    narrative_tactic: str
    trust_threshold_device: str
    inquiry_trigger: str
    has_comment_section: bool = False
    comment_proof_grade: CommentProofGrade = "NONE"
    unique_inquirer_count: int = Field(default=0, ge=0)
    comment_to_like_ratio: float = Field(default=0.0, ge=0.0)
    comment_geo_signals: list[str] = Field(default_factory=list)
    comment_voc_questions: list[str] = Field(default_factory=list)
    comment_cta_compliance: str = ""
    abstract_principles: list[str] = Field(default_factory=list)
    times_used: int = Field(default=0, ge=0)
    avg_lead_score: float = 0.0
    created_at: str = Field(default_factory=utc_now)


class CopyRecord(BaseModel):
    """Generated or registered copywriting record with hypothesis & lineage tracking."""

    copy_id: str = Field(default_factory=lambda: f"copy_{uuid.uuid4().hex[:12]}")
    region: str
    platform_target: str = "tiktok"
    goal: str = "lead_acquisition"
    content_format: str = "freeform"
    title: str
    copywriting: str
    structure_beats: list[Any] = Field(default_factory=list)
    duration_sec: float = Field(default=30.0, gt=0)
    hypothesis: str
    explore_mode: bool = False
    lineage: dict[str, Any] = Field(default_factory=dict)
    fvideo_run_id: str | None = None
    fvideo_job_id: str | None = None
    created_at: str = Field(default_factory=utc_now)


class CopyMetricsInput(BaseModel):
    """Observed distribution & lead-acquisition metrics for a published copy."""

    copy_id: str
    platform: str = "tiktok"
    region: str = ""
    published_at: str | None = None
    recorded_at: str = Field(default_factory=utc_now)
    leads: int | None = Field(default=None, ge=0)
    qualified_comments: int = Field(default=0, ge=0)
    views: int = Field(default=0, ge=0)
    watch_3s_rate: float = Field(default=0.0, ge=0.0)
    completion_rate: float = Field(default=0.0, ge=0.0)
    avg_watch_sec: float = Field(default=0.0, ge=0.0)
    likes: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    saves: int = Field(default=0, ge=0)
    shares: int = Field(default=0, ge=0)
    source: Literal["ui", "csv", "sheets"] = "ui"
    raw_json: dict[str, Any] = Field(default_factory=dict)


class AttributionScore(BaseModel):
    """Deterministic cohort-normalized attribution score and 4-quadrant archetype."""

    copy_id: str
    cohort_key: str
    lead_efficiency_score: float
    traffic_scale_score: float
    engagement_fuel_score: float
    composite_score: float
    archetype_flag: ArchetypeFlag
    leads_per_1k_views: float = 0.0
    sample_size: int = Field(default=1, ge=1)
    computed_at: str = Field(default_factory=utc_now)


class EvolutionProposal(BaseModel):
    """Self-evolution proposal comparing copy hypotheses against observed attribution data."""

    proposal_id: str = Field(default_factory=lambda: f"prop_{uuid.uuid4().hex[:12]}")
    mode_at_creation: Literal["approval", "hybrid", "auto"] = "approval"
    status: ProposalStatus = "PENDING"
    playbook_version_before: str
    playbook_version_after: str
    evidence_summary: str
    playbook_diff_md: str
    proposed_playbook_md: str = ""
    weight_changes: dict[str, Any] = Field(default_factory=dict)
    new_skeleton_candidates: list[dict[str, Any]] = Field(default_factory=list)
    decision_note: str = ""
    created_at: str = Field(default_factory=utc_now)
    decided_at: str | None = None
