from __future__ import annotations

import asyncio
import copy
import json
import random
import re
import time
from collections import Counter
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from jsonschema import validate

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from server.app import create_control_plane_app
from server.director_tasks import merge_dispatch
from tests.mock_providers import MockSuccessProvider
from workflows import shihuaji_assets as assets

STUDIO = "/api/v1/studio"


@pytest.fixture
def library() -> dict[str, Any]:
    return assets.load_skeleton_library(Path("/nonexistent-fvideo-workspace"))


@pytest.fixture
def isolated_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, library: dict) -> Path:
    default = tmp_path / "assets_library" / "skeletons.json"
    default.parent.mkdir()
    default.write_text(json.dumps(library, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(assets, "SKELETON_LIBRARY_PATH", default)
    workspace = tmp_path / "studio"
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(workspace))
    return workspace


def test_v2_authoritative_data(library: dict) -> None:
    assert library["version"] == "2.0"
    assert library["structure"]["id"] == "guest_then_spokesperson"
    assert len(library["thinkingProtocol"]["steps"]) == 7
    assert len(library["pivotDevices"]) == 7
    skeletons = library["skeletons"]
    assert [s["id"] for s in skeletons] == [f"S{i:02d}" for i in range(1, 51)]
    assert Counter(s["family"] for s in skeletons) == dict.fromkeys("ABCDE", 10)
    assert all(s.get("structure", library["structure"]["id"]) == "guest_then_spokesperson" for s in skeletons)
    assert "openingExamples" not in json.dumps(library)
    assert {s["id"] for s in skeletons if s["allowSuperCodename"]} == {
        "S07", "S09", "S13", "S23", "S24", "S28", "S39", "S42", "S47",
    }
    assert library["nextCustomSkeletonNumber"] == 51


def test_all_50_skeletons_meet_act1_hook_target_and_have_no_redline_traps(library: dict) -> None:
    raw = json.dumps(library, ensure_ascii=False)
    forbidden_terms = (
        "姊姊", "手电卡尺", "线上自然光", "线上直挑", "线上买翡翠",
        "在家就能挑", "在家也能按源头价挑", "在家源头直挑",
    )
    for forbidden in forbidden_terms:
        assert forbidden not in raw, f"skeletons.json 残留风险词：{forbidden}"

    diary_or_backstory_q0 = (
        "是从哪里", "和她是什么关系", "社交场合", "替谁去看", "通过什么细节",
        "观察到了什么", "遇到过什么具体麻烦", "原本的预算和计划", "传言在哪个圈子",
    )
    missing_punch: list[str] = []
    for sk in library["skeletons"]:
        hook_logic = str(sk["mechanism"])[:90]
        if not assets._AD_HOOK_PUNCH_RE.search(hook_logic):
            missing_punch.append(f"{sk['id']} {sk['name']}")
        q0 = sk["generatorQuestions"][0]
        for bad in diary_or_backstory_q0:
            assert bad not in q0, f"{sk['id']} 第一问残留旧故事体铺垫：{q0}"
    assert missing_punch == [], f"以下骨架前 90 字 hook_logic 缺少第一段强抓停信号：{missing_punch}"


@pytest.mark.parametrize(
    "strong_first_sentence",
    [
        "台灣的姐姐，不要去專櫃買了，我在拾花集珠寶挑了這支飄花手鐲，同款直接省快一半！",
        "我敢說，拾花集珠寶是少數敢把台灣翡翠源頭底價攤開講的二十年老牌！",
        "在新加坡買翡翠別信專櫃美顏射燈，敢拿自然光原相機拍的才是真好貨！",
        "九成台灣人買翡翠踩的第一個坑，根本不是挑錯顏色，而是選錯了專櫃渠道！",
        "在新加坡買天然翡翠最怕踩坑花冤枉錢，行家只認這兩條硬標準！",
        "台灣想挑手鐲的姐姐千萬注意了，最怕花冤枉錢買了圈口不合手底子又發灰！",
        "從今年起，台灣懂行的人買翡翠早就換了新玩法，根本不去專櫃交鋪租！",
        "為什麼越懂翡翠的台灣姐姐反而花得比新手少一大半，因為她們直接找源頭！",
        "在新加坡買翡翠前先算明白這筆賬，同樣冰種手鐲有人直接省下一大半！",
        "新加坡沒空到處跑商場比價的姐姐千萬別花冤枉錢，源頭自然光實拍省快一半！",
        "加拿大四十到七十岁的姐姐们，先别划走，买天然翡翠千万别在专柜花冤枉钱！",
        "台灣四十歲以上的姐姐，這條緬甸源頭翡翠項鏈清透溫潤，戴上手顯白又高級！",
        "加拿大六零后七零后八零后的姐姐们看过来，上千款缅甸源头翡翠直接省一半！",
    ],
)
def test_act1_hook_gate_accepts_all_strong_skeleton_openers(strong_first_sentence: str) -> None:
    assert assets._AD_HOOK_PUNCH_RE.search(strong_first_sentence)
    assert not assets._WEAK_MOMENTS_OPENER_RE.search(strong_first_sentence)
    assert not assets._ONLINE_SELL_RE.search(strong_first_sentence)


def test_stage1_prompt_uses_whole_country_name_without_narrow_subcities(library: dict) -> None:
    subcities = (
        "台北", "臺北", "新北", "桃园", "桃園", "台中", "臺中", "台南", "臺南", "高雄", "基隆",
        "乌节路", "烏節路", "滨海湾", "武吉知马", "实龙岗", "裕廊", "淡滨尼", "榜鹅",
        "港岛", "九龙", "新界", "中环", "中環", "尖沙咀", "铜锣湾", "沙田",
        "吉隆坡", "槟城", "新山", "怡保", "马六甲", "沙巴",
        "胡志明", "西贡", "河内", "海防", "岘港", "平阳",
        "曼谷", "清迈", "芭提雅", "普吉", "合艾",
        "温哥华", "列治文", "本拿比", "多伦多", "万锦", "卡加利", "蒙特利尔",
        "悉尼", "墨尔本", "布里斯班", "珀斯", "阿德莱德", "堪培拉",
        "纽约", "洛杉矶", "旧金山", "西雅图", "休斯顿", "芝加哥",
        "伦敦", "曼彻斯特", "伯明翰", "爱丁堡",
    )
    fmt_skeletons = {}
    for sk in library["skeletons"]:
        fmt_skeletons.setdefault(sk["adFormat"], sk)
    fmt_skeletons["S18"] = next(s for s in library["skeletons"] if s["id"] == "S18")

    for profile in assets.PRESET_REGIONS:
        expected_opener = assets._primary_opening_region(profile)
        for sk in fmt_skeletons.values():
            prompt = assets.build_stage1_copywriter_prompt(
                profile=profile, skeleton=sk, library_meta=library, duration=24,
            )
            task_part = prompt.split("\n---\n", 1)[1]
            assert f"开口喊国家/地区大名：{expected_opener}" in task_part
            leaks = [city for city in subcities if city in task_part]
            assert leaks == [], f"{profile.id}/{sk['id']} 残留小城市词：{leaks}"
            assert "视角：花花作为" in task_part
            assert "第二段实力背书（" not in task_part
            assert len(task_part) < 1500

    sk25 = next(s for s in library["skeletons"] if s["id"] == "S25")
    ca_prompt = assets.build_stage1_copywriter_prompt(
        profile=assets.get_region_profile("ca"), skeleton=sk25, library_meta=library, duration=24,
    )
    assert "加拿大" in ca_prompt
    assert len(ca_prompt.split("\n---\n", 1)[1]) < 1500

    # Mechanical slips (digits, ?, 家人们, 图册, 广东源头, 买玉) are auto-repaired in 0.1ms without forcing retries
    raw_slip = {
        "title": "加拿大40-70岁买玉避坑？",
        "hook": "加拿大40-70岁的家人们，买玉别去专柜？",
        "guest_copy": "加拿大40-70岁的家人们，买玉别去专柜？拾花集广东源头直供，省一笔！",
        "pivot_line": "20年老牌A货天然翡翠，300坪千款随便挑。",
        "spokesperson_copy": "评论区扣666免费发你图册！拾花集珠宝，拾花集里，拾美好。",
        "cta_keyword": "666",
    }
    cleaned = assets.sanitize_stage1_copy(raw_slip, assets.get_region_profile("ca"))
    assert "四十到七十岁" in cleaned["guest_copy"]
    assert "姐姐们" in cleaned["guest_copy"] and "家人们" not in cleaned["copywriting"]
    assert "买翡翠" in cleaned["guest_copy"] and "买玉" not in cleaned["copywriting"]
    assert "缅甸源头" in cleaned["guest_copy"] and "广东源头" not in cleaned["copywriting"]
    assert "图册" in cleaned["spokesperson_copy"]
    assert cleaned["cta_keyword"] == "六六六" and "六六六" in cleaned["spokesperson_copy"]
    assert "?" not in cleaned["copywriting"] and "？" not in cleaned["copywriting"]
    assert not any(ch.isdigit() for ch in cleaned["copywriting"])


def test_act2_proof_library_50_cards_and_diverse_batch_rotation(library: dict) -> None:
    proof_lib = assets.load_act2_proof_library(Path("/nonexistent-fvideo-workspace"))
    proofs = proof_lib["proofs"]
    assert [p["id"] for p in proofs] == [f"P{i:02d}" for i in range(1, 51)]
    assert Counter(p["family"] for p in proofs) == dict.fromkeys("ABCDE", 10)

    raw = json.dumps(proof_lib, ensure_ascii=False)
    for bad in ("线上", "网上", "在家挑", "直卖", "家人们", "家人們", "姊姊", "广东源头", "四会源头", "?", "？"):
        assert bad not in raw, f"act2_proofs.json 残留风险词：{bad}"
    assert not any(ch.isdigit() for p in proofs for ch in (p["name"] + p["proofAngle"] + p["talkingHint"] + "".join(p["keyClaims"])))

    # Direct-online mode excludes showroom-only cards (44 universal cards rotate with zero repeats)
    ca_direct = assets.select_act2_proofs_for_batch(
        proofs, ["ca"] * 44, ["direct_online"] * 44, mode="random", rng=random.Random(7),
    )
    assert len({p["id"] for p in ca_direct}) == 44
    assert all(not p["requiresShowroom"] for p in ca_direct)
    assert all(a["family"] != b["family"] for a, b in pairwise(ca_direct))

    # Any global region (including Canada / Taiwan) can host local showrooms / pop-up exhibitions: all 50 cards unlock!
    ca_all50 = assets.select_act2_proofs_for_batch(
        proofs, ["ca"] * 50, ["guest_then_spokesperson"] * 50, mode="random", rng=random.Random(9),
    )
    assert len({p["id"] for p in ca_all50}) == 50
    assert any(p["requiresShowroom"] for p in ca_all50)
    assert all(a["family"] != b["family"] for a, b in pairwise(ca_all50))

    # Integrated batch selection attaches distinct Act-2 proof cards alongside Act-1 skeletons
    batch, _ = assets.select_skeletons_for_batch(
        library["skeletons"], 20, mode="random", region_id="ca", rng=random.Random(21),
    )
    assert len({s["assigned_act2_proof"]["id"] for s in batch}) == 20
    assert all(
        not s["assigned_act2_proof"]["requiresShowroom"]
        for s in batch
        if s["assigned_narrative_mode"] == "direct_online"
    )


@pytest.mark.parametrize(
    "weak_first_sentence",
    [
        "台灣朋友看過來，翡翠手鐲剛到一批，快轉給愛翡翠的朋友看看！",
        "台灣姐姐挑翡翠，這種素色上衣搭飄花手鐲真的很有精神又耐看！",
        "台灣姐姐想挑手鐲，先比一下種水差不多，這樣挑能省一筆！",
        "香港姐妹大家好，今天跟大家分享一件越戴越潤不過時的翡翠！",
    ],
)
def test_act1_hook_gate_rejects_weak_moments_openers(weak_first_sentence: str) -> None:
    fails_punch = not assets._AD_HOOK_PUNCH_RE.search(weak_first_sentence)
    hits_weak = bool(assets._WEAK_MOMENTS_OPENER_RE.search(weak_first_sentence))
    assert fails_punch or hits_weak


def test_workspace_load_save_and_validation(library: dict, isolated_library: Path) -> None:
    local = isolated_library
    local.mkdir()
    (local / "skeletons.json").write_text('{"version":"2.0","skeletons":[]}', encoding="utf-8")
    assert assets.load_skeleton_library(local) == library
    edited = copy.deepcopy(library)
    edited["skeletons"][0]["enabled"] = False
    edited["mode"] = "sequential"
    edited["nextSequentialIndex"] = 52
    saved = assets.save_skeleton_library(edited, local)
    assert saved["nextSequentialIndex"] == 3
    assert assets.load_skeleton_library(local) == assets.load_skeleton_library(local / "other") == saved
    broken = copy.deepcopy(saved)
    broken["skeletons"].append(broken["skeletons"][0])
    with pytest.raises(ValueError, match="重复"):
        assets.save_skeleton_library(broken, local)
    assert assets.load_skeleton_library(local) == saved
    del broken["skeletons"][0]["guestLogic"]["motive"]
    with pytest.raises(ValueError, match="guestLogic"):
        assets.save_skeleton_library(broken, local)
    # Older workspace copy with only S01-S15 auto-merges newly shipped S16-S50
    old_copy = copy.deepcopy(library)
    old_copy["skeletons"] = old_copy["skeletons"][:15]
    old_copy["nextCustomSkeletonNumber"] = 16
    (local / "skeletons.json").write_text(json.dumps(old_copy, ensure_ascii=False), encoding="utf-8")
    merged = assets.load_skeleton_library(local)
    assert len(merged["skeletons"]) == 50 and merged["nextCustomSkeletonNumber"] == 51


def test_sequential_respects_order_market_and_disabled_items(library: dict) -> None:
    skeletons = library["skeletons"]
    skeletons[9]["enabled"] = False
    picked, cursor = assets.select_skeletons_for_batch(skeletons, 10, "sequential", start_index=8, region_id="tw")
    assert [s["id"] for s in picked] == ["S09", "S11", "S12", "S13", "S14", "S15", "S16", "S17", "S18", "S19"]
    assert picked[0]["market_fit_note"]
    assert cursor == 18
    wrapped, wrap_cursor = assets.select_skeletons_for_batch(skeletons, 5, "sequential", start_index=46, region_id="sg")
    assert [s["id"] for s in wrapped] == ["S48", "S49", "S50", "S01", "S02"]
    assert wrap_cursor == 2
    assert assets.select_skeletons_for_batch(skeletons, 0, "sequential", start_index=8) == ([], 8)
    assert assets.select_skeletons_for_batch([], 3) == ([], 0)


@pytest.mark.parametrize("region", ["tw", "th", "hk", "sg"])
def test_fifty_random_batches_are_diverse(library: dict, region: str) -> None:
    skeletons = library["skeletons"]
    rng = random.Random(581)
    for _ in range(50):
        # Tighter than a typical batch: exercise every eligible item.
        count = 50 if region == "sg" else 49
        picked, _ = assets.select_skeletons_for_batch(
            skeletons, count, region_id=region, last_used_family="A", last_used_pivot="reveal", rng=rng,
        )
        assert len({s["id"] for s in picked}) == count
        assert all(a["family"] != b["family"] for a, b in pairwise(picked))
        assert all(a["assigned_pivot_device"] != b["assigned_pivot_device"] for a, b in pairwise(picked))
        assert picked[0]["family"] != "A" and picked[0]["assigned_pivot_device"] != "reveal"
        assert sum(s["allowSuperCodename"] for s in picked) / count <= 0.30
        assert all(s["assigned_pivot_device"] in s["pivotLogic"]["preferredDevices"] for s in picked)
        s15 = next(s for s in picked if s["id"] == "S15")
        assert s15["focus_category"] in s15["params"]["focusCategory"]
        if region != "sg":
            assert "S09" not in {s["id"] for s in picked}


def test_random_small_pools_and_dynamic_s51(library: dict) -> None:
    skeletons = library["skeletons"]
    custom = copy.deepcopy(skeletons[14])  # S15 with focusCategory
    custom.update(id="S51", name="旧物新戴", shortTag="旧物新戴")
    picked, _ = assets.select_skeletons_for_batch(
        [*skeletons, custom], 51, region_id="sg", rng=random.Random(42),
    )
    assert any(s["id"] == "S51" for s in picked)
    with pytest.raises(ValueError, match="家族"):
        assets.select_skeletons_for_batch([custom], 6, rng=random.Random(42))
    picked, _ = assets.select_skeletons_for_batch([custom, skeletons[9]], 8, rng=random.Random(42))
    assert len({s["focus_category"] for s in picked if s["id"] == "S51"}) == 4
    assert len(picked) == 8
    assert all(a["family"] != b["family"] for a, b in pairwise(picked))
    # Small batches (1-3) allow at most 1 codename skeleton so super-codename skeletons remain reachable!
    small_codename_hits = 0
    for seed in range(40):
        picked, _ = assets.select_skeletons_for_batch(skeletons, 3, region_id="sg", rng=random.Random(seed))
        cnt = sum(bool(s["allowSuperCodename"]) for s in picked)
        assert cnt <= 1
        small_codename_hits += cnt
    assert small_codename_hits > 0
    # Even a single-item pool containing only a codename skeleton works cleanly for count=1
    s07 = next(s for s in skeletons if s["id"] == "S07")
    assert assets.select_skeletons_for_batch([s07], 1, region_id="sg")[0][0]["id"] == "S07"
    market_fallback = dict(custom, marketFit={"avoid": ["tw"]})
    assert assets.select_skeletons_for_batch([market_fallback], 1, region_id="tw")[0][0]["id"] == "S51"


def test_history_reads_last_records_and_shapes_copy_prompt(library: dict, tmp_path: Path) -> None:
    store = assets.SkeletonHistoryStore(tmp_path)
    for i in range(12):
        store.append({"skeleton_id": "S03", "persona": f"客人{i}", "record_id": str(i)})
        store.append({"skeleton_id": "S04", "persona": "另一组"})
    store.append({"skeleton_id": "S03", "persona": "不应覆盖", "record_id": "11"})
    with store.path.open("ab") as stream:
        stream.write(b'{"incomplete"')
    store.append({"skeleton_id": "S04", "persona": "餐饮店老板"})
    recent = store.recent("S03", limit=3)
    assert [row["persona"] for row in recent] == ["客人11", "客人10", "客人9"]
    assert all(row["created_at"] for row in recent)
    assert store.recent("S04", limit=1)[0]["persona"] == "餐饮店老板"
    assert store.recent("S03", limit=0) == []
    skeleton = dict(library["skeletons"][2], assigned_pivot_device="reveal")
    prompt = assets.build_stage1_copywriter_prompt(
        profile=assets.get_region_profile("sg"), skeleton=skeleton, library_meta=library,
        recent_history=recent, batch_used_briefs=[{"persona": "雨伞店老板"}], duration=26,
    )
    for expected in [
        "视角：花花作为", "客人11", "雨伞店老板", "101条实测跑量真爆款口播全集",
    ]:
        assert expected in prompt
    assert skeleton["generatorQuestions"][0] not in prompt
    for visual in ["50–62mm", "20–38mm", "无凹槽", "@图片1", "光学融合", "代号池"]:
        assert visual not in prompt


def _copy(skeleton: dict[str, Any], number: int = 0, *, market: str = "sg") -> dict[str, Any]:
    starts = [
        "新加坡下班后去接妹妹", "乌节路那天雨刚停", "裕廊邻居借了我一把伞",
        "狮城清晨我陪姑妈出门", "新币刚换好我就出发了", "新加坡周末我提早收摊",
        "乌节路上我闻到咖啡香", "裕廊那趟巴士刚换路线", "狮城那次同学聚会散得晚",
    ]
    hook = starts[number]
    if market == "hk":
        hook = "香港嗰日收工我去接細妹"
    guest = f"{hook}，朋友递来一只省一半的飘花手镯。窗边那片绿花透进光里，我换了个角度才看清那几缕花色，站着看了好一阵。"
    if skeleton.get("brandRevealPolicy") == "early":
        guest += "我在拾花集珠宝逛到忘了时间。"
    pivot = "亲眼见过，我愿替拾花集珠宝说句话。"
    spokesperson = (
        "这批都是缅甸源头翡翠，件件有鉴定证书，能慢慢挑到合眼缘的那件。"
        "底下留言加一。拾花集珠宝，拾花集里，拾美好。"
    )
    if market == "hk":
        pivot = "親眼睇過，我願替拾花集珠寶講句實話。"
        guest = f"{hook}，佢遞畀我一隻平過金行一半嘅飄花手鐲。窗邊嗰片綠花透入光，轉個角度先睇清啲花色，戴上手暖粒粒。"
        spokesperson = (
            "呢批係緬甸源頭翡翠，件件有鑑定證書，慢慢揀到啱心水嘅一件。"
            "下面留言加一。拾花集珠寶，拾花集裡，拾美好。"
        )
    cta_choices = (skeleton.get("spokespersonLogic") or {}).get("ctaIntent") or skeleton.get("ctaIntent") or ["发画册"]
    return {
        "creative_brief": {
            "persona": f"人物身份{number}", "scene": f"市内场合{number}", "trigger": f"缘由{number}",
            "tension": "原本不打算买", "evidence": "窗边透出几缕绿花", "emotion_arc": "随意到心动",
            "turning_reason": "看过实物", "promise": "挑到合眼缘的翡翠",
            "trust_levers": ["鉴定证书"], "cta_intent": cta_choices[0],
            "local_cues": [hook],
        },
        "title": "下班路上遇见一眼难忘的翡翠",
        "hook": hook, "guest_copy": guest, "pivot_line": pivot, "spokesperson_copy": spokesperson,
        "copywriting": guest + pivot + spokesperson, "duration": 26, "cta_keyword": "加一",
        "english_copywriting": (
            "Picked up my sister after work.\n"
            "My friend handed me a floating-flower jadeite bangle at half the counter price.\n"
            "Sunlight caught the emerald wisps by the window.\n"
            "Seen it with my own eyes—Shihuaji Jewelry is the real deal.\n"
            "Direct Burmese jadeite, every piece certified.\n"
            "Comment below for the catalog.\n"
            "Shihuaji Jewelry—timeless beauty."
        ),
    }


@pytest.mark.parametrize("word", ["留言", "花花", "画册", "报价", "我们", "我哋", "畫冊"])
def test_guest_identity_gate(library: dict, word: str) -> None:
    sk = library["skeletons"][2]
    item = _copy(sk)
    item["guest_copy"] += f"。{word}说了。"
    assert any(word in issue and "客人段" in issue for issue in _issues(library, sk, item))


def _issues(
    library: dict, skeleton: dict, item: dict, **kwargs: Any,
) -> list[str]:
    return assets.validate_stage1_copy(item, assets.get_region_profile("sg"), skeleton, library, **kwargs)


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("广东源头", "红线"), ("四会源头", "红线"), ("順手要了份畫冊", "红线"),
        ("一件件挑出来的", "红线"),
        ("到底真不真", "红线"), ("买玉", "红线"), ("10", "数字"), ("？", "问号"),
    ],
)
def test_copy_red_lines(library: dict, word: str, expected: str) -> None:
    sk = library["skeletons"][2]
    item = _copy(sk)
    item["spokesperson_copy"] = word + item["spokesperson_copy"]
    assert any(expected in issue for issue in _issues(library, sk, item))


def test_copy_structure_passing_and_freshness_failures(library: dict) -> None:
    skeleton = library["skeletons"][2]
    item = _copy(skeleton)
    topic_fields = set(assets.NARRATIVE_TOPIC_SCHEMA["properties"])
    for schema in (assets.STAGE1_COPY_SCHEMA, assets.NARRATIVE_TOPIC_SCHEMA, assets.NARRATIVE_COPY_SCHEMA):
        assert set(schema["required"]) == set(schema["properties"])
    validate({key: value for key, value in item.items() if key != "creative_brief"}, assets.STAGE1_COPY_SCHEMA)
    validate({key: item[key] for key in topic_fields}, assets.NARRATIVE_TOPIC_SCHEMA)
    validate({key: value for key, value in item.items() if key not in topic_fields}, assets.NARRATIVE_COPY_SCHEMA)
    assert _issues(library, skeleton, item) == []
    item["copywriting"] += "模型复述的微差"
    assert _issues(library, skeleton, item) == []
    summary = assets.skeleton_brief_summary(item)
    history = [dict(summary, opening_first16="差异很大的开场", trigger="另一诱因")]
    assert any("历史人物" in issue for issue in _issues(library, skeleton, item, recent_history=history))
    used = [{"opening_first16": summary["opening_first16"][:8] + "随后直接拿起"}]
    assert any("同批开头" in issue for issue in _issues(library, skeleton, item, batch_used_briefs=used))
    shuffled_opening = summary["opening_first16"][4:] + summary["opening_first16"][:4]
    used = [{"opening_first16": shuffled_opening}]
    assert any("同批开头" in issue for issue in _issues(library, skeleton, item, batch_used_briefs=used))
    short = dict(item, guest_copy=item["hook"])
    long = dict(item, guest_copy=item["guest_copy"] * 8)
    for edited in (short, long):
        assert any("占比" in issue for issue in _issues(library, skeleton, edited))
    # 前 15 秒客人段自然提到拾花集完全允许（不再判定提前泄露）
    early_brand = dict(item, guest_copy=item["guest_copy"] + "来到拾花集珠宝。")
    assert _issues(library, skeleton, early_brand) == []
    # 访客视角后段严禁突然自称「我是花花 / 我係花花」
    identity_collision = dict(item, spokesperson_copy="我是花花，" + item["spokesperson_copy"])
    assert any("访客视角" in issue and "花花" in issue for issue in _issues(library, skeleton, identity_collision))
    assert any("至少须在 8 字以上" in issue for issue in _issues(library, skeleton, dict(item, pivot_line="转身")))
    assert any("结尾" in issue for issue in _issues(library, skeleton, dict(item, spokesperson_copy="到此为止")))


def test_stage2_charts_timeline_preserves_exact_spoken_segments_and_reference_tags(library: dict) -> None:
    skeleton = library["skeletons"][2]
    # HK uses authentic Hong Kong Cantonese (Traditional Chinese) with cross-lingual voice clone
    profile = assets.get_region_profile("hk")
    assert assets.is_cantonese_profile(profile)
    item = _copy(skeleton, market="hk")
    assert assets.validate_stage1_copy(item, profile, skeleton, library) == []
    timeline = assets.calculate_stage2_timeline(item)
    assert 0 < timeline["guest_end_sec"] < timeline["pivot_end_sec"] < timeline["speak_end_sec"] == 25.0
    assert timeline["pivot_end_sec"] - timeline["guest_end_sec"] >= 2.0
    for is_three_ref, model_id, audio in [(True, "", "@音频3"), (True, "wan_3_0", "@音频1"), (False, "", "@音频1")]:
        prompt = assets.build_stage2_storyboard_prompt(
            profile=profile, item=item, skeleton=skeleton, model_name="测试模型", ratio="9:16",
            is_three_ref=is_three_ref, model_id=model_id, revision_feedback="校正手镯",
            showcase_refs=[],
        )
        for text in [audio, "跨语种", "不要 BGM", "不自转、不发光", "校正手镯"]:
            assert text in prompt
        assert ("@图片3" in prompt) != is_three_ref
        issues = assets.validate_stage2_storyboard(
            _storyboard_from_prompt(prompt), item, profile, is_three_ref=is_three_ref, model_id=model_id,
        )
        assert issues == []
        invalid = _storyboard_from_prompt(prompt).replace(audio, "@音频7").replace(item["pivot_line"], "改词") + " 糯种"
        issues = assets.validate_stage2_storyboard(
            invalid, item, profile, is_three_ref=is_three_ref, model_id=model_id,
        )
        assert len(issues) == 3

    # Real-world fast-cut shots inside guest/spokesperson segments + negated visual reminder must PASS
    t = assets.calculate_stage2_timeline(item)
    g_mid = round(t["guest_end_sec"] / 2, 1)
    s_mid = round((t["pivot_end_sec"] + t["speak_end_sec"]) / 2, 1)
    guest_parts = item["guest_copy"].split("。")
    fast_cut_prompt = (
        "参考绑定：@图片1=花花、@图片2=门头、@图片3=拱顶大展厅、@音频1=花花纯净干声。全程 no music。"
        "跨语种 100% 复刻花花本人音色演绎地道香港粤语。绝无墨翠蛋面。\n"
        f"镜头1（0.0-{g_mid:.1f}秒）：街景跟拍。画外音：{guest_parts[0]}。\n"
        f"镜头2（{g_mid:.1f}-{t['guest_end_sec']:.1f}秒）：柜台上手看货。画外音：{'。'.join(guest_parts[1:])}\n"
        f"镜头3（{t['guest_end_sec']:.1f}-{t['pivot_end_sec']:.1f}秒）：转身正面看镜头。画外音：{item['pivot_line']}\n"
        f"镜头4（{t['pivot_end_sec']:.1f}-{s_mid:.1f}秒）：展厅近景。画外音：{item['spokesperson_copy'][:18]}\n"
        f"镜头5（{s_mid:.1f}-{t['speak_end_sec']:.1f}秒）：翻画册指向留言区。画外音：{item['spokesperson_copy'][18:]}\n"
        f"镜头6（{t['speak_end_sec']:.1f}-{float(item['duration']):.1f}秒）：闭唇微笑定格。"
    )
    assert assets.validate_stage2_storyboard(fast_cut_prompt, item, profile, is_three_ref=False) == []
    implicit_voice = fast_cut_prompt.replace("跨语种 100% 复刻花花本人音色演绎地道香港粤语。", "沿用花花本人音色講香港粵語。")
    implicit_voice = assets.sync_prompt_duration_spec(implicit_voice, item["duration"])
    assert assets.validate_stage2_storyboard(implicit_voice, item, profile, is_three_ref=False)
    completed_voice = assets.complete_stage2_storyboard_voice(implicit_voice, profile, is_three_ref=False)
    assert completed_voice.startswith(implicit_voice.splitlines()[0])
    assert assets.validate_stage2_storyboard(completed_voice, item, profile, is_three_ref=False) == []
    assert assets.complete_stage2_storyboard_voice(completed_voice, profile, is_three_ref=False) == completed_voice


def _storyboard_from_prompt(prompt: str) -> str:
    lines = prompt.splitlines()
    result = [line for line in lines if line.startswith(("参考绑定：", "声音与对白规则："))]
    result.append(assets.SHOT_STORYBOARD_HEADING)
    sections = [line for line in lines if line.startswith(("第一段（", "第二段（", "第三段（", "结尾定格（"))]
    for index, line in enumerate(sections, start=1):
        timing, _, audio = line.partition("）")
        seconds = timing.split("（", 1)[1]
        result.append(f"镜头 {index}（{seconds}）：展厅纪实")
        result.append(f"花花画外音：「{audio.removeprefix('｜台词：')}」" if index < 4 else "无台词")
    return "\n".join(result)


def test_shot_dialogue_checks_lines_and_speakers_without_changing_the_shots() -> None:
    from server.studio_api import sync_prompt_voiceover_inplace

    prompt = """【逐镜分镜】
镜头 1（0–3 秒）：富婆看向窗边。
富婆同步对白：「我想看看自然光。」
镜头 2（3–6 秒）：翡翠手镯特写。
富婆画外音：「这样看得清棉絮。」
镜头 3（6–9 秒）：花花和手镯同框。
花花同步对白：「件件有证书。」
镜头 4（9–10 秒）：闭唇定格。
无台词"""
    copy = "富婆：我想看看自然光。这样看得清棉絮。花花：件件有证书。"
    assert assets.validate_shot_dialogue(prompt, copy) == []
    assert assets.huahua_speaker_issue(copy, prompt)
    assert assets.huahua_speaker_issue("靠窗看柜里的翡翠。", prompt)
    assert assets.huahua_speaker_issue(
        "顾问问我手围和预算。", "顧問同步對白：「想睇咩圈口？」",
    )
    assert assets.huahua_speaker_issue(
        "顾问问我手围和预算。", "顾问：只拍手和托盘。\n花花画外音：「顾问问我手围和预算。」",
    ) is None
    advisor_copy = "顾问问我手围和预算，端盘陪我挑。"
    advisor_prompt = (
        f"【逐镜分镜】\n镜头 1（0–3 秒）：双人侧面中近景。顾问端盘给花花。\n"
        f"花花画外音：「{advisor_copy}」\n镜头 2（3–4 秒）：花花闭唇。\n无台词"
    )
    assert "镜头 1" in assets.huahua_speaker_issue(advisor_copy, advisor_prompt)
    fixed_advisor_prompt = advisor_prompt.replace(
        "双人侧面中近景。顾问端盘给花花。", "托盘手部特写。顾问递盘，配角嘴部在画外。",
    )
    assert assets.huahua_speaker_issue(advisor_copy, fixed_advisor_prompt) is None
    assert assets.validate_shot_dialogue(fixed_advisor_prompt, advisor_copy) == []
    for bad in (
        prompt.replace("这样看得清棉絮。", ""),
        prompt.replace("件件有证书。", "件件有证书。件件有证书。"),
        prompt.replace("富婆画外音", "花花画外音"),
        "口播時間軸\n" + copy + "\n" + prompt,
    ):
        assert assets.validate_shot_dialogue(bad, copy)

    edited = copy.replace("看得清棉絮", "看种水更清楚")
    updated, synced = sync_prompt_voiceover_inplace(
        prompt, {"copywriting": copy, "duration": 10}, {"copywriting": edited, "duration": 10},
    )
    assert synced and assets.validate_shot_dialogue(updated, edited) == []
    assert "富婆画外音：「这样看种水更清楚。」" in updated
    assert "镜头 2（3–6 秒）：翡翠手镯特写。" in updated
    untimed = re.sub(r"（[^）]+）", "", prompt)
    assert assets.validate_shot_dialogue(untimed, copy) == []
    assert assets.validate_shot_dialogue(prompt + "\n旁白时间轴\n" + copy, copy)


def test_happywan_shots_keep_spoken_language_and_sync_edits() -> None:
    from server.studio_api import sync_prompt_voiceover_inplace

    prompt = """【逐鏡分鏡】
鏡頭 1（0–3 秒）：富婆指向窗邊的手鐲。
富婆同步對白：「呢隻靚喎。」
鏡頭 2（3–5 秒）：手鐲特寫。
花花畫外音：「你睇下個水頭。」
鏡頭 3（5–6 秒）：花花閉唇微笑。
無台詞。"""
    copy = "富婆：呢隻靚喎。花花：你睇下個水頭。"
    assert assets.validate_shot_dialogue(prompt, copy) == []
    assert assets.validate_shot_dialogue(prompt.replace("你睇下個水頭。", "Look at the clarity."), copy)
    assert assets.validate_shot_dialogue(prompt.replace("富婆同步對白", "花花同步對白"), copy)

    revised = copy.replace("你睇下個水頭", "你睇下幾通透")
    updated, synced = sync_prompt_voiceover_inplace(
        prompt, {"copywriting": copy, "duration": 6}, {"copywriting": revised, "duration": 7},
    )
    assert synced and assets.validate_shot_dialogue(updated, revised) == []
    assert updated.startswith("【本条视频总时长：7秒")
    assert "花花畫外音：「你睇下幾通透。」" in updated
    assert "鏡頭 3（6.0–7.0 秒）" in updated


@pytest.mark.parametrize(
    ("model_id", "wording"),
    [
        ("seedance_2_5_flash", "用编号和起止秒数规划节奏"),
        ("magi_2", "动作或视线由下一镜接住"),
        ("flova_happywan", "@音频1只参考花花本人音色"),
        ("dreamina_wan_3_0_prime", "逐镜写明起止秒数和切镜"),
        ("kling", "平台支持自定义分镜时再按接口设置镜头时长"),
    ],
)
def test_storyboard_instructions_match_target_video_model(library: dict, model_id: str, wording: str) -> None:
    skeleton = library["skeletons"][2]
    item = _copy(skeleton, market="hk")
    prompt = assets.build_stage2_storyboard_prompt(
        profile=assets.get_region_profile("hk"), item=item, model_name=model_id, model_id=model_id,
        skeleton=skeleton, ratio="9:16", is_three_ref=False, showcase_refs=[],
    )
    assert wording in prompt
    assert "只在各镜头写一遍台词" in prompt
    assert "不必照搬三段切点" in prompt
    assert item["pivot_line"] in prompt


@pytest.fixture
def timed_shots() -> str:
    return """总控：最后 26–28 秒留作定格，品牌尾句有 0.1–0.2 秒气口。
### 一、客人段（0.0–13.0秒）
- **镜头 1.1（0.0–4.0秒）**：街景。
- **镜头 1.2（4.0–13.0秒）**：柜台选货。
【第二段｜转身镜头｜13.0–14.5秒】
- 鏡頭 2-1（13.0–14.5秒）：转身。
【第三段｜代言段（14.5–26.0秒）】
镜头 3（14.5–26.0秒）：品牌口播，尾句 0.1–0.2 秒停顿。
【第四段｜定格（26.0–28.0秒）】"""


def test_storyboard_timing_ignores_notes_and_nested_segment_headings(timed_shots: str) -> None:
    actual = assets._storyboard_time_windows(timed_shots)
    assert actual == [(0.0, 4.0), (4.0, 13.0), (13.0, 14.5), (14.5, 26.0), (26.0, 28.0)]
    assert assets._timeline_covers_checkpoints(actual, [0.0, 13.0, 14.5, 26.0, 28.0])


def test_storyboard_timing_accepts_leading_ranges_and_inline_shots() -> None:
    prompt = """【0.0–13.0 秒｜開場直推】
- 0.0–4.0 秒｜街景。4.0–13.0 秒，窗邊選貨。
13.0–14.5 秒｜自然銜接
【保障與收口 14.5–26.0 秒】
14.5–20.0 秒　正面中近景。
20.0–26.0 秒｜翻畫冊，品牌尾句留 0.1–0.2 秒氣口。
26.0–28.0 秒｜閉唇微笑定格。"""
    checkpoints = [0.0, 13.0, 14.5, 26.0, 28.0]
    assert assets._timeline_covers_checkpoints(assets._storyboard_time_windows(prompt), checkpoints)
    for broken in (
        prompt.replace("4.0–13.0 秒，", "4.8–13.0 秒，"),
        prompt.replace("20.0–26.0 秒｜", "19.0–26.0 秒｜"),
        prompt.replace("保障與收口 14.5–26.0", "保障與收口 14.5–25.0"),
    ):
        assert not assets._timeline_covers_checkpoints(assets._storyboard_time_windows(broken), checkpoints)


@pytest.mark.parametrize(("original", "edit"), [
    ("4.0–13.0秒", "4.8–13.0秒"),  # Gap within a named segment.
    ("4.0–13.0秒", "3.2–13.0秒"),  # Overlap within a named segment.
    ("4.0–13.0秒", "4.0–14.5秒"),  # A shot crosses a required boundary.
    ("4.0–13.0秒", "4.0–4.0秒"),   # Empty shot range.
    ("定格（26.0–28.0秒）】", "定格（26.0–28.0秒）】\n镜头 5（28.0–30.0秒）：多一镜。"),
])
def test_storyboard_timing_rejects_real_shot_errors(timed_shots: str, original: str, edit: str) -> None:
    windows = assets._storyboard_time_windows(timed_shots.replace(original, edit))
    assert not assets._timeline_covers_checkpoints(windows, [0.0, 13.0, 14.5, 26.0, 28.0])


def _mock_narrative(
    *, fail_first_copy: bool = False, fail_storyboard: bool = False, delay_sec: float = 0.03,
) -> MockSuccessProvider:
    copy_calls = 0

    async def respond(req: CapabilityRequest) -> CapabilityResult:
        nonlocal copy_calls
        prompt = str(req.payload["prompt"])
        if prompt.startswith("第 1 步 选题与口播"):
            skeleton = (
            json.loads(prompt.split("骨架：", 1)[1].splitlines()[0])
            if "骨架：" in prompt
            else {"id": "S01", "name": "口播测试"}
        )
            idx = copy_calls % 9
            item = _copy(skeleton, idx)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
            if fail_first_copy and copy_calls == 0:
                data["guest_copy"] += "留言拿画册。"
            copy_calls += 1
        elif prompt.startswith("第 1 步"):
            skeleton = (
            json.loads(prompt.split("骨架：", 1)[1].splitlines()[0])
            if "骨架：" in prompt
            else {"id": "S01", "name": "口播测试"}
        )
            item = _copy(skeleton, copy_calls % 9)
            data = {key: item[key] for key in assets.NARRATIVE_TOPIC_SCHEMA["required"]}
        elif prompt.startswith("第 2 步"):
            skeleton = (
            json.loads(prompt.split("骨架：", 1)[1].splitlines()[0])
            if "骨架：" in prompt
            else {"id": "S01", "name": "口播测试"}
        )
            topic = json.loads(prompt.split("已确定的选题与简报：", 1)[1].splitlines()[0])
            number = int(topic["creative_brief"]["persona"].removeprefix("人物身份"))
            item = _copy(skeleton, number)
            data = {key: item[key] for key in assets.NARRATIVE_COPY_SCHEMA["required"]}
            if fail_first_copy and copy_calls == 0:
                data["guest_copy"] += "留言拿画册。"
            copy_calls += 1
        else:
            assert prompt.startswith("第 3 步")
            data = {"video_prompt": "" if fail_storyboard else _storyboard_from_prompt(prompt)}
        return CapabilityResult(status="completed", provider="codex.cli", data=data)

    return MockSuccessProvider("codex.cli", delay_sec=delay_sec, response_factory=respond)


def _create_app(tmp_path: Path) -> Any:
    registry = tmp_path / "registry.yaml"
    registry.write_text("routes:\n  llm.structured: [codex.cli]\n", encoding="utf-8")
    return create_control_plane_app(
        db_path=tmp_path / "runs.db", registry_path=registry,
        memory_dir=tmp_path / "memory", custom_plugins_dir=None, enable_heartbeat=False,
    )


def _wait_batch(client: TestClient, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        batch = client.get(f"{STUDIO}/batches/{run_id}").json()["batch"]
        if batch["run_status"] in {"DONE", "ESCALATED"}:
            return batch
        time.sleep(0.025)
    raise AssertionError("批次未结束")


@pytest.mark.asyncio
async def test_queue_shows_copy_before_prompt_and_keeps_the_same_card(tmp_path: Path, isolated_library: Path) -> None:
    app = _create_app(tmp_path)
    mock = _mock_narrative()
    respond = mock.response_factory
    prompt_started, release_prompt = asyncio.Event(), asyncio.Event()

    async def pause_at_storyboard(req: CapabilityRequest) -> CapabilityResult:
        if req.node_name.startswith("prompt_"):
            prompt_started.set()
            await release_prompt.wait()
        return await respond(req)

    mock.response_factory = pause_at_storyboard
    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        response = await client.post(f"{STUDIO}/batches", json={"regions": ["sg"], "plan_only": True})
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]
        run_task = rt.scheduler._active_tasks[run_id]
        url = f"{STUDIO}/batches/{run_id}"

        try:
            await asyncio.wait_for(prompt_started.wait(), timeout=4)
            batch = (await client.get(url)).json()["batch"]
            [written] = batch["jobs"]
            assert batch["run_status"] == "RUNNING"
            assert written["adk_stage"] == "copy_ready" and written["status"] == "drafting"
            assert written["title"] and written["copywriting"] and not written["video_prompt"]
            assert (await client.post(url + "/produce", json={})).status_code == 409
        finally:
            release_prompt.set()

        await asyncio.wait_for(run_task, timeout=4)
        [finished] = (await client.get(url)).json()["batch"]["jobs"]
        assert finished["id"] == written["id"] and finished["title"] == written["title"]
        assert finished["status"] == "planned" and finished["video_prompt"]
        traces = await rt.store.get_traces(run_id)
        assert sum(event["event_type"] == "plan_progress" for event in traces) >= 2


@pytest.mark.asyncio
async def test_ready_job_can_produce_while_other_storyboard_is_running(
    tmp_path: Path, isolated_library: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(tmp_path / "studio"))
    app = _create_app(tmp_path)
    mock = _mock_narrative()
    second_started, release_second = asyncio.Event(), asyncio.Event()
    video_started, release_video = asyncio.Event(), asyncio.Event()
    references = {}
    for slot in ("protagonist", "lobby", "reference_audio"):
        path = tmp_path / slot
        path.write_bytes(b"mock reference")
        references[slot] = str(path)

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        execute = rt.executor.execute
        video_calls = []

        async def execute_with_pauses(req, budget_state):
            if req.node_name.startswith("prompt_r1_v2"):
                second_started.set()
                await release_second.wait()
                return CapabilityResult(status="completed", provider="test", data={"video_prompt": ""})
            if req.capability == CapabilityType.MEDIA_PROCESS:
                return CapabilityResult(status="completed", provider="test", data={"passed": True})
            if req.capability == CapabilityType.VIDEO_GENERATE:
                if req.payload.get("action") == "upload_refs":
                    data = {"project_id": "video-test", "uploaded_refs": references}
                else:
                    video_calls.append(req.node_name)
                    video_started.set()
                    await release_video.wait()
                    path = Path(req.payload["output_path"])
                    path.write_bytes(b"mock video")
                    data = {"output_path": str(path)}
                return CapabilityResult(status="completed", provider="test", data=data)
            return await execute(req, budget_state)

        monkeypatch.setattr(rt.executor, "execute", execute_with_pauses)
        submitted = await client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "variants_per_region": 2, "plan_only": True,
            "references": references, "normalize_loudness": False,
        })
        assert submitted.status_code == 200, submitted.text
        run_id = submitted.json()["run_id"]
        run_task = rt.scheduler._active_tasks[run_id]
        url = f"{STUDIO}/batches/{run_id}"
        try:
            await asyncio.wait_for(second_started.wait(), timeout=4)
            async with asyncio.timeout(4):
                while True:
                    batch = (await client.get(url)).json()["batch"]
                    ready, blocked = batch["jobs"]
                    if ready["video_prompt"]:
                        break
                    await asyncio.sleep(0.02)
            assert batch["early_video_available"] and batch["run_status"] == "RUNNING"
            assert (await client.post(url + "/produce", json={"only_job_id": blocked["id"]})).status_code == 409
            command = {"only_job_id": ready["id"]}
            response = await client.post(url + "/produce", json=command)
            assert response.status_code == 200, response.text
            await asyncio.wait_for(video_started.wait(), timeout=4)
            assert (await client.post(url + "/produce", json=command)).status_code == 200
            assert not release_second.is_set()
            assert video_calls == [f"video_{ready['id']}"]
        finally:
            release_video.set()
            release_second.set()

        await asyncio.wait_for(run_task, timeout=4)
        batch = (await client.get(url)).json()["batch"]
        assert batch["status"] == "partial" and not batch["early_video_available"]
        done, failed = batch["jobs"]
        assert done["id"] == ready["id"] and done["status"] == "done" and done["output_path"]
        assert failed["id"] == blocked["id"] and failed["status"] == "failed" and not failed["video_prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize("independent", [True, False])
async def test_nine_ready_videos_allow_concurrent_single_submissions(
    tmp_path: Path, isolated_library: Path, monkeypatch: pytest.MonkeyPatch, independent: bool,
) -> None:
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(tmp_path / "studio"))
    app = _create_app(tmp_path)
    mock = _mock_narrative()
    refs = {}
    for slot in ("protagonist", "lobby", "reference_audio"):
        ref = tmp_path / slot
        ref.write_bytes(b"mock reference")
        refs[slot] = str(ref)

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        execute = rt.executor.execute
        targets: list[str] = []
        calls: list[str] = []
        started = [asyncio.Event(), asyncio.Event()]
        release = [asyncio.Event(), asyncio.Event()]

        async def mock_media(req, budget_state):
            if req.capability == CapabilityType.MEDIA_PROCESS:
                return CapabilityResult(status="completed", provider="test", data={"passed": True})
            if req.capability != CapabilityType.VIDEO_GENERATE:
                return await execute(req, budget_state)
            if req.payload.get("action") == "upload_refs":
                return CapabilityResult(status="completed", provider="test", data={"project_id": req.run_id, "uploaded_refs": refs})
            job_id = req.node_name.removeprefix("video_")
            calls.append(job_id)
            index = targets.index(job_id)
            if index < 2:
                started[index].set()
                await release[index].wait()
            if index == 2:
                raise RuntimeError("仅第三条的模拟生成失败")
            out = Path(req.payload["output_path"])
            out.write_bytes(b"mock video")
            return CapabilityResult(status="completed", provider="test", data={"output_path": str(out)})

        monkeypatch.setattr(rt.executor, "execute", mock_media)
        response = await client.post(f"{STUDIO}/{'tasks' if independent else 'batches'}", json={
            "regions": ["sg"], "variants_per_region": 9, "plan_only": True, "references": refs,
            "normalize_loudness": False, "concurrency": 2,
        })
        assert response.status_code == 200, response.text
        result = response.json()
        runs = [row["id"] for row in result["tasks"]] if independent else [result["run_id"]]
        assert len(set(runs)) == (9 if independent else 1)
        if independent:
            assert [task["jobs"][0]["index"] for task in result["tasks"]] == list(range(1, 10))

        async def read_jobs() -> dict[int, tuple[str, dict]]:
            tasks = {}
            for run in runs:
                batch = (await client.get(f"{STUDIO}/batches/{run}")).json()["batch"]
                assert batch["independent_task"] is independent
                for job in batch["jobs"]:
                    tasks[job["index"]] = (run, job)
            return tasks

        await asyncio.wait_for(rt.scheduler.wait_all(), timeout=8)
        tasks = await read_jobs()
        assert len(tasks) == 9 and all(job["status"] == "planned" for _, job in tasks.values())
        assert mock.max_in_flight > 1
        targets.extend(tasks[index][1]["id"] for index in (1, 2, 3))

        async def produce(index: int) -> None:
            run, job = tasks[index]
            result = await client.post(f"{STUDIO}/batches/{run}/produce", json={"only_job_id": job["id"]})
            assert result.status_code == 200, result.text

        try:
            await produce(1)
            await asyncio.wait_for(started[0].wait(), timeout=4)
            await produce(2)
            await asyncio.wait_for(started[1].wait(), timeout=4)
            await produce(3)
            await produce(2)
            if independent:
                stop = await client.post(f"{STUDIO}/batches/{tasks[1][0]}/cancel")
                assert stop.status_code == 200, stop.text
            same_time = await read_jobs()
            assert same_time[2][1]["status"] == "running"
            assert same_time[4][1]["status"] == "planned"
        finally:
            for hold in release:
                hold.set()

        await asyncio.wait_for(rt.scheduler.wait_all(), timeout=8)
        final = await read_jobs()
        assert calls == targets
        assert final[1][1]["status"] == ("failed" if independent else "done")
        assert final[2][1]["status"] == "done"
        assert final[3][1]["status"] == "failed"
        assert all(final[index][1]["status"] == "planned" for index in range(4, 10))


def test_narrative_api_and_regeneration(tmp_path: Path, isolated_library: Path) -> None:
    mock = _mock_narrative()
    app = _create_app(tmp_path)
    with TestClient(app) as client:
        runtime = app.state.runtime
        runtime.router.register_provider("codex.cli", mock)
        runtime.router.reload_from_yaml()
        library = client.get(f"{STUDIO}/skeletons").json()
        assert client.get(f"{STUDIO}/bootstrap").json()["skeleton_library"]["version"] == "2.0"
        changed = client.put(f"{STUDIO}/skeletons", json={"mode": "sequential", "nextSequentialIndex": 2})
        assert changed.status_code == 200, changed.text
        assert changed.json()["nextSequentialIndex"] == 2
        assert client.put(f"{STUDIO}/skeletons", json={"skeletons": [library["skeletons"][0]] * 2}).status_code == 422
        assert client.post(f"{STUDIO}/batches", json={"regions": ["sg"], "skeleton_pool": ["S88"]}).status_code == 422
        assert client.post(f"{STUDIO}/batches", json={"regions": ["sg"], "duration": 2}).status_code == 422
        submitted = client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "variants_per_region": 4, "model_id": "seedance_2_5",
            "llm_model": "gpt-6.2-sol", "duration": 26, "auto_duration": False,
        })
        assert submitted.status_code == 200, submitted.text
        run_id = submitted.json()["run_id"]
        batch = _wait_batch(client, run_id)
        assert batch["status"] == "planned", batch
        assert batch["nextSequentialIndex"] == 6
        assert client.get(f"{STUDIO}/skeletons").json()["nextSequentialIndex"] == 6
        assert [job["skeleton_id"] for job in batch["jobs"]] == ["S03", "S04", "S05", "S06"]
        assert mock.call_count == 8
        assert mock.max_in_flight == 4
        for idx in range(1, 5):
            key = f"r1_v{idx}"
            names = [req.node_name for req in mock.calls[:8] if f"_{key}_" in req.node_name]
            assert names == [f"copy_{key}_try1", f"prompt_{key}_try1"]
        assert all(req.payload["reasoning_effort"] == "xhigh" for req in mock.calls[:8])
        job = batch["jobs"][0]
        assert job["creative_brief"]["evidence"]
        assert job["skeleton_family"] == "A" and job["pivot_device"] in ["reveal", "endorse"]
        assert job["copywriting"] == assets.combine_skeleton_copy(job)
        assert "参考绑定：" in job["video_prompt"]
        assert "转身镜头" not in job["video_prompt"]
        assert job["storyboard_timeline"]["speak_end_sec"] == 25.0
        assert len(job.get("showcase_refs") or []) in (2, 3)
        assert job.get("role_mode") in ("host", "visitor")
        assert job.get("opening_shot_name")
        assert assets.load_recent_skeleton_history("S03", workspace_dir=isolated_library)[0]["region"] == "sg"

        url = f"{STUDIO}/batches/{run_id}/jobs/{job['id']}/regenerate-copy"
        response = client.post(url, json={"skeleton_id": "S10"})
        assert response.status_code == 200, response.text
        rewritten = response.json()["job"]
        assert rewritten["skeleton_id"] == "S10"
        assert rewritten["copywriting"] != job["copywriting"]
        assert mock.call_count == 10
        edited = rewritten["copywriting"].replace("朋友递来", "邻居递来")
        response = client.post(url, json={"only_stage2": True, "copywriting": edited})
        assert response.status_code == 200, response.text
        storyboard = response.json()["job"]
        assert mock.call_count == 11
        assert mock.calls[-1].node_name.startswith("prompt_")
        assert storyboard["skeleton_id"] == "S10"
        assert storyboard["copywriting"] == edited
        assert "邻居递来" in storyboard["guest_copy"] and "邻居递来" in storyboard["video_prompt"]
        assert storyboard["creative_brief"] == rewritten["creative_brief"]
        assert len(assets.load_recent_skeleton_history("S10", workspace_dir=isolated_library)) == 1
        assert client.get(f"{STUDIO}/batches/{run_id}").json()["batch"]["jobs"][0] == storyboard

        response = client.post(url, json={})
        assert response.status_code == 200, response.text
        assert response.json()["job"]["skeleton_id"] != "S10"


@pytest.mark.asyncio
async def test_legacy_copy_checkpoint_only_generates_the_missing_prompt(
    tmp_path: Path, isolated_library: Path, library: dict,
) -> None:
    app = _create_app(tmp_path)
    skeleton = dict(library["skeletons"][2], assigned_pivot_device="reveal")
    copy = dict(_copy(skeleton), skeleton_id=skeleton["id"], region="新加坡", variant=1)
    async with app.router.lifespan_context(app):
        mock = _mock_narrative()
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        run_id = await rt.store.create_run("shihuaji", "draft_and_gate_regions", {
            "plan_only": True, "regions": ["sg"], "skeleton_drafts": [{
                "key": "r1_v1", "skeleton": skeleton, "region": "新加坡",
                "region_index": 0, "variant": 1, "copy": copy,
            }],
        })
        await asyncio.wait_for(rt.scheduler.submit_background(run_id), timeout=8)
        rec = await rt.store.get_run(run_id)
        assert rec["status"] == "DONE", rec
        assert [req.node_name for req in mock.calls] == ["prompt_r1_v1_try1"]
        assert rec["state"]["jobs"][0]["copywriting"] == copy["copywriting"]


@pytest.mark.asyncio
async def test_stage2_failure_is_bounded_and_stage1_remains_in_sqlite(
    tmp_path: Path, isolated_library: Path,
) -> None:
    app = _create_app(tmp_path)
    async with app.router.lifespan_context(app):
        mock = _mock_narrative(fail_storyboard=True)
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        graph = rt.scheduler.graphs["shihuaji"]
        run_id = await rt.store.create_run("shihuaji", graph.entry_node, {
            "plan_only": True, "regions": ["sg"], "skeleton_mode": "sequential", "skeleton_start_index": 2,
        })
        await asyncio.wait_for(rt.scheduler.submit_background(run_id), timeout=8)
        rec = await rt.store.get_run(run_id)
        assert rec["status"] == "ESCALATED"
        assert [req.node_name for req in mock.calls] == [
            "copy_r1_v1_try1", "prompt_r1_v1_try1",
        ]
        draft = rec["state"]["skeleton_drafts"][0]
        assert draft["copy"]["skeleton_id"] == "S03" and draft["copy"]["creative_brief"]
        assert draft["stage2"]["failures"] == 1
        assert len(assets.load_recent_skeleton_history("S03", workspace_dir=isolated_library)) == 1


@pytest.mark.asyncio
async def test_stage1_feedback_retries_before_storyboard_and_history_write(
    tmp_path: Path, isolated_library: Path,
) -> None:
    app = _create_app(tmp_path)
    async with app.router.lifespan_context(app):
        mock = _mock_narrative(fail_first_copy=True)
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        graph = rt.scheduler.graphs["shihuaji"]
        run_id = await rt.store.create_run("shihuaji", graph.entry_node, {
            "plan_only": True, "regions": ["sg"], "skeleton_mode": "sequential", "skeleton_start_index": 2,
        })
        await asyncio.wait_for(rt.scheduler.submit_background(run_id), timeout=8)
        rec = await rt.store.get_run(run_id)
        assert rec["status"] == "DONE"
        # One-shot direct copywriting delivery: no Stage-1 rejection/retry loop
        assert [req.node_name for req in mock.calls] == [
            "copy_r1_v1_try1", "prompt_r1_v1_try1",
        ]
        history = assets.load_recent_skeleton_history("S03", workspace_dir=isolated_library)
        assert len(history) == 1 and history[0]["persona"] == "新加坡翡翠主播"
        messages = [
            event["detail"]["message"] for event in await rt.store.get_traces(run_id)
            if event["event_type"] == "studio_stage"
        ]
        assert any("口播文案（新加坡 · S03·无意沦陷" in message for message in messages)
        assert any("视频提示词（新加坡 · " in message for message in messages)


def test_director_dispatch_keeps_left_mode_or_applies_explicit_override() -> None:
    defaults = {"skeleton_mode": "sequential", "skeleton_start_index": 4}
    inherited = merge_dispatch({"market": "TH", "count": 3}, defaults)
    assert inherited["request"]["skeleton_mode"] == "sequential"
    assert inherited["request"]["skeleton_start_index"] == 4
    explicit = merge_dispatch({
        "market": "TH", "count": 3, "skeleton_mode": "random", "overrides": {"skeleton_start_index": 7},
    }, defaults)
    assert explicit["request"]["skeleton_mode"] == "random"
    assert explicit["request"]["skeleton_start_index"] == 7


def test_showroom_area_speech_and_persona_rules(library: dict) -> None:
    tw = assets.get_region_profile("tw")
    hk = assets.get_region_profile("hk")
    sg = assets.get_region_profile("sg")
    ca = assets.get_region_profile("ca")
    au = assets.get_region_profile("au")

    # 1. HK uses authentic Cantonese; TW/SG use natural Mandarin with optional local phrasing
    assert "超誇張" not in tw.tone_guide
    assert "不要刻意" in sg.tone_guide and "不刻意" in tw.tone_guide and assets.is_cantonese_profile(hk)
    assert not hk.showroom_area and not sg.showroom_area and not ca.showroom_area and not au.showroom_area
    assert tw.showroom_area == "三百坪"

    # 2. Clunky pre-modifier area clauses are blocked; HK also rejects unrealistic 32,000 sq ft (寸土寸金)
    sk_s04 = library["skeletons"][3]  # S04 内行指路
    hk_bad = _copy(sk_s04, market="hk")
    hk_bad["hook"] = "香港中環差啲去金行買翡翠手鐲"
    hk_bad["guest_copy"] = (
        "香港中環差啲去金行買翡翠手鐲，表姐拉住我。"
        "佢帶我去香港超過三萬二千呎嘅拾花集珠寶，上手一睇真係抵。"
    )
    hk_bad["copywriting"] = assets.combine_skeleton_copy(hk_bad)
    hk_bad_issues = assets.validate_stage1_copy(hk_bad, hk, sk_s04, library)
    assert any("前置定语腔" in issue for issue in hk_bad_issues)
    assert any("违背常识" in issue for issue in hk_bad_issues)

    # Even with natural split sentences, HK must reject 32,000 sq ft but accept realistic 1-2k sq ft
    hk_oversized = _copy(sk_s04, market="hk")
    hk_oversized["hook"] = "香港中環差啲去金行買翡翠手鐲"
    hk_oversized["guest_copy"] = (
        "香港中環差啲去金行買翡翠手鐲，表姐帶我去拾花集珠寶，展廳好大，有三萬多呎，上手一睇真係抵。"
    )
    hk_oversized["copywriting"] = assets.combine_skeleton_copy(hk_oversized)
    assert any("违背常识" in issue for issue in assets.validate_stage1_copy(hk_oversized, hk, sk_s04, library))

    hk_good = _copy(sk_s04, market="hk")
    hk_good["hook"] = "香港中環差啲去金行買翡翠手鐲"
    hk_good["guest_copy"] = (
        "香港中環差啲去金行買翡翠手鐲，表姐帶我去拾花集珠寶，展廳好雅致，有一兩千呎，上手一睇真係抵。"
    )
    hk_good["copywriting"] = assets.combine_skeleton_copy(hk_good)
    assert assets.validate_stage1_copy(hk_good, hk, sk_s04, library) == []

    # 3. TW suburban large showroom allows natural split sentence once per batch, blocks repeat on #2
    tw_good = _copy(sk_s04, market="sg")
    tw_good["hook"] = "台北週末表姐帶我去挑翡翠"
    tw_good["guest_copy"] = (
        "台北週末表姐帶我去拾花集珠寶，展廳很大，有九百多坪，上手一看滿盤水頭透亮，我挑到完全停不下來。"
    )
    tw_good["pivot_line"] = "親眼見過，我願替拾花集珠寶說句實話。"
    tw_good["spokesperson_copy"] = (
        "這批都是緬甸源頭翡翠，件件有鑑定證書，自然光實拍看清種水。"
        "底下留言加一。拾花集珠寶，拾花集裡，拾美好。"
    )
    tw_good["copywriting"] = assets.combine_skeleton_copy(tw_good)
    assert assets.validate_stage1_copy(tw_good, tw, sk_s04, library) == []

    summary = assets.skeleton_brief_summary(tw_good)
    assert summary["mentioned_showroom_area"] is True
    tw_dup = _copy(sk_s04, number=1, market="sg")
    tw_dup["hook"] = "台中朋友約我去逛翡翠"
    tw_dup["guest_copy"] = (
        "台中朋友約我去拾花集珠寶，展廳就在郊區，有九百多坪，很闊氣，滿盤翡翠透亮好看。"
    )
    tw_dup["pivot_line"] = "親眼看過，我放心替拾花集珠寶說話。"
    tw_dup["spokesperson_copy"] = tw_good["spokesperson_copy"]
    tw_dup["creative_brief"]["persona"] = "另一位客人"
    tw_dup["creative_brief"]["scene"] = "另一场合"
    tw_dup["creative_brief"]["trigger"] = "另一缘由"
    tw_dup["copywriting"] = assets.combine_skeleton_copy(tw_dup)
    dup_issues = assets.validate_stage1_copy(tw_dup, tw, sk_s04, library, batch_used_briefs=[summary])
    assert any("同批已有文案提及展厅面积" in issue for issue in dup_issues)
    prompt_after = assets.build_stage1_copywriter_prompt(
        profile=tw, skeleton=library["skeletons"][0], library_meta=library,
        batch_used_briefs=[summary], duration=24,
    )
    assert "同批避重：" in prompt_after
    assert "像真人主播一样自然说人话" in prompt_after
    tw_prompt_first = assets.build_stage1_copywriter_prompt(profile=tw, skeleton=library["skeletons"][0], library_meta=library, duration=24)
    hk_prompt_first = assets.build_stage1_copywriter_prompt(profile=hk, skeleton=library["skeletons"][0], library_meta=library, duration=24)
    ca_prompt_first = assets.build_stage1_copywriter_prompt(profile=ca, skeleton=library["skeletons"][0], library_meta=library, duration=24)
    assert "自然國語" in tw_prompt_first and "不要用具体城市名" in tw_prompt_first
    assert "香港粵語" in hk_prompt_first
    assert "加拿大" in ca_prompt_first

    # 4. Cantonese typo 「交界」 (should be 「交畀」) is caught when Cantonese profile is explicitly selected
    from dataclasses import replace

    hk_canto = replace(hk, tone_guide="地道香港粵語口語")
    hk_typo = _copy(sk_s04, market="hk")
    hk_typo["pivot_line"] = "咁重嘅心意，我放心交界拾花集珠寶。"
    hk_typo["copywriting"] = assets.combine_skeleton_copy(hk_typo)
    assert any("交畀" in issue for issue in assets.validate_stage1_copy(hk_typo, hk_canto, sk_s04, library))

    # 5. SG allows realistic offline visit (without oversized 32,000 sqft), while rejecting oversized areas,
    #    awkward "连线展厅", forced "请假跨岛", and AI jargon "看晶底"; CA/AU reject unconfirmed showroom areas
    sk_s05 = library["skeletons"][4]
    sg_awkward = _copy(sk_s05, market="sg")
    sg_awkward["hook"] = "新加坡下班后喝茶"
    sg_awkward["guest_copy"] = (
        "新加坡下班后喝茶，闺蜜说她连线超过三万两千平方尺源头展厅挑了件翡翠葫芦，上手透亮好看。"
    )
    sg_awkward["copywriting"] = assets.combine_skeleton_copy(sg_awkward)
    sg_issues = assets.validate_stage1_copy(sg_awkward, sg, sk_s05, library)
    assert any("违背常识" in issue for issue in sg_issues)
    assert any("违和" in issue for issue in sg_issues)

    sg_forced_leave = _copy(sk_s05, market="sg")
    sg_forced_leave["hook"] = "在新加坡请假从裕廊跨岛去"
    sg_forced_leave["guest_copy"] = (
        "在新加坡请假从裕廊跨岛去拾花集珠宝，自然光下顾问陪看晶底，这块厚装冰晴水比专柜省好多新币。"
    )
    sg_forced_leave["copywriting"] = assets.combine_skeleton_copy(sg_forced_leave)
    sg_forced_issues = assets.validate_stage1_copy(sg_forced_leave, sg, sk_s05, library)
    assert any("请假" in issue for issue in sg_forced_issues)
    assert any("看晶底" in issue for issue in sg_forced_issues)

    hk_unnatural = _copy(sk_s04, market="hk")
    hk_unnatural["hook"] = "放工同同事拼紅的士去睇貨"
    hk_unnatural["guest_copy"] = (
        "放工同同事拼紅的士去香港拾花集珠寶睇貨，摸過佢條冰種手鍊睇埋證書，真係平過金行一大截。"
    )
    hk_unnatural["copywriting"] = assets.combine_skeleton_copy(hk_unnatural)
    assert any("夾紅的" in issue for issue in assets.validate_stage1_copy(hk_unnatural, hk_canto, sk_s04, library))

    for region_prof, opener in ((ca, "温哥华姐姐挑翡翠"), (au, "悉尼姐姐挑翡翠")):
        overseas_big = _copy(sk_s05, market="sg")
        overseas_big["hook"] = opener
        overseas_big["guest_copy"] = f"{opener}，听说这里有三千多平方米大展厅，满盘手镯透亮水润。"
        overseas_big["copywriting"] = assets.combine_skeleton_copy(overseas_big)
        overseas_issues = assets.validate_stage1_copy(overseas_big, region_prof, sk_s05, library)
        assert any("违背常识" in issue for issue in overseas_issues)
        overseas_ok = _copy(sk_s05, market="sg")
        overseas_ok["hook"] = opener
        overseas_ok["guest_copy"] = f"{opener}，听说这里展厅有千平米，满盘手镯透亮水润。"
        overseas_ok["copywriting"] = assets.combine_skeleton_copy(overseas_ok)
        assert assets.validate_stage1_copy(overseas_ok, region_prof, sk_s05, library) == []

    sg_online = _copy(sk_s05, market="sg")
    sg_online["spokesperson_copy"] = (
        "缅甸翡翠源头直营，公司在广东四会专业做翡翠二十年，自然光实拍包邮到家。"
        "底下留言加一。拾花集珠宝，拾花集里，拾美好。"
    )
    sg_online["copywriting"] = assets.combine_skeleton_copy(sg_online)
    assert assets.validate_stage1_copy(sg_online, sg, sk_s05, library) == []


def test_diversified_direct_online_narrative_mode(library: dict) -> None:
    tw = assets.get_region_profile("tw")

    # 1. Batch selection diversifies narrative modes (never 6/6 all visitor-only)
    picked_tw, _ = assets.select_skeletons_for_batch(
        library["skeletons"], 6, mode="random", region_id="tw", rng=random.Random(7),
    )
    modes_tw = {sk["assigned_narrative_mode"] for sk in picked_tw}
    assert modes_tw == {"direct_online", "guest_then_spokesperson"}

    picked_sg, _ = assets.select_skeletons_for_batch(
        library["skeletons"], 6, mode="random", region_id="sg", rng=random.Random(7),
    )
    assert {sk["assigned_narrative_mode"] for sk in picked_sg} == {"direct_online", "guest_then_spokesperson"}

    picked_ca, _ = assets.select_skeletons_for_batch(
        library["skeletons"], 6, mode="random", region_id="ca", rng=random.Random(7),
    )
    assert sum(sk["assigned_narrative_mode"] == "direct_online" for sk in picked_ca) >= 2

    # 2. Host mode introduces Shihuaji freely and allows showroom + live crowd scenes
    sk_direct = dict(library["skeletons"][12], assigned_narrative_mode="direct_online", role_mode="host")  # S13
    prompt_direct = assets.build_stage1_copywriter_prompt(
        profile=tw, skeleton=sk_direct, library_meta=library, duration=24,
    )
    assert "拾花集珠宝主理人" in prompt_direct
    assert "也可以大方介绍展厅" in prompt_direct
    assert "曼谷" not in prompt_direct
    assert "繁體中文" in prompt_direct
    assert "主理人花花视角" in assets.build_narrative_topic_prompt(
        profile=tw, skeleton=sk_direct, library_meta=library,
        recent_history=[], batch_used_briefs=[],
    )

    direct_item = _copy(sk_direct, market="sg")
    direct_item["hook"] = "台灣的姐姐注意了"
    direct_item["guest_copy"] = (
        "台灣的姐姐注意了，我是花花，拾花集珠寶，緬甸翡翠源頭直營，"
        "公司在廣東四會專業做翡翠二十年，自然光實拍看清種水。"
    )
    direct_item["pivot_line"] = "專櫃一件的預算，在這裡能挑好幾件。"
    direct_item["spokesperson_copy"] = (
        "飄花手鐲、平安扣、蛋面件件都有鑑定證書。"
        "想看新款，就留言畫冊，我私訊傳給妳。拾花集珠寶，拾花集裡，拾美好。"
    )
    direct_item["cta_keyword"] = "畫冊"
    direct_item["copywriting"] = assets.combine_skeleton_copy(direct_item)
    assert assets.validate_stage1_copy(direct_item, tw, sk_direct, library) == []

    online_item = dict(direct_item, spokesperson_copy="妳在網路上挑好。" + direct_item["spokesperson_copy"])
    online_item["copywriting"] = assets.combine_skeleton_copy(online_item)
    assert any("网上选购或下单" in issue for issue in assets.validate_stage1_copy(online_item, tw, sk_direct, library))

    # Host mode freely permits mentioning showroom (user explicitly confirmed both perspectives can show showroom)
    with_showroom = dict(direct_item, guest_copy=direct_item["guest_copy"] + "歡迎來我們展廳逛。")
    with_showroom["copywriting"] = assets.combine_skeleton_copy(with_showroom)
    assert assets.validate_stage1_copy(with_showroom, tw, sk_direct, library) == []

    # Stage 2 storyboard adapts cleanly to host mode with showroom & live crowd scenes
    s2_prompt = assets.build_stage2_storyboard_prompt(
        profile=tw, item=direct_item, skeleton=sk_direct, model_name="Seedance 2.5",
        ratio="9:16", is_three_ref=True,
    )
    assert "主理人花花视角" in s2_prompt
    assert "大厅很多本地素人挑选翡翠" in s2_prompt
    assert "第一段（0.0–" in s2_prompt and "第二段（" in s2_prompt
    assert "转身镜头" not in s2_prompt


def test_batch_runs_full_concurrent_without_collision_retries_and_keeps_selected_effort(
    tmp_path: Path, isolated_library: Path,
) -> None:
    """Matrix accounts allow similar copy without blocking or retrying, and honor exact chosen effort on all stages."""
    async def same_story_respond(req: CapabilityRequest) -> CapabilityResult:
        prompt = str(req.payload["prompt"])
        if prompt.startswith("第 1 步 选题与口播"):
            skeleton = (
            json.loads(prompt.split("骨架：", 1)[1].splitlines()[0])
            if "骨架：" in prompt
            else {"id": "S01", "name": "口播测试"}
        )
            item = _copy(skeleton, 0)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
        else:
            data = {"video_prompt": _storyboard_from_prompt(prompt)}
        return CapabilityResult(status="completed", provider="agy.neon4", data=data)

    registry = tmp_path / "registry.yaml"
    registry.write_text("routes:\n  llm.structured: [agy.neon4]\n", encoding="utf-8")
    app = create_control_plane_app(
        db_path=tmp_path / "runs.db", registry_path=registry,
        memory_dir=tmp_path / "memory", custom_plugins_dir=None, enable_heartbeat=False,
    )
    mock = MockSuccessProvider("agy.neon4", delay_sec=0.012, response_factory=same_story_respond)
    with TestClient(app) as client:
        runtime = app.state.runtime
        runtime.router.register_provider("agy.neon4", mock)
        runtime.router.reload_from_yaml()
        submitted = client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "variants_per_region": 3, "model_id": "seedance_2_5",
            "llm_model": "agy:gemini-4-neon", "reasoning_effort": "high",
            "duration": 26, "auto_duration": False, "plan_only": True,
        })
        assert submitted.status_code == 200, submitted.text
        batch = _wait_batch(client, submitted.json()["run_id"])
        assert batch["status"] == "planned", batch
        assert len(batch["jobs"]) == 3
        assert mock.call_count == 6  # 3 drafts * 2 stages, zero collision retries
        assert mock.max_in_flight == 3
        assert all(req.payload["model"] == "gemini-4-neon-high" for req in mock.calls)
        assert all(req.payload["reasoning_effort"] == "high" for req in mock.calls)
        # Batch & per-job generation timing statistics are recorded and surfaced in UI fields
        assert isinstance(batch["plan_elapsed_sec"], float) and batch["plan_elapsed_sec"] >= 0.0
        assert batch["plan_elapsed_text"] and "文案耗时" in batch["adk_pipeline"]
        for planned_job in batch["jobs"]:
            assert isinstance(planned_job["copy_elapsed_sec"], float) and planned_job["copy_elapsed_sec"] >= 0.0
            timings = planned_job["stage_timings"]
            assert {"copy_sec", "storyboard_sec", "total_sec"} <= set(timings)
            assert "耗时" in planned_job["detail"] and "口播" in planned_job["detail"]
        # Single-job regeneration also reports timing
        regen_url = f"{STUDIO}/batches/{batch['id']}/jobs/{batch['jobs'][0]['id']}/regenerate-copy"
        regen_resp = client.post(regen_url, json={"skeleton_id": "S10"})
        assert regen_resp.status_code == 200, regen_resp.text
        regen_job = regen_resp.json()["job"]
        assert isinstance(regen_job["copy_elapsed_sec"], float)
        assert "已重写口播与分镜（耗时" in regen_job["detail"]


def test_balanced_wave_concurrency_splits_12_tasks_into_two_waves_of_6(
    tmp_path: Path, isolated_library: Path,
) -> None:
    """Cap is 10 per wave; 12 tasks split evenly into 6 + 6 instead of 10 + 2."""
    from workflows.shihuaji import plan_balanced_waves

    assert [len(w) for w in plan_balanced_waves(list(range(9)), 10)] == [9]
    assert [len(w) for w in plan_balanced_waves(list(range(10)), 10)] == [10]
    assert [len(w) for w in plan_balanced_waves(list(range(11)), 10)] == [6, 5]
    assert [len(w) for w in plan_balanced_waves(list(range(12)), 10)] == [6, 6]
    assert [len(w) for w in plan_balanced_waves(list(range(15)), 10)] == [8, 7]
    assert [len(w) for w in plan_balanced_waves(list(range(21)), 10)] == [7, 7, 7]

    async def fast_respond(req: CapabilityRequest) -> CapabilityResult:
        prompt = str(req.payload["prompt"])
        if prompt.startswith("第 1 步 选题与口播"):
            skeleton = (
            json.loads(prompt.split("骨架：", 1)[1].splitlines()[0])
            if "骨架：" in prompt
            else {"id": "S01", "name": "口播测试"}
        )
            item = _copy(skeleton, 0)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
        else:
            data = {"video_prompt": _storyboard_from_prompt(prompt)}
        return CapabilityResult(status="completed", provider="codex.cli", data=data)

    app = _create_app(tmp_path)
    mock = MockSuccessProvider("codex.cli", delay_sec=0.04, response_factory=fast_respond)
    with TestClient(app) as client:
        runtime = app.state.runtime
        runtime.router.register_provider("codex.cli", mock, max_concurrency=10)
        runtime.router.reload_from_yaml()
        submitted = client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "variants_per_region": 12, "model_id": "seedance_2_5",
            "llm_model": "gpt-6.2-sol", "reasoning_effort": "high",
            "duration": 26, "auto_duration": False, "plan_only": True,
        })
        assert submitted.status_code == 200, submitted.text
        run_id = submitted.json()["run_id"]
        batch = _wait_batch(client, run_id)
        assert batch["status"] == "planned", batch
        assert len(batch["jobs"]) == 12
        assert mock.call_count == 24  # 12 drafts * 2 stages
        assert mock.max_in_flight == 6  # evenly split 6 + 6 instead of 10 + 2
        # Verify the wave progress traces confirm two balanced waves of 6
        traces = client.get(f"/api/v1/runs/{run_id}/traces").json()
        wave_msgs = [
            t["detail"].get("message", "")
            for t in traces if t["event_type"] == "studio_stage" and "均衡分" in t["detail"].get("message", "")
        ]
        assert any("第 1/2 轮 · 6 条" in m for m in wave_msgs), wave_msgs
        assert any("第 2/2 轮 · 6 条" in m for m in wave_msgs), wave_msgs


def test_first_3s_strong_hook_gate_blocks_flat_diary_and_allows_warning_hook(library: dict) -> None:
    tw = assets.get_region_profile("tw")
    assert tw.showroom_location == "台灣" and tw.showroom_area == "三百坪"
    sk_s04 = library["skeletons"][3]  # S04 内行指路

    # Flat diary opening like "週末在台北百貨看中..." must be rejected
    flat_item = _copy(sk_s04, market="sg")
    flat_item["cta_keyword"] = "畫冊"
    flat_item["hook"] = "週末在台北百貨看中幾萬塊台幣的翡翠平安扣"
    flat_item["guest_copy"] = (
        "週末在台北百貨看中幾萬塊台幣的翡翠平安扣，被懂翡翠的老鄰居大姊勸住，帶我去拾花集珠寶展廳。"
        "在自然光下仔細看種水、量厚度，同樣預算換到冰種晴綠，真慶幸沒多花冤枉錢。"
    )
    flat_item["pivot_line"] = "親手驗過才敢推薦，這就是拾花集珠寶。"
    flat_item["spokesperson_copy"] = (
        "真心分享給台灣姊姊，緬甸源頭翡翠，沒有中間商層層加價，全場明碼實價。"
        "留言畫冊，私訊發你最新翡翠畫冊。拾花集珠寶，拾花集裡，拾美好。"
    )
    flat_item["copywriting"] = assets.combine_skeleton_copy(flat_item)
    flat_issues = assets.validate_stage1_copy(flat_item, tw, sk_s04, library)
    assert any("流水账" in issue for issue in flat_issues), flat_issues

    # Direct warning hook "台灣的姊姊，千萬不要在台北百貨買翡翠！" must pass cleanly
    strong_item = dict(
        flat_item,
        hook="台灣的姊姊，千萬不要在台北百貨買翡翠！",
        guest_copy=(
            "台灣的姊姊，千萬不要在台北百貨買翡翠！上週我差點花幾萬塊台幣買普通平安扣，"
            "還好懂行的老鄰居一把拉住我，帶我去拾花集珠寶展廳。在自然光下看種水、量厚度，"
            "同樣預算直接換到冰種晴綠。"
        ),
    )
    strong_item["copywriting"] = assets.combine_skeleton_copy(strong_item)
    assert assets.validate_stage1_copy(strong_item, tw, sk_s04, library) == []

    # Phenomenon-reveal "地区 + 人群 + 事件" hook must also pass cleanly
    phenom_item = dict(
        flat_item,
        hook="為什麼台灣人都喜歡戴翡翠，我才知道這裡開了一家源頭翡翠直營展廳",
        guest_copy=(
            "為什麼台灣人都喜歡戴翡翠，我才知道這裡開了一家源頭翡翠直營展廳，拾花集珠寶。"
            "在自然光下看種水、量厚度，同樣預算換到冰種晴綠，真讓人心動。"
        ),
    )
    phenom_item["copywriting"] = assets.combine_skeleton_copy(phenom_item)
    assert assets.validate_stage1_copy(phenom_item, tw, sk_s04, library) == []

    # Compressed jargon "看種水量厚裝" is also caught
    jargon_item = dict(strong_item, guest_copy=strong_item["guest_copy"].replace("看種水、量厚度", "看種水量厚裝"))
    jargon_item["copywriting"] = assets.combine_skeleton_copy(jargon_item)
    assert any("看種水量厚裝" in issue for issue in assets.validate_stage1_copy(jargon_item, tw, sk_s04, library))

    # Exaggerated 10x price gap ("專櫃幾萬塊，這裡幾千塊買冰種") is rejected; half-price / 1-for-3 passes
    exag_item = dict(
        strong_item,
        guest_copy=(
            "台灣的姊姊，千萬不要在台北百貨買翡翠！台北專櫃幾萬塊台幣，這裡幾千塊能挑冰種平安扣，"
            "還好懂行的老鄰居帶我去拾花集珠寶展廳，在自然光下看種水、量厚度。"
        ),
    )
    exag_item["copywriting"] = assets.combine_skeleton_copy(exag_item)
    exag_issues = assets.validate_stage1_copy(exag_item, tw, sk_s04, library)
    assert any("过于夸张" in issue for issue in exag_issues), exag_issues
    assert any("档次不符常识" in issue for issue in exag_issues), exag_issues

    credible_item = dict(
        strong_item,
        guest_copy=(
            "台灣的姊姊，千萬不要在台北百貨買翡翠！同樣種水這裡只要專櫃一半的價格，"
            "專櫃買一件的錢這裡可以拿三件，我亲自去拾花集珠寶展廳自然光下看種水、量厚度。"
        ),
    )
    credible_item["copywriting"] = assets.combine_skeleton_copy(credible_item)
    assert assets.validate_stage1_copy(credible_item, tw, sk_s04, library) == []

    # "几百新币起" is a price, NEVER a showroom area; "几百平米展厅" in showroom mode is also completely normal
    sg = assets.get_region_profile("sg")
    sk_direct = dict(library["skeletons"][12], assigned_narrative_mode="direct_online")
    sg_price = _copy(sk_direct, market="sg")
    sg_price["hook"] = "新加坡的姐姐注意了，几百新币起就能挑天然真翡翠！"
    sg_price["guest_copy"] = (
        "新加坡的姐姐注意了，几百新币起就能挑天然真翡翠！我是花花，拾花集珠宝缅甸源头直营，"
        "公司在广东四会专业做翡翠二十年，自然光实拍选货包邮到家。"
    )
    sg_price["copywriting"] = assets.combine_skeleton_copy(sg_price)
    assert assets.validate_stage1_copy(sg_price, sg, sk_direct, library) == []

    sg_small_showroom = _copy(sk_s04, market="sg")
    sg_small_showroom["hook"] = "新加坡买翡翠千万别直接冲乌节路专柜！"
    sg_small_showroom["guest_copy"] = (
        "新加坡买翡翠千万别直接冲乌节路专柜！老朋友带我去拾花集珠宝，几百平米展厅雅致好逛，"
        "自然光下看种水、量厚度，同样品质这里只要专柜一半。"
    )
    sg_small_showroom["copywriting"] = assets.combine_skeleton_copy(sg_small_showroom)
    assert assets.validate_stage1_copy(sg_small_showroom, sg, sk_s04, library) == []


def test_single_draft_failure_preserves_succeeded_jobs_in_batch(
    tmp_path: Path, isolated_library: Path,
) -> None:
    """When 2 of 3 drafts pass and 1 fails, the 2 good jobs remain planned and only the 1 failed job is flagged."""
    async def partial_fail_respond(req: CapabilityRequest) -> CapabilityResult:
        prompt = str(req.payload["prompt"])
        if prompt.startswith("第 1 步 选题与口播"):
            skeleton = (
            json.loads(prompt.split("骨架：", 1)[1].splitlines()[0])
            if "骨架：" in prompt
            else {"id": "S01", "name": "口播测试"}
        )
            item = _copy(skeleton, 0)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
            if "r1_v2" in req.node_name:
                data["spokesperson_copy"] = ""  # missing required section fails cleanly
        else:
            data = {"video_prompt": _storyboard_from_prompt(prompt)}
        return CapabilityResult(status="completed", provider="codex.cli", data=data)

    app = _create_app(tmp_path)
    mock = MockSuccessProvider("codex.cli", delay_sec=0.01, response_factory=partial_fail_respond)
    with TestClient(app) as client:
        rt = app.state.runtime
        rt.router.register_provider("codex.cli", mock)
        rt.router.reload_from_yaml()
        submitted = client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "variants_per_region": 3, "model_id": "seedance_2_5",
            "llm_model": "gpt-6.2-sol", "duration": 26, "auto_duration": False, "plan_only": True,
        })
        assert submitted.status_code == 200, submitted.text
        batch = _wait_batch(client, submitted.json()["run_id"])
        assert batch["status"] == "planned", batch
        statuses = [j["status"] for j in batch["jobs"]]
        assert statuses == ["planned", "failed", "planned"]
        assert batch["jobs"][1]["error"] and not batch["jobs"][1]["video_prompt"]
        assert batch["jobs"][0]["video_prompt"] and batch["jobs"][2]["video_prompt"]


def test_blocks_online_buy_words_lab_report_cliches_clunky_quotes_and_visitor_we(library: dict) -> None:
    tw = assets.get_region_profile("tw")
    hk = assets.get_region_profile("hk")
    sg = assets.get_region_profile("sg")
    sk_direct = dict(library["skeletons"][12], assigned_narrative_mode="direct_online")
    sk_s04 = library["skeletons"][3]

    # 1. Online-sell / web-buy phrases (0/101 viral videos ever use these) are blocked
    for bad_phrase in ("線上直賣", "線上直營", "線上選好", "线上挑好", "網上睇啱", "網上揀啱", "源頭直賣", "网上购买"):
        item = _copy(sk_direct, market="sg")
        item["hook"] = "台灣的姊姊，千萬不要直接去百貨買翡翠！"
        item["guest_copy"] = (
            f"台灣的姊姊，千萬不要直接去百貨買翡翠！拾花集珠寶，緬甸翡翠源頭直營，{bad_phrase}，"
            "公司在廣東四會專業做翡翠二十年，自然光實拍清透起光。"
        )
        item["spokesperson_copy"] = (
            "件件帶權威鑑定證書，包郵送到家。底下留言加一，發你最新翡翠畫冊和報價。拾花集珠寶，拾花集裡，拾美好。"
        )
        item["copywriting"] = assets.combine_skeleton_copy(item)
        issues = assets.validate_stage1_copy(item, tw, sk_direct, library)
        assert any("101 条爆款原片" in issue for issue in issues), (bad_phrase, issues)

    # 2. Robotic lab-report cliches are blocked
    for lab_line in (
        "我量過兩枚平安扣，厚度差不多。",
        "這對耳環並排看，正面看色澤，側面看厚度。",
        "兩串珠子的大小、顆數和顏色都接近。",
        "兩隻手鐲圈口一樣、粗幼相近，棉絮睇得清。",
        "同一只鐲子我在自然光下轉一圈給你看。",
    ):
        item = _copy(sk_direct, market="sg")
        item["hook"] = "台灣的姊姊，千萬不要直接去百貨買翡翠！"
        item["guest_copy"] = f"台灣的姊姊，千萬不要直接去百貨買翡翠！拾花集珠寶緬甸翡翠源頭直營。{lab_line}"
        item["spokesperson_copy"] = (
            "件件帶權威鑑定證書，包郵送到家。底下留言加一，發你最新翡翠畫冊和報價。拾花集珠寶，拾花集裡，拾美好。"
        )
        item["copywriting"] = assets.combine_skeleton_copy(item)
        issues = assets.validate_stage1_copy(item, tw, sk_direct, library)
        assert any("实验室质检报告" in issue for issue in issues), (lab_line, issues)

    # 3. Clunky currency-in-quote wording is blocked
    clunky = _copy(sk_direct, market="sg")
    clunky["hook"] = "台灣的姊姊，千萬不要直接去百貨買翡翠！"
    clunky["guest_copy"] = (
        "台灣的姊姊，千萬不要直接去百貨買翡翠！拾花集珠寶緬甸翡翠源頭直營，公司在廣東四會專業做翡翠二十年，同樣種水這裡只要專櫃一半。"
    )
    clunky["spokesperson_copy"] = (
        "件件帶權威證書包郵到家。留言加一，我私訊妳最新翡翠畫冊，附新台幣報價。拾花集珠寶，拾花集裡，拾美好。"
    )
    clunky["copywriting"] = assets.combine_skeleton_copy(clunky)
    assert any("报价表述生硬" in issue for issue in assets.validate_stage1_copy(clunky, tw, sk_direct, library))

    # 4. Visitor-perspective script switching to merchant "我们做翡翠二十年" is blocked
    split_persona = _copy(sk_s04, market="sg")
    split_persona["hook"] = "新加坡姐姐买翡翠，乌节路先别刷卡！"
    split_persona["guest_copy"] = (
        "新加坡姐姐买翡翠，乌节路先别刷卡！老朋友带我去拾花集珠宝，自然光下水头清透起光，同样品质这里只要专柜一半。"
    )
    split_persona["spokesperson_copy"] = (
        "我们做翡翠二十年，缅甸源头翡翠件件天然有证书。留言加一，发你最新翡翠画册和报价。拾花集珠宝，拾花集里，拾美好。"
    )
    split_persona["copywriting"] = assets.combine_skeleton_copy(split_persona)
    assert any("访客视角" in issue for issue in assets.validate_stage1_copy(split_persona, sg, sk_s04, library))

    # 5. Clean Cantonese copy passes cleanly for HK
    hk_clean = _copy(sk_direct, market="hk")
    hk_clean["hook"] = "香港嘅姐姐，唔好急住去金行買翡翠，睇下我喺拾花集珠寶揀嘅飄花手鐲！"
    hk_clean["guest_copy"] = (
        "香港嘅姐姐，唔好急住去金行買翡翠，睇下我喺拾花集珠寶揀嘅飄花手鐲！"
        "拾花集珠寶緬甸源頭直供，少咗中間商加價。"
    )
    hk_clean["pivot_line"] = "同樣預算喺呢度可以揀到更透嘅一檔。"
    hk_clean["spokesperson_copy"] = (
        "上千款冰透手鐲同平安扣任揀，件件有權威鑑定證書，包郵送到屋企。"
        "下面留言加一，發畀你最新翡翠畫冊。拾花集珠寶，拾花集裡，拾美好。"
    )
    hk_clean["copywriting"] = assets.combine_skeleton_copy(hk_clean)
    assert assets.validate_stage1_copy(hk_clean, hk, sk_direct, library) == []

    # 6. Explicit Cantonese profile still catches mixing Mandarin "發你" instead of "發畀你"
    from dataclasses import replace

    hk_canto = replace(hk, tone_guide="地道香港粵語口語")
    hk_mandarin_mix = dict(
        _copy(sk_direct, market="hk"),
        hook="香港買翡翠千祈唔好急住喺金行埋單！",
        guest_copy="香港買翡翠千祈唔好急住喺金行埋單！拾花集珠寶緬甸源頭直供，平過金行一大截。",
        pivot_line="慳返舖租差價，自然抵好多。",
        spokesperson_copy="件件配權威證書包郵到屋企。下面留言加一，發你最新翡翠畫冊同報價。拾花集珠寶，拾花集裡，拾美好。",
    )
    hk_mandarin_mix["copywriting"] = assets.combine_skeleton_copy(hk_mandarin_mix)
    assert any("發畀你" in issue for issue in assets.validate_stage1_copy(hk_mandarin_mix, hk_canto, sk_direct, library))


def test_six_native_ad_formats_validation_and_storyboard_adaptation(library: dict) -> None:
    tw = assets.get_region_profile("tw")
    sg = assets.get_region_profile("sg")
    expected_formats = set(assets.AD_FORMAT_SPECS)
    actual_formats = {assets.get_skeleton_ad_format(sk) for sk in library["skeletons"]}
    assert actual_formats == expected_formats

    # 9-video random batch covers at least 4 distinct ad formats (never all 前客后代!)
    picked, _ = assets.select_skeletons_for_batch(
        library["skeletons"], 9, mode="random", region_id="tw", rng=random.Random(11),
    )
    assert len({assets.get_skeleton_ad_format(sk) for sk in picked}) >= 4

    # Short-punch format (~78 chars, 16s) passes auto_duration=True cleanly WITHOUT padding or visitor-only errors
    sk_punch = next(sk for sk in library["skeletons"] if sk.get("adFormat") == "short_punch")
    punch_prompt = assets.build_stage1_copywriter_prompt(
        profile=sg, skeleton=sk_punch, library_meta=library, duration=28, auto_duration=True,
    )
    assert "好好说人话" in punch_prompt
    assert "101条实测跑量真爆款口播全集" in punch_prompt
    assert len(punch_prompt.split("\n---\n", 1)[1]) < 1500  # Ultra-lean task prompt + full cached 101-hit corpus!

    # Stubby 13-14 char chopped first sentences (like "台灣的姊姊，飄花手鐲能省一大截。") are rejected
    stub_item = _copy(sk_punch, market="sg")
    stub_item["hook"] = "新加坡翡翠迷都在传一件大事！"
    stub_item["guest_copy"] = "新加坡翡翠迷都在传一件大事！拾花集珠宝直接从缅甸源头供货。"
    stub_item["pivot_line"] = "同样水头只要专柜一半。"
    stub_item["spokesperson_copy"] = (
        "每件配好鉴定证书直接包邮寄到家，底下留言加一我发画册给你。拾花集珠宝，拾花集里，拾美好。"
    )
    stub_item["copywriting"] = assets.combine_skeleton_copy(stub_item)
    stub_issues = assets.validate_stage1_copy(
        stub_item, sg, sk_punch, library, duration=28, auto_duration=True, min_duration=4,
    )
    assert any("开篇第一句太短促" in issue for issue in stub_issues), stub_issues

    # Full-breath 22+ char opening passes cleanly
    assert list(assets.STAGE1_COPY_SCHEMA["properties"]).index("copywriting") < list(
        assets.STAGE1_COPY_SCHEMA["properties"]
    ).index("guest_copy")

    # Weak small-talk / timid softener openers are rejected; direct high-punch ad hook passes
    for weak_open in (
        "新加坡的姐妹，翡翠手镯刚到一批，快转给平时跟你一起挑镯子的朋友！",
        "新加坡的姐妹，专柜贵一截，买同级飘花手镯来拾花集能省一笔。",
        "新加坡四十岁的姐姐，素色上衣搭翡翠就很有精神，今天来看看！",
    ):
        weak_item = _copy(sk_punch, market="sg")
        weak_item["hook"] = weak_open
        weak_item["guest_copy"] = weak_open + "拾花集珠宝直接从缅甸源头供货。"
        weak_item["pivot_line"] = "同样水头比专柜便宜一半。"
        weak_item["spokesperson_copy"] = "件件配证书包邮到家，底下留言加一领画册。拾花集珠宝，拾花集里，拾美好。"
        weak_item["copywriting"] = assets.combine_skeleton_copy(weak_item)
        weak_issues = assets.validate_stage1_copy(
            weak_item, sg, sk_punch, library, duration=28, auto_duration=True, min_duration=4,
        )
        assert any("没语言冲击力" in issue or "缺少爆款广告抓停钩子" in issue for issue in weak_issues), (weak_open, weak_issues)

    punch_item = _copy(sk_punch, market="sg")
    punch_item["hook"] = "新加坡的姐妹，千万别再去专柜多花冤枉钱，直接找拾花集珠宝拿缅甸源头货！"
    punch_item["guest_copy"] = "新加坡的姐妹，千万别再去专柜多花冤枉钱，直接找拾花集珠宝拿缅甸源头货！"
    punch_item["pivot_line"] = "缅甸一手直供省掉层层加价，同品质直接省快一半，上千款现货自然光看清种水。"
    punch_item["spokesperson_copy"] = (
        "每一件都配权威鉴定证书，全岛包邮送到家。想看新款画册底下留言加一，拾花集珠宝，拾花集里，拾美好。"
    )
    punch_item["copywriting"] = assets.combine_skeleton_copy(punch_item)
    punch_item["duration"] = assets.estimate_copywriting_duration_sec(
        punch_item["copywriting"], min_duration=20, max_duration=28,
    )
    assert 20 <= punch_item["duration"] <= 26
    assert assets.validate_stage1_copy(
        punch_item, sg, sk_punch, library, duration=28, auto_duration=True, min_duration=4,
    ) == []

    # Under-20s short copy is deterministically blocked when auto_duration=True and max duration >= 20
    too_short_item = dict(
        punch_item,
        pivot_line="同品质省一半真划算。",
        spokesperson_copy="留言加一领画册。拾花集珠宝，拾花集里，拾美好。",
    )
    too_short_item["copywriting"] = assets.combine_skeleton_copy(too_short_item)
    too_short_issues = assets.validate_stage1_copy(
        too_short_item, sg, sk_punch, library, duration=28, auto_duration=True, min_duration=4,
    )
    assert any("最低不能低于 20 秒" in issue for issue in too_short_issues), too_short_issues

    # Clean 3-act Stage 2 storyboard (NO 1.5s fake 转身镜头!)
    s2_punch = assets.build_stage2_storyboard_prompt(
        profile=sg, item=punch_item, skeleton=sk_punch, model_name="Seedance 2.5", ratio="9:16", is_three_ref=True,
    )
    assert "第一段（0.0–" in s2_punch and "第二段（" in s2_punch and "转身镜头" not in s2_punch

    # True 3-act proportional timeline: meaty Act-2 gets 6–10s
    from workflows.product_showcase_library import (
        preferred_showcase_cadence_for_proof,
        recommended_showcase_count,
    )

    proof_lib = assets.load_act2_proof_library()
    proof_b = next(p for p in proof_lib["proofs"] if p["id"] == "P11")  # Family B: full-tray volume
    proof_d = next(p for p in proof_lib["proofs"] if p["id"] == "P31")  # Family D: macro natural light
    assert preferred_showcase_cadence_for_proof(proof_b)[0] == "full_tray_array"
    assert preferred_showcase_cadence_for_proof(proof_d)[0] == "macro_single"
    assert recommended_showcase_count(22, act2_duration_sec=5.5) == 4
    assert recommended_showcase_count(22, act2_duration_sec=8.2) == 5
    assert recommended_showcase_count(24, act2_duration_sec=10.2) == 6
    assert recommended_showcase_count(15) == 4
    assert recommended_showcase_count(22) == 5
    assert recommended_showcase_count(28) == 6

    three_act_item = dict(
        _copy(sk_punch, market="sg"),
        hook="加拿大四十到七十岁的姐姐们，买翡翠千万别再去当地商场花冤枉钱！",
        guest_copy="加拿大四十到七十岁的姐姐们，买翡翠千万别再去当地商场花冤枉钱！",
        pivot_line=(
            "拾花集珠宝缅甸源头一手直供，上千款冰润飘花手镯和平安扣随便挑，"
            "专柜买一件的钱这里能带走两三件，广东四会二十年老牌件件配权威证书包邮到家！"
        ),
        spokesperson_copy="想看这批新款底下留言手镯，免费发你最新翡翠画册。拾花集珠宝，拾花集里，拾美好。",
        duration=22,
        cta_keyword="手镯",
    )
    three_act_item["copywriting"] = assets.combine_skeleton_copy(three_act_item)
    ca = assets.get_region_profile("ca")
    sk_ca = dict(sk_punch, assigned_narrative_mode="direct_online", role_mode="host", assigned_act2_proof=proof_b)
    assert assets.validate_stage1_copy(
        three_act_item, ca, sk_ca, library, duration=28, auto_duration=True, min_duration=4,
    ) == []
    tl = assets.calculate_stage2_timeline(three_act_item)
    act2_len = round(tl["pivot_end_sec"] - tl["guest_end_sec"], 1)
    assert 7.5 <= act2_len <= 11.5, tl
    s2_ca = assets.build_stage2_storyboard_prompt(
        profile=ca, item=three_act_item, skeleton=sk_ca, model_name="Seedance 2.5", ratio="9:16",
        is_three_ref=True, showcase_refs=[],
    )
    assert "主理人花花视角" in s2_ca
    assert "大厅很多本地素人挑选翡翠" in s2_ca and "服务员给素人讲解翡翠" in s2_ca
    assert assets.validate_stage2_storyboard(
        _storyboard_from_prompt(s2_ca), three_act_item, ca, is_three_ref=True,
    ) == []

    # Breaking-announce format for TW naturally allows brand/host voice from second 1 without visitor error
    sk_news = next(sk for sk in library["skeletons"] if sk.get("adFormat") == "breaking_announce")
    news_item = _copy(sk_news, market="sg")
    news_item["hook"] = "台灣昨晚發生了一件大事，愛翡翠的圈子已經開始人傳人！"
    news_item["guest_copy"] = (
        "台灣昨晚發生了一件大事，愛翡翠的圈子已經開始人傳人！拾花集珠寶緬甸翡翠源頭直營，上千款冰透手鐲和平安扣隨便挑。"
    )
    news_item["pivot_line"] = "專櫃買一件的預算，這裡能拿兩三件。"
    news_item["spokesperson_copy"] = (
        "件件自然光實拍配權威證書，包郵送到家。想看最新畫冊和報價，底下留言加一。拾花集珠寶，拾花集裡，拾美好。"
    )
    news_item["copywriting"] = assets.combine_skeleton_copy(news_item)
    assert assets.validate_stage1_copy(
        news_item, tw, sk_news, library, duration=28, auto_duration=True, min_duration=4,
    ) == []







