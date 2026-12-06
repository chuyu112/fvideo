from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from copy_brain.models import (
    CommentProofGrade,
    DurationBucket,
    ReferenceBundle,
    ViralPatternCard,
)
from copy_brain.sources.base import ReferenceSource
from copy_brain.store import CopyBrainStore
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType

VIRAL_PATTERN_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "content_format",
        "duration_bucket",
        "attention_mechanism",
        "narrative_tactic",
        "trust_threshold_device",
        "inquiry_trigger",
        "has_comment_section",
        "comment_proof_grade",
        "unique_inquirer_count",
        "comment_to_like_ratio",
        "comment_geo_signals",
        "comment_voc_questions",
        "comment_cta_compliance",
        "abstract_principles",
    ],
    "properties": {
        "content_format": {"type": "string", "minLength": 1},
        "duration_bucket": {"type": "string", "enum": ["<=15s", "16-30s", "31-60s", ">60s"]},
        "attention_mechanism": {"type": "string", "minLength": 1},
        "narrative_tactic": {"type": "string", "minLength": 1},
        "trust_threshold_device": {"type": "string", "minLength": 1},
        "inquiry_trigger": {"type": "string", "minLength": 1},
        "has_comment_section": {"type": "boolean"},
        "comment_proof_grade": {"type": "string", "enum": ["S", "A", "B", "C", "NONE"]},
        "unique_inquirer_count": {"type": "integer", "minimum": 0},
        "comment_to_like_ratio": {"type": "number", "minimum": 0.0},
        "comment_geo_signals": {"type": "array", "items": {"type": "string"}},
        "comment_voc_questions": {"type": "array", "items": {"type": "string"}},
        "comment_cta_compliance": {"type": "string"},
        "abstract_principles": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
        },
    },
}


def build_deconstruct_prompt(bundle: ReferenceBundle) -> str:
    """Build an open-ended, anti-plagiarism, dual-stage multimodal deconstruction prompt."""
    files_desc = "\n".join(f"- {fp}" for fp in bundle.all_files)
    region_line = bundle.region_hint or "未指定（请结合画面/语言/评论区 IP 属地自行判断）"
    return f"""你是 CopyBrain 多模态拉片拆解器。仅做只读分析，不执行任何 shell 命令或修改文件。

请分析以下参考素材包（目标市场线索：{region_line}）：
{files_desc}

拆解铁律（必须严格遵守）：
1. **开放式拆解（严禁预设固定套路）**：根据素材真实呈现的内容形态与时长如实归纳 `content_format`
   （如口播、故事、纯高端货运镜、对话、图文拆解等）与 `narrative_tactic`，不要强行套用任何预先假设的固定模板。
2. **只提炼抽象机制规律，严禁保留原作者逐字稿**：`abstract_principles` 必须完全剥离原作者品牌名与具体台词，
   只提炼可迁移的获客原理（如何前 3 秒抓停、如何建立低成本信任阈值、如何制造低阻力咨询钩子）。
3. **评论区实证验真（若视频含分屏/末尾滑评论区，或附带评论区截图）**：
   - 仔细核对评论区中带「作者」标识的商家回复，**必须剔除作者回复后**统计真实独立询盘用户数 `unique_inquirer_count`；
   - 计算/估算 `comment_to_like_ratio`（评论数 / 点赞数）；
   - 核对评论者 IP 属地与语种/城市名是否命中目标地区，填入 `comment_geo_signals`；
   - 提取当地真实客户高频问题与原声用词填入 `comment_voc_questions`；
   - 在 `comment_cta_compliance` 说明观众是照口令打字还是直接问价/问地址；
   - 据实评定 `comment_proof_grade`：
     - `S`：高评赞比或大量目标地区 IP 真实留暗号/询盘；
     - `A`：有明确目标地区询盘互动；
     - `B`：点赞多但多为泛互动或非目标地区路人评论；
     - `C`：无有效询盘证据或吐槽/水军为主；
     - `NONE`：无评论区画面或截图。

请严格按 JSON Schema 输出结构化结果。"""


def _normalize_grade(raw: Any) -> CommentProofGrade:
    val = str(raw or "NONE").strip().upper()
    if val in {"S", "A", "B", "C", "NONE"}:
        return val  # type: ignore[return-value]
    return "NONE"


def _normalize_duration_bucket(raw: Any) -> DurationBucket:
    val = str(raw or "16-30s").strip()
    if val in {"<=15s", "16-30s", "31-60s", ">60s"}:
        return val  # type: ignore[return-value]
    return "16-30s"


async def deconstruct_reference_bundle(
    bundle: ReferenceBundle,
    executor: GuardedExecutor,
    store: CopyBrainStore,
    *,
    budget_state: dict[str, Any] | None = None,
) -> ViralPatternCard:
    """
    Idempotently deconstruct a reference bundle into an abstracted ViralPatternCard.
    Zero-token shortcut: if `bundle.file_hash` is already `DONE`, returns the stored card
    without invoking `vision.analyze`.
    """
    existing_ref = await store.get_reference_video(bundle.file_hash)
    if existing_ref and existing_ref.get("status") == "DONE":
        existing_card = await store.get_viral_pattern_by_hash(bundle.file_hash)
        if existing_card is not None:
            return existing_card

    if not bundle.all_files:
        raise ValueError(f"ReferenceBundle {bundle.bundle_id} contains no input files")

    await store.upsert_reference_video(bundle, "ANALYZING")
    prompt = build_deconstruct_prompt(bundle)
    req = CapabilityRequest(
        capability=CapabilityType.VISION_ANALYZE,
        run_id=f"cb_deconstruct_{bundle.file_hash[:12]}",
        node_name="copy_brain.deconstruct",
        payload={
            "prompt": prompt,
            "bundle_id": bundle.bundle_id,
            "region_hint": bundle.region_hint,
            "file_hash": bundle.file_hash,
        },
        input_files=bundle.all_files,
        output_schema=VIRAL_PATTERN_OUTPUT_SCHEMA,
        idempotent=True,
    )

    try:
        res = await executor.execute(req, budget_state if budget_state is not None else {})
        data = res.data or {}
        card = ViralPatternCard(
            file_hash=bundle.file_hash,
            region_hint=bundle.region_hint,
            content_format=str(data.get("content_format") or "freeform"),
            duration_bucket=_normalize_duration_bucket(data.get("duration_bucket")),
            attention_mechanism=str(data.get("attention_mechanism") or ""),
            narrative_tactic=str(data.get("narrative_tactic") or ""),
            trust_threshold_device=str(data.get("trust_threshold_device") or ""),
            inquiry_trigger=str(data.get("inquiry_trigger") or ""),
            has_comment_section=bool(data.get("has_comment_section", False)),
            comment_proof_grade=_normalize_grade(data.get("comment_proof_grade")),
            unique_inquirer_count=max(0, int(data.get("unique_inquirer_count") or 0)),
            comment_to_like_ratio=max(0.0, float(data.get("comment_to_like_ratio") or 0.0)),
            comment_geo_signals=[str(x) for x in (data.get("comment_geo_signals") or [])],
            comment_voc_questions=[str(x) for x in (data.get("comment_voc_questions") or [])],
            comment_cta_compliance=str(data.get("comment_cta_compliance") or ""),
            abstract_principles=[str(x) for x in (data.get("abstract_principles") or [])],
        )
        await store.save_viral_pattern(card)
        await store.upsert_reference_video(bundle, "DONE")
        return card
    except Exception as exc:
        await store.upsert_reference_video(bundle, "FAILED", error_message=str(exc))
        raise


async def scan_and_deconstruct_all(
    sources: Sequence[ReferenceSource],
    executor: GuardedExecutor,
    store: CopyBrainStore,
    *,
    budget_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Zero-token discovery across all configured sources; invokes `vision.analyze`
    only for unseen or non-DONE bundle hashes.
    """
    discovered_by_hash: dict[str, ReferenceBundle] = {}
    source_errors: list[dict[str, str]] = []
    for src in sources:
        try:
            bundles = await src.discover()
        except Exception as exc:
            source_errors.append({"source": getattr(src, "source_type", type(src).__name__), "error": str(exc)})
            continue
        for b in bundles:
            discovered_by_hash.setdefault(b.file_hash, b)

    skipped_cached = 0
    deconstructed = 0
    failed = 0
    patterns: list[ViralPatternCard] = []
    errors: list[dict[str, str]] = list(source_errors)

    for file_hash, bundle in discovered_by_hash.items():
        existing_ref = await store.get_reference_video(file_hash)
        if existing_ref and existing_ref.get("status") == "DONE":
            existing_card = await store.get_viral_pattern_by_hash(file_hash)
            if existing_card is not None:
                skipped_cached += 1
                patterns.append(existing_card)
                continue
        try:
            card = await deconstruct_reference_bundle(
                bundle,
                executor,
                store,
                budget_state=budget_state,
            )
            deconstructed += 1
            patterns.append(card)
        except Exception as exc:
            failed += 1
            errors.append({"bundle_id": bundle.bundle_id, "file_hash": file_hash, "error": str(exc)})

    return {
        "discovered": len(discovered_by_hash),
        "skipped_cached": skipped_cached,
        "deconstructed": deconstructed,
        "failed": failed,
        "patterns": [p.model_dump(mode="json") for p in patterns],
        "errors": errors,
    }
