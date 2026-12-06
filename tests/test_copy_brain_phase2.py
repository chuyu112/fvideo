from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from copy_brain.attribution import recompute_all_attributions
from copy_brain.config import CopyBrainConfig
from copy_brain.models import CopyMetricsInput, CopyRecord, ViralPatternCard
from copy_brain.reflection import (
    approve_proposal,
    check_reflection_readiness,
    reject_proposal,
    rollback_proposal,
    run_reflection,
    validate_playbook_proposal,
)
from copy_brain.scheduler import CopyBrainScheduler
from copy_brain.sources import LocalFolderSource
from copy_brain.store import CopyBrainStore
from copy_brain.writer_agent import CopyBrainWriterAgent
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from server.app import create_control_plane_app
from transports.base import BaseProvider


class ScriptedLLMProvider(BaseProvider):
    """Deterministic mock `llm.structured` provider driven by a handler callback."""

    def __init__(
        self,
        handler: Callable[[CapabilityRequest], dict[str, Any]],
        name: str = "mock.llm.structured",
    ) -> None:
        self.name = name
        self.handler = handler
        self.calls: list[CapabilityRequest] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls.append(req)
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data=self.handler(req),
            cost_usd=0.005,
        )


class MockVisionProvider(BaseProvider):
    def __init__(self, name: str = "mock.vision") -> None:
        self.name = name
        self.calls: list[CapabilityRequest] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls.append(req)
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "content_format": "15s_visual_hook",
                "duration_bucket": "<=15s",
                "attention_mechanism": "自然光开窗近景对比",
                "narrative_tactic": "零口播纯字幕对比展示",
                "trust_threshold_device": "自然光实拍细节",
                "inquiry_trigger": "评论留城市领现货画册",
                "has_comment_section": True,
                "comment_proof_grade": "S",
                "unique_inquirer_count": 12,
                "comment_to_like_ratio": 0.35,
                "comment_geo_signals": ["新加坡", "简体中文"],
                "comment_voc_questions": ["新加坡门市在哪里？"],
                "comment_cta_compliance": "用户直接留城市问地址",
                "abstract_principles": ["用高质感实物细节制造第一眼停滑"],
            },
            cost_usd=0.01,
        )


def _make_config(tmp_path: Path, **overrides: Any) -> CopyBrainConfig:
    cfg = CopyBrainConfig(
        db_path=tmp_path / "data" / "copy_brain.db",
        workspace_dir=tmp_path / "ws_copy_brain",
        **overrides,
    )
    cfg.ensure_dirs()
    return cfg


async def _make_executor(
    tmp_path: Path,
    llm_handler: Callable[[CapabilityRequest], dict[str, Any]],
    *,
    vision_provider: BaseProvider | None = None,
) -> tuple[GuardedExecutor, ScriptedLLMProvider]:
    kernel_store = StateStore(db_path=tmp_path / "data" / "platform.db")
    await kernel_store.init()
    router = CapabilityRouter(registry_path=tmp_path / "missing_registry.yaml")
    llm_prov = ScriptedLLMProvider(llm_handler)
    router.register_provider("mock.llm.structured", llm_prov, max_concurrency=10)
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.llm.structured"])
    if vision_provider is not None:
        router.register_provider("mock.vision", vision_provider, max_concurrency=5)
        router.update_route_hot(CapabilityType.VISION_ANALYZE.value, ["mock.vision"])
    return GuardedExecutor(kernel_store, router), llm_prov


# =============================================================================
# 1. WriterAgent: Autonomous Tool Loop, Open Formats, Usage Tracking
# =============================================================================
async def test_writer_agent_tool_loop_open_formats_and_pattern_usage(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, skeletons_path=tmp_path / "missing_skeletons.json")
    store = CopyBrainStore(cfg)
    await store.init()
    v1 = store.save_playbook_version("# Seed Playbook\n拾花集珠宝前端获客第一性原理。")
    assert v1 == "v0001"

    pat = ViralPatternCard(
        pattern_id="pat_sg_01",
        file_hash="hash_sg_01",
        region_hint="新加坡",
        content_format="60s_story",
        duration_bucket="31-60s",
        attention_mechanism="反常识预算对比",
        narrative_tactic="客户真实困惑拆解",
        trust_threshold_device="线下展厅实拍",
        inquiry_trigger="留言区留加一领本地画册",
        has_comment_section=True,
        comment_proof_grade="S",
        unique_inquirer_count=20,
        comment_voc_questions=["新加坡乌节路附近能看货吗？"],
        abstract_principles=["不长篇大论科普，只留低阻力看款理由"],
    )
    await store.save_viral_pattern(pat)

    old_copy = CopyRecord(
        copy_id="copy_prev_01",
        region="新加坡",
        platform_target="tiktok",
        content_format="15s_visual",
        title="旧爆款测试",
        copywriting="拾花集珠宝缅甸源头翡翠实拍，想看同款画册评论区留加一。",
        duration_sec=15.0,
        hypothesis="纯视觉特写能快速抓停",
        lineage={"tactic_id": "freeform", "inquiry_trigger": "留加一"},
    )
    await store.save_copy(old_copy)
    await store.add_metrics(
        CopyMetricsInput(
            copy_id="copy_prev_01",
            platform="tiktok",
            region="新加坡",
            leads=8,
            qualified_comments=10,
            views=12000,
            watch_3s_rate=0.45,
            completion_rate=0.30,
        )
    )
    await recompute_all_attributions(store)

    tool_sequence = [
        ("read_playbook_and_guardrails", {}),
        ("query_attribution_leaderboard", {"region": "新加坡", "platform": "tiktok"}),
        ("search_viral_patterns", {"region": "新加坡", "unused_first": True}),
        ("get_recent_copies", {"region": "新加坡"}),
        ("browse_strategy_seeds", {}),
    ]

    def handler(req: CapabilityRequest) -> dict[str, Any]:
        stage = req.payload.get("stage")
        if stage == "writer_decision":
            turn = int(req.payload["turn"])
            if turn <= len(tool_sequence):
                tool_name, args = tool_sequence[turn - 1]
                return {
                    "action": "call_tool",
                    "tool": tool_name,
                    "args": args,
                    "thought": f"Inspect {tool_name}",
                }
            return {
                "action": "finalize_drafts",
                "thought": "Ready with diverse formats (15s visual + 60s story + freeform)",
                "drafts": [
                    {
                        "title": "十五秒纯实物视觉钩子",
                        "copywriting": "自然光下看看这抹飘花，拾花集珠宝缅甸源头翡翠直发新加坡，想看现货画册留个加一。",
                        "content_format": "15s_visual",
                        "duration_sec": 15.0,
                        "structure_beats": ["3s自然光特写", "12s低阻力画册钩子"],
                        "hypothesis": "十五秒高密度视觉冲击适合直接过滤看货客户",
                        "explore_mode": True,
                        "lineage": {
                            "tactic_id": "freeform",
                            "inspired_by_pattern_ids": ["pat_sg_01"],
                            "inquiry_trigger": "留加一看画册",
                        },
                    },
                    {
                        "title": "六十秒新加坡老客故事",
                        "copywriting": (
                            "上个月在新加坡做设计的朋友找我挑生日礼，跑了几家商场总觉得溢价高。"
                            "后来直接看拾花集珠宝的源头翡翠实拍，自己挑得明明白白，"
                            "你也想看不同预算怎么选，评论区留个城市我发画册。"
                        ),
                        "content_format": "60s_story",
                        "duration_sec": 60.0,
                        "structure_beats": ["背景故事", "预算反差", "留城市领画册"],
                        "hypothesis": "六十秒故事能承接高客单犹豫人群并引导留城市",
                        "explore_mode": False,
                        "lineage": {
                            "tactic_id": "story_contrast",
                            "inspired_by_pattern_ids": ["pat_sg_01"],
                            "inquiry_trigger": "留城市领画册",
                        },
                    },
                ],
            }
        if stage == "independent_review":
            assert req.payload.get("fresh_context") is True
            assert "tool_trace" not in req.payload
            return {
                "verdict": "pass",
                "score": 8.8,
                "blocking_issues": [],
                "non_blocking_issues": [],
                "evidence_checked": ["前3秒停滑强", "CTA低阻力"],
                "recommended_next_step": "accept",
            }
        raise AssertionError(f"Unexpected stage: {stage}")

    executor, _ = await _make_executor(tmp_path, handler)
    agent = CopyBrainWriterAgent(store, executor, cfg)
    res = await agent.generate_copies(region="新加坡", platform="tiktok", count=2)

    assert len(res["tool_trace"]) == 5
    assert [t["tool"] for t in res["tool_trace"]] == [x[0] for x in tool_sequence]
    # Check browse_strategy_seeds gracefully handled missing file & kept freeform equal
    seeds_res = res["tool_trace"][4]["result"]
    assert seeds_res["available"] is False
    assert seeds_res["freeform_allowed"] is True
    # Check leaderboard explore_ratio >= 0.25
    assert res["tool_trace"][1]["result"]["strategy_weights"]["explore_ratio"] >= 0.25

    assert res["playbook_version"] == "v0001"
    assert len(res["copies"]) == 2
    formats = {c["content_format"] for c in res["copies"]}
    durations = {c["duration_sec"] for c in res["copies"]}
    assert formats == {"15s_visual", "60s_story"}
    assert durations == {15.0, 60.0}
    assert all(c["lineage"]["playbook_version"] == "v0001" for c in res["copies"])

    updated_pat = await store.get_viral_pattern_by_hash("hash_sg_01")
    assert updated_pat is not None
    assert updated_pat.times_used == 1


# =============================================================================
# 2. WriterAgent: Forced Finalize, Guardrail & Reviewer Bounded Retries (<= 2)
# =============================================================================
async def test_writer_agent_forced_finalize_and_bounded_revisions(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, max_writer_tool_turns=2, max_revision_rounds=2)
    store = CopyBrainStore(cfg)
    await store.init()
    store.save_playbook_version("# Seed\n拾花集珠宝。")

    review_attempts: dict[str, int] = {}

    def handler(req: CapabilityRequest) -> dict[str, Any]:
        stage = req.payload.get("stage")
        if stage == "writer_decision":
            # Never calls finalize_drafts within max_writer_tool_turns=2 -> forces finalize call
            return {
                "action": "call_tool",
                "tool": "read_playbook_and_guardrails",
                "args": {},
                "thought": "Keep reading",
            }
        if stage == "writer_force_finalize":
            return {
                "action": "finalize_drafts",
                "drafts": [
                    {
                        # Draft 0: fails guardrail (Arabic digit + 和田玉), succeeds on revision 1
                        "title": "违规待修稿",
                        "copywriting": "花3分钟对比和田玉和拾花集珠宝源头翡翠。",
                        "content_format": "freeform",
                        "duration_sec": 22.0,
                        "hypothesis": "测试合规自修",
                        "explore_mode": True,
                        "lineage": {"tactic_id": "freeform"},
                    },
                    {
                        # Draft 1: passes guardrail, fails Independent Reviewer twice -> max 2 revisions, rejected
                        "title": "顽固低质稿",
                        "copywriting": "拾花集珠宝缅甸源头翡翠很不错，欢迎了解。",
                        "content_format": "freeform",
                        "duration_sec": 20.0,
                        "hypothesis": "测试评审有界重试",
                        "explore_mode": False,
                        "lineage": {"tactic_id": "freeform"},
                    },
                ],
            }
        if stage == "independent_review":
            title = req.payload["draft"]["title"]
            review_attempts[title] = review_attempts.get(title, 0) + 1
            if title == "违规待修稿" or title == "合规修复稿":
                return {
                    "verdict": "pass",
                    "score": 8.4,
                    "blocking_issues": [],
                    "non_blocking_issues": [],
                    "evidence_checked": ["已合规"],
                    "recommended_next_step": "accept",
                }
            # Always fail Draft 1 to verify bounded <= 2 revision cap
            return {
                "verdict": "fail",
                "score": 3.5,
                "blocking_issues": ["前3秒无停滑钩子且无低阻力联系理由"],
                "non_blocking_issues": [],
                "evidence_checked": ["平铺直叙"],
                "recommended_next_step": "revise",
            }
        if stage == "writer_revise":
            title = req.payload["draft"]["title"]
            if title == "违规待修稿":
                return {
                    "draft": {
                        "title": "合规修复稿",
                        "copywriting": "花三分钟看看这抹自然光绿意，拾花集珠宝缅甸源头翡翠，想看同款画册留个加一。",
                        "content_format": "freeform",
                        "duration_sec": 22.0,
                        "hypothesis": "修复数字和混称玉后正常获客",
                        "explore_mode": True,
                        "lineage": {"tactic_id": "freeform"},
                    }
                }
            return {
                "draft": {
                    "title": title,
                    "copywriting": "拾花集珠宝缅甸源头翡翠真不错，来看看吧。",
                    "content_format": "freeform",
                    "duration_sec": 20.0,
                    "hypothesis": "仍旧没有钩子",
                    "explore_mode": False,
                    "lineage": {"tactic_id": "freeform"},
                }
            }
        raise AssertionError(f"Unexpected stage: {stage}")

    executor, llm_prov = await _make_executor(tmp_path, handler)
    agent = CopyBrainWriterAgent(store, executor, cfg)
    res = await agent.generate_copies(region="马来西亚", count=2)

    stages = [c.payload.get("stage") for c in llm_prov.calls]
    assert "writer_force_finalize" in stages
    assert len(res["copies"]) == 1
    assert res["copies"][0]["title"] == "合规修复稿"
    assert len(res["rejected_drafts"]) == 1
    assert res["rejected_drafts"][0]["revision_rounds_used"] == 2

    rev_by_title = {item["title"]: item for item in res["review_summary"]}
    assert rev_by_title["合规修复稿"]["approved"] is True
    assert rev_by_title["合规修复稿"]["revision_rounds_used"] == 1
    assert rev_by_title["顽固低质稿"]["approved"] is False
    assert rev_by_title["顽固低质稿"]["revision_rounds_used"] == 2
    assert review_attempts["顽固低质稿"] == 3  # initial + 2 revisions max


# =============================================================================
# 3. Reflection: 3 Governance Modes (approval / hybrid / auto) + Safety Guard
# =============================================================================
async def _seed_measured_copies(store: CopyBrainStore, count: int) -> None:
    for i in range(count):
        cid = f"copy_m_{i:02d}"
        await store.save_copy(
            CopyRecord(
                copy_id=cid,
                region="台湾",
                platform_target="tiktok",
                content_format="15s_visual" if i % 2 == 0 else "60s_story",
                title=f"测试文案{i}",
                copywriting=f"拾花集珠宝缅甸源头翡翠测试第{i}条。",
                duration_sec=15.0 if i % 2 == 0 else 60.0,
                hypothesis=f"假说{i}：测试前3秒对比是否提升留资",
                explore_mode=(i % 3 == 0),
                lineage={"tactic_id": "freeform", "inquiry_trigger": "留加一"},
            )
        )
        await store.add_metrics(
            CopyMetricsInput(
                copy_id=cid,
                platform="tiktok",
                region="台湾",
                leads=10 + i,
                qualified_comments=12 + i,
                views=5000 + i * 500,
                watch_3s_rate=0.4,
                completion_rate=0.28,
            )
        )
    await recompute_all_attributions(store)


async def test_reflection_approval_reject_and_rollback(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, evolution_mode="approval", min_new_metrics_for_reflection=5)
    store = CopyBrainStore(cfg)
    await store.init()
    store.save_playbook_version("# Playbook v1\n拾花集珠宝初始心法。")
    await _seed_measured_copies(store, 5)

    def handler(req: CapabilityRequest) -> dict[str, Any]:
        assert req.payload.get("stage") == "reflection"
        return {
            "evidence_summary": "15秒视觉钩子千次获客率领先，验证假说成立。",
            "proposed_playbook_md": "# Playbook v2\n拾花集珠宝：优先测试十五秒强对比钩子。",
            "weight_changes": {"15s_visual": "+0.15"},
            "new_skeleton_candidates": [{"name": "15秒视觉对比", "family": "freeform"}],
        }

    executor, _ = await _make_executor(tmp_path, handler)
    res = await run_reflection(store, executor, cfg, force=False)
    assert res["triggered"] is True
    assert res["applied"] is False
    prop_id = res["proposal"]["proposal_id"]
    assert res["proposal"]["status"] == "PENDING"
    assert "--- PLAYBOOK.md (v0001)" in res["proposal"]["playbook_diff_md"]
    # PLAYBOOK.md must NOT change in approval mode
    assert store.current_playbook_version() == "v0001"
    assert "初始心法" in store.read_playbook()

    approved = await approve_proposal(prop_id, store, cfg, note="LGTM")
    assert approved.status == "APPLIED"
    assert approved.playbook_version_after == "v0002"
    assert store.current_playbook_version() == "v0002"
    assert "十五秒强对比钩子" in store.read_playbook()

    rolled = await rollback_proposal(prop_id, store)
    assert rolled.status == "ROLLED_BACK"
    assert store.current_playbook_version() == "v0001"
    assert "初始心法" in store.read_playbook()

    # Reject flow keeps PLAYBOOK.md untouched
    res2 = await run_reflection(store, executor, cfg, force=True)
    prop_id_2 = res2["proposal"]["proposal_id"]
    rejected = await reject_proposal(prop_id_2, store, note="Not needed")
    assert rejected.status == "REJECTED"
    assert store.current_playbook_version() == "v0001"


async def test_reflection_hybrid_and_auto_modes_and_safety_block(tmp_path: Path) -> None:
    # 1. Hybrid mode: holds playbook pending, marks auto-ready weight metadata
    cfg = _make_config(
        tmp_path,
        evolution_mode="hybrid",
        min_new_metrics_for_reflection=3,
        auto_min_samples=8,
    )
    store = CopyBrainStore(cfg)
    await store.init()
    store.save_playbook_version("# Playbook v1\n拾花集珠宝初始心法。")
    await _seed_measured_copies(store, 4)

    def safe_handler(_req: CapabilityRequest) -> dict[str, Any]:
        return {
            "evidence_summary": "数据支持提高留资钩子权重。",
            "proposed_playbook_md": "# Playbook v2\n拾花集珠宝：保持低阻力画册钩子。",
            "weight_changes": {"留加一": "+0.2"},
            "new_skeleton_candidates": [],
        }

    executor, _ = await _make_executor(tmp_path, safe_handler)
    hybrid_res = await run_reflection(store, executor, cfg, force=True)
    assert hybrid_res["applied"] is False
    assert hybrid_res["proposal"]["status"] == "PENDING"
    assert hybrid_res["proposal"]["weight_changes"]["_weight_changes_auto_ready"] is True
    assert store.current_playbook_version() == "v0001"

    # 2. Auto mode below auto_min_samples (4 < 8) -> falls back to PENDING safely
    cfg.evolution_mode = "auto"
    auto_low = await run_reflection(store, executor, cfg, force=True)
    assert auto_low["applied"] is False
    assert auto_low["proposal"]["status"] == "PENDING"
    assert "_auto_fallback_reason" in auto_low["proposal"]["weight_changes"]
    assert store.current_playbook_version() == "v0001"

    # 3. Auto mode with unsafe playbook mentioning 广东源头 / 和田玉 -> blocked & REJECTED
    def unsafe_handler(_req: CapabilityRequest) -> dict[str, Any]:
        return {
            "evidence_summary": "测试拦截",
            "proposed_playbook_md": "# Bad\n拾花集改写为广东源头和田玉宣传。",
            "weight_changes": {},
            "new_skeleton_candidates": [],
        }

    unsafe_exec, unsafe_prov = await _make_executor(tmp_path / "unsafe", unsafe_handler)
    await _seed_measured_copies(store, 8)  # now >= 8 samples
    blocked_res = await run_reflection(store, unsafe_exec, cfg, force=True)
    assert blocked_res["safety_blocked"] is True
    assert blocked_res["applied"] is False
    assert blocked_res["proposal"]["status"] == "REJECTED"
    assert len(unsafe_prov.calls) == 3  # initial + 2 safety retries
    assert store.current_playbook_version() == "v0001"

    # Verify validate_playbook_proposal directly catches both forbidden terms
    assert validate_playbook_proposal("拾花集 广东源头", cfg)
    assert validate_playbook_proposal("拾花集 和田玉", cfg)
    assert not validate_playbook_proposal("# OK\n拾花集珠宝缅甸源头翡翠。", cfg)

    # 4. Auto mode >= auto_min_samples with safe playbook -> auto APPLIED!
    auto_ok = await run_reflection(store, executor, cfg, force=True)
    assert auto_ok["applied"] is True
    assert auto_ok["proposal"]["status"] == "APPLIED"
    assert auto_ok["proposal"]["playbook_version_after"] == "v0002"
    assert store.current_playbook_version() == "v0002"


# =============================================================================
# 4. CopyBrainScheduler: Zero-Token Idle Tick & Triggered Tick
# =============================================================================
async def test_scheduler_zero_token_idle_and_triggered(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, min_new_metrics_for_reflection=3)
    store = CopyBrainStore(cfg)
    await store.init()
    store.save_playbook_version("# Playbook v1\n拾花集珠宝初始心法。")

    llm_calls: list[CapabilityRequest] = []

    def llm_handler(req: CapabilityRequest) -> dict[str, Any]:
        llm_calls.append(req)
        return {
            "evidence_summary": "定时触发复盘完成。",
            "proposed_playbook_md": "# Playbook v2\n拾花集珠宝定时进化版。",
            "weight_changes": {"freeform": "+0.1"},
            "new_skeleton_candidates": [],
        }

    vision_prov = MockVisionProvider()
    executor, _ = await _make_executor(tmp_path, llm_handler, vision_provider=vision_prov)
    src = LocalFolderSource(cfg.inbox_refs)
    scheduler = CopyBrainScheduler(store, executor, cfg, sources=[src])

    # Idle tick: 0 files, 0 metrics -> 0 LLM & 0 Vision calls!
    idle_res = await scheduler.run_once()
    assert idle_res["scan"]["discovered"] == 0
    assert idle_res["reflection"]["triggered"] is False
    assert len(llm_calls) == 0
    assert len(vision_prov.calls) == 0

    # Add 1 reference video + 3 metrics -> triggers both deconstruct & reflection
    sg_dir = cfg.inbox_refs / "新加坡"
    sg_dir.mkdir(parents=True, exist_ok=True)
    (sg_dir / "ref_demo.mp4").write_bytes(b"fake-mp4-video-content-001")
    await _seed_measured_copies(store, 3)

    readiness = await check_reflection_readiness(store, cfg)
    assert readiness["ready"] is True

    active_res = await scheduler.run_once()
    assert active_res["scan"]["deconstructed"] == 1
    assert active_res["reflection"]["triggered"] is True
    assert len(vision_prov.calls) == 1
    assert len(llm_calls) == 1

    # Immediate second tick: cached video + 0 new metrics -> 0 LLM & 0 Vision calls again!
    second_res = await scheduler.run_once()
    assert second_res["scan"]["skipped_cached"] == 1
    assert second_res["scan"]["deconstructed"] == 0
    assert second_res["reflection"]["triggered"] is False
    assert len(vision_prov.calls) == 1
    assert len(llm_calls) == 1


# =============================================================================
# 5. End-to-End FastAPI Phase 2 Routes via TestClient
# =============================================================================
def test_phase2_api_routes_end_to_end(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, min_new_metrics_for_reflection=2)

    def llm_handler(req: CapabilityRequest) -> dict[str, Any]:
        stage = req.payload.get("stage")
        if stage == "writer_decision":
            turn = int(req.payload["turn"])
            if turn == 1:
                return {
                    "action": "call_tool",
                    "tool": "read_playbook_and_guardrails",
                    "args": {},
                    "thought": "Check playbook",
                }
            return {
                "action": "finalize_drafts",
                "drafts": [
                    {
                        "title": "API生成测试稿",
                        "copywriting": "自然光实拍看这抹冰透绿意，拾花集珠宝缅甸源头翡翠，想看现货画册留加一。",
                        "content_format": "freeform",
                        "duration_sec": 18.0,
                        "structure_beats": ["实拍钩子", "画册CTA"],
                        "hypothesis": "极简画册钩子带来高留资",
                        "explore_mode": True,
                        "lineage": {"tactic_id": "freeform"},
                    }
                ],
            }
        if stage == "independent_review":
            return {
                "verdict": "pass",
                "score": 8.6,
                "blocking_issues": [],
                "non_blocking_issues": [],
                "evidence_checked": ["真实感强"],
                "recommended_next_step": "accept",
            }
        if stage == "reflection":
            return {
                "evidence_summary": "API复盘证据充分。",
                "proposed_playbook_md": "# Playbook v2\n拾花集珠宝：强化实拍画册钩子。",
                "weight_changes": {"freeform": "+0.2"},
                "new_skeleton_candidates": [],
            }
        raise AssertionError(f"Unexpected stage: {stage}")

    app = create_control_plane_app(
        db_path=tmp_path / "data" / "platform.db",
        registry_path=tmp_path / "missing_registry.yaml",
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        register_builtin_workflows=False,
        enable_heartbeat=False,
        enable_copy_brain_scheduler=False,
    )
    app.state.copy_brain_config = cfg
    app.state.runtime.router.register_provider(
        "mock.llm.structured",
        ScriptedLLMProvider(llm_handler),
        max_concurrency=10,
    )
    app.state.runtime.router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, ["mock.llm.structured"])

    with TestClient(app) as client:
        status_resp = client.get("/api/v1/copy-brain/status")
        assert status_resp.status_code == 200
        store = app.state.copy_brain_store
        store.save_playbook_version("# Seed Playbook\n拾花集珠宝初始版本。")

        # 1. Idle scheduler tick (0 LLM calls)
        tick0 = client.post("/api/v1/copy-brain/scheduler/tick")
        assert tick0.status_code == 200
        assert tick0.json()["reflection"]["triggered"] is False

        # 2. Generate copy via autonomous WriterAgent
        gen = client.post(
            "/api/v1/copy-brain/generate",
            json={"region": "台湾", "platform": "tiktok", "count": 1},
        )
        assert gen.status_code == 200
        gen_data = gen.json()
        assert len(gen_data["copies"]) == 1
        copy_id = gen_data["copies"][0]["copy_id"]

        # 3. Record metrics
        m_resp = client.post(
            "/api/v1/copy-brain/metrics",
            json={"copy_id": copy_id, "platform": "tiktok", "leads": 9, "views": 8000},
        )
        assert m_resp.status_code == 200

        # 4. Reflect (forced) in default approval mode -> PENDING proposal
        ref_resp = client.post("/api/v1/copy-brain/reflect", json={"force": True})
        assert ref_resp.status_code == 200
        prop_id = ref_resp.json()["proposal"]["proposal_id"]
        assert ref_resp.json()["proposal"]["status"] == "PENDING"

        # 5. List proposals
        list_resp = client.get("/api/v1/copy-brain/proposals")
        assert list_resp.status_code == 200
        assert any(p["proposal_id"] == prop_id for p in list_resp.json())

        # 6. Approve -> v0002 -> Rollback -> v0001
        app_resp = client.post(f"/api/v1/copy-brain/proposals/{prop_id}/approve", json={"note": "ok"})
        assert app_resp.status_code == 200
        assert app_resp.json()["status"] == "APPLIED"
        assert app_resp.json()["playbook_version"] == "v0002"

        rb_resp = client.post(f"/api/v1/copy-brain/proposals/{prop_id}/rollback")
        assert rb_resp.status_code == 200
        assert rb_resp.json()["status"] == "ROLLED_BACK"
        assert rb_resp.json()["playbook_version"] == "v0001"

        # 7. Second reflection + Reject
        ref_resp2 = client.post("/api/v1/copy-brain/reflect", json={"force": True})
        prop_id_2 = ref_resp2.json()["proposal"]["proposal_id"]
        rej_resp = client.post(f"/api/v1/copy-brain/proposals/{prop_id_2}/reject", json={"note": "skip"})
        assert rej_resp.status_code == 200
        assert rej_resp.json()["status"] == "REJECTED"

        # 8. Switch evolution mode at runtime
        mode_resp = client.post(
            "/api/v1/copy-brain/config/evolution-mode",
            json={"evolution_mode": "hybrid"},
        )
        assert mode_resp.status_code == 200
        assert mode_resp.json()["evolution_mode"] == "hybrid"
        assert client.get("/api/v1/copy-brain/status").json()["evolution_mode"] == "hybrid"
