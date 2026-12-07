from __future__ import annotations

from pathlib import Path

import pytest

from copy_brain.config import CopyBrainConfig
from copy_brain.seed_originals import parse_original_24_patterns, seed_original_24_to_store
from copy_brain.store import CopyBrainStore
from copy_brain.tracker import register_studio_jobs_silently


def test_parse_original_24_strips_brands_and_avoids_verbatim_scripts() -> None:
    doc = Path("docs/张圆圆老彭24条原版文案_去重校对版.md")
    pairs = parse_original_24_patterns(doc)
    assert len(pairs) == 24
    forbidden_brands = ("锦蝉珠宝", "錦蟬珠寶", "老彭", "圆圆", "圓圓")
    seen_hashes: set[str] = set()
    for bundle, card in pairs:
        assert bundle.file_hash not in seen_hashes
        seen_hashes.add(bundle.file_hash)
        blob = " ".join(
            [
                card.content_format,
                card.attention_mechanism,
                card.narrative_tactic,
                card.trust_threshold_device,
                card.inquiry_trigger,
                *card.abstract_principles,
            ]
        )
        for brand in forbidden_brands:
            assert brand not in blob, f"Leaked brand term {brand!r} in {card.pattern_id}"
        assert len(card.abstract_principles) >= 4


@pytest.mark.asyncio
async def test_seed_original_24_is_idempotent(tmp_path: Path) -> None:
    cfg = CopyBrainConfig(db_path=tmp_path / "cb.db", workspace_dir=tmp_path / "ws")
    store = CopyBrainStore(cfg)
    await store.init()

    first = await seed_original_24_to_store(store)
    assert first == {"total_parsed": 24, "inserted": 24, "skipped_existing": 0}

    second = await seed_original_24_to_store(store)
    assert second == {"total_parsed": 24, "inserted": 0, "skipped_existing": 24}

    patterns = await store.list_viral_patterns(limit=50)
    assert len(patterns) == 24


@pytest.mark.asyncio
async def test_silent_studio_tracker_registers_and_stamps_copy_ids(tmp_path: Path) -> None:
    cfg = CopyBrainConfig(db_path=tmp_path / "cb.db", workspace_dir=tmp_path / "ws")
    jobs = [
        {
            "id": "job_01_abc123",
            "region": "台湾",
            "duration": 28,
            "title": "台北源头挑翠实录",
            "hook": "昨天有位大姐问我为什么不逛百货专柜",
            "copywriting": "昨天有位大姐问我为什么不逛百货专柜，其实直接来缅甸源头翡翠展厅就明白了，留言1发图册。",
            "skeleton_id": "S01",
            "skeleton_family": "A",
            "opening_device": "路人提问",
            "pivot_device": "接话转场",
            "cta_keyword": "1",
            "guest_hook": "昨天有位大姐问我为什么不逛百货专柜",
            "pivot_bridge": "其实直接来缅甸源头翡翠展厅就明白了",
            "spokesperson_close": "留言1发图册。",
        },
        {
            "id": "job_02_def456",
            "region": "新加坡",
            "duration": 24,
            "title": "新加坡选镯避坑",
            "copywriting": "新加坡姐妹看这里，源头直供天然A货，评论区扣666看款。",
            "template_id": "tw_01",
        },
    ]

    ids = await register_studio_jobs_silently("run_test_01", jobs, config=cfg)
    assert len(ids) == 2
    assert jobs[0]["copy_id"] == ids[0]
    assert jobs[1]["copy_id"] == ids[1]

    # Second call is idempotent — keeps existing copy_id without duplicating rows
    ids_again = await register_studio_jobs_silently("run_test_01", jobs, config=cfg)
    assert ids_again == ids

    store = CopyBrainStore(cfg)
    saved = await store.list_copies(limit=10)
    assert len(saved) == 2
    rec0 = await store.get_copy(ids[0])
    assert rec0 is not None
    assert rec0.fvideo_run_id == "run_test_01"
    assert rec0.fvideo_job_id == "job_01_abc123"
    assert rec0.lineage["skeleton_id"] == "S01"
    assert rec0.content_format == "前客后代两段式口播"


def test_region_profile_6_pillar_localization_and_default_promo_mode(tmp_path: Path) -> None:
    from copy_brain.writer_agent import CopyBrainWriterAgent
    from workflows.shihuaji_assets import PRESET_REGIONS, get_region_profile

    for prof in PRESET_REGIONS:
        assert prof.dialogue_language, f"Missing dialogue_language on {prof.id}"
        assert prof.hairstyle_guide, f"Missing hairstyle_guide on {prof.id}"
        assert prof.wardrobe_guide, f"Missing wardrobe_guide on {prof.id}"
        assert prof.street_and_scenes, f"Missing street_and_scenes on {prof.id}"
        block = prof.localization_block()
        assert "对白与旁白语言" in block
        assert "发型" in block
        assert "服饰穿搭" in block
        assert "街景" in block

    sg = get_region_profile("新加坡")
    assert "严禁大衣" in sg.wardrobe_guide
    hk = get_region_profile("香港")
    assert "普通話" in hk.dialogue_language and "繁體中文" in hk.dialogue_language

    cfg = CopyBrainConfig(db_path=tmp_path / "cb.db", workspace_dir=tmp_path / "ws")
    store = CopyBrainStore(cfg)
    agent = CopyBrainWriterAgent(store, executor=None, config=cfg)  # type: ignore[arg-type]

    default_prompt = agent._build_writer_system_prompt(
        region="新加坡",
        platform="wechat_channels",
        count=2,
        goal="lead_acquisition",
        brief="",
    )
    assert "默认宣传片模式" in default_prompt
    assert "禁止默认输出情景短剧" in default_prompt
    assert "地区全域本土化铁律" in default_prompt

    skit_prompt = agent._build_writer_system_prompt(
        region="香港",
        platform="wechat_channels",
        count=2,
        goal="lead_acquisition",
        brief="",
        include_skit=True,
    )
    assert "短剧模式已手动开启" in skit_prompt


def test_product_showcase_library_selects_4_beat_cadence(tmp_path: Path) -> None:
    import json

    from workflows.product_showcase_library import (
        format_showcase_shots_for_prompt,
        select_showcase_shots,
    )

    lib_file = tmp_path / "prompts.json"
    lib_file.write_text(
        json.dumps(
            {
                "version": "1.0",
                "total_approved": 4,
                "prompts": [
                    {
                        "id": "ps_001",
                        "category": "full_tray_array",
                        "title_zh": "黑绒满盘手镯阵列",
                        "jadeite_categories": ["翡翠手镯"],
                        "recommended_duration_sec": 2.0,
                        "t2v_prompt_zh": "微单50mm平稳推进，深黑绒满盘高冰飘花翡翠手镯自然错落陈列。",
                        "tags": ["黑绒", "手镯"],
                    },
                    {
                        "id": "ps_002",
                        "category": "macro_single",
                        "title_zh": "暗底阳绿蛋面微距",
                        "jadeite_categories": ["翡翠蛋面戒指"],
                        "recommended_duration_sec": 2.0,
                        "t2v_prompt_zh": "微距缓慢推近暗底高冰阳绿翡翠蛋面钻戒，通透起荧光。",
                        "tags": ["微距", "蛋面"],
                    },
                    {
                        "id": "ps_003",
                        "category": "hand_body_wearing",
                        "title_zh": "净腕单戴飘花手镯",
                        "jadeite_categories": ["翡翠手镯"],
                        "recommended_duration_sec": 2.2,
                        "t2v_prompt_zh": "柔和自然光特写，干净纤细手腕单戴唯一一只高冰飘花翡翠手镯轻转。",
                        "tags": ["手镯", "实戴"],
                    },
                    {
                        "id": "ps_004",
                        "category": "unboxing_verify_crowd",
                        "title_zh": "开墨绿礼盒笑佛吊坠",
                        "jadeite_categories": ["翡翠笑佛"],
                        "recommended_duration_sec": 2.0,
                        "t2v_prompt_zh": "双手缓缓打开深绿绒面礼盒，暖光聚焦满绿冰种翡翠笑佛吊坠。",
                        "tags": ["开盒", "笑佛"],
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # General multi-category showroom copy follows the 4-beat visual cadence
    general_shots = select_showcase_shots(count=4, seed="tw:S01", library_path=lib_file)
    assert [s["category"] for s in general_shots] == [
        "full_tray_array",
        "macro_single",
        "hand_body_wearing",
        "unboxing_verify_crowd",
    ]
    # Copy mentioning "手镯" strictly pulls all matching 手镯 shots first
    bangle_shots = select_showcase_shots(
        duration_sec=15,
        copywriting="香港姊妹睇下呢批緬甸源頭翡翠手鐲",
        seed="hk:S01",
        library_path=lib_file,
    )
    assert len(bangle_shots) == 2
    assert {s["id"] for s in bangle_shots} == {"ps_001", "ps_003"}
    block = format_showcase_shots_for_prompt(bangle_shots, matched_categories=["手镯"])
    assert "ps_001" in block and "ps_003" in block and "手镯" in block

    # True random + persistent recent-usage cooldown avoids repeating recent shots across videos
    hist_file = tmp_path / "recent.json"
    big_lib = tmp_path / "big_prompts.json"
    big_lib.write_text(
        json.dumps(
            {
                "version": "1.0",
                "prompts": [
                    {
                        "id": f"ps_{i:03d}",
                        "category": ("full_tray_array", "macro_single", "hand_body_wearing", "unboxing_verify_crowd")[
                            i % 4
                        ],
                        "title_zh": f"高冰飘花翡翠手镯样本{i}",
                        "jadeite_categories": ["翡翠手镯"],
                        "recommended_duration_sec": 2.0,
                        "t2v_prompt_zh": f"9:16竖屏微单实拍，第{i}款高冰飘花翡翠手镯缓慢推镜。",
                        "tags": ["手镯"],
                    }
                    for i in range(1, 21)
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    seen: set[str] = set()
    for _ in range(5):  # 5 videos x 4 shots = 20 distinct shots with zero overlap!
        picked = select_showcase_shots(
            count=4,
            copywriting="来看高冰飘花翡翠手镯",
            library_path=big_lib,
            history_path=hist_file,
            recent_window=20,
        )
        ids = {s["id"] for s in picked}
        assert len(ids) == 4
        assert ids.isdisjoint(seen), f"Repeated recent shot: {ids & seen}"
        seen.update(ids)
    assert len(seen) == 20


@pytest.mark.asyncio
async def test_copy_brain_seed_snapshot_hydrates_new_machine(tmp_path: Path) -> None:
    from copy_brain.seed_snapshot import DEFAULT_SEED_SNAPSHOT_PATH, import_patterns_snapshot_if_empty

    assert DEFAULT_SEED_SNAPSHOT_PATH.is_file()
    cfg = CopyBrainConfig(db_path=tmp_path / "fresh_cb.db", workspace_dir=tmp_path / "ws")
    store = CopyBrainStore(cfg)
    await store.init()

    first = await import_patterns_snapshot_if_empty(store)
    assert first["loaded"] is True
    assert first["patterns_inserted"] == 125
    assert first["proposals_inserted"] == 1

    # Second call on populated store is a no-op
    second = await import_patterns_snapshot_if_empty(store)
    assert second["loaded"] is False
    assert second["patterns_inserted"] == 0



