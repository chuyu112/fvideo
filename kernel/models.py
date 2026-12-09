from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    POLLING = "POLLING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    DONE = "DONE"
    ESCALATED = "ESCALATED"
    CANCELLED = "CANCELLED"


class CapabilityType(StrEnum):
    LLM_CHAT = "llm.chat"
    LLM_STRUCTURED = "llm.structured"
    VISION_ANALYZE = "vision.analyze"
    IMAGE_GENERATE = "image.generate"
    VIDEO_GENERATE = "video.generate"
    AUDIO_GENERATE = "audio.generate"
    AUDIO_DUB = "audio.dub"
    AUDIO_SEPARATE = "audio.separate"
    MEDIA_PROCESS = "media.process"


class CanonicalMessage(BaseModel):
    """厂商无关的标准化消息结构，保证跨模型切换零上下文丢失。"""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    artifacts: list[str] = Field(default_factory=list)
    provider_used: str | None = None
    created_at: str = Field(default_factory=utc_now)


class CapabilityRequest(BaseModel):
    capability: CapabilityType
    run_id: str
    node_name: str
    payload: dict[str, Any]
    input_files: list[str] = Field(default_factory=list)
    output_schema: dict[str, Any] | None = None
    preferred_provider: str | None = None  # 允许显式覆写默认路由
    allow_fallback: bool = True  # False 时仅调用 preferred_provider，失败直接报错不自动切换其他插件
    idempotent: bool = True
    cache_key_payload: dict[str, Any] | None = None  # 若提供则优先用于计算幂等缓存键（排除临时路径/可变上传缓存）
    artifact_path_field: str | None = None  # 缓存命中时需校验磁盘文件非空的字段名
    quota_bucket: str | None = None  # 如 "hero_video_shots"
    quota_cost: int = 1
    timeout_sec: int = 300


class CapabilityResult(BaseModel):
    status: Literal["completed", "pending_poll", "failed"] = "completed"
    provider: str
    data: dict[str, Any] = Field(default_factory=dict)
    artifact_uri: str | None = None
    external_task_id: str | None = None  # 异步生视频/生图任务 ID
    poll_after_sec: int = 10
    cost_usd: float = 0.0
    usage: dict[str, Any] = Field(default_factory=dict)
    cached: bool = False


class ReviewVerdict(BaseModel):
    """独立质检器（Independent Reviewer）强制输出契约。"""

    verdict: Literal["pass", "fail", "uncertain"]
    score: float = Field(ge=0.0, le=10.0)
    blocking_issues: list[str] = Field(default_factory=list)
    non_blocking_issues: list[str] = Field(default_factory=list)
    evidence_checked: list[str] = Field(default_factory=list)
    recommended_next_step: Literal["accept", "revise", "human_review"]


class NodeOutcome(BaseModel):
    next_node: str | None = None
    pause_for_approval: bool = False
    approval_reason: str = ""
    approval_payload: dict[str, Any] = Field(default_factory=dict)
    pending_poll: bool = False
    poll_meta: dict[str, Any] = Field(default_factory=dict)
