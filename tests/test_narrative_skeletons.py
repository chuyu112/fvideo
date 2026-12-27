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

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from server.app import create_control_plane_app
from server.director_tasks import merge_dispatch
from tests.mock_providers import MockSuccessProvider
from workflows import shihuaji_assets as assets

pytestmark = pytest.mark.usefixtures("offline_studio")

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
    assert len(library["thinkingProtocol"]["steps"]) == 3
    assert len(library["pivotDevices"]) == 7
    skeletons = library["skeletons"]
    assert [s["id"] for s in skeletons] == [f"S{i:02d}" for i in range(1, 35)]
    assert {s["family"] for s in skeletons} == {f["id"] for f in library["families"]}
    assert Counter(s["roleMode"] for s in skeletons if s["enabled"]) == {"host": 16, "visitor": 9}
    assert all(s.get("structure", library["structure"]["id"]) == "guest_then_spokesperson" for s in skeletons)
    assert "openingExamples" not in json.dumps(library)
    assert {s["id"] for s in skeletons if s["allowSuperCodename"]} == {
        "S01", "S03", "S04", "S12", "S15", "S16", "S34",
    }
    assert library["nextCustomSkeletonNumber"] == 35


def test_skeletons_have_actionable_opening_blueprints_and_no_redline_traps(library: dict) -> None:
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
    from showroom_copy.wording import wording_issue

    for sk in library["skeletons"]:
        blueprint = sk["copyBlueprint"]
        assert all(blueprint[f"slot_{i}"].strip() for i in range(1, 5))
        assert len(blueprint["slot_1"]) >= 16, sk["id"]
        assert wording_issue("".join(blueprint.values())) is None, sk["id"]
        q0 = sk["generatorQuestions"][0]
        for bad in diary_or_backstory_q0:
            assert bad not in q0, f"{sk['id']} 第一问残留旧故事体铺垫：{q0}"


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
    for profile in assets.PRESET_REGIONS:
        expected_opener = assets._primary_opening_region(profile)
        for sk in library["skeletons"]:
            prompt = assets.build_stage1_copywriter_prompt(
                profile=profile, skeleton=sk, library_meta=library, duration=24,
            )
            task_part = prompt.split("\n---\n", 1)[1]
            assert f"本条地区名用：{expected_opener}" in task_part
            leaks = [city for city in subcities if city in task_part]
            assert leaks == [], f"{profile.id}/{sk['id']} 残留小城市词：{leaks}"
            assert "全部口播由花花一人完成" in task_part
            if sk["roleMode"] == "host":
                assert "拾花集珠宝主理人" in task_part
            elif sk["roleMode"] == "visitor":
                assert "访客" in task_part and "不要自称老板" in task_part
            assert "第二段实力背书（" not in task_part
            assert "锦蝉" not in task_part and "錦蟬" not in task_part

    sk25 = next(s for s in library["skeletons"] if s["id"] == "S25")
    ca_prompt = assets.build_stage1_copywriter_prompt(
        profile=assets.get_region_profile("ca"), skeleton=sk25, library_meta=library, duration=24,
    )
    assert "加拿大" in ca_prompt
    assert "TVC" in ca_prompt and "S25" in ca_prompt

    raw_slip = {
        "title": "加拿大买玉避坑",
        "hook": "加拿大的家人们，买玉别去专柜",
        "guest_copy": "加拿大的家人们，买玉别去专柜，拾花集广东源头直供，省一笔！",
        "pivot_line": "老牌A货天然翡翠，千款随便挑。",
        "spokesperson_copy": "评论区扣加一免费发你图册！拾花集珠宝，拾花集里，拾美好。",
        "cta_keyword": "加一",
    }
    cleaned = assets.sanitize_stage1_copy(raw_slip, assets.get_region_profile("ca"))
    assert "姐姐们" in cleaned["guest_copy"] and "家人们" not in cleaned["copywriting"]
    assert "天然真翡翠" in cleaned["pivot_line"] and "A货" not in cleaned["copywriting"]
    assert "广东源头" in cleaned["guest_copy"]
    assert "图册" in cleaned["spokesperson_copy"]


def test_act2_proof_library_50_cards_and_diverse_batch_rotation(library: dict) -> None:
    proof_lib = assets.load_act2_proof_library(Path("/nonexistent-fvideo-workspace"))
    proofs = proof_lib["proofs"]
    assert [p["id"] for p in proofs] == [f"P{i:02d}" for i in range(1, 51)]
    assert Counter(p["family"] for p in proofs) == dict.fromkeys("ABCDE", 10)

    from showroom_copy.wording import wording_issue

    raw = json.dumps(proof_lib, ensure_ascii=False)
    for proof in proofs:
        assert wording_issue(json.dumps(proof, ensure_ascii=False)) is None, proof["id"]
    for bad in ("线上", "网上", "在家挑", "直卖", "家人们", "家人們", "姊姊", "广东源头", "四会源头", "?", "？"):
        assert bad not in raw, f"act2_proofs.json 残留风险词：{bad}"
    assert not any(ch.isdigit() for p in proofs for ch in (p["name"] + p["proofAngle"] + p["talkingHint"] + "".join(p["keyClaims"])))

    # Any global region (including Canada / Taiwan) can host local showrooms / pop-up exhibitions: all 50 cards unlock!
    ca_all50 = assets.select_act2_proofs_for_batch(
        proofs, ["ca"] * 50, mode="random", rng=random.Random(9),
    )
    assert len({p["id"] for p in ca_all50}) == 50
    assert any(p["requiresShowroom"] for p in ca_all50)
    assert all(a["family"] != b["family"] for a, b in pairwise(ca_all50))

    # Integrated batch selection attaches distinct Act-2 proof cards alongside Act-1 skeletons
    batch, _ = assets.select_skeletons_for_batch(
        library["skeletons"], 20, mode="random", region_id="ca", rng=random.Random(21),
    )
    assert len({s["assigned_act2_proof"]["id"] for s in batch}) == 20
    assert all("assigned_narrative_mode" not in s for s in batch)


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
    assert saved["nextSequentialIndex"] == 52 % sum(s["enabled"] for s in edited["skeletons"])
    assert assets.load_skeleton_library(local) == assets.load_skeleton_library(local / "other") == saved
    broken = copy.deepcopy(saved)
    broken["skeletons"].append(broken["skeletons"][0])
    with pytest.raises(ValueError, match="重复"):
        assets.save_skeleton_library(broken, local)
    assert assets.load_skeleton_library(local) == saved
    broken = copy.deepcopy(saved)
    del broken["skeletons"][0]["guestLogic"]["motive"]
    with pytest.raises(ValueError, match="guestLogic"):
        assets.save_skeleton_library(broken, local)
    # An existing workspace missing official templates auto-merges the rest of the catalog.
    old_copy = copy.deepcopy(library)
    old_copy["skeletons"] = old_copy["skeletons"][:15]
    old_copy["nextCustomSkeletonNumber"] = 16
    (local / "skeletons.json").write_text(json.dumps(old_copy, ensure_ascii=False), encoding="utf-8")
    merged = assets.load_skeleton_library(local)
    assert merged["skeletons"] == library["skeletons"]
    assert merged["nextCustomSkeletonNumber"] == library["nextCustomSkeletonNumber"]


def test_sequential_respects_order_market_and_disabled_items(library: dict) -> None:
    skeletons = library["skeletons"]
    skeletons[9]["enabled"] = False
    skeletons[8]["marketFit"] = {"avoid": ["tw"], "note": "指定市场不匹配"}
    picked, cursor = assets.select_skeletons_for_batch(skeletons, 10, "sequential", start_index=8, region_id="tw")
    assert [s["id"] for s in picked] == ["S09", "S11", "S12", "S13", "S14", "S15", "S16", "S17", "S18", "S19"]
    assert picked[0]["market_fit_note"] == "指定市场不匹配"
    assert cursor == 18
    wrapped, wrap_cursor = assets.select_skeletons_for_batch(skeletons, 5, "sequential", start_index=sum(s["enabled"] for s in skeletons) - 3, region_id="sg")
    assert [s["id"] for s in wrapped] == ["S29", "S33", "S34", "S01", "S02"]
    assert wrap_cursor == 2
    assert assets.select_skeletons_for_batch(skeletons, 0, "sequential", start_index=8) == ([], 8)
    assert assets.select_skeletons_for_batch([], 3) == ([], 0)


@pytest.mark.parametrize("region", ["tw", "th", "hk", "sg"])
def test_fifty_random_batches_are_diverse(library: dict, region: str) -> None:
    skeletons = library["skeletons"]
    skeletons[8]["marketFit"] = {"avoid": ["tw", "hk", "th"]}
    eligible_ids = {s["id"] for s in skeletons if s["enabled"] and region not in s["marketFit"]["avoid"]}
    rng = random.Random(581)
    for _ in range(50):
        # Tighter than a typical batch: exercise every eligible item.
        count = len(eligible_ids)
        picked, _ = assets.select_skeletons_for_batch(
            skeletons, count, region_id=region, last_used_family="A", last_used_pivot="reveal", rng=rng,
        )
        assert len(picked) == count and {s["id"] for s in picked} == eligible_ids
        assert all(a["family"] != b["family"] for a, b in pairwise(picked))
        assert all(a["assigned_pivot_device"] != b["assigned_pivot_device"] for a, b in pairwise(picked))
        assert picked[0]["family"] != "A" and picked[0]["assigned_pivot_device"] != "reveal"
        assert sum(s["allowSuperCodename"] for s in picked) / count <= 0.30
        assert all(s["assigned_pivot_device"] in s["pivotLogic"]["preferredDevices"] for s in picked)
        if region != "sg":
            assert "S09" not in {s["id"] for s in picked}


def test_random_small_pools_and_dynamic_s51(library: dict) -> None:
    skeletons = library["skeletons"]
    custom = copy.deepcopy(skeletons[14])
    custom["allowSuperCodename"] = False
    custom["params"] = {"focusCategory": ["手镯", "吊坠", "戒指", "耳饰"]}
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
    special = next(s for s in skeletons if s["allowSuperCodename"])
    assert assets.select_skeletons_for_batch([special], 1, region_id="sg")[0][0]["id"] == special["id"]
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
        "视角：花花作为", "近期避重", "客人11", "同批避重", "雨伞店老板", "S03",
    ]:
        assert expected in prompt
    assert skeleton["generatorQuestions"][0] not in prompt
    for visual in ["50–62mm", "20–38mm", "无凹槽", "@图片1", "光学融合", "代号池"]:
        assert visual not in prompt


def _copy(skeleton: dict[str, Any], number: int = 0, *, market: str = "sg") -> dict[str, Any]:
    starts = [
        "新加坡下班后去接妹妹", "新加坡那天下午雨刚停", "新加坡邻居请我挑礼物",
        "新加坡清晨我陪姑妈出门", "新加坡探店比较了三家", "新加坡周末我提早收摊",
        "新加坡挑礼物时犯了难", "新加坡选镯子先量圈口", "新加坡那次同学聚会散得晚",
        "新加坡挑首饰最怕买错颜色", "新加坡午休时间比较两件翡翠", "新加坡选镯子也要看厚度",
    ]
    hook = f"{starts[number]}，朋友递来一只带着浅绿色飘花的翡翠手镯。"
    guest = hook + "自然光下再看底子和通透，我才看清那几缕花色。"
    if skeleton.get("brandRevealPolicy") == "early":
        guest += "我在拾花集珠宝逛到忘了时间。"
    pivot = "拾花集珠宝把同圈口的镯子排在一起。"
    spokesperson = "一比就看出哪只更衬肤色。底下留言加一领画册。拾花集珠宝，拾花集里，拾美好。"
    if market == "hk":
        hook = "香港嗰日收工我去接細妹，佢遞畀我一隻淺綠色嘅飄花手鐲。"
        guest = hook + "自然光下睇底子同通透度，轉個角度先睇清啲花色。"
        pivot = "拾花集珠寶將同圈口嘅手鐲放埋一齊。"
        spokesperson = "睇清楚就知邊隻襯我。下面留言加一，我發畫冊畀你。拾花集珠寶，拾花集裡，拾美好。"
    cta_choices = (skeleton.get("spokespersonLogic") or {}).get("ctaIntent") or skeleton.get("ctaIntent") or ["发画册"]
    return {
        "creative_brief": {
            "persona": f"人物身份{number}", "scene": f"市内场合{number}", "trigger": f"缘由{number}",
            "tension": "原本不打算买", "evidence": "自然光下看底子和通透", "emotion_arc": "随意到心动",
            "turning_reason": "看过实物", "promise": "挑到合眼缘的翡翠",
            "trust_levers": ["鉴定证书"], "cta_intent": cta_choices[0],
            "local_cues": [hook],
        },
        "title": "下班路上遇见一眼难忘的翡翠",
        "hook": hook, "guest_copy": guest, "pivot_line": pivot, "spokesperson_copy": spokesperson,
        "copywriting": guest + pivot + spokesperson, "duration": 26, "cta_keyword": "加一",
        "social_copy": "手上那一抹淡淡的飘花，配你今天穿的衣服好看吗？想看更多款式，留言「加一」。",
        "english_copywriting": (
            "Picked up my sister after work.\n"
            "My friend handed me a jadeite bangle with pale green wisps.\n"
            "I checked the texture and translucency in natural light.\n"
            "Seen it with my own eyes—Shihuaji Jewelry is the real deal.\n"
            "Direct Burmese jadeite, every piece certified.\n"
            "Comment below for the catalog.\n"
            "Shihuaji Jewelry—timeless beauty."
        ),
    }


def test_stage2_charts_timeline_preserves_exact_spoken_segments_and_reference_tags(library: dict) -> None:
    skeleton = library["skeletons"][2]
    # Spoken lines keep their original traditional Cantonese in the video prompt.
    profile = assets.get_region_profile("hk")
    assert assets.is_cantonese_profile(profile)
    item = _copy(skeleton, market="hk")
    timeline = assets.calculate_stage2_timeline(item)
    assert 0 < timeline["guest_end_sec"] < timeline["pivot_end_sec"] < timeline["speak_end_sec"] == 26.0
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
        invalid = _storyboard_from_prompt(prompt).replace(audio, "@音频7").replace(
            item["pivot_line"], "改词"
        ) + " 糯种"
        issues = assets.validate_stage2_storyboard(
            invalid, item, profile, is_three_ref=is_three_ref, model_id=model_id,
        )
        assert len(issues) == 3

    # Real-world fast-cut shots inside guest/spokesperson segments + negated visual reminder must PASS
    t = assets.calculate_stage2_timeline(item)
    g_mid = round(t["guest_end_sec"] / 2, 1)
    s_mid = round((t["pivot_end_sec"] + t["speak_end_sec"]) / 2, 1)
    guest_parts = item["guest_copy"].split("。")
    end_cut = item["spokesperson_copy"].index("。") + 1
    fast_cut_prompt = (
        "参考绑定：@图片1=花花、@图片2=门头、@图片3=拱顶大展厅、@音频1=花花纯净干声。全程 no music。"
        "跨语种 100% 复刻花花本人音色演绎地道香港粤语。绝无墨翠蛋面。\n"
        f"镜头1（0.0-{g_mid:.1f}秒）：街景跟拍。画外音：{guest_parts[0]}。\n"
        f"镜头2（{g_mid:.1f}-{t['guest_end_sec']:.1f}秒）：柜台上手看货。画外音：{'。'.join(guest_parts[1:])}\n"
        f"镜头3（{t['guest_end_sec']:.1f}-{t['pivot_end_sec']:.1f}秒）：转身正面看镜头。画外音：{item['pivot_line']}\n"
        f"镜头4（{t['pivot_end_sec']:.1f}-{s_mid:.1f}秒）：展厅近景。画外音：{item['spokesperson_copy'][:end_cut]}\n"
        f"镜头5（{s_mid:.1f}-{t['speak_end_sec']:.1f}秒）：翻画册指向留言区。画外音：{item['spokesperson_copy'][end_cut:]}\n"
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
镜头 1（0–3 秒）：富婆看向展柜。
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
    assert assets.huahua_speaker_issue("用自然光看柜里的翡翠。", prompt)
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
    assert assets.huahua_speaker_issue(advisor_copy, advisor_prompt) is None
    assert "镜头 1" in assets.huahua_speaker_issue(advisor_copy, advisor_prompt.replace("顾问端盘给花花", "顾问开口介绍"))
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
鏡頭 1（0–3 秒）：富婆指向櫃上的手鐲。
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
    assert item["pivot_line"] == "拾花集珠寶將同圈口嘅手鐲放埋一齊。"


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
- 0.0–4.0 秒｜街景。4.0–13.0 秒，櫃前選貨。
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
    *, fail_first_copy: bool = False, fail_storyboard: bool = False, delay_sec: float = 0.03, provider: str = "agy.neon4",
) -> MockSuccessProvider:
    copy_calls = 0

    async def respond(req: CapabilityRequest) -> CapabilityResult:
        nonlocal copy_calls
        prompt = str(req.payload["prompt"])
        if prompt.startswith("第 1 步 选题与口播"):
            item = _copy({}, copy_calls)
            if "批量内容模板：S10 ·" in prompt:
                hook = "新加坡的慈善晚宴上，朋友递来两只翡翠手镯，哪只更出彩？"
                item.update(
                    hook=hook, guest_copy=hook,
                    pivot_line="拾花集私享展厅，同预算并排比，满绿醒目，高冰清透。",
                    spokesperson_copy="留言加一看晚宴款画册。拾花集珠宝，拾花集里，拾美好。",
                )
                item["copywriting"] = assets.combine_skeleton_copy(item)
            elif "秒短版" in prompt:
                item.update(
                    guest_copy=item["hook"],
                    pivot_line="拾花集珠宝把同圈口的两只放在一起比。",
                    spokesperson_copy="留言加一领画册。拾花集珠宝，拾花集里，拾美好。",
                    duration=15,
                )
                item["copywriting"] = assets.combine_skeleton_copy(item)
            if fail_first_copy and copy_calls == 0:
                item["guest_copy"] = item["hook"] = "你好。"
                item["copywriting"] = assets.combine_skeleton_copy(item)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
            copy_calls += 1
        else:
            assert prompt.startswith("第 3 步")
            data = {"video_prompt": "" if fail_storyboard else _storyboard_from_prompt(prompt)}
        return CapabilityResult(status="completed", provider=provider, data=data)

    return MockSuccessProvider(provider, delay_sec=delay_sec, response_factory=respond)


def _create_app(tmp_path: Path) -> Any:
    registry = tmp_path / "registry.yaml"
    registry.write_text("routes:\n  llm.structured: [agy.neon4, codex.local]\n", encoding="utf-8")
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
    mock = _mock_narrative(provider="codex.local")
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
        rt.router.register_provider("codex.local", mock)
        rt.router.reload_from_yaml()
        portrait = tmp_path / "navy.png"
        portrait.write_bytes(b"test portrait")
        name = "深墨蓝折纸领无袖收腰中长连衣裙"
        response = await client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "plan_only": True, "llm_model": "gpt-6.3-astra",
            "protagonist_wardrobe": [{"id": "navy", "name": name, "path": str(portrait)}],
        })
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
        assert finished["outfit_name"] == written["outfit_name"] == name
        assert name not in finished["video_prompt"] and "【花花穿搭】" not in finished["video_prompt"]
        assert len(mock.calls) == 2
        for call in mock.calls:
            assert call.input_files == [str(portrait)] == call.payload["image_inputs"]
            assert name not in call.payload["prompt"]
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
        rt.router.register_provider("agy.neon4", mock)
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
                    if len(batch["jobs"]) == 2 and batch["jobs"][0]["video_prompt"]:
                        ready, blocked = batch["jobs"]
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
        rt.router.register_provider("agy.neon4", mock)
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
            "free_copy": False,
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
        assert len(tasks) == 9
        assert not [job["error"] for _, job in tasks.values() if job["status"] != "planned"]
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
        runtime.router.register_provider("agy.neon4", mock)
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
            "duration": 26, "auto_duration": False,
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
        assert all(req.preferred_provider == "agy.neon4" and req.payload["model"] == "gemini-4-neon-high" for req in mock.calls[:8])
        assert all(req.payload["reasoning_effort"] == "high" for req in mock.calls[:8])
        job = batch["jobs"][0]
        assert job["creative_brief"]["evidence"]
        selected = next(sk for sk in library["skeletons"] if sk["id"] == "S03")
        assert job["skeleton_family"] == selected["family"]
        assert job["pivot_device"] in selected["pivotLogic"]["preferredDevices"]
        assert job["copywriting"] == assets.combine_skeleton_copy(job)
        assert "参考绑定：" in job["video_prompt"]
        assert "转身镜头" not in job["video_prompt"]
        assert job["storyboard_timeline"]["speak_end_sec"] == 26.0
        assert len(job.get("showcase_refs") or []) in (2, 3)
        assert job["role_mode"] == selected["roleMode"]
        assert job.get("opening_shot_name")
        assert assets.load_recent_skeleton_history("S03", workspace_dir=isolated_library)[0]["region"] == "sg"

        url = f"{STUDIO}/batches/{run_id}/jobs/{job['id']}/regenerate-copy"
        response = client.post(url, json={"skeleton_id": "S10"})
        assert response.status_code == 200, response.text
        rewritten = response.json()["job"]
        assert rewritten["skeleton_id"] == "S10"
        assert rewritten["role_mode"] == "host"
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
        assert storyboard["hook"] == assets.first_sentence(edited)
        assert rewritten["english_copywriting"] and not storyboard.get("english_copywriting")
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
        rt.router.register_provider("agy.neon4", mock)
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
        rt.router.register_provider("agy.neon4", mock)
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
        rt.router.register_provider("agy.neon4", mock)
        rt.router.reload_from_yaml()
        graph = rt.scheduler.graphs["shihuaji"]
        run_id = await rt.store.create_run("shihuaji", graph.entry_node, {
            "plan_only": True, "regions": ["sg"], "skeleton_mode": "sequential", "skeleton_start_index": 2,
        })
        await asyncio.wait_for(rt.scheduler.submit_background(run_id), timeout=8)
        rec = await rt.store.get_run(run_id)
        assert rec["status"] == "DONE"
        assert [req.node_name for req in mock.calls] == [
            "copy_r1_v1_try1", "copy_r1_v1_try2", "prompt_r1_v1_try1",
        ]
        assert "修正意见" in mock.calls[1].payload["prompt"]
        history = assets.load_recent_skeleton_history("S03", workspace_dir=isolated_library)
        assert len(history) == 1 and history[0]["persona"] == "新加坡翡翠主播"
        messages = [
            event["detail"]["message"] for event in await rt.store.get_traces(run_id)
            if event["event_type"] == "studio_stage"
        ]
        assert any("口播文案（新加坡 · S03·坦白底价" in message for message in messages)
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


def test_both_roles_can_use_a_showroom_in_every_market(library: dict) -> None:
    from workflows.region_agents import CORE_REGION_AGENTS

    for market in CORE_REGION_AGENTS:
        profile = assets.get_region_profile(market)
        for role in ("host", "visitor"):
            skeleton = dict(library["skeletons"][0], role_mode=role)
            prompt = assets.build_stage1_copywriter_prompt(
                profile=profile, skeleton=skeleton, library_meta=library, duration=24,
            )
            assert "拾花集珠宝可以在全球各地开展厅" in prompt
            assert "主理人和访客都可以介绍当地展厅" in prompt
            assert assets.showroom_fact_issue({"title": f"拾花集珠宝在{profile.name}开展厅"}, profile) is None
    tw = assets.get_region_profile("tw")
    # 2. Host mode introduces Shihuaji freely and allows showroom + live crowd scenes
    sk_direct = dict(library["skeletons"][2], role_mode="host")
    prompt_direct = assets.build_stage1_copywriter_prompt(
        profile=tw, skeleton=sk_direct, library_meta=library, duration=24,
    )
    assert "拾花集珠宝主理人" in prompt_direct
    assert "主理人和访客都可以介绍当地展厅" in prompt_direct
    assert "曼谷" not in prompt_direct
    assert "繁體中文" in prompt_direct and "简体中文" in prompt_direct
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

    online_item = dict(direct_item, spokesperson_copy="妳在網路上挑好。" + direct_item["spokesperson_copy"])
    online_item["copywriting"] = assets.combine_skeleton_copy(online_item)

    assert "禁用词" in assets.showroom_fact_issue(online_item, tw)

    # A host can invite visitors to the showroom.
    with_showroom = dict(direct_item, guest_copy=direct_item["guest_copy"] + "歡迎來我們展廳逛。")
    with_showroom["copywriting"] = assets.combine_skeleton_copy(with_showroom)

    assert assets.showroom_fact_issue(with_showroom, tw) is None

    # Stage 2 storyboard adapts cleanly to host mode with showroom & live crowd scenes
    s2_prompt = assets.build_stage2_storyboard_prompt(
        profile=tw, item=direct_item, skeleton=sk_direct, model_name="Seedance 2.5",
        ratio="9:16", is_three_ref=True,
    )
    assert "主理人花花视角" in s2_prompt
    assert "顾客静默挑货" in s2_prompt
    assert "【逐镜分镜】" in s2_prompt
    assert "转身镜头" not in s2_prompt


def test_batch_runs_concurrently_with_distinct_scripts_and_selected_effort(
    tmp_path: Path, isolated_library: Path,
) -> None:
    """Distinct scripts complete without retries and retain the user's model and effort."""
    registry = tmp_path / "registry.yaml"
    registry.write_text("routes:\n  llm.structured: [agy.neon4]\n", encoding="utf-8")
    app = create_control_plane_app(
        db_path=tmp_path / "runs.db", registry_path=registry,
        memory_dir=tmp_path / "memory", custom_plugins_dir=None, enable_heartbeat=False,
    )
    mock = _mock_narrative(provider="agy.neon4")
    respond = mock.response_factory
    started = asyncio.Event()

    async def concurrent_writer(req: CapabilityRequest) -> CapabilityResult:
        # Wait for overlapping writers instead of assuming SQLite finishes within 12 ms.
        if req.node_name.startswith("copy_") and not started.is_set():
            if mock.in_flight == 3:
                started.set()
            await asyncio.wait_for(started.wait(), timeout=3)
        return await respond(req)

    mock.response_factory = concurrent_writer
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


@pytest.mark.parametrize("endpoint", ["batches", "tasks"])
def test_repeated_opening_rewrites_only_the_duplicate(
    tmp_path: Path, isolated_library: Path, endpoint: str,
) -> None:
    async def respond(req: CapabilityRequest) -> CapabilityResult:
        if req.node_name.startswith("copy_"):
            number = int(req.node_name.endswith("_try2"))
            item = _copy({}, number)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
        else:
            data = {"video_prompt": _storyboard_from_prompt(req.payload["prompt"])}
        return CapabilityResult(status="completed", provider="agy.neon4", data=data)

    app = _create_app(tmp_path)
    mock = MockSuccessProvider("agy.neon4", delay_sec=0.02, response_factory=respond)
    with TestClient(app) as client:
        app.state.runtime.router.register_provider("agy.neon4", mock)
        result = client.post(f"{STUDIO}/{endpoint}", json={
            "free_copy": False,
            "regions": ["sg"], "variants_per_region": 2, "auto_duration": False, "duration": 26,
        })
        assert result.status_code == 200, result.text
        data = result.json()
        run_ids = [t["id"] for t in data["tasks"]] if endpoint == "tasks" else [data["run_id"]]
        jobs = [j for rid in run_ids for j in _wait_batch(client, rid)["jobs"]]
        assert len(jobs) == 2 and all(j["status"] == "planned" for j in jobs)
        assert len({j["hook"] for j in jobs}) == 2
        assert {j["role_mode"] for j in jobs} == {"host", "visitor"}
        assert all(j["role_mode"] == j["skeleton_snapshot"]["roleMode"] for j in jobs)
        assert mock.call_count == 5
        [revision] = [req for req in mock.calls if req.node_name.endswith("_try2")]
        assert revision.node_name.startswith("copy_")
        assert "首句重复" in revision.payload["prompt"]


def test_legacy_incomplete_batch_stops_after_two_attempts(tmp_path: Path, isolated_library: Path) -> None:
    async def respond(req: CapabilityRequest) -> CapabilityResult:
        # A valid individual script cannot substitute for two requested variants.
        items = assets.build_fallback_sop_items(assets.get_region_profile("sg"), 1, 26, "9:16")
        fields = assets.SINGLE_REGION_SCHEMA["properties"]["items"]["items"]["required"]
        data = {"items": [{key: items[0][key] for key in fields}]}
        return CapabilityResult(status="completed", provider="agy.neon4", data=data)

    app = _create_app(tmp_path)
    mock = MockSuccessProvider("agy.neon4", response_factory=respond)
    with TestClient(app) as client:
        app.state.runtime.router.register_provider("agy.neon4", mock)
        result = client.post(f"{STUDIO}/batches", json={
            "regions": ["sg"], "variants_per_region": 2, "duration": 26, "two_stage_copy": False,
        })
        assert result.status_code == 200, result.text
        batch = _wait_batch(client, result.json()["run_id"])
        assert batch["run_status"] == "ESCALATED"
        assert not batch["jobs"]
        assert mock.call_count == 2
        assert "返回 1 条，必须输出 2 条" in mock.calls[-1].payload["prompt"]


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

    app = _create_app(tmp_path)
    mock = _mock_narrative(delay_sec=0.04, provider="codex.local")
    with TestClient(app) as client:
        runtime = app.state.runtime
        runtime.router.register_provider("codex.local", mock, max_concurrency=10)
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


def test_single_draft_failure_preserves_succeeded_jobs_in_batch(
    tmp_path: Path, isolated_library: Path,
) -> None:
    """When 2 of 3 drafts pass and 1 fails, the 2 good jobs remain planned and only the 1 failed job is flagged."""
    async def partial_fail_respond(req: CapabilityRequest) -> CapabilityResult:
        prompt = str(req.payload["prompt"])
        if prompt.startswith("第 1 步 选题与口播"):
            item = _copy({}, int(req.node_name.split("_v")[1].split("_")[0]) - 1)
            data = {key: item[key] for key in assets.STAGE1_COPY_SCHEMA["required"]}
            if "r1_v2" in req.node_name:
                data["spokesperson_copy"] = ""  # missing required section fails cleanly
        else:
            data = {"video_prompt": _storyboard_from_prompt(prompt)}
        return CapabilityResult(status="completed", provider="codex.local", data=data)

    app = _create_app(tmp_path)
    mock = MockSuccessProvider("codex.local", delay_sec=0.01, response_factory=partial_fail_respond)
    with TestClient(app) as client:
        rt = app.state.runtime
        rt.router.register_provider("codex.local", mock)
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


def test_ad_format_compatibility_and_short_storyboard(library: dict) -> None:
    # Theme-based templates and legacy explicit ad formats are both supported.
    fallback = library["skeletons"][0]
    assert assets.get_skeleton_ad_format({}) == "guest_story"
    assert assets.get_skeleton_ad_format({"adFormat": "unknown"}) == "guest_story"
    for ident, expected in assets.AD_FORMAT_SPECS.items():
        explicit = dict(fallback, adFormat=ident)
        assert assets.get_skeleton_ad_format(explicit) == ident
        assert assets.get_ad_format_spec(explicit) == expected

    formats = [dict(s, adFormat=fmt) for s, fmt in zip(library["skeletons"], assets.AD_FORMAT_SPECS, strict=False)]
    picked, _ = assets.select_skeletons_for_batch(formats, 9, mode="random", region_id="tw", rng=random.Random(11))
    assert len({assets.get_skeleton_ad_format(sk) for sk in picked}) >= 4

    sg = assets.get_region_profile("sg")
    sk_punch = dict(fallback, adFormat="short_punch", fast_15s=True)
    prompt = assets.build_stage1_copywriter_prompt(
        profile=sg, skeleton=sk_punch, library_meta=library, duration=15, min_duration=15,
    )
    assert "15 秒" in prompt
    assert "20–26s" not in prompt
    assert "锦蝉" not in prompt
    assert list(assets.STAGE1_COPY_SCHEMA["properties"]).index("copywriting") < list(
        assets.STAGE1_COPY_SCHEMA["properties"]
    ).index("guest_copy")

    for weak_open in (
        "新加坡翡翠迷都在传一件大事！",
        "新加坡的姐妹，翡翠手镯刚到一批，快转给平时跟你一起挑镯子的朋友！",
        "新加坡的姐妹，专柜贵一截，买同级飘花手镯来拾花集能省一笔。",
        "大家好，今天来看看新加坡的翡翠手镯到底有哪些颜色和圈口！",
    ):
        assert assets.opening_issue(weak_open)
    item = dict(
        guest_copy="在新加坡试戴两只翡翠手镯，同样的颜色上手竟然有这么大差别。",
        pivot_line="在拾花集珠宝比一比厚薄就明白了。",
        spokesperson_copy="留言加一领画册。拾花集珠宝，拾花集里，拾美好。",
        duration=15,
    )
    item["copywriting"] = assets.combine_skeleton_copy(item)
    assert not assets.copy_issues(item, sg, max_duration=15)
    prompt = assets.build_stage2_storyboard_prompt(
        profile=sg, item=item, skeleton=sk_punch, model_name="Seedance 2.5", ratio="9:16", is_three_ref=True,
    )
    assert "第一段（0.0–" in prompt and "第二段（" in prompt and "转身镜头" not in prompt
    assert "花花连续口播至15.0秒" in prompt and "结尾定格" not in prompt
    assert not assets.validate_shot_dialogue(_storyboard_from_prompt(prompt), item["copywriting"])


def test_proof_cards_and_proportional_storyboard(library: dict) -> None:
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
        _copy({}, market="sg"),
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
    sk_ca = dict(library["skeletons"][0], role_mode="host", assigned_act2_proof=proof_b)
    tl = assets.calculate_stage2_timeline(three_act_item)
    act2_len = round(tl["pivot_end_sec"] - tl["guest_end_sec"], 1)
    assert 7.5 <= act2_len <= 11.5, tl
    s2_ca = assets.build_stage2_storyboard_prompt(
        profile=ca, item=three_act_item, skeleton=sk_ca, model_name="Seedance 2.5", ratio="9:16",
        is_three_ref=True, showcase_refs=[],
    )
    assert "主理人花花视角" in s2_ca
    assert "顾客静默挑货" in s2_ca and "服务员用托盘和手势展示翡翠" in s2_ca
    assert assets.validate_stage2_storyboard(
        _storyboard_from_prompt(s2_ca), three_act_item, ca, is_three_ref=True,
    ) == []
