from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from copy_brain.api import build_copy_brain_router
from copy_brain.attribution import (
    compute_attribution_scores,
    compute_strategy_weights,
    import_metrics_csv,
)
from copy_brain.config import CopyBrainConfig
from copy_brain.deconstructor import deconstruct_reference_bundle, scan_and_deconstruct_all
from copy_brain.guardrails import check_brand_guardrails, load_brand_guardrails
from copy_brain.models import CopyMetricsInput, CopyRecord
from copy_brain.sources import GoogleDriveSource, LocalFolderSource
from copy_brain.store import CopyBrainStore
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from server.app import create_control_plane_app
from transports.base import BaseProvider


class MockVisionDeconstructorProvider(BaseProvider):
    """Mock `vision.analyze` provider verifying input_files and returning valid ViralPatternCard JSON."""

    def __init__(self, name: str = "mock.vision", *, grade: str = "S", unique_inquirers: int = 18) -> None:
        self.name = name
        self.grade = grade
        self.unique_inquirers = unique_inquirers
        self.calls: list[CapabilityRequest] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls.append(req)
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "content_format": "实拍口播+分屏评论展示",
                "duration_bucket": "16-30s",
                "attention_mechanism": "前三秒高反差自然光手镯特写配合本地消费痛点切入",
                "narrative_tactic": "源头直供对比+低阻力留暗号",
                "trust_threshold_device": "自然光无滤镜实拍+展厅地址可约看",
                "inquiry_trigger": "评论区留加一领本地现货画册与参考价",
                "has_comment_section": True,
                "comment_proof_grade": self.grade,
                "unique_inquirer_count": self.unique_inquirers,
                "comment_to_like_ratio": 0.42,
                "comment_geo_signals": ["台湾", "台北", "繁体中文"],
                "comment_voc_questions": ["台北哪裡看貨？", "+1 想看冰種", "幾千台幣有嗎"],
                "comment_cta_compliance": "多数用户直接留 +1 并追问台北地点",
                "abstract_principles": [
                    "用自然光近景瑕疵自证建立基础可信度",
                    "把价格和款式详情留在私域画册中制造咨询缺口",
                ],
            },
            cost_usd=0.01,
        )


def _make_config(tmp_path: Path) -> CopyBrainConfig:
    cfg = CopyBrainConfig(
        db_path=tmp_path / "data" / "copy_brain.db",
        workspace_dir=tmp_path / "ws_copy_brain",
    )
    cfg.ensure_dirs()
    return cfg


# =============================================================================
# 1. Store Schema (6 tables) & Playbook Versioning / Rollback
# =============================================================================
async def test_store_schema_and_playbook_versioning(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    store = CopyBrainStore(cfg)
    await store.init()

    with sqlite3.connect(cfg.db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]

    expected = {
        "cb_reference_videos",
        "cb_viral_patterns",
        "cb_copies",
        "cb_metrics",
        "cb_attribution_scores",
        "cb_evolution_proposals",
    }
    assert expected.issubset(tables)
    assert str(journal_mode).lower() == "wal"

    v1 = store.save_playbook_version("# Seed v1\nFocus on leads.")
    v2 = store.save_playbook_version("# Seed v2\nAdded super_converter hook.")
    assert v1 == "v0001"
    assert v2 == "v0002"
    assert store.current_playbook_version() == "v0002"
    assert "super_converter" in store.read_playbook()

    versions = store.list_playbook_versions()
    assert [v["version"] for v in versions] == ["v0001", "v0002"]

    rolled = store.rollback_playbook("v0001")
    assert rolled == "v0001"
    assert store.current_playbook_version() == "v0001"
    assert "Focus on leads." in store.read_playbook()

    with pytest.raises(ValueError, match="字符上限"):
        store.save_playbook_version("x" * (cfg.playbook_max_chars + 1))


# =============================================================================
# 2. Reference Sources: LocalFolderSource & GoogleDriveSource
# =============================================================================
async def test_local_and_gdrive_sources_grouping_and_idempotency(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)

    # Single video in 香港
    hk_dir = cfg.inbox_refs / "香港"
    hk_dir.mkdir(parents=True, exist_ok=True)
    (hk_dir / "hk_single.mp4").write_bytes(b"video-hk-1")

    # Video + companion screenshots in 台湾
    tw_dir = cfg.inbox_refs / "台湾"
    tw_dir.mkdir(parents=True, exist_ok=True)
    (tw_dir / "tw_case.mp4").write_bytes(b"video-tw-1")
    (tw_dir / "tw_case_comment_1.png").write_bytes(b"png-tw-c1")
    (tw_dir / "tw_case_comment_2.jpg").write_bytes(b"jpg-tw-c2")
    (tw_dir / "tw_another.mp4").write_bytes(b"video-tw-2")

    # Dedicated screenshot-only folder in 新加坡
    sg_shots = cfg.inbox_refs / "新加坡" / "comment_pack_01"
    sg_shots.mkdir(parents=True, exist_ok=True)
    (sg_shots / "s1.png").write_bytes(b"png-sg-1")
    (sg_shots / "s2.png").write_bytes(b"png-sg-2")

    # Put a file inside gdrive_mirror to confirm LocalFolderSource excludes gdrive_mirror
    mirror_tw = cfg.gdrive_mirror / "台湾"
    mirror_tw.mkdir(parents=True, exist_ok=True)
    (mirror_tw / "drive_clip.mp4").write_bytes(b"video-drive-1")

    local_src = LocalFolderSource(cfg.inbox_refs)
    bundles_run1 = await local_src.discover()
    bundles_run2 = await local_src.discover()

    assert len(bundles_run1) == 4
    assert [b.file_hash for b in bundles_run1] == [b.file_hash for b in bundles_run2]

    by_uri = {Path(b.source_uri).name: b for b in bundles_run1}
    assert by_uri["hk_single.mp4"].region_hint == "香港"
    assert by_uri["hk_single.mp4"].comment_screenshots == []

    tw_bundle = by_uri["tw_case.mp4"]
    assert tw_bundle.region_hint == "台湾"
    assert len(tw_bundle.comment_screenshots) == 2
    assert tw_bundle.all_files[0].endswith("tw_case.mp4")

    assert by_uri["tw_another.mp4"].region_hint == "台湾"
    assert by_uri["tw_another.mp4"].comment_screenshots == []

    sg_bundle = by_uri["comment_pack_01"]
    assert sg_bundle.region_hint == "新加坡"
    assert sg_bundle.video_path is None
    assert len(sg_bundle.comment_screenshots) == 2

    # GoogleDriveSource: unset remote & missing rclone both no-op gracefully
    noop_src = GoogleDriveSource(cfg.gdrive_mirror, remote="")
    assert await noop_src.discover() == []

    missing_bin_src = GoogleDriveSource(
        cfg.gdrive_mirror,
        remote="gdrive:copy_refs",
        rclone_bin="nonexistent_rclone_binary_xyz",
    )
    assert await missing_bin_src.discover() == []

    # Mocked rclone runner
    invoked_cmds: list[list[str]] = []

    async def fake_rclone(cmd: list[str]) -> tuple[int, str, str]:
        invoked_cmds.append(cmd)
        dest = Path(cmd[-1]) / "泰国"
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "th_ref.mp4").write_bytes(b"video-th-drive")
        return (0, "", "")

    gdrive_src = GoogleDriveSource(
        cfg.gdrive_mirror,
        remote="gdrive:copy_refs",
        runner=fake_rclone,
    )
    drive_bundles = await gdrive_src.discover()
    assert len(invoked_cmds) == 1
    assert invoked_cmds[0][:3] == ["rclone", "copy", "gdrive:copy_refs"]
    assert len(drive_bundles) == 2
    assert all(b.source_type == "gdrive" for b in drive_bundles)
    assert {b.region_hint for b in drive_bundles} == {"台湾", "泰国"}


# =============================================================================
# 3. Multimodal Deconstructor & Zero-Token Idempotent Re-scan
# =============================================================================
async def test_deconstructor_idempotent_and_passes_companion_screenshots(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    cb_store = CopyBrainStore(cfg)
    await cb_store.init()

    tw_dir = cfg.inbox_refs / "台湾"
    tw_dir.mkdir(parents=True, exist_ok=True)
    vid = tw_dir / "ref_01.mp4"
    shot1 = tw_dir / "ref_01_comment_1.png"
    vid.write_bytes(b"fake-video-bytes")
    shot1.write_bytes(b"fake-comment-png")

    k_store = StateStore(tmp_path / "data" / "kernel.db")
    await k_store.init()
    router = CapabilityRouter(tmp_path / "registry.yaml")
    vision_mock = MockVisionDeconstructorProvider(grade="S", unique_inquirers=23)
    router.register_provider(vision_mock.name, vision_mock)
    router.update_route_hot(CapabilityType.VISION_ANALYZE.value, [vision_mock.name])
    executor = GuardedExecutor(k_store, router)

    local_src = LocalFolderSource(cfg.inbox_refs)
    summary1 = await scan_and_deconstruct_all([local_src], executor, cb_store)
    assert summary1["discovered"] == 1
    assert summary1["deconstructed"] == 1
    assert summary1["skipped_cached"] == 0
    assert len(vision_mock.calls) == 1

    # Verify both video and companion screenshot were passed in input_files
    sent_files = vision_mock.calls[0].input_files
    assert str(vid) in sent_files
    assert str(shot1) in sent_files

    # Verify DB persistence of S-grade and unique_inquirer_count
    patterns = await cb_store.list_viral_patterns(region="台湾", grade="S")
    assert len(patterns) == 1
    assert patterns[0].comment_proof_grade == "S"
    assert patterns[0].unique_inquirer_count == 23
    assert patterns[0].has_comment_section is True

    # Re-scan must hit zero-token shortcut and make 0 additional vision calls
    summary2 = await scan_and_deconstruct_all([local_src], executor, cb_store)
    assert summary2["discovered"] == 1
    assert summary2["deconstructed"] == 0
    assert summary2["skipped_cached"] == 1
    assert len(vision_mock.calls) == 1

    # Direct deconstruct_reference_bundle call also returns cached card with 0 LLM calls
    bundles = await local_src.discover()
    card_again = await deconstruct_reference_bundle(bundles[0], executor, cb_store)
    assert card_again.pattern_id == patterns[0].pattern_id
    assert len(vision_mock.calls) == 1


# =============================================================================
# 4. Lead-First Attribution, Shrinkage, Quadrants, CSV Import & Strategy Weights
# =============================================================================
async def test_attribution_lead_first_quadrants_shrinkage_and_csv(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    store = CopyBrainStore(cfg)
    await store.init()

    # Compare super_converter (15 likes, 57 comments, 12 leads, 1200 views)
    # vs empty_views (100k views, 5k likes, 10 comments, 0 leads)
    # plus viral_winner and underperformer
    m_super = CopyMetricsInput(
        copy_id="c_super",
        platform="tiktok",
        region="台湾",
        views=1200,
        likes=15,
        comments=57,
        saves=18,
        shares=3,
        leads=12,
        qualified_comments=40,
        watch_3s_rate=0.22,
        completion_rate=0.14,
    )
    m_empty = CopyMetricsInput(
        copy_id="c_empty",
        platform="tiktok",
        region="台湾",
        views=100_000,
        likes=5000,
        comments=10,
        saves=25,
        shares=40,
        leads=0,
        qualified_comments=0,
        watch_3s_rate=0.52,
        completion_rate=0.32,
    )
    scores_2 = compute_attribution_scores([m_super, m_empty])
    by_id_2 = {s.copy_id: s for s in scores_2}

    assert by_id_2["c_super"].composite_score > by_id_2["c_empty"].composite_score
    assert by_id_2["c_super"].archetype_flag == "super_converter"
    assert by_id_2["c_empty"].archetype_flag == "empty_views"
    assert by_id_2["c_super"].leads_per_1k_views == pytest.approx(10.0)

    # Bayesian shrinkage: small cohort (n=2) pulls extremes closer to 50.0 than larger cohort (n=8)
    m_winner = CopyMetricsInput(
        copy_id="c_winner",
        platform="tiktok",
        region="台湾",
        views=120_000,
        likes=3200,
        comments=260,
        saves=190,
        shares=85,
        leads=45,
        qualified_comments=140,
        watch_3s_rate=0.58,
        completion_rate=0.41,
    )
    m_under = CopyMetricsInput(
        copy_id="c_under",
        platform="tiktok",
        region="台湾",
        views=800,
        likes=6,
        comments=1,
        saves=0,
        shares=0,
        leads=0,
        qualified_comments=0,
        watch_3s_rate=0.15,
        completion_rate=0.08,
    )
    extra_filler = [
        CopyMetricsInput(
            copy_id=f"c_mid_{i}",
            platform="tiktok",
            region="台湾",
            views=5000 + i * 1000,
            likes=80 + i * 10,
            comments=15 + i,
            saves=10 + i,
            leads=3 + i,
            qualified_comments=5,
            watch_3s_rate=0.30,
            completion_rate=0.20,
        )
        for i in range(4)
    ]
    scores_8 = compute_attribution_scores([m_super, m_empty, m_winner, m_under, *extra_filler])
    by_id_8 = {s.copy_id: s for s in scores_8}
    assert by_id_8["c_winner"].archetype_flag == "viral_winner"
    assert by_id_8["c_under"].archetype_flag == "underperformer"
    assert by_id_8["c_empty"].archetype_flag == "empty_views"
    assert by_id_8["c_super"].archetype_flag == "super_converter"
    # Larger sample has less shrinkage toward 50.0 on traffic scale (#1 in n=8 vs #1 in n=2)
    # and on lead efficiency bottom (0 leads in n=8 vs 0 leads in n=2)
    assert by_id_8["c_winner"].traffic_scale_score > by_id_2["c_empty"].traffic_scale_score
    assert by_id_8["c_empty"].lead_efficiency_score < by_id_2["c_empty"].lead_efficiency_score

    # Graceful fallback when `leads` is None (not yet reported)
    m_proxy_hi = CopyMetricsInput(
        copy_id="c_proxy_hi",
        platform="ig",
        region="香港",
        views=2000,
        likes=20,
        comments=60,
        saves=35,
        leads=None,
    )
    m_proxy_lo = CopyMetricsInput(
        copy_id="c_proxy_lo",
        platform="ig",
        region="香港",
        views=20_000,
        likes=900,
        comments=2,
        saves=1,
        leads=None,
    )
    proxy_scores = {s.copy_id: s for s in compute_attribution_scores([m_proxy_hi, m_proxy_lo])}
    assert proxy_scores["c_proxy_hi"].composite_score > proxy_scores["c_proxy_lo"].composite_score

    # Strategy weights guarantee explore_ratio >= 0.25
    weights = compute_strategy_weights(
        [
            (by_id_8["c_winner"], {"tactic_id": "t_hook_price", "content_format": "口播"}),
            (by_id_8["c_super"], {"tactic_id": "t_album_bait", "content_format": "特写"}),
            (by_id_8["c_empty"], {"tactic_id": "t_story_full", "content_format": "故事"}),
        ],
        explore_ratio=0.10,  # should be clamped up to 0.25!
    )
    assert weights["explore_ratio"] >= 0.25
    assert weights["exploit_ratio"] == pytest.approx(0.75)
    assert sum(v["exploit_weight"] for v in weights["strategies"].values()) == pytest.approx(0.75, abs=0.01)

    # CSV import (Chinese + English headers, exact copy_id + fuzzy title fallback + unmatched)
    await store.save_copy(
        CopyRecord(
            copy_id="copy_exact_01",
            region="台湾",
            platform_target="tiktok",
            title="台北专柜翡翠实拍省一半",
            copywriting="台北姐妹看过来，拾花集珠宝缅甸源头翡翠实拍，底下留言加一领画册。",
            hypothesis="测试价格反差钩子",
        )
    )
    await store.save_copy(
        CopyRecord(
            copy_id="copy_fuzzy_02",
            region="新加坡",
            platform_target="tiktok",
            title="新加坡乌节路翡翠展厅直营实拍",
            copywriting="新加坡姐妹看过来，拾花集珠宝缅甸源头翡翠直营展厅，留言领画册。",
            hypothesis="测试展厅信任信号",
        )
    )

    csv_text = (
        "文案ID,标题,平台,地区,播放量,点赞,评论,收藏,转发,咨询数,3秒完播,完播率\n"
        "copy_exact_01,台北专柜翡翠实拍省一半,tiktok,台湾,5000,120,68,45,10,19,46%,28%\n"
        ",新加坡乌节路翡翠展厅实拍,tiktok,新加坡,1800,30,42,20,4,9,0.38,0.22\n"
        ",完全不存在的视频标题XYZ,tiktok,香港,900,10,1,0,0,0,0.20,0.10\n"
    )
    import_res = await import_metrics_csv(csv_text, store)
    assert import_res["total_rows"] == 3
    assert import_res["matched_count"] == 2
    assert import_res["unmatched_count"] == 1
    matched_types = {m["copy_id"]: m["match_type"] for m in import_res["matched"]}
    assert matched_types["copy_exact_01"] == "exact_copy_id"
    assert matched_types["copy_fuzzy_02"] == "fuzzy_title"


# =============================================================================
# 5. Read-Only Brand Guardrails
# =============================================================================
def test_guardrails_read_only_brand_checks(tmp_path: Path) -> None:
    rules = load_brand_guardrails("workspace/copy_brain/brand_guardrails.yaml")
    assert rules["read_only"] is True

    ok_copy = "台北姐妹别再多花冤枉钱，拾花集珠宝全是缅甸源头翡翠，天然直营实拍，留言加一领高清画册。"
    assert check_brand_guardrails(ok_copy, "tw") == []

    bad_origin = "拾花集珠宝来自广东源头，四会源头直发天然翡翠。"
    origin_issues = check_brand_guardrails(bad_origin, "tw")
    assert any("广东源头" in iss or "禁用货源" in iss for iss in origin_issues)

    bad_jade = "拾花集珠宝为爱玉的玉友挑好玉，和田玉和翡翠一起看。"
    jade_issues = check_brand_guardrails(bad_jade, "tw")
    assert any("玉" in iss for iss in jade_issues)

    bad_digits = "拾花集珠宝源头翡翠只要3800块，今天10点开抢。"
    digit_issues = check_brand_guardrails(bad_digits, "tw")
    assert any("阿拉伯数字" in iss for iss in digit_issues)

    bad_compliance = "拾花集珠宝中国台湾天然A货绝对保值升值，买到就是赚到。"
    comp_issues = check_brand_guardrails(bad_compliance, "tw")
    assert any("合规风控词" in iss for iss in comp_issues)

    no_brand = "缅甸源头天然翡翠实拍，喜欢的朋友留言加一来看。"
    brand_issues = check_brand_guardrails(no_brand, "tw")
    assert any("品牌名" in iss for iss in brand_issues)


# =============================================================================
# 6. FastAPI /api/v1/copy-brain/* End-to-End TestClient
# =============================================================================
def test_copy_brain_api_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FVIDEO_GDRIVE_REMOTE", "")
    cfg = _make_config(tmp_path)
    seed_pb = "# CopyBrain Seed\nPure lead acquisition."
    (cfg.workspace_dir / "PLAYBOOK.md").write_text(seed_pb, encoding="utf-8")

    tw_dir = cfg.inbox_refs / "台湾"
    tw_dir.mkdir(parents=True, exist_ok=True)
    (tw_dir / "demo_ref.mp4").write_bytes(b"api-video-bytes")
    (tw_dir / "demo_ref_comment_1.png").write_bytes(b"api-comment-bytes")

    app = create_control_plane_app(
        db_path=tmp_path / "data" / "platform.db",
        registry_path=tmp_path / "missing_registry.yaml",
        memory_dir=tmp_path / "memory",
        custom_plugins_dir=None,
        register_builtin_workflows=False,
        enable_heartbeat=False,
    )
    # Override copy_brain_config on app.state so mounted router uses isolated tmp_path
    app.state.copy_brain_config = cfg

    # Register mock vision.analyze on the control plane runtime router
    vision_mock = MockVisionDeconstructorProvider(grade="S", unique_inquirers=31)
    app.state.runtime.router.register_provider(vision_mock.name, vision_mock)
    app.state.runtime.router.update_route_hot(CapabilityType.VISION_ANALYZE.value, [vision_mock.name])

    # Verify CopyBrain routes are mounted on server/app.py
    assert "/api/v1/copy-brain/status" in app.openapi()["paths"]
    assert callable(build_copy_brain_router)

    with TestClient(app) as client:
        # 1. Status
        r_status = client.get("/api/v1/copy-brain/status")
        assert r_status.status_code == 200
        st = r_status.json()
        assert st["status"] == "ok"
        assert st["evolution_mode"] == "approval"
        assert st["playbook_version"] == "v0001"

        # 2. Scan & deconstruct
        r_scan = client.post("/api/v1/copy-brain/scan-refs", json={"include_gdrive": False})
        assert r_scan.status_code == 200
        scan_data = r_scan.json()
        assert scan_data["discovered"] == 1
        assert scan_data["deconstructed"] == 1
        assert len(vision_mock.calls) == 1

        # Re-scan is cached (0 additional vision calls)
        r_scan2 = client.post("/api/v1/copy-brain/scan-refs", json={"include_gdrive": False})
        assert r_scan2.status_code == 200
        assert r_scan2.json()["skipped_cached"] == 1
        assert len(vision_mock.calls) == 1

        # 3. Patterns filterable by region & grade
        r_pat = client.get("/api/v1/copy-brain/patterns", params={"region": "台湾", "grade": "S"})
        assert r_pat.status_code == 200
        pats = r_pat.json()
        assert len(pats) == 1
        assert pats[0]["unique_inquirer_count"] == 31

        # 4. Create copies
        r_c1 = client.post(
            "/api/v1/copy-brain/copies",
            json={
                "copy_id": "cb_super_1",
                "region": "台湾",
                "platform_target": "tiktok",
                "title": "小而精高转化钩子测试",
                "copywriting": "台北姐妹别错过，拾花集珠宝缅甸源头翡翠实拍，底下留言加一领画册。",
                "hypothesis": "低阻力领画册可拉升千次获客率",
                "explore_mode": True,
                "lineage": {"tactic_id": "album_bait", "content_format": "口播"},
            },
        )
        assert r_c1.status_code == 200
        assert r_c1.json()["guardrail_warnings"] == []

        r_c2 = client.post(
            "/api/v1/copy-brain/copies",
            json={
                "copy_id": "cb_empty_2",
                "region": "台湾",
                "platform_target": "tiktok",
                "title": "泛娱乐高播虚火测试",
                "copywriting": "拾花集珠宝翡翠故事分享，大家看个热闹。",
                "hypothesis": "纯故事不留缺口可能只看不问",
                "explore_mode": False,
                "lineage": {"tactic_id": "pure_story", "content_format": "故事"},
            },
        )
        assert r_c2.status_code == 200

        # 5. Post single metrics + CSV bulk import
        r_m1 = client.post(
            "/api/v1/copy-brain/metrics",
            json={
                "copy_id": "cb_super_1",
                "platform": "tiktok",
                "region": "台湾",
                "views": 1200,
                "likes": 15,
                "comments": 57,
                "leads": 12,
                "qualified_comments": 40,
            },
        )
        assert r_m1.status_code == 200
        assert r_m1.json()["copy_id"] == "cb_super_1"

        r_csv = client.post(
            "/api/v1/copy-brain/metrics/import-csv",
            json={
                "csv_text": (
                    "copy_id,播放量,点赞,评论,咨询数\n"
                    "cb_empty_2,100000,5000,10,0\n"
                )
            },
        )
        assert r_csv.status_code == 200
        assert r_csv.json()["matched_count"] == 1

        # 6. List copies with scores & leaderboard
        r_copies = client.get("/api/v1/copy-brain/copies", params={"region": "台湾"})
        assert r_copies.status_code == 200
        assert len(r_copies.json()) == 2
        assert all(c["attribution"] is not None for c in r_copies.json())

        r_lb = client.get("/api/v1/copy-brain/leaderboard")
        assert r_lb.status_code == 200
        lb = r_lb.json()
        assert lb["total"] == 2
        assert lb["leaderboard"][0]["copy_id"] == "cb_super_1"
        assert lb["leaderboard"][0]["archetype_flag"] == "super_converter"
        assert lb["leaderboard"][1]["archetype_flag"] == "empty_views"
        assert lb["strategy_weights"]["explore_ratio"] >= 0.25

        # 7. Playbook GET / versions / rollback
        r_pb = client.get("/api/v1/copy-brain/playbook")
        assert r_pb.status_code == 200
        assert r_pb.json()["version"] == "v0001"

        # Add v0002 directly via store, then rollback via API
        cb_store: CopyBrainStore = app.state.copy_brain_store
        v2 = cb_store.save_playbook_version("# CopyBrain v2\nUpdated.")
        assert v2 == "v0002"

        r_vers = client.get("/api/v1/copy-brain/playbook/versions")
        assert r_vers.status_code == 200
        assert len(r_vers.json()) == 2

        r_rb = client.post("/api/v1/copy-brain/playbook/rollback", json={"version": "v0001"})
        assert r_rb.status_code == 200
        assert r_rb.json()["version"] == "v0001"
        assert "Pure lead acquisition." in r_rb.json()["content"]
